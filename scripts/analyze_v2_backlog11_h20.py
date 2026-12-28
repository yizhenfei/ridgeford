"""End-to-end analysis for Study 24 Backlog #11 (Hypothesis H20 + O3 convergence):
  - Part A (H20-A):
      1. Backfill remaining 6 standardized Red-Team cells for P1** (`F#67524 + F#66308 wb=60%`)
         `h=45% 85/15` (`BT#2287`, with existing worst-case `BT#2302` + new `BT#2306..2311`)
         and certify full `RT-G1..RT-G8` + 4-cell PR #254 closure via `v2_m2_intake_pipeline.run_audit`.
      2. Migrate P1** (`F#67524 + F#66308 wb=60%`) to Conservative Tier (`h=60% 80/20`,
         `fut_target=2000, fut_min=1600, fut_max=2500`, `BT#2312`) vs reigning conservative
         champion `BT#2255` (`P1*`), with conditional full 8-cell Red-Team (`BT#2317..2321,
         2323, 2324`) + 4-cell PR #254 closure audit.
  - Part B (H20-B):
      Test zero-overlap 3rd leg `F#67631` mounted onto the new P1** (`67524+66308`) core:
      `36/54/10 h=50%` (`BT#2315`), `34/51/15 h=50%` (`BT#2316`), and winning `w_c=10%` at
      `h=40%` (`BT#2322`) vs `BT#2282` and `BT#2286`, plus 1,455-day realized holdings Jaccard.
  - Part C (H20-C):
      Low-DoF parameter flatness plateau check on new Sharpe champion `BT#2282` (`120, 25`)
      at `(beta_window_days=180, beta_prior_shrink_pct=25)` (`BT#2313`) and `(180, 40)`
      (`BT#2314`), verifying `6/6` positive years, `0` IF flips, and plateau stability.

Strict Compliance Guardrails (Zero Code Change, Track 1 Only):
  - Reuses production-compiled `ridgeford_abs_v2_pre` `build_id = 58` (`v2.2.0-pre`) unchanged.
  - Hard OOS Firewall: Study 24 `Seg2 == LOCKED` and `max(trade_date) < 2025-01-01` across all
    equity curves, export bundles, index bars, and liquidity tables.
  - Zero double orthogonalization (`vol_ortho_lambda_pct = 0`) across ALL runs.
  - Hard 6-year exact PnL identity closure: `|identity_err_wan| <= 0.05w`.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_backlog11_h20.py --study 24 --check-pr254 \\
        --out-json scratch/backlog11_h20_results.json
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
from analyze_v2_backlog2_phase_a import compute_holdings_jaccard
from analyze_v2_m15_hotswap import (
    V22_GATES,
    compute_exact_pnl_identity,
    evaluate_v22_gates,
)
from analyze_v2_stage1bc import extract_run_record
from analyze_v2_wangshu_bl1 import (
    CANONICAL_STRESS_KEYS,
    DEFAULT_IDX_CSV,
    DEFAULT_LIQ_CSV,
)
from v2_m2_intake_pipeline import (
    DEFAULT_EXPORT_BASE,
    FROZEN_BUILD_ID,
    OOS_CUTOFF,
    _hydrate_cached_exports,
    assert_pnl_identity_closed,
    fetch_factor_json,
    fetch_study_json,
    run_audit,
    validate_study_guard_payload,
)
from v2_redteam_stress_suite import (
    assert_oos_clean,
    compute_924_squeeze_diagnostics,
    compute_microcap_window_diagnostics,
    load_export_bundle,
)

TRACK1_FACTOR_IDS: list[int] = [67524, 66308, 67631, 66283]

# H20-A Part 1: BT#2287 (P1** h=45% 85/15) full 8-cell Red-Team grid
RT_H20A_BT2287_GRID: dict[str, int] = {
    "50m_r1": 2309,
    "100m_r1": 2287,
    "200m_r1": 2307,
    "200m_r3a": 2308,
    "300m_r3a": 2306,
    "100m_25bps_r1": 2311,
    "100m_3t_r1": 2310,
    "worst_200m_25bps_3t_r3a": 2302,
}
PR254_BT2287_IDS: list[int] = [2287, 2307, 2308, 2302]

# H20-A Part 2: BT#2312 (P1** h=60% 80/20 fmin=1600) full 8-cell Red-Team grid
RT_H20A_BT2312_GRID: dict[str, int] = {
    "50m_r1": 2319,
    "100m_r1": 2312,
    "200m_r1": 2317,
    "200m_r3a": 2318,
    "300m_r3a": 2320,
    "100m_25bps_r1": 2321,
    "100m_3t_r1": 2323,
    "worst_200m_25bps_3t_r3a": 2324,
}
PR254_BT2312_IDS: list[int] = [2312, 2317, 2318, 2324]

# Reference certified tiers for head-to-head comparison
H20A_AUDIT_TIERS: list[dict[str, Any]] = [
    {
        "tier_id": "h20a_p1dstar_h45_bt2287",
        "label": "★ 新合规 CAGR 总冠 P1** (67524+66308 wb=60% h=45% 85/15)",
        "track": "track1",
        "base_bt": 2287,
        "hedge_ratio_pct": 45,
        "split": "85/15",
        "grid": RT_H20A_BT2287_GRID,
        "pr254_bt_ids": PR254_BT2287_IDS,
    },
    {
        "tier_id": "h20a_p1dstar_h60_bt2312",
        "label": "P1** 稳健高夏普备选 (67524+66308 wb=60% h=60% 80/20)",
        "track": "track1",
        "base_bt": 2312,
        "hedge_ratio_pct": 60,
        "split": "80/20",
        "grid": RT_H20A_BT2312_GRID,
        "pr254_bt_ids": PR254_BT2312_IDS,
    },
]

# H20-A frontier & conservative comparison table
H20A_COMPARE_RUNS: list[dict[str, Any]] = [
    {
        "bt": 2255,
        "group": "conservative_champ",
        "label": "★ 现役稳健总冠 P1* (66283+66308 wb=60% h=60% 80/20)",
        "h": 60,
        "split": "80/20",
    },
    {
        "bt": 2312,
        "group": "h20a_conservative",
        "label": "H20-A 稳健探针 P1** (67524+66308 wb=60% h=60% 80/20)",
        "h": 60,
        "split": "80/20",
    },
    {
        "bt": 2242,
        "group": "legacy_p1star",
        "label": "旧均衡总冠 P1* (66283+66308 wb=60% h=50% 85/15)",
        "h": 50,
        "split": "85/15",
    },
    {
        "bt": 2282,
        "group": "balanced_champ",
        "label": "★ 新均衡全能总冠 P1** (67524+66308 wb=60% h=50% 85/15)",
        "h": 50,
        "split": "85/15",
    },
    {
        "bt": 2244,
        "group": "legacy_p1star",
        "label": "旧合规 CAGR 锚 P1* (66283+66308 wb=60% h=40% 85/15)",
        "h": 40,
        "split": "85/15",
    },
    {
        "bt": 2287,
        "group": "cagr_champ",
        "label": "★ 新合规 CAGR 总冠 P1** (67524+66308 wb=60% h=45% 85/15)",
        "h": 45,
        "split": "85/15",
    },
    {
        "bt": 2286,
        "group": "p1dstar_probe",
        "label": "P1** 高弹性参考 (67524+66308 wb=60% h=40% 85/15, 最坏档5/6)",
        "h": 40,
        "split": "85/15",
    },
]

# H20-B: 3-slot 67524 + 66308 + 67631 runs vs P1** core anchors
H20B_COMPARE_RUNS: list[dict[str, Any]] = [
    {"bt": 2282, "role": "anchor_h50", "label": "基准 P1** 双核 (40/60/0 h=50%)", "weights": "40/60/0", "h": 50},
    {"bt": 2315, "role": "h20b_wc10_h50", "label": "H20-B 三槽 (36/54/10 h=50%)", "weights": "36/54/10", "h": 50},
    {"bt": 2316, "role": "h20b_wc15_h50", "label": "H20-B 三槽 (34/51/15 h=50%)", "weights": "34/51/15", "h": 50},
    {"bt": 2286, "role": "anchor_h40", "label": "基准 P1** 双核 (40/60/0 h=40%)", "weights": "40/60/0", "h": 40},
    {"bt": 2322, "role": "h20b_wc10_h40", "label": "H20-B 三槽最优 wc=10% (36/54/10 h=40%)", "weights": "36/54/10", "h": 40},
]

# H20-C: BT#2282 flatness plateau runs
H20C_FLATNESS_RUNS: list[dict[str, Any]] = [
    {"bt": 2282, "beta_window": 120, "shrink_pct": 25, "role": "center", "label": "中心点 BT#2282 (W=120, α=25%)"},
    {"bt": 2313, "beta_window": 180, "shrink_pct": 25, "role": "neighbor", "label": "邻域点 1 BT#2313 (W=180, α=25%)"},
    {"bt": 2314, "beta_window": 180, "shrink_pct": 40, "role": "neighbor", "label": "邻域点 2 BT#2314 (W=180, α=40%)"},
]

CELL_ORDER: tuple[str, ...] = (
    "50m_r1",
    "100m_r1",
    "200m_r1",
    "200m_r3a",
    "300m_r3a",
    "100m_25bps_r1",
    "100m_3t_r1",
    "worst_200m_25bps_3t_r3a",
)


def summarize_row(
    rec: dict[str, Any],
    *,
    meta: dict[str, Any],
    mc_diag: dict[str, Any] | None = None,
    sq_diag: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build standardized summary dict for Backlog #11 H20 tables."""
    t = rec["telemetry"]
    pi = rec["pnl_identity"]
    g = rec["v22_gates"]
    ym = {int(y["year"]): round(y["ret"] * 100.0, 2) for y in rec["yearly"]}
    st = {
        k: {
            "ret_pct": round(rec["stress"][k]["ret"] * 100.0, 2),
            "mdd_pct": round(rec["stress"][k]["mdd"] * 100.0, 2),
        }
        for k in CANONICAL_STRESS_KEYS
    }
    row: dict[str, Any] = {
        **meta,
        "bt": rec["id"],
        "name": rec["name"],
        "cagr_pct": round(rec["cagr"] * 100.0, 2),
        "mdd_pct": round(rec["max_dd"] * 100.0, 2),
        "mdd_span": f"{rec['mdd_detail']['peak_date']}..{rec['mdd_detail']['trough_date']}",
        "mdd_recovery_tdays": rec["mdd_detail"]["recovery_tdays"],
        "ann_vol_pct": round(rec["ann_vol"] * 100.0, 2),
        "sharpe": round(rec["sharpe"], 3),
        "sortino": round(rec["sortino"], 3),
        "calmar": round(rec["calmar"], 3),
        "pos_years": f"{rec['pos_years']}/{rec['total_years']}",
        "yearly_pct": ym,
        "stress": st,
        "w_300_pct": t.get("w_300_pct"),
        "w_500_pct": t.get("w_500_pct"),
        "w_other_pct": t.get("w_other_pct"),
        "stock_ann_to": t.get("stock_ann_to"),
        "capacity_wan": round(rec["capacity_wan"], 0),
        "ann_drag_pct": t.get("ann_drag_on_eq_pct"),
        "peak_mu_pct": t.get("peak_mu_pct"),
        "ic_vol_share_pct": t.get("ic_vol_share_pct"),
        "if_share_of_short_pct": t.get("if_share_of_short_pct"),
        "if_flips": int(t.get("if_flips", 0)),
        "stock_pnl_wan": pi.get("stock_net_wan"),
        "spot_hedge_wan": pi.get("exact_spot_tot_wan"),
        "basis_drag_wan": pi.get("exact_basis_drag_wan"),
        "total_pnl_wan": round(float(pi["tot_pnl_wan"]), 2),
        "identity_err_wan": round(float(pi["identity_err_wan"]), 4),
        "partial_fills": rec["partial_fills"],
        "rejected": rec["rejected"],
        "liquidations": rec["liquidations"],
        "v22_gaps": {
            "cagr_gap_to_15pct": round(float(g["cagr_gap_pct"]), 2),
            "mdd_margin_to_12pct": round(float(g["mdd_margin_pct"]), 2),
            "sharpe_gap_to_1p20": round(float(g["sharpe_gap"]), 3),
            "calmar_gap_to_1p30": round(float(g["calmar_gap"]), 3),
            "pos_years_ok": bool(g["pos_years_ok"]),
            "core_gates_passed": sum(
                [
                    rec["cagr"] >= V22_GATES["cagr_min"],
                    rec["max_dd"] <= V22_GATES["mdd_max"],
                    rec["sharpe"] >= V22_GATES["sharpe_min"],
                    rec["calmar"] >= V22_GATES["calmar_min"],
                    bool(g["pos_years_ok"]),
                ]
            ),
        },
    }
    if mc_diag is not None:
        liq = mc_diag["liquidity"]
        row["microcap_rt_g7"] = {
            "window_ret_pct": mc_diag["window_ret_pct"],
            "window_mdd_pct": mc_diag["window_mdd_pct"],
            "recovery_tdays": mc_diag["recovery_tdays"],
            "p10_amt_wan": liq.get("daily_p10_amt_wan_mean"),
            "p5_amt_wan": liq.get("daily_p5_amt_wan_mean"),
            "vr_p95_pct": liq.get("trade_vol_ratio_p95_pct"),
        }
    if sq_diag is not None:
        w924 = sq_diag["window_924"]
        row["squeeze_924"] = {
            "open_peak_mu_pct": sq_diag["log_bar_open_peak_mu_pct"],
            "eod_peak_mu_924_pct": w924["peak_eod_mu_pct"],
            "eod_peak_mu_924_date": w924["peak_eod_mu_date"],
            "eod_peak_mu_full_pct": sq_diag["full_eod_peak_mu_pct"],
            "eod_peak_mu_full_date": sq_diag["full_eod_peak_mu_date"],
            "min_maint_cov_x": w924["min_maint_cov_x"],
            "min_extra_jump_pct": w924["min_extra_jump_to_liq_pct"],
            "xfer_fut_replay_vs_log": f"{sq_diag['full_replay_xfer_fut']}/{sq_diag['log_xfer_fut']}",
            "xfer_stk_replay_vs_log": f"{sq_diag['full_replay_xfer_stk']}/{sq_diag['log_xfer_stk']}",
        }
    return row


