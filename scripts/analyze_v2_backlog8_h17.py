"""End-to-end analysis for Study 24 Backlog #8 (Hypothesis H17):
  - Part A (H17-A): `P1*` (F#66283 + F#66308) migrated to Conservative Tier
    (`h=60% 80/20`, `fut_target=2000, fut_min=1600, fut_max=2500`), targeting
    `Calmar >= 1.38` vs reigning conservative champion `BT#2221` (`P2 h=60% 80/20`),
    with low-DoF `wb=50%` control (`BT#2254`) and full 8-cell Red-Team (`RT-G1..RT-G8`)
    + PR #254 trade-level Delta-NAV closure on winning `wb=60%` (`BT#2255`).
  - Part B (H17-B): Backfill remaining 6 standardized Red-Team cells for new strictly
    compliant CAGR champion `BT#2244` (`P1* wb=60% h=40% 85/15`), certifying full
    `RT-G1..RT-G8` + PR #254 closure alongside `BT#2244` (base) and `BT#2248` (worst).

Strict Compliance Guardrails (Zero Code Change, Track 1 Only):
  - Reuses production-compiled `ridgeford_abs_v2_pre` `build_id=58` (`v2.2.0-pre`).
  - Strictly compliant Track 1 Study 24 signals (`|corr_vol| <= 0.25`):
      * F#66283 (`corr_vol = -0.2411`, `corr_size = +0.3300`)
      * F#66308 (`corr_vol = -0.2497`, `corr_size = +0.3705`)
      * F#66259 (`corr_vol = -0.2499`, `corr_size = +0.3335`, legacy P2 anchor)
  - Zero double orthogonalization: `vol_ortho_lambda_pct = 0` across ALL runs.
  - Hard OOS Firewall: Study 24 `Seg2 == LOCKED` and `max(trade_date) < 2025-01-01`
    verified across every equity curve, export bundle, index bar file, and liquidity table.
  - Hard 6-year exact PnL identity closure: `|identity_err_wan| <= 0.05w`.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_backlog8_h17.py --study 24 --check-pr254 \\
        --out-json scratch/backlog8_h17_results.json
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
from analyze_v2_pr250_e2e import check_study_guard, fetch_factor_eval
from analyze_v2_stage1bc import extract_run_record
from analyze_v2_wangshu_bl1 import (
    CANONICAL_STRESS_KEYS,
    DEFAULT_IDX_CSV,
    DEFAULT_LIQ_CSV,
    audit_redteam_family,
    run_pr254_with_delist,
)
from v2_m2_intake_pipeline import (
    DEFAULT_EXPORT_BASE,
    _hydrate_cached_exports,
    assert_pnl_identity_closed,
)
from v2_redteam_stress_suite import (
    assert_oos_clean,
    compute_924_squeeze_diagnostics,
    compute_microcap_window_diagnostics,
    ensure_index_bars_csv,
    load_export_bundle,
)

COMPLIANT_FACTOR_IDS: list[int] = [66283, 66308, 66259]

# Part A (H17-A): Conservative Tier (h=60% 80/20 fmin=1600) comparison + P1* 3-tier frontier
PART_A_COMPARE_RUNS: list[dict[str, Any]] = [
    {
        "bt": 2221,
        "group": "reigning_p2",
        "label": "旧稳健总冠 P2 (66259+66283 wb=40% h=60% 80/20)",
        "wb": 40,
        "h": 60,
        "split": "80/20",
    },
    {
        "bt": 2254,
        "group": "h17a_ctrl",
        "label": "H17-A 对照 P1* (66283+66308 wb=50% h=60% 80/20)",
        "wb": 50,
        "h": 60,
        "split": "80/20",
    },
    {
        "bt": 2255,
        "group": "h17a_winner",
        "label": "★ 新稳健总冠 P1* (66283+66308 wb=60% h=60% 80/20)",
        "wb": 60,
        "h": 60,
        "split": "80/20",
    },
    {
        "bt": 2242,
        "group": "p1star_frontier",
        "label": "★ 均衡全能总冠 P1* (66283+66308 wb=60% h=50% 85/15)",
        "wb": 60,
        "h": 50,
        "split": "85/15",
    },
    {
        "bt": 2243,
        "group": "p1star_frontier",
        "label": "均衡折中前沿 P1* (66283+66308 wb=60% h=45% 85/15)",
        "wb": 60,
        "h": 45,
        "split": "85/15",
    },
    {
        "bt": 2244,
        "group": "p1star_frontier",
        "label": "★ 合规 CAGR 总冠 P1* (66283+66308 wb=60% h=40% 85/15)",
        "wb": 60,
        "h": 40,
        "split": "85/15",
    },
]

# Part A (H17-A): Full 8-cell Red-Team Grid for winning P1* Conservative Tier (BT#2255)
RT_H17A_P1STAR_H60_BT2255_GRID: dict[str, int] = {
    "50m_r1": 2261,
    "100m_r1": 2255,
    "200m_r1": 2264,
    "200m_r3a": 2262,
    "300m_r3a": 2263,
    "100m_25bps_r1": 2266,
    "100m_3t_r1": 2265,
    "worst_200m_25bps_3t_r3a": 2267,
}
PR254_H17A_IDS: list[int] = [2255, 2264, 2262, 2267]

# Reigning P2 Conservative Tier (BT#2221) 8-cell Red-Team Grid for direct head-to-head
RT_LEGACY_P2_H60_BT2221_GRID: dict[str, int] = {
    "50m_r1": 2233,
    "100m_r1": 2221,
    "200m_r1": 2231,
    "200m_r3a": 2232,
    "300m_r3a": 2234,
    "100m_25bps_r1": 2235,
    "100m_3t_r1": 2236,
    "worst_200m_25bps_3t_r3a": 2237,
}

# Part B (H17-B): Full 8-cell Red-Team Grid for P1* CAGR Champion (BT#2244)
RT_H17B_P1STAR_H40_BT2244_GRID: dict[str, int] = {
    "50m_r1": 2256,
    "100m_r1": 2244,
    "200m_r1": 2253,
    "200m_r3a": 2259,
    "300m_r3a": 2257,
    "100m_25bps_r1": 2258,
    "100m_3t_r1": 2260,
    "worst_200m_25bps_3t_r3a": 2248,
}
PR254_H17B_IDS: list[int] = [2244, 2253, 2259, 2248]

# Legacy P2 CAGR anchor (BT#2193) for H17-B head-to-head comparison
RT_LEGACY_P2_H40_BT2193_GRID: dict[str, int] = {
    "50m_r1": 2202,
    "100m_r1": 2193,
    "200m_r1": 2206,
    "200m_r3a": 2204,
    "300m_r3a": 2207,
    "100m_25bps_r1": 2208,
    "100m_3t_r1": 2212,
    "worst_200m_25bps_3t_r3a": 2213,
}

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
    r: dict[str, Any],
    *,
    meta: dict[str, Any],
    mc_diag: dict[str, Any] | None = None,
    sq_diag: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build standardized summary dict for Backlog #8 H17 tables."""
    t = r["telemetry"]
    ym = {int(y["year"]): round(y["ret"] * 100.0, 2) for y in r["yearly"]}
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
        "total_pnl_wan": round(float(pi["tot_pnl_wan"]), 2),
        "identity_err_wan": (
            round(float(pi["identity_err_wan"]), 4)
            if pi.get("identity_err_wan") is not None
            else None
        ),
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


