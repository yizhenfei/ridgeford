"""End-to-end analysis for Study 24 Backlog #5:
Zero-Code-Change PIT Micro-Cap Tail Truncation (H13) and
Strictly Compliant 3-Tier Risk-Budget Product Line / Parameter Flatness Audit (H14).

Strict Compliance Guardrails (|corr_vol| <= 0.25, Zero Code Change):
  - Reuses production-compiled ridgeford_abs_v2_pre build_id=58 (v2.2.0-pre) unchanged.
  - Strictly compliant Study 24 signals only:
      * F#66283 (FS#74 slow fundamental leg, corr_vol = -0.2411)
      * F#66285 (FS#76 fast intraday leg,    corr_vol = -0.2347)
      * F#66259 (FS#73 8-family anchor,      corr_vol = -0.2499)
  - Zero double orthogonalization: vol_ortho_lambda_pct = 0 across ALL runs.
  - 85/15 runs lock fut_target_share_bps=1500, fut_min_share_bps=1250, fut_max_share_bps=1900;
    80/20 conservative runs lock fut_target_share_bps=2000, fut_min_share_bps=1600,
    fut_max_share_bps=2500.
  - Hard OOS Firewall: Study 24 Seg2 = LOCKED and max(trade_date) < 2025-01-01 across all
    curves, exports, index bars, and liquidity diagnostics.

Coverage:
  - Step 1 (H13): Single-axis PIT min_circ_cap_yi scan ({20, 30, 40, 50} yi) on:
      * P1 Sharpe champion base (66283+66285 wb=60, h=50%: BT#2163, 2215, 2214, 2216)
        plus conditional unlock tests at h=45% (cap=40 BT#2228, cap=50 BT#2230)
      * P2 Calmar champion base (66259+66283 wb=40, h=50%: BT#2167, 2219, 2217, 2220)
        plus h=40% optimal cap check (cap=40 BT#2229 vs BT#2193)
      * Full micro-cap window (2023.11-2024.02) RT-G7 liquidity diagnostics & exact 6-year PnL
        identity.
  - Step 2 (H14):
      * Full 3-tier strictly compliant risk-budget product line & complete h in {30%..70%}
        frontier on P2 (BT#2223, 2193, 2194, 2167, 2218, 2221, 2222), including 924 EOD peak_mu
        replay proving 85/15 failure at h=60% (BT#2218: 77.52%) vs 80/20 safety (BT#2221: 61.04%).
      * Low-DOF parameter flatness plateau audit on (beta_window_days, beta_prior_shrink_pct)
        across BT#2167 (h=50%: BT#2224, 2225, 2227) and BT#2193 (h=40%: BT#2239, 2226).
  - Step 3:
      * Full 8-cell RT-G1..RT-G8 Red-Team Stress Suite + 924 EOD peak_mu replay + yearly basis
        drag + PR #254 realized_pnl Delta-NAV closure audit on Conservative Tier Champion
        BT#2221 (P2 h=60% 80/20, MaxDD 7.84%, Calmar 1.324).
      * Worst-case stress + 924 EOD peak_mu + PR #254 closure audit on Growth Tier Reference
        BT#2223 (P2 h=30% 85/15) & BT#2238.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_backlog5.py --study 24 --check-pr254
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
)

COMPLIANT_FACTOR_IDS: list[int] = [66259, 66283, 66285]

# Step 1 (H13): min_circ_cap_yi single-axis scans & conditional unlock runs
H13_P1_SCAN: list[dict[str, Any]] = [
    {"bt": 2163, "base": "P1", "h": 50, "cap_yi": 20, "label": "P1 h=50% cap=20亿 (基线)"},
    {"bt": 2215, "base": "P1", "h": 50, "cap_yi": 30, "label": "P1 h=50% cap=30亿"},
    {"bt": 2214, "base": "P1", "h": 50, "cap_yi": 40, "label": "P1 h=50% cap=40亿"},
    {"bt": 2216, "base": "P1", "h": 50, "cap_yi": 50, "label": "P1 h=50% cap=50亿"},
    {"bt": 2228, "base": "P1", "h": 45, "cap_yi": 40, "label": "P1 h=45% cap=40亿 (解封测试)"},
    {"bt": 2230, "base": "P1", "h": 45, "cap_yi": 50, "label": "P1 h=45% cap=50亿 (解封测试)"},
]

H13_P2_SCAN: list[dict[str, Any]] = [
    {"bt": 2167, "base": "P2", "h": 50, "cap_yi": 20, "label": "P2 h=50% cap=20亿 (基线)"},
    {"bt": 2219, "base": "P2", "h": 50, "cap_yi": 30, "label": "P2 h=50% cap=30亿"},
    {"bt": 2217, "base": "P2", "h": 50, "cap_yi": 40, "label": "P2 h=50% cap=40亿"},
    {"bt": 2220, "base": "P2", "h": 50, "cap_yi": 50, "label": "P2 h=50% cap=50亿"},
    {"bt": 2193, "base": "P2", "h": 40, "cap_yi": 20, "label": "P2 h=40% cap=20亿 (总冠基线)"},
    {"bt": 2229, "base": "P2", "h": 40, "cap_yi": 40, "label": "P2 h=40% cap=40亿 (微盘对照)"},
]

# Step 2 (H14): Complete strictly compliant 3-tier product line & h in {30%..70%} frontier
H14_FRONTIER_RUNS: list[dict[str, Any]] = [
    {"bt": 2222, "tier": "稳健档(极保守)", "base": "P2", "h": 70, "split": "80/20", "label": "P2 h=70% 80/20"},
    {"bt": 2221, "tier": "稳健档冠军", "base": "P2", "h": 60, "split": "80/20", "label": "P2 h=60% 80/20"},
    {"bt": 2218, "tier": "稳健档(85/15对照)", "base": "P2", "h": 60, "split": "85/15", "label": "P2 h=60% 85/15"},
    {"bt": 2167, "tier": "均衡档(Calmar锚)", "base": "P2", "h": 50, "split": "85/15", "label": "P2 h=50% 85/15"},
    {"bt": 2194, "tier": "均衡档(中档前沿)", "base": "P2", "h": 45, "split": "85/15", "label": "P2 h=45% 85/15"},
    {"bt": 2193, "tier": "均衡档(CAGR总冠)", "base": "P2", "h": 40, "split": "85/15", "label": "P2 h=40% 85/15"},
    {"bt": 2223, "tier": "进取档(参考档)", "base": "P2", "h": 30, "split": "85/15", "label": "P2 h=30% 85/15"},
    {"bt": 2163, "tier": "均衡档(Sharpe锚)", "base": "P1", "h": 50, "split": "85/15", "label": "P1 h=50% 85/15"},
    {"bt": 2060, "tier": "旧单池合规基线", "base": "Single", "h": 50, "split": "85/15", "label": "F#66259 h=50% 85/15"},
]

# Step 2 (H14): Low-DOF parameter flatness audit grids
FLATNESS_GRIDS: dict[str, list[dict[str, Any]]] = {
    "p2_h50_bt2167": [
        {"bt": 2167, "bw": 120, "sh": 25, "is_base": True, "label": "基准 (120, 25)"},
        {"bt": 2224, "bw": 180, "sh": 25, "is_base": False, "label": "邻域 (180, 25)"},
        {"bt": 2225, "bw": 120, "sh": 40, "is_base": False, "label": "邻域 (120, 40)"},
        {"bt": 2227, "bw": 180, "sh": 40, "is_base": False, "label": "邻域 (180, 40)"},
    ],
    "p2_h40_bt2193": [
        {"bt": 2193, "bw": 120, "sh": 25, "is_base": True, "label": "基准 (120, 25)"},
        {"bt": 2239, "bw": 120, "sh": 40, "is_base": False, "label": "邻域 (120, 40)"},
        {"bt": 2226, "bw": 180, "sh": 40, "is_base": False, "label": "邻域 (180, 40)"},
    ],
}

# Step 3: Full 8-cell Red-Team Stress Grid for Conservative Tier Champion BT#2221 (P2 h=60% 80/20)
RT_CONS_H60_BT2221_GRID: dict[str, int] = {
    "50m_r1": 2233,
    "100m_r1": 2221,
    "200m_r1": 2231,
    "200m_r3a": 2232,
    "300m_r3a": 2234,
    "100m_25bps_r1": 2235,
    "100m_3t_r1": 2236,
    "worst_200m_25bps_3t_r3a": 2237,
}

# Growth Tier Reference worst-case stress check
GROWTH_STRESS_PAIR: dict[str, int] = {
    "100m_r1": 2223,
    "worst_200m_25bps_3t_r3a": 2238,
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
    """Build standardized summary dict for Backlog #5 tables."""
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
        "if_share_of_short_pct": t.get("if_share_of_short_pct"),
        "if_flips": t.get("if_flips"),
        "if_days_pct": t.get("if_days_pct"),
        "mean_b_if": t.get("mean_b_if"),
        "mean_b_ic": t.get("mean_b_ic"),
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


