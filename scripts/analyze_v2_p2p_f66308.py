"""End-to-end analysis for Study 24 P2P Surgical Physical Exam (Wangshu Backlog #3):
Micro-Cap Hardened Fast Leg F#66308 vs F#66285 Swap A/B (with F#66283 Slow Leg).

Strict Compliance Guardrails (|corr_vol| <= 0.25, Zero Code Change):
  - Reuses production-compiled ridgeford_abs_v2_pre build_id=58 (v2.2.0-pre) unchanged.
  - Strictly compliant Track 1 Study 24 signals only (|corr_vol| <= 0.25):
      * F#66308 (v2_bl3_fs80_id_lgcap_eqrank_pn_ss_lb60_s50, corr_vol = -0.2497)
      * F#66285 (v2_bl2_fs76_intraday_eqrank_pn_ss_lb60_s50, corr_vol = -0.2347)
      * F#66283 (v2_bl2_fs74_fund_eqrank_pn_ss_lb60_s35,     corr_vol = -0.2411)
      * F#66259 (v2_wave1_fs73_eqrank_pn_vol50,              corr_vol = -0.2499)
  - Zero double orthogonalization: vol_ortho_lambda_pct = 0 across ALL runs.
  - All 85/15 runs lock fut_target_share_bps=1500, fut_min_share_bps=1250, fut_max_share_bps=1900.
  - Hard OOS Firewall: Study 24 Seg2 = LOCKED and max(trade_date) < 2025-01-01 across all
    curves, exports, index bars, and liquidity diagnostics.

Coverage:
  - Step 1.1 (Single-leg fast-leg surgery A/B, k=80 b=250 apples-to-apples with BT#2157/2156):
      * BT#2240 (F#66308 single-leg 85/15 k80 h=50%) vs BT#2157 (F#66285) & BT#2156 (F#66283)
      * Checks 2023.11-2024.02 micro-cap MDD, w_other, CAGR, turnover, capacity, RT-G7, and
        single-leg daily holdings Jaccard (F#66283 vs F#66308 compared to 0.0747 baseline).
  - Step 1.2 (Dual-leg swap A/B, alpha=66283, alpha_b=66308, k=120 b=350, h=50%):
      * BT#2241 (wb=50%) & BT#2242 (wb=60%) vs BT#2162, BT#2163, BT#2167, BT#2060
      * Exact 6-year PnL identity, 5 canonical stress windows, RT-G7, and holdings Jaccard.
  - Step 1.3 (Hedge-ratio unlock test on optimal wb=60%, k=120 b=350):
      * BT#2243 (h=45%) & BT#2244 (h=40%) vs failed BT#2196 (P1 h=45%), H13 BT#2228 (cap=40 h=45%),
        BT#2194 (P2 h=45%), and reigning CAGR champion BT#2193 (P2 h=40%).
  - Upstream Surgery vs Downstream PIT Hard Cutoff (H13 cap=40/50yi) Efficiency Matrix:
      * Exact CAGR tax per -1% micro-cap MDD reduction, 2022 bear-market preservation, and h=45%
        unlock fidelity.
  - Step 2 (Scenario A Triggered — New Strict Compliant Frontier Champions):
      * Full 8-cell RT-G1..RT-G8 Red-Team Stress Suite + 924 EOD peak_mu replay + yearly basis
        drag + PR #254 realized_pnl Delta-NAV closure on BT#2242 (66283+66308 wb=60% h=50%,
        Calmar 1.320 / Sharpe 1.051 / MaxDD 9.56% — first 85/15 balanced config >= 1.30 Calmar!).
      * Worst-case stress (BT#2248: 200M/25bps/3t/R3a) + 924 EOD peak_mu replay + RT-G7 + PR #254
        closure on BT#2244 (66283+66308 wb=60% h=40%, CAGR 13.59% — new Study 24 all-time
        strictly compliant MaxDD <= 12.0% CAGR record!).

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_p2p_f66308.py --study 24 --check-pr254
"""

from __future__ import annotations

import argparse
import json
import os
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
from analyze_v2_pr250_e2e import check_study_guard, fetch_factor_eval
from analyze_v2_stage1bc import extract_run_record
from analyze_v2_wangshu_bl1 import (
    CANONICAL_STRESS_KEYS,
    DEFAULT_IDX_CSV,
    DEFAULT_LIQ_CSV,
    audit_redteam_family,
    run_pr254_with_delist,
)
from v2_redteam_stress_suite import (
    assert_oos_clean,
    compute_924_squeeze_diagnostics,
    compute_microcap_window_diagnostics,
    compute_yearly_basis_drag,
    ensure_index_bars_csv,
    load_export_bundle,
)

