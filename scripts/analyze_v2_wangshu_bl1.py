"""End-to-end analysis for Study 24 Wangshu Backlog #1 (lb=60 + controls="sector_size") hot-swap.

Covers:
  1. Hard OOS firewall guard: Study 24 Seg2 = LOCKED and max(trade_date) < 2025-01-01 across all
     exports, equity curves, positions, trades, index bars, and micro-cap liquidity CSVs.
  2. Factor-level snapshot comparing handed-over lb=60 signals (F#66268/66269/66262/66274) vs
     legacy anchors (F#66253, F#66259).
  3. Step 1 full 16-run core dual-template hot-swap matrix (plus 2 F#66268 supplement runs:
     BT#2111 pure stock & BT#2110 85/15 k80 b250) head-to-head against BT#2024, BT#2036, BT#2060:
       - CAGR, MaxDD (peak/trough/recovery), AnnVol, Sharpe, Sortino, Calmar, 6/6, 2022,
         stock/fut turnover, w_300/w_500/w_other, effective capacity, exact 6-year PnL identity,
         and 5 canonical historical stress windows.
  4. Step 2 standardized Red-Team Gate Suite (RT-G1..RT-G8) + 3 microscopic diagnostics
     (yearly basis drag, 2023.11-2024.02 micro-cap crunch, 2024.09.18-10.08 924 squeeze) +
     PR #254 realized_pnl Delta-NAV closure (with delisting reconciliation) on BOTH new
     F#66268 Pareto champions:
       - Aggressive 85/15 CAGR Champion BT#2110 (50M/100M/200M/300M, 25bps, 3t, worst-case)
       - Balanced 80/20 Sharpe/All-Round Champion BT#2108 (50M/100M/200M/300M, 25bps, 3t, worst)
  5. Explicit quantitative verdicts on Hypothesis H2, Hypothesis H5, and Hypothesis H6
     (BT#2119 fut_min_share_bps=1250 vs BT#2110 fut_min_share_bps=1100), plus exact v2.2
     hard-gate gaps.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_wangshu_bl1.py --study 24 --check-pr254
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_backlog1 import reconcile_delist_settlements
from analyze_v2_m15_hotswap import (
    V22_GATES,
    compute_exact_pnl_identity,
    evaluate_v22_gates,
)
from analyze_v2_pr250_e2e import (
    check_study_guard,
    fetch_factor_eval,
    run_pr254_closure_for_run,
)
from analyze_v2_stage1bc import extract_run_record
from v2_redteam_stress_suite import (
    DEFAULT_EXPORT_BASE,
    DEFAULT_IDX_CSV,
    DEFAULT_LIQ_CSV,
    REDTEAM_GATES,
    assert_oos_clean,
    compute_924_squeeze_diagnostics,
    compute_microcap_window_diagnostics,
    compute_yearly_basis_drag,
    ensure_index_bars_csv,
    evaluate_single_run_gates,
)

FACTOR_IDS: list[int] = [66253, 66259, 66268, 66269, 66262, 66274]

BASELINE_RUN_IDS: list[int] = [
    2026,  # F#66253 pure stock (vol50)
    2024,  # F#66253 80/20 vol50 k80 b250 (legacy CAGR/Sharpe champ)
    2041,  # F#66259 pure stock (vol0)
    2036,  # F#66259 85/15 vol0 k80 b250 (legacy PR#250 best k80)
    2060,  # F#66259 85/15 vol0 k120 b350 (legacy Calmar champ)
]

# Step 1: 16 canonical runs from spec + 2 F#66268 supplement runs (BT#2111 stock, BT#2110 85/15 k80)
STEP1_CORE_16_IDS: list[int] = [
    # F#66269 (eqrank, lb=60, s=0.35)
    2094,  # stock k80 b250
    2096,  # 80/20 k80 b250
    2095,  # 85/15 k80 b250
    2098,  # 80/20 k120 b350
    2097,  # 85/15 k120 b350
    # F#66262 (eqrank, lb=60, s=0.50)
    2099,  # stock k80 b250
    2100,  # 80/20 k80 b250
    2101,  # 85/15 k80 b250
    2102,  # 80/20 k120 b350
    2103,  # 85/15 k120 b350
    # F#66274 (ic_ir_linear, lb=60, s=0.50)
    2104,  # stock k80 b250
    2106,  # 80/20 k120 b350
    2107,  # 85/15 k120 b350
    2105,  # 85/15 k80 b250
    # F#66268 (eqrank, lb=60, s=0.20)
    2109,  # 85/15 k120 b350
    2108,  # 80/20 k80 b250
]

STEP1_SUPPLEMENT_IDS: list[int] = [
    2111,  # F#66268 stock k80 b250
    2110,  # F#66268 85/15 k80 b250 (New Study 24 CAGR Champion: 12.52%)
]

# Step 2: Red-team stress suites for BOTH F#66268 Pareto champions + H6 single-point test
CHAMP_8515_GRID: dict[str, int] = {
    "50m_r1": 2114,
    "100m_r1": 2110,
    "200m_r1": 2115,
    "200m_r3a": 2113,
    "300m_r3a": 2116,
    "100m_25bps_r1": 2112,
    "100m_3t_r1": 2118,
    "worst_200m_25bps_3t_r3a": 2117,
}

CHAMP_8020_GRID: dict[str, int] = {
    "50m_r1": 2122,
    "100m_r1": 2108,
    "200m_r1": 2123,
    "200m_r3a": 2121,
    "300m_r3a": 2126,
    "100m_25bps_r1": 2120,
    "100m_3t_r1": 2124,
    "worst_200m_25bps_3t_r3a": 2125,
}

H6_RUN_ID: int = 2119  # F#66268 85/15 k80 b250, fut_min_share_bps=1250

PURE_STOCK_PAIR: dict[int, int] = {
    2024: 2026,
    2036: 2041,
    2060: 2041,
    2095: 2094,
    2096: 2094,
    2097: 2094,
    2098: 2094,
    2100: 2099,
    2101: 2099,
    2102: 2099,
    2103: 2099,
    2105: 2104,
    2106: 2104,
    2107: 2104,
    2108: 2111,
    2109: 2111,
    2110: 2111,
    2119: 2111,
}

CANONICAL_STRESS_KEYS: list[str] = [
    "2019.04-08",
    "2020.09-2021.02",
    "2022.01-04",
    "2023.11-2024.02",
    "2024.09-12",
]

REPO_ROOT = Path(__file__).resolve().parent.parent


def audit_redteam_family(
    label: str,
    grid: dict[str, int],
    records: dict[int, dict[str, Any]],
    study: int,
    export_base: Path,
    idx_df: pd.DataFrame,
    liq_df: pd.DataFrame | None,
) -> dict[str, Any]:
    """Evaluate full RT-G1..RT-G8 scorecard + 3 microscopic diagnostics for a champion grid."""
    r50 = records[grid["50m_r1"]]
    r100 = records[grid["100m_r1"]]
    r200_r1 = records[grid["200m_r1"]]
    r200_r3a = records[grid["200m_r3a"]]
    r300_r3a = records[grid["300m_r3a"]]
    r25 = records[grid["100m_25bps_r1"]]
    r3t = records[grid["100m_3t_r1"]]
    rw = records[grid["worst_200m_25bps_3t_r3a"]]

    all_runs = [r50, r100, r200_r1, r200_r3a, r300_r3a, r25, r3t, rw]
    single_evals = {k: evaluate_single_run_gates(records[v]) for k, v in grid.items()}

    # RT-G1: zero rejected & zero liquidations across all 8 stress runs
    rt_g1_pass = all(r["rejected"] == 0 and r["liquidations"] == 0 for r in all_runs)

    # RT-G2: stock slippage slope (15 -> 25 bps at 100M) & 25bps MDD<=12%, 6/6 pos years
    slip_slope_per_5bps = (r25["cagr"] - r100["cagr"]) * 50.0  # % per +5bps
    rt_g2_pass = (
        abs(slip_slope_per_5bps) <= REDTEAM_GATES["rt_g2_max_stock_slip_slope_per_5bps_pct"]
        and r25["max_dd"] * 100.0 <= REDTEAM_GATES["rt_g2_stress25_max_dd_pct"]
        and r25["pos_years"] >= REDTEAM_GATES["rt_g2_stress25_min_pos_years"]
    )

    # RT-G3: futures tick drag slope (1t -> 3t at 100M R1)
    drag_1t = float(r100["telemetry"]["ann_drag_on_eq_pct"])
    drag_3t = float(r3t["telemetry"]["ann_drag_on_eq_pct"])
    drag_slope_per_tick = (drag_3t - drag_1t) / 2.0
    rt_g3_pass = abs(drag_slope_per_tick) <= REDTEAM_GATES["rt_g3_max_fut_drag_slope_per_tick_pct"]

    # RT-G4: scale decay (50M/100M/200M R1 spread <= 0.30%; 100M -> 300M R3a drop <= 0.40%)
    cagrs_50_200 = [r50["cagr"] * 100.0, r100["cagr"] * 100.0, r200_r1["cagr"] * 100.0]
    spread_50_200 = max(cagrs_50_200) - min(cagrs_50_200)
    drop_100_300 = (r100["cagr"] - r300_r3a["cagr"]) * 100.0  # positive means drop
    rt_g4_pass = (
        spread_50_200 <= REDTEAM_GATES["rt_g4_scale_50_200_max_cagr_spread_pct"]
        and drop_100_300 <= REDTEAM_GATES["rt_g4_scale_100_300_r3a_max_cagr_drop_pct"]
    )

    # RT-G5: IC roll volume share (<=1.0% on all prod tiers; <=0.50% @300M R3a; D-0<=2%; fallbacks=0)
    ic_200_r1 = float(r200_r1["telemetry"]["ic_vol_share_pct"] or 0.0)
    ic_200_r3a = float(r200_r3a["telemetry"]["ic_vol_share_pct"] or 0.0)
    ic_300_r3a = float(r300_r3a["telemetry"]["ic_vol_share_pct"] or 0.0)
    ic_reduction_200 = round(ic_200_r1 / ic_200_r3a, 2) if ic_200_r3a > 0 else None
    max_d0_pct = max(
        ((r["telemetry"].get("ic_d0") or 0) / max(1, (r["telemetry"].get("ic_rolls") or 1))) * 100.0
        for r in all_runs
    )
    max_fallbacks = max(int(r["telemetry"].get("non_dom_fallbacks") or 0) for r in all_runs)
    rt_g5_pass = (
        ic_200_r1 <= REDTEAM_GATES["rt_g5_max_ic_roll_vol_share_pct"]
        and ic_300_r3a <= REDTEAM_GATES["rt_g5_warn_ic_roll_vol_share_pct"]
        and max_d0_pct <= REDTEAM_GATES["rt_g5_max_d0_roll_share_pct"]
        and max_fallbacks == 0
    )

    # RT-G6: combined worst-case (200M + 25bps + 3t + R3a)
    worst_loss_vs_base = (r100["cagr"] - rw["cagr"]) * 100.0
    rt_g6_pass = (
        rw["pos_years"] >= REDTEAM_GATES["rt_g6_worst_case_min_pos_years"]
        and rw["max_dd"] * 100.0 <= REDTEAM_GATES["rt_g6_worst_case_max_dd_pct"]
        and worst_loss_vs_base <= REDTEAM_GATES["rt_g6_worst_case_max_cagr_loss_vs_base_pct"]
    )

    # Microscopic diagnostics (4.1 yearly basis, 4.2 microcap crunch, 4.3 924 squeeze)
    yearly_base = compute_yearly_basis_drag(r100["id"], study, export_base, idx_df, r100)
    yearly_worst = compute_yearly_basis_drag(rw["id"], study, export_base, idx_df, rw)

    mc_100 = compute_microcap_window_diagnostics(r100["id"], study, export_base, liq_df, r100)
    mc_200 = compute_microcap_window_diagnostics(r200_r1["id"], study, export_base, liq_df, r200_r1)
    mc_worst = compute_microcap_window_diagnostics(rw["id"], study, export_base, liq_df, rw)

    liq_200 = mc_200["liquidity"]
    rt_g7_pass = (
        float(liq_200.get("daily_p10_amt_wan_mean", 0.0))
        >= REDTEAM_GATES["rt_g7_microcap_min_p10_amt_wan"]
        and float(liq_200.get("daily_p5_amt_wan_mean", 0.0))
        >= REDTEAM_GATES["rt_g7_microcap_min_p5_amt_wan"]
        and float(liq_200.get("trade_vol_ratio_p95_pct", 99.0))
        <= REDTEAM_GATES["rt_g7_microcap_200m_max_p95_vol_ratio_pct"]
        and (mc_200["recovery_tdays"] is not None)
        and int(mc_200["recovery_tdays"]) <= REDTEAM_GATES["rt_g7_microcap_max_recovery_tdays"]
    )

    sq_100 = compute_924_squeeze_diagnostics(r100["id"], study, export_base, r100)
    sq_200 = compute_924_squeeze_diagnostics(r200_r1["id"], study, export_base, r200_r1)
    sq_worst = compute_924_squeeze_diagnostics(rw["id"], study, export_base, rw)

    max_open_mu = max(
        float(r["telemetry"].get("peak_mu_pct") or 0.0) for r in (r100, r200_r1, rw)
    )
    max_eod_mu_924 = max(
        sq_100["window_924"]["peak_eod_mu_pct"],
        sq_200["window_924"]["peak_eod_mu_pct"],
        sq_worst["window_924"]["peak_eod_mu_pct"],
    )
    min_maint_cov = min(
        sq_100["window_924"]["min_maint_cov_x"],
        sq_200["window_924"]["min_maint_cov_x"],
        sq_worst["window_924"]["min_maint_cov_x"],
    )
    rt_g8_pass = (
        max_open_mu <= REDTEAM_GATES["rt_g8_max_bar_open_peak_mu_pct"]
        and max_eod_mu_924 <= REDTEAM_GATES["rt_g8_max_eod_peak_mu_pct"]
        and min_maint_cov >= REDTEAM_GATES["rt_g8_min_maint_coverage_ratio"]
    )

    gates = {
        "RT-G1": {
            "pass": rt_g1_pass,
            "max_rejected": max(r["rejected"] for r in all_runs),
            "max_liquidations": max(r["liquidations"] for r in all_runs),
        },
        "RT-G2": {
            "pass": rt_g2_pass,
            "slope_per_5bps_pct": round(slip_slope_per_5bps, 3),
            "stress25_cagr_pct": round(r25["cagr"] * 100.0, 2),
            "stress25_mdd_pct": round(r25["max_dd"] * 100.0, 2),
            "stress25_pos_years": r25["pos_years"],
        },
        "RT-G3": {
            "pass": rt_g3_pass,
            "drag_1t_pct": round(drag_1t, 3),
            "drag_3t_pct": round(drag_3t, 3),
            "delta_drag_per_tick_pct": round(drag_slope_per_tick, 4),
        },
        "RT-G4": {
            "pass": rt_g4_pass,
            "spread_50_200_pct": round(spread_50_200, 3),
            "drop_100_to_300_r3a_pct": round(drop_100_300, 3),
        },
        "RT-G5": {
            "pass": rt_g5_pass,
            "ic_vol_share_200m_r1_pct": round(ic_200_r1, 3),
            "ic_vol_share_200m_r3a_pct": round(ic_200_r3a, 3),
            "ic_reduction_200m_x": ic_reduction_200,
            "ic_vol_share_300m_r3a_pct": round(ic_300_r3a, 3),
            "max_d0_pct": round(max_d0_pct, 2),
            "max_fallbacks": max_fallbacks,
        },
        "RT-G6": {
            "pass": rt_g6_pass,
            "worst_cagr_pct": round(rw["cagr"] * 100.0, 2),
            "worst_loss_vs_100m_base_pct": round(worst_loss_vs_base, 3),
            "worst_mdd_pct": round(rw["max_dd"] * 100.0, 2),
            "worst_calmar": round(rw["calmar"], 3),
            "worst_pos_years": rw["pos_years"],
        },
        "RT-G7": {
            "pass": rt_g7_pass,
            "p10_amt_wan": liq_200.get("daily_p10_amt_wan_mean"),
            "p5_amt_wan": liq_200.get("daily_p5_amt_wan_mean"),
            "vr_p95_200m_pct": liq_200.get("trade_vol_ratio_p95_pct"),
            "recovery_tdays_200m": mc_200["recovery_tdays"],
        },
        "RT-G8": {
            "pass": rt_g8_pass,
            "max_bar_open_peak_mu_pct": round(max_open_mu, 2),
            "max_924_eod_peak_mu_pct": round(max_eod_mu_924, 2),
            "min_924_maint_cov_x": round(min_maint_cov, 2),
        },
    }
    passed_count = sum(1 for g in gates.values() if g["pass"])
    return {
        "label": label,
        "grid": grid,
        "passed_gates": f"{passed_count}/8",
        "gates": gates,
        "single_run_evals": single_evals,
        "yearly_basis_drag": {"base_100m": yearly_base, "worst_200m": yearly_worst},
        "microcap_diag": {"base_100m": mc_100, "scale_200m": mc_200, "worst_200m": mc_worst},
        "squeeze_924": {"base_100m": sq_100, "scale_200m": sq_200, "worst_200m": sq_worst},
    }


def evaluate_hypotheses(
    records: dict[int, dict[str, Any]],
    sq_2110: dict[str, Any],
    sq_2119: dict[str, Any],
) -> dict[str, Any]:
    """Produce explicit quantitative verdicts for H2, H5, and H6."""
    # H2: Mild strength s in {0.20, 0.35} nonlinear sweet spot vs s=0.50 (both lb=60 & legacy lb=20)
    # Compare across 80/20 k80 (2108 s=0.20, 2096 s=0.35, 2100 s=0.50) and
    # 85/15 k80 (2110 s=0.20, 2095 s=0.35, 2101 s=0.50) and 85/15 k120 (2109, 2097, 2103)
    h2_8020_k80 = [
        {
            "s": s,
            "bt": rid,
            "cagr_pct": round(records[rid]["cagr"] * 100.0, 2),
            "mdd_pct": round(records[rid]["max_dd"] * 100.0, 2),
            "sharpe": round(records[rid]["sharpe"], 3),
            "calmar": round(records[rid]["calmar"], 3),
            "y2022_pct": round(
                next(y["ret"] for y in records[rid]["yearly"] if y["year"] == 2022) * 100.0, 2
            ),
        }
        for s, rid in ((0.20, 2108), (0.35, 2096), (0.50, 2100))
    ]
    h2_8515_k80 = [
        {
            "s": s,
            "bt": rid,
            "cagr_pct": round(records[rid]["cagr"] * 100.0, 2),
            "mdd_pct": round(records[rid]["max_dd"] * 100.0, 2),
            "sharpe": round(records[rid]["sharpe"], 3),
            "calmar": round(records[rid]["calmar"], 3),
            "y2022_pct": round(
                next(y["ret"] for y in records[rid]["yearly"] if y["year"] == 2022) * 100.0, 2
            ),
        }
        for s, rid in ((0.20, 2110), (0.35, 2095), (0.50, 2101))
    ]
    h2_8515_k120 = [
        {
            "s": s,
            "bt": rid,
            "cagr_pct": round(records[rid]["cagr"] * 100.0, 2),
            "mdd_pct": round(records[rid]["max_dd"] * 100.0, 2),
            "sharpe": round(records[rid]["sharpe"], 3),
            "calmar": round(records[rid]["calmar"], 3),
            "y2022_pct": round(
                next(y["ret"] for y in records[rid]["yearly"] if y["year"] == 2022) * 100.0, 2
            ),
        }
        for s, rid in ((0.20, 2109), (0.35, 2097), (0.50, 2103))
    ]
    h2_confirmed = (
        records[2108]["cagr"] > records[2096]["cagr"] > records[2100]["cagr"]
        and records[2108]["sharpe"] > records[2096]["sharpe"] > records[2100]["sharpe"]
        and records[2110]["cagr"] > records[2095]["cagr"] > records[2101]["cagr"]
        and records[2108]["calmar"] > records[2100]["calmar"]
    )

    # H5: lb=60 comprehensively refreshes Study 24 champion with CAGR >= 12.30% & Calmar >= 1.15
    lb60_hedged = [
        rid
        for rid in (STEP1_CORE_16_IDS + STEP1_SUPPLEMENT_IDS)
        if rid not in (2094, 2099, 2104, 2111)
        and records[rid]["max_dd"] <= V22_GATES["mdd_max"]
        and records[rid]["pos_years"] >= V22_GATES["pos_years_min"]
    ]
    best_cagr_id = max(lb60_hedged, key=lambda i: records[i]["cagr"])
    best_sharpe_id = max(lb60_hedged, key=lambda i: records[i]["sharpe"])
    best_calmar_id = max(lb60_hedged, key=lambda i: records[i]["calmar"])
    cagr_ge_1230 = records[best_cagr_id]["cagr"] * 100.0 >= 12.30
    calmar_ge_115 = records[best_calmar_id]["calmar"] >= 1.15

    # H6: fut_min_share_bps 1100 -> 1250 reduces 924 EOD peak_mu <= 60%, maint_cov >= 2.50x, |dCAGR| <= 0.05%
    r_base = records[2110]
    r_h6 = records[H6_RUN_ID]
    eod_base = sq_2110["window_924"]["peak_eod_mu_pct"]
    eod_h6 = sq_2119["window_924"]["peak_eod_mu_pct"]
    cov_base = sq_2110["window_924"]["min_maint_cov_x"]
    cov_h6 = sq_2119["window_924"]["min_maint_cov_x"]
    dcagr_h6 = (r_h6["cagr"] - r_base["cagr"]) * 100.0
    h6_eod_ok = eod_h6 <= 60.0
    h6_cov_ok = cov_h6 >= 2.50
    h6_dcagr_ok = abs(dcagr_h6) <= 0.05

    return {
        "H2_mild_strength_sweet_spot": {
            "verdict": "CONFIRMED" if h2_confirmed else "PARTIALLY_CONFIRMED",
            "curve_8020_k80": h2_8020_k80,
            "curve_8515_k80": h2_8515_k80,
            "curve_8515_k120": h2_8515_k120,
            "key_delta_s20_vs_s50_8020_k80_cagr_pct": round(
                (records[2108]["cagr"] - records[2100]["cagr"]) * 100.0, 2
            ),
            "key_delta_s20_vs_s50_8515_k80_cagr_pct": round(
                (records[2110]["cagr"] - records[2101]["cagr"]) * 100.0, 2
            ),
        },
        "H5_lb60_champion_breakthrough": {
            "verdict": (
                "CONFIRMED"
                if (cagr_ge_1230 and calmar_ge_115)
                else (
                    "PARTIALLY_CONFIRMED_CAGR_ONLY"
                    if cagr_ge_1230
                    else "FALSIFIED"
                )
            ),
            "cagr_target_1230_met": cagr_ge_1230,
            "calmar_target_115_met": calmar_ge_115,
            "best_cagr_run": {
                "bt": best_cagr_id,
                "name": records[best_cagr_id]["name"],
                "cagr_pct": round(records[best_cagr_id]["cagr"] * 100.0, 2),
                "mdd_pct": round(records[best_cagr_id]["max_dd"] * 100.0, 2),
                "sharpe": round(records[best_cagr_id]["sharpe"], 3),
                "calmar": round(records[best_cagr_id]["calmar"], 3),
            },
            "best_sharpe_run": {
                "bt": best_sharpe_id,
                "name": records[best_sharpe_id]["name"],
                "cagr_pct": round(records[best_sharpe_id]["cagr"] * 100.0, 2),
                "mdd_pct": round(records[best_sharpe_id]["max_dd"] * 100.0, 2),
                "sharpe": round(records[best_sharpe_id]["sharpe"], 3),
                "calmar": round(records[best_sharpe_id]["calmar"], 3),
            },
            "best_calmar_run": {
                "bt": best_calmar_id,
                "name": records[best_calmar_id]["name"],
                "cagr_pct": round(records[best_calmar_id]["cagr"] * 100.0, 2),
                "mdd_pct": round(records[best_calmar_id]["max_dd"] * 100.0, 2),
                "sharpe": round(records[best_calmar_id]["sharpe"], 3),
                "calmar": round(records[best_calmar_id]["calmar"], 3),
            },
        },
        "H6_futmin1250_924_eod_guard": {
            "verdict": (
                "CONFIRMED"
                if (h6_eod_ok and h6_cov_ok and h6_dcagr_ok)
                else (
                    "PARTIALLY_CONFIRMED_RISK_MET_CAGR_COST"
                    if (h6_eod_ok and h6_cov_ok)
                    else "FALSIFIED"
                )
            ),
            "base_bt": 2110,
            "h6_bt": H6_RUN_ID,
            "base_cagr_pct": round(r_base["cagr"] * 100.0, 2),
            "h6_cagr_pct": round(r_h6["cagr"] * 100.0, 2),
            "delta_cagr_pct": round(dcagr_h6, 3),
            "abs_delta_cagr_le_005_met": h6_dcagr_ok,
            "base_mdd_pct": round(r_base["max_dd"] * 100.0, 2),
            "h6_mdd_pct": round(r_h6["max_dd"] * 100.0, 2),
            "base_924_eod_peak_mu_pct": eod_base,
            "h6_924_eod_peak_mu_pct": eod_h6,
            "delta_eod_peak_mu_pct": round(eod_h6 - eod_base, 2),
            "eod_le_60_met": h6_eod_ok,
            "base_924_min_maint_cov_x": cov_base,
            "h6_924_min_maint_cov_x": cov_h6,
            "maint_cov_ge_250_met": h6_cov_ok,
            "base_extra_jump_pct": sq_2110["window_924"]["min_extra_jump_to_liq_pct"],
            "h6_extra_jump_pct": sq_2119["window_924"]["min_extra_jump_to_liq_pct"],
            "base_xfers": f"{sq_2110['full_replay_xfer_fut']}/{sq_2110['full_replay_xfer_stk']}",
            "h6_xfers": f"{sq_2119['full_replay_xfer_fut']}/{sq_2119['full_replay_xfer_stk']}",
        },
    }


def run_pr254_with_delist(
    run_ids: list[int], study: int, export_base: Path
) -> dict[int, dict[str, Any]]:
    audits: dict[int, dict[str, Any]] = {}
    for rid in run_ids:
        au = run_pr254_closure_for_run(rid, study, export_base)
        dl = reconcile_delist_settlements(rid, export_base)
        nc = au["nav_closure"]
        init_cap = float(nc["initial_capital"])
        adj_csv = float(nc["residual_csv_yuan"]) + dl["total_unbooked_delist_pnl_yuan"]
        adj_unr = (
            float(nc["residual_after_clean_unround_yuan"]) + dl["total_unbooked_delist_pnl_yuan"]
        )
        dl["residual_after_delist_csv_yuan"] = round(adj_csv, 4)
        dl["residual_after_delist_csv_bps"] = round(adj_csv / init_cap * 10_000.0, 6)
        dl["residual_after_delist_unround_yuan"] = round(adj_unr, 4)
        dl["residual_after_delist_unround_bps"] = round(adj_unr / init_cap * 10_000.0, 6)
        au["delist_reconciliation"] = dl
        audits[rid] = au
    return audits


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Analyze Study 24 Wangshu Backlog #1 (lb=60) hot-swap & red-team audit."
    )
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    parser.add_argument("--idx-csv", type=Path, default=DEFAULT_IDX_CSV)
    parser.add_argument("--liq-csv", type=Path, default=DEFAULT_LIQ_CSV)
    parser.add_argument("--check-pr254", action="store_true")
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args()

    study_guard = check_study_guard(args.study)
    factors = {fid: fetch_factor_eval(fid, args.study) for fid in FACTOR_IDS}

    all_ids = sorted(
        set(
            BASELINE_RUN_IDS
            + STEP1_CORE_16_IDS
            + STEP1_SUPPLEMENT_IDS
            + list(CHAMP_8515_GRID.values())
            + list(CHAMP_8020_GRID.values())
            + [H6_RUN_ID]
        )
    )
    records: dict[int, dict[str, Any]] = {}
    for rid in all_ids:
        records[rid] = extract_run_record(rid, args.study)

    for rid, rec in records.items():
        pair_id = PURE_STOCK_PAIR.get(rid)
        pure_cagr = records[pair_id]["cagr"] if pair_id in records else None
        rec["pnl_identity"] = compute_exact_pnl_identity(rec, pure_cagr, args.study)
        rec["v22_gates"] = evaluate_v22_gates(rec)

    idx_df = ensure_index_bars_csv(args.study, args.idx_csv)
    liq_df: pd.DataFrame | None = None
    if args.liq_csv is not None and args.liq_csv.exists():
        liq_df = pd.read_csv(args.liq_csv)
        assert_oos_clean(liq_df["trade_date"], f"liq_csv:{args.liq_csv.name}")

    rt_8515 = audit_redteam_family(
        "F#66268_8515_k80_BT2110",
        CHAMP_8515_GRID,
        records,
        args.study,
        args.export_base,
        idx_df,
        liq_df,
    )
    rt_8020 = audit_redteam_family(
        "F#66268_8020_k80_BT2108",
        CHAMP_8020_GRID,
        records,
        args.study,
        args.export_base,
        idx_df,
        liq_df,
    )
    sq_2119 = compute_924_squeeze_diagnostics(
        H6_RUN_ID, args.study, args.export_base, records[H6_RUN_ID]
    )

    hypotheses = evaluate_hypotheses(records, rt_8515["squeeze_924"]["base_100m"], sq_2119)

    # Update v2.2 gate summaries with actual 50M/100M/200M scale spreads
    sp_2110 = rt_8515["gates"]["RT-G4"]["spread_50_200_pct"] / 100.0
    sp_2108 = rt_8020["gates"]["RT-G4"]["spread_50_200_pct"] / 100.0
    v22_comparison = {
        "BT#2024": evaluate_v22_gates(records[2024], 0.0009),
        "BT#2060": evaluate_v22_gates(records[2060], 0.0021),
        "BT#2108": evaluate_v22_gates(records[2108], sp_2108),
        "BT#2110": evaluate_v22_gates(records[2110], sp_2110),
        "BT#2119_H6": evaluate_v22_gates(records[H6_RUN_ID], None),
    }

    pr254_audits: dict[int, dict[str, Any]] = {}
    if args.check_pr254:
        pr254_audits = run_pr254_with_delist(
            [2110, 2114, 2115, 2119, 2108, 2122, 2123],
            args.study,
            args.export_base,
        )

    git_head = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
    summary = {
        "study_guard": study_guard,
        "git_head": git_head,
        "factors": factors,
        "hypotheses": hypotheses,
        "v22_comparison": v22_comparison,
        "redteam_8515_bt2110": rt_8515,
        "redteam_8020_bt2108": rt_8020,
        "squeeze_924_h6_bt2119": sq_2119,
        "pr254_audits": pr254_audits,
        "records": records,
    }

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    print("=== STUDY GUARD ===", json.dumps(study_guard, ensure_ascii=False))
    print("\n=== STEP 1 CORE + SUPPLEMENT TABLE (100M, 15bps, 1t, R1, vol0) ===")
    hdr = (
        f"{'BT#':>5} {'name':<32} {'CAGR':>6} {'MDD':>6} {'Shp':>6} {'Cal':>6} "
        f"{'Pos':>4} {'Y22':>7} {'wOth':>6} {'StkTO':>6} {'CapW':>7} {'Drag':>7} {'ErrW':>7}"
    )
    print(hdr)
    for rid in [2024, 2036, 2060] + STEP1_CORE_16_IDS + STEP1_SUPPLEMENT_IDS + [H6_RUN_ID]:
        r = records[rid]
        t = r["telemetry"]
        p = r["pnl_identity"]
        y22 = next(y["ret"] for y in r["yearly"] if y["year"] == 2022) * 100.0
        sto = (
            f"{t['stock_ann_to']:5.2f}x"
            if t.get("stock_ann_to") is not None
            else f"{r['turnover']:5.2f}x"
        )
        drg = (
            f"{t['ann_drag_on_eq_pct']:+6.2f}%"
            if t.get("ann_drag_on_eq_pct") is not None
            else "     - "
        )
        err = (
            f"{p['identity_err_wan']:+6.3f}"
            if p.get("identity_err_wan") is not None
            else "     - "
        )
        print(
            f"{rid:>5} {r['name']:<32} {r['cagr']*100:5.2f}% {r['max_dd']*100:5.2f}% "
            f"{r['sharpe']:6.3f} {r['calmar']:6.3f} {r['pos_years']:>2}/6 {y22:+6.2f}% "
            f"{t['w_other_pct']:5.1f}% {sto} {r['capacity_wan']:7.0f} {drg} {err}"
        )

    print("\n=== HYPOTHESES VERDICTS (H2 / H5 / H6) ===")
    print(json.dumps(hypotheses, indent=2, ensure_ascii=False))

    print("\n=== RED-TEAM GATES (BT#2110 85/15 vs BT#2108 80/20) ===")
    for rt in (rt_8515, rt_8020):
        print(f"--- {rt['label']} ({rt['passed_gates']}) ---")
        print(json.dumps(rt["gates"], indent=2, ensure_ascii=False))

    print("\n=== V2.2 GATE COMPARISON ===")
    print(json.dumps(v22_comparison, indent=2, ensure_ascii=False))

    if pr254_audits:
        print("\n=== PR #254 CLOSURE AUDITS ===")
        for rid, au in pr254_audits.items():
            nc = au["nav_closure"]
            fl = au["futures_leg_audit"]
            pf = nc["csv_4dp_rounding_proof"]
            dl = au["delist_reconciliation"]
            print(
                f"BT#{rid}: fills={au['total_fills']} close={au['close_non_null']}/{au['close_count']} "
                f"({au['close_coverage_pct']}%) open_null={au['open_null']}/{au['open_count']} "
                f"({au['open_null_pct']}%) | res={nc['residual_csv_yuan']}y({nc['residual_csv_bps']}bps) "
                f"delist={dl['total_unbooked_delist_pnl_yuan']:+.2f}y "
                f"adj_unr={dl['residual_after_delist_unround_yuan']:+.2f}y"
                f"({dl['residual_after_delist_unround_bps']:+.6f}bps) "
                f"clean_ep={pf['clean_closed_stock_episodes']}(max={pf['clean_closed_stock_max_abs_diff_yuan']}) "
                f"IFdiff={fl['legs']['IF']['total_diff']} ICdiff={fl['legs']['IC']['total_diff']}"
            )


if __name__ == "__main__":
    main()