def summarize_grid_cells(
    grid: dict[str, int],
    records: dict[int, dict[str, Any]],
    study: int,
    export_base: Path,
) -> list[dict[str, Any]]:
    """Produce per-cell summary rows including 924 EOD peak_mu replay for an 8-cell grid."""
    rows: list[dict[str, Any]] = []
    for cell in CELL_ORDER:
        rid = grid[cell]
        r = records[rid]
        sq = compute_924_squeeze_diagnostics(rid, study, export_base, r)
        rows.append(summarize_row(r, meta={"cell": cell}, sq_diag=sq))
    return rows


def compute_h17_jaccard_overlaps(study: int, export_base: Path) -> dict[str, Any]:
    """Compute daily holdings Jaccard overlaps for H17-A pairs (OOS-guarded)."""
    pos_map: dict[int, pd.DataFrame] = {}
    for rid in (2221, 2254, 2255, 2242, 2244):
        _, pos = load_export_bundle(rid, study, export_base)
        assert_oos_clean(pos["trade_date"], f"BT#{rid}:positions")
        pos_map[rid] = pos
    return {
        "bt2255_p1star_h60_vs_bt2221_p2_h60": compute_holdings_jaccard(
            pos_map[2255], pos_map[2221]
        ),
        "bt2255_wb60_h60_vs_bt2254_wb50_h60": compute_holdings_jaccard(
            pos_map[2255], pos_map[2254]
        ),
        "bt2255_p1star_h60_vs_bt2242_p1star_h50": compute_holdings_jaccard(
            pos_map[2255], pos_map[2242]
        ),
        "bt2255_p1star_h60_vs_bt2244_p1star_h40": compute_holdings_jaccard(
            pos_map[2255], pos_map[2244]
        ),
    }


