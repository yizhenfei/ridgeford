use qsuite_strategy_sdk::*;
use std::collections::{BTreeMap, VecDeque};

const IDX_CSI300: &str = "000300.SH";
const IDX_CSI500: &str = "000905.SH";
const INITIAL_MARGIN_RATE: f64 = 0.12;
const MIN_TRANSFER_YUAN: i64 = 500_000;
const BETA_SMOOTH_DAYS: usize = 5;

/// Ridgeford 绝对收益双子账户策略（ABI v6）：
/// - 股票子账户（0）：全市场 5 日错峰分桶高 Alpha 选股引擎（支持可选因果反波动率加权，零沪深 300 约束）；
/// - 期货子账户（1）：极简低参 CFFEX 股指期货（仅 IF / IC）部分对冲，含固定比例与因果滚动 2 因子非负 MinVar/Beta 模式、
///   保证金安全缓冲、双子账户现金平衡、到期前干净移仓换月及名义敞口漂移死区；
/// - 严格权益域内风控：零国债期货、零跨资产 ETF、零 dual_ma 趋势择时、零基差择时。
#[derive(StrategyParams)]
struct Params {
    #[param(default = 80, range = 10..=300, desc = "每子桶目标持仓股票数")]
    top_k: usize,
    #[param(default = 250, range = 10..=1000, desc = "换手缓冲带排名上限（保留到期子桶内老仓）")]
    hold_buffer_k: usize,
    #[param(default = 5, range = 1..=20, desc = "错峰分桶数与滚动周期（交易日）")]
    rebalance_days: usize,
    #[param(default = 20, range = 5..=100, desc = "单一申万一级行业数量占比上限（%）")]
    max_sector_pct: usize,
    #[param(default = 300, range = 50..=2000, desc = "单票目标权重上限（万分比 bps，占股票子账户）")]
    max_single_weight_bps: i32,
    #[param(default = 9700, range = 1000..=9900, desc = "股票子账户总目标仓位上限（万分比 bps）")]
    max_stock_weight_bps: i32,
    #[param(default = 3000, range = 0..=50000, desc = "20日日均成交额流动性下限（万元）")]
    min_avg_amount_wan: i64,
    #[param(default = 20, range = 0..=500, desc = "前一日流通市值下限（亿元）")]
    min_circ_cap_yi: i64,
    #[param(default = 60, range = 0..=500, desc = "最短上市天数过滤")]
    min_list_days: i32,
    #[param(default = true, desc = "是否剔除科创板标的")]
    exclude_star: bool,
    #[param(default = 15, range = 0..=200, desc = "股票权重偏离调仓死区（bps）")]
    deadband_bps: i32,
    #[param(default = 60, range = 0..=500, desc = "三段式股票调仓双侧交易成本安全垫（bps）")]
    cost_buffer_bps: i32,
    #[param(
        default = 0,
        range = 0..=250,
        desc = "因果个股反波动率加权回看窗口（交易日，0=等权，>0启用[0.5x,2.0x]夹紧反波加权）"
    )]
    inv_vol_lookback_days: usize,
    #[param(
        default = "FIXED",
        choices = ["FIXED", "MINVAR"],
        desc = "股指期货对冲权重模式（FIXED 固定 IF/IC 比例；MINVAR 因果滚动2因子非负Beta/MinVar对冲）"
    )]
    hedge_mode: String,
    #[param(
        default = 50,
        range = 0..=100,
        desc = "目标总对冲比例（%，FIXED下为占股票名义市值比例，MINVAR下为对组合2因子Beta的对冲比例）"
    )]
    hedge_ratio_pct: usize,
    #[param(
        default = 100,
        range = 0..=100,
        desc = "FIXED 模式下 IF 占比（%，100=纯IF，0=纯IC，50=50%IF+50%IC）"
    )]
    if_share_pct: usize,
    #[param(
        default = 60,
        range = 20..=250,
        desc = "MINVAR 模式下因果滚动 2 因子 Beta/协方差估计窗口（交易日，严格使用 <=T-1 历史数据）"
    )]
    beta_window_days: usize,
    #[param(
        default = 5,
        range = 0..=30,
        desc = "期货名义敞口漂移死区（%，相对目标名义敞口偏差超过该阈值才调仓以减少无谓换手）"
    )]
    hedge_deadband_pct: usize,
    #[param(
        default = 70,
        range = 20..=90,
        desc = "期货子账户开仓保证金占用上限（%，占期货子账户净值，留足安全缓冲防保证金穿仓）"
    )]
    fut_max_margin_pct: usize,
    #[param(
        default = 2000,
        range = 500..=5000,
        desc = "期货子账户目标资金占比（bps，占总资产，如2000表示20%期货/80%股票）"
    )]
    fut_target_share_bps: i32,
    #[param(
        default = 1500,
        range = 300..=4500,
        desc = "期货子账户最低资金占比触发线（bps，低于此值从股票子账户划转补足保证金缓冲）"
    )]
    fut_min_share_bps: i32,
    #[param(
        default = 2500,
        range = 800..=6000,
        desc = "期货子账户最高资金占比触发线（bps，高于此值将多余空闲现金回划股票子账户复利）"
    )]
    fut_max_share_bps: i32,
}

