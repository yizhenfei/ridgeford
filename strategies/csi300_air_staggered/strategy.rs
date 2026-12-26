use qsuite_strategy_sdk::*;
use std::collections::BTreeMap;

/// Ridgeford CSI300 Air-Enhanced v1 纯股票 5 日分桶滚动策略参数（ABI v6）。
/// 严格纯多头股票策略：零期货、零债券、零 ETF、零择时。
#[derive(StrategyParams)]
struct Params {
    #[param(default = 50, range = 5..=300, desc = "每子桶目标持仓标的数")]
    top_k: usize,
    #[param(default = 150, range = 5..=1000, desc = "换手缓冲带排名上限（保留当前到期子桶内老仓）")]
    hold_buffer_k: usize,
    #[param(default = 5, range = 1..=20, desc = "错峰分桶数与滚动周期（交易日）")]
    rebalance_days: usize,
    #[param(default = 20, range = 5..=100, desc = "单一申万一级行业数量占比上限（%）")]
    max_sector_pct: usize,
    #[param(default = 300, range = 50..=2000, desc = "单票目标权重上限（万分比 bps）")]
    max_single_weight_bps: i32,
    #[param(default = 9700, range = 1000..=9900, desc = "组合总目标仓位上限（万分比 bps）")]
    max_total_weight_bps: i32,
    #[param(default = 3000, range = 0..=50000, desc = "20日日均成交额流动性下限（万元）")]
    min_avg_amount_wan: i64,
    #[param(default = 20, range = 0..=500, desc = "前一日流通市值下限（亿元）")]
    min_circ_cap_yi: i64,
    #[param(default = 60, range = 0..=500, desc = "最短上市天数过滤")]
    min_list_days: i32,
    #[param(default = true, desc = "是否剔除科创板标的")]
    exclude_star: bool,
    #[param(default = 15, range = 0..=200, desc = "权重偏离调仓死区（万分比 bps）")]
    deadband_bps: i32,
    #[param(default = 60, range = 0..=500, desc = "三段式调仓双侧交易成本安全垫（万分比 bps）")]
    cost_buffer_bps: i32,
    #[param(
        default = "EQUAL",
        choices = ["EQUAL", "INV_VOL"],
        desc = "单子桶配权模式（EQUAL 等权 / INV_VOL 21日反波动率）"
    )]
    weight_mode: String,
}

struct Csi300AirStaggered {
    topk_cfg: TopKBufferConfig,
    pool_filter: PoolFilter,
    allocator: WeightAllocator,
    book: TrancheBook,
    executor: ThreePassExecutor,
    max_single_weight_bps: i32,
    max_total_weight_bps: i32,
}

impl Default for Csi300AirStaggered {
    fn default() -> Self {
        Self {
            topk_cfg: TopKBufferConfig::new(50, 150, 20),
            pool_filter: PoolFilter::default(),
            allocator: WeightAllocator::equal(),
            book: TrancheBook::new(5),
            executor: ThreePassExecutor::new(),
            max_single_weight_bps: 300,
            max_total_weight_bps: 9700,
        }
    }
}

/// 将单票权重截断在 `cap_bps` 以内；若有截断溢出且存在未触顶标的，则按比例向未触顶标的再分配，
/// 全程采用整数向下取整确保总权重严格不超过原始总权重。
fn apply_single_weight_cap(
    weights: &BTreeMap<Symbol, i32>,
    cap_bps: i32,
    max_total_bps: i32,
) -> BTreeMap<Symbol, i32> {
    if weights.is_empty() || cap_bps <= 0 {
        return BTreeMap::new();
    }
    let orig_sum: i64 = weights.values().map(|&w| i64::from(w.max(0))).sum();
    let target_sum = orig_sum.min(i64::from(max_total_bps));
    let mut out: BTreeMap<Symbol, i32> = weights
        .iter()
        .filter(|&(_, &w)| w > 0)
        .map(|(&s, &w)| (s, w.min(cap_bps)))
        .collect();

    for _ in 0..8 {
        let cur_sum: i64 = out.values().map(|&w| i64::from(w)).sum();
        let deficit = target_sum - cur_sum;
        if deficit <= 0 {
            break;
        }
        let room_sum: i64 = out
            .values()
            .map(|&w| i64::from((cap_bps - w).max(0)))
            .sum();
        if room_sum <= 0 {
            break;
        }
        let mut added: i64 = 0;
        for w in out.values_mut() {
            let room = i64::from((cap_bps - *w).max(0));
            if room == 0 {
                continue;
            }
            let inc = ((i128::from(deficit) * i128::from(room)) / i128::from(room_sum))
                .min(i128::from(room)) as i32;
            if inc > 0 {
                *w += inc;
                added += i64::from(inc);
            }
        }
        if added == 0 {
            break;
        }
    }
    out.retain(|_, w| *w > 0);
    out
}

impl Strategy for Csi300AirStaggered {
    type Params = Params;

    fn metadata(&self) -> StrategyMeta {
        StrategyMeta {
            name: "csi300_air_staggered".into(),
            version: "1.0.0".into(),
            description: "Ridgeford CSI300 Air-Enhanced v1 纯股票5日分桶滚动策略（ABI v6，零期货零债券零ETF零择时）"
                .into(),
        }
    }

