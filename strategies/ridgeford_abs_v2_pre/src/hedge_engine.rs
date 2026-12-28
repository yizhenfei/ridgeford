use qsuite_strategy_sdk::*;
use std::collections::{BTreeMap, VecDeque};

use crate::risk_budget::RiskBudgetConfig;
use crate::universe_bucket::{BucketSnapshot, IDX_CSI300, IDX_CSI500};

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
    pub if_notional_yuan: f64,
    pub ic_notional_yuan: f64,
    pub diag_beta_if: f64,
    pub diag_beta_ic: f64,
    pub diag_net_exposure_est: f64,
}

pub trait HedgeEngine {
    fn compute_target(
        &mut self,
        ctx: &BarOpenContext<'_>,
        stock_notional_yuan: f64,
        full_basket: &BTreeMap<Symbol, i32>,
        buckets: &BucketSnapshot,
        budget: &RiskBudgetConfig,
        dd_boost_pct: usize,
    ) -> HedgeTarget;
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

/// 机制 A 纯收缩公式（便于单元测试）：
/// `beta_shrunk = (1 - alpha_s) * beta_raw + alpha_s * beta_prior`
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

/// 聚合股票篮子在指定交易日上的因果前复权日收益序列，并与 IF/IC 指数对齐。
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

/// 1. 固定比例对冲引擎（FIXED）。
pub struct FixedHedgeEngine {
    pub if_share_pct: usize,
}

impl HedgeEngine for FixedHedgeEngine {
    fn compute_target(
        &mut self,
        _ctx: &BarOpenContext<'_>,
        stock_notional_yuan: f64,
        _full_basket: &BTreeMap<Symbol, i32>,
        _buckets: &BucketSnapshot,
        budget: &RiskBudgetConfig,
        dd_boost_pct: usize,
    ) -> HedgeTarget {
        let h = ((budget.hedge_ratio_pct + dd_boost_pct).min(100) as f64) / 100.0;
        let if_frac = (self.if_share_pct.min(100) as f64) / 100.0;
        HedgeTarget {
            if_notional_yuan: stock_notional_yuan * h * if_frac,
            ic_notional_yuan: stock_notional_yuan * h * (1.0 - if_frac),
            diag_beta_if: if_frac,
            diag_beta_ic: 1.0 - if_frac,
            diag_net_exposure_est: (1.0 - h).max(0.0),
        }
    }
}

/// 2. 机制 A：长窗因果 NNLS + 向 PIT 市值结构先验贝叶斯收缩（SHRUNK_MINVAR）。
/// 当 `beta_prior_shrink_pct == 0` 且 `beta_window_days == 60` 时精确退化为一代 `MINVAR 60d`（Ctrl-0 对齐）。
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
        full_basket: &BTreeMap<Symbol, i32>,
        buckets: &BucketSnapshot,
        budget: &RiskBudgetConfig,
        dd_boost_pct: usize,
    ) -> HedgeTarget {
        let alpha_s = (self.beta_prior_shrink_pct.min(100) as f64) / 100.0;
        let shares = buckets.bucket_weight_shares(full_basket);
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

        self.b_if_hist.push_back(cur_if);
        while self.b_if_hist.len() > BETA_SMOOTH_DAYS {
            self.b_if_hist.pop_front();
        }
        self.b_ic_hist.push_back(cur_ic);
        while self.b_ic_hist.len() > BETA_SMOOTH_DAYS {
            self.b_ic_hist.pop_front();
        }
        let b_if = self.b_if_hist.iter().sum::<f64>() / (self.b_if_hist.len() as f64);
        let b_ic = self.b_ic_hist.iter().sum::<f64>() / (self.b_ic_hist.len() as f64);

        let h_if = ((budget.hedge_ratio_if_pct + dd_boost_pct).min(100) as f64) / 100.0;
        let h_ic = ((budget.hedge_ratio_ic_pct + dd_boost_pct).min(100) as f64) / 100.0;
        let mut if_mult = h_if * b_if;
        let mut ic_mult = h_ic * b_ic;
        // 机制 A 启用收缩时施加总名义上限 h_max = 0.85 安全阀
        if alpha_s > 0.0 && (if_mult + ic_mult) > 0.85 {
            let scale = 0.85 / (if_mult + ic_mult);
            if_mult *= scale;
            ic_mult *= scale;
        }
        let net_est = (b_if + b_ic - if_mult - ic_mult).max(0.0);

        HedgeTarget {
            if_notional_yuan: stock_notional_yuan * if_mult,
            ic_notional_yuan: stock_notional_yuan * ic_mult,
            diag_beta_if: b_if,
            diag_beta_ic: b_ic,
            diag_net_exposure_est: net_est,
        }
    }
}