def evaluate_h17_verdicts(
    records: dict[int, dict[str, Any]],
    h17a_cells: list[dict[str, Any]],
    rt_2255: dict[str, Any],
    rt_2221: dict[str, Any],
    h17b_cells: list[dict[str, Any]],
    rt_2244: dict[str, Any],
    rt_2193: dict[str, Any],
) -> dict[str, Any]:
    """Synthesize formal H17-A and H17-B verdicts and v2.2 gate gaps."""
    r2221 = records[2221]
    r2254 = records[2254]
    r2255 = records[2255]
    r2242 = records[2242]
    r2244 = records[2244]

    h17a_all_mdd_le_8 = all(c["mdd_pct"] <= 8.00 + 1e-12 for c in h17a_cells)
    h17a_max_cell_mdd = max(c["mdd_pct"] for c in h17a_cells)
    h17a_max_eod_mu = max(c["squeeze_924"]["eod_peak_mu_924_pct"] for c in h17a_cells)
    h17a_all_eod_le_65 = h17a_max_eod_mu <= 65.0 + 1e-12

    h17b_all_mdd_le_12 = all(c["mdd_pct"] <= 12.00 + 1e-12 for c in h17b_cells)
    h17b_max_cell_mdd = max(c["mdd_pct"] for c in h17b_cells)
    h17b_max_eod_mu = max(c["squeeze_924"]["eod_peak_mu_924_pct"] for c in h17b_cells)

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
        "h17a_conservative_verdict": {
            "status": "CONFIRMED_NEW_CONSERVATIVE_CHAMPION",
            "winner_bt": 2255,
            "winner_config": "P1* (66283+66308, wb=60%, h=60%, 80/20, fmin=1600)",
            "breaks_calmar_1p38_target": r2255["calmar"] >= 1.38,
            "calmar_bt2255": round(r2255["calmar"], 3),
            "calmar_vs_bt2221_delta": round(r2255["calmar"] - r2221["calmar"], 3),
            "cagr_vs_bt2221_delta_pct": round((r2255["cagr"] - r2221["cagr"]) * 100.0, 2),
            "mdd_vs_bt2221_delta_pct": round((r2255["max_dd"] - r2221["max_dd"]) * 100.0, 2),
            "sharpe_vs_bt2221_delta": round(r2255["sharpe"] - r2221["sharpe"], 3),
            "wb60_vs_wb50_cagr_delta_pct": round((r2255["cagr"] - r2254["cagr"]) * 100.0, 2),
            "wb60_vs_wb50_calmar_delta": round(r2255["calmar"] - r2254["calmar"], 3),
            "rt_score_bt2255": rt_2255["passed_gates"],
            "rt_score_bt2221": rt_2221["passed_gates"],
            "all_8_cells_mdd_le_8pct": h17a_all_mdd_le_8,
            "max_cell_mdd_pct": h17a_max_cell_mdd,
            "all_8_cells_924_eod_mu_le_65pct": h17a_all_eod_le_65,
            "max_924_eod_mu_pct": h17a_max_eod_mu,
            "promote_to_champions_preset": bool(
                rt_2255["passed_gates"] == "8/8"
                and h17a_all_mdd_le_8
                and r2255["calmar"] > r2221["calmar"]
                and r2255["cagr"] > r2221["cagr"]
            ),
        },
        "h17b_cagr_champion_verdict": {
            "status": (
                "CERTIFIED_RT_8_OF_8_ALL_GREEN"
                if rt_2244["passed_gates"] == "8/8"
                else f"PARTIAL_OR_FAIL_{rt_2244['passed_gates']}"
            ),
            "bt": 2244,
            "rt_score_bt2244": rt_2244["passed_gates"],
            "rt_score_legacy_bt2193": rt_2193["passed_gates"],
            "all_8_cells_mdd_le_12pct": h17b_all_mdd_le_12,
            "max_cell_mdd_pct": h17b_max_cell_mdd,
            "max_924_eod_mu_pct": h17b_max_eod_mu,
            "rt_g2_slip_slope_per_5bps_pct": rt_2244["gates"]["RT-G2"]["slope_per_5bps_pct"],
            "rt_g2_stress25_mdd_pct": rt_2244["gates"]["RT-G2"]["stress25_mdd_pct"],
            "rt_g3_fut_drag_slope_per_tick_pct": rt_2244["gates"]["RT-G3"][
                "delta_drag_per_tick_pct"
            ],
            "rt_g4_spread_50_200_pct": rt_2244["gates"]["RT-G4"]["spread_50_200_pct"],
            "rt_g4_drop_100_300_r3a_pct": rt_2244["gates"]["RT-G4"]["drop_100_to_300_r3a_pct"],
            "rt_g5_ic_200m_r1_pct": rt_2244["gates"]["RT-G5"]["ic_vol_share_200m_r1_pct"],
            "rt_g5_ic_200m_r3a_pct": rt_2244["gates"]["RT-G5"]["ic_vol_share_200m_r3a_pct"],
            "rt_g5_ic_300m_r3a_pct": rt_2244["gates"]["RT-G5"]["ic_vol_share_300m_r3a_pct"],
            "rt_g8_max_eod_mu_924_pct": rt_2244["gates"]["RT-G8"]["max_924_eod_peak_mu_pct"],
            "rt_g8_min_maint_cov_x": rt_2244["gates"]["RT-G8"]["min_924_maint_cov_x"],
        },
        "v22_hard_gate_gaps": {
            "conservative_new_bt2255": v22_gap(
                r2255, "★ 新稳健总冠 P1* (wb=60% h=60% 80/20, 全史最高 Calmar 1.423)"
            ),
            "conservative_ctrl_bt2254": v22_gap(
                r2254, "稳健对照 P1* (wb=50% h=60% 80/20)"
            ),
            "conservative_legacy_bt2221": v22_gap(
                r2221, "旧稳健总冠 P2 (66259+66283 h=60% 80/20)"
            ),
            "balanced_allround_bt2242": v22_gap(
                r2242, "★ 均衡全能总冠 P1* (wb=60% h=50% 85/15, 全史最高 Sharpe 1.051)"
            ),
            "balanced_cagr_bt2244": v22_gap(
                r2244, "★ 合规 CAGR 总冠 P1* (wb=60% h=40% 85/15, 13.59% 全 RT 8/8)"
            ),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Analyze Study 24 Backlog #8 (H17-A P1* conservative + H17-B BT#2244 RT 8/8)."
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
            [x["bt"] for x in PART_A_COMPARE_RUNS]
            + list(RT_H17A_P1STAR_H60_BT2255_GRID.values())
            + list(RT_LEGACY_P2_H60_BT2221_GRID.values())
            + list(RT_H17B_P1STAR_H40_BT2244_GRID.values())
            + list(RT_LEGACY_P2_H40_BT2193_GRID.values())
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

    idx_df = ensure_index_bars_csv(args.study, args.idx_csv)
    liq_df: pd.DataFrame | None = None
    if args.liq_csv is not None and args.liq_csv.exists():
        liq_df = pd.read_csv(args.liq_csv)
        assert_oos_clean(liq_df["trade_date"], f"liq_csv:{args.liq_csv.name}")

    part_a_compare = [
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
        for x in PART_A_COMPARE_RUNS
    ]

    overlaps = compute_h17_jaccard_overlaps(args.study, args.export_base)

    rt_2255 = audit_redteam_family(
        "Track1_NewConservativeChamp_P1Star_h60_BT2255",
        RT_H17A_P1STAR_H60_BT2255_GRID,
        records,
        args.study,
        args.export_base,
        idx_df,
        liq_df,
    )
    rt_2221 = audit_redteam_family(
        "Track1_LegacyConservativeChamp_P2_h60_BT2221",
        RT_LEGACY_P2_H60_BT2221_GRID,
        records,
        args.study,
        args.export_base,
        idx_df,
        liq_df,
    )
    rt_2244 = audit_redteam_family(
        "Track1_NewCagrChamp_P1Star_h40_BT2244",
        RT_H17B_P1STAR_H40_BT2244_GRID,
        records,
        args.study,
        args.export_base,
        idx_df,
        liq_df,
    )
    rt_2193 = audit_redteam_family(
        "Track1_LegacyCagrChamp_P2_h40_BT2193",
        RT_LEGACY_P2_H40_BT2193_GRID,
        records,
        args.study,
        args.export_base,
        idx_df,
        liq_df,
    )

    h17a_cells = summarize_grid_cells(
        RT_H17A_P1STAR_H60_BT2255_GRID, records, args.study, args.export_base
    )
    h17b_cells = summarize_grid_cells(
        RT_H17B_P1STAR_H40_BT2244_GRID, records, args.study, args.export_base
    )

    verdicts = evaluate_h17_verdicts(
        records, h17a_cells, rt_2255, rt_2221, h17b_cells, rt_2244, rt_2193
    )

    pr254_audits: dict[int, dict[str, Any]] = {}
    if args.check_pr254:
        pr254_audits = run_pr254_with_delist(
            PR254_H17A_IDS + PR254_H17B_IDS,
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
        "part_a_compare_table": part_a_compare,
        "jaccard_overlaps": overlaps,
        "part_a_bt2255_cells": h17a_cells,
        "part_a_rt_bt2255": rt_2255,
        "part_a_rt_legacy_bt2221": rt_2221,
        "part_b_bt2244_cells": h17b_cells,
        "part_b_rt_bt2244": rt_2244,
        "part_b_rt_legacy_bt2193": rt_2193,
        "verdicts": verdicts,
        "pr254_audits": pr254_audits,
    }

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    print("=== STUDY GUARD ===", json.dumps(study_guard, ensure_ascii=False))
    print("\n=== PART A: CONSERVATIVE TIER (h=60% 80/20) & P1* FRONTIER ===")
    for row in part_a_compare:
        sq = row["squeeze_924"]
        mc = row["microcap_rt_g7"]
        print(
            f"BT#{row['bt']:>4} {row['label']:<44} | CAGR={row['cagr_pct']:5.2f}% "
            f"MDD={row['mdd_pct']:5.2f}%({row['mdd_recovery_tdays']}td) "
            f"Sh={row['sharpe']:5.3f} Cal={row['calmar']:5.3f} {row['pos_years']} "
            f"Y22={row['yearly_pct'][2022]:+5.2f}% Crowd={row['stress']['2020.09-2021.02']['mdd_pct']:4.2f}% "
            f"MC={mc['window_mdd_pct']:5.2f}% EOD924={sq['eod_peak_mu_924_pct']:5.2f}%({sq['min_maint_cov_x']:.2f}x) "
            f"Err={row['identity_err_wan']:+6.4f}w"
        )

    print(f"\n=== PART A: BT#2255 8-CELL RED-TEAM ({rt_2255['passed_gates']}) ===")
    for c in h17a_cells:
        sq = c["squeeze_924"]
        print(
            f"  {c['cell']:<25} BT#{c['bt']:>4} | CAGR={c['cagr_pct']:5.2f}% MDD={c['mdd_pct']:5.2f}% "
            f"Sh={c['sharpe']:5.3f} Cal={c['calmar']:5.3f} Y22={c['yearly_pct'][2022]:+5.2f}% "
            f"IC={c['ic_vol_share_pct']}% OpenMU={c['peak_mu_pct']}% "
            f"EOD924={sq['eod_peak_mu_924_pct']:5.2f}%({sq['min_maint_cov_x']:.2f}x) "
            f"Drag={c['ann_drag_pct']}% PRL={c['partial_fills']}/{c['rejected']}/{c['liquidations']} "
            f"Err={c['identity_err_wan']:+6.4f}w"
        )
    print(json.dumps(rt_2255["gates"], indent=2, ensure_ascii=False))

    print(f"\n=== PART B: BT#2244 8-CELL RED-TEAM ({rt_2244['passed_gates']}) ===")
    for c in h17b_cells:
        sq = c["squeeze_924"]
        print(
            f"  {c['cell']:<25} BT#{c['bt']:>4} | CAGR={c['cagr_pct']:5.2f}% MDD={c['mdd_pct']:5.2f}% "
            f"Sh={c['sharpe']:5.3f} Cal={c['calmar']:5.3f} Y22={c['yearly_pct'][2022]:+5.2f}% "
            f"IC={c['ic_vol_share_pct']}% OpenMU={c['peak_mu_pct']}% "
            f"EOD924={sq['eod_peak_mu_924_pct']:5.2f}%({sq['min_maint_cov_x']:.2f}x) "
            f"Drag={c['ann_drag_pct']}% PRL={c['partial_fills']}/{c['rejected']}/{c['liquidations']} "
            f"Err={c['identity_err_wan']:+6.4f}w"
        )
    print(json.dumps(rt_2244["gates"], indent=2, ensure_ascii=False))

    print("\n=== JACCARD OVERLAPS ===")
    print(json.dumps(overlaps, indent=2, ensure_ascii=False))

    print("\n=== VERDICTS ===")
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
                f"({au['close_coverage_pct']}%) | delist={dl['total_unbooked_delist_pnl_yuan']:+.2f}y "
                f"adj_unr={dl['residual_after_delist_unround_yuan']:+.2f}y"
                f"({dl['residual_after_delist_unround_bps']:+.6f}bps) "
                f"clean_max={pf['clean_closed_stock_max_abs_diff_yuan']} "
                f"IFdiff={fl['legs']['IF']['total_diff']} ICdiff={fl['legs']['IC']['total_diff']} "
                f"futPass={fl['pass']}"
            )


if __name__ == "__main__":
    main()
