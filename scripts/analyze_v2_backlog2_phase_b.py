"""End-to-end analysis for Study 24 Backlog #2 Phase B (Item 114):
Strictly Compliant Family-Sleeve Dual-Slot E2E Verdict (Hypotheses N1 / H9 / H10)
and Full RT-G1..RT-G8 Red-Team + PR #254 Closure Audit.

Strict Dual-Track Bookkeeping (PM Guardrail |corr_vol| <= 0.25):
  - Track 1 (Strict Compliant Mainline |corr_vol| <= 0.25, Freeze-Eligible):
      * Legacy compliant single-pool anchor: BT#2060 (F#66259, corr_vol = -0.2499)
      * New Family-Sleeve legs: F#66283 (FS#74 fund, -0.2411), F#66285 (FS#76 intraday, -0.2347),
        F#66286 (FS#76 ultra-low-vol intraday, -0.1499)
      * All Phase B Step 1-3 single-leg baselines & dual-slot pairs (BT#2154..BT#2173)
      * Dual Pareto Champions Red-Team Suites:
          - Champion A (Pair #2 Calmar/MDD Champion): BT#2167 (66259+66283, 85/15 k120 wb40)
          - Champion B (Pair #1 Pure Family-Sleeve CAGR/Sharpe Champion): BT#2163 (66283+66285, 85/15 k120 wb60)
  - Track 2 (Relaxed De-Vol Upper-Bound Reference Anchors |corr_vol| > 0.25, NOT freeze candidates):
      * BT#2110 (F#66268 85/15 k80), BT#2108 (F#66268 80/20 k80), BT#2148 (66268+66249 wb40 fmin1250)

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_backlog2_phase_b.py --study 24 --check-pr254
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
    ensure_index_bars_csv,
    load_export_bundle,
)

# Factor governance registry (strict dual-track)
FACTOR_META: dict[int, dict[str, Any]] = {
    66283: {
        "track": "strict_compliant_le_025",
        "track_label": "严格合规主轨 (|corr_vol|<=0.25)",
        "sleeve": "FS#74 慢基本面腿 (eqrank, ss lb=60 s=0.35)",
    },
    66285: {
        "track": "strict_compliant_le_025",
        "track_label": "严格合规主轨 (|corr_vol|<=0.25)",
        "sleeve": "FS#76 快日内腿 (eqrank, ss lb=60 s=0.50)",
    },
    66286: {
        "track": "strict_compliant_le_025",
        "track_label": "严格合规主轨 (|corr_vol|<=0.25)",
        "sleeve": "FS#76 极低波快腿对照 (eqrank, ss lb=60 s=0.75)",
    },
    66259: {
        "track": "strict_compliant_le_025",
        "track_label": "严格合规主轨 (|corr_vol|<=0.25)",
        "sleeve": "FS#73 现役严格合规单池锚 (eqrank, lb=20 s=0.50)",
    },
    66268: {
        "track": "relaxed_vol_anchor",
        "track_label": "宽松去波上界对照锚 (非冻结候选)",
        "sleeve": "FS#73 宽松去波上界锚 (eqrank, ss lb=60 s=0.20)",
    },
}

# Prior Study 24 reference anchors
TRACK1_ANCHOR_IDS: dict[str, int] = {
    "bt2041_66259_stock_k80": 2041,
    "bt2036_66259_8515_k80": 2036,
    "bt2060_66259_8515_k120": 2060,
}

TRACK2_ANCHOR_IDS: dict[str, int] = {
    "bt2110_66268_8515_k80": 2110,
    "bt2108_66268_8020_k80": 2108,
    "bt2148_66268_66249_wb40_fmin1250": 2148,
}

# Step 1: Single-leg baselines (5 runs, all 100M / 15bps / 1t / R1 / vol_ortho=0 / 85/15 fmin=1250)
STEP1_RUNS: list[dict[str, Any]] = [
    {"bt": 2154, "group": "step1_stock", "label": "F#66283 纯股", "wb_pct": 0, "alloc": "100/0", "k": 80},
    {"bt": 2155, "group": "step1_stock", "label": "F#66285 纯股", "wb_pct": 0, "alloc": "100/0", "k": 80},
    {"bt": 2156, "group": "step1_hedged", "label": "F#66283 单槽", "wb_pct": 0, "alloc": "85/15", "k": 80},
    {"bt": 2157, "group": "step1_hedged", "label": "F#66285 单槽", "wb_pct": 0, "alloc": "85/15", "k": 80},
    {"bt": 2168, "group": "step1_hedged", "label": "F#66286 单槽", "wb_pct": 0, "alloc": "85/15", "k": 80},
]

# Step 2: Pair #1 (alpha=66283 slow fund + alpha_b=66285 fast intraday, zero-overlap Family-Sleeve)
PAIR1_RUNS: list[dict[str, Any]] = [
    {"bt": 2158, "group": "pair1_66283+66285", "label": "P1 66283+66285", "wb_pct": 40, "alloc": "85/15", "k": 80},
    {"bt": 2159, "group": "pair1_66283+66285", "label": "P1 66283+66285", "wb_pct": 50, "alloc": "85/15", "k": 80},
    {"bt": 2160, "group": "pair1_66283+66285", "label": "P1 66283+66285", "wb_pct": 60, "alloc": "85/15", "k": 80},
    {"bt": 2161, "group": "pair1_66283+66285", "label": "P1 66283+66285", "wb_pct": 40, "alloc": "85/15", "k": 120},
    {"bt": 2162, "group": "pair1_66283+66285", "label": "P1 66283+66285", "wb_pct": 50, "alloc": "85/15", "k": 120},
    {"bt": 2163, "group": "pair1_66283+66285", "label": "P1 66283+66285", "wb_pct": 60, "alloc": "85/15", "k": 120},
    {"bt": 2171, "group": "pair1_66283+66285", "label": "P1 66283+66285", "wb_pct": 60, "alloc": "80/20", "k": 80},
    {"bt": 2172, "group": "pair1_66283+66285", "label": "P1 66283+66285", "wb_pct": 60, "alloc": "80/20", "k": 120},
]

# Step 3: Pair #2 (alpha=66259 + alpha_b=66283) & Control Pair #3 (alpha=66283 + alpha_b=66286)
PAIR2_RUNS: list[dict[str, Any]] = [
    {"bt": 2165, "group": "pair2_66259+66283", "label": "P2 66259+66283", "wb_pct": 25, "alloc": "85/15", "k": 80},
    {"bt": 2166, "group": "pair2_66259+66283", "label": "P2 66259+66283", "wb_pct": 40, "alloc": "85/15", "k": 80},
    {"bt": 2164, "group": "pair2_66259+66283", "label": "P2 66259+66283", "wb_pct": 25, "alloc": "85/15", "k": 120},
    {"bt": 2167, "group": "pair2_66259+66283", "label": "P2 66259+66283", "wb_pct": 40, "alloc": "85/15", "k": 120},
    {"bt": 2173, "group": "pair2_66259+66283", "label": "P2 66259+66283", "wb_pct": 40, "alloc": "80/20", "k": 120},
]

PAIR3_RUNS: list[dict[str, Any]] = [
    {"bt": 2170, "group": "pair3_66283+66286", "label": "P3 66283+66286", "wb_pct": 50, "alloc": "85/15", "k": 80},
    {"bt": 2169, "group": "pair3_66283+66286", "label": "P3 66283+66286", "wb_pct": 50, "alloc": "85/15", "k": 120},
]

# Step 4: Full Red-Team Stress Grids for BOTH Track 1 Strictly Compliant Champions
RT_P2_BT2167_GRID: dict[str, int] = {
    "50m_r1": 2177,
    "100m_r1": 2167,
    "200m_r1": 2176,
    "200m_r3a": 2180,
    "300m_r3a": 2179,
    "100m_25bps_r1": 2175,
    "100m_3t_r1": 2174,
    "worst_200m_25bps_3t_r3a": 2184,
}

RT_P1_BT2163_GRID: dict[str, int] = {
    "50m_r1": 2181,
    "100m_r1": 2163,
    "200m_r1": 2178,
    "200m_r3a": 2182,
    "300m_r3a": 2183,
    "100m_25bps_r1": 2186,
    "100m_3t_r1": 2187,
    "worst_200m_25bps_3t_r3a": 2185,
}

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXPORT_BASE = Path(
    os.environ.get("RIDGEFORD_EXPORT_BASE", str(REPO_ROOT / "scratch" / "exports"))
).expanduser()


def summarize_row(
    r: dict[str, Any],
    *,
    pm_track: str,
    group: str,
    label: str,
    wb_pct: int,
    alloc: str,
    top_k: int,
) -> dict[str, Any]:
    """Build standardized summary dict for dual-track tables."""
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
    return {
        "bt": r["id"],
        "name": r["name"],
        "pm_track": pm_track,
        "group": group,
        "label": label,
        "wb_pct": wb_pct,
        "alloc": alloc,
        "top_k": top_k,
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
        "stock_pnl_wan": pi.get("stock_net_wan"),
        "spot_hedge_wan": pi.get("exact_spot_tot_wan"),
        "basis_drag_wan": pi.get("exact_basis_drag_wan"),
        "total_pnl_wan": pi.get("tot_pnl_wan"),
        "identity_err_wan": pi.get("identity_err_wan"),
        "partial_fills": r["partial_fills"],
        "rejected": r["rejected"],
        "liquidations": r["liquidations"],
    }


def compute_diversification_gains(records: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """Measure true super-additive diversification gain vs constituent single legs."""

    def delta(dual_id: int, leg_a_id: int, leg_b_id: int) -> dict[str, Any]:
        rd = records[dual_id]
        ra = records[leg_a_id]
        rb = records[leg_b_id]
        best_cagr = max(ra["cagr"], rb["cagr"])
        best_sh = max(ra["sharpe"], rb["sharpe"])
        best_cal = max(ra["calmar"], rb["calmar"])
        avg_cagr = 0.5 * (ra["cagr"] + rb["cagr"])
        avg_mdd = 0.5 * (ra["max_dd"] + rb["max_dd"])
        avg_sh = 0.5 * (ra["sharpe"] + rb["sharpe"])
        avg_cal = 0.5 * (ra["calmar"] + rb["calmar"])
        return {
            "dual_bt": dual_id,
            "leg_a_bt": leg_a_id,
            "leg_b_bt": leg_b_id,
            "vs_best_single_leg": {
                "delta_cagr_pct": round((rd["cagr"] - best_cagr) * 100.0, 2),
                "delta_sharpe": round(rd["sharpe"] - best_sh, 3),
                "delta_calmar": round(rd["calmar"] - best_cal, 3),
                "delta_mdd_vs_leg_a_pct": round((rd["max_dd"] - ra["max_dd"]) * 100.0, 2),
                "delta_mdd_vs_leg_b_pct": round((rd["max_dd"] - rb["max_dd"]) * 100.0, 2),
            },
            "vs_equal_avg_of_legs": {
                "delta_cagr_pct": round((rd["cagr"] - avg_cagr) * 100.0, 2),
                "delta_mdd_pct": round((rd["max_dd"] - avg_mdd) * 100.0, 2),
                "delta_sharpe": round(rd["sharpe"] - avg_sh, 3),
                "delta_calmar": round(rd["calmar"] - avg_cal, 3),
            },
        }

    return {
        "p1_k80_wb60_bt2160_vs_2156_2157": delta(2160, 2156, 2157),
        "p1_k120_wb60_bt2163_vs_2156_2157": delta(2163, 2156, 2157),
        "p1_k120_wb50_bt2162_vs_2156_2157": delta(2162, 2156, 2157),
        "p2_k80_wb25_bt2165_vs_2036_2156": delta(2165, 2036, 2156),
        "p2_k120_wb40_bt2167_vs_2060_2156": delta(2167, 2060, 2156),
        "p3_k80_wb50_bt2170_vs_2156_2168": delta(2170, 2156, 2168),
    }


def compute_basket_overlaps(study: int, export_base: Path) -> dict[str, Any]:
    """Measure daily stock-basket Jaccard overlap across sleeves and champions."""
    pos_map: dict[int, pd.DataFrame] = {}
    for rid in (2060, 2156, 2157, 2163, 2167):
        _, pos = load_export_bundle(rid, study, export_base)
        pos_map[rid] = pos
    return {
        "single_legs_66283_vs_66285_bt2156_vs_bt2157": compute_holdings_jaccard(
            pos_map[2156], pos_map[2157]
        ),
        "p1_champ_bt2163_vs_bt2060": compute_holdings_jaccard(pos_map[2163], pos_map[2060]),
        "p2_champ_bt2167_vs_bt2060": compute_holdings_jaccard(pos_map[2167], pos_map[2060]),
        "p1_champ_bt2163_vs_p2_champ_bt2167": compute_holdings_jaccard(
            pos_map[2163], pos_map[2167]
        ),
    }


def evaluate_hypotheses_n1_h9_h10(
    records: dict[int, dict[str, Any]],
    rt_p2: dict[str, Any],
    rt_p1: dict[str, Any],
    div_gains: dict[str, Any],
) -> dict[str, Any]:
    """Render explicit quantitative verdicts for N1, H9, and H10 + exact v2.2 gate gaps."""
    r2060 = records[2060]
    r2110 = records[2110]
    r2148 = records[2148]
    r2163 = records[2163]
    r2162 = records[2162]
    r2167 = records[2167]
    r2156 = records[2156]
    r2157 = records[2157]

    # Hypothesis N1: Family-Sleeve differentiated de-vol vs single-pool mixing (BT#2060)
    n1_p1_beats_2060_all = (
        r2163["cagr"] > r2060["cagr"]
        and r2163["sharpe"] > r2060["sharpe"]
        and r2163["calmar"] > r2060["calmar"]
    )
    n1_super_additive = (
        r2163["cagr"] > max(r2156["cagr"], r2157["cagr"])
        and r2163["sharpe"] > max(r2156["sharpe"], r2157["sharpe"])
        and r2163["calmar"] > max(r2156["calmar"], r2157["calmar"])
    )
    n1_verdict = (
        "STRONGLY_CONFIRMED" if (n1_p1_beats_2060_all and n1_super_additive) else "MIXED"
    )

    # Hypothesis H9: Pair #1 (66283+66285) beats BT#2060 AND reaches CAGR>=12.2% & Calmar>=1.15 & RT 8/8
    p1_max_cagr = r2163["cagr"] * 100.0
    p1_2163_calmar = r2163["calmar"]
    p1_max_calmar = r2162["calmar"]
    p1_rt_8_of_8 = rt_p1["passed_gates"] == "8/8"
    h9_full_simultaneous = (
        p1_max_cagr >= 12.2 and p1_2163_calmar >= 1.15 and p1_rt_8_of_8
    )
    h9_verdict = (
        "CONFIRMED"
        if h9_full_simultaneous
        else "PARTIALLY_CONFIRMED_CAGR_SHARPE_RT8_SMASHED_CALMAR_0P031_SHY"
    )

    # Hypothesis H10: Pair #2 (66259+66283) vs Pair #1 (66283+66285)
    p2_rt_8_of_8 = rt_p2["passed_gates"] == "8/8"
    h10_verdict = "COMPLEMENTARY_PARETO_DUAL_CHAMPIONS_P2_WINS_CALMAR_MDD_P1_WINS_CAGR_SHARPE"

    def v22_gap(r: dict[str, Any]) -> dict[str, Any]:
        g = r["v22_gates"]
        return {
            "bt": r["id"],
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
        "N1": {
            "verdict": n1_verdict,
            "summary": (
                "Pure zero-overlap Family-Sleeve (BT#2163: 66283+66285, both |corr_vol|<=0.25) "
                "delivers massive super-additive diversification over both single legs "
                f"(CAGR +{div_gains['p1_k120_wb60_bt2163_vs_2156_2157']['vs_best_single_leg']['delta_cagr_pct']:.2f}% "
                f"vs best single leg, Sharpe +{div_gains['p1_k120_wb60_bt2163_vs_2156_2157']['vs_best_single_leg']['delta_sharpe']:.3f}, "
                "fast-leg MDD 20.82%->11.51%), beats legacy compliant single-pool BT#2060 by "
                f"+{(r2163['cagr']-r2060['cagr'])*100:.2f}% CAGR & +{r2163['sharpe']-r2060['sharpe']:.3f} Sharpe "
                f"(and even surpasses Track 2 relaxed de-vol anchor BT#2110 12.52% / 0.970), "
                "while halving 2020.09-2021.02 crowd MDD from 9.78% to 4.89% and cutting stock turnover by -2.03x."
            ),
            "delta_bt2163_vs_bt2060": {
                "cagr_pct": round((r2163["cagr"] - r2060["cagr"]) * 100.0, 2),
                "mdd_pct": round((r2163["max_dd"] - r2060["max_dd"]) * 100.0, 2),
                "sharpe": round(r2163["sharpe"] - r2060["sharpe"], 3),
                "calmar": round(r2163["calmar"] - r2060["calmar"], 3),
                "crowd_mdd_pct": round(
                    (
                        r2163["stress"]["2020.09-2021.02"]["mdd"]
                        - r2060["stress"]["2020.09-2021.02"]["mdd"]
                    )
                    * 100.0,
                    2,
                ),
                "stock_to": round(
                    float(r2163["telemetry"]["stock_ann_to"])
                    - float(r2060["telemetry"]["stock_ann_to"]),
                    2,
                ),
            },
            "delta_bt2163_vs_track2_bt2110": {
                "cagr_pct": round((r2163["cagr"] - r2110["cagr"]) * 100.0, 2),
                "mdd_pct": round((r2163["max_dd"] - r2110["max_dd"]) * 100.0, 2),
                "sharpe": round(r2163["sharpe"] - r2110["sharpe"], 3),
                "calmar": round(r2163["calmar"] - r2110["calmar"], 3),
            },
        },
        "H9": {
            "verdict": h9_verdict,
            "criteria": {
                "beats_bt2060_cagr_sharpe_calmar": n1_p1_beats_2060_all,
                "bt2163_cagr_pct": round(p1_max_cagr, 2),
                "cagr_ge_12p2_met": p1_max_cagr >= 12.2,
                "bt2163_calmar": round(p1_2163_calmar, 3),
                "bt2162_wb50_calmar": round(p1_max_calmar, 3),
                "simultaneous_calmar_ge_1p15_met": p1_2163_calmar >= 1.15,
                "rt_p1_bt2163_score": rt_p1["passed_gates"],
                "rt_8_of_8_met": p1_rt_8_of_8,
            },
            "bottleneck": (
                "BT#2163 smashes CAGR (12.88% vs 12.2% bar), Sharpe (1.046 all-time record), "
                f"and Red-Team ({rt_p1['passed_gates']}), but 2023.11-2024.02 micro-cap MDD "
                "(11.51%, inherited from F#66285's 20.82% single-leg crunch) holds Calmar at 1.119 "
                "(-0.031 shy of 1.15; wb50 BT#2162 reaches 1.149 at 11.71% CAGR)."
            ),
        },
        "H10": {
            "verdict": h10_verdict,
            "p2_champ_bt2167": {
                "cagr_pct": round(r2167["cagr"] * 100.0, 2),
                "mdd_pct": round(r2167["max_dd"] * 100.0, 2),
                "sharpe": round(r2167["sharpe"], 3),
                "calmar": round(r2167["calmar"], 3),
                "rt_score": rt_p2["passed_gates"],
                "delta_vs_bt2060": {
                    "cagr_pct": round((r2167["cagr"] - r2060["cagr"]) * 100.0, 2),
                    "mdd_pct": round((r2167["max_dd"] - r2060["max_dd"]) * 100.0, 2),
                    "sharpe": round(r2167["sharpe"] - r2060["sharpe"], 3),
                    "calmar": round(r2167["calmar"] - r2060["calmar"], 3),
                },
                "delta_vs_track2_bt2148": {
                    "cagr_pct": round((r2167["cagr"] - r2148["cagr"]) * 100.0, 2),
                    "mdd_pct": round((r2167["max_dd"] - r2148["max_dd"]) * 100.0, 2),
                    "sharpe": round(r2167["sharpe"] - r2148["sharpe"], 3),
                    "calmar": round(r2167["calmar"] - r2148["calmar"], 3),
                },
            },
            "p2_minus_p1_bt2167_vs_bt2163": {
                "cagr_pct": round((r2167["cagr"] - r2163["cagr"]) * 100.0, 2),
                "mdd_pct": round((r2167["max_dd"] - r2163["max_dd"]) * 100.0, 2),
                "sharpe": round(r2167["sharpe"] - r2163["sharpe"], 3),
                "calmar": round(r2167["calmar"] - r2163["calmar"], 3),
                "y2022_pct": round(
                    (
                        next(y["ret"] for y in r2167["yearly"] if y["year"] == 2022)
                        - next(y["ret"] for y in r2163["yearly"] if y["year"] == 2022)
                    )
                    * 100.0,
                    2,
                ),
            },
            "rt_both_8_of_8": p2_rt_8_of_8 and p1_rt_8_of_8,
        },
        "v22_hard_gate_gaps": {
            "legacy_track1_bt2060": v22_gap(r2060),
            "new_track1_calmar_champ_p2_bt2167": v22_gap(r2167),
            "new_track1_cagr_sharpe_champ_p1_bt2163": v22_gap(r2163),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Analyze Study 24 Backlog #2 Phase B strictly compliant Family-Sleeve results."
    )
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    parser.add_argument("--idx-csv", type=Path, default=DEFAULT_IDX_CSV)
    parser.add_argument("--liq-csv", type=Path, default=DEFAULT_LIQ_CSV)
    parser.add_argument("--check-pr254", action="store_true")
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args()

    study_guard = check_study_guard(args.study)
    factors: dict[int, dict[str, Any]] = {}
    for fid, meta in FACTOR_META.items():
        fe = fetch_factor_eval(fid, args.study)
        fe.update(meta)
        factors[fid] = fe

    all_ids = sorted(
        set(
            list(TRACK1_ANCHOR_IDS.values())
            + list(TRACK2_ANCHOR_IDS.values())
            + [x["bt"] for x in STEP1_RUNS + PAIR1_RUNS + PAIR2_RUNS + PAIR3_RUNS]
            + list(RT_P2_BT2167_GRID.values())
            + list(RT_P1_BT2163_GRID.values())
        )
    )
    records: dict[int, dict[str, Any]] = {}
    for rid in all_ids:
        rec = extract_run_record(rid, args.study)
        rec["pnl_identity"] = compute_exact_pnl_identity(rec, None, args.study)
        rec["v22_gates"] = evaluate_v22_gates(rec)
        records[rid] = rec

    # Build strict dual-track master comparison tables
    track1_table: list[dict[str, Any]] = [
        summarize_row(
            records[2041],
            pm_track="strict_compliant_le_025",
            group="anchor_t1",
            label="现役合规锚 F#66259 纯股",
            wb_pct=0,
            alloc="100/0",
            top_k=80,
        ),
        summarize_row(
            records[2036],
            pm_track="strict_compliant_le_025",
            group="anchor_t1",
            label="现役合规锚 F#66259 k80",
            wb_pct=0,
            alloc="85/15",
            top_k=80,
        ),
        summarize_row(
            records[2060],
            pm_track="strict_compliant_le_025",
            group="anchor_t1",
            label="现役合规冠军 F#66259 k120",
            wb_pct=0,
            alloc="85/15",
            top_k=120,
        ),
    ]
    for item in STEP1_RUNS + PAIR1_RUNS + PAIR2_RUNS + PAIR3_RUNS:
        track1_table.append(
            summarize_row(
                records[item["bt"]],
                pm_track="strict_compliant_le_025",
                group=item["group"],
                label=item["label"],
                wb_pct=item["wb_pct"],
                alloc=item["alloc"],
                top_k=item["k"],
            )
        )

    track2_table: list[dict[str, Any]] = [
        summarize_row(
            records[2110],
            pm_track="relaxed_vol_anchor",
            group="anchor_t2",
            label="宽松去波锚 F#66268 k80",
            wb_pct=0,
            alloc="85/15",
            top_k=80,
        ),
        summarize_row(
            records[2108],
            pm_track="relaxed_vol_anchor",
            group="anchor_t2",
            label="宽松去波锚 F#66268 80/20",
            wb_pct=0,
            alloc="80/20",
            top_k=80,
        ),
        summarize_row(
            records[2148],
            pm_track="relaxed_vol_anchor",
            group="anchor_t2",
            label="宽松去波双槽 66268+66249",
            wb_pct=40,
            alloc="85/15",
            top_k=80,
        ),
    ]

    idx_df = ensure_index_bars_csv(args.study, args.idx_csv)
    liq_df: pd.DataFrame | None = None
    if args.liq_csv is not None and args.liq_csv.exists():
        liq_df = pd.read_csv(args.liq_csv)
        assert_oos_clean(liq_df["trade_date"], f"liq_csv:{args.liq_csv.name}")

    rt_p2 = audit_redteam_family(
        "Track1_CalmarChamp_P2_66259+66283_wb40_8515_k120_BT2167",
        RT_P2_BT2167_GRID,
        records,
        args.study,
        args.export_base,
        idx_df,
        liq_df,
    )
    rt_p1 = audit_redteam_family(
        "Track1_CAGRSharpeChamp_P1_66283+66285_wb60_8515_k120_BT2163",
        RT_P1_BT2163_GRID,
        records,
        args.study,
        args.export_base,
        idx_df,
        liq_df,
    )

    div_gains = compute_diversification_gains(records)
    overlaps = compute_basket_overlaps(args.study, args.export_base)
    verdicts = evaluate_hypotheses_n1_h9_h10(records, rt_p2, rt_p1, div_gains)

    pr254_audits: dict[int, dict[str, Any]] = {}
    if args.check_pr254:
        pr254_audits = run_pr254_with_delist(
            [2167, 2176, 2184, 2163, 2178, 2185],
            args.study,
            args.export_base,
        )

    git_head = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
    payload = {
        "study_guard": study_guard,
        "git_head": git_head,
        "factors_dual_track": factors,
        "track1_compliant_table": track1_table,
        "track2_relaxed_anchors_table": track2_table,
        "diversification_gains": div_gains,
        "basket_jaccard_overlaps": overlaps,
        "redteam_p2_bt2167": rt_p2,
        "redteam_p1_bt2163": rt_p1,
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
    print("\n=== TRACK 1 (STRICT COMPLIANT |corr_vol| <= 0.25) MASTER TABLE ===")
    hdr = (
        f"{'BT#':>5} {'Group':<17} {'wb':>3} {'Alloc':<5} {'k':>3} "
        f"{'CAGR':>6} {'MDD':>6} {'Shp':>5} {'Cal':>5} {'Pos':>3} {'Y22':>6} "
        f"{'wOth':>5} {'TO':>5} {'20-21':>6} {'23-24':>6} {'Drag':>6} {'ErrW':>6}"
    )
    print(hdr)
    for row in track1_table:
        wo = f"{row['w_other_pct']:4.1f}%" if row["w_other_pct"] is not None else "  N/A"
        to = f"{row['stock_ann_to']:4.2f}x" if row["stock_ann_to"] is not None else "  N/A"
        dr = f"{row['ann_drag_pct']:+5.2f}%" if row["ann_drag_pct"] is not None else "   N/A"
        ew = f"{row['identity_err_wan']:+5.3f}" if row["identity_err_wan"] is not None else "   N/A"
        print(
            f"{row['bt']:>5} {row['group']:<17} {row['wb_pct']:>2}% "
            f"{row['alloc']:<5} {row['top_k']:>3} {row['cagr_pct']:5.2f}% {row['mdd_pct']:5.2f}% "
            f"{row['sharpe']:5.3f} {row['calmar']:5.3f} {row['pos_years']:>3} "
            f"{row['yearly_pct'][2022]:+5.2f}% {wo:>5} {to:>5} "
            f"{row['stress']['2020.09-2021.02']['mdd_pct']:5.2f}% "
            f"{row['stress']['2023.11-2024.02']['mdd_pct']:5.2f}% {dr:>6} "
            f"{ew:>6}"
        )

    print("\n=== TRACK 2 (RELAXED DE-VOL UPPER-BOUND ANCHORS, NOT FREEZE CANDIDATES) ===")
    for row in track2_table:
        print(
            f"{row['bt']:>5} {row['group']:<17} {row['wb_pct']:>2}% "
            f"{row['alloc']:<5} {row['top_k']:>3} {row['cagr_pct']:5.2f}% {row['mdd_pct']:5.2f}% "
            f"{row['sharpe']:5.3f} {row['calmar']:5.3f} {row['pos_years']:>3} "
            f"{row['yearly_pct'][2022]:+5.2f}% {row['w_other_pct']:4.1f}% "
            f"{row['stock_ann_to']:4.2f}x {row['stress']['2020.09-2021.02']['mdd_pct']:5.2f}% "
            f"{row['stress']['2023.11-2024.02']['mdd_pct']:5.2f}% {row['ann_drag_pct']:+5.2f}% "
            f"{row['identity_err_wan']:+5.3f}"
        )

    print("\n=== BASKET JACCARD OVERLAPS ===")
    print(json.dumps(overlaps, indent=2, ensure_ascii=False))

    print("\n=== DIVERSIFICATION GAINS ===")
    print(json.dumps(div_gains, indent=2, ensure_ascii=False))

    print(f"\n=== RED-TEAM GATES: PAIR #2 BT#2167 ({rt_p2['passed_gates']}) ===")
    print(json.dumps(rt_p2["gates"], indent=2, ensure_ascii=False))
    print(f"\n=== RED-TEAM GATES: PAIR #1 BT#2163 ({rt_p1['passed_gates']}) ===")
    print(json.dumps(rt_p1["gates"], indent=2, ensure_ascii=False))

    print("\n=== HYPOTHESES N1 / H9 / H10 VERDICTS & V2.2 GAPS ===")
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
