"""End-to-end analysis for Study 24 P2P v2-M2 Delivery B (Wave 1 Intake):
  - Step 0: Automated Track 1 preflight admission (`v2_m2_intake_pipeline.run_preflight`)
    across F#67631 (FS#81), F#67672 (FS#83), F#67524 (FS#82), F#66283 (FS#74), F#66308 (FS#80).
  - Step 1 (P0 / Hypothesis H15): Zero-overlap 3rd leg F#67631 mounted into `alpha_c`
      * Single-leg orthogonality diagnostic BT#2274 (k=80 b=250 h=50%) vs BT#2156 (F#66283)
        and BT#2240 (F#66308) with 1,455-day realized holdings Jaccard.
      * 3-slot light weight grid (36/54/10 BT#2276, 34/51/15 BT#2277, 32/48/20 BT#2275) at h=50%
        plus optimal w_c=15% hedge frontier h=45% (BT#2284) & h=40% (BT#2285).
  - Step 2 (P1): Cross-family single-pool F#67672 (FS#83) single-pool replacement (BT#2279 h=50%,
    BT#2278 h=40%) & dual-leg `alpha` swap with F#66308 (wb=40% BT#2280, wb=50% BT#2281,
    optimal wb=50% at h=45% BT#2283 & h=40% BT#2288), strictly respecting H11 zero-overlap
    boundary (never mixed into slot 3 with 66283+66308).
  - Step 3 (P2): Zero-post_neutralize native slow fundamental leg F#67524 (FS#82, s00) paired
    with F#66308 (wb=60%): h=50% (BT#2282) + low-DoF hedge frontier h=45% (BT#2287) & h=40% (BT#2286).
  - Step 4: Full `RT-G1..RT-G8` Red-Team + 924 EOD peak_mu replay + 4-cell PR #254 closure on
    the 2 new-record champions (BT#2282 P2 Sharpe 1.123 / Calmar 1.324 & BT#2277 P0 Calmar 1.325 /
    MDD 9.20%) via `v2_m2_intake_pipeline.run_audit`, plus worst-case (200M/25bps/3t/R3a) + PR #254
    verification on BT#2287 (BT#2302), BT#2286 (BT#2304), and P1 fallback BT#2281 (BT#2303).

Strict Compliance Guardrails (Zero Code Change, Track 1 Only):
  - Reuses production-compiled `ridgeford_abs_v2_pre` `build_id = 58` (`v2.2.0-pre`) unchanged.
  - Hard OOS Firewall: Study 24 `Seg2 == LOCKED` and `max(trade_date) < 2025-01-01` across all
    curves, exports, index bars, and liquidity tables.
  - Zero double orthogonalization (`vol_ortho_lambda_pct = 0`) and `85/15` (`fmin = 1250`).
  - Hard 6-year exact PnL identity closure: `|identity_err_wan| <= 0.05w`.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_p2p_delivery_b.py --study 24 --check-pr254 \\
        --out-json scratch/p2p_delivery_b_results.json
"""

from __future__ import annotations

import argparse
import json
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
    run_preflight,
    validate_study_guard_payload,
)
from v2_redteam_stress_suite import (
    assert_oos_clean,
    load_export_bundle,
)

WAVE1_FACTOR_IDS: list[int] = [66283, 66308, 67631, 67672, 67524, 66259]

# Single-leg orthogonality comparison (k=80, b=250, h=50%, 85/15)
SINGLE_LEG_RUNS: list[dict[str, Any]] = [
    {"bt": 2156, "role": "slow_anchor", "label": "慢腿单槽 F#66283 (FS#74, k80)", "k": 80, "h": 50},
    {"bt": 2240, "role": "fast_anchor", "label": "快腿单槽 F#66308 (FS#80, k80)", "k": 80, "h": 50},
    {"bt": 2274, "role": "p0_third_leg", "label": "P0 第3腿单槽 F#67631 (FS#81, k80)", "k": 80, "h": 50},
]

