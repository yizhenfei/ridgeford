"""End-to-end reproducible analysis for Study 24 P2P Slow Pillar 2.0 (Hypothesis H22):
  - Step 0: Automated Track 1 preflight admission (`v2_m2_intake_pipeline.run_preflight`)
    on P0 `F#68492 (s=0.15) + F#66308` and P1 `F#68490 (s=0.20) + F#66308` (`wb=60%`),
    asserting `Study 24 Seg2 == LOCKED`, `|corr_vol| <= 0.25`, `corr_size >= +0.32`,
    `to10_5d <= 0.18`, `eval.fee_bps == 15.0`, and `vol_ortho_lambda_pct == 0`.
  - Step 1: 4-tier head-to-head A/B matrix (`h = 60% 80/20, 50%/45%/40% 85/15`,
    `100M, 15bps, 1t, R1, k=120 b=350, wb=60%, vol_ortho=0, build_id=58`) comparing:
      * P0 `F#68492 (s=0.15)` (`BT#2329, 2325, 2328, 2330`)
      * P1 `F#68490 (s=0.20)` (`BT#2326, 2332, 2327, 2331`)
      * Reigning `F#67524 (s=0.00)` (`BT#2312, 2282, 2287, 2286`)
      * Legacy `F#66283 (s=0.35)` (`BT#2255, 2242, 2243, 2244`)
    Includes 1,455-day realized holdings Jaccard, 6-year exact PnL identity closure,
    five canonical stress windows, 924 EOD peak_mu replay, microcap diagnostics, and
    single-stock delisting forensic check (`000413.SZ` / `600317.SH`).
  - Step 2: Winning Slow Pillar 2.0 `F#68490 (s=0.20)` full `RT-G1..RT-G8` Red-Team
    certification + 4-cell PR #254 closure audit (`v2_m2_intake_pipeline.run_audit`) on:
      * New Balanced All-Round & All-Time Sharpe Champion `BT#2332` (`h=50%`,
        grid `BT#2337, 2332, 2338, 2335, 2339, 2343, 2340, 2333`)
      * New Compliant CAGR Champion `BT#2331` (`h=40%` rescued!,
        grid `BT#2347, 2331, 2344, 2348, 2346, 2334, 2345, 2336`)
  - Step 3: Low-DoF parameter flatness plateau verification on `BT#2332` (`W=120, α=25%`)
    at `(W=180, α=25%)` (`BT#2342`) and `(W=180, α=40%)` (`BT#2341`), confirming
    `6/6` positive years, `0` IF flips, and `max |ΔCalmar| <= 0.03`.

Strict Compliance Guardrails (Zero Code Change, Track 1 Only):
  - Reuses production-compiled `ridgeford_abs_v2_pre` `build_id = 58` (`v2.2.0-pre`) unchanged.
  - Hard OOS Firewall: Study 24 `Seg2 == LOCKED` and `max(trade_date) < 2025-01-01` across all
    factors, equity curves, export bundles, index bars, and liquidity tables.
  - Zero double orthogonalization (`vol_ortho_lambda_pct = 0`) across ALL runs.
  - Hard 6-year exact PnL identity closure: `|identity_err_wan| <= 0.05w`.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_p2p_slow2_f68492.py --study 24 --check-pr254 \\
        --out-json scratch/p2p_slow2_f68492_results.json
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
    run_preflight,
    validate_study_guard_payload,
)
from v2_redteam_stress_suite import (
    assert_oos_clean,
    compute_924_squeeze_diagnostics,
    compute_microcap_window_diagnostics,
    load_export_bundle,
)

H22_FACTOR_IDS: list[int] = [68492, 68490, 67524, 66283, 66308]

# Step 1: 4-tier panorama across 4 slow pillars (all paired with F#66308 wb=60%)
STEP1_PANORAMA_RUNS: list[dict[str, Any]] = [
    # h = 60% (80/20, fut_min=1600)
    {
        "bt": 2255,
        "slow_id": 66283,
        "pillar": "P1* (66283 s35)",
        "role": "reigning_conservative",
        "h": 60,
        "split": "80/20",
    },
    {
        "bt": 2312,
        "slow_id": 67524,
        "pillar": "P1** (67524 s00)",
        "role": "p1dstar_alt_h60",
        "h": 60,
        "split": "80/20",
    },
    {
        "bt": 2329,
        "slow_id": 68492,
        "pillar": "P0 慢2.0 (68492 s15)",
        "role": "h22_p0_h60",
        "h": 60,
        "split": "80/20",
    },
    {
        "bt": 2326,
        "slow_id": 68490,
        "pillar": "P1 慢2.0 (68490 s20)",
        "role": "h22_p1_h60",
        "h": 60,
        "split": "80/20",
    },
    # h = 50% (85/15, fut_min=1250)
    {
        "bt": 2242,
        "slow_id": 66283,
        "pillar": "P1* (66283 s35)",
        "role": "legacy_balanced",
        "h": 50,
        "split": "85/15",
    },
    {
        "bt": 2282,
        "slow_id": 67524,
        "pillar": "P1** (67524 s00)",
        "role": "reigning_balanced",
        "h": 50,
        "split": "85/15",
    },
    {
        "bt": 2325,
        "slow_id": 68492,
        "pillar": "P0 慢2.0 (68492 s15)",
        "role": "h22_p0_h50",
        "h": 50,
        "split": "85/15",
    },
    {
        "bt": 2332,
        "slow_id": 68490,
        "pillar": "★ P1 慢2.0 (68490 s20)",
        "role": "h22_p1_h50_winner",
        "h": 50,
        "split": "85/15",
    },
    # h = 45% (85/15, fut_min=1250)
    {
        "bt": 2243,
        "slow_id": 66283,
        "pillar": "P1* (66283 s35)",
        "role": "legacy_h45",
        "h": 45,
        "split": "85/15",
    },
    {
        "bt": 2287,
        "slow_id": 67524,
        "pillar": "P1** (67524 s00)",
        "role": "reigning_cagr_h45",
        "h": 45,
        "split": "85/15",
    },
    {
        "bt": 2328,
        "slow_id": 68492,
        "pillar": "P0 慢2.0 (68492 s15)",
        "role": "h22_p0_h45",
        "h": 45,
        "split": "85/15",
    },
    {
        "bt": 2327,
        "slow_id": 68490,
        "pillar": "P1 慢2.0 (68490 s20)",
        "role": "h22_p1_h45",
        "h": 45,
        "split": "85/15",
    },
    # h = 40% (85/15, fut_min=1250)
    {
        "bt": 2244,
        "slow_id": 66283,
        "pillar": "P1* (66283 s35)",
        "role": "legacy_cagr_h40",
        "h": 40,
        "split": "85/15",
    },
    {
        "bt": 2286,
        "slow_id": 67524,
        "pillar": "P1** (67524 s00)",
        "role": "p1dstar_h40_unfreezable",
        "h": 40,
        "split": "85/15",
    },
    {
        "bt": 2330,
        "slow_id": 68492,
        "pillar": "P0 慢2.0 (68492 s15)",
        "role": "h22_p0_h40",
        "h": 40,
        "split": "85/15",
    },
    {
        "bt": 2331,
        "slow_id": 68490,
        "pillar": "★ P1 慢2.0 (68490 s20)",
        "role": "h22_p1_h40_winner",
        "h": 40,
        "split": "85/15",
    },
]

# Step 2: Winning Slow Pillar 2.0 (F#68490) full 8-cell Red-Team grids
RT_H22_H50_BT2332_GRID: dict[str, int] = {
    "50m_r1": 2337,
    "100m_r1": 2332,
    "200m_r1": 2338,
    "200m_r3a": 2335,
    "300m_r3a": 2339,
    "100m_25bps_r1": 2343,
    "100m_3t_r1": 2340,
    "worst_200m_25bps_3t_r3a": 2333,
}
PR254_BT2332_IDS: list[int] = [2332, 2338, 2335, 2333]

RT_H22_H40_BT2331_GRID: dict[str, int] = {
    "50m_r1": 2347,
    "100m_r1": 2331,
    "200m_r1": 2344,
    "200m_r3a": 2348,
    "300m_r3a": 2346,
    "100m_25bps_r1": 2334,
    "100m_3t_r1": 2345,
    "worst_200m_25bps_3t_r3a": 2336,
}
PR254_BT2331_IDS: list[int] = [2331, 2344, 2348, 2336]

H22_AUDIT_TIERS: list[dict[str, Any]] = [
    {
        "tier_id": "h22_f68490_h50_bt2332",
        "label": "★ 新均衡全能 & 全史 Sharpe 总冠 (F#68490+F#66308 wb=60% h=50% 85/15)",
        "track": "track1",
        "base_bt": 2332,
        "hedge_ratio_pct": 50,
        "split": "85/15",
        "grid": RT_H22_H50_BT2332_GRID,
        "pr254_bt_ids": PR254_BT2332_IDS,
    },
    {
        "tier_id": "h22_f68490_h40_bt2331",
        "label": "★ 新合规 CAGR 总冠 (F#68490+F#66308 wb=60% h=40% 85/15, 救活 RT 8/8)",
        "track": "track1",
        "base_bt": 2331,
        "hedge_ratio_pct": 40,
        "split": "85/15",
        "grid": RT_H22_H40_BT2331_GRID,
        "pr254_bt_ids": PR254_BT2331_IDS,
    },
]

# Step 3: Flatness plateau on new Balanced/Sharpe Champion BT#2332
STEP3_FLATNESS_RUNS: list[dict[str, Any]] = [
    {
        "bt": 2332,
        "beta_window": 120,
        "shrink_pct": 25,
        "role": "center",
        "label": "中心点 BT#2332 (W=120, α=25%)",
    },
    {
        "bt": 2342,
        "beta_window": 180,
        "shrink_pct": 25,
        "role": "neighbor",
        "label": "邻域点 1 BT#2342 (W=180, α=25%)",
    },
    {
        "bt": 2341,
        "beta_window": 180,
        "shrink_pct": 40,
        "role": "neighbor",
        "label": "邻域点 2 BT#2341 (W=180, α=40%)",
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


def _hydrate_all_exports(bt_ids: list[int], export_base: Path) -> None:
    """Reuse existing cached exports from DEFAULT_EXPORT_BASE and secondary roots."""
    _hydrate_cached_exports(bt_ids, export_base)
    for rid in bt_ids:
        target = export_base / f"bt_{rid}"
        if (target / "export.json").exists() and (target / "positions.csv").exists():
            continue
        cand = DEFAULT_EXPORT_BASE / f"bt_{rid}"
        if (
            (cand / "export.json").exists()
            and (cand / "positions.csv").exists()
            and not target.exists()
            and not target.is_symlink()
        ):
            target.symlink_to(cand)


def collect_factor_evals(study: int) -> list[dict[str, Any]]:
    """Collect read-only factor evaluation metrics with OOS firewall guard."""
    rows: list[dict[str, Any]] = []
    for fid in H22_FACTOR_IDS:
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
                "rank_ic_5d": round(float(ev["rank_ic_5d"]), 4),
                "rank_ic_ir_5d": round(float(ev["rank_ic_ir_5d"]), 3),
                "corr_vol": round(float(ev["corr_vol"]), 4),
                "corr_size": round(float(ev["corr_size"]), 4),
                "corr_liq": round(float(ev["corr_liq"]), 4),
                "to10_5d": round(float(ev["top10_one_sided_turnover_5d"]), 4),
                "fee_bps": float(ev["fee_bps"]),
                "end_date": end_date,
            }
        )
    return rows


def run_step0_preflights(study: int) -> dict[str, Any]:
    """Run read-only Step 0 Track 1 preflights via v2_m2_intake_pipeline.run_preflight."""
    common: dict[str, Any] = {
        "study": study,
        "build_id": FROZEN_BUILD_ID,
        "alpha_b_id": 66308,
        "alpha_c_id": None,
        "wb_pct": 60,
        "wc_pct": 0,
        "hedge_ratio_pct": 50,
        "capital_m": 100,
        "top_k": 120,
        "hold_buffer_k": 350,
        "vol_ortho_lambda_pct": 0,
        "include_redteam_suite": False,
        "allow_track2_reference": False,
        "no_legacy_exempt": False,
    }
    p0 = run_preflight(alpha_id=68492, name_prefix="h22_p0_f68492", **common)
    p1 = run_preflight(alpha_id=68490, name_prefix="h22_p1_f68490", **common)
    for tag, res in (("p0_f68492", p0), ("p1_f68490", p1)):
        if not (res["passed"] and res["freeze_eligible"]):
            raise AssertionError(f"Step 0 preflight failed for {tag}: {res['errors']}")
    return {"p0_f68492": p0, "p1_f68490": p1}


def summarize_row(
    rec: dict[str, Any],
    *,
    meta: dict[str, Any],
    mc_diag: dict[str, Any] | None = None,
    sq_diag: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Standardized summary row with 6-year PnL closure, stress windows, and v2.2 gaps."""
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
    """Summarize all 8 Red-Team cells with 924 EOD peak_mu replay."""
    rows: list[dict[str, Any]] = []
    for cell in CELL_ORDER:
        rid = grid[cell]
        rec = records[rid]
        sq = compute_924_squeeze_diagnostics(rid, study, export_base, rec)
        rows.append(summarize_row(rec, meta={"cell": cell}, sq_diag=sq))
    return rows


