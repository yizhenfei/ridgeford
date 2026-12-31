use qsuite_strategy_sdk::*;
use std::collections::{BTreeMap, VecDeque};

use crate::risk_budget::RiskBudgetConfig;
use crate::universe_bucket::{BucketSnapshot, IDX_CSI1000, IDX_CSI300, IDX_CSI500, IDX_SSE50};

pub const BETA_SMOOTH_DAYS: usize = 5;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum HedgeModeKind {
    Fixed,
    ShrunkMinVar,
    ConstituentMatched,
}

impl HedgeModeKind {
    pub fn parse(s: &str) -> StrategyResult<Self> {
        match s {
            "FIXED" => Ok(Self::Fixed),
            "MINVAR" | "SHRUNK_MINVAR" => Ok(Self::ShrunkMinVar),
            "CONSTITUENT_MATCHED" => Ok(Self::ConstituentMatched),
            other => Err(format!("invalid hedge_mode: {other}")),
        }
    }
}

#[derive(Clone, Copy, Debug, Default)]
pub struct HedgeTarget {
    pub ih_notional_yuan: f64,
    pub if_notional_yuan: f64,
    pub ic_notional_yuan: f64,
    pub im_notional_yuan: f64,
    pub diag_beta_ih: f64,
    pub diag_beta_if: f64,
    pub diag_beta_ic: f64,
    pub diag_beta_im: f64,
    pub diag_net_exposure_est: f64,
    pub diag_eff_hedge_ratio: Option<f64>,
    pub diag_target_beta_saturated: bool,
    pub diag_net_beta_total_est: Option<f64>,
}

pub trait HedgeEngine {
    #[allow(clippy::too_many_arguments)]
    fn compute_target(
        &mut self,
        ctx: &BarOpenContext<'_>,
        stock_notional_yuan: f64,
        total_equity_yuan: f64,
        full_basket: &BTreeMap<Symbol, i32>,
        buckets: &BucketSnapshot,
        budget: &RiskBudgetConfig,
        dd_boost_pct: usize,
        im_tradable_today: bool,
    ) -> HedgeTarget;
}

/// 纯数学核心：按目标组合净 Beta 反推成分股统一对冲比例 h ∈ [0, 1]（严格零代理对冲）。
pub fn solve_target_net_beta_hedge_ratio(
    stock_notional_yuan: f64,
    total_equity_yuan: f64,
    gross_beta_stock: f64,
    hedgeable_beta_stock: f64,
    target_net_beta: f64,
    dd_boost_pct: usize,
) -> (f64, bool, f64) {
    let equity_scale = if total_equity_yuan > 1e-6 {
        (stock_notional_yuan / total_equity_yuan).clamp(0.0, 1.5)
    } else {
        1.0
    };
    let gross_beta_total = equity_scale * gross_beta_stock.max(0.0);
    let hedgeable_beta_total = equity_scale * hedgeable_beta_stock.max(0.0);
    if hedgeable_beta_total <= 1e-9 {
        return (0.0, gross_beta_total > target_net_beta + 1e-9, gross_beta_total);
    }
    let h_raw = (gross_beta_total - target_net_beta) / hedgeable_beta_total;
    let saturated = h_raw > 1.0 + 1e-9;
    let h_eff = (h_raw.clamp(0.0, 1.0) + (dd_boost_pct as f64) / 100.0).clamp(0.0, 1.0);
    let net_beta_total_est = (gross_beta_total - h_eff * hedgeable_beta_total).max(0.0);
    (h_eff, saturated, net_beta_total_est)
}