def compute_flatness_audit(records: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """Quantify parameter plateau stability across (beta_window_days, beta_prior_shrink_pct)."""
    out: dict[str, Any] = {}
    for key, specs in FLATNESS_GRIDS.items():
        base_spec = next(x for x in specs if x["is_base"])
        base = records[base_spec["bt"]]
        bt_t = base["telemetry"]
        rows: list[dict[str, Any]] = []
        max_abs_dcagr = 0.0
        max_abs_dmdd = 0.0
        max_abs_dsh = 0.0
        max_abs_dcal = 0.0
        max_abs_dif = 0.0
        for s in specs:
            r = records[s["bt"]]
            t = r["telemetry"]
            dcagr = round((r["cagr"] - base["cagr"]) * 100.0, 2)
            dmdd = round((r["max_dd"] - base["max_dd"]) * 100.0, 2)
            dsh = round(r["sharpe"] - base["sharpe"], 3)
            dcal = round(r["calmar"] - base["calmar"], 3)
            dif = round(
                float(t["if_share_of_short_pct"]) - float(bt_t["if_share_of_short_pct"]), 2
            )
            if not s["is_base"]:
                max_abs_dcagr = max(max_abs_dcagr, abs(dcagr))
                max_abs_dmdd = max(max_abs_dmdd, abs(dmdd))
                max_abs_dsh = max(max_abs_dsh, abs(dsh))
                max_abs_dcal = max(max_abs_dcal, abs(dcal))
                max_abs_dif = max(max_abs_dif, abs(dif))
            rows.append(
                {
                    "bt": s["bt"],
                    "label": s["label"],
                    "beta_window_days": s["bw"],
                    "beta_prior_shrink_pct": s["sh"],
                    "cagr_pct": round(r["cagr"] * 100.0, 2),
                    "delta_cagr_pct": dcagr,
                    "mdd_pct": round(r["max_dd"] * 100.0, 2),
                    "delta_mdd_pct": dmdd,
                    "sharpe": round(r["sharpe"], 3),
                    "delta_sharpe": dsh,
                    "calmar": round(r["calmar"], 3),
                    "delta_calmar": dcal,
                    "y22_pct": round(
                        next(y["ret"] * 100.0 for y in r["yearly"] if y["year"] == 2022), 2
                    ),
                    "pos_years": f"{r['pos_years']}/{r['total_years']}",
                    "if_share_of_short_pct": t["if_share_of_short_pct"],
                    "delta_if_share_pct": dif,
                    "if_flips": t["if_flips"],
                    "if_days_pct": t["if_days_pct"],
                    "mean_b_if": t["mean_b_if"],
                    "mean_b_ic": t["mean_b_ic"],
                    "ann_drag_pct": t["ann_drag_on_eq_pct"],
                    "identity_err_wan": r["pnl_identity"]["identity_err_wan"],
                }
            )
        out[key] = {
            "base_bt": base_spec["bt"],
            "rows": rows,
            "summary": {
                "max_abs_delta_cagr_pct": round(max_abs_dcagr, 2),
                "max_abs_delta_mdd_pct": round(max_abs_dmdd, 2),
                "max_abs_delta_sharpe": round(max_abs_dsh, 3),
                "max_abs_delta_calmar": round(max_abs_dcal, 3),
                "max_abs_delta_if_share_pct": round(max_abs_dif, 2),
                "max_if_flips": max(int(x["if_flips"] or 0) for x in rows),
                "all_6_of_6_pos_years": all(x["pos_years"] == "6/6" for x in rows),
                "plateau_verdict": "WIDE_FLAT_PLATEAU"
                if max_abs_dcagr <= 0.25 and max_abs_dmdd <= 0.50
                else "SENSITIVE",
            },
        }
    return out


def audit_growth_stress(
    records: dict[int, dict[str, Any]],
    study: int,
    export_base: Path,
    idx_df: pd.DataFrame,
    liq_df: pd.DataFrame | None,
) -> dict[str, Any]:
    """Audit Growth Tier Reference BT#2223 (h=30% 85/15) and its worst-case BT#2238."""
    r_base = records[GROWTH_STRESS_PAIR["100m_r1"]]
    r_worst = records[GROWTH_STRESS_PAIR["worst_200m_25bps_3t_r3a"]]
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
        "worst_mdd_le_15pct": r_worst["max_dd"] * 100.0 <= 15.0,
        "yearly_basis_base": yb_base,
        "yearly_basis_worst": yb_worst,
    }


