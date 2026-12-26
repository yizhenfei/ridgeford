use qsuite_strategy_sdk::*;
use std::collections::{BTreeMap, BTreeSet, VecDeque};

const BENCHMARK_INDEX: &str = "000300.SH";

/// Ridgeford 纯股票 5 日分桶滚动策略参数（ABI v6）。
/// 严格纯多头股票策略：零期货、零债券、零 ETF、零方向择时。
/// v1.2.0 新增参数默认全部关闭，与 v1.0.0 / v1.1.0（BT#1905）100% 向后兼容。
#[derive(StrategyParams)]
struct Params {
    #[param(default = 50, range = 5..=300, desc = "每子桶目标持仓标的数")]
    top_k: usize,
    #[param(default = 150, range = 5..=1000, desc = "换手缓冲带排名上限（保留当前到期子桶内老仓）")]
    hold_buffer_k: usize,
    #[param(default = 5, range = 1..=20, desc = "错峰分桶数与滚动周期（交易日）")]
    rebalance_days: usize,
    #[param(default = 20, range = 5..=100, desc = "单一申万一级行业数量占比上限（%，未启用行业配平时生效）")]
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
    #[param(
        default = 0,
        range = 0..=100,
        desc = "可选第二Alpha槽位alpha_b权重占比（%，0关闭；与alpha在权重空间净额轧差）"
    )]
    alpha_b_weight_pct: usize,
    #[param(
        default = false,
        desc = "是否按000300.SH成分股T-1流通市值权重进行申万一级行业配平"
    )]
    match_bench_sectors: bool,
    #[param(
        default = 0,
        range = 0..=2000,
        desc = "启用match_bench_sectors时的单行业相对基准软偏离上限（bps，0=精确配平）"
    )]
    sector_dev_bps: i32,
    #[param(
        default = 0,
        range = 0..=100,
        desc = "沪深300成分股核心锚定最低仓位占比（%，0=全市场自由空气指增；其余仓位保留全市场选股自由度）"
    )]
    bench_core_pct: usize,
    #[param(
        default = 0,
        range = 0..=250,
        desc = "因果个股反波动率加权回看窗口（交易日，0=沿用weight_mode默认等权；>0启用[0.5x,2.0x]夹紧反波加权）"
    )]
    inv_vol_lookback_days: usize,
    #[param(
        default = 0,
        range = 0..=50,
        desc = "组合级目标年化波动率（%，0=关闭满仓运行；仅用<=T-1历史波动率缩放总仓位，零方向择时）"
    )]
    target_vol_pct: usize,
    #[param(
        default = 20,
        range = 5..=120,
        desc = "目标波动率仓位管理的滚动已实现波动率回看窗口（交易日）"
    )]
    vol_lookback_days: usize,
    #[param(
        default = 40,
        range = 0..=100,
        desc = "启用目标波动率管理时的最低股票总仓位下限（%，占max_total_weight_bps）"
    )]
    min_exposure_pct: usize,
    #[param(
        default = 5,
        range = 0..=30,
        desc = "目标波动率仓位调整滞回死区（%，如5表示±5%仓位变化内不调仓以压制无效换手）"
    )]
    exposure_band_pct: usize,
}

struct Csi300AirStaggered {
    top_k: usize,
    hold_buffer_k: usize,
    max_sector_pct: usize,
    pool_filter: PoolFilter,
    allocator: WeightAllocator,
    book_a: TrancheBook,
    book_b: TrancheBook,
    executor: ThreePassExecutor,
    max_single_weight_bps: i32,
    max_total_weight_bps: i32,
    alpha_b_weight_pct: usize,
    match_bench_sectors: bool,
    sector_dev_bps: i32,
    bench_core_pct: usize,
    target_vol_pct: usize,
    vol_lookback_days: usize,
    min_exposure_pct: usize,
    exposure_band_pct: usize,
    current_exposure: f64,
    invested_ret_hist: VecDeque<f64>,
    sum_exposure: f64,
    exposure_days: usize,
    min_obs_exposure: f64,
}

impl Default for Csi300AirStaggered {
    fn default() -> Self {
        Self {
            top_k: 50,
            hold_buffer_k: 150,
            max_sector_pct: 20,
            pool_filter: PoolFilter::default(),
            allocator: WeightAllocator::equal(),
            book_a: TrancheBook::new(5),
            book_b: TrancheBook::new(5),
            executor: ThreePassExecutor::new(),
            max_single_weight_bps: 300,
            max_total_weight_bps: 9700,
            alpha_b_weight_pct: 0,
            match_bench_sectors: false,
            sector_dev_bps: 0,
            bench_core_pct: 0,
            target_vol_pct: 0,
            vol_lookback_days: 20,
            min_exposure_pct: 40,
            exposure_band_pct: 5,
            current_exposure: 1.0,
            invested_ret_hist: VecDeque::new(),
            sum_exposure: 0.0,
            exposure_days: 0,
            min_obs_exposure: 1.0,
        }
    }
}