struct RidgefordAbsHedged {
    top_k: usize,
    hold_buffer_k: usize,
    max_sector_pct: usize,
    max_single_weight_bps: i32,
    max_stock_weight_bps: i32,
    pool_filter: PoolFilter,
    allocator: WeightAllocator,
    book: TrancheBook,
    executor: ThreePassExecutor,
    hedge_mode: String,
    hedge_ratio_pct: usize,
    if_share_pct: usize,
    beta_window_days: usize,
    hedge_deadband_pct: usize,
    fut_max_margin_pct: usize,
    fut_target_share_bps: i32,
    fut_min_share_bps: i32,
    fut_max_share_bps: i32,
    b_if_hist: VecDeque<f64>,
    b_ic_hist: VecDeque<f64>,
    // 诊断遥测
    hedge_days: usize,
    sum_if_ratio: f64,
    sum_ic_ratio: f64,
    sum_b_if: f64,
    sum_b_ic: f64,
    beta_obs_days: usize,
    peak_margin_util: f64,
    sum_margin_util: f64,
    rolls: usize,
    transfers_to_fut: usize,
    transfers_to_stock: usize,
    total_xfer_to_fut_yuan: f64,
    total_xfer_to_stock_yuan: f64,
    spot_hedge_theo_pnl_yuan: f64,
    stock_turnover_yuan: f64,
    fut_turnover_yuan: f64,
    fut_commission_yuan: f64,
    sum_total_equity_yuan: f64,
    equity_days: usize,
}

impl Default for RidgefordAbsHedged {
    fn default() -> Self {
        Self {
            top_k: 80,
            hold_buffer_k: 250,
            max_sector_pct: 20,
            max_single_weight_bps: 300,
            max_stock_weight_bps: 9700,
            pool_filter: PoolFilter::default(),
            allocator: WeightAllocator::equal(),
            book: TrancheBook::new(5),
            executor: ThreePassExecutor::new(),
            hedge_mode: "FIXED".to_owned(),
            hedge_ratio_pct: 50,
            if_share_pct: 100,
            beta_window_days: 60,
            hedge_deadband_pct: 5,
            fut_max_margin_pct: 70,
            fut_target_share_bps: 2000,
            fut_min_share_bps: 1500,
            fut_max_share_bps: 2500,
            b_if_hist: VecDeque::new(),
            b_ic_hist: VecDeque::new(),
            hedge_days: 0,
            sum_if_ratio: 0.0,
            sum_ic_ratio: 0.0,
            sum_b_if: 0.0,
            sum_b_ic: 0.0,
            beta_obs_days: 0,
            peak_margin_util: 0.0,
            sum_margin_util: 0.0,
            rolls: 0,
            transfers_to_fut: 0,
            transfers_to_stock: 0,
            total_xfer_to_fut_yuan: 0.0,
            total_xfer_to_stock_yuan: 0.0,
            spot_hedge_theo_pnl_yuan: 0.0,
            stock_turnover_yuan: 0.0,
            fut_turnover_yuan: 0.0,
            fut_commission_yuan: 0.0,
            sum_total_equity_yuan: 0.0,
            equity_days: 0,
        }
    }
}

/// 将单票权重截断在 `cap_bps` 以内；若有溢出则按比例向未触顶标的再分配。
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

fn cny_mul_bps(m: Money, bps: i32) -> Money {
    if m.is_none() || bps <= 0 {
        return Money::zero(m.currency, m.scale);
    }
    let raw = ((i128::from(m.raw()) * i128::from(bps)) / 10_000) as i64;
    Money::from_raw(raw, m.currency, m.scale)
}

fn yuan_to_money_like(yuan: i64, template: Money) -> Money {
    let scale_factor = 10_i128.pow(u32::from(template.scale));
    let raw = (i128::from(yuan) * scale_factor) as i64;
    Money::from_raw(raw, template.currency, template.scale)
}

