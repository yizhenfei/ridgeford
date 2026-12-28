use qsuite_strategy_sdk::*;
use std::collections::{BTreeMap, BTreeSet};

use crate::universe_bucket::BucketSnapshot;
use std::cmp::Ordering;

/// 股票桶内打分倾斜配权模式（不改入选名单、不引入手写特征，仅利用上游冻结信号排名/标准化打分）。
#[derive(Clone, Copy, PartialEq, Eq, Debug, Default)]
pub enum StockWeightMode {
    /// 等权（默认，与 v2.0.0-pre 100% 逐位一致）
    #[default]
    Equal,
    /// 按桶内信号顺序排名 r in 1..=m 赋初权 w_r ∝ (m + 1 - r)^gamma（gamma = power_bps / 100）
    RankPower { power_bps: i32 },
    /// 按桶内截断标准化打分 z_i in [-3, 3] 赋初权 w_i ∝ exp(z_i / tau)（tau = temp_bps / 100）
    Softmax { temp_bps: i32 },
}

impl StockWeightMode {
    pub fn from_params(mode: &str, power_bps: i32, temp_bps: i32) -> StrategyResult<Self> {
        match mode {
            "EQUAL" => Ok(Self::Equal),
            "RANK_POWER" => {
                if !(0..=300).contains(&power_bps) {
                    return Err(format!(
                        "weight_power_bps ({power_bps}) outside 0..=300"
                    ));
                }
                Ok(Self::RankPower { power_bps })
            }
            "SOFTMAX" => {
                if !(20..=1000).contains(&temp_bps) {
                    return Err(format!("weight_temp_bps ({temp_bps}) outside 20..=1000"));
                }
                Ok(Self::Softmax { temp_bps })
            }
            other => Err(format!("invalid weight_mode: {other}")),
        }
    }

    pub fn label(&self) -> String {
        match *self {
            Self::Equal => "EQUAL".to_owned(),
            Self::RankPower { power_bps } => format!("RANK_POWER({:.2})", f64::from(power_bps) / 100.0),
            Self::Softmax { temp_bps } => format!("SOFTMAX({:.2})", f64::from(temp_bps) / 100.0),
        }
    }
}

/// 根据股票总预算与单一申万行业上限百分比计算行业权重上限（bps）。
pub fn sector_weight_cap_bps(avail_bps: i32, max_sector_pct: usize) -> i32 {
    if avail_bps <= 0 {
        return 0;
    }
    if max_sector_pct >= 100 {
        avail_bps
    } else {
        ((i64::from(avail_bps) * (max_sector_pct as i64)) / 100).max(1) as i32
    }
}