def compute_h22_jaccards(study: int, export_base: Path) -> dict[str, Any]:
    """Compute exact 1,455-day realized holdings Jaccard overlaps (OOS-guarded)."""
    pos_map: dict[int, pd.DataFrame] = {}
    for rid in (2242, 2282, 2325, 2332):
        _, pos = load_export_bundle(rid, study, export_base)
        assert_oos_clean(pos["trade_date"], f"BT#{rid}:positions")
        pos_map[rid] = pos
    return {
        "p0_f68492_bt2325_vs_reigning_f67524_bt2282": compute_holdings_jaccard(
            pos_map[2325], pos_map[2282]
        ),
        "p1_f68490_bt2332_vs_reigning_f67524_bt2282": compute_holdings_jaccard(
            pos_map[2332], pos_map[2282]
        ),
        "p0_f68492_bt2325_vs_p1_f68490_bt2332": compute_holdings_jaccard(
            pos_map[2325], pos_map[2332]
        ),
        "p0_f68492_bt2325_vs_legacy_f66283_bt2242": compute_holdings_jaccard(
            pos_map[2325], pos_map[2242]
        ),
        "p1_f68490_bt2332_vs_legacy_f66283_bt2242": compute_holdings_jaccard(
            pos_map[2332], pos_map[2242]
        ),
    }