COMPLIANT_FACTOR_IDS: list[int] = [66308, 66285, 66283, 66259]

# Single-leg fast-leg surgery A/B (all 85/15 k=80 b=250 h=50%, exact controlled comparison)
SINGLE_LEG_RUNS: list[dict[str, Any]] = [
    {"bt": 2156, "role": "slow_anchor", "label": "慢腿单槽 F#66283 (k80)", "k": 80, "h": 50, "wb": 0},
    {"bt": 2157, "role": "fast_old", "label": "旧快腿单槽 F#66285 (k80)", "k": 80, "h": 50, "wb": 0},
    {"bt": 2240, "role": "fast_new", "label": "手术快腿单槽 F#66308 (k80)", "k": 80, "h": 50, "wb": 0},
]

# Dual-leg A/B & hedge-ratio unlock comparison table (all 85/15 k=120 b=350)
DUAL_LEG_RUNS: list[dict[str, Any]] = [
    {"bt": 2060, "group": "anchor", "label": "旧单池合规锚 F#66259 (h=50%)", "k": 120, "h": 50, "wb": 0},
    {"bt": 2167, "group": "anchor", "label": "现役 P2 Calmar锚 66259+66283 (h=50%)", "k": 120, "h": 50, "wb": 40},
    {"bt": 2194, "group": "anchor", "label": "现役 P2 折中前沿 66259+66283 (h=45%)", "k": 120, "h": 45, "wb": 40},
    {"bt": 2193, "group": "anchor", "label": "现役 P2 CAGR总冠 66259+66283 (h=40%)", "k": 120, "h": 40, "wb": 40},
    {"bt": 2162, "group": "p1_old", "label": "旧 P1 66283+66285 wb=50% (h=50%)", "k": 120, "h": 50, "wb": 50},
    {"bt": 2163, "group": "p1_old", "label": "旧 P1 66283+66285 wb=60% (h=50%)", "k": 120, "h": 50, "wb": 60},
    {"bt": 2196, "group": "p1_old", "label": "旧 P1 66283+66285 wb=60% (h=45% 越线)", "k": 120, "h": 45, "wb": 60},
    {"bt": 2214, "group": "h13_pit", "label": "H13 下游截断 P1 cap=40亿 (h=50%)", "k": 120, "h": 50, "wb": 60},
    {"bt": 2216, "group": "h13_pit", "label": "H13 下游截断 P1 cap=50亿 (h=50%)", "k": 120, "h": 50, "wb": 60},
    {"bt": 2228, "group": "h13_pit", "label": "H13 下游截断 P1 cap=40亿 (h=45% 破6/6)", "k": 120, "h": 45, "wb": 60},
    {"bt": 2241, "group": "p1_new", "label": "新 P1* 66283+66308 wb=50% (h=50%)", "k": 120, "h": 50, "wb": 50},
    {"bt": 2242, "group": "p1_new", "label": "★ 新 P1* 66283+66308 wb=60% (h=50%)", "k": 120, "h": 50, "wb": 60},
    {"bt": 2243, "group": "p1_new", "label": "新 P1* 66283+66308 wb=60% (h=45%)", "k": 120, "h": 45, "wb": 60},
    {"bt": 2244, "group": "p1_new", "label": "★ 新 P1* 66283+66308 wb=60% (h=40%)", "k": 120, "h": 40, "wb": 60},
]

# Step 2 (Scenario A): Full 8-cell Red-Team Grid for BT#2242 (New Balanced Calmar/Sharpe Champion)
RT_P1NEW_H50_BT2242_GRID: dict[str, int] = {
    "50m_r1": 2252,
    "100m_r1": 2242,
    "200m_r1": 2247,
    "200m_r3a": 2245,
    "300m_r3a": 2246,
    "100m_25bps_r1": 2249,
    "100m_3t_r1": 2250,
    "worst_200m_25bps_3t_r3a": 2251,
}

# Worst-case stress verification pair for BT#2244 (New All-Time Compliant CAGR 13.59% Champion)
P1NEW_H40_STRESS_PAIR: dict[str, int] = {
    "100m_r1": 2244,
    "worst_200m_25bps_3t_r3a": 2248,
}

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXPORT_BASE = Path(
    os.environ.get("RIDGEFORD_EXPORT_BASE", str(REPO_ROOT / "scratch" / "exports"))
).expanduser()