/// 将正实数初权在单票帽 `single_cap_bps`、申万单行业帽 `sector_cap_bps` 与总预算 `target_total_bps`
/// 约束下迭代投影并整数化为 bps（保证非负、归一化至可行总额、单票与行业顶严格满足且无损单调性）。
pub fn project_weights_with_caps(
    raw_weights: &[(Symbol, f64)],
    sectors: &BTreeMap<Symbol, String>,
    single_cap_bps: i32,
    sector_cap_bps: i32,
    target_total_bps: i32,
) -> BTreeMap<Symbol, i32> {
    if raw_weights.is_empty() || single_cap_bps <= 0 || target_total_bps <= 0 {
        return BTreeMap::new();
    }
    let eff_sec_cap = if sector_cap_bps > 0 {
        sector_cap_bps.min(target_total_bps)
    } else {
        target_total_bps
    };

    // 过滤有效正权并去重（保留首次出现顺序）
    let mut seen = BTreeSet::new();
    let mut items: Vec<(Symbol, f64, String)> = Vec::with_capacity(raw_weights.len());
    for &(sym, w) in raw_weights {
        if w.is_finite() && w > 0.0 && seen.insert(sym) {
            let sec = sectors
                .get(&sym)
                .cloned()
                .unwrap_or_else(|| "__UNKNOWN__".to_owned());
            items.push((sym, w, sec));
        }
    }
    if items.is_empty() {
        return BTreeMap::new();
    }

    // 计算单票与行业约束下的理论最大可行总权重
    let mut sec_counts: BTreeMap<&str, i64> = BTreeMap::new();
    for (_, _, sec) in &items {
        *sec_counts.entry(sec.as_str()).or_insert(0) += 1;
    }
    let feasible_max: i64 = sec_counts
        .values()
        .map(|&cnt| (cnt * i64::from(single_cap_bps)).min(i64::from(eff_sec_cap)))
        .sum();
    let eff_target_i = i64::from(target_total_bps).min(feasible_max) as i32;
    if eff_target_i <= 0 {
        return BTreeMap::new();
    }
    let eff_target = f64::from(eff_target_i);
    let single_cap_f = f64::from(single_cap_bps);
    let sec_cap_f = f64::from(eff_sec_cap);

    let raw_sum: f64 = items.iter().map(|(_, w, _)| *w).sum();
    if !raw_sum.is_finite() || raw_sum <= 0.0 {
        return BTreeMap::new();
    }
    let mut p: Vec<f64> = items
        .iter()
        .map(|(_, w, _)| (*w / raw_sum) * eff_target)
        .collect();

    for _ in 0..64 {
        for v in &mut p {
            if *v > single_cap_f {
                *v = single_cap_f;
            }
        }
        let mut sec_sum: BTreeMap<&str, f64> = BTreeMap::new();
        for (idx, (_, _, sec)) in items.iter().enumerate() {
            *sec_sum.entry(sec.as_str()).or_insert(0.0) += p[idx];
        }
        for (idx, (_, _, sec)) in items.iter().enumerate() {
            let s = sec_sum[sec.as_str()];
            if s > sec_cap_f && s > 0.0 {
                p[idx] *= sec_cap_f / s;
            }
        }

        let mut sec_sum_after: BTreeMap<&str, f64> = BTreeMap::new();
        let mut cur_sum = 0.0_f64;
        for (idx, (_, _, sec)) in items.iter().enumerate() {
            cur_sum += p[idx];
            *sec_sum_after.entry(sec.as_str()).or_insert(0.0) += p[idx];
        }
        let deficit = eff_target - cur_sum;
        if deficit <= 1e-6 {
            break;
        }

        let mut elig_sum = 0.0_f64;
        for (idx, (_, _, sec)) in items.iter().enumerate() {
            if p[idx] < single_cap_f - 1e-9 && sec_sum_after[sec.as_str()] < sec_cap_f - 1e-9 {
                elig_sum += p[idx];
            }
        }
        if elig_sum <= 1e-12 {
            break;
        }
        let mult = 1.0 + deficit / elig_sum;
        for (idx, (_, _, sec)) in items.iter().enumerate() {
            if p[idx] < single_cap_f - 1e-9 && sec_sum_after[sec.as_str()] < sec_cap_f - 1e-9 {
                p[idx] = (p[idx] * mult).min(single_cap_f);
            }
        }
    }

    // 最终一次安全夹紧，确保严格不越单票帽与行业帽
    for v in &mut p {
        if *v > single_cap_f {
            *v = single_cap_f;
        }
    }
    let mut final_sec_sum: BTreeMap<&str, f64> = BTreeMap::new();
    for (idx, (_, _, sec)) in items.iter().enumerate() {
        *final_sec_sum.entry(sec.as_str()).or_insert(0.0) += p[idx];
    }
    for (idx, (_, _, sec)) in items.iter().enumerate() {
        let s = final_sec_sum[sec.as_str()];
        if s > sec_cap_f && s > 0.0 {
            p[idx] *= sec_cap_f / s;
        }
    }

    // 最大余数法整数化（在满足单票与行业约束下严格保序）
    let mut b: Vec<i32> = p
        .iter()
        .map(|&v| (v.floor() as i32).clamp(0, single_cap_bps))
        .collect();
    let mut sec_b: BTreeMap<String, i32> = BTreeMap::new();
    for (idx, (_, _, sec)) in items.iter().enumerate() {
        *sec_b.entry(sec.clone()).or_insert(0) += b[idx];
    }
    // 防浮点微小上溢导致某行业整数和超 1 bps
    for (sec, sum_val) in sec_b.iter_mut() {
        if *sum_val > eff_sec_cap {
            let mut idxs: Vec<usize> = items
                .iter()
                .enumerate()
                .filter(|(_, (_, _, s))| s == sec)
                .map(|(i, _)| i)
                .collect();
            idxs.sort_by(|&a, &c| {
                let fa = p[a] - f64::from(b[a]);
                let fc = p[c] - f64::from(b[c]);
                fa.partial_cmp(&fc)
                    .unwrap_or(Ordering::Equal)
                    .then_with(|| p[a].partial_cmp(&p[c]).unwrap_or(Ordering::Equal))
            });
            for idx in idxs {
                if *sum_val <= eff_sec_cap {
                    break;
                }
                if b[idx] > 0 {
                    b[idx] -= 1;
                    *sum_val -= 1;
                }
            }
        }
    }

    let mut cur_int_sum: i32 = b.iter().copied().sum();
    let mut rem = eff_target_i - cur_int_sum;
    while rem > 0 {
        let mut order: Vec<usize> = (0..items.len()).collect();
        order.sort_by(|&a, &c| {
            let fa = p[a] - f64::from(b[a]);
            let fc = p[c] - f64::from(b[c]);
            fc.partial_cmp(&fa)
                .unwrap_or(Ordering::Equal)
                .then_with(|| p[c].partial_cmp(&p[a]).unwrap_or(Ordering::Equal))
                .then_with(|| a.cmp(&c))
        });
        let mut progressed = false;
        for idx in order {
            if rem <= 0 {
                break;
            }
            let sec = &items[idx].2;
            let sb = sec_b.get(sec).copied().unwrap_or(0);
            if b[idx] < single_cap_bps && sb < eff_sec_cap {
                b[idx] += 1;
                *sec_b.entry(sec.clone()).or_insert(0) += 1;
                cur_int_sum += 1;
                rem -= 1;
                progressed = true;
            }
        }
        if !progressed || cur_int_sum >= eff_target_i {
            break;
        }
    }

    let mut out = BTreeMap::new();
    for (idx, (sym, _, _)) in items.into_iter().enumerate() {
        if b[idx] > 0 {
            out.insert(sym, b[idx]);
        }
    }
    out
}

/// RANK_POWER 桶内柔和打分倾斜配权：
/// 对当期入选 `m` 只标的按上游冻结信号排名 r in {1..=m} 赋初权 w_r ∝ (m + 1 - r)^gamma，
/// 再经单票上限与申万单行业宽顶迭代投影归一化。
pub fn allocate_rank_power_weights(
    selected: &[Symbol],
    ranked: &[Symbol],
    sectors: &BTreeMap<Symbol, String>,
    gamma: f64,
    single_cap_bps: i32,
    sector_cap_bps: i32,
    target_total_bps: i32,
) -> BTreeMap<Symbol, i32> {
    if selected.is_empty() || target_total_bps <= 0 {
        return BTreeMap::new();
    }
    let mut rank_pos: BTreeMap<Symbol, usize> = BTreeMap::new();
    for (i, &s) in ranked.iter().enumerate() {
        rank_pos.entry(s).or_insert(i);
    }
    let mut seen = BTreeSet::new();
    let mut ordered: Vec<(Symbol, usize)> = selected
        .iter()
        .copied()
        .filter(|s| seen.insert(*s))
        .map(|s| (s, rank_pos.get(&s).copied().unwrap_or(usize::MAX)))
        .collect();
    ordered.sort_by(|a, b| a.1.cmp(&b.1).then_with(|| a.0.as_str().cmp(b.0.as_str())));

    let m = ordered.len();
    let g = gamma.max(0.0);
    let raw: Vec<(Symbol, f64)> = ordered
        .into_iter()
        .enumerate()
        .map(|(idx, (sym, _))| {
            let base = (m - idx) as f64; // r = idx + 1 => m + 1 - r = m - idx in [1, m]
            let w = if g == 0.0 { 1.0 } else { base.powf(g) };
            (sym, w)
        })
        .collect();

    project_weights_with_caps(&raw, sectors, single_cap_bps, sector_cap_bps, target_total_bps)
}