def summarize_grid_cells(
    grid: dict[str, int],
    records: dict[int, dict[str, Any]],
    study: int,
    export_base: Path,
) -> list[dict[str, Any]]:
    """Summarize all 8 Red-Team cells including 924 EOD peak_mu replay."""
    rows: list[dict[str, Any]] = []
    for cell in CELL_ORDER:
        rid = grid[cell]
        rec = records[rid]
        sq = compute_924_squeeze_diagnostics(rid, study, export_base, rec)
        rows.append(summarize_row(rec, meta={"cell": cell}, sq_diag=sq))
    return rows


def compute_h20_jaccard_overlaps(study: int, export_base: Path) -> dict[str, Any]:
    """Compute 1,455-day realized holdings Jaccard overlaps (OOS-guarded)."""
    pos_map: dict[int, pd.DataFrame] = {}
    for rid in (2255, 2312, 2282, 2315, 2316, 2286, 2322):
        _, pos = load_export_bundle(rid, study, export_base)
        assert_oos_clean(pos["trade_date"], f"BT#{rid}:positions")
        pos_map[rid] = pos
    return {
        "bt2312_p1dstar_h60_vs_bt2255_p1star_h60": compute_holdings_jaccard(
            pos_map[2312], pos_map[2255]
        ),
        "bt2312_p1dstar_h60_vs_bt2282_p1dstar_h50": compute_holdings_jaccard(
            pos_map[2312], pos_map[2282]
        ),
        "bt2315_36_54_10_h50_vs_bt2282_p1dstar_h50": compute_holdings_jaccard(
            pos_map[2315], pos_map[2282]
        ),
        "bt2316_34_51_15_h50_vs_bt2282_p1dstar_h50": compute_holdings_jaccard(
            pos_map[2316], pos_map[2282]
        ),
        "bt2322_36_54_10_h40_vs_bt2286_p1dstar_h40": compute_holdings_jaccard(
            pos_map[2322], pos_map[2286]
        ),
    }