/// 严格因果（<= T-1 历史数据）估计当前股票篮子对 000300.SH (IF) 与 000905.SH (IC) 的 2 因子非负 MinVar Beta。
/// 求解 min_{b1>=0, b2>=0} Var(r_p - b1 * r_if - b2 * r_ic)，严格零前视。
fn estimate_nonneg_two_factor_betas(
    ctx: &BarOpenContext<'_>,
    stock_weights: &BTreeMap<Symbol, i32>,
    window: usize,
) -> Option<(f64, f64)> {
    if stock_weights.is_empty() || window < 10 {
        return None;
    }
    let idx_if = ctx.index_history(Symbol::from_str(IDX_CSI300), window);
    let idx_ic = ctx.index_history(Symbol::from_str(IDX_CSI500), window);
    if idx_if.len() < 15 || idx_ic.len() < 15 {
        return None;
    }

    // 按交易日对齐 IF 与 IC 指数日收益
    let mut if_ret_by_date: BTreeMap<i32, f64> = BTreeMap::new();
    for b in idx_if {
        let (c, pc) = (b.close.raw(), b.pre_close.raw());
        if !b.trade_date.is_none() && c > 0 && pc > 0 {
            if_ret_by_date.insert(b.trade_date.0, (c - pc) as f64 / pc as f64);
        }
    }
    let mut idx_dates: Vec<(i32, f64, f64)> = Vec::new();
    for b in idx_ic {
        let (c, pc) = (b.close.raw(), b.pre_close.raw());
        if !b.trade_date.is_none()
            && c > 0
            && pc > 0
            && let Some(&r_if) = if_ret_by_date.get(&b.trade_date.0)
        {
            idx_dates.push((b.trade_date.0, r_if, (c - pc) as f64 / pc as f64));
        }
    }
    if idx_dates.len() < 15 {
        return None;
    }

    // 聚合当前股票目标篮子在相同交易日上的加权历史日收益
    let mut port_num: BTreeMap<i32, f64> = BTreeMap::new();
    let mut port_den: BTreeMap<i32, f64> = BTreeMap::new();
    for (&sym, &w_bps) in stock_weights {
        if w_bps <= 0 {
            continue;
        }
        let wf = f64::from(w_bps);
        let bars = ctx.history(sym, window, AdjustMode::Forward);
        for b in bars {
            if b.trade_status != TradeStatus::Trading || b.trade_date.is_none() {
                continue;
            }
            let (c, pc) = (b.close.raw(), b.pre_close.raw());
            if c > 0 && pc > 0 {
                let r = (c - pc) as f64 / pc as f64;
                *port_num.entry(b.trade_date.0).or_insert(0.0) += wf * r;
                *port_den.entry(b.trade_date.0).or_insert(0.0) += wf;
            }
        }
    }

    let mut rp_vec: Vec<f64> = Vec::with_capacity(idx_dates.len());
    let mut r1_vec: Vec<f64> = Vec::with_capacity(idx_dates.len());
    let mut r2_vec: Vec<f64> = Vec::with_capacity(idx_dates.len());
    for (d, r1, r2) in idx_dates {
        if let (Some(&num), Some(&den)) = (port_num.get(&d), port_den.get(&d))
            && den > 0.0
        {
            let rp = num / den;
            if rp.is_finite() && r1.is_finite() && r2.is_finite() {
                rp_vec.push(rp);
                r1_vec.push(r1);
                r2_vec.push(r2);
            }
        }
    }
    let n = rp_vec.len();
    if n < 15 {
        return None;
    }

    let nf = n as f64;
    let mp = rp_vec.iter().sum::<f64>() / nf;
    let m1 = r1_vec.iter().sum::<f64>() / nf;
    let m2 = r2_vec.iter().sum::<f64>() / nf;

    let (mut s11, mut s22, mut s12, mut sp1, mut sp2) = (0.0_f64, 0.0_f64, 0.0_f64, 0.0_f64, 0.0_f64);
    for i in 0..n {
        let dp = rp_vec[i] - mp;
        let d1 = r1_vec[i] - m1;
        let d2 = r2_vec[i] - m2;
        s11 += d1 * d1;
        s22 += d2 * d2;
        s12 += d1 * d2;
        sp1 += dp * d1;
        sp2 += dp * d2;
    }
    if s11 <= 1e-12 || s22 <= 1e-12 {
        return None;
    }

    // 目标函数等价于最大化 J(b1, b2) = 2*(b1*sp1 + b2*sp2) - (b1^2*s11 + 2*b1*b2*s12 + b2^2*s22)
    let score = |b1: f64, b2: f64| -> f64 {
        2.0 * (b1 * sp1 + b2 * sp2) - (b1 * b1 * s11 + 2.0 * b1 * b2 * s12 + b2 * b2 * s22)
    };

    let det = s11 * s22 - s12 * s12;
    if det > 1e-12 * s11 * s22 {
        let u1 = (s22 * sp1 - s12 * sp2) / det;
        let u2 = (s11 * sp2 - s12 * sp1) / det;
        if u1 >= 0.0 && u2 >= 0.0 && u1.is_finite() && u2.is_finite() {
            return Some((u1.clamp(0.0, 1.5), u2.clamp(0.0, 1.5)));
        }
    }

    // KKT 边界解：仅 IF、仅 IC 或 (0, 0)
    let cands = [
        ((sp1 / s11).clamp(0.0, 1.5), 0.0),
        (0.0, (sp2 / s22).clamp(0.0, 1.5)),
        (0.0, 0.0),
    ];
    let mut best = cands[2];
    let mut best_sc = score(best.0, best.1);
    for cand in cands {
        let sc = score(cand.0, cand.1);
        if sc > best_sc {
            best_sc = sc;
            best = cand;
        }
    }
    Some(best)
}