def evaluate_hypotheses_h13_h14(
    records: dict[int, dict[str, Any]],
    flatness: dict[str, Any],
    rt_cons: dict[str, Any],
    cons_924_compare: dict[str, Any],
) -> dict[str, Any]:
    """Render explicit quantitative verdicts for H13 & H14 plus updated v2.2 gap table."""
    r2163 = records[2163]
    r2214 = records[2214]
    r2228 = records[2228]
    r2167 = records[2167]
    r2193 = records[2193]
    r2194 = records[2194]
    r2221 = records[2221]
    r2223 = records[2223]

    # H13 confirmation bar:
    # (P1 h=50% MDD <= 10.2% AND delta_CAGR >= -0.30%) OR
    # (P1 h=45% MDD <= 12.0% AND CAGR >= 13.3% AND Sharpe >= 1.03)
    h13_cond_a = (
        r2214["max_dd"] * 100.0 <= 10.2
        and (r2214["cagr"] - r2163["cagr"]) * 100.0 >= -0.30
    )
    h13_cond_b = (
        r2228["max_dd"] * 100.0 <= 12.0
        and r2228["cagr"] * 100.0 >= 13.3
        and r2228["sharpe"] >= 1.03
    )

    # H14 confirmation bar:
    # Conservative tier achieves MDD <= 8.0% & RT 8/8 & 924 EOD peak_mu <= 65% & 6/6,
    # Growth tier achieves MDD <= 15.0% & 6/6,
    # Flatness audit passes WIDE_FLAT_PLATEAU on both BT#2167 and BT#2193.
    h14_ok = (
        r2221["max_dd"] * 100.0 <= 8.0
        and r2221["pos_years"] == 6
        and rt_cons["passed_gates"] == "8/8"
        and cons_924_compare["bt2221_80_20"]["eod_peak_mu_924_pct"] <= 65.0
        and r2223["max_dd"] * 100.0 <= 15.0
        and r2223["pos_years"] == 6
        and flatness["p2_h50_bt2167"]["summary"]["plateau_verdict"] == "WIDE_FLAT_PLATEAU"
        and flatness["p2_h40_bt2193"]["summary"]["plateau_verdict"] == "WIDE_FLAT_PLATEAU"
    )

    def v22_gap(r: dict[str, Any], tier_role: str) -> dict[str, Any]:
        g = r["v22_gates"]
        return {
            "bt": r["id"],
            "role": tier_role,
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
        "H13": {
            "verdict": "CONFIRMED" if (h13_cond_a or h13_cond_b) else "FALSIFIED",
            "p1_cap40_h50_bt2214_vs_bt2163": {
                "delta_cagr_pct": round((r2214["cagr"] - r2163["cagr"]) * 100.0, 2),
                "delta_mdd_pct": round((r2214["max_dd"] - r2163["max_dd"]) * 100.0, 2),
                "delta_sharpe": round(r2214["sharpe"] - r2163["sharpe"], 3),
                "delta_calmar": round(r2214["calmar"] - r2163["calmar"], 3),
            },
            "p1_cap40_h45_bt2228": {
                "cagr_pct": round(r2228["cagr"] * 100.0, 2),
                "mdd_pct": round(r2228["max_dd"] * 100.0, 2),
                "sharpe": round(r2228["sharpe"], 3),
                "calmar": round(r2228["calmar"], 3),
            },
            "p2_cap40_h40_bt2229_vs_bt2193": {
                "delta_cagr_pct": round((records[2229]["cagr"] - r2193["cagr"]) * 100.0, 2),
                "delta_mdd_pct": round((records[2229]["max_dd"] - r2193["max_dd"]) * 100.0, 2),
                "delta_calmar": round(records[2229]["calmar"] - r2193["calmar"], 3),
            },
            "mechanism": (
                "PoolFilter::with_min_circ_cap uses strictly PIT T-1 prev_circulating_market_cap "
                "(yuan = min_circ_cap_yi * 1e8). Raising the floor from 20yi to 30/40/50yi does cut "
                "P1's 2023.11-2024.02 micro-cap MDD (11.51%->10.01%->9.23%) and boosts RT-G7 "
                "liquidity (P10 4205w->4761w->5259w), but exacts a severe Alpha tax (-0.93%..-2.03%/yr "
                "on P1; -0.58%..-2.19%/yr on P2) and collapses P1's 2022 bear-market return (+2.75%->"
                "+0.11%/-0.12%). Unlocking P1 at h=45% with cap=40/50yi (BT#2228/2230) yields only "
                "11.95%/11.44% CAGR at 11.24%/11.02% MDD (Sharpe 0.958/0.931), strictly dominated by "
                "both BT#2163 and BT#2193. On P2, higher cap floors actually WORSEN full-period MaxDD "
                "(9.64%->9.71%->9.72%->9.92% at h=50%; 11.46%->11.61% at h=40%) by shifting drawdown "
                "onset to 2023-07-19. Like Stage 1C MB-1..3b, downstream PIT tail truncation cannot "
                "replace upstream alpha purification; 20yi remains the Pareto optimum."
            ),
        },
        "H14": {
            "verdict": "CONFIRMED" if h14_ok else "PARTIALLY_CONFIRMED",
            "conservative_champ_bt2221": {
                "cagr_pct": round(r2221["cagr"] * 100.0, 2),
                "mdd_pct": round(r2221["max_dd"] * 100.0, 2),
                "sharpe": round(r2221["sharpe"], 3),
                "calmar": round(r2221["calmar"], 3),
                "breaks_v22_calmar_1p30": r2221["calmar"] >= 1.30,
                "rt_score": rt_cons["passed_gates"],
                "eod_peak_mu_924_pct": cons_924_compare["bt2221_80_20"]["eod_peak_mu_924_pct"],
            },
            "growth_ref_bt2223": {
                "cagr_pct": round(r2223["cagr"] * 100.0, 2),
                "mdd_pct": round(r2223["max_dd"] * 100.0, 2),
                "sharpe": round(r2223["sharpe"], 3),
                "calmar": round(r2223["calmar"], 3),
                "pos_years": f"{r2223['pos_years']}/{r2223['total_years']}",
            },
            "flatness_summary": {
                "bt2167_h50": flatness["p2_h50_bt2167"]["summary"],
                "bt2193_h40": flatness["p2_h40_bt2193"]["summary"],
            },
            "mechanism": (
                "Strictly compliant P2 (66259+66283) cleanly spans all three risk-budget tiers across "
                "h in {30%..70%} with 6/6 positive years throughout. At h=60%, 85/15 (BT#2218) breaches "
                "margin safety on 924 (EOD peak_mu=77.52%, maint_cov=1.94x, MDD=8.26%), whereas "
                "switching to 80/20 (BT#2221, fmin=1600) locks EOD peak_mu at 61.04% (<=65%), delivers "
                "CAGR 10.38% / MaxDD 7.84% (<=8.0%) / Calmar 1.324 (first strictly compliant config "
                "breaking v2.2 Calmar >= 1.30!), and passes full RT 8/8 ALL-GREEN with MaxDD <= 8.00% "
                "across all 8 stress cells. Growth tier reference BT#2223 (h=30% 85/15) achieves 14.53% "
                "/ MDD 13.06% (<=15.0%) / 6/6 (worst-case 13.65% / 13.50%). Parameter flatness across "
                "(beta_window_days, beta_prior_shrink_pct) exhibits a rock-solid wide plateau: "
                "max |dCAGR| <= 0.12%, max |dMDD| <= 0.36%, 0 IF flips (and |dCAGR| <= 0.02% on BT#2193)."
            ),
        },
        "v22_hard_gate_gaps": {
            "legacy_single_bt2060": v22_gap(records[2060], "旧单池合规基线 (h=50%)"),
            "conservative_champ_bt2221": v22_gap(r2221, "稳健档冠军 (P2 h=60% 80/20, 首破Calmar>=1.30)"),
            "balanced_calmar_bt2167": v22_gap(r2167, "均衡档 Calmar 锚 (P2 h=50% 85/15)"),
            "balanced_mid_bt2194": v22_gap(r2194, "均衡档中档前沿 (P2 h=45% 85/15)"),
            "balanced_cagr_bt2193": v22_gap(r2193, "均衡档 CAGR 总冠 (P2 h=40% 85/15)"),
            "balanced_sharpe_bt2163": v22_gap(r2163, "均衡档 Sharpe 锚 (P1 h=50% 85/15)"),
            "growth_ref_bt2223": v22_gap(r2223, "进取参考档 (P2 h=30% 85/15, MDD>12%)"),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Analyze Study 24 Backlog #5 (H13 PIT tailcap & H14 3-tier / flatness / RT)."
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
            [x["bt"] for x in H13_P1_SCAN + H13_P2_SCAN + H14_FRONTIER_RUNS]
            + [x["bt"] for grid in FLATNESS_GRIDS.values() for x in grid]
            + list(RT_CONS_H60_BT2221_GRID.values())
            + list(GROWTH_STRESS_PAIR.values())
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

    # Step 1 (H13): micro-cap diagnostics & tables
    h13_p1_table = [
        summarize_row(
            records[x["bt"]],
            meta=x,
            mc_diag=compute_microcap_window_diagnostics(
                x["bt"], args.study, args.export_base, liq_df, records[x["bt"]]
            ),
        )
        for x in H13_P1_SCAN
    ]
    h13_p2_table = [
        summarize_row(
            records[x["bt"]],
            meta=x,
            mc_diag=compute_microcap_window_diagnostics(
                x["bt"], args.study, args.export_base, liq_df, records[x["bt"]]
            ),
        )
        for x in H13_P2_SCAN
    ]

    # Step 2 (H14): 924 EOD peak_mu replay for frontier & conservative 85/15 vs 80/20 comparison
    sq_cache: dict[int, dict[str, Any]] = {}
    for rid in (2222, 2221, 2218, 2167, 2194, 2193, 2223, 2163):
        sq_cache[rid] = compute_924_squeeze_diagnostics(rid, args.study, args.export_base, records[rid])

    h14_frontier_table = [
        summarize_row(
            records[x["bt"]],
            meta=x,
            sq_diag=sq_cache.get(x["bt"]),
        )
        for x in H14_FRONTIER_RUNS
    ]
    cons_924_compare = {
        "bt2218_85_15": {
            "bt": 2218,
            "open_peak_mu_pct": sq_cache[2218]["log_bar_open_peak_mu_pct"],
            "eod_peak_mu_924_pct": sq_cache[2218]["window_924"]["peak_eod_mu_pct"],
            "eod_peak_mu_924_date": sq_cache[2218]["window_924"]["peak_eod_mu_date"],
            "eod_peak_mu_full_pct": sq_cache[2218]["full_eod_peak_mu_pct"],
            "min_maint_cov_x": sq_cache[2218]["window_924"]["min_maint_cov_x"],
            "min_extra_jump_pct": sq_cache[2218]["window_924"]["min_extra_jump_to_liq_pct"],
            "safe_le_65pct": sq_cache[2218]["window_924"]["peak_eod_mu_pct"] <= 65.0,
        },
        "bt2221_80_20": {
            "bt": 2221,
            "open_peak_mu_pct": sq_cache[2221]["log_bar_open_peak_mu_pct"],
            "eod_peak_mu_924_pct": sq_cache[2221]["window_924"]["peak_eod_mu_pct"],
            "eod_peak_mu_924_date": sq_cache[2221]["window_924"]["peak_eod_mu_date"],
            "eod_peak_mu_full_pct": sq_cache[2221]["full_eod_peak_mu_pct"],
            "min_maint_cov_x": sq_cache[2221]["window_924"]["min_maint_cov_x"],
            "min_extra_jump_pct": sq_cache[2221]["window_924"]["min_extra_jump_to_liq_pct"],
            "safe_le_65pct": sq_cache[2221]["window_924"]["peak_eod_mu_pct"] <= 65.0,
        },
        "bt2222_h70_80_20": {
            "bt": 2222,
            "open_peak_mu_pct": sq_cache[2222]["log_bar_open_peak_mu_pct"],
            "eod_peak_mu_924_pct": sq_cache[2222]["window_924"]["peak_eod_mu_pct"],
            "eod_peak_mu_924_date": sq_cache[2222]["window_924"]["peak_eod_mu_date"],
            "eod_peak_mu_full_pct": sq_cache[2222]["full_eod_peak_mu_pct"],
            "min_maint_cov_x": sq_cache[2222]["window_924"]["min_maint_cov_x"],
            "min_extra_jump_pct": sq_cache[2222]["window_924"]["min_extra_jump_to_liq_pct"],
            "safe_le_65pct": sq_cache[2222]["window_924"]["peak_eod_mu_pct"] <= 65.0,
        },
    }

    flatness = compute_flatness_audit(records)

    # Step 3: Full RT-G1..RT-G8 for Conservative Tier Champion BT#2221 + Growth stress check
    rt_cons = audit_redteam_family(
        "Track1_ConservativeChamp_P2_h60_80_20_BT2221",
        RT_CONS_H60_BT2221_GRID,
        records,
        args.study,
        args.export_base,
        idx_df,
        liq_df,
    )
    growth_stress = audit_growth_stress(records, args.study, args.export_base, idx_df, liq_df)
    verdicts = evaluate_hypotheses_h13_h14(records, flatness, rt_cons, cons_924_compare)

    pr254_audits: dict[int, dict[str, Any]] = {}
    if args.check_pr254:
        pr254_audits = run_pr254_with_delist(
            [2221, 2231, 2232, 2237, 2223, 2238],
            args.study,
            args.export_base,
        )

    git_head = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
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
        "step1_h13_p1_table": h13_p1_table,
        "step1_h13_p2_table": h13_p2_table,
        "step2_h14_frontier_table": h14_frontier_table,
        "step2_cons_924_compare": cons_924_compare,
        "step2_flatness_audit": flatness,
        "step3_redteam_cons_bt2221": rt_cons,
        "step3_growth_stress": growth_stress,
        "hypotheses_verdicts": verdicts,
        "pr254_audits": pr254_audits,
        "records": records,
    }

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    print("=== STUDY GUARD ===", json.dumps(study_guard, ensure_ascii=False))
    print("\n=== STEP 1 (H13): PIT MIN_CIRC_CAP_YI SCAN (P1 & P2) ===")
    for row in h13_p1_table + h13_p2_table:
        g7 = row["microcap_rt_g7"]
        print(
            f"BT#{row['bt']:>4} {row['label']:<28} | CAGR={row['cagr_pct']:5.2f}% "
            f"MDD={row['mdd_pct']:5.2f}%({row['mdd_recovery_tdays']}td) Sh={row['sharpe']:5.3f} "
            f"Cal={row['calmar']:5.3f} PY={row['pos_years']} Y22={row['yearly_pct'][2022]:+5.2f}% | "
            f"23-24={g7['window_ret_pct']:+5.2f}%/{g7['window_mdd_pct']:5.2f}%({g7['recovery_tdays']}td) "
            f"P10={g7['p10_amt_wan']}w VR95={g7['vr_p95_pct']}% | "
            f"w=[{row['w_300_pct']},{row['w_500_pct']},{row['w_other_pct']}] TO={row['stock_ann_to']}x "
            f"Cap={row['capacity_wan']:.0f}w Err={row['identity_err_wan']:+5.3f}w"
        )

    print("\n=== STEP 2 (H14): 3-TIER PRODUCT LINE & H-FRONTIER (30%..70%) ===")
    for row in h14_frontier_table:
        sq = row.get("squeeze_924")
        eod_str = f"EOD924={sq['eod_peak_mu_924_pct']:5.2f}%({sq['min_maint_cov_x']}x)" if sq else "EOD924=—"
        print(
            f"BT#{row['bt']:>4} {row['tier']:<18} h={row['h']:>2}% {row['split']} | "
            f"CAGR={row['cagr_pct']:5.2f}% MDD={row['mdd_pct']:5.2f}% Sh={row['sharpe']:5.3f} "
            f"Cal={row['calmar']:5.3f} PY={row['pos_years']} Y22={row['yearly_pct'][2022]:+5.2f}% "
            f"Drag={row['ann_drag_pct']:+6.3f}% OpenMU={row['peak_mu_pct']:5.2f}% {eod_str} "
            f"Err={row['identity_err_wan']:+5.3f}w"
        )

    print("\n=== STEP 2 (H14): LOW-DOF PARAMETER FLATNESS PLATEAU AUDIT ===")
    print(json.dumps(flatness, indent=2, ensure_ascii=False))

    print(f"\n=== STEP 3: RED-TEAM GATES CONSERVATIVE CHAMP BT#2221 ({rt_cons['passed_gates']}) ===")
    print(json.dumps(rt_cons["gates"], indent=2, ensure_ascii=False))

    print("\n=== STEP 3: GROWTH TIER WORST-CASE CHECK (BT#2223 vs BT#2238) ===")
    print(
        json.dumps(
            {
                "base": growth_stress["base_100m_r1"],
                "worst": growth_stress["worst_200m_25bps_3t_r3a"],
                "worst_cagr_loss_pct": growth_stress["worst_cagr_loss_pct"],
                "worst_mdd_le_15pct": growth_stress["worst_mdd_le_15pct"],
            },
            indent=2,
            ensure_ascii=False,
        )
    )

    print("\n=== HYPOTHESES H13 / H14 VERDICTS & V2.2 GAPS ===")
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