fn sector_label(ctx: &BarOpenContext<'_>, sym: Symbol) -> String {
    ctx.industry(sym)
        .map(|ind| ind.sector_str().to_owned())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "__UNKNOWN__".to_owned())
}

/// 按 000300.SH 当日有效成分股的 T-1 流通市值计算申万一级行业权重（严格 Point-in-Time）。
fn compute_bench_sector_weights(
    ctx: &BarOpenContext<'_>,
    constituents: &[Symbol],
) -> BTreeMap<String, f64> {
    let mut sec_cap: BTreeMap<String, f64> = BTreeMap::new();
    let mut tot_cap = 0.0_f64;
    for &sym in constituents {
        let sec = sector_label(ctx, sym);
        let cap = ctx
            .share_capital(sym)
            .and_then(|sc| sc.prev_circulating_market_cap_opt())
            .map(|m| m.to_f64().max(0.0))
            .unwrap_or(0.0);
        if cap > 0.0 {
            *sec_cap.entry(sec).or_insert(0.0) += cap;
            tot_cap += cap;
        }
    }
    let mut weights = BTreeMap::new();
    if tot_cap <= 0.0 {
        return weights;
    }
    for (sec, cap) in sec_cap {
        let w = cap / tot_cap;
        if w > 0.0 {
            weights.insert(sec, w);
        }
    }
    weights
}

/// 将权重表按比例整数缩放至目标总额 `target_bps`（总和严格 `<= target_bps`）。
fn rescale_weights_to_bps(weights: &mut BTreeMap<Symbol, i32>, target_bps: i32) {
    if weights.is_empty() || target_bps <= 0 {
        weights.clear();
        return;
    }
    let sum: i128 = weights.values().map(|&w| i128::from(w.max(0))).sum();
    if sum <= 0 {
        weights.clear();
        return;
    }
    let target = i128::from(target_bps);
    for w in weights.values_mut() {
        *w = ((i128::from((*w).max(0)) * target) / sum) as i32;
    }
    weights.retain(|_, w| *w > 0);
}