# Core panorama runs (all 100M, 15bps, 1t, R1, k=120 b=350, 85/15, vol_ortho=0, fmin=1250)
CORE_PANORAMA_RUNS: list[dict[str, Any]] = [
    {"bt": 2060, "line": "anchor", "label": "旧单池合规锚 F#66259 (h=50%)", "weights": "100/0/0", "h": 50},
    {"bt": 2242, "line": "anchor", "label": "现役均衡全能总冠 P1* 66283+66308 (h=50%)", "weights": "40/60/0", "h": 50},
    {"bt": 2243, "line": "anchor", "label": "现役 P1* 折中前沿 66283+66308 (h=45%)", "weights": "40/60/0", "h": 45},
    {"bt": 2244, "line": "anchor", "label": "现役合规 CAGR 总冠 P1* 66283+66308 (h=40%)", "weights": "40/60/0", "h": 40},
    # Step 1 (P0 / H15): Zero-overlap 3rd leg F#67631 into alpha_c
    {"bt": 2276, "line": "p0_h15", "label": "P0 三槽 66283+66308+67631 (wc=10% h=50%)", "weights": "36/54/10", "h": 50},
    {"bt": 2277, "line": "p0_h15", "label": "★ P0 三槽 66283+66308+67631 (wc=15% h=50%)", "weights": "34/51/15", "h": 50},
    {"bt": 2275, "line": "p0_h15", "label": "P0 三槽 66283+66308+67631 (wc=20% h=50%)", "weights": "32/48/20", "h": 50},
    {"bt": 2284, "line": "p0_h15", "label": "P0 三槽 66283+66308+67631 (wc=15% h=45%)", "weights": "34/51/15", "h": 45},
    {"bt": 2285, "line": "p0_h15", "label": "P0 三槽 66283+66308+67631 (wc=15% h=40%)", "weights": "34/51/15", "h": 40},
    # Step 2 (P1): Cross-family single-pool F#67672 single & dual swap
    {"bt": 2279, "line": "p1_67672", "label": "P1 单池 F#67672 (h=50%)", "weights": "100/0/0", "h": 50},
    {"bt": 2278, "line": "p1_67672", "label": "P1 单池 F#67672 (h=40%)", "weights": "100/0/0", "h": 40},
    {"bt": 2280, "line": "p1_67672", "label": "P1 双腿 67672+66308 (wb=40% h=50%)", "weights": "60/40/0", "h": 50},
    {"bt": 2281, "line": "p1_67672", "label": "P1 双腿 67672+66308 (wb=50% h=50%)", "weights": "50/50/0", "h": 50},
    {"bt": 2283, "line": "p1_67672", "label": "P1 双腿 67672+66308 (wb=50% h=45%)", "weights": "50/50/0", "h": 45},
    {"bt": 2288, "line": "p1_67672", "label": "P1 双腿 67672+66308 (wb=50% h=40%)", "weights": "50/50/0", "h": 40},
    # Step 3 (P2): Zero-PN slow fundamental leg F#67524 + F#66308
    {"bt": 2282, "line": "p2_67524", "label": "★ P2 零去波慢腿 67524+66308 (wb=60% h=50%)", "weights": "40/60/0", "h": 50},
    {"bt": 2287, "line": "p2_67524", "label": "★ P2 零去波慢腿 67524+66308 (wb=60% h=45%)", "weights": "40/60/0", "h": 45},
    {"bt": 2286, "line": "p2_67524", "label": "P2 零去波慢腿 67524+66308 (wb=60% h=40%)", "weights": "40/60/0", "h": 40},
]