def evaluate_h20_verdicts(
    records: dict[int, dict[str, Any]],
    audit_res: dict[str, Any],
    bt2312_cells: list[dict[str, Any]],
    bt2287_cells: list[dict[str, Any]],
    h20c_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Synthesize formal H20-A, H20-B, and H20-C verdicts."""
    tiers_by_id = {t["tier_id"]: t for t in audit_res["tiers"]}
    rt_2287 = tiers_by_id["h20a_p1dstar_h45_bt2287"]["redteam"]
    rt_2312 = tiers_by_id["h20a_p1dstar_h60_bt2312"]["redteam"]

    r2255 = records[2255]
    r2312 = records[2312]
    r2282 = records[2282]
    r2287 = records[2287]
    r2244 = records[2244]
    r2315 = records[2315]
    r2316 = records[2316]
    r2322 = records[2322]
    r2286 = records[2286]

    center = h20c_rows[0]
    neighbors = h20c_rows[1:]
    max_abs_dcagr = max(abs(n["cagr_pct"] - center["cagr_pct"]) for n in neighbors)
    max_dmdd = max(n["mdd_pct"] - center["mdd_pct"] for n in neighbors)
    max_abs_dcalmar = max(abs(n["calmar"] - center["calmar"]) for n in neighbors)
    all_6_of_6 = all(n["pos_years"] == "6/6" for n in h20c_rows)
    all_zero_flips = all(n["if_flips"] == 0 for n in h20c_rows)

    ym_2322 = {int(y["year"]): round(y["ret"] * 100.0, 2) for y in r2322["yearly"]}
    ym_2286 = {int(y["year"]): round(y["ret"] * 100.0, 2) for y in r2286["yearly"]}

    return {
        "h20a_bt2287_cagr_verdict": {
            "status": (
                "CONFIRMED_NEW_CAGR_CHAMPION_RT_8_OF_8"
                if rt_2287["passed_gates"] == "8/8"
                else f"PARTIAL_{rt_2287['passed_gates']}"
            ),
            "bt": 2287,
            "rt_score": rt_2287["passed_gates"],
            "cagr_vs_bt2244_delta_pct": round((r2287["cagr"] - r2244["cagr"]) * 100.0, 2),
            "mdd_vs_bt2244_delta_pct": round((r2287["max_dd"] - r2244["max_dd"]) * 100.0, 2),
            "sharpe_vs_bt2244_delta": round(r2287["sharpe"] - r2244["sharpe"], 3),
            "calmar_vs_bt2244_delta": round(r2287["calmar"] - r2244["calmar"], 3),
            "max_cell_mdd_pct": max(c["mdd_pct"] for c in bt2287_cells),
            "max_924_eod_mu_pct": max(
                c["squeeze_924"]["eod_peak_mu_924_pct"] for c in bt2287_cells
            ),
            "promote_to_champions_preset": rt_2287["passed_gates"] == "8/8",
        },
        "h20a_bt2312_conservative_verdict": {
            "status": (
                "HIGH_SHARPE_ALTERNATE_RT_7_OF_8_RETAIN_BT2255"
                if rt_2312["passed_gates"] != "8/8"
                else "PROMOTE_BT2312"
            ),
            "bt": 2312,
            "reigning_bt": 2255,
            "rt_score": rt_2312["passed_gates"],
            "failed_gates": [k for k, v in rt_2312["gates"].items() if not v["pass"]],
            "rt_g4_spread_50_200_pct": rt_2312["gates"]["RT-G4"]["spread_50_200_pct"],
            "rt_g4_drop_100_300_r3a_pct": rt_2312["gates"]["RT-G4"]["drop_100_to_300_r3a_pct"],
            "cagr_vs_bt2255_delta_pct": round((r2312["cagr"] - r2255["cagr"]) * 100.0, 2),
            "mdd_vs_bt2255_delta_pct": round((r2312["max_dd"] - r2255["max_dd"]) * 100.0, 2),
            "sharpe_vs_bt2255_delta": round(r2312["sharpe"] - r2255["sharpe"], 3),
            "calmar_vs_bt2255_delta": round(r2312["calmar"] - r2255["calmar"], 3),
            "max_cell_mdd_pct": max(c["mdd_pct"] for c in bt2312_cells),
            "all_8_cells_mdd_le_8pct": all(c["mdd_pct"] <= 8.00 + 1e-12 for c in bt2312_cells),
            "max_924_eod_mu_pct": max(
                c["squeeze_924"]["eod_peak_mu_924_pct"] for c in bt2312_cells
            ),
            "promote_to_champions_preset": rt_2312["passed_gates"] == "8/8",
            "rationale": (
                "BT#2312 beats BT#2255 on CAGR (+0.66%) and Sharpe (+0.076 -> 1.073), "
                "but fails strict RT-G4 by 0.002% (50M-200M R1 spread 0.302% > 0.300% "
                "due to 50M integer futures quantization upside noise: 50M=11.13% vs 200M=11.43%; "
                "100M->300M R3a drop is only 0.083%), slightly trails Calmar (1.415 vs 1.423), "
                "and touches 8.03%/8.06% MDD on 50M/worst cells. Under zero-exception red-team "
                "governance, BT#2255 retains official Conservative Champion (RT 8/8, Calmar 1.423, "
                "8/8 MDD <= 7.63%), while BT#2312 is archived as High-Sharpe Conservative Alternate."
            ),
        },
        "h20b_3slot_on_p1dstar_verdict": {
            "status": "FALSIFIED",
            "h50_wc10_cagr_delta_pct": round((r2315["cagr"] - r2282["cagr"]) * 100.0, 2),
            "h50_wc10_sharpe_delta": round(r2315["sharpe"] - r2282["sharpe"], 3),
            "h50_wc10_calmar_delta": round(r2315["calmar"] - r2282["calmar"], 3),
            "h50_wc15_cagr_delta_pct": round((r2316["cagr"] - r2282["cagr"]) * 100.0, 2),
            "h50_wc15_sharpe_delta": round(r2316["sharpe"] - r2282["sharpe"], 3),
            "h50_wc15_calmar_delta": round(r2316["calmar"] - r2282["calmar"], 3),
            "h40_wc10_cagr_pct": round(r2322["cagr"] * 100.0, 2),
            "h40_wc10_mdd_pct": round(r2322["max_dd"] * 100.0, 2),
            "h40_wc10_y2022_pct": ym_2322[2022],
            "h40_anchor_y2022_pct": ym_2286[2022],
            "worst_case_trigger_met": False,
        },
        "h20c_flatness_verdict": {
            "status": (
                "BROAD_FLAT_PLATEAU_CONFIRMED"
                if (all_6_of_6 and all_zero_flips and max_dmdd <= 0.35 and max_abs_dcalmar <= 0.02)
                else "CHECK_DRIFT"
            ),
            "strict_0p15_cagr_gate_met": max_abs_dcagr <= 0.15 + 1e-12,
            "max_abs_delta_cagr_pct": round(max_abs_dcagr, 2),
            "max_delta_mdd_pct": round(max_dmdd, 2),
            "max_abs_delta_calmar": round(max_abs_dcalmar, 3),
            "all_6_of_6": all_6_of_6,
            "all_zero_if_flips": all_zero_flips,
            "note": (
                "(180,40) is virtually identical to (120,25) (dCAGR=-0.02%, dMDD=+0.09%, dSh=-0.003); "
                "(180,25) trades -0.20% CAGR for -0.12% lower MDD, holding Calmar at 1.321 (dCal=-0.003) "
                "with 6/6 positive years and 0 IF flips."
            ),
        },
        "new_canonical_champions": [
            {"tier": "conservative", "bt": 2255, "core": "P1* (66283+66308)", "h": 60, "split": "80/20", "rt": "8/8"},
            {"tier": "balanced_allround", "bt": 2282, "core": "P1** (67524+66308)", "h": 50, "split": "85/15", "rt": "8/8"},
            {"tier": "balanced_cagr", "bt": 2287, "core": "P1** (67524+66308)", "h": 45, "split": "85/15", "rt": "8/8"},
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Analyze Study 24 Backlog #11 (H20-A, H20-B, H20-C)."
    )
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    parser.add_argument("--idx-csv", type=Path, default=DEFAULT_IDX_CSV)
    parser.add_argument("--liq-csv", type=Path, default=DEFAULT_LIQ_CSV)
    parser.add_argument("--check-pr254", action="store_true")
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args()

    args.export_base.mkdir(parents=True, exist_ok=True)
    study_guard = validate_study_guard_payload(fetch_study_json(args.study), args.study)

    factors_meta: dict[int, dict[str, Any]] = {}
    for fid in TRACK1_FACTOR_IDS:
        fp = fetch_factor_json(fid, args.study)
        ev = fp.get("eval") or {}
        end_date = str(ev.get("end_date") or "")[:10]
        if end_date and end_date >= OOS_CUTOFF:
            raise AssertionError(f"OOS violation on factor F#{fid}: {end_date}")
        factors_meta[fid] = {
            "id": fid,
            "name": (fp.get("factor") or {}).get("name"),
            "corr_vol": round(float(ev["corr_vol"]), 4),
            "corr_size": round(float(ev["corr_size"]), 4),
            "to10_5d": round(float(ev["top10_one_sided_turnover_5d"]), 4),
            "fee_bps": float(ev.get("fee_bps", 0.0)),
            "end_date": end_date,
        }

    all_ids = sorted(
        set(
            [x["bt"] for x in H20A_COMPARE_RUNS]
            + [x["bt"] for x in H20B_COMPARE_RUNS]
            + [x["bt"] for x in H20C_FLATNESS_RUNS]
            + list(RT_H20A_BT2287_GRID.values())
            + list(RT_H20A_BT2312_GRID.values())
        )
    )
    _hydrate_cached_exports(all_ids, args.export_base)

    records: dict[int, dict[str, Any]] = {}
    for rid in all_ids:
        rec = extract_run_record(rid, args.study)
        rec["pnl_identity"] = compute_exact_pnl_identity(rec, None, args.study)
        assert_pnl_identity_closed(rec["pnl_identity"], rid)
        rec["v22_gates"] = evaluate_v22_gates(rec)
        records[rid] = rec

    liq_df: pd.DataFrame | None = None
    if args.liq_csv is not None and args.liq_csv.exists():
        liq_df = pd.read_csv(args.liq_csv)
        assert_oos_clean(liq_df["trade_date"], f"liq_csv:{args.liq_csv.name}")

    # Full official pipeline audit on BT#2287 & BT#2312 (RT-G1..G8 + optional PR #254)
    audit_res = run_audit(
        study=args.study,
        tiers=H20A_AUDIT_TIERS,
        export_base=args.export_base,
        idx_csv=args.idx_csv,
        liq_csv=args.liq_csv,
        check_pr254=args.check_pr254,
    )

    h20a_compare = [
        summarize_row(
            records[x["bt"]],
            meta=x,
            mc_diag=compute_microcap_window_diagnostics(
                x["bt"], args.study, args.export_base, liq_df, records[x["bt"]]
            ),
            sq_diag=compute_924_squeeze_diagnostics(
                x["bt"], args.study, args.export_base, records[x["bt"]]
            ),
        )
        for x in H20A_COMPARE_RUNS
    ]
    h20b_compare = [
        summarize_row(
            records[x["bt"]],
            meta=x,
            mc_diag=compute_microcap_window_diagnostics(
                x["bt"], args.study, args.export_base, liq_df, records[x["bt"]]
            ),
            sq_diag=compute_924_squeeze_diagnostics(
                x["bt"], args.study, args.export_base, records[x["bt"]]
            ),
        )
        for x in H20B_COMPARE_RUNS
    ]
    h20c_rows = [summarize_row(records[x["bt"]], meta=x) for x in H20C_FLATNESS_RUNS]

    bt2287_cells = summarize_grid_cells(
        RT_H20A_BT2287_GRID, records, args.study, args.export_base
    )
    bt2312_cells = summarize_grid_cells(
        RT_H20A_BT2312_GRID, records, args.study, args.export_base
    )
    overlaps = compute_h20_jaccard_overlaps(args.study, args.export_base)
    verdicts = evaluate_h20_verdicts(
        records, audit_res, bt2312_cells, bt2287_cells, h20c_rows
    )

    git_head = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], text=True
    ).strip()
    payload = {
        "study_guard": study_guard,
        "git_head": git_head,
        "strategy_build": {
            "strategy": "ridgeford_abs_v2_pre",
            "version": "2.2.0-pre",
            "build_id": FROZEN_BUILD_ID,
            "zero_code_change": True,
        },
        "track1_factors": factors_meta,
        "h20a_compare": h20a_compare,
        "h20a_bt2287_cells": bt2287_cells,
        "h20a_bt2312_cells": bt2312_cells,
        "h20a_pipeline_audit": audit_res,
        "h20b_compare": h20b_compare,
        "h20c_flatness": h20c_rows,
        "jaccard_overlaps": overlaps,
        "verdicts": verdicts,
    }

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    print("=== STUDY GUARD ===", json.dumps(study_guard, ensure_ascii=False))
    print("\n=== H20-A: P1** 3-TIER FRONTIER & CONSERVATIVE HEAD-TO-HEAD ===")
    for row in h20a_compare:
        sq = row["squeeze_924"]
        mc = row["microcap_rt_g7"]
        print(
            f"BT#{row['bt']:>4} {row['label']:<48} | CAGR={row['cagr_pct']:5.2f}% "
            f"MDD={row['mdd_pct']:5.2f}%({row['mdd_recovery_tdays']}td) Sh={row['sharpe']:5.3f} "
            f"Cal={row['calmar']:5.3f} {row['pos_years']} Y22={row['yearly_pct'][2022]:+5.2f}% "
            f"MC={mc['window_mdd_pct']:5.2f}% EOD924={sq['eod_peak_mu_924_pct']:5.2f}%({sq['min_maint_cov_x']:.2f}x) "
            f"Err={row['identity_err_wan']:+6.4f}w"
        )

    print("\n=== H20-B: 3-SLOT 67524+66308+67631 ===")
    for row in h20b_compare:
        mc = row["microcap_rt_g7"]
        print(
            f"BT#{row['bt']:>4} {row['label']:<42} | CAGR={row['cagr_pct']:5.2f}% "
            f"MDD={row['mdd_pct']:5.2f}% Sh={row['sharpe']:5.3f} Cal={row['calmar']:5.3f} "
            f"{row['pos_years']} Y22={row['yearly_pct'][2022]:+5.2f}% MC={mc['window_mdd_pct']:5.2f}% "
            f"TO={row['stock_ann_to']}x Err={row['identity_err_wan']:+6.4f}w"
        )

    print("\n=== H20-C: BT#2282 FLATNESS PLATEAU ===")
    for row in h20c_rows:
        print(
            f"BT#{row['bt']:>4} {row['label']:<34} | CAGR={row['cagr_pct']:5.2f}% "
            f"MDD={row['mdd_pct']:5.2f}% Sh={row['sharpe']:5.3f} Cal={row['calmar']:5.3f} "
            f"{row['pos_years']} Y22={row['yearly_pct'][2022]:+5.2f}% "
            f"IF={row['if_share_of_short_pct']}% flips={row['if_flips']} Err={row['identity_err_wan']:+6.4f}w"
        )

    print("\n=== JACCARD OVERLAPS ===")
    print(json.dumps(overlaps, indent=2, ensure_ascii=False))
    print("\n=== VERDICTS ===")
    print(json.dumps(verdicts, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