/// 3. 机制 B：严格成分匹配对冲（CONSTITUENT_MATCHED）。
/// - 桶 1（300 成分）仅空 IF（单因子回归，VIF = 1，向 1.0 收缩 alpha_b）；
/// - 桶 2（500 成分）仅空 IC（单因子回归，VIF = 1，向 1.0 收缩 alpha_b）；
/// - 桶 3（非 300/500 小盘卫星桶）严格零期货代理做空（N_proxy ≡ 0）。
pub struct ConstituentMatchedHedgeEngine {
    pub beta_window_days: usize,
    pub beta_prior_shrink_pct: usize,
    b300_hist: VecDeque<f64>,
    b500_hist: VecDeque<f64>,
}

impl ConstituentMatchedHedgeEngine {
    pub fn new(beta_window_days: usize, beta_prior_shrink_pct: usize) -> Self {
        Self {
            beta_window_days,
            beta_prior_shrink_pct,
            b300_hist: VecDeque::new(),
            b500_hist: VecDeque::new(),
        }
    }

    /// 纯计算函数（便于单元测试直接验证零跨界代理不变式）。
    pub fn compute_from_bucket_betas(
        stock_notional_yuan: f64,
        shares: [f64; 3],
        b300: f64,
        b500: f64,
        h_if: f64,
        h_ic: f64,
    ) -> HedgeTarget {
        let [w300, w500, w_other] = shares;
        let if_notional = stock_notional_yuan * h_if * w300 * b300;
        let ic_notional = stock_notional_yuan * h_ic * w500 * b500;
        // 非 300/500 小盘卫星桶严格零代理做空：w_other 绝不进入 IF 或 IC 公式
        let net_est = w_other + (1.0 - h_if) * w300 * b300 + (1.0 - h_ic) * w500 * b500;
        HedgeTarget {
            if_notional_yuan: if_notional.max(0.0),
            ic_notional_yuan: ic_notional.max(0.0),
            diag_beta_if: b300,
            diag_beta_ic: b500,
            diag_net_exposure_est: net_est.max(0.0),
        }
    }
}

impl HedgeEngine for ConstituentMatchedHedgeEngine {
    fn compute_target(
        &mut self,
        ctx: &BarOpenContext<'_>,
        stock_notional_yuan: f64,
        full_basket: &BTreeMap<Symbol, i32>,
        buckets: &BucketSnapshot,
        budget: &RiskBudgetConfig,
        dd_boost_pct: usize,
    ) -> HedgeTarget {
        let (w300_map, w500_map, _) = buckets.partition_weights(full_basket);
        let shares = buckets.bucket_weight_shares(full_basket);
        let alpha_b = (self.beta_prior_shrink_pct.min(100) as f64) / 100.0;

        let raw_b300 = if w300_map.len() >= 5 && shares[0] >= 0.03 {
            let (rp, rf) =
                aligned_subbasket_single_index(ctx, &w300_map, IDX_CSI300, self.beta_window_days);
            let emp = solve_single_factor_beta(&rp, &rf).unwrap_or(1.0);
            ((1.0 - alpha_b) * emp + alpha_b * 1.0).clamp(0.65, 1.20)
        } else {
            1.0
        };

        let raw_b500 = if w500_map.len() >= 5 && shares[1] >= 0.03 {
            let (rp, rf) =
                aligned_subbasket_single_index(ctx, &w500_map, IDX_CSI500, self.beta_window_days);
            let emp = solve_single_factor_beta(&rp, &rf).unwrap_or(1.0);
            ((1.0 - alpha_b) * emp + alpha_b * 1.0).clamp(0.65, 1.20)
        } else {
            1.0
        };

        self.b300_hist.push_back(raw_b300);
        while self.b300_hist.len() > BETA_SMOOTH_DAYS {
            self.b300_hist.pop_front();
        }
        self.b500_hist.push_back(raw_b500);
        while self.b500_hist.len() > BETA_SMOOTH_DAYS {
            self.b500_hist.pop_front();
        }
        let b300 = self.b300_hist.iter().sum::<f64>() / (self.b300_hist.len() as f64);
        let b500 = self.b500_hist.iter().sum::<f64>() / (self.b500_hist.len() as f64);

        let h_if = ((budget.hedge_ratio_if_pct + dd_boost_pct).min(100) as f64) / 100.0;
        let h_ic = ((budget.hedge_ratio_ic_pct + dd_boost_pct).min(100) as f64) / 100.0;

        Self::compute_from_bucket_betas(stock_notional_yuan, shares, b300, b500, h_if, h_ic)
    }
}