/// SOFTMAX 桶内柔和打分倾斜配权：
/// 对当期入选标的按桶内标准化打分 z_i（截断 [-3, 3]）赋初权 w_i ∝ exp(z_i / tau)，
/// 再经单票帽与申万单行业顶迭代投影归一化。
#[allow(clippy::too_many_arguments)]
pub fn allocate_softmax_weights(
    selected: &[Symbol],
    ranked: &[Symbol],
    raw_scores: &BTreeMap<Symbol, f64>,
    sectors: &BTreeMap<Symbol, String>,
    tau: f64,
    single_cap_bps: i32,
    sector_cap_bps: i32,
    target_total_bps: i32,
) -> BTreeMap<Symbol, i32> {
    if selected.is_empty() || target_total_bps <= 0 {
        return BTreeMap::new();
    }
    let mut rank_pos: BTreeMap<Symbol, usize> = BTreeMap::new();
    for (i, &s) in ranked.iter().enumerate() {
        rank_pos.entry(s).or_insert(i);
    }
    let mut seen = BTreeSet::new();
    let mut ordered: Vec<(Symbol, usize)> = selected
        .iter()
        .copied()
        .filter(|s| seen.insert(*s))
        .map(|s| (s, rank_pos.get(&s).copied().unwrap_or(usize::MAX)))
        .collect();
    ordered.sort_by(|a, b| a.1.cmp(&b.1).then_with(|| a.0.as_str().cmp(b.0.as_str())));

    let m = ordered.len();
    let vals: Vec<f64> = ordered
        .iter()
        .filter_map(|(s, _)| raw_scores.get(s).copied().filter(|v| v.is_finite()))
        .collect();
    let (mean, std) = if vals.len() >= 2 {
        let nf = vals.len() as f64;
        let mu = vals.iter().sum::<f64>() / nf;
        let var = vals.iter().map(|v| (v - mu).powi(2)).sum::<f64>() / nf;
        (mu, var.sqrt())
    } else {
        (0.0, 0.0)
    };

    let eff_tau = tau.max(0.05);
    let mut logits: Vec<(Symbol, f64)> = Vec::with_capacity(m);
    let mut max_logit = f64::NEG_INFINITY;
    for (sym, _) in ordered {
        let z = if std > 1e-12 {
            raw_scores
                .get(&sym)
                .copied()
                .filter(|v| v.is_finite())
                .map(|v| ((v - mean) / std).clamp(-3.0, 3.0))
                .unwrap_or(0.0)
        } else {
            0.0
        };
        let logit = z / eff_tau;
        if logit > max_logit {
            max_logit = logit;
        }
        logits.push((sym, logit));
    }
    let raw: Vec<(Symbol, f64)> = logits
        .into_iter()
        .map(|(sym, logit)| (sym, (logit - max_logit).exp()))
        .collect();

    project_weights_with_caps(&raw, sectors, single_cap_bps, sector_cap_bps, target_total_bps)
}

/// 温和市值均衡策略（严格限定在组合层，零修改上游 Alpha 截面排名）。
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum CapBalancePolicy {
    /// MB-0：无额外市值均衡（沿用流动性/20亿基础护栏）
    None,
    /// MB-1：核心大中盘席位软下限（300 成分 ∪ 流通市值 >= cap_yi 亿，占比 >= min_pct%）
    LargeMidMinPct { min_pct: usize, cap_yi: i64 },
    /// MB-2：流通市值准入门槛抬升（由 PoolFilter 执行，如 40/60 亿）
    MinCircCapYi(i64),
    /// MB-3a：对数流通市值平滑倾斜（不改入选名单，夹紧于 [clip_lo_bps, clip_hi_bps] / 10000）
    LogCapTilt {
        gamma_bps: i32,
        clip_lo_bps: i32,
        clip_hi_bps: i32,
    },
    /// MB-3b：非 300/500 小盘单票帽收紧（如 120 bps），溢出回流 300/500 核心桶
    SatelliteSingleCap { sat_cap_bps: i32 },
}

impl CapBalancePolicy {
    pub fn from_params(mode: &str, param: i32, base_min_circ_cap_yi: i64) -> StrategyResult<Self> {
        match mode {
            "NONE" => Ok(Self::None),
            "LARGE_MID_MIN" => {
                let pct = param.clamp(0, 100) as usize;
                if pct == 0 {
                    Ok(Self::None)
                } else {
                    Ok(Self::LargeMidMinPct {
                        min_pct: pct,
                        cap_yi: 150,
                    })
                }
            }
            "MIN_CIRC_CAP" => {
                let yi = i64::from(param.max(0)).max(base_min_circ_cap_yi);
                Ok(Self::MinCircCapYi(yi))
            }
            "LOG_CAP_TILT" => {
                if param <= 0 {
                    Ok(Self::None)
                } else {
                    // param 为 gamma*100（如 100 -> gamma=1.0, 200 -> gamma=2.0）
                    Ok(Self::LogCapTilt {
                        gamma_bps: param * 100,
                        clip_lo_bps: 6500,
                        clip_hi_bps: 15500,
                    })
                }
            }
            "SAT_SINGLE_CAP" => {
                let cap = param.clamp(20, 300);
                Ok(Self::SatelliteSingleCap { sat_cap_bps: cap })
            }
            other => Err(format!("invalid cap_balance_mode: {other}")),
        }
    }
}

pub fn sector_label(ctx: &BarOpenContext<'_>, sym: Symbol) -> String {
    ctx.industry(sym)
        .map(|ind| ind.sector_str().to_owned())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "__UNKNOWN__".to_owned())
}

pub fn prev_circ_cap_yi(ctx: &BarOpenContext<'_>, sym: Symbol) -> Option<f64> {
    ctx.share_capital(sym)
        .and_then(|sc| sc.prev_circulating_market_cap_opt())
        .map(|m| m.to_f64() / 1e8)
        .filter(|v| v.is_finite() && *v > 0.0)
}