/// 纯数学核心：求解 2 因子非负最小二乘 min_{b1>=0, b2>=0} Var(rp - b1*r1 - b2*r2)。
pub fn solve_nonneg_two_factor_ols(
    rp: &[f64],
    r1: &[f64],
    r2: &[f64],
    max_beta: f64,
) -> Option<(f64, f64)> {
    let n = rp.len();
    if n < 15 || r1.len() != n || r2.len() != n {
        return None;
    }
    let nf = n as f64;
    let mp = rp.iter().sum::<f64>() / nf;
    let m1 = r1.iter().sum::<f64>() / nf;
    let m2 = r2.iter().sum::<f64>() / nf;
    let (mut s11, mut s22, mut s12, mut sp1, mut sp2) = (0.0, 0.0, 0.0, 0.0, 0.0);
    for i in 0..n {
        let dp = rp[i] - mp;
        let d1 = r1[i] - m1;
        let d2 = r2[i] - m2;
        s11 += d1 * d1;
        s22 += d2 * d2;
        s12 += d1 * d2;
        sp1 += dp * d1;
        sp2 += dp * d2;
    }
    if s11 <= 1e-12 || s22 <= 1e-12 {
        return None;
    }
    let score = |b1: f64, b2: f64| -> f64 {
        2.0 * (b1 * sp1 + b2 * sp2) - (b1 * b1 * s11 + 2.0 * b1 * b2 * s12 + b2 * b2 * s22)
    };
    let det = s11 * s22 - s12 * s12;
    if det > 1e-12 * s11 * s22 {
        let u1 = (s22 * sp1 - s12 * sp2) / det;
        let u2 = (s11 * sp2 - s12 * sp1) / det;
        if u1 >= 0.0 && u2 >= 0.0 && u1.is_finite() && u2.is_finite() {
            return Some((u1.clamp(0.0, max_beta), u2.clamp(0.0, max_beta)));
        }
    }
    let cands = [
        ((sp1 / s11).clamp(0.0, max_beta), 0.0),
        (0.0, (sp2 / s22).clamp(0.0, max_beta)),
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

/// 纯数学核心：单因子回归 Beta（VIF = 1.0）。
pub fn solve_single_factor_beta(rp: &[f64], rf: &[f64]) -> Option<f64> {
    let n = rp.len();
    if n < 15 || rf.len() != n {
        return None;
    }
    let nf = n as f64;
    let mp = rp.iter().sum::<f64>() / nf;
    let mf = rf.iter().sum::<f64>() / nf;
    let (mut cov, mut var_f) = (0.0, 0.0);
    for i in 0..n {
        let df = rf[i] - mf;
        cov += (rp[i] - mp) * df;
        var_f += df * df;
    }
    if var_f <= 1e-12 {
        return None;
    }
    let b = cov / var_f;
    b.is_finite().then_some(b)
}

/// 机制 A 纯收缩公式：`beta_shrunk = (1 - alpha_s) * beta_raw + alpha_s * beta_prior`。
pub fn shrink_two_factor_betas(
    raw: (f64, f64),
    prior_s_if: f64,
    beta_mkt: f64,
    alpha_s: f64,
) -> (f64, f64) {
    let a = alpha_s.clamp(0.0, 1.0);
    if a <= 0.0 {
        return (raw.0.clamp(0.0, 1.5), raw.1.clamp(0.0, 1.5));
    }
    let s_if = prior_s_if.clamp(0.0, 1.0);
    let s_ic = 1.0 - s_if;
    let bm = beta_mkt.clamp(0.60, 1.15);
    let p_if = bm * s_if;
    let p_ic = bm * s_ic;
    let b_if = ((1.0 - a) * raw.0 + a * p_if).clamp(0.0, 1.20);
    let b_ic = ((1.0 - a) * raw.1 + a * p_ic).clamp(0.0, 1.20);
    (b_if, b_ic)
}

fn aligned_basket_and_index_returns(
    ctx: &BarOpenContext<'_>,
    weights: &BTreeMap<Symbol, i32>,
    window: usize,
) -> (Vec<f64>, Vec<f64>, Vec<f64>) {
    if weights.is_empty() || window < 10 {
        return (Vec::new(), Vec::new(), Vec::new());
    }
    let idx_if = ctx.index_history(Symbol::from_str(IDX_CSI300), window);
    let idx_ic = ctx.index_history(Symbol::from_str(IDX_CSI500), window);
    if idx_if.len() < 15 || idx_ic.len() < 15 {
        return (Vec::new(), Vec::new(), Vec::new());
    }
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
        return (Vec::new(), Vec::new(), Vec::new());
    }

    let mut port_num: BTreeMap<i32, f64> = BTreeMap::new();
    let mut port_den: BTreeMap<i32, f64> = BTreeMap::new();
    for (&sym, &w_bps) in weights {
        if w_bps <= 0 {
            continue;
        }
        let wf = f64::from(w_bps);
        for b in ctx.history(sym, window, AdjustMode::Forward) {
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

    let mut rp_v = Vec::with_capacity(idx_dates.len());
    let mut r1_v = Vec::with_capacity(idx_dates.len());
    let mut r2_v = Vec::with_capacity(idx_dates.len());
    for (d, r1, r2) in idx_dates {
        if let (Some(&num), Some(&den)) = (port_num.get(&d), port_den.get(&d))
            && den > 0.0
        {
            let rp = num / den;
            if rp.is_finite() && r1.is_finite() && r2.is_finite() {
                rp_v.push(rp);
                r1_v.push(r1);
                r2_v.push(r2);
            }
        }
    }
    (rp_v, r1_v, r2_v)
}

fn aligned_subbasket_single_index(
    ctx: &BarOpenContext<'_>,
    weights: &BTreeMap<Symbol, i32>,
    index_code: &str,
    window: usize,
) -> (Vec<f64>, Vec<f64>) {
    if weights.is_empty() || window < 10 {
        return (Vec::new(), Vec::new());
    }
    let idx_bars = ctx.index_history(Symbol::from_str(index_code), window);
    if idx_bars.len() < 15 {
        return (Vec::new(), Vec::new());
    }
    let mut idx_dates = Vec::with_capacity(idx_bars.len());
    for b in idx_bars {
        let (c, pc) = (b.close.raw(), b.pre_close.raw());
        if !b.trade_date.is_none() && c > 0 && pc > 0 {
            idx_dates.push((b.trade_date.0, (c - pc) as f64 / pc as f64));
        }
    }
    let mut port_num: BTreeMap<i32, f64> = BTreeMap::new();
    let mut port_den: BTreeMap<i32, f64> = BTreeMap::new();
    for (&sym, &w_bps) in weights {
        if w_bps <= 0 {
            continue;
        }
        let wf = f64::from(w_bps);
        for b in ctx.history(sym, window, AdjustMode::Forward) {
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
    let mut rp_v = Vec::with_capacity(idx_dates.len());
    let mut rf_v = Vec::with_capacity(idx_dates.len());
    for (d, rf) in idx_dates {
        if let (Some(&num), Some(&den)) = (port_num.get(&d), port_den.get(&d))
            && den > 0.0
        {
            let rp = num / den;
            if rp.is_finite() && rf.is_finite() {
                rp_v.push(rp);
                rf_v.push(rf);
            }
        }
    }
    (rp_v, rf_v)
}

fn estimate_single_bucket_beta(
    ctx: &BarOpenContext<'_>,
    sub_map: &BTreeMap<Symbol, i32>,
    share: f64,
    idx_code: &str,
    window: usize,
    alpha_b: f64,
) -> f64 {
    if sub_map.len() >= 5 && share >= 0.03 {
        let (rp, rf) = aligned_subbasket_single_index(ctx, sub_map, idx_code, window);
        let emp = solve_single_factor_beta(&rp, &rf).unwrap_or(1.0);
        ((1.0 - alpha_b) * emp + alpha_b * 1.0).clamp(0.65, 1.20)
    } else {
        1.0
    }
}

fn push_sma(hist: &mut VecDeque<f64>, val: f64) -> f64 {
    hist.push_back(val);
    while hist.len() > BETA_SMOOTH_DAYS {
        hist.pop_front();
    }
    hist.iter().sum::<f64>() / (hist.len() as f64)
}

/// 1. 固定比例对冲引擎（FIXED，兼容旧模式，仅 IF/IC）。
pub struct FixedHedgeEngine {
    pub if_share_pct: usize,
}

impl HedgeEngine for FixedHedgeEngine {
    fn compute_target(
        &mut self,
        _ctx: &BarOpenContext<'_>,
        stock_notional_yuan: f64,
        _total_equity_yuan: f64,
        _full_basket: &BTreeMap<Symbol, i32>,
        _buckets: &BucketSnapshot,
        budget: &RiskBudgetConfig,
        dd_boost_pct: usize,
        _im_tradable_today: bool,
    ) -> HedgeTarget {
        let h = ((budget.hedge_ratio_pct + dd_boost_pct).min(100) as f64) / 100.0;
        let if_frac = (self.if_share_pct.min(100) as f64) / 100.0;
        HedgeTarget {
            ih_notional_yuan: 0.0,
            if_notional_yuan: stock_notional_yuan * h * if_frac,
            ic_notional_yuan: stock_notional_yuan * h * (1.0 - if_frac),
            im_notional_yuan: 0.0,
            diag_beta_ih: 0.0,
            diag_beta_if: if_frac,
            diag_beta_ic: 1.0 - if_frac,
            diag_beta_im: 0.0,
            diag_net_exposure_est: (1.0 - h).max(0.0),
            diag_eff_hedge_ratio: None,
            diag_target_beta_saturated: false,
            diag_net_beta_total_est: None,
        }
    }
}

/// 2. 机制 A：长窗因果 NNLS + 向 PIT 市值结构先验贝叶斯收缩（SHRUNK_MINVAR，兼容旧模式，仅 IF/IC）。
pub struct ShrunkMinVarHedgeEngine {
    pub beta_window_days: usize,
    pub beta_prior_shrink_pct: usize,
    b_if_hist: VecDeque<f64>,
    b_ic_hist: VecDeque<f64>,
}

impl ShrunkMinVarHedgeEngine {
    pub fn new(beta_window_days: usize, beta_prior_shrink_pct: usize) -> Self {
        Self {
            beta_window_days,
            beta_prior_shrink_pct,
            b_if_hist: VecDeque::new(),
            b_ic_hist: VecDeque::new(),
        }
    }
}

impl HedgeEngine for ShrunkMinVarHedgeEngine {
    fn compute_target(
        &mut self,
        ctx: &BarOpenContext<'_>,
        stock_notional_yuan: f64,
        _total_equity_yuan: f64,
        full_basket: &BTreeMap<Symbol, i32>,
        buckets: &BucketSnapshot,
        budget: &RiskBudgetConfig,
        dd_boost_pct: usize,
        _im_tradable_today: bool,
    ) -> HedgeTarget {
        let alpha_s = (self.beta_prior_shrink_pct.min(100) as f64) / 100.0;
        let shares = buckets.bucket_weight_shares_3(full_basket);
        let s_if = shares[0];

        let (rp, r_if, r_ic) =
            aligned_basket_and_index_returns(ctx, full_basket, self.beta_window_days);

        let max_raw_b = if alpha_s > 0.0 { 1.20 } else { 1.50 };
        let raw = solve_nonneg_two_factor_ols(&rp, &r_if, &r_ic, max_raw_b).unwrap_or((0.35, 0.45));

        let (cur_if, cur_ic) = if alpha_s > 0.0 {
            let comp_f: Vec<f64> = r_if
                .iter()
                .zip(r_ic.iter())
                .map(|(&f1, &f2)| s_if * f1 + (1.0 - s_if) * f2)
                .collect();
            let beta_mkt = solve_single_factor_beta(&rp, &comp_f).unwrap_or(0.85);
            shrink_two_factor_betas(raw, s_if, beta_mkt, alpha_s)
        } else {
            raw
        };

        let b_if = push_sma(&mut self.b_if_hist, cur_if);
        let b_ic = push_sma(&mut self.b_ic_hist, cur_ic);

        let h_if = ((budget.hedge_ratio_if_pct + dd_boost_pct).min(100) as f64) / 100.0;
        let h_ic = ((budget.hedge_ratio_ic_pct + dd_boost_pct).min(100) as f64) / 100.0;
        let mut if_mult = h_if * b_if;
        let mut ic_mult = h_ic * b_ic;
        if alpha_s > 0.0 && (if_mult + ic_mult) > 0.85 {
            let scale = 0.85 / (if_mult + ic_mult);
            if_mult *= scale;
            ic_mult *= scale;
        }
        let net_est = (b_if + b_ic - if_mult - ic_mult).max(0.0);

        HedgeTarget {
            ih_notional_yuan: 0.0,
            if_notional_yuan: stock_notional_yuan * if_mult,
            ic_notional_yuan: stock_notional_yuan * ic_mult,
            im_notional_yuan: 0.0,
            diag_beta_ih: 0.0,
            diag_beta_if: b_if,
            diag_beta_ic: b_ic,
            diag_beta_im: 0.0,
            diag_net_exposure_est: net_est,
            diag_eff_hedge_ratio: None,
            diag_target_beta_saturated: false,
            diag_net_beta_total_est: None,
        }
    }
}

/// 3. 机制 B：四品种严格成分匹配对冲（CONSTITUENT_MATCHED：IH + IF + IC + IM）。
/// - `enable_ih == false`：`IH = 0`，`B_50 ∪ B_300_ex50` 合并空 `IF`（与 `BT#2365` 逐位一致）；
/// - `enable_ih == true`：`B_50` 仅空 `IH`，`B_300_ex50` 仅空 `IF`；
/// - `IC` 恒仅对冲 `B_500`（严格零跨成分代理做空）；
/// - `enable_im == true && im_tradable_today`：`B_1000` 仅空 `IM`；否则 `IM = 0`。
pub struct ConstituentMatchedHedgeEngine {
    pub beta_window_days: usize,
    pub beta_prior_shrink_pct: usize,
    pub enable_ih: bool,
    pub enable_im: bool,
    b50_hist: VecDeque<f64>,
    b300_hist: VecDeque<f64>,
    b500_hist: VecDeque<f64>,
    b1000_hist: VecDeque<f64>,
    b1000_unhedged_hist: VecDeque<f64>,
    b_other_hist: VecDeque<f64>,
}

impl ConstituentMatchedHedgeEngine {
    pub fn new(
        beta_window_days: usize,
        beta_prior_shrink_pct: usize,
        enable_ih: bool,
        enable_im: bool,
    ) -> Self {
        Self {
            beta_window_days,
            beta_prior_shrink_pct,
            enable_ih,
            enable_im,
            b50_hist: VecDeque::new(),
            b300_hist: VecDeque::new(),
            b500_hist: VecDeque::new(),
            b1000_hist: VecDeque::new(),
            b1000_unhedged_hist: VecDeque::new(),
            b_other_hist: VecDeque::new(),
        }
    }

    /// 纯计算函数（便于单元测试直接验证零跨成分代理不变式与 G0 等价性）。
    #[allow(clippy::too_many_arguments)]
    pub fn compute_from_5bucket_betas(
        stock_notional_yuan: f64,
        shares: [f64; 5],
        b_ih: f64,
        b_if: f64,
        b_ic: f64,
        b_im: f64,
        h_ih: f64,
        h_if: f64,
        h_ic: f64,
        h_im: f64,
        enable_ih: bool,
        im_active_today: bool,
    ) -> HedgeTarget {
        let [w50, w300_ex50, w500, w1000, w_other] = shares;
        let (ih_notional, if_notional, unhedged_300, diag_b_ih) = if enable_ih {
            let ih_n = stock_notional_yuan * h_ih * w50 * b_ih;
            let if_n = stock_notional_yuan * h_if * w300_ex50 * b_if;
            let unhedged = (1.0 - h_ih) * w50 * b_ih + (1.0 - h_if) * w300_ex50 * b_if;
            (ih_n.max(0.0), if_n.max(0.0), unhedged, b_ih)
        } else {
            let w300_all = w50 + w300_ex50;
            let if_n = stock_notional_yuan * h_if * w300_all * b_if;
            let unhedged = (1.0 - h_if) * w300_all * b_if;
            (0.0, if_n.max(0.0), unhedged, 0.0)
        };
        let ic_notional = (stock_notional_yuan * h_ic * w500 * b_ic).max(0.0);
        let unhedged_500 = (1.0 - h_ic) * w500 * b_ic;

        let (im_notional, unhedged_1000, diag_b_im) = if im_active_today {
            let im_n = stock_notional_yuan * h_im * w1000 * b_im;
            let unhedged = (1.0 - h_im) * w1000 * b_im;
            (im_n.max(0.0), unhedged, b_im)
        } else {
            (0.0, w1000, 0.0)
        };

        let net_est = (unhedged_300 + unhedged_500 + unhedged_1000 + w_other).max(0.0);
        HedgeTarget {
            ih_notional_yuan: ih_notional,
            if_notional_yuan: if_notional,
            ic_notional_yuan: ic_notional,
            im_notional_yuan: im_notional,
            diag_beta_ih: diag_b_ih,
            diag_beta_if: b_if,
            diag_beta_ic: b_ic,
            diag_beta_im: diag_b_im,
            diag_net_exposure_est: net_est,
            diag_eff_hedge_ratio: None,
            diag_target_beta_saturated: false,
            diag_net_beta_total_est: None,
        }
    }

    /// 目标组合净 Beta 锚定计算（严格成分匹配、严守零代理对冲、`h ∈ [0, 1]`）。
    #[allow(clippy::too_many_arguments)]
    pub fn compute_from_5bucket_betas_with_target_beta(
        stock_notional_yuan: f64,
        total_equity_yuan: f64,
        shares: [f64; 5],
        b_ih: f64,
        b_if: f64,
        b_ic: f64,
        b_im: f64,
        b_1000_unhedged: f64,
        b_other: f64,
        target_net_beta: f64,
        dd_boost_pct: usize,
        enable_ih: bool,
        im_active_today: bool,
    ) -> HedgeTarget {
        let hedgeable_300 = if enable_ih {
            shares[0] * b_ih + shares[1] * b_if
        } else {
            (shares[0] + shares[1]) * b_if
        };
        let hedgeable_500 = shares[2] * b_ic;
        let (hedgeable_1000, unhedgeable_1000) = if im_active_today {
            (shares[3] * b_im, 0.0)
        } else {
            (0.0, shares[3] * b_1000_unhedged)
        };
        let hedgeable_beta_stock = hedgeable_300 + hedgeable_500 + hedgeable_1000;
        let unhedgeable_beta_stock = unhedgeable_1000 + shares[4] * b_other;
        let gross_beta_stock = hedgeable_beta_stock + unhedgeable_beta_stock;

        let (h_eff, saturated, net_beta_total_est) = solve_target_net_beta_hedge_ratio(
            stock_notional_yuan,
            total_equity_yuan,
            gross_beta_stock,
            hedgeable_beta_stock,
            target_net_beta,
            dd_boost_pct,
        );

        let mut target = Self::compute_from_5bucket_betas(
            stock_notional_yuan,
            shares,
            b_ih,
            b_if,
            b_ic,
            b_im,
            h_eff,
            h_eff,
            h_eff,
            h_eff,
            enable_ih,
            im_active_today,
        );
        target.diag_net_exposure_est =
            ((1.0 - h_eff) * hedgeable_beta_stock + unhedgeable_beta_stock).max(0.0);
        target.diag_eff_hedge_ratio = Some(h_eff);
        target.diag_target_beta_saturated = saturated;
        target.diag_net_beta_total_est = Some(net_beta_total_est);
        target
    }
}

impl HedgeEngine for ConstituentMatchedHedgeEngine {
    fn compute_target(
        &mut self,
        ctx: &BarOpenContext<'_>,
        stock_notional_yuan: f64,
        total_equity_yuan: f64,
        full_basket: &BTreeMap<Symbol, i32>,
        buckets: &BucketSnapshot,
        budget: &RiskBudgetConfig,
        dd_boost_pct: usize,
        im_tradable_today: bool,
    ) -> HedgeTarget {
        let [w50_map, w300_ex50_map, w500_map, w1000_map, w_other_map] =
            buckets.partition_5_weights(full_basket);
        let shares = buckets.bucket_weight_shares_5(full_basket);
        let alpha_b = (self.beta_prior_shrink_pct.min(100) as f64) / 100.0;

        let (b_ih, b_if) = if self.enable_ih {
            let raw_b50 = estimate_single_bucket_beta(
                ctx,
                &w50_map,
                shares[0],
                IDX_SSE50,
                self.beta_window_days,
                alpha_b,
            );
            let raw_b300_ex50 = estimate_single_bucket_beta(
                ctx,
                &w300_ex50_map,
                shares[1],
                IDX_CSI300,
                self.beta_window_days,
                alpha_b,
            );
            (
                push_sma(&mut self.b50_hist, raw_b50),
                push_sma(&mut self.b300_hist, raw_b300_ex50),
            )
        } else {
            // 与 ridgeford_abs_v2_pre BT#2365 严格逐位一致：合并 B_50 ∪ B_300_ex50 对 000300.SH 估算 b_300
            let mut w300_all_map = w50_map;
            for (s, w) in w300_ex50_map {
                *w300_all_map.entry(s).or_insert(0) += w;
            }
            let raw_b300 = estimate_single_bucket_beta(
                ctx,
                &w300_all_map,
                shares[0] + shares[1],
                IDX_CSI300,
                self.beta_window_days,
                alpha_b,
            );
            (0.0, push_sma(&mut self.b300_hist, raw_b300))
        };

        let raw_b500 = estimate_single_bucket_beta(
            ctx,
            &w500_map,
            shares[2],
            IDX_CSI500,
            self.beta_window_days,
            alpha_b,
        );
        let b_ic = push_sma(&mut self.b500_hist, raw_b500);

        let im_active_today = self.enable_im && im_tradable_today;
        let b_im = if im_active_today {
            let raw_b1000 = estimate_single_bucket_beta(
                ctx,
                &w1000_map,
                shares[3],
                IDX_CSI1000,
                self.beta_window_days,
                alpha_b,
            );
            push_sma(&mut self.b1000_hist, raw_b1000)
        } else {
            0.0
        };

        if let Some(target_pct) = budget.target_net_beta_pct {
            let b_other = if alpha_b >= 1.0 {
                1.0
            } else {
                let raw_b_other = estimate_single_bucket_beta(
                    ctx,
                    &w_other_map,
                    shares[4],
                    IDX_CSI1000,
                    self.beta_window_days,
                    alpha_b,
                );
                push_sma(&mut self.b_other_hist, raw_b_other)
            };
            let b_1000_unhedged = if im_active_today {
                0.0
            } else if alpha_b >= 1.0 {
                1.0
            } else {
                let raw_b1000_u = estimate_single_bucket_beta(
                    ctx,
                    &w1000_map,
                    shares[3],
                    IDX_CSI1000,
                    self.beta_window_days,
                    alpha_b,
                );
                push_sma(&mut self.b1000_unhedged_hist, raw_b1000_u)
            };
            return Self::compute_from_5bucket_betas_with_target_beta(
                stock_notional_yuan,
                total_equity_yuan,
                shares,
                b_ih,
                b_if,
                b_ic,
                b_im,
                b_1000_unhedged,
                b_other,
                (target_pct as f64) / 100.0,
                dd_boost_pct,
                self.enable_ih,
                im_active_today,
            );
        }

        let h_ih = ((budget.hedge_ratio_ih_pct + dd_boost_pct).min(100) as f64) / 100.0;
        let h_if = ((budget.hedge_ratio_if_pct + dd_boost_pct).min(100) as f64) / 100.0;
        let h_ic = ((budget.hedge_ratio_ic_pct + dd_boost_pct).min(100) as f64) / 100.0;
        let h_im = ((budget.hedge_ratio_im_pct + dd_boost_pct).min(100) as f64) / 100.0;

        Self::compute_from_5bucket_betas(
            stock_notional_yuan,
            shares,
            b_ih,
            b_if,
            b_ic,
            b_im,
            h_ih,
            h_if,
            h_ic,
            h_im,
            self.enable_ih,
            im_active_today,
        )
    }
}