    fn init(&mut self, ctx: &mut InitContext<'_>, params: Self::Params) -> StrategyResult<()> {
        if params.hold_buffer_k < params.top_k {
            return Err(format!(
                "hold_buffer_k ({}) must be >= top_k ({})",
                params.hold_buffer_k, params.top_k
            ));
        }

        let topk_cfg =
            TopKBufferConfig::new(params.top_k, params.hold_buffer_k, params.max_sector_pct);
        topk_cfg.validate()?;

        let mut pool_filter = PoolFilter::default()
            .with_security_type(Some(SecurityType::Stock))
            .with_min_list_days(params.min_list_days)
            .with_exclude_star(params.exclude_star)
            .with_exclude_st(true)
            .with_exclude_suspended(true);

        if params.min_avg_amount_wan > 0 {
            let yuan = params
                .min_avg_amount_wan
                .checked_mul(10_000)
                .ok_or_else(|| "min_avg_amount_wan overflow".to_owned())?;
            pool_filter = pool_filter
                .with_min_avg_amount(Money::cny_yuan(yuan))
                .with_avg_amount_window(20, 10);
        }

        if params.min_circ_cap_yi > 0 {
            let yuan = params
                .min_circ_cap_yi
                .checked_mul(100_000_000)
                .ok_or_else(|| "min_circ_cap_yi overflow".to_owned())?;
            pool_filter = pool_filter.with_min_circ_cap(Money::cny_yuan(yuan));
        }
        pool_filter.validate()?;

        let allocator = match params.weight_mode.as_str() {
            "INV_VOL" => WeightAllocator::inv_vol(21),
            _ => WeightAllocator::equal(),
        };

        let executor = ThreePassExecutor::new()
            .with_stock_deadband(Deadband::Bps(params.deadband_bps))
            .with_skip_deadband_on_entry(true)
            .with_max_total_weight_bps(params.max_total_weight_bps)
            .with_cost_buffer_bps(params.cost_buffer_bps)
            .with_order_type(OrderType::Market)
            .with_tag("csi300_air_v1");

        self.topk_cfg = topk_cfg;
        self.pool_filter = pool_filter;
        self.allocator = allocator;
        self.book = TrancheBook::new(params.rebalance_days);
        self.executor = executor;
        self.max_single_weight_bps = params.max_single_weight_bps;
        self.max_total_weight_bps = params.max_total_weight_bps;

        ctx.info(&format!(
            "csi300_air_staggered init: top_k={}, buffer_k={}, buckets={}, max_sec={}%, max_single={}bps, max_total={}bps, min_amt={}w, min_cap={}y, mode={}",
            params.top_k,
            params.hold_buffer_k,
            params.rebalance_days,
            params.max_sector_pct,
            params.max_single_weight_bps,
            params.max_total_weight_bps,
            params.min_avg_amount_wan,
            params.min_circ_cap_yi,
            params.weight_mode
        ));
        Ok(())
    }

    fn on_bar_open(&mut self, ctx: &mut BarOpenContext<'_>) -> StrategyResult<()> {
        // 首日缺少 T-1 因子截面，跳过
        if ctx.trade_day_index() == 0 {
            return Ok(());
        }

        let ranked = ranked_factor_symbols(ctx.factors("alpha"));
        if ranked.is_empty() {
            return Ok(());
        }

        // 扫描锁仓标的（停牌 / 跌停封板 / T+1 锁定）
        let locked = LockedPositions::scan(ctx, Some(SecurityType::Stock))?;

        // 仅将当前即将到期的子桶标的传入缓冲带，实现 5 桶错峰每日轮换 1 桶
        let expiring_slot_held = self.book.current_slot_symbols();

        let sel = select_topk_with_buffer(
            ctx,
            &ranked,
            &expiring_slot_held,
            &locked.locked,
            &locked.locked_sector_counts,
            &self.pool_filter,
            &self.topk_cfg,
        )?;

        if sel.selected.is_empty() {
            return Ok(());
        }

        let raw_tranche =
            self.allocator
                .allocate_bps(ctx, &sel.selected, self.max_total_weight_bps)?;
        let capped_tranche = apply_single_weight_cap(
            &raw_tranche,
            self.max_single_weight_bps,
            self.max_total_weight_bps,
        );
        self.book.push_tranche(capped_tranche)?;

        // 融合 5 桶目标权重（剔除锁仓标的并扣减锁仓占比），再施一次单票权重硬上限
        let blended = self.book.target_weights_bps_with_locked(
            &locked.locked,
            locked.locked_bps,
            self.max_total_weight_bps,
        );
        let avail_bps = self
            .max_total_weight_bps
            .saturating_sub(locked.locked_bps.max(0))
            .max(0);
        let final_targets =
            apply_single_weight_cap(&blended, self.max_single_weight_bps, avail_bps);

        self.executor.execute(ctx, &final_targets)?;
        Ok(())
    }
}

#[cfg(not(test))]
qsuite_strategy_sdk::export_strategy!(Csi300AirStaggered);