/// 将单票权重截断在 `cap_bps` 以内；若有溢出则按比例向未触顶标的再分配。
pub fn apply_single_weight_cap(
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

/// MB-3a：按对数流通市值对已选权重执行平滑倾斜（不改变入选股票名单）。
pub fn apply_log_cap_tilt_from_caps(
    weights: &BTreeMap<Symbol, i32>,
    cap_yi_map: &BTreeMap<Symbol, f64>,
    gamma: f64,
    clip_lo: f64,
    clip_hi: f64,
    max_single_cap_bps: i32,
    max_total_bps: i32,
) -> BTreeMap<Symbol, i32> {
    if weights.is_empty() || gamma <= 0.0 {
        return apply_single_weight_cap(weights, max_single_cap_bps, max_total_bps);
    }
    let orig_sum: i64 = weights.values().map(|&w| i64::from(w.max(0))).sum();
    let target_sum = orig_sum.min(i64::from(max_total_bps));
    if target_sum <= 0 {
        return BTreeMap::new();
    }

    let mut ln_caps: Vec<(Symbol, f64)> = Vec::with_capacity(weights.len());
    for &sym in weights.keys() {
        if let Some(&yi) = cap_yi_map.get(&sym)
            && yi > 0.0
            && yi.is_finite()
        {
            ln_caps.push((sym, yi.max(2.0).ln()));
        }
    }
    if ln_caps.is_empty() {
        return apply_single_weight_cap(weights, max_single_cap_bps, max_total_bps);
    }
    let mean_ln = ln_caps.iter().map(|(_, v)| *v).sum::<f64>() / (ln_caps.len() as f64);
    if mean_ln <= 1e-6 {
        return apply_single_weight_cap(weights, max_single_cap_bps, max_total_bps);
    }

    let mut tilted_f: Vec<(Symbol, f64)> = Vec::with_capacity(weights.len());
    let mut tot_f = 0.0_f64;
    for (&sym, &w) in weights {
        if w <= 0 {
            continue;
        }
        let mult = cap_yi_map
            .get(&sym)
            .copied()
            .filter(|v| v.is_finite() && *v > 0.0)
            .map(|yi| (yi.max(2.0).ln() / mean_ln).powf(gamma).clamp(clip_lo, clip_hi))
            .unwrap_or(1.0);
        let wf = f64::from(w) * mult;
        tilted_f.push((sym, wf));
        tot_f += wf;
    }
    if tot_f <= 0.0 {
        return BTreeMap::new();
    }
    let mut out = BTreeMap::new();
    for (sym, wf) in tilted_f {
        let bps = ((wf / tot_f) * (target_sum as f64)).round() as i32;
        if bps > 0 {
            out.insert(sym, bps);
        }
    }
    apply_single_weight_cap(&out, max_single_cap_bps, max_total_bps)
}

/// MB-3b：对卫星桶单票施加更紧上限 `sat_cap_bps`，溢出等比回流至核心桶（依 `csi1000_is_core` 动态切换）。
pub fn apply_satellite_single_cap(
    weights: &BTreeMap<Symbol, i32>,
    buckets: &BucketSnapshot,
    sat_cap_bps: i32,
    core_cap_bps: i32,
    max_total_bps: i32,
    csi1000_is_core: bool,
) -> BTreeMap<Symbol, i32> {
    if weights.is_empty() || max_total_bps <= 0 {
        return BTreeMap::new();
    }
    let orig_sum: i64 = weights.values().map(|&w| i64::from(w.max(0))).sum();
    let target_sum = orig_sum.min(i64::from(max_total_bps));
    let mut out: BTreeMap<Symbol, i32> = BTreeMap::new();
    for (&sym, &w) in weights {
        if w <= 0 {
            continue;
        }
        let cap = if buckets.is_core(sym, csi1000_is_core) {
            core_cap_bps
        } else {
            sat_cap_bps.min(core_cap_bps)
        };
        out.insert(sym, w.min(cap));
    }

    for _ in 0..8 {
        let cur_sum: i64 = out.values().map(|&w| i64::from(w)).sum();
        let deficit = target_sum - cur_sum;
        if deficit <= 0 {
            break;
        }
        let room_sum: i64 = out
            .iter()
            .map(|(&s, &w)| {
                let cap = if buckets.is_core(s, csi1000_is_core) {
                    core_cap_bps
                } else {
                    sat_cap_bps.min(core_cap_bps)
                };
                i64::from((cap - w).max(0))
            })
            .sum();
        if room_sum <= 0 {
            break;
        }
        let mut added = 0_i64;
        for (&s, w) in out.iter_mut() {
            let cap = if buckets.is_core(s, csi1000_is_core) {
                core_cap_bps
            } else {
                sat_cap_bps.min(core_cap_bps)
            };
            let room = i64::from((cap - *w).max(0));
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

/// 严格因果（<= T-1）计算当前卫星桶过去 `window` 日的年化实现波动率。
pub fn estimate_satellite_annual_vol(
    ctx: &BarOpenContext<'_>,
    sat_weights: &BTreeMap<Symbol, i32>,
    window: usize,
) -> Option<f64> {
    if sat_weights.is_empty() || window < 10 {
        return None;
    }
    let mut num: BTreeMap<i32, f64> = BTreeMap::new();
    let mut den: BTreeMap<i32, f64> = BTreeMap::new();
    for (&sym, &w) in sat_weights {
        if w <= 0 {
            continue;
        }
        let wf = f64::from(w);
        for b in ctx.history(sym, window, AdjustMode::Forward) {
            if b.trade_status != TradeStatus::Trading || b.trade_date.is_none() {
                continue;
            }
            let (c, pc) = (b.close.raw(), b.pre_close.raw());
            if c > 0 && pc > 0 {
                let r = (c - pc) as f64 / pc as f64;
                if r.is_finite() {
                    *num.entry(b.trade_date.0).or_insert(0.0) += wf * r;
                    *den.entry(b.trade_date.0).or_insert(0.0) += wf;
                }
            }
        }
    }
    let mut rets = Vec::with_capacity(num.len());
    for (d, n_val) in num {
        if let Some(&d_val) = den.get(&d)
            && d_val > 0.0
        {
            let r = n_val / d_val;
            if r.is_finite() {
                rets.push(r);
            }
        }
    }
    if rets.len() < 15 {
        return None;
    }
    let nf = rets.len() as f64;
    let mean = rets.iter().sum::<f64>() / nf;
    let var = rets.iter().map(|r| (r - mean).powi(2)).sum::<f64>() / (nf - 1.0);
    let ann_vol = (var * 252.0).sqrt();
    (ann_vol.is_finite() && ann_vol > 1e-4).then_some(ann_vol)
}

/// 带卫星仓位上限 `eff_sat_max_pct` 与单行业宽顶的选股器（超限顺延从核心桶补齐）。
#[allow(clippy::too_many_arguments)]
fn select_with_sat_cap(
    ctx: &BarOpenContext<'_>,
    ranked: &[Symbol],
    expiring_held: &BTreeSet<Symbol>,
    locked: &LockedPositions,
    pool_filter: &PoolFilter,
    buckets: &BucketSnapshot,
    top_k: usize,
    hold_buffer_k: usize,
    max_sector_pct: usize,
    eff_sat_max_pct: usize,
    csi1000_is_core: bool,
) -> Vec<Symbol> {
    let sat_k_cap = (top_k * eff_sat_max_pct) / 100;
    let max_per_sec = ((top_k * max_sector_pct) / 100).max(1);
    let phase = ctx.trading_phase();

    let mut eligible_buf: Vec<(Symbol, BarView, String, bool)> =
        Vec::with_capacity(hold_buffer_k + 32);
    let mut selected: Vec<Symbol> = Vec::with_capacity(top_k);
    let mut selected_set: BTreeSet<Symbol> = BTreeSet::new();
    let mut sec_counts = locked.locked_sector_counts.clone();
    let mut sat_count = 0_usize;
    let mut buffer_done = false;

    let try_add = |sym: Symbol,
                   sec: &str,
                   is_sat: bool,
                   selected: &mut Vec<Symbol>,
                   selected_set: &mut BTreeSet<Symbol>,
                   sec_counts: &mut BTreeMap<String, usize>,
                   sat_count: &mut usize| {
        if selected.len() >= top_k || selected_set.contains(&sym) {
            return;
        }
        if is_sat && *sat_count >= sat_k_cap {
            return;
        }
        let sc = sec_counts.get(sec).copied().unwrap_or(0);
        if sc >= max_per_sec {
            return;
        }
        selected_set.insert(sym);
        selected.push(sym);
        *sec_counts.entry(sec.to_owned()).or_insert(0) += 1;
        if is_sat {
            *sat_count += 1;
        }
    };

    let flush_buf = |buf: &[(Symbol, BarView, String, bool)],
                     selected: &mut Vec<Symbol>,
                     selected_set: &mut BTreeSet<Symbol>,
                     sec_counts: &mut BTreeMap<String, usize>,
                     sat_count: &mut usize| {
        let cap = hold_buffer_k.min(buf.len());
        for (s, _, sec, is_sat) in &buf[..cap] {
            if expiring_held.contains(s) {
                try_add(*s, sec, *is_sat, selected, selected_set, sec_counts, sat_count);
            }
        }
        for (s, bar, sec, is_sat) in buf {
            if !is_limit_up_locked(bar, phase) {
                try_add(*s, sec, *is_sat, selected, selected_set, sec_counts, sat_count);
            }
        }
    };

    for &sym in ranked {
        if buffer_done && selected.len() >= top_k {
            break;
        }
        if locked.locked.contains(&sym) || selected_set.contains(&sym) {
            continue;
        }
        let Some(bar) = pool_filter.check_eligible(ctx, sym) else {
            continue;
        };
        let sec = sector_label(ctx, sym);
        let is_sat = buckets.is_satellite(sym, csi1000_is_core);
        if !buffer_done {
            eligible_buf.push((sym, bar, sec, is_sat));
            if eligible_buf.len() >= hold_buffer_k {
                buffer_done = true;
                flush_buf(
                    &eligible_buf,
                    &mut selected,
                    &mut selected_set,
                    &mut sec_counts,
                    &mut sat_count,
                );
            }
        } else if !is_limit_up_locked(&bar, phase) {
            try_add(
                sym,
                &sec,
                is_sat,
                &mut selected,
                &mut selected_set,
                &mut sec_counts,
                &mut sat_count,
            );
        }
    }
    if !buffer_done {
        flush_buf(
            &eligible_buf,
            &mut selected,
            &mut selected_set,
            &mut sec_counts,
            &mut sat_count,
        );
    }
    selected
}

/// 分池独立配额与池内独立缓冲带配置（`routing_mode = 1`）。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ExplicitSubpoolConfig {
    pub quota_800_k: usize,
    pub quota_1000_k: usize,
    pub quota_sat_k: usize,
    pub hold_buffer_800_k: usize,
    pub hold_buffer_1000_k: usize,
    pub hold_buffer_sat_k: usize,
}

/// 纯选股核心（`routing_mode = 1`）：基于各池已按本池信号排好序并完成可投过滤的候选列表执行独立配额、池内独立缓冲带、全局行业帽顺延与跨池兜底。
/// 每条候选元组为 `(symbol, limit_up_locked, sector_label)`。
#[allow(clippy::too_many_arguments)]
pub fn select_explicit_subpool_from_eligible(
    elig_800: &[(Symbol, bool, String)],
    elig_1000: &[(Symbol, bool, String)],
    elig_sat: &[(Symbol, bool, String)],
    expiring_held: &BTreeSet<Symbol>,
    initial_sector_counts: &BTreeMap<String, usize>,
    top_k: usize,
    max_sector_pct: usize,
    cfg: ExplicitSubpoolConfig,
) -> (Vec<Symbol>, [usize; 3]) {
    if top_k == 0 {
        return (Vec::new(), [0; 3]);
    }
    let max_per_sec = ((top_k * max_sector_pct) / 100).max(1);
    let mut selected: Vec<Symbol> = Vec::with_capacity(top_k);
    let mut selected_set: BTreeSet<Symbol> = BTreeSet::new();
    let mut sec_counts = initial_sector_counts.clone();
    let mut pool_counts = [0_usize; 3];

    let fill_one_pool = |elig: &[(Symbol, bool, String)],
                         target_k: usize,
                         buf_k: usize,
                         pool_idx: usize,
                         selected: &mut Vec<Symbol>,
                         selected_set: &mut BTreeSet<Symbol>,
                         sec_counts: &mut BTreeMap<String, usize>,
                         pool_counts: &mut [usize; 3]| {
        if target_k == 0 || elig.is_empty() {
            return;
        }
        let mut added = 0_usize;
        let cap = buf_k.min(elig.len());
        // Pass 1: 池内独立滞回缓冲带保留到期老仓
        for (sym, _, sec) in &elig[..cap] {
            if added >= target_k || selected.len() >= top_k {
                return;
            }
            if !expiring_held.contains(sym) || selected_set.contains(sym) {
                continue;
            }
            let sc = sec_counts.get(sec).copied().unwrap_or(0);
            if sc >= max_per_sec {
                continue;
            }
            selected_set.insert(*sym);
            selected.push(*sym);
            *sec_counts.entry(sec.clone()).or_insert(0) += 1;
            added += 1;
            pool_counts[pool_idx] += 1;
        }
        // Pass 2: 本池顺延补满（含本池行业上限顺延下一名）
        for (sym, limit_up, sec) in elig {
            if added >= target_k || selected.len() >= top_k {
                return;
            }
            if selected_set.contains(sym) || *limit_up {
                continue;
            }
            let sc = sec_counts.get(sec).copied().unwrap_or(0);
            if sc >= max_per_sec {
                continue;
            }
            selected_set.insert(*sym);
            selected.push(*sym);
            *sec_counts.entry(sec.clone()).or_insert(0) += 1;
            added += 1;
            pool_counts[pool_idx] += 1;
        }
    };

    fill_one_pool(
        elig_800,
        cfg.quota_800_k,
        cfg.hold_buffer_800_k,
        0,
        &mut selected,
        &mut selected_set,
        &mut sec_counts,
        &mut pool_counts,
    );
    fill_one_pool(
        elig_1000,
        cfg.quota_1000_k,
        cfg.hold_buffer_1000_k,
        1,
        &mut selected,
        &mut selected_set,
        &mut sec_counts,
        &mut pool_counts,
    );
    if cfg.quota_sat_k > 0 {
        fill_one_pool(
            elig_sat,
            cfg.quota_sat_k,
            cfg.hold_buffer_sat_k,
            2,
            &mut selected,
            &mut selected_set,
            &mut sec_counts,
            &mut pool_counts,
        );
    }

    // 跨池兜底补齐：严格仅当总席位未满时按 Pool_800 -> Pool_1000 顺延（quota_sat_k==0 绝不触碰 Pool_Sat）
    let mut spill_pool = |elig: &[(Symbol, bool, String)], pool_idx: usize| {
        if selected.len() >= top_k {
            return;
        }
        for (sym, limit_up, sec) in elig {
            if selected.len() >= top_k {
                return;
            }
            if selected_set.contains(sym) || *limit_up {
                continue;
            }
            let sc = sec_counts.get(sec).copied().unwrap_or(0);
            if sc >= max_per_sec {
                continue;
            }
            selected_set.insert(*sym);
            selected.push(*sym);
            *sec_counts.entry(sec.clone()).or_insert(0) += 1;
            pool_counts[pool_idx] += 1;
        }
    };
    spill_pool(elig_800, 0);
    spill_pool(elig_1000, 1);
    if cfg.quota_sat_k > 0 {
        spill_pool(elig_sat, 2);
    }

    (selected, pool_counts)
}

/// 分池独立配额选股器（`routing_mode = 1`）：
/// - `Pool_800` 仅按 `ranked_800` 排序并应用 `hold_buffer_800_k` 选满 `quota_800_k`；
/// - `Pool_1000` 仅按 `ranked_1000` 排序并应用 `hold_buffer_1000_k` 选满 `quota_1000_k`；
/// - `quota_sat_k > 0` 时 `Pool_Sat` 仅按 `ranked_sat` 排序并应用 `hold_buffer_sat_k` 选满 `quota_sat_k`；
/// - 单池遇全局行业上限 `max_sector_pct` 阻挡时优先顺延本池下一名补位；
/// - 若某池可投候选不足导致总人数 `< top_k`，仅按 `Pool_800 -> Pool_1000` 兜底（当 `quota_sat_k > 0` 时最后才用 `Pool_Sat`）。
#[allow(clippy::too_many_arguments)]
pub fn select_explicit_subpool_sleeves(
    ctx: &BarOpenContext<'_>,
    ranked_800: &[Symbol],
    ranked_1000: &[Symbol],
    ranked_sat: &[Symbol],
    expiring_held: &BTreeSet<Symbol>,
    locked: &LockedPositions,
    pool_filter: &PoolFilter,
    buckets: &BucketSnapshot,
    top_k: usize,
    max_sector_pct: usize,
    cfg: ExplicitSubpoolConfig,
) -> (Vec<Symbol>, [usize; 3]) {
    use crate::universe_bucket::RoutingPool;

    if top_k == 0 {
        return (Vec::new(), [0; 3]);
    }
    let phase = ctx.trading_phase();
    let collect_pool = |src: &[Symbol], target_pool: RoutingPool| -> Vec<(Symbol, bool, String)> {
        let mut out = Vec::new();
        let mut seen = BTreeSet::new();
        for &sym in src {
            if buckets.routing_pool(sym) != target_pool {
                continue;
            }
            if locked.locked.contains(&sym) || !seen.insert(sym) {
                continue;
            }
            if let Some(bar) = pool_filter.check_eligible(ctx, sym) {
                let sec = sector_label(ctx, sym);
                out.push((sym, is_limit_up_locked(&bar, phase), sec));
            }
        }
        out
    };

    let elig_800 = collect_pool(ranked_800, RoutingPool::Pool800);
    let elig_1000 = collect_pool(ranked_1000, RoutingPool::Pool1000);
    let elig_sat = if cfg.quota_sat_k > 0 {
        collect_pool(ranked_sat, RoutingPool::PoolSat)
    } else {
        Vec::new()
    };

    select_explicit_subpool_from_eligible(
        &elig_800,
        &elig_1000,
        &elig_sat,
        expiring_held,
        &locked.locked_sector_counts,
        top_k,
        max_sector_pct,
        cfg,
    )
}

/// 5 日错峰分桶选股与温和市值均衡/卫星上限配置引擎。
pub struct StockAllocator {
    pub top_k: usize,
    pub hold_buffer_k: usize,
    pub max_sector_pct: usize,
    pub max_single_weight_bps: i32,
    pub max_stock_weight_bps: i32,
    pub weight_mode: StockWeightMode,
    pub cap_policy: CapBalancePolicy,
    pub pool_filter: PoolFilter,
    pub allocator: WeightAllocator,
    pub book: TrancheBook,
    pub executor: ThreePassExecutor,
    pub last_eff_sat_cap_pct: usize,
}

impl StockAllocator {
    fn allocate_selected_weights(
        &self,
        ctx: &BarOpenContext<'_>,
        selected: &[Symbol],
        ranked: &[Symbol],
        raw_scores: &BTreeMap<Symbol, f64>,
        avail_bps: i32,
    ) -> StrategyResult<BTreeMap<Symbol, i32>> {
        match self.weight_mode {
            StockWeightMode::Equal => self.allocator.allocate_bps(ctx, selected, avail_bps),
            StockWeightMode::RankPower { power_bps } => {
                let sectors: BTreeMap<Symbol, String> = selected
                    .iter()
                    .map(|&s| (s, sector_label(ctx, s)))
                    .collect();
                let sec_cap_bps = sector_weight_cap_bps(avail_bps, self.max_sector_pct);
                Ok(allocate_rank_power_weights(
                    selected,
                    ranked,
                    &sectors,
                    f64::from(power_bps) / 100.0,
                    self.max_single_weight_bps,
                    sec_cap_bps,
                    avail_bps,
                ))
            }
            StockWeightMode::Softmax { temp_bps } => {
                let sectors: BTreeMap<Symbol, String> = selected
                    .iter()
                    .map(|&s| (s, sector_label(ctx, s)))
                    .collect();
                let sec_cap_bps = sector_weight_cap_bps(avail_bps, self.max_sector_pct);
                Ok(allocate_softmax_weights(
                    selected,
                    ranked,
                    raw_scores,
                    &sectors,
                    f64::from(temp_bps) / 100.0,
                    self.max_single_weight_bps,
                    sec_cap_bps,
                    avail_bps,
                ))
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    pub fn build_and_push_tranche(
        &mut self,
        ctx: &BarOpenContext<'_>,
        ranked: &[Symbol],
        raw_scores: &BTreeMap<Symbol, f64>,
        locked: &LockedPositions,
        buckets: &BucketSnapshot,
        satellite_max_pct: usize,
        sat_vol_budget_pct: usize,
        csi1000_is_core: bool,
    ) -> StrategyResult<()> {
        let expiring = self.book.current_slot_symbols();

        // 计算有效卫星仓位上限（若开启 sat_vol_budget_pct，严格用 <=T-1 卫星桶 60d 波动率动态缩放并回填核心桶）
        let mut eff_sat_max_pct = satellite_max_pct.min(100);
        if sat_vol_budget_pct > 0 && !self.book.is_empty() {
            let cur_basket = self.book.target_weights_bps();
            let cur_sat: BTreeMap<Symbol, i32> = cur_basket
                .into_iter()
                .filter(|&(s, w)| w > 0 && buckets.is_satellite(s, csi1000_is_core))
                .collect();
            if let Some(sat_vol) = estimate_satellite_annual_vol(ctx, &cur_sat, 60) {
                let vol_cap_pct = (((sat_vol_budget_pct as f64) / 100.0) / sat_vol * 100.0)
                    .floor()
                    .clamp(5.0, eff_sat_max_pct as f64) as usize;
                eff_sat_max_pct = eff_sat_max_pct.min(vol_cap_pct);
            }
        }
        self.last_eff_sat_cap_pct = eff_sat_max_pct;

        let tranche = match self.cap_policy {
            CapBalancePolicy::LargeMidMinPct { min_pct, cap_yi } if min_pct > 0 => self
                .build_large_mid_tranche(
                    ctx,
                    ranked,
                    raw_scores,
                    &expiring,
                    locked,
                    buckets,
                    min_pct,
                    cap_yi,
                )?,
            _ if eff_sat_max_pct < 100 => {
                let sel = select_with_sat_cap(
                    ctx,
                    ranked,
                    &expiring,
                    locked,
                    &self.pool_filter,
                    buckets,
                    self.top_k,
                    self.hold_buffer_k,
                    self.max_sector_pct,
                    eff_sat_max_pct,
                    csi1000_is_core,
                );
                if sel.is_empty() {
                    BTreeMap::new()
                } else {
                    let raw = self.allocate_selected_weights(
                        ctx,
                        &sel,
                        ranked,
                        raw_scores,
                        self.max_stock_weight_bps,
                    )?;
                    self.finalize_tranche_weights(ctx, &raw, buckets, csi1000_is_core)
                }
            }
            _ => {
                let cfg = TopKBufferConfig::new(self.top_k, self.hold_buffer_k, self.max_sector_pct);
                let sel = select_topk_with_buffer(
                    ctx,
                    ranked,
                    &expiring,
                    &locked.locked,
                    &locked.locked_sector_counts,
                    &self.pool_filter,
                    &cfg,
                )?;
                if sel.selected.is_empty() {
                    BTreeMap::new()
                } else {
                    let raw = self.allocate_selected_weights(
                        ctx,
                        &sel.selected,
                        ranked,
                        raw_scores,
                        self.max_stock_weight_bps,
                    )?;
                    self.finalize_tranche_weights(ctx, &raw, buckets, csi1000_is_core)
                }
            }
        };

        if !tranche.is_empty() {
            self.book.push_tranche(tranche)?;
        }
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    pub fn build_and_push_subpool_tranche(
        &mut self,
        ctx: &BarOpenContext<'_>,
        ranked_800: &[Symbol],
        ranked_1000: &[Symbol],
        ranked_sat: &[Symbol],
        raw_scores_ref: &BTreeMap<Symbol, f64>,
        locked: &LockedPositions,
        buckets: &BucketSnapshot,
        subpool_cfg: ExplicitSubpoolConfig,
        csi1000_is_core: bool,
    ) -> StrategyResult<[usize; 3]> {
        let expiring = self.book.current_slot_symbols();
        let (sel, pool_counts) = select_explicit_subpool_sleeves(
            ctx,
            ranked_800,
            ranked_1000,
            ranked_sat,
            &expiring,
            locked,
            &self.pool_filter,
            buckets,
            self.top_k,
            self.max_sector_pct,
            subpool_cfg,
        );
        self.last_eff_sat_cap_pct = if self.top_k > 0 {
            ((subpool_cfg.quota_sat_k * 100) / self.top_k).min(100)
        } else {
            0
        };
        if !sel.is_empty() {
            let raw = self.allocate_selected_weights(
                ctx,
                &sel,
                ranked_800,
                raw_scores_ref,
                self.max_stock_weight_bps,
            )?;
            let tranche = self.finalize_tranche_weights(ctx, &raw, buckets, csi1000_is_core);
            if !tranche.is_empty() {
                self.book.push_tranche(tranche)?;
            }
        }
        Ok(pool_counts)
    }

    #[allow(clippy::too_many_arguments)]
    fn build_large_mid_tranche(
        &self,
        ctx: &BarOpenContext<'_>,
        ranked: &[Symbol],
        raw_scores: &BTreeMap<Symbol, f64>,
        expiring: &BTreeSet<Symbol>,
        locked: &LockedPositions,
        buckets: &BucketSnapshot,
        min_pct: usize,
        cap_yi: i64,
    ) -> StrategyResult<BTreeMap<Symbol, i32>> {
        let cap_thresh = cap_yi as f64;
        let ranked_lm: Vec<Symbol> = ranked
            .iter()
            .copied()
            .filter(|&s| {
                buckets.is_csi300_union(s)
                    || prev_circ_cap_yi(ctx, s).is_some_and(|yi| yi >= cap_thresh)
            })
            .collect();

        if min_pct >= 100 {
            let cfg = TopKBufferConfig::new(self.top_k, self.hold_buffer_k, self.max_sector_pct);
            let sel = select_topk_with_buffer(
                ctx,
                &ranked_lm,
                expiring,
                &locked.locked,
                &locked.locked_sector_counts,
                &self.pool_filter,
                &cfg,
            )?;
            if sel.selected.is_empty() {
                return Ok(BTreeMap::new());
            }
            let raw = self.allocate_selected_weights(
                ctx,
                &sel.selected,
                &ranked_lm,
                raw_scores,
                self.max_stock_weight_bps,
            )?;
            return Ok(apply_single_weight_cap(
                &raw,
                self.max_single_weight_bps,
                self.max_stock_weight_bps,
            ));
        }

        let lm_k = ((self.top_k * min_pct + 50) / 100)
            .max(1)
            .min(self.top_k.saturating_sub(1).max(1));
        let rem_k = self.top_k.saturating_sub(lm_k).max(1);
        let lm_hold_k = ((self.hold_buffer_k * min_pct + 50) / 100).max(lm_k);
        let rem_hold_k = self.hold_buffer_k.saturating_sub(lm_hold_k).max(rem_k);
        let lm_bps = ((i64::from(self.max_stock_weight_bps) * (min_pct as i64)) / 100) as i32;

        let lm_cfg = TopKBufferConfig::new(lm_k, lm_hold_k, self.max_sector_pct);
        let lm_sel = select_topk_with_buffer(
            ctx,
            &ranked_lm,
            expiring,
            &locked.locked,
            &locked.locked_sector_counts,
            &self.pool_filter,
            &lm_cfg,
        )?;
        let lm_w = if lm_sel.selected.is_empty() {
            BTreeMap::new()
        } else {
            self.allocate_selected_weights(ctx, &lm_sel.selected, &ranked_lm, raw_scores, lm_bps)?
        };
        let lm_used: i32 = lm_w.values().copied().sum();
        let rem_bps = (self.max_stock_weight_bps - lm_used).max(0);

        let mut locked_plus_lm = locked.locked_sector_counts.clone();
        for &s in lm_w.keys() {
            *locked_plus_lm.entry(sector_label(ctx, s)).or_insert(0) += 1;
        }
        let ranked_rem: Vec<Symbol> = ranked
            .iter()
            .copied()
            .filter(|s| !lm_w.contains_key(s))
            .collect();

        let rem_cfg = TopKBufferConfig::new(rem_k, rem_hold_k, self.max_sector_pct);
        let rem_sel = select_topk_with_buffer(
            ctx,
            &ranked_rem,
            expiring,
            &locked.locked,
            &locked_plus_lm,
            &self.pool_filter,
            &rem_cfg,
        )?;
        let rem_w = if rem_sel.selected.is_empty() || rem_bps <= 0 {
            BTreeMap::new()
        } else {
            self.allocate_selected_weights(
                ctx,
                &rem_sel.selected,
                &ranked_rem,
                raw_scores,
                rem_bps,
            )?
        };

        let mut merged = lm_w;
        for (s, w) in rem_w {
            if w > 0 {
                *merged.entry(s).or_insert(0) += w;
            }
        }
        Ok(apply_single_weight_cap(
            &merged,
            self.max_single_weight_bps,
            self.max_stock_weight_bps,
        ))
    }

    fn finalize_tranche_weights(
        &self,
        ctx: &BarOpenContext<'_>,
        raw: &BTreeMap<Symbol, i32>,
        buckets: &BucketSnapshot,
        csi1000_is_core: bool,
    ) -> BTreeMap<Symbol, i32> {
        match self.cap_policy {
            CapBalancePolicy::LogCapTilt {
                gamma_bps,
                clip_lo_bps,
                clip_hi_bps,
            } => {
                let mut cap_map = BTreeMap::new();
                for &s in raw.keys() {
                    if let Some(yi) = prev_circ_cap_yi(ctx, s) {
                        cap_map.insert(s, yi);
                    }
                }
                apply_log_cap_tilt_from_caps(
                    raw,
                    &cap_map,
                    f64::from(gamma_bps) / 10_000.0,
                    f64::from(clip_lo_bps) / 10_000.0,
                    f64::from(clip_hi_bps) / 10_000.0,
                    self.max_single_weight_bps,
                    self.max_stock_weight_bps,
                )
            }
            CapBalancePolicy::SatelliteSingleCap { sat_cap_bps } => apply_satellite_single_cap(
                raw,
                buckets,
                sat_cap_bps,
                self.max_single_weight_bps,
                self.max_stock_weight_bps,
                csi1000_is_core,
            ),
            _ => apply_single_weight_cap(raw, self.max_single_weight_bps, self.max_stock_weight_bps),
        }
    }
}