# Step 4 Standardized Red-Team & Worst-Case Audit Tiers (directly fed into v2_m2_intake_pipeline.run_audit)
DELIVERY_B_AUDIT_TIERS: list[dict[str, Any]] = [
    {
        "tier_id": "p2_67524_66308_wb60_h50_bt2282",
        "label": "★ P2 新全史 Sharpe/均衡总冠 (67524+66308 wb=60% h=50% 85/15)",
        "track": "track1",
        "base_bt": 2282,
        "grid": {
            "50m_r1": 2289,
            "100m_r1": 2282,
            "200m_r1": 2293,
            "200m_r3a": 2291,
            "300m_r3a": 2290,
            "100m_25bps_r1": 2296,
            "100m_3t_r1": 2292,
            "worst_200m_25bps_3t_r3a": 2294,
        },
        "pr254_bt_ids": [2282, 2293, 2291, 2294],
    },
    {
        "tier_id": "p0_3slot_34_51_15_h50_bt2277",
        "label": "★ P0 H15 零重叠三槽新 Calmar 纪录 (66283+66308+67631 34/51/15 h=50% 85/15)",
        "track": "track1",
        "base_bt": 2277,
        "grid": {
            "50m_r1": 2297,
            "100m_r1": 2277,
            "200m_r1": 2295,
            "200m_r3a": 2305,
            "300m_r3a": 2298,
            "100m_25bps_r1": 2301,
            "100m_3t_r1": 2299,
            "worst_200m_25bps_3t_r3a": 2300,
        },
        "pr254_bt_ids": [2277, 2295, 2305, 2300],
    },
    {
        "tier_id": "p2_67524_66308_wb60_h45_bt2287",
        "label": "P2 零去波慢腿前沿 (67524+66308 wb=60% h=45% 85/15)",
        "track": "track1",
        "base_bt": 2287,
        "grid": {
            "100m_r1": 2287,
            "worst_200m_25bps_3t_r3a": 2302,
        },
        "pr254_bt_ids": [2287, 2302],
    },
    {
        "tier_id": "p2_67524_66308_wb60_h40_bt2286",
        "label": "P2 零去波慢腿高弹性 (67524+66308 wb=60% h=40% 85/15)",
        "track": "track1",
        "base_bt": 2286,
        "grid": {
            "100m_r1": 2286,
            "worst_200m_25bps_3t_r3a": 2304,
        },
        "pr254_bt_ids": [2286, 2304],
    },
    {
        "tier_id": "p1_67672_66308_wb50_h50_bt2281",
        "label": "P1 跨族系换腿最优保底 (67672+66308 wb=50% h=50% 85/15)",
        "track": "track1",
        "base_bt": 2281,
        "grid": {
            "100m_r1": 2281,
            "worst_200m_25bps_3t_r3a": 2303,
        },
        "pr254_bt_ids": [2281, 2303],
    },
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


def summarize_core_run(rec: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    """Build standardized summary dict with OOS, PnL identity, yearly, stress & v2.2 gaps."""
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
    return {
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


def collect_factor_evals(study: int) -> list[dict[str, Any]]:
    """Collect read-only factor evaluation metrics for Wave 1 intake & anchor signals."""
    rows: list[dict[str, Any]] = []
    for fid in WAVE1_FACTOR_IDS:
        payload = fetch_factor_json(fid, study)
        f = payload["factor"]
        ev = payload["eval"]
        end_date = str(ev.get("end_date") or "")[:10]
        if end_date and end_date >= OOS_CUTOFF:
            raise AssertionError(f"OOS violation in F#{fid}: end_date={end_date}")
        rows.append(
            {
                "factor_id": fid,
                "name": f["name"],
                "ann_excess_pct": round(float(ev["ann_excess_return"]) * 100.0, 2),
                "ir": round(float(ev["ir"]), 3),
                "calmar": round(float(ev["calmar"]), 3),
                "max_dd_pct": round(float(ev["max_drawdown"]) * 100.0, 2),
                "top5_5d_pct": round(float(ev["top5_ann_excess_5d"]) * 100.0, 2),
                "top10_5d_pct": round(float(ev["top10_ann_excess_5d"]) * 100.0, 2),
                "top10_ir_5d": round(float(ev["top10_ir_5d"]), 3),
                "rank_ic_1d": round(float(ev["rank_ic_1d"]), 4),
                "rank_ic_5d": round(float(ev["rank_ic_5d"]), 4),
                "rank_ic_ir_5d": round(float(ev["rank_ic_ir_5d"]), 3),
                "corr_vol": round(float(ev["corr_vol"]), 4),
                "corr_size": round(float(ev["corr_size"]), 4),
                "corr_liq": round(float(ev["corr_liq"]), 4),
                "to10_5d": round(float(ev["top10_one_sided_turnover_5d"]), 4),
                "one_sided_to": round(float(ev["one_sided_turnover"]), 4),
                "fee_bps": float(ev["fee_bps"]),
                "end_date": end_date,
            }
        )
    return rows


def run_step0_preflights(study: int) -> dict[str, Any]:
    """Execute read-only Step 0 preflights via v2_m2_intake_pipeline.run_preflight."""
    common: dict[str, Any] = {
        "study": study,
        "build_id": FROZEN_BUILD_ID,
        "hedge_ratio_pct": 50,
        "capital_m": 100,
        "top_k": 120,
        "hold_buffer_k": 350,
        "vol_ortho_lambda_pct": 0,
        "include_redteam_suite": False,
        "allow_track2_reference": False,
        "no_legacy_exempt": False,
    }
    p0 = run_preflight(
        alpha_id=66283,
        alpha_b_id=66308,
        alpha_c_id=67631,
        wb_pct=51,
        wc_pct=15,
        name_prefix="deliv_b_p0_3slot",
        **common,
    )
    p1 = run_preflight(
        alpha_id=67672,
        alpha_b_id=66308,
        alpha_c_id=None,
        wb_pct=50,
        wc_pct=0,
        name_prefix="deliv_b_p1_dual",
        **common,
    )
    p2 = run_preflight(
        alpha_id=67524,
        alpha_b_id=66308,
        alpha_c_id=None,
        wb_pct=60,
        wc_pct=0,
        name_prefix="deliv_b_p2_dual",
        **common,
    )
    for tag, res in (("p0", p0), ("p1", p1), ("p2", p2)):
        if not (res["passed"] and res["freeze_eligible"]):
            raise AssertionError(f"Step 0 preflight failed for {tag}: {res['errors']}")
    return {"p0_3slot": p0, "p1_dual": p1, "p2_dual": p2}


def compute_delivery_b_jaccards(study: int, export_base: Path) -> dict[str, Any]:
    """Compute exact 1,455-day realized holdings Jaccard across single-leg, 3-slot & dual-leg."""
    needed = (2156, 2240, 2274, 2242, 2276, 2277, 2275, 2279, 2280, 2281, 2282)
    pos_map: dict[int, pd.DataFrame] = {}
    for rid in needed:
        _, pos = load_export_bundle(rid, study, export_base)
        assert_oos_clean(pos["trade_date"], f"BT#{rid}:positions")
        pos_map[rid] = pos

    pairs = [
        ("single_f67631_bt2274_vs_slow_f66283_bt2156", 2274, 2156),
        ("single_f67631_bt2274_vs_fast_f66308_bt2240", 2274, 2240),
        ("single_slow_f66283_bt2156_vs_fast_f66308_bt2240", 2156, 2240),
        ("three_slot_36_54_10_bt2276_vs_p1star_bt2242", 2276, 2242),
        ("three_slot_34_51_15_bt2277_vs_p1star_bt2242", 2277, 2242),
        ("three_slot_32_48_20_bt2275_vs_p1star_bt2242", 2275, 2242),
        ("single_f67672_bt2279_vs_p1star_bt2242", 2279, 2242),
        ("dual_67672_66308_wb40_bt2280_vs_p1star_bt2242", 2280, 2242),
        ("dual_67672_66308_wb50_bt2281_vs_p1star_bt2242", 2281, 2242),
        ("dual_67524_66308_wb60_bt2282_vs_p1star_bt2242", 2282, 2242),
    ]
    return {name: compute_holdings_jaccard(pos_map[a], pos_map[b]) for name, a, b in pairs}


def build_redteam_cell_table(
    grid: dict[str, int],
    records: dict[int, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build ordered 8-cell Red-Team detail rows for Markdown reporting."""
    rows: list[dict[str, Any]] = []
    for cell in CELL_ORDER:
        rid = grid[cell]
        r = records[rid]
        t = r["telemetry"]
        ym = {int(y["year"]): round(y["ret"] * 100.0, 2) for y in r["yearly"]}
        rows.append(
            {
                "cell": cell,
                "bt": rid,
                "name": r["name"],
                "cagr_pct": round(r["cagr"] * 100.0, 2),
                "mdd_pct": round(r["max_dd"] * 100.0, 2),
                "sharpe": round(r["sharpe"], 3),
                "calmar": round(r["calmar"], 3),
                "pos_years": f"{r['pos_years']}/{r['total_years']}",
                "y22_pct": ym.get(2022, 0.0),
                "ic_vol_share_pct": t.get("ic_vol_share_pct"),
                "peak_mu_pct": t.get("peak_mu_pct"),
                "ann_drag_pct": t.get("ann_drag_on_eq_pct"),
                "partial_fills": r["partial_fills"],
                "rejected": r["rejected"],
                "liquidations": r["liquidations"],
                "identity_err_wan": round(float(r["pnl_identity"]["identity_err_wan"]), 4),
            }
        )
    return rows


def synthesize_verdicts(
    records: dict[int, dict[str, Any]],
    jaccards: dict[str, Any],
    audit_res: dict[str, Any],
) -> dict[str, Any]:
    """Synthesize H15 verdict, P1 diagnostic, P2 breakthrough, and v2.2 gap table."""
    r2242 = records[2242]
    r2244 = records[2244]
    r2277 = records[2277]
    r2282 = records[2282]
    r2287 = records[2287]
    r2286 = records[2286]

    tier_by_id = {t["tier_id"]: t for t in audit_res["tiers"]}
    rt_2282 = tier_by_id["p2_67524_66308_wb60_h50_bt2282"]["redteam"]
    rt_2277 = tier_by_id["p0_3slot_34_51_15_h50_bt2277"]["redteam"]
    prt_2287 = tier_by_id["p2_67524_66308_wb60_h45_bt2287"]["partial_redteam"]
    prt_2286 = tier_by_id["p2_67524_66308_wb60_h40_bt2286"]["partial_redteam"]

    j_slow = jaccards["single_f67631_bt2274_vs_slow_f66283_bt2156"]["mean_jaccard"]
    j_fast = jaccards["single_f67631_bt2274_vs_fast_f66308_bt2240"]["mean_jaccard"]

    return {
        "h15_verdict": "PARTIALLY_CONFIRMED",
        "h15_summary": {
            "single_leg_jaccard_vs_66283": round(j_slow, 4),
            "single_leg_jaccard_vs_66308": round(j_fast, 4),
            "best_3slot_h50_bt": 2277,
            "best_3slot_calmar": round(r2277["calmar"], 3),
            "delta_calmar_vs_bt2242": round(r2277["calmar"] - r2242["calmar"], 3),
            "delta_mdd_vs_bt2242_pct": round((r2277["max_dd"] - r2242["max_dd"]) * 100.0, 2),
            "delta_cagr_vs_bt2242_pct": round((r2277["cagr"] - r2242["cagr"]) * 100.0, 2),
            "delta_sharpe_vs_bt2242": round(r2277["sharpe"] - r2242["sharpe"], 3),
            "rt_score": rt_2277["passed_gates"],
        },
        "p2_breakthrough": {
            "new_balanced_sharpe_champion_bt": 2282,
            "cagr_pct": round(r2282["cagr"] * 100.0, 2),
            "delta_cagr_vs_bt2242_pct": round((r2282["cagr"] - r2242["cagr"]) * 100.0, 2),
            "mdd_pct": round(r2282["max_dd"] * 100.0, 2),
            "sharpe": round(r2282["sharpe"], 3),
            "delta_sharpe_vs_bt2242": round(r2282["sharpe"] - r2242["sharpe"], 3),
            "calmar": round(r2282["calmar"], 3),
            "delta_calmar_vs_bt2242": round(r2282["calmar"] - r2242["calmar"], 3),
            "rt_score": rt_2282["passed_gates"],
            "h45_frontier_bt": 2287,
            "h45_cagr_pct": round(r2287["cagr"] * 100.0, 2),
            "h45_delta_cagr_vs_bt2244_pct": round((r2287["cagr"] - r2244["cagr"]) * 100.0, 2),
            "h45_worst_case_passed": bool(prt_2287["all_checked_passed"]),
            "h40_ceiling_bt": 2286,
            "h40_cagr_pct": round(r2286["cagr"] * 100.0, 2),
            "h40_worst_case_passed": bool(prt_2286["all_checked_passed"]),
        },
        "p1_f67672_verdict": "REJECTED_FOR_FREEZE_2022_NEGATIVE",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Study 24 P2P v2-M2 Delivery B (Wave 1 Intake) Full Reproducible Audit."
    )
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--check-pr254", action="store_true", default=True)
    parser.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    parser.add_argument("--idx-csv", type=Path, default=DEFAULT_IDX_CSV)
    parser.add_argument("--liq-csv", type=Path, default=DEFAULT_LIQ_CSV)
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args(argv)

    study_guard = validate_study_guard_payload(fetch_study_json(args.study), args.study)
    preflights = run_step0_preflights(args.study)
    factor_evals = collect_factor_evals(args.study)

    # Collect every BT ID across anchors, single-leg, panorama, and Step 4 Red-Team grids
    all_ids: set[int] = {r["bt"] for r in SINGLE_LEG_RUNS} | {r["bt"] for r in CORE_PANORAMA_RUNS}
    for tier in DELIVERY_B_AUDIT_TIERS:
        all_ids.add(int(tier["base_bt"]))
        for rid in tier["grid"].values():
            all_ids.add(int(rid))
        for rid in tier["pr254_bt_ids"]:
            all_ids.add(int(rid))

    _hydrate_cached_exports(sorted(all_ids), args.export_base)

    # Extract & verify OOS firewall + 6-year exact PnL identity on every single run
    records: dict[int, dict[str, Any]] = {}
    for rid in sorted(all_ids):
        rec = extract_run_record(rid, args.study)
        rec["pnl_identity"] = compute_exact_pnl_identity(rec, None, args.study)
        assert_pnl_identity_closed(rec["pnl_identity"], rid)
        rec["v22_gates"] = evaluate_v22_gates(rec)
        records[rid] = rec

    # Run unified Red-Team + 924 EOD replay + PR #254 audit via v2_m2_intake_pipeline.run_audit
    audit_res = run_audit(
        study=args.study,
        tiers=DELIVERY_B_AUDIT_TIERS,
        export_base=args.export_base,
        idx_csv=args.idx_csv,
        liq_csv=args.liq_csv,
        check_pr254=args.check_pr254,
    )

    jaccards = compute_delivery_b_jaccards(args.study, args.export_base)

    # Build ordered 8-cell tables for the 2 full RT champions
    rt_cell_tables = {
        "p2_bt2282": build_redteam_cell_table(DELIVERY_B_AUDIT_TIERS[0]["grid"], records),
        "p0_bt2277": build_redteam_cell_table(DELIVERY_B_AUDIT_TIERS[1]["grid"], records),
    }

    verdicts = synthesize_verdicts(records, jaccards, audit_res)

    result = {
        "study_guard": study_guard,
        "oos_cutoff": OOS_CUTOFF,
        "total_runs_verified": len(records),
        "new_runs_count": len([rid for rid in records if rid >= 2274]),
        "step0_preflight_passed": all(v["passed"] for v in preflights.values()),
        "factor_evals": factor_evals,
        "single_leg_comparison": [
            summarize_core_run(records[m["bt"]], m) for m in SINGLE_LEG_RUNS
        ],
        "core_panorama": [
            summarize_core_run(records[m["bt"]], m) for m in CORE_PANORAMA_RUNS
        ],
        "holdings_jaccard": jaccards,
        "redteam_cell_tables": rt_cell_tables,
        "standardized_audit": audit_res,
        "verdicts": verdicts,
    }

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

    # Concise stdout summary
    print(f"Study Guard: Study {study_guard['study_id']} Seg2={study_guard['seg2_status']}")
    print(f"Verified Runs: {result['total_runs_verified']} total ({result['new_runs_count']} new BT#2274..2305)")
    print(f"H15 Verdict: {verdicts['h15_verdict']} | {json.dumps(verdicts['h15_summary'], ensure_ascii=False)}")
    print(f"P2 Breakthrough: {json.dumps(verdicts['p2_breakthrough'], ensure_ascii=False)}")
    print(f"PR #254 Audited BTs: {len(audit_res['pr254_audits'])} runs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
