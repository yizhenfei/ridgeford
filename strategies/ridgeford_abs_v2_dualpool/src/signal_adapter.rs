use qsuite_strategy_sdk::*;
use std::cmp::Ordering;
use std::collections::BTreeMap;

use crate::universe_bucket::{BucketSnapshot, RoutingPool};

pub struct RankedUniverse {
    pub ranked: Vec<Symbol>,
    pub raw_scores: BTreeMap<Symbol, f64>,
}

pub trait SignalAdapter {
    fn build_ranked(&mut self, ctx: &BarOpenContext<'_>) -> StrategyResult<RankedUniverse>;
}

/// 上游冻结信号热插拔适配器（v2.2.0-pre 三槽位）：
/// - 支持主槽位 `alpha` 与可选副槽位 `alpha_b`、`alpha_c` 截面标准化加权融合；
/// - 当 `alpha_c_weight_pct == 0` 时严格走原单槽/双槽快路径，保证逐位零回归；
/// - 内置严格因果（<= T-1）部分波动率残差正交 `vol_ortho_lambda_pct`（默认 0 关闭，作为 DEP-5 降级兜底）。
#[derive(Clone, Debug)]
pub struct MultiSlotSignalAdapter {
    pub alpha_b_weight_pct: usize,
    pub alpha_c_weight_pct: usize,
    pub vol_ortho_lambda_pct: usize,
    pub vol_ortho_window: usize,
}

/// 兼容旧名别名。
pub type DualSlotSignalAdapter = MultiSlotSignalAdapter;

impl Default for MultiSlotSignalAdapter {
    fn default() -> Self {
        Self {
            alpha_b_weight_pct: 0,
            alpha_c_weight_pct: 0,
            vol_ortho_lambda_pct: 0,
            vol_ortho_window: 20,
        }
    }
}

/// 确定性解析三槽位权重 `(w_a, w_b, w_c)`：
/// - 常规路径 `w_b + w_c <= 100`：`w_a = (100 - w_b - w_c) / 100`，`w_b = wb / 100`，`w_c = wc / 100`；
/// - 越界保护 `w_b + w_c > 100`：`w_a = 0.0`，并将 `(w_b, w_c)` 按原比例确定性归一化至和为 `1.0`（永不下溢）。
pub fn resolve_slot_weights(wb_pct: usize, wc_pct: usize) -> (f64, f64, f64) {
    let wb_raw = wb_pct.min(100);
    let wc_raw = wc_pct.min(100);
    let sum_bc = wb_raw.saturating_add(wc_raw);
    if sum_bc <= 100 {
        let wa = (100 - sum_bc) as f64 / 100.0;
        let wb = wb_raw as f64 / 100.0;
        let wc = wc_raw as f64 / 100.0;
        (wa, wb, wc)
    } else {
        let denom = sum_bc as f64;
        (0.0, wb_raw as f64 / denom, wc_raw as f64 / denom)
    }
}

fn cs_winsor_zscore(scores: &BTreeMap<Symbol, f64>) -> BTreeMap<Symbol, f64> {
    let vals: Vec<f64> = scores.values().copied().filter(|v| v.is_finite()).collect();
    if vals.len() < 2 {
        return scores.clone();
    }
    let n = vals.len() as f64;
    let mean = vals.iter().sum::<f64>() / n;
    let var = vals.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / n;
    let std = var.sqrt();
    if std <= 1e-12 {
        return scores.keys().map(|&s| (s, 0.0)).collect();
    }
    let mut out = BTreeMap::new();
    for (&s, &v) in scores {
        if v.is_finite() {
            out.insert(s, ((v - mean) / std).clamp(-3.0, 3.0));
        }
    }
    out
}

fn sort_scores_desc(scores: &BTreeMap<Symbol, f64>) -> Vec<Symbol> {
    let mut pairs: Vec<(Symbol, f64)> = scores
        .iter()
        .filter(|&(_, &v)| v.is_finite())
        .map(|(&s, &v)| (s, v))
        .collect();
    pairs.sort_by(|a, b| {
        b.1.partial_cmp(&a.1)
            .unwrap_or(Ordering::Equal)
            .then_with(|| a.0.as_str().cmp(b.0.as_str()))
    });
    pairs.into_iter().map(|(s, _)| s).collect()
}

/// 对横截面信号执行严格因果部分波动率残差正交：
/// `s_tilde = cs_zscore(s - lambda * gamma_hat * z_vol)`。
pub fn partial_vol_orthogonalize(
    scores: &BTreeMap<Symbol, f64>,
    vols: &BTreeMap<Symbol, f64>,
    cap_weights: &BTreeMap<Symbol, f64>,
    lambda: f64,
) -> BTreeMap<Symbol, f64> {
    if scores.is_empty() || lambda <= 0.0 {
        return scores.clone();
    }
    let z_s = cs_winsor_zscore(scores);
    let z_v = cs_winsor_zscore(vols);

    let mut num = 0.0_f64;
    let mut den = 0.0_f64;
    let mut obs = 0_usize;
    for (&sym, &sv) in &z_s {
        if let Some(&vv) = z_v.get(&sym) {
            let w = cap_weights
                .get(&sym)
                .copied()
                .filter(|x| x.is_finite() && *x > 0.0)
                .unwrap_or(1.0);
            num += w * sv * vv;
            den += w * vv * vv;
            obs += 1;
        }
    }
    if obs < 5 || den <= 1e-12 {
        return z_s;
    }
    let gamma = num / den;
    let mut resid = BTreeMap::new();
    for (&sym, &sv) in &z_s {
        let vv = z_v.get(&sym).copied().unwrap_or(0.0);
        resid.insert(sym, sv - lambda * gamma * vv);
    }
    cs_winsor_zscore(&resid)
}

fn realized_vol_causal(ctx: &BarOpenContext<'_>, sym: Symbol, window: usize) -> Option<f64> {
    let bars = ctx.history(sym, window.max(5), AdjustMode::Forward);
    let mut rets = Vec::with_capacity(bars.len());
    for b in bars {
        if b.trade_status != TradeStatus::Trading {
            continue;
        }
        let (c, pc) = (b.close.raw(), b.pre_close.raw());
        if c > 0 && pc > 0 {
            let r = (c - pc) as f64 / pc as f64;
            if r.is_finite() {
                rets.push(r);
            }
        }
    }
    if rets.len() < 5 {
        return None;
    }
    let n = rets.len() as f64;
    let mean = rets.iter().sum::<f64>() / n;
    let var = rets.iter().map(|r| (r - mean).powi(2)).sum::<f64>() / (n - 1.0);
    let std = var.sqrt();
    std.is_finite().then_some(std)
}

impl SignalAdapter for MultiSlotSignalAdapter {
    fn build_ranked(&mut self, ctx: &BarOpenContext<'_>) -> StrategyResult<RankedUniverse> {
        let alpha_rows = ctx.factors("alpha");
        if alpha_rows.is_empty() {
            return Ok(RankedUniverse {
                ranked: Vec::new(),
                raw_scores: BTreeMap::new(),
            });
        }

        // 零额外处理快路径：与一代 ranked_factor_symbols 完全逐项等价（保障 Ctrl-0 精确对齐）
        if self.alpha_b_weight_pct == 0
            && self.alpha_c_weight_pct == 0
            && self.vol_ortho_lambda_pct == 0
        {
            let ranked = ranked_factor_symbols(alpha_rows);
            let mut raw_scores = BTreeMap::new();
            for row in alpha_rows {
                if row.value.is_finite() {
                    raw_scores.insert(row.symbol, row.value);
                }
            }
            return Ok(RankedUniverse { ranked, raw_scores });
        }

        let mut map_a = BTreeMap::new();
        for row in alpha_rows {
            if row.value.is_finite() {
                map_a.insert(row.symbol, row.value);
            }
        }
        let mut combined = cs_winsor_zscore(&map_a);

        if self.alpha_c_weight_pct == 0 {
            // 严格保留 v2.1.0-pre 双槽精确路径（保证 w_c == 0 逐位零回归）
            if self.alpha_b_weight_pct > 0 {
                let rows_b = ctx.factors("alpha_b");
                if !rows_b.is_empty() {
                    let mut map_b = BTreeMap::new();
                    for row in rows_b {
                        if row.value.is_finite() {
                            map_b.insert(row.symbol, row.value);
                        }
                    }
                    let zb = cs_winsor_zscore(&map_b);
                    let wb = (self.alpha_b_weight_pct.min(100) as f64) / 100.0;
                    let wa = 1.0 - wb;
                    let mut blended = BTreeMap::new();
                    for (&sym, &va) in &combined {
                        let vb = zb.get(&sym).copied().unwrap_or(0.0);
                        blended.insert(sym, wa * va + wb * vb);
                    }
                    combined = cs_winsor_zscore(&blended);
                }
            }
        } else {
            // 三槽位严格因果截面 cs_winsor_zscore 线性加权融合
            let (wa, wb, wc) =
                resolve_slot_weights(self.alpha_b_weight_pct, self.alpha_c_weight_pct);

            let zb = if wb > 0.0 {
                let rows_b = ctx.factors("alpha_b");
                let mut map_b = BTreeMap::new();
                for row in rows_b {
                    if row.value.is_finite() {
                        map_b.insert(row.symbol, row.value);
                    }
                }
                (!map_b.is_empty()).then(|| cs_winsor_zscore(&map_b))
            } else {
                None
            };

            let zc = if wc > 0.0 {
                let rows_c = ctx.factors("alpha_c");
                let mut map_c = BTreeMap::new();
                for row in rows_c {
                    if row.value.is_finite() {
                        map_c.insert(row.symbol, row.value);
                    }
                }
                (!map_c.is_empty()).then(|| cs_winsor_zscore(&map_c))
            } else {
                None
            };

            let eff_wa = wa;
            let eff_wb = if zb.is_some() { wb } else { 0.0 };
            let eff_wc = if zc.is_some() { wc } else { 0.0 };
            let active_sum = eff_wa + eff_wb + eff_wc;

            if (eff_wb > 0.0 || eff_wc > 0.0) && active_sum > 1e-12 {
                let na = eff_wa / active_sum;
                let nb = eff_wb / active_sum;
                let nc = eff_wc / active_sum;
                let mut blended = BTreeMap::new();
                for (&sym, &va) in &combined {
                    let vb = zb.as_ref().and_then(|m| m.get(&sym).copied()).unwrap_or(0.0);
                    let vc = zc.as_ref().and_then(|m| m.get(&sym).copied()).unwrap_or(0.0);
                    blended.insert(sym, na * va + nb * vb + nc * vc);
                }
                combined = cs_winsor_zscore(&blended);
            }
        }

        if self.vol_ortho_lambda_pct > 0 {
            let lambda = (self.vol_ortho_lambda_pct.min(100) as f64) / 100.0;
            let mut vols = BTreeMap::new();
            let mut caps = BTreeMap::new();
            for &sym in combined.keys() {
                if let Some(v) = realized_vol_causal(ctx, sym, self.vol_ortho_window) {
                    vols.insert(sym, v);
                }
                if let Some(cap) = ctx
                    .share_capital(sym)
                    .and_then(|sc| sc.prev_circulating_market_cap_opt())
                    .map(|m| m.to_f64())
                    .filter(|x| x.is_finite() && *x > 0.0)
                {
                    caps.insert(sym, cap.sqrt());
                }
            }
            combined = partial_vol_orthogonalize(&combined, &vols, &caps, lambda);
        }

        let ranked = sort_scores_desc(&combined);
        Ok(RankedUniverse {
            ranked,
            raw_scores: combined,
        })
    }
}

/// 在指定目标池 predicate 内对 `alpha_d` / `alpha_e` 执行严格池内隔离打分融合：
/// - 若 `alpha_d` 在池内无任何有限值，返回 `None`（交由调用方回退至 `S_800`）；
/// - 若 `slot_e_weight_pct == 0` 或 `alpha_e` 在池内为空，**不做 winsor 截断**直接按原始 `alpha_d` 排序（避免头部 +3σ 并列）；
/// - 若 `slot_e_weight_pct >= 100`，直接按池内原始 `alpha_e` 排序；
/// - 若 `0 < w_e < 1`，严格在池内独立计算 `cs_winsor_zscore(alpha_d)` 与 `cs_winsor_zscore(alpha_e)`，
///   按 `(1 - w_e) * z_d + w_e * z_e` 加权（缺失 `alpha_e` 回填 `0.0`），排序前不再二次截断以保留头部区分度。
pub fn build_pool_scoped_dual_signal<F>(
    rows_d: &[FactorView],
    rows_e: &[FactorView],
    slot_e_weight_pct: usize,
    allowed: F,
) -> Option<RankedUniverse>
where
    F: Fn(Symbol) -> bool,
{
    let mut map_d = BTreeMap::new();
    for row in rows_d {
        if row.value.is_finite() && allowed(row.symbol) {
            map_d.insert(row.symbol, row.value);
        }
    }
    if map_d.is_empty() {
        return None;
    }
    let we_pct = slot_e_weight_pct.min(100);
    if we_pct == 0 {
        let ranked = sort_scores_desc(&map_d);
        return Some(RankedUniverse {
            ranked,
            raw_scores: map_d,
        });
    }

    let mut map_e = BTreeMap::new();
    for row in rows_e {
        if row.value.is_finite() && allowed(row.symbol) {
            map_e.insert(row.symbol, row.value);
        }
    }
    if map_e.is_empty() {
        let ranked = sort_scores_desc(&map_d);
        return Some(RankedUniverse {
            ranked,
            raw_scores: map_d,
        });
    }
    if we_pct >= 100 {
        let ranked = sort_scores_desc(&map_e);
        return Some(RankedUniverse {
            ranked,
            raw_scores: map_e,
        });
    }

    let zd = cs_winsor_zscore(&map_d);
    let ze = cs_winsor_zscore(&map_e);
    let we = (we_pct as f64) / 100.0;
    let wd = 1.0 - we;
    let mut blended = BTreeMap::new();
    for (&sym, &vd) in &zd {
        let ve = ze.get(&sym).copied().unwrap_or(0.0);
        blended.insert(sym, wd * vd + we * ve);
    }
    let ranked = sort_scores_desc(&blended);
    Some(RankedUniverse {
        ranked,
        raw_scores: blended,
    })
}

/// 构造 `routing_mode = 2`（`WITHIN_POOL_PERCENTILE`）池内百分位同尺竞争排序：
/// - `Pool_800`：取 `s800.ranked` 中属于 `Pool800` 的标的，赋分 `(n - i) / n in (0, 1]`；
/// - `Pool_1000`：取 `s1000.unwrap_or(s800).ranked` 中属于 `Pool1000` 的标的，赋分 `(n - i) / n + csi1000_tilt_bps / 10000`；
/// - `Pool_Sat`：依 `sat_signal_mode`（`0=s800, 1=s1000.unwrap_or(s800)`）取池内标的，赋分 `(n - i) / n + sat_tilt_bps / 10000`。
/// 返回 `(RankedUniverse, used_s1000_fallback)`。
pub fn build_within_pool_percentile_universe(
    s800: &RankedUniverse,
    s1000: Option<&RankedUniverse>,
    sat_signal_mode: usize,
    buckets: &BucketSnapshot,
    csi1000_tilt_bps: i32,
    sat_tilt_bps: i32,
) -> (RankedUniverse, bool) {
    let used_fallback = s1000.is_none();
    let src_1000 = s1000.unwrap_or(s800);
    let src_sat = if sat_signal_mode == 1 { src_1000 } else { s800 };

    let mut out_scores = BTreeMap::new();
    let mut assign_pool = |src: &[Symbol], pool: RoutingPool, tilt_bps: i32| {
        let filtered: Vec<Symbol> = src
            .iter()
            .copied()
            .filter(|&s| buckets.routing_pool(s) == pool)
            .collect();
        let n = filtered.len();
        if n == 0 {
            return;
        }
        let nf = n as f64;
        let tilt = (tilt_bps as f64) / 10_000.0;
        for (i, sym) in filtered.into_iter().enumerate() {
            let pct = ((n - i) as f64) / nf;
            out_scores.entry(sym).or_insert(pct + tilt);
        }
    };

    assign_pool(&s800.ranked, RoutingPool::Pool800, 0);
    assign_pool(&src_1000.ranked, RoutingPool::Pool1000, csi1000_tilt_bps);
    assign_pool(&src_sat.ranked, RoutingPool::PoolSat, sat_tilt_bps);

    let ranked = sort_scores_desc(&out_scores);
    (
        RankedUniverse {
            ranked,
            raw_scores: out_scores,
        },
        used_fallback,
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use qsuite_strategy_sdk::mock::MockContext;

    fn sym(s: &str) -> Symbol {
        Symbol::from_str(s)
    }

    #[test]
    fn test_resolve_slot_weights_boundaries_and_overflow_normalization() {
        let (wa, wb, wc) = resolve_slot_weights(33, 33);
        assert!((wa - 0.34).abs() < 1e-12);
        assert!((wb - 0.33).abs() < 1e-12);
        assert!((wc - 0.33).abs() < 1e-12);
        assert!((wa + wb + wc - 1.0).abs() < 1e-12);

        let (wa, wb, wc) = resolve_slot_weights(40, 60);
        assert_eq!(wa, 0.0);
        assert!((wb - 0.40).abs() < 1e-12);
        assert!((wc - 0.60).abs() < 1e-12);

        // 越界 w_b + w_c > 100：w_a 归零，(w_b, w_c) 按比例确定性归一化，绝不下溢
        let (wa, wb, wc) = resolve_slot_weights(80, 40);
        assert_eq!(wa, 0.0);
        assert!((wb - 2.0 / 3.0).abs() < 1e-12);
        assert!((wc - 1.0 / 3.0).abs() < 1e-12);
        assert!((wa + wb + wc - 1.0).abs() < 1e-12);
    }

    #[test]
    fn test_three_slot_mock_context_blend_backfill_empty_day_and_wc0_degradation() {
        let d0 = DateInt::from_ymd(2024, 1, 2).unwrap();
        let syms = [
            sym("600001.SH"),
            sym("600002.SH"),
            sym("600003.SH"),
            sym("600004.SH"),
        ];

        // 构造含缺失值与差异排名的三槽位 MockContext
        let mut ctx = MockContext::new(vec![d0]);
        let vals_a = [1.0, 2.0, 3.0, 4.0];
        let vals_b = [4.0, 1.0, 3.0]; // syms[3] 缺失 -> 应回填 0.0
        let vals_c = [10.0, 30.0, 20.0, 40.0];
        for (i, &s) in syms.iter().enumerate() {
            ctx.set_factor("alpha", s, vals_a[i]);
            if i < vals_b.len() {
                ctx.set_factor("alpha_b", s, vals_b[i]);
            }
            ctx.set_factor("alpha_c", s, vals_c[i]);
        }
        ctx.set_day_phase(0, TradingPhase::OnBarOpen);

        // 1. 三槽位融合 (25 / 35 / 40) 与缺失值回填 0.0 精确核验
        let mut adapter_3 = MultiSlotSignalAdapter {
            alpha_b_weight_pct: 35,
            alpha_c_weight_pct: 40,
            vol_ortho_lambda_pct: 0,
            vol_ortho_window: 20,
        };
        let u3 = {
            let oc = BarOpenContext::new(&mut ctx);
            adapter_3.build_ranked(&oc).expect("3-slot build")
        };
        let map_a: BTreeMap<Symbol, f64> = syms.iter().copied().zip(vals_a).collect();
        let map_b: BTreeMap<Symbol, f64> = syms[..3].iter().copied().zip(vals_b).collect();
        let map_c: BTreeMap<Symbol, f64> = syms.iter().copied().zip(vals_c).collect();
        let za = cs_winsor_zscore(&map_a);
        let zb = cs_winsor_zscore(&map_b);
        let zc = cs_winsor_zscore(&map_c);
        let mut expected_blend = BTreeMap::new();
        for &s in &syms {
            let vb = zb.get(&s).copied().unwrap_or(0.0);
            expected_blend.insert(s, 0.25 * za[&s] + 0.35 * vb + 0.40 * zc[&s]);
        }
        let expected_z = cs_winsor_zscore(&expected_blend);
        assert_eq!(u3.ranked.len(), 4);
        for &s in &syms {
            assert!(
                (u3.raw_scores[&s] - expected_z[&s]).abs() < 1e-12,
                "3-slot mismatch for {s}: got {}, expected {}",
                u3.raw_scores[&s],
                expected_z[&s]
            );
        }

        // 2. w_c == 0 严格退化为双槽逻辑（即便 ctx 中存在 alpha_c 也不影响逐位结果）
        let mut ctx_no_c = MockContext::new(vec![d0]);
        for (i, &s) in syms.iter().enumerate() {
            ctx_no_c.set_factor("alpha", s, vals_a[i]);
            if i < vals_b.len() {
                ctx_no_c.set_factor("alpha_b", s, vals_b[i]);
            }
        }
        ctx_no_c.set_day_phase(0, TradingPhase::OnBarOpen);

        let mut adapter_wc0_a = MultiSlotSignalAdapter {
            alpha_b_weight_pct: 40,
            alpha_c_weight_pct: 0,
            vol_ortho_lambda_pct: 0,
            vol_ortho_window: 20,
        };
        let mut adapter_wc0_b = adapter_wc0_a.clone();
        let u_with_c = {
            let oc = BarOpenContext::new(&mut ctx);
            adapter_wc0_a.build_ranked(&oc).expect("wc=0 with alpha_c")
        };
        let u_without_c = {
            let oc = BarOpenContext::new(&mut ctx_no_c);
            adapter_wc0_b.build_ranked(&oc).expect("wc=0 without alpha_c")
        };
        assert_eq!(u_with_c.ranked, u_without_c.ranked);
        for &s in &syms {
            assert_eq!(
                u_with_c.raw_scores[&s].to_bits(),
                u_without_c.raw_scores[&s].to_bits(),
                "bit-exact wc=0 degradation failed for {s}"
            );
        }

        // 3. 整日 alpha_c 为空时按可用槽位 (alpha, alpha_b) 归一化：25/(25+35) vs 35/(25+35)
        let mut adapter_empty_c = MultiSlotSignalAdapter {
            alpha_b_weight_pct: 35,
            alpha_c_weight_pct: 40,
            vol_ortho_lambda_pct: 0,
            vol_ortho_window: 20,
        };
        let u_empty_c = {
            let oc = BarOpenContext::new(&mut ctx_no_c);
            adapter_empty_c.build_ranked(&oc).expect("empty alpha_c renorm")
        };
        let mut expected_renorm = BTreeMap::new();
        for &s in &syms {
            let vb = zb.get(&s).copied().unwrap_or(0.0);
            expected_renorm.insert(s, (0.25 / 0.60) * za[&s] + (0.35 / 0.60) * vb);
        }
        let expected_renorm_z = cs_winsor_zscore(&expected_renorm);
        for &s in &syms {
            assert!(
                (u_empty_c.raw_scores[&s] - expected_renorm_z[&s]).abs() < 1e-12,
                "empty-day renorm mismatch for {s}"
            );
        }

        // 4. 越界权重 w_b=60, w_c=60 确定性归一化为 (0, 0.5, 0.5)
        let mut adapter_overflow = MultiSlotSignalAdapter {
            alpha_b_weight_pct: 60,
            alpha_c_weight_pct: 60,
            vol_ortho_lambda_pct: 0,
            vol_ortho_window: 20,
        };
        let u_ovf = {
            let oc = BarOpenContext::new(&mut ctx);
            adapter_overflow.build_ranked(&oc).expect("overflow renorm")
        };
        let mut expected_ovf = BTreeMap::new();
        for &s in &syms {
            let vb = zb.get(&s).copied().unwrap_or(0.0);
            expected_ovf.insert(s, 0.5 * vb + 0.5 * zc[&s]);
        }
        let expected_ovf_z = cs_winsor_zscore(&expected_ovf);
        for &s in &syms {
            assert!(
                (u_ovf.raw_scores[&s] - expected_ovf_z[&s]).abs() < 1e-12,
                "overflow norm mismatch for {s}"
            );
        }
    }
}