/// 将单票权重截断在 `cap_bps` 以内；若有截断溢出且存在未触顶标的，则按比例向未触顶标的再分配，
/// 全程采用整数向下取整确保总权重严格不超过 `min(orig_sum, max_total_bps)`。
fn apply_single_weight_cap(
    weights: &BTreeMap<Symbol, i32>,
    cap_bps: i32,
    max_total_bps: i32,
) -> BTreeMap<Symbol, i32> {
    if weights.is_empty() || cap_bps <= 0 || max_total_bps <= 0 {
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

/// 将已分配权重按行业投影到 `[lo_bps, hi_bps]` 软偏离带内，同时尽量保持总权重等于 `budget_bps`。
fn project_sector_band(
    ctx: &BarOpenContext<'_>,
    weights: &BTreeMap<Symbol, i32>,
    bench_sec_weights: &BTreeMap<String, f64>,
    dev_bps: i32,
    budget_bps: i32,
) -> BTreeMap<Symbol, i32> {
    if weights.is_empty() || budget_bps <= 0 {
        return BTreeMap::new();
    }
    let dev_frac = f64::from(dev_bps) / 10_000.0;
    let mut by_sec: BTreeMap<String, Vec<(Symbol, i32)>> = BTreeMap::new();
    for (&sym, &w) in weights {
        if w > 0 {
            by_sec.entry(sector_label(ctx, sym)).or_default().push((sym, w));
        }
    }
    if by_sec.is_empty() {
        return BTreeMap::new();
    }

    let mut sec_cur: BTreeMap<String, f64> = BTreeMap::new();
    let mut sec_lo: BTreeMap<String, f64> = BTreeMap::new();
    let mut sec_hi: BTreeMap<String, f64> = BTreeMap::new();
    let budget_f = f64::from(budget_bps);

    for (sec, items) in &by_sec {
        let cur: f64 = items.iter().map(|&(_, w)| f64::from(w)).sum();
        let w_b = bench_sec_weights.get(sec).copied().unwrap_or(0.0);
        let lo = (w_b - dev_frac).max(0.0) * budget_f;
        let hi = (w_b + dev_frac).min(1.0) * budget_f;
        sec_cur.insert(sec.clone(), cur);
        sec_lo.insert(sec.clone(), lo);
        sec_hi.insert(sec.clone(), hi.max(lo));
    }

    // 迭代投影：先钳制上下界，再将残余差额在有空间的行业间按比例分配
    for _ in 0..10 {
        for (sec, cur) in sec_cur.iter_mut() {
            let lo = sec_lo[sec];
            let hi = sec_hi[sec];
            *cur = cur.clamp(lo, hi);
        }
        let sum: f64 = sec_cur.values().sum();
        let diff = budget_f - sum;
        if diff.abs() < 1.0 {
            break;
        }
        if diff > 0.0 {
            let room_sum: f64 = sec_cur
                .iter()
                .map(|(s, &c)| (sec_hi[s] - c).max(0.0))
                .sum();
            if room_sum <= 1e-6 {
                break;
            }
            for (s, c) in sec_cur.iter_mut() {
                let room = (sec_hi[s] - *c).max(0.0);
                if room > 0.0 {
                    *c += diff * (room / room_sum);
                }
            }
        } else {
            let need = -diff;
            let room_sum: f64 = sec_cur
                .iter()
                .map(|(s, &c)| (c - sec_lo[s]).max(0.0))
                .sum();
            if room_sum <= 1e-6 {
                break;
            }
            for (s, c) in sec_cur.iter_mut() {
                let room = (*c - sec_lo[s]).max(0.0);
                if room > 0.0 {
                    *c -= need * (room / room_sum);
                }
            }
        }
    }

    let mut out: BTreeMap<Symbol, i32> = BTreeMap::new();
    for (sec, items) in by_sec {
        let target_sec = sec_cur.get(&sec).copied().unwrap_or(0.0).max(0.0);
        let orig_sec: f64 = items.iter().map(|&(_, w)| f64::from(w)).sum();
        if target_sec <= 0.0 || orig_sec <= 0.0 {
            continue;
        }
        for (sym, w) in items {
            let scaled = (f64::from(w) * (target_sec / orig_sec)).floor() as i32;
            if scaled > 0 {
                out.insert(sym, scaled);
            }
        }
    }
    let out_sum: i64 = out.values().map(|&w| i64::from(w)).sum();
    if out_sum > i64::from(budget_bps) {
        rescale_weights_to_bps(&mut out, budget_bps);
    }
    out
}

impl Csi300AirStaggered {
    /// 构建单个子袖（Core 或 Air 或 全市场）的单期子桶目标权重。
    #[allow(clippy::too_many_arguments)]
    fn build_sleeve_tranche(
        &self,
        ctx: &BarOpenContext<'_>,
        ranked: &[Symbol],
        expiring_held: &BTreeSet<Symbol>,
        locked: &LockedPositions,
        extra_sector_counts: &BTreeMap<String, usize>,
        bench_sec_weights: &BTreeMap<String, f64>,
        sleeve_top_k: usize,
        sleeve_hold_k: usize,
        budget_bps: i32,
    ) -> StrategyResult<BTreeMap<Symbol, i32>> {
        if ranked.is_empty() || sleeve_top_k == 0 || budget_bps <= 0 {
            return Ok(BTreeMap::new());
        }

        // 模式 A：未启用行业配平（与 v1.0.0 完全一致）
        if !self.match_bench_sectors || bench_sec_weights.is_empty() {
            let cfg = TopKBufferConfig::new(
                sleeve_top_k,
                sleeve_hold_k.max(sleeve_top_k),
                self.max_sector_pct,
            );
            let mut locked_secs = locked.locked_sector_counts.clone();
            for (sec, &cnt) in extra_sector_counts {
                *locked_secs.entry(sec.clone()).or_insert(0) += cnt;
            }
            let sel = select_topk_with_buffer(
                ctx,
                ranked,
                expiring_held,
                &locked.locked,
                &locked_secs,
                &self.pool_filter,
                &cfg,
            )?;
            if sel.selected.is_empty() {
                return Ok(BTreeMap::new());
            }
            let raw = self.allocator.allocate_bps(ctx, &sel.selected, budget_bps)?;
            return Ok(apply_single_weight_cap(
                &raw,
                self.max_single_weight_bps,
                budget_bps,
            ));
        }

        // 将候选按申万一级行业分组（保持原排名顺序）
        let mut ranked_by_sec: BTreeMap<String, Vec<Symbol>> = BTreeMap::new();
        for &sym in ranked {
            ranked_by_sec
                .entry(sector_label(ctx, sym))
                .or_default()
                .push(sym);
        }
        let empty_sec: BTreeMap<String, usize> = BTreeMap::new();

        // 模式 B：精确基准行业配平（sector_dev_bps == 0）
        if self.sector_dev_bps == 0 {
            let mut slot_w: BTreeMap<Symbol, i32> = BTreeMap::new();
            for (sec, &w_sec) in bench_sec_weights {
                let Some(sec_ranked) = ranked_by_sec.get(sec) else {
                    continue;
                };
                if sec_ranked.is_empty() {
                    continue;
                }
                let sec_bps = (w_sec * f64::from(budget_bps)).round() as i32;
                if sec_bps <= 0 {
                    continue;
                }
                let k_sec = ((sleeve_top_k as f64) * w_sec).round().max(1.0) as usize;
                let hold_sec = ((sleeve_hold_k as f64) * w_sec)
                    .round()
                    .max((k_sec + 1) as f64) as usize;
                let cfg = TopKBufferConfig::new(k_sec, hold_sec, 100);
                let sel = select_topk_with_buffer(
                    ctx,
                    sec_ranked,
                    expiring_held,
                    &locked.locked,
                    &empty_sec,
                    &self.pool_filter,
                    &cfg,
                )?;
                if !sel.selected.is_empty() {
                    let sw = self.allocator.allocate_bps(ctx, &sel.selected, sec_bps)?;
                    for (sym, w) in sw {
                        if w > 0 {
                            *slot_w.entry(sym).or_insert(0) += w;
                        }
                    }
                }
            }
            if slot_w.is_empty() {
                return Ok(BTreeMap::new());
            }
            rescale_weights_to_bps(&mut slot_w, budget_bps);
            return Ok(apply_single_weight_cap(
                &slot_w,
                self.max_single_weight_bps,
                budget_bps,
            ));
        }

        // 模式 C：基准行业软偏离带配平（sector_dev_bps > 0）
        let dev_frac = f64::from(self.sector_dev_bps) / 10_000.0;
        let mut selected: Vec<Symbol> = Vec::with_capacity(sleeve_top_k);
        let mut selected_set: BTreeSet<Symbol> = BTreeSet::new();
        let mut sec_counts: BTreeMap<String, usize> = BTreeMap::new();

        // 第一步：为基准权重 > dev_frac 的重要行业锁定下限标的数 k_lo
        for (sec, &w_sec) in bench_sec_weights {
            let floor_w = (w_sec - dev_frac).max(0.0);
            if floor_w <= 0.0 {
                continue;
            }
            let Some(sec_ranked) = ranked_by_sec.get(sec) else {
                continue;
            };
            let k_lo = ((sleeve_top_k as f64) * floor_w).round().max(1.0) as usize;
            let hold_lo = ((sleeve_hold_k as f64) * floor_w)
                .round()
                .max((k_lo + 1) as f64) as usize;
            let cfg = TopKBufferConfig::new(k_lo, hold_lo, 100);
            let sel = select_topk_with_buffer(
                ctx,
                sec_ranked,
                expiring_held,
                &locked.locked,
                &empty_sec,
                &self.pool_filter,
                &cfg,
            )?;
            for sym in sel.selected {
                if selected.len() >= sleeve_top_k {
                    break;
                }
                if selected_set.insert(sym) {
                    selected.push(sym);
                    *sec_counts.entry(sec.clone()).or_insert(0) += 1;
                }
            }
        }

        // 第二步：从全候选按 Alpha 排名（优先留存缓冲带老仓）补齐至 sleeve_top_k，受单行业上限 k_hi 约束
        let phase = ctx.trading_phase();
        let mut eligible_buf: Vec<(Symbol, BarView, String)> =
            Vec::with_capacity(sleeve_hold_k + 32);
        let mut buffer_done = false;
        let k_hi_for = |sec: &str| -> usize {
            let w_b = bench_sec_weights.get(sec).copied().unwrap_or(0.0);
            let ceil_w = (w_b + dev_frac).min(1.0);
            ((sleeve_top_k as f64) * ceil_w).ceil().max(1.0) as usize
        };

        let flush_buffer = |eligible_buf: &[(Symbol, BarView, String)],
                            selected: &mut Vec<Symbol>,
                            selected_set: &mut BTreeSet<Symbol>,
                            sec_counts: &mut BTreeMap<String, usize>| {
            let cap = sleeve_hold_k.min(eligible_buf.len());
            for (esym, _, esec) in &eligible_buf[..cap] {
                if selected.len() >= sleeve_top_k {
                    break;
                }
                if selected_set.contains(esym) || !expiring_held.contains(esym) {
                    continue;
                }
                let cnt = sec_counts.get(esec).copied().unwrap_or(0);
                if cnt < k_hi_for(esec) {
                    selected_set.insert(*esym);
                    selected.push(*esym);
                    *sec_counts.entry(esec.clone()).or_insert(0) += 1;
                }
            }
            for (esym, ebar, esec) in eligible_buf {
                if selected.len() >= sleeve_top_k {
                    break;
                }
                if selected_set.contains(esym) || is_limit_up_locked(ebar, phase) {
                    continue;
                }
                let cnt = sec_counts.get(esec).copied().unwrap_or(0);
                if cnt < k_hi_for(esec) {
                    selected_set.insert(*esym);
                    selected.push(*esym);
                    *sec_counts.entry(esec.clone()).or_insert(0) += 1;
                }
            }
        };

        for &sym in ranked {
            if buffer_done && selected.len() >= sleeve_top_k {
                break;
            }
            if locked.locked.contains(&sym) || selected_set.contains(&sym) {
                continue;
            }
            let Some(bar) = self.pool_filter.check_eligible(ctx, sym) else {
                continue;
            };
            let sec = sector_label(ctx, sym);
            if !buffer_done {
                eligible_buf.push((sym, bar, sec));
                if eligible_buf.len() >= sleeve_hold_k {
                    buffer_done = true;
                    flush_buffer(
                        &eligible_buf,
                        &mut selected,
                        &mut selected_set,
                        &mut sec_counts,
                    );
                }
            } else if !is_limit_up_locked(&bar, phase) {
                let cnt = sec_counts.get(&sec).copied().unwrap_or(0);
                if cnt < k_hi_for(&sec) {
                    selected_set.insert(sym);
                    selected.push(sym);
                    *sec_counts.entry(sec).or_insert(0) += 1;
                }
            }
        }
        if !buffer_done {
            flush_buffer(
                &eligible_buf,
                &mut selected,
                &mut selected_set,
                &mut sec_counts,
            );
        }

        if selected.is_empty() {
            return Ok(BTreeMap::new());
        }
        let raw = self.allocator.allocate_bps(ctx, &selected, budget_bps)?;
        let projected =
            project_sector_band(ctx, &raw, bench_sec_weights, self.sector_dev_bps, budget_bps);
        Ok(apply_single_weight_cap(
            &projected,
            self.max_single_weight_bps,
            budget_bps,
        ))
    }

    /// 构建单路 Alpha 的单期子桶目标权重（支持 `bench_core_pct` 沪深 300 成分股核心锚定）。
    fn build_alpha_tranche(
        &self,
        ctx: &BarOpenContext<'_>,
        ranked: &[Symbol],
        expiring_held: &BTreeSet<Symbol>,
        locked: &LockedPositions,
        csi300_set: &BTreeSet<Symbol>,
        bench_sec_weights: &BTreeMap<String, f64>,
    ) -> StrategyResult<BTreeMap<Symbol, i32>> {
        let empty_extra: BTreeMap<String, usize> = BTreeMap::new();

        // 0% 锚定或缺少成分股列表：全市场自由空气指增
        if self.bench_core_pct == 0 || csi300_set.is_empty() {
            return self.build_sleeve_tranche(
                ctx,
                ranked,
                expiring_held,
                locked,
                &empty_extra,
                bench_sec_weights,
                self.top_k,
                self.hold_buffer_k,
                self.max_total_weight_bps,
            );
        }

        let ranked_core: Vec<Symbol> = ranked
            .iter()
            .copied()
            .filter(|s| csi300_set.contains(s))
            .collect();

        // 100% 锚定：纯沪深 300 成分股内增强
        if self.bench_core_pct >= 100 {
            return self.build_sleeve_tranche(
                ctx,
                &ranked_core,
                expiring_held,
                locked,
                &empty_extra,
                bench_sec_weights,
                self.top_k,
                self.hold_buffer_k,
                self.max_total_weight_bps,
            );
        }

        // 混合锚定：Core（沪深 300 成分股最低下限）+ Air（全市场剩余标的自由空气指增）
        let core_bps =
            ((i64::from(self.max_total_weight_bps) * (self.bench_core_pct as i64)) / 100) as i32;
        let air_bps = (self.max_total_weight_bps - core_bps).max(0);

        let core_k = ((self.top_k * self.bench_core_pct + 50) / 100)
            .max(1)
            .min(self.top_k.saturating_sub(1).max(1));
        let air_k = self.top_k.saturating_sub(core_k).max(1);
        let core_hold_k = ((self.hold_buffer_k * self.bench_core_pct + 50) / 100).max(core_k);
        let air_hold_k = self.hold_buffer_k.saturating_sub(core_hold_k).max(air_k);

        let core_w = self.build_sleeve_tranche(
            ctx,
            &ranked_core,
            expiring_held,
            locked,
            &empty_extra,
            bench_sec_weights,
            core_k,
            core_hold_k,
            core_bps,
        )?;

        let mut core_sec_counts: BTreeMap<String, usize> = BTreeMap::new();
        for &sym in core_w.keys() {
            *core_sec_counts.entry(sector_label(ctx, sym)).or_insert(0) += 1;
        }

        // Air 槽位保留全市场自由度（剔除已被 Core 选中的标的，允许高分沪深300成分股继续入选）
        let ranked_air: Vec<Symbol> = ranked
            .iter()
            .copied()
            .filter(|s| !core_w.contains_key(s))
            .collect();

        let core_used: i32 = core_w.values().copied().sum();
        let eff_air_bps = (self.max_total_weight_bps - core_used).max(air_bps);
        let eff_air_bps = eff_air_bps.min(self.max_total_weight_bps - core_used).max(0);

        let air_w = self.build_sleeve_tranche(
            ctx,
            &ranked_air,
            expiring_held,
            locked,
            &core_sec_counts,
            bench_sec_weights,
            air_k,
            air_hold_k,
            eff_air_bps,
        )?;

        let mut merged = core_w;
        for (sym, w) in air_w {
            if w > 0 {
                *merged.entry(sym).or_insert(0) += w;
            }
        }
        Ok(apply_single_weight_cap(
            &merged,
            self.max_single_weight_bps,
            self.max_total_weight_bps,
        ))
    }
}

impl Strategy for Csi300AirStaggered {
    type Params = Params;

    fn metadata(&self) -> StrategyMeta {
        StrategyMeta {
            name: "csi300_air_staggered".into(),
            version: "1.2.0".into(),
            description: "Ridgeford 绝对收益/空气指增纯股票5日分桶滚动策略（ABI v6，支持因果反波动率加权、组合级目标波动率仓位管理与双槽位净额轧差，零期货零债券零ETF零择时）"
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

        let allocator = if params.inv_vol_lookback_days > 0 {
            if params.inv_vol_lookback_days < 2 {
                return Err("inv_vol_lookback_days must be 0 or >= 2".to_owned());
            }
            let min_obs = (params.inv_vol_lookback_days / 2).clamp(2, 20);
            WeightAllocator::InvVol(InvVolConfig {
                lookback: params.inv_vol_lookback_days,
                min_obs,
                clip_min: 0.5,
                clip_max: 2.0,
                floor_sigma: 0.005,
            })
        } else {
            match params.weight_mode.as_str() {
                "INV_VOL" => WeightAllocator::inv_vol(21),
                _ => WeightAllocator::equal(),
            }
        };

        let executor = ThreePassExecutor::new()
            .with_stock_deadband(Deadband::Bps(params.deadband_bps))
            .with_skip_deadband_on_entry(true)
            .with_max_total_weight_bps(params.max_total_weight_bps)
            .with_cost_buffer_bps(params.cost_buffer_bps)
            .with_order_type(OrderType::Market)
            .with_tag("csi300_air_v1");

        self.top_k = params.top_k;
        self.hold_buffer_k = params.hold_buffer_k;
        self.max_sector_pct = params.max_sector_pct;
        self.pool_filter = pool_filter;
        self.allocator = allocator;
        self.book_a = TrancheBook::new(params.rebalance_days);
        self.book_b = TrancheBook::new(params.rebalance_days);
        self.executor = executor;
        self.max_single_weight_bps = params.max_single_weight_bps;
        self.max_total_weight_bps = params.max_total_weight_bps;
        self.alpha_b_weight_pct = params.alpha_b_weight_pct;
        self.match_bench_sectors = params.match_bench_sectors;
        self.sector_dev_bps = params.sector_dev_bps;
        self.bench_core_pct = params.bench_core_pct;
        self.target_vol_pct = params.target_vol_pct;
        self.vol_lookback_days = params.vol_lookback_days;
        self.min_exposure_pct = params.min_exposure_pct;
        self.exposure_band_pct = params.exposure_band_pct;
        self.current_exposure = 1.0;
        self.invested_ret_hist.clear();
        self.sum_exposure = 0.0;
        self.exposure_days = 0;
        self.min_obs_exposure = 1.0;

        ctx.info(&format!(
            "csi300_air_staggered v1.2.0 init: top_k={}, buffer_k={}, buckets={}, max_sec={}%, max_single={}bps, max_total={}bps, min_amt={}w, min_cap={}y, mode={}, inv_vol_lb={}d, target_vol={}%, vol_lb={}d, min_exp={}%, exp_band={}%, alpha_b_pct={}%, match_bench_sec={}, sec_dev={}bps, bench_core_pct={}%",
            params.top_k,
            params.hold_buffer_k,
            params.rebalance_days,
            params.max_sector_pct,
            params.max_single_weight_bps,
            params.max_total_weight_bps,
            params.min_avg_amount_wan,
            params.min_circ_cap_yi,
            params.weight_mode,
            params.inv_vol_lookback_days,
            params.target_vol_pct,
            params.vol_lookback_days,
            params.min_exposure_pct,
            params.exposure_band_pct,
            params.alpha_b_weight_pct,
            params.match_bench_sectors,
            params.sector_dev_bps,
            params.bench_core_pct
        ));
        Ok(())
    }

    fn on_bar_open(&mut self, ctx: &mut BarOpenContext<'_>) -> StrategyResult<()> {
        // 首日缺少 T-1 因子截面，跳过
        if ctx.trade_day_index() == 0 {
            return Ok(());
        }

        let ranked_a = ranked_factor_symbols(ctx.factors("alpha"));
        if ranked_a.is_empty() {
            return Ok(());
        }

        // 扫描锁仓标的（停牌 / 跌停封板 / T+1 锁定）
        let locked = LockedPositions::scan(ctx, Some(SecurityType::Stock))?;

        // 按需一次性拉取 000300.SH 当日成分股与申万一级行业流通市值权重
        let need_bench = self.match_bench_sectors || self.bench_core_pct > 0;
        let bench_cons: Vec<Symbol> = if need_bench {
            ctx.index_constituents(Symbol::from_str(BENCHMARK_INDEX))
                .to_vec()
        } else {
            Vec::new()
        };
        let csi300_set: BTreeSet<Symbol> = if self.bench_core_pct > 0 {
            bench_cons.iter().copied().collect()
        } else {
            BTreeSet::new()
        };
        let bench_sec_weights: BTreeMap<String, f64> = if self.match_bench_sectors {
            compute_bench_sector_weights(ctx, &bench_cons)
        } else {
            BTreeMap::new()
        };

        // 槽位 A：更新主账本
        let expiring_a = self.book_a.current_slot_symbols();
        let tranche_a = self.build_alpha_tranche(
            ctx,
            &ranked_a,
            &expiring_a,
            &locked,
            &csi300_set,
            &bench_sec_weights,
        )?;
        if !tranche_a.is_empty() {
            self.book_a.push_tranche(tranche_a)?;
        }

        // 槽位 B：当 alpha_b_weight_pct > 0 且存在 alpha_b 信号时，独立滚动并按权重空间净额轧差
        let ranked_b = if self.alpha_b_weight_pct > 0 {
            ranked_factor_symbols(ctx.factors("alpha_b"))
        } else {
            Vec::new()
        };
        let use_b = self.alpha_b_weight_pct > 0 && !ranked_b.is_empty();
        if use_b {
            let expiring_b = self.book_b.current_slot_symbols();
            let tranche_b = self.build_alpha_tranche(
                ctx,
                &ranked_b,
                &expiring_b,
                &locked,
                &csi300_set,
                &bench_sec_weights,
            )?;
            if !tranche_b.is_empty() {
                self.book_b.push_tranche(tranche_b)?;
            }
        }

        // 组合级极简目标波动率仓位管理（严格仅使用 <= T-1 已记录的满仓股票组合日收益率序列）
        let eff_max_total_bps = if self.target_vol_pct > 0 {
            if self.invested_ret_hist.len() >= self.vol_lookback_days {
                let rets: Vec<f64> = self.invested_ret_hist.iter().copied().collect();
                if let Some(realized_vol) = stats::realized_vol_annualized(&rets)
                    && realized_vol > 1e-6
                {
                    let target_vol = (self.target_vol_pct as f64) / 100.0;
                    let min_exp = (self.min_exposure_pct as f64) / 100.0;
                    let band = (self.exposure_band_pct as f64) / 100.0;
                    let raw_exp = (target_vol / realized_vol).clamp(min_exp, 1.0);
                    let hit_bound = (raw_exp <= min_exp + 1e-9
                        && self.current_exposure > min_exp + 1e-9)
                        || (raw_exp >= 1.0 - 1e-9 && self.current_exposure < 1.0 - 1e-9);
                    if (raw_exp - self.current_exposure).abs() >= band || hit_bound {
                        self.current_exposure = raw_exp;
                    }
                }
            }
            self.sum_exposure += self.current_exposure;
            self.exposure_days += 1;
            if self.current_exposure < self.min_obs_exposure {
                self.min_obs_exposure = self.current_exposure;
            }
            ((f64::from(self.max_total_weight_bps) * self.current_exposure).round() as i32)
                .clamp(0, self.max_total_weight_bps)
        } else {
            self.max_total_weight_bps
        };

        let avail_bps = eff_max_total_bps
            .saturating_sub(locked.locked_bps.max(0))
            .max(0);
        if avail_bps == 0 && self.target_vol_pct == 0 {
            return Ok(());
        }

        let final_targets = if avail_bps == 0 {
            BTreeMap::new()
        } else {
            let blended = if use_b && !self.book_b.is_empty() {
                let w_a = self.book_a.target_weights_bps();
                let w_b = self.book_b.target_weights_bps();
                let b_bps = (self.alpha_b_weight_pct as i32) * 100;
                let a_bps = 10_000 - b_bps;
                let mut netted = merge_weight_books_bps(&[(&w_a, a_bps), (&w_b, b_bps)], None)?;
                netted.retain(|sym, w| *w > 0 && !locked.locked.contains(sym));
                let sum: i64 = netted.values().map(|&w| i64::from(w)).sum();
                if sum > i64::from(avail_bps) {
                    rescale_weights_to_bps(&mut netted, avail_bps);
                }
                netted
            } else {
                if self.book_a.is_empty() {
                    return Ok(());
                }
                self.book_a.target_weights_bps_with_locked(
                    &locked.locked,
                    locked.locked_bps,
                    eff_max_total_bps,
                )
            };
            apply_single_weight_cap(&blended, self.max_single_weight_bps, avail_bps)
        };

        self.executor.execute(ctx, &final_targets)?;
        Ok(())
    }

    fn on_after_trading(&mut self, ctx: &mut AfterTradingContext<'_>) -> StrategyResult<()> {
        if self.target_vol_pct == 0 {
            return Ok(());
        }
        // 严格盘后记录当日满仓（100% 股票篮子）收益率，供次日 on_bar_open 因果计算滚动波动率，
        // 避免低仓位期间现金稀释账户波动率引发的仓位震荡反馈环。
        let mut weighted_ret = 0.0_f64;
        let mut weight_sum = 0.0_f64;
        for pos in ctx.positions() {
            if !pos.total_qty.is_positive() {
                continue;
            }
            let Some(bar) = ctx.bar(pos.symbol) else {
                continue;
            };
            if bar.trade_status != TradeStatus::Trading {
                continue;
            }
            let (Some(close), Some(pre_close)) = (bar.close_opt(), bar.pre_close_opt()) else {
                continue;
            };
            let (c, pc) = (close.raw(), pre_close.raw());
            if c <= 0 || pc <= 0 {
                continue;
            }
            let mv = pos.market_value.to_f64();
            if mv <= 0.0 || !mv.is_finite() {
                continue;
            }
            let r = (c - pc) as f64 / pc as f64;
            weighted_ret += mv * r;
            weight_sum += mv;
        }
        if weight_sum > 0.0 {
            let port_ret = weighted_ret / weight_sum;
            if port_ret.is_finite() {
                self.invested_ret_hist.push_back(port_ret);
                while self.invested_ret_hist.len() > self.vol_lookback_days {
                    self.invested_ret_hist.pop_front();
                }
            }
        }
        Ok(())
    }

    fn on_finish(&mut self, ctx: &mut FinishContext<'_>) -> StrategyResult<()> {
        if self.target_vol_pct > 0 && self.exposure_days > 0 {
            let mean_exp = self.sum_exposure / (self.exposure_days as f64);
            ctx.info(&format!(
                "vol_target summary: target_vol={}%, days={}, mean_exposure={:.2}%, min_exposure={:.2}%",
                self.target_vol_pct,
                self.exposure_days,
                mean_exp * 100.0,
                self.min_obs_exposure * 100.0
            ));
        }
        Ok(())
    }
}

#[cfg(not(test))]
qsuite_strategy_sdk::export_strategy!(Csi300AirStaggered);