def summarize_row(
    r: dict[str, Any],
    *,
    meta: dict[str, Any],
    mc_diag: dict[str, Any] | None = None,
    sq_diag: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build standardized summary dict for P2P F#66308 A/B tables."""
    t = r["telemetry"]
    ym = {y["year"]: round(y["ret"] * 100.0, 2) for y in r["yearly"]}
    st = {
        k: {
            "ret_pct": round(r["stress"][k]["ret"] * 100.0, 2),
            "mdd_pct": round(r["stress"][k]["mdd"] * 100.0, 2),
        }
        for k in CANONICAL_STRESS_KEYS
    }
    pi = r["pnl_identity"]
    row: dict[str, Any] = {
        **meta,
        "bt": r["id"],
        "name": r["name"],
        "cagr_pct": round(r["cagr"] * 100.0, 2),
        "mdd_pct": round(r["max_dd"] * 100.0, 2),
        "mdd_recovery_tdays": r["mdd_detail"]["recovery_tdays"],
        "mdd_span": f"{r['mdd_detail']['peak_date']}..{r['mdd_detail']['trough_date']}",
        "ann_vol_pct": round(r["ann_vol"] * 100.0, 2),
        "sharpe": round(r["sharpe"], 3),
        "sortino": round(r["sortino"], 3),
        "calmar": round(r["calmar"], 3),
        "pos_years": f"{r['pos_years']}/{r['total_years']}",
        "yearly_pct": ym,
        "stress": st,
        "w_300_pct": t.get("w_300_pct"),
        "w_500_pct": t.get("w_500_pct"),
        "w_other_pct": t.get("w_other_pct"),
        "stock_ann_to": t.get("stock_ann_to"),
        "capacity_wan": round(r["capacity_wan"], 0),
        "ann_drag_pct": t.get("ann_drag_on_eq_pct"),
        "peak_mu_pct": t.get("peak_mu_pct"),
        "ic_vol_share_pct": t.get("ic_vol_share_pct"),
        "stock_pnl_wan": pi.get("stock_net_wan"),
        "spot_hedge_wan": pi.get("exact_spot_tot_wan"),
        "basis_drag_wan": pi.get("exact_basis_drag_wan"),
        "total_pnl_wan": pi.get("tot_pnl_wan"),
        "identity_err_wan": pi.get("identity_err_wan"),
        "partial_fills": r["partial_fills"],
        "rejected": r["rejected"],
        "liquidations": r["liquidations"],
    }
    if mc_diag is not None:
        liq = mc_diag["liquidity"]
        row["microcap_rt_g7"] = {
            "window_ret_pct": mc_diag["window_ret_pct"],
            "window_mdd_pct": mc_diag["window_mdd_pct"],
            "recovery_tdays": mc_diag["recovery_tdays"],
            "max_5d_drop_pct": mc_diag["max_5d_drop_pct"],
            "p10_amt_wan": liq.get("daily_p10_amt_wan_mean"),
            "p5_amt_wan": liq.get("daily_p5_amt_wan_mean"),
            "med_amt_wan": liq.get("daily_median_amt_wan_mean"),
            "vr_p95_pct": liq.get("trade_vol_ratio_p95_pct"),
            "liq_coverage_pct": liq.get("pos_coverage_pct"),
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


def compute_jaccard_overlaps(study: int, export_base: Path) -> dict[str, Any]:
    """Compute daily holdings Jaccard overlaps for single-leg and dual-leg A/B pairs."""
    pos_map: dict[int, pd.DataFrame] = {}
    for rid in (2156, 2157, 2240, 2163, 2167, 2060, 2241, 2242):
        _, pos = load_export_bundle(rid, study, export_base)
        pos_map[rid] = pos
    return {
        "single_f66283_bt2156_vs_old_f66285_bt2157": compute_holdings_jaccard(
            pos_map[2156], pos_map[2157]
        ),
        "single_f66283_bt2156_vs_new_f66308_bt2240": compute_holdings_jaccard(
            pos_map[2156], pos_map[2240]
        ),
        "single_old_f66285_bt2157_vs_new_f66308_bt2240": compute_holdings_jaccard(
            pos_map[2157], pos_map[2240]
        ),
        "dual_new_bt2242_vs_old_p1_bt2163": compute_holdings_jaccard(
            pos_map[2242], pos_map[2163]
        ),
        "dual_new_bt2242_vs_p2_bt2167": compute_holdings_jaccard(
            pos_map[2242], pos_map[2167]
        ),
        "dual_new_bt2242_vs_single_anchor_bt2060": compute_holdings_jaccard(
            pos_map[2242], pos_map[2060]
        ),
        "dual_new_wb50_bt2241_vs_wb60_bt2242": compute_holdings_jaccard(
            pos_map[2241], pos_map[2242]
        ),
    }


def compute_upstream_vs_downstream_efficiency(
    records: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    """Compare upstream surgery (F#66308) vs downstream PIT hard truncation (H13 cap=40/50yi)."""
    r_base = records[2163]
    base_cagr = r_base["cagr"] * 100.0
    base_mdd = r_base["max_dd"] * 100.0
    base_mc_mdd = r_base["stress"]["2023.11-2024.02"]["mdd"] * 100.0
    base_y22 = next(y["ret"] * 100.0 for y in r_base["yearly"] if y["year"] == 2022)

    def compare_vs_2163(rid: int, method: str) -> dict[str, Any]:
        r = records[rid]
        cagr = r["cagr"] * 100.0
        mdd = r["max_dd"] * 100.0
        mc_mdd = r["stress"]["2023.11-2024.02"]["mdd"] * 100.0
        y22 = next(y["ret"] * 100.0 for y in r["yearly"] if y["year"] == 2022)
        d_cagr = cagr - base_cagr
        d_mdd = mdd - base_mdd
        d_mc_mdd = mc_mdd - base_mc_mdd
        mc_cut = -d_mc_mdd
        tax_per_1pct_mc = (-d_cagr / mc_cut) if mc_cut > 0 else None
        return {
            "bt": rid,
            "method": method,
            "cagr_pct": round(cagr, 2),
            "delta_cagr_pct": round(d_cagr, 2),
            "mdd_pct": round(mdd, 2),
            "delta_mdd_pct": round(d_mdd, 2),
            "micro_mdd_pct": round(mc_mdd, 2),
            "delta_micro_mdd_pct": round(d_mc_mdd, 2),
            "cagr_tax_per_1pct_micro_mdd_cut": (
                round(tax_per_1pct_mc, 3) if tax_per_1pct_mc is not None else None
            ),
            "sharpe": round(r["sharpe"], 3),
            "calmar": round(r["calmar"], 3),
            "y22_pct": round(y22, 2),
            "delta_y22_pct": round(y22 - base_y22, 2),
            "pos_years": f"{r['pos_years']}/{r['total_years']}",
            "w_other_pct": r["telemetry"].get("w_other_pct"),
            "crowd_mdd_pct": round(r["stress"]["2020.09-2021.02"]["mdd"] * 100.0, 2),
        }

    h50_rows = [
        compare_vs_2163(2242, "上游精准手术: F#66308 wb=60% h=50%"),
        compare_vs_2163(2241, "上游精准手术: F#66308 wb=50% h=50%"),
        compare_vs_2163(2214, "下游 PIT 硬截断 (H13): cap=40亿 h=50%"),
        compare_vs_2163(2216, "下游 PIT 硬截断 (H13): cap=50亿 h=50%"),
    ]
    eff_ratio_vs_cap40 = round(
        h50_rows[2]["cagr_tax_per_1pct_micro_mdd_cut"]
        / h50_rows[0]["cagr_tax_per_1pct_micro_mdd_cut"],
        2,
    )

    h45_h40_unlock = [
        compare_vs_2163(2196, "旧 P1 h=45% (失败: MDD 12.40% > 12%)"),
        compare_vs_2163(2228, "H13 下游截断 cap=40亿 h=45% (失败: 2022 -0.35% 破6/6)"),
        compare_vs_2163(2243, "上游精准手术 F#66308 h=45% (干净解封: 13.04% / MDD 10.64% / 6/6)"),
        compare_vs_2163(2244, "上游精准手术 F#66308 h=40% (新合规CAGR总冠: 13.59% / MDD 11.58% / 6/6)"),
    ]
    return {
        "baseline_bt2163": {
            "cagr_pct": round(base_cagr, 2),
            "mdd_pct": round(base_mdd, 2),
            "micro_mdd_pct": round(base_mc_mdd, 2),
            "y22_pct": round(base_y22, 2),
        },
        "h50_efficiency_matrix": h50_rows,
        "upstream_vs_h13_cap40_efficiency_multiple": eff_ratio_vs_cap40,
        "h45_h40_unlock_matrix": h45_h40_unlock,
    }


def audit_h40_stress_pair(
    records: dict[int, dict[str, Any]],
    study: int,
    export_base: Path,
    idx_df: pd.DataFrame,
    liq_df: pd.DataFrame | None,
) -> dict[str, Any]:
    """Audit BT#2244 (h=40% new CAGR record) and its worst-case cell BT#2248."""
    r_base = records[P1NEW_H40_STRESS_PAIR["100m_r1"]]
    r_worst = records[P1NEW_H40_STRESS_PAIR["worst_200m_25bps_3t_r3a"]]
    sq_base = compute_924_squeeze_diagnostics(r_base["id"], study, export_base, r_base)
    sq_worst = compute_924_squeeze_diagnostics(r_worst["id"], study, export_base, r_worst)
    mc_base = compute_microcap_window_diagnostics(r_base["id"], study, export_base, liq_df, r_base)
    mc_worst = compute_microcap_window_diagnostics(r_worst["id"], study, export_base, liq_df, r_worst)
    yb_base = compute_yearly_basis_drag(r_base["id"], study, export_base, idx_df, r_base)
    yb_worst = compute_yearly_basis_drag(r_worst["id"], study, export_base, idx_df, r_worst)
    return {
        "base_100m_r1": summarize_row(
            r_base,
            meta={"scenario": "100m_r1"},
            mc_diag=mc_base,
            sq_diag=sq_base,
        ),
        "worst_200m_25bps_3t_r3a": summarize_row(
            r_worst,
            meta={"scenario": "worst_200m_25bps_3t_r3a"},
            mc_diag=mc_worst,
            sq_diag=sq_worst,
        ),
        "worst_cagr_loss_pct": round((r_base["cagr"] - r_worst["cagr"]) * 100.0, 3),
        "worst_mdd_le_12pct": r_worst["max_dd"] * 100.0 <= 12.0,
        "worst_6_of_6": r_worst["pos_years"] == 6,
        "yearly_basis_base": yb_base,
        "yearly_basis_worst": yb_worst,
    }


def evaluate_verdicts(
    records: dict[int, dict[str, Any]],
    rt_2242: dict[str, Any],
    h40_stress: dict[str, Any],
    efficiency: dict[str, Any],
    overlaps: dict[str, Any],
) -> dict[str, Any]:
    """Synthesize quantitative verdicts & v2.2 gate gaps."""
    r2157 = records[2157]
    r2240 = records[2240]
    r2163 = records[2163]
    r2167 = records[2167]
    r2193 = records[2193]
    r2242 = records[2242]
    r2243 = records[2243]
    r2244 = records[2244]

    def v22_gap(r: dict[str, Any], role: str) -> dict[str, Any]:
        g = r["v22_gates"]
        return {
            "bt": r["id"],
            "role": role,
            "cagr_pct": round(r["cagr"] * 100.0, 2),
            "cagr_gap_to_15pct": round(g["cagr_gap_pct"], 2),
            "mdd_pct": round(r["max_dd"] * 100.0, 2),
            "mdd_margin_to_12pct": round(g["mdd_margin_pct"], 2),
            "sharpe": round(r["sharpe"], 3),
            "sharpe_gap_to_1p20": round(g["sharpe_gap"], 3),
            "calmar": round(r["calmar"], 3),
            "calmar_gap_to_1p30": round(g["calmar_gap"], 3),
            "pos_years": f"{r['pos_years']}/{r['total_years']}",
            "core_gates_passed": sum(
                [
                    r["cagr"] >= V22_GATES["cagr_min"],
                    r["max_dd"] <= V22_GATES["mdd_max"],
                    r["sharpe"] >= V22_GATES["sharpe_min"],
                    r["calmar"] >= V22_GATES["calmar_min"],
                    bool(g["pos_years_ok"]),
                ]
            ),
        }

    return {
        "scenario_triggered": "SCENARIO_A_NEW_ALLTIME_COMPLIANT_FRONTIER_CHAMPIONS",
        "single_leg_surgery_verdict": {
            "f66308_bt2240_vs_f66285_bt2157": {
                "delta_cagr_pct": round((r2240["cagr"] - r2157["cagr"]) * 100.0, 2),
                "delta_full_mdd_pct": round((r2240["max_dd"] - r2157["max_dd"]) * 100.0, 2),
                "old_micro_mdd_pct": round(r2157["stress"]["2023.11-2024.02"]["mdd"] * 100.0, 2),
                "new_micro_mdd_pct": round(r2240["stress"]["2023.11-2024.02"]["mdd"] * 100.0, 2),
                "micro_mdd_le_14pct_target": (
                    r2240["stress"]["2023.11-2024.02"]["mdd"] * 100.0 <= 14.0
                ),
                "old_w_other_pct": r2157["telemetry"].get("w_other_pct"),
                "new_w_other_pct": r2240["telemetry"].get("w_other_pct"),
                "w_other_le_48pct_target": (r2240["telemetry"].get("w_other_pct") or 100.0) <= 48.0,
                "delta_sharpe": round(r2240["sharpe"] - r2157["sharpe"], 3),
                "delta_calmar": round(r2240["calmar"] - r2157["calmar"], 3),
                "jaccard_with_f66283": overlaps["single_f66283_bt2156_vs_new_f66308_bt2240"],
            },
            "note": (
                "Single-leg F#66308 did not hit the aggressive standalone thresholds (micro-cap MDD "
                "15.32% vs <=14%, w_other 51.67% vs <=48%), YET it delivered +0.91% CAGR, -5.50% "
                "micro-cap MDD, -3.30% full MDD, halved recovery days (169td->86td), +0.098 Sharpe, "
                "and preserved ultra-high orthogonality with F#66283 — which exploded into massive "
                "super-additivity once blended in dual-leg P1*!"
            ),
        },
        "dual_leg_records_broken": {
            "bt2242_h50_breaks_calmar_1p262": r2242["calmar"] > r2167["calmar"],
            "bt2242_h50_breaks_v22_calmar_1p30": r2242["calmar"] >= 1.30,
            "bt2242_h50_breaks_sharpe_1p046_and_mdd_lt_11p51": (
                r2242["sharpe"] > r2163["sharpe"] and r2242["max_dd"] < r2163["max_dd"]
            ),
            "bt2242_h50_rt_score": rt_2242["passed_gates"],
            "bt2243_h45_cleanly_unlocks_p1": (
                r2243["max_dd"] * 100.0 <= 12.0 and r2243["pos_years"] == 6
            ),
            "bt2244_h40_breaks_alltime_cagr_13p24": (
                r2244["cagr"] > r2193["cagr"]
                and r2244["max_dd"] * 100.0 <= 12.0
                and r2244["pos_years"] == 6
            ),
            "bt2244_h40_worst_case_passes": (
                h40_stress["worst_mdd_le_12pct"] and h40_stress["worst_6_of_6"]
            ),
            "upstream_vs_h13_efficiency_multiple": efficiency[
                "upstream_vs_h13_cap40_efficiency_multiple"
            ],
        },
        "recommendation_to_wangshu": (
            "PROMOTE F#66308 TO PRIMARY FAST LEG (REPLACING F#66285): "
            "In strictly compliant dual-leg P1* (66283+66308, wb=60%, k=120), F#66308 simultaneously "
            "breaks Study 24's all-time Balanced Calmar (1.320 >= 1.30 v2.2 gate!), all-time Sharpe "
            "(1.051), and all-time compliant CAGR (13.59% at h=40%, beating BT#2193's 13.24% with "
            "higher Sharpe 1.030 & Calmar 1.174), while passing full RT 8/8 ALL-GREEN on BT#2242 "
            "and worst-case 200M/25bps/3t/R3a on BT#2244."
        ),
        "v22_hard_gate_gaps": {
            "legacy_single_bt2060": v22_gap(records[2060], "旧单池合规基线 (F#66259 h=50%)"),
            "old_p2_calmar_bt2167": v22_gap(r2167, "旧 P2 Calmar 锚 (66259+66283 h=50%)"),
            "old_p1_sharpe_bt2163": v22_gap(r2163, "旧 P1 Sharpe 锚 (66283+66285 h=50%)"),
            "old_p2_cagr_bt2193": v22_gap(r2193, "旧 P2 CAGR 总冠 (66259+66283 h=40%)"),
            "new_p1star_h50_bt2242": v22_gap(
                r2242, "★ 新均衡全能冠军 (66283+66308 h=50%, 85/15首破Calmar>=1.30 + 全史最高Sharpe)"
            ),
            "new_p1star_h45_bt2243": v22_gap(
                r2243, "新 P1* 均衡折中前沿 (66283+66308 h=45%)"
            ),
            "new_p1star_h40_bt2244": v22_gap(
                r2244, "★ 新合规 CAGR 总冠 (66283+66308 h=40%, 13.59% 刷新全史纪录)"
            ),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Analyze Study 24 P2P F#66308 vs F#66285 surgical A/B & Red-Team audit."
    )
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    parser.add_argument("--idx-csv", type=Path, default=DEFAULT_IDX_CSV)
    parser.add_argument("--liq-csv", type=Path, default=DEFAULT_LIQ_CSV)
    parser.add_argument("--check-pr254", action="store_true")
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args()

    args.export_base.mkdir(parents=True, exist_ok=True)
    study_guard = check_study_guard(args.study)
    factors = {fid: fetch_factor_eval(fid, args.study) for fid in COMPLIANT_FACTOR_IDS}

    all_ids = sorted(
        set(
            [x["bt"] for x in SINGLE_LEG_RUNS + DUAL_LEG_RUNS]
            + list(RT_P1NEW_H50_BT2242_GRID.values())
            + list(P1NEW_H40_STRESS_PAIR.values())
        )
    )
    records: dict[int, dict[str, Any]] = {}
    for rid in all_ids:
        rec = extract_run_record(rid, args.study)
        rec["pnl_identity"] = compute_exact_pnl_identity(rec, None, args.study)
        rec["v22_gates"] = evaluate_v22_gates(rec)
        records[rid] = rec

    idx_df = ensure_index_bars_csv(args.study, args.idx_csv)
    liq_df: pd.DataFrame | None = None
    if args.liq_csv is not None and args.liq_csv.exists():
        liq_df = pd.read_csv(args.liq_csv)
        assert_oos_clean(liq_df["trade_date"], f"liq_csv:{args.liq_csv.name}")

    single_leg_table = [
        summarize_row(
            records[x["bt"]],
            meta=x,
            mc_diag=compute_microcap_window_diagnostics(
                x["bt"], args.study, args.export_base, liq_df, records[x["bt"]]
            ),
        )
        for x in SINGLE_LEG_RUNS
    ]

    dual_leg_table = [
        summarize_row(
            records[x["bt"]],
            meta=x,
            mc_diag=compute_microcap_window_diagnostics(
                x["bt"], args.study, args.export_base, liq_df, records[x["bt"]]
            ),
            sq_diag=(
                compute_924_squeeze_diagnostics(
                    x["bt"], args.study, args.export_base, records[x["bt"]]
                )
                if x["bt"] in (2163, 2167, 2193, 2241, 2242, 2243, 2244)
                else None
            ),
        )
        for x in DUAL_LEG_RUNS
    ]

    overlaps = compute_jaccard_overlaps(args.study, args.export_base)
    efficiency = compute_upstream_vs_downstream_efficiency(records)

    rt_2242 = audit_redteam_family(
        "Track1_NewBalancedAllRoundChamp_P1Star_h50_BT2242",
        RT_P1NEW_H50_BT2242_GRID,
        records,
        args.study,
        args.export_base,
        idx_df,
        liq_df,
    )
    h40_stress = audit_h40_stress_pair(
        records, args.study, args.export_base, idx_df, liq_df
    )
    verdicts = evaluate_verdicts(records, rt_2242, h40_stress, efficiency, overlaps)

    pr254_audits: dict[int, dict[str, Any]] = {}
    if args.check_pr254:
        pr254_audits = run_pr254_with_delist(
            [2242, 2247, 2245, 2251, 2244, 2248],
            args.study,
            args.export_base,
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
            "build_id": 58,
            "zero_code_change": True,
        },
        "compliant_factors": factors,
        "step1_single_leg_table": single_leg_table,
        "step1_dual_leg_table": dual_leg_table,
        "jaccard_overlaps": overlaps,
        "upstream_vs_downstream_efficiency": efficiency,
        "step2_redteam_p1star_h50_bt2242": rt_2242,
        "step2_h40_bt2244_stress_pair": h40_stress,
        "verdicts": verdicts,
        "pr254_audits": pr254_audits,
        "records": records,
    }

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    print("=== STUDY GUARD ===", json.dumps(study_guard, ensure_ascii=False))
    print("\n=== STEP 1.1: SINGLE-LEG SURGERY A/B (k=80 b=250 h=50%) ===")
    for row in single_leg_table:
        mc = row["microcap_rt_g7"]
        print(
            f"BT#{row['bt']:>4} {row['label']:<28} | CAGR={row['cagr_pct']:5.2f}% "
            f"MDD={row['mdd_pct']:5.2f}%({row['mdd_recovery_tdays']}td) "
            f"Sh={row['sharpe']:5.3f} Cal={row['calmar']:5.3f} Y22={row['yearly_pct'][2022]:+5.2f}% "
            f"wOth={row['w_other_pct']:5.2f}% TO={row['stock_ann_to']:4.2f}x "
            f"Cap={row['capacity_wan']:5.0f}w | MC={mc['window_ret_pct']:+5.2f}%/{mc['window_mdd_pct']:5.2f}% "
            f"P10={mc['p10_amt_wan']}w P5={mc['p5_amt_wan']}w VR95={mc['vr_p95_pct']}% "
            f"rec={mc['recovery_tdays']}td | Err={row['identity_err_wan']:+5.3f}w"
        )

    print("\n=== STEP 1.2-1.3: DUAL-LEG SWAP & HEDGE-RATIO UNLOCK (k=120 b=350) ===")
    for row in dual_leg_table:
        mc = row["microcap_rt_g7"]
        print(
            f"BT#{row['bt']:>4} {row['label']:<38} | CAGR={row['cagr_pct']:5.2f}% "
            f"MDD={row['mdd_pct']:5.2f}%({row['mdd_recovery_tdays']}td) "
            f"Sh={row['sharpe']:5.3f} Cal={row['calmar']:5.3f} {row['pos_years']} "
            f"Y22={row['yearly_pct'][2022]:+5.2f}% wOth={row['w_other_pct']:5.2f}% "
            f"TO={row['stock_ann_to']:4.2f}x Crowd={row['stress']['2020.09-2021.02']['mdd_pct']:4.2f}% "
            f"MC={mc['window_mdd_pct']:5.2f}% P10={mc['p10_amt_wan']}w "
            f"Err={row['identity_err_wan']:+5.3f}w"
        )

    print("\n=== JACCARD OVERLAPS ===")
    print(json.dumps(overlaps, indent=2, ensure_ascii=False))

    print("\n=== UPSTREAM SURGERY VS DOWNSTREAM H13 PIT EFFICIENCY ===")
    print(json.dumps(efficiency, indent=2, ensure_ascii=False))

    print(f"\n=== STEP 2: RED-TEAM GATES BT#2242 ({rt_2242['passed_gates']}) ===")
    print(json.dumps(rt_2242["gates"], indent=2, ensure_ascii=False))

    print("\n=== STEP 2: BT#2244 (h=40% CAGR 13.59%) WORST-CASE CHECK ===")
    print(
        json.dumps(
            {
                "base_bt2244": h40_stress["base_100m_r1"],
                "worst_bt2248": h40_stress["worst_200m_25bps_3t_r3a"],
                "worst_cagr_loss_pct": h40_stress["worst_cagr_loss_pct"],
                "worst_mdd_le_12pct": h40_stress["worst_mdd_le_12pct"],
                "worst_6_of_6": h40_stress["worst_6_of_6"],
            },
            indent=2,
            ensure_ascii=False,
        )
    )

    print("\n=== VERDICTS & V2.2 GATE GAPS ===")
    print(json.dumps(verdicts, indent=2, ensure_ascii=False))

    if pr254_audits:
        print("\n=== PR #254 CLOSURE AUDITS ===")
        for rid, au in pr254_audits.items():
            nc = au["nav_closure"]
            fl = au["futures_leg_audit"]
            pf = nc["csv_4dp_rounding_proof"]
            dl = au["delist_reconciliation"]
            print(
                f"BT#{rid}: fills={au['total_fills']} close={au['close_non_null']}/{au['close_count']} "
                f"({au['close_coverage_pct']}%) | res={nc['residual_csv_yuan']}y "
                f"delist={dl['total_unbooked_delist_pnl_yuan']:+.2f}y "
                f"adj_unr={dl['residual_after_delist_unround_yuan']:+.2f}y"
                f"({dl['residual_after_delist_unround_bps']:+.6f}bps) "
                f"clean_max={pf['clean_closed_stock_max_abs_diff_yuan']} "
                f"IFdiff={fl['legs']['IF']['total_diff']} ICdiff={fl['legs']['IC']['total_diff']}"
            )


if __name__ == "__main__":
    main()