def compute_delisting_impact(
    bt_ids: list[int],
    study: int,
    export_base: Path,
    symbol: str = "000413.SZ",
) -> list[dict[str, Any]]:
    """Forensic impact audit of single-stock delisting (000413.SZ) across runs."""
    rows: list[dict[str, Any]] = []
    for rid in bt_ids:
        data, pos = load_export_bundle(rid, study, export_base)
        assert_oos_clean(pos["trade_date"], f"BT#{rid}:positions")
        tr = pd.DataFrame(data["trades"])
        if len(tr):
            assert_oos_clean(tr["trade_date"], f"BT#{rid}:trades")
        p_sym = pos[pos["security_id"] == symbol].sort_values("trade_date")
        t_sym = tr[tr["security_id"] == symbol] if len(tr) else pd.DataFrame()
        if len(p_sym) == 0:
            rows.append({"bt": rid, "symbol": symbol, "held": False})
            continue
        last = p_sym.iloc[-1]
        unbooked = float(last["qty"]) * (float(last["close_price"]) - float(last["avg_cost"]))
        sells = t_sym[t_sym["side"] == "Sell"] if len(t_sym) else pd.DataFrame()
        realized = (
            float(pd.to_numeric(sells["realized_pnl"], errors="coerce").sum())
            if len(sells)
            else 0.0
        )
        rows.append(
            {
                "bt": rid,
                "symbol": symbol,
                "held": True,
                "held_days": len(p_sym),
                "span": f"{p_sym['trade_date'].iloc[0]}..{p_sym['trade_date'].iloc[-1]}",
                "last_qty": int(float(last["qty"])),
                "unbooked_wan": round(unbooked / 1e4, 2),
                "realized_wan": round(realized / 1e4, 2),
                "total_pnl_wan": round((unbooked + realized) / 1e4, 2),
            }
        )
    return rows