fn is_future_buy_blocked(fbar: &FutureBarOpenView) -> bool {
    if let (Some(open), Some(lu)) = (fbar.open_opt(), fbar.limit_up_opt()) {
        return open.currency == lu.currency && open.checked_ge(lu).unwrap_or(false);
    }
    false
}

fn is_future_sell_blocked(fbar: &FutureBarOpenView) -> bool {
    if let (Some(open), Some(ld)) = (fbar.open_opt(), fbar.limit_down_opt()) {
        return open.currency == ld.currency && open.checked_le(ld).unwrap_or(false);
    }
    false
}

/// 执行单条股指期货空头腿调仓（含名义敞口漂移死区、涨跌停开盘保护与保证金上限保护）。
#[allow(clippy::too_many_arguments)]
fn execute_short_leg(
    ctx: &mut BarOpenContext<'_>,
    dom: Symbol,
    target_notional: f64,
    deadband_pct: usize,
    rolled: bool,
    avail_margin_cap: f64,
    today: DateInt,
) -> (f64, f64) {
    let (Some(info), Some(fbar)) = (ctx.future_info(dom), ctx.future_bar(dom)) else {
        return (0.0, 0.0);
    };
    if !info.delist_date.is_none() && today >= info.delist_date {
        return (0.0, 0.0);
    }
    let Some(px) = fbar.open_opt().or_else(|| fbar.pre_settle_opt()) else {
        return (0.0, 0.0);
    };
    let c_notional = px.to_f64() * f64::from(info.multiplier);
    if c_notional <= 0.0 || !c_notional.is_finite() {
        return (0.0, 0.0);
    }

    let raw_lots = if target_notional > 0.0 {
        (target_notional / c_notional).round() as i64
    } else {
        0
    };
    let max_safe_lots = if avail_margin_cap > 0.0 {
        (avail_margin_cap / (c_notional * INITIAL_MARGIN_RATE)).floor() as i64
    } else {
        0
    };
    let target_lots = raw_lots.clamp(0, max_safe_lots.max(0));

    let cur_lots = ctx
        .future_position(1, dom, PositionSide::Short)
        .map_or(0, |p| p.total_qty.to_whole_shares().unwrap_or(0));

    let buy_blocked = is_future_buy_blocked(&fbar);
    let sell_blocked = is_future_sell_blocked(&fbar);

    let eff_lots = if target_lots == 0 {
        if cur_lots > 0 && !buy_blocked {
            let _ = ctx.order_future_target_lots(1, dom, PositionSide::Short, 0, OrderType::Market);
            0
        } else {
            cur_lots
        }
    } else {
        let cur_notional = (cur_lots as f64) * c_notional;
        let drift_thresh = target_notional * (deadband_pct as f64 / 100.0);
        let need_rebal = rolled
            || cur_lots == 0
            || (target_lots != cur_lots && (target_notional - cur_notional).abs() >= drift_thresh);
        let blocked = (target_lots > cur_lots && sell_blocked)
            || (target_lots < cur_lots && buy_blocked);
        if need_rebal && !blocked {
            let _ = ctx.order_future_target_lots(
                1,
                dom,
                PositionSide::Short,
                target_lots,
                OrderType::Market,
            );
            target_lots
        } else {
            cur_lots
        }
    };

    let actual_notional = (eff_lots as f64) * c_notional;
    (actual_notional, actual_notional * INITIAL_MARGIN_RATE)
}

impl Strategy for RidgefordAbsHedged {
    type Params = Params;