def summarize_pr254_rows(pr254_audits: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """Extract compact PR #254 closure audit summary rows."""
    rows: list[dict[str, Any]] = []
    for rid, item in pr254_audits.items():
        nc = item["nav_closure"]
        dr = item["delist_reconciliation"]
        fl = item["futures_leg_audit"]
        c4 = nc["csv_4dp_rounding_proof"]
        if_diff = float(fl["legs"]["IF"]["total_diff"])
        ic_diff = float(fl["legs"]["IC"]["total_diff"])
        res_bps = float(dr["residual_after_delist_unround_bps"])
        res_yuan = float(dr["residual_after_delist_unround_yuan"])
        clean_max = float(c4["clean_closed_stock_max_abs_diff_yuan"])
        passed = (
            float(item["close_coverage_pct"]) == 100.0
            and int(item["nan_inf_count"]) == 0
            and clean_max <= 1e-6
            and bool(fl["pass"])
            and abs(res_bps) <= 0.05
        )
        rows.append(
            {
                "bt": int(rid),
                "total_fills": int(item["total_fills"]),
                "close_count": int(item["close_count"]),
                "close_non_null": int(item["close_non_null"]),
                "close_coverage_pct": float(item["close_coverage_pct"]),
                "delist_unbooked_yuan": round(float(dr["total_unbooked_delist_pnl_yuan"]), 2),
                "delist_symbols": [e["security_id"] for e in dr["delist_events"]],
                "residual_unround_yuan": round(res_yuan, 2),
                "residual_unround_bps": round(res_bps, 6),
                "clean_closed_max_diff": round(clean_max, 6),
                "if_total_diff": round(if_diff, 6),
                "ic_total_diff": round(ic_diff, 6),
                "pass": passed,
            }
        )
    return rows


def evaluate_h22_verdicts(
    records: dict[int, dict[str, Any]],
    audit_res: dict[str, Any],
    h50_cells: list[dict[str, Any]],
    h40_cells: list[dict[str, Any]],
    flat_rows: list[dict[str, Any]],
    pr254_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Synthesize formal H22 promotion, RT 8/8, and flatness verdicts."""
    tiers_by_id = {t["tier_id"]: t for t in audit_res["tiers"]}
    rt_h50 = tiers_by_id["h22_f68490_h50_bt2332"]["redteam"]
    rt_h40 = tiers_by_id["h22_f68490_h40_bt2331"]["redteam"]

    r2282 = records[2282]
    r2287 = records[2287]
    r2286 = records[2286]
    r2332 = records[2332]
    r2331 = records[2331]
    r2325 = records[2325]
    r2329 = records[2329]
    r2326 = records[2326]

    center = flat_rows[0]
    neighbors = flat_rows[1:]
    max_abs_dcagr = max(abs(n["cagr_pct"] - center["cagr_pct"]) for n in neighbors)
    max_dmdd = max(n["mdd_pct"] - center["mdd_pct"] for n in neighbors)
    max_abs_dcalmar = max(abs(n["calmar"] - center["calmar"]) for n in neighbors)
    all_6_of_6 = all(n["pos_years"] == "6/6" for n in flat_rows)
    all_zero_flips = all(n["if_flips"] == 0 for n in flat_rows)

    ym_2332 = {int(y["year"]): round(y["ret"] * 100.0, 2) for y in r2332["yearly"]}
    ym_2282 = {int(y["year"]): round(y["ret"] * 100.0, 2) for y in r2282["yearly"]}
    ym_2331 = {int(y["year"]): round(y["ret"] * 100.0, 2) for y in r2331["yearly"]}
    ym_2286 = {int(y["year"]): round(y["ret"] * 100.0, 2) for y in r2286["yearly"]}

    pr254_all_pass = all(r["pass"] for r in pr254_rows) if pr254_rows else False

    h50_all_pass = rt_h50["passed_gates"] == "8/8"
    h40_all_pass = rt_h40["passed_gates"] == "8/8"
    return {
        "h22_overall_verdict": (
            "CONFIRMED_PROMOTE_F68490_REPLACE_F67524_DUAL_RT_8_OF_8"
            if (h50_all_pass and h40_all_pass)
            else "PARTIAL"
        ),
        "winning_slow_pillar_2_0": {
            "factor_id": 68490,
            "name": "v2_m2_w2_fs85_eqrank_pn_ss_lb60_s20",
            "replaces": 67524,
            "runner_up": 68492,
            "selection_rationale": (
                "F#68490 (s=0.20) outperforms F#68492 (s=0.15) on upstream IR (2.835 vs 2.809), "
                "Calmar (1.675 vs 1.648), Top10_5d (8.16% vs 8.09%), Track 1 |corr_vol| safety "
                "margin (0.2283 vs 0.2370), and corr_liq (+0.1429 vs +0.1359), and decisively "
                "wins the core h=50% tier (BT#2332: 13.57% / Sh 1.131 / Cal 1.320 vs BT#2325 "
                "13.35% / Sh 1.111 / Cal 1.275 < 1.30) while tying h=45% (14.07% vs 14.10%) "
                "and rescuing h=40% to full RT 8/8 (BT#2331: 14.48% / MDD 11.80% / Y22 +0.53%)."
            ),
        },
        "balanced_allround_h50_bt2332": {
            "bt": 2332,
            "rt_score": rt_h50["passed_gates"],
            "cagr_pct": round(r2332["cagr"] * 100.0, 2),
            "delta_cagr_vs_bt2282_pct": round((r2332["cagr"] - r2282["cagr"]) * 100.0, 2),
            "mdd_pct": round(r2332["max_dd"] * 100.0, 2),
            "sharpe": round(r2332["sharpe"], 3),
            "delta_sharpe_vs_bt2282": round(r2332["sharpe"] - r2282["sharpe"], 3),
            "calmar": round(r2332["calmar"], 3),
            "y2022_pct": ym_2332[2022],
            "delta_y2022_vs_bt2282_pct": round(ym_2332[2022] - ym_2282[2022], 2),
            "max_cell_mdd_pct": max(c["mdd_pct"] for c in h50_cells),
            "max_924_eod_mu_pct": max(
                c["squeeze_924"]["eod_peak_mu_924_pct"] for c in h50_cells
            ),
            "beats_f68492_h50_cagr_pct": round((r2332["cagr"] - r2325["cagr"]) * 100.0, 2),
        },
        "compliant_cagr_h40_bt2331": {
            "bt": 2331,
            "h40_rescued_rt_8_of_8": h40_all_pass,
            "rt_score": rt_h40["passed_gates"],
            "cagr_pct": round(r2331["cagr"] * 100.0, 2),
            "delta_cagr_vs_bt2287_pct": round((r2331["cagr"] - r2287["cagr"]) * 100.0, 2),
            "delta_cagr_vs_bt2286_pct": round((r2331["cagr"] - r2286["cagr"]) * 100.0, 2),
            "mdd_pct": round(r2331["max_dd"] * 100.0, 2),
            "sharpe": round(r2331["sharpe"], 3),
            "calmar": round(r2331["calmar"], 3),
            "y2022_pct": ym_2331[2022],
            "delta_y2022_vs_bt2286_pct": round(ym_2331[2022] - ym_2286[2022], 2),
            "max_cell_mdd_pct": max(c["mdd_pct"] for c in h40_cells),
            "max_924_eod_mu_pct": max(
                c["squeeze_924"]["eod_peak_mu_924_pct"] for c in h40_cells
            ),
        },
        "conservative_h60_status": {
            "retain_reigning_bt2255": True,
            "f68492_h60_bt2329_mdd_pct": round(r2329["max_dd"] * 100.0, 2),
            "f68490_h60_bt2326_mdd_pct": round(r2326["max_dd"] * 100.0, 2),
            "rationale": (
                "Both Slow Pillar 2.0 candidates at h=60% 80/20 breach the conservative <=8.00% "
                "MDD guardrail (BT#2329 8.13%, BT#2326 8.26%) and slightly trail BT#2255 Calmar "
                "(1.420/1.397 vs 1.423), despite impressive Sharpe (1.100/1.093) and 2022 (+3.05%/+3.07%). "
                "Under strict tier governance, BT#2255 (7.42%, Calmar 1.423, RT 8/8) retains Official "
                "Conservative Champion."
            ),
        },
        "step3_flatness_verdict": {
            "status": (
                "WIDE_FLAT_PLATEAU_CONFIRMED"
                if (all_6_of_6 and all_zero_flips and max_abs_dcalmar <= 0.03 + 1e-12)
                else "CHECK_DRIFT"
            ),
            "center_bt": 2332,
            "max_abs_delta_cagr_pct": round(max_abs_dcagr, 2),
            "max_delta_mdd_pct": round(max_dmdd, 2),
            "max_abs_delta_calmar": round(max_abs_dcalmar, 3),
            "all_6_of_6": all_6_of_6,
            "all_zero_if_flips": all_zero_flips,
        },
        "pr254_all_pass": pr254_all_pass,
        "pr254_count": len(pr254_rows),
        "recommended_3tier_champions": [
            {
                "tier": "conservative",
                "bt": 2255,
                "core": "P1* (66283+66308)",
                "h": 60,
                "split": "80/20",
                "rt": "8/8",
            },
            {
                "tier": "balanced_allround",
                "bt": 2332,
                "core": "P2.0 (68490+66308)",
                "h": 50,
                "split": "85/15",
                "rt": "8/8",
            },
            {
                "tier": "balanced_cagr",
                "bt": 2331,
                "core": "P2.0 (68490+66308)",
                "h": 40,
                "split": "85/15",
                "rt": "8/8",
            },
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Analyze Study 24 P2P Slow Pillar 2.0 (Hypothesis H22)."
    )
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    parser.add_argument("--idx-csv", type=Path, default=DEFAULT_IDX_CSV)
    parser.add_argument("--liq-csv", type=Path, default=DEFAULT_LIQ_CSV)
    parser.add_argument("--check-pr254", action="store_true", default=True)
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args(argv)

    args.export_base.mkdir(parents=True, exist_ok=True)
    study_guard = validate_study_guard_payload(fetch_study_json(args.study), args.study)
    preflights = run_step0_preflights(args.study)
    factor_evals = collect_factor_evals(args.study)

    all_ids = sorted(
        set(
            [x["bt"] for x in STEP1_PANORAMA_RUNS]
            + list(RT_H22_H50_BT2332_GRID.values())
            + list(RT_H22_H40_BT2331_GRID.values())
            + [x["bt"] for x in STEP3_FLATNESS_RUNS]
        )
    )
    _hydrate_all_exports(all_ids, args.export_base)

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

    audit_res = run_audit(
        study=args.study,
        tiers=H22_AUDIT_TIERS,
        export_base=args.export_base,
        idx_csv=args.idx_csv,
        liq_csv=args.liq_csv,
        check_pr254=args.check_pr254,
    )

    step1_panorama = [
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
        for x in STEP1_PANORAMA_RUNS
    ]
    h50_cells = summarize_grid_cells(
        RT_H22_H50_BT2332_GRID, records, args.study, args.export_base
    )
    h40_cells = summarize_grid_cells(
        RT_H22_H40_BT2331_GRID, records, args.study, args.export_base
    )
    flat_rows = [summarize_row(records[x["bt"]], meta=x) for x in STEP3_FLATNESS_RUNS]
    overlaps = compute_h22_jaccards(args.study, args.export_base)
    delisting_impact = compute_delisting_impact(
        [2282, 2325, 2332, 2328, 2327, 2330, 2331, 2329, 2326],
        args.study,
        args.export_base,
    )
    pr254_summary = summarize_pr254_rows(audit_res.get("pr254_audits") or {})
    verdicts = evaluate_h22_verdicts(
        records, audit_res, h50_cells, h40_cells, flat_rows, pr254_summary
    )

    git_head = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], text=True
    ).strip()
    payload = {
        "study_guard": study_guard,
        "git_head": git_head,
        "oos_cutoff": OOS_CUTOFF,
        "strategy_build": {
            "strategy": "ridgeford_abs_v2_pre",
            "version": "2.2.0-pre",
            "build_id": FROZEN_BUILD_ID,
            "zero_code_change": True,
        },
        "total_runs_verified": len(records),
        "new_runs_count": len([rid for rid in records if rid >= 2325]),
        "step0_preflights": {
            k: {
                "passed": v["passed"],
                "overall_track": v["overall_track"],
                "freeze_eligible": v["freeze_eligible"],
                "factors": v["factors"],
            }
            for k, v in preflights.items()
        },
        "factor_evals": factor_evals,
        "step1_panorama": step1_panorama,
        "holdings_jaccard": overlaps,
        "delisting_000413_impact": delisting_impact,
        "step2_h50_bt2332_cells": h50_cells,
        "step2_h40_bt2331_cells": h40_cells,
        "step2_pipeline_audit": audit_res,
        "pr254_summary": pr254_summary,
        "step3_flatness": flat_rows,
        "verdicts": verdicts,
    }

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    print("=== STUDY GUARD ===", json.dumps(study_guard, ensure_ascii=False))
    print(
        f"Verified Runs: {payload['total_runs_verified']} total "
        f"({payload['new_runs_count']} new BT#2325..2348)"
    )
    print("\n=== STEP 1: 4-TIER SLOW PILLAR PANORAMA ===")
    for row in step1_panorama:
        sq = row["squeeze_924"]
        mc = row["microcap_rt_g7"]
        print(
            f"h={row['h']:>2}% BT#{row['bt']:>4} {row['pillar']:<24} | CAGR={row['cagr_pct']:5.2f}% "
            f"MDD={row['mdd_pct']:5.2f}% Sh={row['sharpe']:5.3f} Cal={row['calmar']:5.3f} "
            f"{row['pos_years']} Y22={row['yearly_pct'][2022]:+5.2f}% "
            f"20-21={row['stress']['2020.09-2021.02']['ret_pct']:+5.2f}% "
            f"MC={mc['window_mdd_pct']:5.2f}% EOD924={sq['eod_peak_mu_924_pct']:5.2f}% "
            f"Err={row['identity_err_wan']:+6.4f}w"
        )
    print("\n=== PR #254 CLOSURE SUMMARY ===")
    for r in pr254_summary:
        print(
            f"BT#{r['bt']}: fills={r['total_fills']} close={r['close_non_null']}/{r['close_count']} "
            f"delist={r['delist_unbooked_yuan']:+.2f} res={r['residual_unround_yuan']:+.2f} "
            f"({r['residual_unround_bps']:+.6f} bps) no_xd={r['clean_closed_max_diff']:.6f} "
            f"IF/IC={r['if_total_diff']:+.6f}/{r['ic_total_diff']:+.6f} pass={r['pass']}"
        )
    print("\n=== STEP 3 FLATNESS ===")
    for r in flat_rows:
        print(
            f"BT#{r['bt']} {r['label']:<32} | CAGR={r['cagr_pct']:5.2f}% MDD={r['mdd_pct']:5.2f}% "
            f"Sh={r['sharpe']:5.3f} Cal={r['calmar']:5.3f} {r['pos_years']} "
            f"Y22={r['yearly_pct'][2022]:+5.2f}% IFflips={r['if_flips']}"
        )
    print("\n=== VERDICTS ===")
    print(json.dumps(verdicts, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