    fn metadata(&self) -> StrategyMeta {
        StrategyMeta {
            name: "ridgeford_abs_hedged".into(),
            version: "1.0.1".into(),
            description: "Ridgeford 绝对收益多因子股票+极简低参股指期货（IF/IC）部分对冲策略（ABI v6，零国债零ETF零趋势择时）"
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
        if params.fut_min_share_bps > params.fut_target_share_bps
            || params.fut_target_share_bps > params.fut_max_share_bps
        {
            return Err(
                "require fut_min_share_bps <= fut_target_share_bps <= fut_max_share_bps".to_owned(),
            );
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
            WeightAllocator::equal()
        };

        let executor = ThreePassExecutor::new()
            .with_stock_deadband(Deadband::Bps(params.deadband_bps))
            .with_skip_deadband_on_entry(true)
            .with_max_total_weight_bps(params.max_stock_weight_bps)
            .with_cost_buffer_bps(params.cost_buffer_bps)
            .with_order_type(OrderType::Market)
            .with_tag("ridgeford_abs");

        self.top_k = params.top_k;
        self.hold_buffer_k = params.hold_buffer_k;
        self.max_sector_pct = params.max_sector_pct;
        self.max_single_weight_bps = params.max_single_weight_bps;
        self.max_stock_weight_bps = params.max_stock_weight_bps;
        self.pool_filter = pool_filter;
        self.allocator = allocator;
        self.book = TrancheBook::new(params.rebalance_days);
        self.executor = executor;
        self.hedge_mode = params.hedge_mode;
        self.hedge_ratio_pct = params.hedge_ratio_pct;
        self.if_share_pct = params.if_share_pct;
        self.beta_window_days = params.beta_window_days;
        self.hedge_deadband_pct = params.hedge_deadband_pct;
        self.fut_max_margin_pct = params.fut_max_margin_pct;
        self.fut_target_share_bps = params.fut_target_share_bps;
        self.fut_min_share_bps = params.fut_min_share_bps;
        self.fut_max_share_bps = params.fut_max_share_bps;
        self.b_if_hist.clear();
        self.b_ic_hist.clear();
        self.hedge_days = 0;
        self.sum_if_ratio = 0.0;
        self.sum_ic_ratio = 0.0;
        self.sum_b_if = 0.0;
        self.sum_b_ic = 0.0;
        self.beta_obs_days = 0;
        self.peak_margin_util = 0.0;
        self.sum_margin_util = 0.0;
        self.rolls = 0;
        self.transfers_to_fut = 0;
        self.transfers_to_stock = 0;
        self.total_xfer_to_fut_yuan = 0.0;
        self.total_xfer_to_stock_yuan = 0.0;
        self.spot_hedge_theo_pnl_yuan = 0.0;
        self.stock_turnover_yuan = 0.0;
        self.fut_turnover_yuan = 0.0;
        self.fut_commission_yuan = 0.0;
        self.sum_total_equity_yuan = 0.0;
        self.equity_days = 0;

        ctx.info(&format!(
            "ridgeford_abs_hedged v1.0.1 init: top_k={}, buf={}, buckets={}, inv_vol={}d, mode={}, hedge={}%, if_share={}%, beta_win={}d, db={}%, fut_margin_cap={}%, fut_share={}/{}/{}bps",
            self.top_k,
            self.hold_buffer_k,
            params.rebalance_days,
            params.inv_vol_lookback_days,
            self.hedge_mode,
            self.hedge_ratio_pct,
            self.if_share_pct,
            self.beta_window_days,
            self.hedge_deadband_pct,
            self.fut_max_margin_pct,
            self.fut_min_share_bps,
            self.fut_target_share_bps,
            self.fut_max_share_bps
        ));
        Ok(())
    }

    fn on_bar_open(&mut self, ctx: &mut BarOpenContext<'_>) -> StrategyResult<()> {
        if ctx.trade_day_index() == 0 {
            return Ok(());
        }
        let ranked = ranked_factor_symbols(ctx.factors("alpha"));
        if ranked.is_empty() {
            return Ok(());
        }

        let sps = ctx.subportfolios();
        let has_fut_sub = sps.len() >= 2
            && sps[0].kind == SubPortfolioKind::Stock
            && sps[1].kind == SubPortfolioKind::IndexFutures;

        // 1. 双子账户资金动态平衡（保障期货保证金安全垫，并把期货超额浮盈回划股票复利）
        let mut fut_needs_cash = false;
        if has_fut_sub && self.hedge_ratio_pct > 0 {
            let total_eq = ctx.account().total_equity;
            let stock_sub = ctx.subportfolios()[0];
            let fut_sub = ctx.subportfolios()[1];
            let min_transfer = yuan_to_money_like(MIN_TRANSFER_YUAN, total_eq);
            let target_fut_eq = cny_mul_bps(total_eq, self.fut_target_share_bps);
            let min_fut_eq = cny_mul_bps(total_eq, self.fut_min_share_bps);
            let max_fut_eq = cny_mul_bps(total_eq, self.fut_max_share_bps);

            if !fut_sub.total_equity.is_none() && fut_sub.total_equity.raw() < min_fut_eq.raw() {
                fut_needs_cash = true;
                let need_raw = target_fut_eq.raw().saturating_sub(fut_sub.total_equity.raw());
                let stock_avail_raw = if stock_sub.available_cash.is_none() {
                    0
                } else {
                    ((i128::from(stock_sub.available_cash.raw()) * 85) / 100) as i64
                };
                let amt_raw = need_raw.min(stock_avail_raw).max(0);
                if amt_raw >= min_transfer.raw() {
                    let amt = Money::from_raw(amt_raw, total_eq.currency, total_eq.scale);
                    if ctx.transfer_cash(0, 1, amt).is_ok() {
                        self.transfers_to_fut += 1;
                        self.total_xfer_to_fut_yuan += amt.to_f64();
                    }
                }
            } else if !fut_sub.total_equity.is_none()
                && fut_sub.total_equity.raw() > max_fut_eq.raw()
            {
                let excess_raw = fut_sub.total_equity.raw().saturating_sub(target_fut_eq.raw());
                let margin_used = if fut_sub.margin_used.is_none() {
                    0
                } else {
                    fut_sub.margin_used.raw()
                };
                let fut_avail = if fut_sub.available_cash.is_none() {
                    0
                } else {
                    fut_sub.available_cash.raw()
                };
                // 期货账户至少保留 1.0x 已用保证金作为空闲现金安全垫
                let min_free_cash = margin_used;
                let transferable_raw = excess_raw
                    .min(fut_avail.saturating_sub(min_free_cash))
                    .max(0);
                if transferable_raw >= min_transfer.raw() {
                    let amt = Money::from_raw(transferable_raw, total_eq.currency, total_eq.scale);
                    if ctx.transfer_cash(1, 0, amt).is_ok() {
                        self.transfers_to_stock += 1;
                        self.total_xfer_to_stock_yuan += amt.to_f64();
                    }
                }
            }
        }

        // 2. 股票子账户（0）：全市场 5 桶错峰选股与三段式执行
        let total_eq = ctx.account().total_equity;
        let stock_budget_bps = if has_fut_sub && fut_needs_cash {
            self.max_stock_weight_bps.saturating_sub(500).max(5000)
        } else {
            self.max_stock_weight_bps
        };
        let locked = LockedPositions::scan(ctx, Some(SecurityType::Stock))?;
        let locked_sub_bps = if has_fut_sub {
            let sub_eq = ctx.subportfolios()[0].total_equity;
            if total_eq.is_positive() && sub_eq.is_positive() {
                ((i128::from(locked.locked_bps) * i128::from(total_eq.raw()))
                    / i128::from(sub_eq.raw()))
                    .clamp(0, i128::from(stock_budget_bps)) as i32
            } else {
                locked.locked_bps.clamp(0, stock_budget_bps)
            }
        } else {
            locked.locked_bps.clamp(0, stock_budget_bps)
        };

        let expiring = self.book.current_slot_symbols();
        let cfg = TopKBufferConfig::new(self.top_k, self.hold_buffer_k, self.max_sector_pct);
        let sel = select_topk_with_buffer(
            ctx,
            &ranked,
            &expiring,
            &locked.locked,
            &locked.locked_sector_counts,
            &self.pool_filter,
            &cfg,
        )?;
        if !sel.selected.is_empty() {
            let raw = self
                .allocator
                .allocate_bps(ctx, &sel.selected, self.max_stock_weight_bps)?;
            let capped = apply_single_weight_cap(
                &raw,
                self.max_single_weight_bps,
                self.max_stock_weight_bps,
            );
            if !capped.is_empty() {
                self.book.push_tranche(capped)?;
            }
        }
        if self.book.is_empty() {
            return Ok(());
        }

        let avail_bps = stock_budget_bps.saturating_sub(locked_sub_bps.max(0)).max(0);
        let stock_targets = if avail_bps > 0 {
            let raw_t = self.book.target_weights_bps_with_locked(
                &locked.locked,
                locked_sub_bps,
                stock_budget_bps,
            );
            apply_single_weight_cap(&raw_t, self.max_single_weight_bps, avail_bps)
        } else {
            BTreeMap::new()
        };

        if has_fut_sub {
            self.executor.execute_in(ctx, 0, &stock_targets)?;
        } else {
            self.executor.execute(ctx, &stock_targets)?;
        }

        // 3. 期货子账户（1）：极简低参 IF / IC 部分对冲
        if !has_fut_sub || self.hedge_ratio_pct == 0 {
            return Ok(());
        }

        let today = ctx.current_date();
        let if_dom = ctx.dominant_future(FutureProduct::If);
        let ic_dom = ctx.dominant_future(FutureProduct::Ic);

        // 先平仓到期/非主力合约与一切多余多单，确保移仓换月零穿仓
        let mut close_shorts: Vec<Symbol> = Vec::new();
        let mut close_longs: Vec<Symbol> = Vec::new();
        let allow_if = self.hedge_mode == "MINVAR" || self.if_share_pct > 0;
        let allow_ic = self.hedge_mode == "MINVAR" || self.if_share_pct < 100;
        for p in ctx.future_positions(1) {
            if !p.total_qty.is_positive() {
                continue;
            }
            let expiring = ctx
                .future_info(p.symbol)
                .is_some_and(|i| !i.delist_date.is_none() && today >= i.delist_date);
            if p.side == PositionSide::Short {
                let is_active_if = allow_if && Some(p.symbol) == if_dom;
                let is_active_ic = allow_ic && Some(p.symbol) == ic_dom;
                if expiring || (!is_active_if && !is_active_ic) {
                    close_shorts.push(p.symbol);
                }
            } else {
                close_longs.push(p.symbol);
            }
        }
        let mut rolled = false;
        for sym in close_shorts {
            let blocked = ctx
                .future_bar(sym)
                .is_some_and(|fb| is_future_buy_blocked(&fb));
            if !blocked {
                let _ =
                    ctx.order_future_target_lots(1, sym, PositionSide::Short, 0, OrderType::Market);
                rolled = true;
                self.rolls += 1;
            }
        }
        for sym in close_longs {
            let blocked = ctx
                .future_bar(sym)
                .is_some_and(|fb| is_future_sell_blocked(&fb));
            if !blocked {
                let _ =
                    ctx.order_future_target_lots(1, sym, PositionSide::Long, 0, OrderType::Market);
                self.rolls += 1;
            }
        }

        // 计算目标对冲名义敞口（以股票子账户目标持仓名义市值为基数）
        let stock_sub_eq = ctx.subportfolios()[0].total_equity.to_f64().max(0.0);
        let stock_notional = stock_sub_eq * (f64::from(stock_budget_bps) / 10_000.0);
        let fut_eq = ctx.subportfolios()[1].total_equity.to_f64().max(0.0);
        let total_margin_cap = fut_eq * (self.fut_max_margin_pct as f64 / 100.0);
        let ratio_f = (self.hedge_ratio_pct as f64) / 100.0;

        let (if_mult, ic_mult) = if self.hedge_mode == "MINVAR" {
            // 使用当前完整股票篮子（含锁仓近似，取 book.target_weights_bps()）估计严格因果 2 因子非负 Beta
            let full_basket = self.book.target_weights_bps();
            let (raw_if, raw_ic) =
                estimate_nonneg_two_factor_betas(ctx, &full_basket, self.beta_window_days)
                    .unwrap_or((0.35, 0.45));
            self.b_if_hist.push_back(raw_if);
            while self.b_if_hist.len() > BETA_SMOOTH_DAYS {
                self.b_if_hist.pop_front();
            }
            self.b_ic_hist.push_back(raw_ic);
            while self.b_ic_hist.len() > BETA_SMOOTH_DAYS {
                self.b_ic_hist.pop_front();
            }
            let b_if = self.b_if_hist.iter().sum::<f64>() / (self.b_if_hist.len() as f64);
            let b_ic = self.b_ic_hist.iter().sum::<f64>() / (self.b_ic_hist.len() as f64);
            self.sum_b_if += b_if;
            self.sum_b_ic += b_ic;
            self.beta_obs_days += 1;
            (ratio_f * b_if, ratio_f * b_ic)
        } else {
            let if_frac = (self.if_share_pct as f64) / 100.0;
            (ratio_f * if_frac, ratio_f * (1.0 - if_frac))
        };

        let mut used_margin = 0.0_f64;
        let mut act_if_notional = 0.0_f64;
        let mut act_ic_notional = 0.0_f64;

        if allow_if
            && let Some(dom) = if_dom
        {
            let (n, m) = execute_short_leg(
                ctx,
                dom,
                stock_notional * if_mult,
                self.hedge_deadband_pct,
                rolled,
                (total_margin_cap - used_margin).max(0.0),
                today,
            );
            act_if_notional = n;
            used_margin += m;
        }
        if allow_ic
            && let Some(dom) = ic_dom
        {
            let (n, m) = execute_short_leg(
                ctx,
                dom,
                stock_notional * ic_mult,
                self.hedge_deadband_pct,
                rolled,
                (total_margin_cap - used_margin).max(0.0),
                today,
            );
            act_ic_notional = n;
            used_margin += m;
        }

        if stock_notional > 0.0 {
            self.sum_if_ratio += act_if_notional / stock_notional;
            self.sum_ic_ratio += act_ic_notional / stock_notional;
            self.hedge_days += 1;
        }
        if fut_eq > 0.0 {
            let mu = used_margin / fut_eq;
            self.sum_margin_util += mu;
            if mu > self.peak_margin_util {
                self.peak_margin_util = mu;
            }
        }
        Ok(())
    }

    fn on_after_trading(&mut self, ctx: &mut AfterTradingContext<'_>) -> StrategyResult<()> {
        let tot_eq = ctx.account().total_equity.to_f64();
        if tot_eq > 0.0 && tot_eq.is_finite() {
            self.sum_total_equity_yuan += tot_eq;
            self.equity_days += 1;
        }
        for fill in ctx.today_fills() {
            let amt = fill.amount.to_f64().abs();
            if ctx.future_info(fill.symbol).is_some() {
                self.fut_turnover_yuan += amt;
                self.fut_commission_yuan += fill.commission.to_f64().abs();
            } else {
                self.stock_turnover_yuan += amt;
            }
        }
        let sps = ctx.subportfolios();
        if sps.len() >= 2 && sps[1].kind == SubPortfolioKind::IndexFutures {
            for p in ctx.future_positions(1) {
                if !p.total_qty.is_positive() || p.side != PositionSide::Short {
                    continue;
                }
                let Some(info) = ctx.future_info(p.symbol) else {
                    continue;
                };
                let Some(idx_sym) = info.underlying_index_opt() else {
                    continue;
                };
                let Some(ibar) = ctx.index_bar(idx_sym) else {
                    continue;
                };
                let (c, pc) = (ibar.close.raw(), ibar.pre_close.raw());
                if c <= 0 || pc <= 0 {
                    continue;
                }
                let idx_ret = (c - pc) as f64 / pc as f64;
                let ref_px = if !p.pre_settle.is_none() && p.pre_settle.is_positive() {
                    p.pre_settle.to_f64()
                } else {
                    p.last_price.to_f64()
                };
                let lots = p.total_qty.to_whole_shares().unwrap_or(0) as f64;
                let notional = lots * f64::from(p.multiplier) * ref_px;
                if notional > 0.0 && idx_ret.is_finite() {
                    self.spot_hedge_theo_pnl_yuan -= notional * idx_ret;
                }
            }
        }
        Ok(())
    }

    fn on_finish(&mut self, ctx: &mut FinishContext<'_>) -> StrategyResult<()> {
        if self.hedge_days > 0 {
            let d = self.hedge_days as f64;
            let mean_if = self.sum_if_ratio / d;
            let mean_ic = self.sum_ic_ratio / d;
            let mean_mu = self.sum_margin_util / d;
            let beta_msg = if self.beta_obs_days > 0 {
                let bd = self.beta_obs_days as f64;
                format!(
                    ", mean_beta_if={:.3}, mean_beta_ic={:.3}, mean_beta_sum={:.3}",
                    self.sum_b_if / bd,
                    self.sum_b_ic / bd,
                    (self.sum_b_if + self.sum_b_ic) / bd
                )
            } else {
                String::new()
            };
            ctx.info(&format!(
                "ridgeford_abs_hedged summary: mode={}, target_ratio={}%, days={}, mean_if_notional={:.2}%, mean_ic_notional={:.2}%, mean_total_hedge={:.2}%, mean_margin_util={:.2}%, peak_margin_util={:.2}%, rolls={}, xfer_to_fut={}, xfer_to_stock={}{}",
                self.hedge_mode,
                self.hedge_ratio_pct,
                self.hedge_days,
                mean_if * 100.0,
                mean_ic * 100.0,
                (mean_if + mean_ic) * 100.0,
                mean_mu * 100.0,
                self.peak_margin_util * 100.0,
                self.rolls,
                self.transfers_to_fut,
                self.transfers_to_stock,
                beta_msg
            ));
        }
        let sps = ctx.subportfolios();
        if sps.len() >= 2 && self.equity_days > 0 {
            let years = (self.equity_days as f64) / 252.0;
            let mean_eq = self.sum_total_equity_yuan / (self.equity_days as f64);
            let stock_to = if mean_eq > 0.0 && years > 0.0 {
                self.stock_turnover_yuan / mean_eq / years
            } else {
                0.0
            };
            let fut_to = if mean_eq > 0.0 && years > 0.0 {
                self.fut_turnover_yuan / mean_eq / years
            } else {
                0.0
            };
            let s0 = sps[0];
            let s1 = sps[1];
            let stock_net_pnl = (s0.total_equity.to_f64() - s0.initial_cash.to_f64())
                + self.total_xfer_to_fut_yuan
                - self.total_xfer_to_stock_yuan;
            let fut_net_pnl = (s1.total_equity.to_f64() - s1.initial_cash.to_f64())
                - self.total_xfer_to_fut_yuan
                + self.total_xfer_to_stock_yuan;
            let basis_roll_drag = fut_net_pnl - self.spot_hedge_theo_pnl_yuan;
            ctx.info(&format!(
                "ridgeford_abs_hedged pnl_breakdown: stock_net_pnl_wan={:.2}, fut_net_pnl_wan={:.2}, spot_hedge_theo_wan={:.2}, basis_roll_friction_wan={:.2}, fut_comm_wan={:.2}, stock_ann_to={:.2}x, fut_ann_to={:.2}x",
                stock_net_pnl / 10_000.0,
                fut_net_pnl / 10_000.0,
                self.spot_hedge_theo_pnl_yuan / 10_000.0,
                basis_roll_drag / 10_000.0,
                self.fut_commission_yuan / 10_000.0,
                stock_to,
                fut_to
            ));
        }
        Ok(())
    }
}

#[cfg(not(test))]
qsuite_strategy_sdk::export_strategy!(RidgefordAbsHedged);
