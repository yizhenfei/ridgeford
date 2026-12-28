"""End-to-end reproducible analysis for Study 24 P2P Fast Pillar 2.0 (Hypothesis H24-P1):
  - Step 0: Automated Track 1 preflight admission (`v2_m2_intake_pipeline.run_preflight`)
    on `F#68490 + F#68503` (`FS#90, s=0.25`) and `F#68490 + F#68494` (`FS#89, s=0.20`)
    at `wb=60%`, asserting `Study 24 Seg2 == LOCKED`, `|corr_vol| <= 0.25`,
    `corr_size >= +0.32`, `to10_5d <= 0.18`, `eval.fee_bps == 15.0`, and
    `vol_ortho_lambda_pct == 0`.
  - Step 1: Core 4-run `100M` A/B matrix (`h=50%` & `h=40%`, `85/15`, `fmin=1250`,
    `15bps, 1t, R1, k=120 b=350, wb=60%, vol_ortho=0, build_id=58`) comparing:
      * Fast 2.0 `F#68503 (s=0.25)` (`BT#2351 h=50%`, `BT#2350 h=40%`)
      * Fast 2.0 `F#68494 (s=0.20)` (`BT#2352 h=50%`, `BT#2349 h=40%`)
      * Reigning `F#66308 (s=0.50)` (`BT#2332 h=50%`, `BT#2331 h=40%`)
    Includes full upstream long-head (`Top5_5d / Top10_5d / Top10_20d / Top10_IR_5d`)
    diagnostics, exact Seg1 Spearman correlation matrix (`fc_3346`), 1,455-day realized
    holdings Jaccard, 6-year exact PnL identity closure (`|err| <= 0.05w`), five canonical
    stress windows, 924 EOD `peak_mu` replay, microcap window diagnostics, monthly active
    attribution, and `000413.SZ` / `600317.SH` delisting forensic audit.
    Confirms the conditional `h=60%` conservative probe trigger (`MaxDD <= 9.60%` or
    microcap MDD `< 8.50%` at `h=50%`) is NOT met (`12.22%` / `10.60%`).
  - Step 2 (Scenario B — lightweight stop-loss feedback): Because neither candidate beats
    `BT#2332` / `BT#2331` (both fail `6/6` positive years with negative `2022`), skips the
    full 7-cell Red-Team grid and runs 1 worst-case friction stress test (`200M / 25bps /
    3t / R3a`) on the better Fast 2.0 candidate `F#68503` at `h=50%` (`BT#2353`) head-to-head
    against `BT#2333`, plus PR #254 closure audit with lot-aware delisting reconciliation
    (resolving the 2019-07-17 `000413.SZ` historical round-trip cash dividend offset).

Strict Compliance Guardrails (Zero Code Change, Track 1 Only):
  - Reuses production-compiled `ridgeford_abs_v2_pre` `build_id = 58` (`v2.2.0-pre`) unchanged.
  - Hard OOS Firewall: Study 24 `Seg2 == LOCKED` and `max(trade_date) < 2025-01-01` across all
    factors, equity curves, positions, and trades.
  - Strictly excludes stopped-out candidates `F#68498` and `F#68497`.
  - Zero double orthogonalization (`vol_ortho_lambda_pct = 0`) across ALL runs.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_p2p_fast2_f68503.py --study 24 \\
        --out-json scratch/p2p_fast2_f68503_results.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_backlog2_phase_a import compute_holdings_jaccard
from analyze_v2_m15_hotswap import compute_exact_pnl_identity, evaluate_v22_gates
from analyze_v2_p2p_slow2_f68492 import (
    compute_delisting_impact,
    summarize_pr254_rows,
    summarize_row,
)
from analyze_v2_stage1bc import extract_run_record
from analyze_v2_wangshu_bl1 import run_pr254_with_delist
from v2_m2_intake_pipeline import (
    DEFAULT_EXPORT_BASE,
    FROZEN_BUILD_ID,
    OOS_CUTOFF,
    _hydrate_cached_exports,
    assert_pnl_identity_closed,
    fetch_factor_json,
    fetch_study_json,
    run_preflight,
    validate_study_guard_payload,
)
from v2_redteam_stress_suite import (
    assert_oos_clean,
    compute_924_squeeze_diagnostics,
    compute_microcap_window_diagnostics,
    load_export_bundle,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

# Explicitly audited factors (F#68498 and F#68497 are strictly excluded per Wangshu stop-loss)
H24_P1_FACTOR_IDS: list[int] = [68490, 66308, 68503, 68494]

# Exact Study 24 Seg1 (2018-01-02..2024-12-31, 1,697 trading days) Spearman correlation matrix
# obtained via `qsuite factor corr --study 24 --segment 1 --factors 68490,66308,68503,68494`
# (corr_id = fc_3346, task_id = 3346).
SEG1_SPEARMAN_CORR_FC3346: dict[str, Any] = {
    "corr_id": "fc_3346",
    "task_id": 3346,
    "segment_seq": 1,
    "date_range": ["2018-01-02", "2024-12-31"],
    "overlap_days": 1697,
    "factor_ids": [68490, 66308, 68503, 68494],
    "matrix": {
        "68490_vs_66308": 0.2811,
        "68490_vs_68503": 0.3280,
        "68490_vs_68494": 0.3185,
        "66308_vs_68503": 0.8203,
        "66308_vs_68494": 0.8289,
        "68503_vs_68494": 0.9600,
    },
}

# Step 1: Core 100M A/B comparison (F#68490 slow + fast candidate, wb=60%, 85/15, fmin=1250)
STEP1_CORE_RUNS: list[dict[str, Any]] = [
    {
        "bt": 2332,
        "fast_id": 66308,
        "pillar": "现役快腿 F#66308 (s=0.50)",
        "role": "reigning_h50_champion",
        "h": 50,
        "split": "85/15",
    },
    {
        "bt": 2351,
        "fast_id": 68503,
        "pillar": "快2.0 F#68503 (FS#90, s=0.25)",
        "role": "h24p1_f68503_h50",
        "h": 50,
        "split": "85/15",
    },
    {
        "bt": 2352,
        "fast_id": 68494,
        "pillar": "快2.0 F#68494 (FS#89, s=0.20)",
        "role": "h24p1_f68494_h50",
        "h": 50,
        "split": "85/15",
    },
    {
        "bt": 2331,
        "fast_id": 66308,
        "pillar": "现役快腿 F#66308 (s=0.50)",
        "role": "reigning_h40_champion",
        "h": 40,
        "split": "85/15",
    },
    {
        "bt": 2350,
        "fast_id": 68503,
        "pillar": "快2.0 F#68503 (FS#90, s=0.25)",
        "role": "h24p1_f68503_h40",
        "h": 40,
        "split": "85/15",
    },
    {
        "bt": 2349,
        "fast_id": 68494,
        "pillar": "快2.0 F#68494 (FS#89, s=0.20)",
        "role": "h24p1_f68494_h40",
        "h": 40,
        "split": "85/15",
    },
]

# Step 2 (Scenario B): Worst-case friction stress test (200M / 25bps / 3t / R3a) on best Fast 2.0
STEP2_WORST_RUNS: list[dict[str, Any]] = [
    {
        "bt": 2333,
        "fast_id": 66308,
        "base_bt": 2332,
        "pillar": "现役快腿 F#66308 (s=0.50) 最坏档",
        "role": "reigning_h50_worst",
        "h": 50,
        "split": "85/15",
    },
    {
        "bt": 2353,
        "fast_id": 68503,
        "base_bt": 2351,
        "pillar": "快2.0 F#68503 (FS#90, s=0.25) 最坏档",
        "role": "h24p1_f68503_h50_worst",
        "h": 50,
        "split": "85/15",
    },
]

PR254_NEW_RUN_IDS: list[int] = [2351, 2353, 2350, 2352, 2349]


def _hydrate_exports(bt_ids: list[int], export_base: Path) -> None:
    """Hydrate cached exports from configured base and sibling worktrees if present."""
    _hydrate_cached_exports(bt_ids, export_base)
    sibling_roots = [
        REPO_ROOT.parent / "p2p-slow2-f68492" / "scratch" / "exports",
        REPO_ROOT.parent / "portfolio-v2-prestudy" / "scratch" / "exports",
    ]
    for rid in bt_ids:
        target = export_base / f"bt_{rid}"
        if (target / "export.json").exists() and (target / "positions.csv").exists():
            continue
        for root in sibling_roots:
            cand = root / f"bt_{rid}"
            if (
                (cand / "export.json").exists()
                and (cand / "positions.csv").exists()
                and not target.exists()
                and not target.is_symlink()
            ):
                target.symlink_to(cand.resolve())
                break


def collect_factor_evals(study: int) -> list[dict[str, Any]]:
    """Collect read-only upstream factor metrics including long-head Top5/Top10 horizons."""
    rows: list[dict[str, Any]] = []
    for fid in H24_P1_FACTOR_IDS:
        payload = fetch_factor_json(fid, study)
        f = payload["factor"]
        ev = payload["eval"]
        end_date = str(ev.get("end_date") or "")[:10]
        if end_date and end_date >= OOS_CUTOFF:
            raise AssertionError(f"OOS firewall violation in F#{fid}: end_date={end_date}")
        rows.append(
            {
                "factor_id": fid,
                "name": f["name"],
                "ann_excess_pct": round(float(ev["ann_excess_return"]) * 100.0, 2),
                "ir": round(float(ev["ir"]), 3),
                "calmar": round(float(ev["calmar"]), 3),
                "max_dd_pct": round(float(ev["max_drawdown"]) * 100.0, 2),
                "spread_ann_pct": round(float(ev.get("top_bottom_spread_ann", 0.0)) * 100.0, 2),
                "q1_spread_share": round(float(ev.get("q1_spread_share", 0.0)), 4),
                "top5_5d_pct": round(float(ev["top5_ann_excess_5d"]) * 100.0, 2),
                "top5_ir_5d": round(float(ev["top5_ir_5d"]), 3),
                "top10_5d_pct": round(float(ev["top10_ann_excess_5d"]) * 100.0, 2),
                "top10_ir_5d": round(float(ev["top10_ir_5d"]), 3),
                "top10_10d_pct": round(float(ev["top10_ann_excess_10d"]) * 100.0, 2),
                "top10_ir_10d": round(float(ev["top10_ir_10d"]), 3),
                "top10_20d_pct": round(float(ev["top10_ann_excess_20d"]) * 100.0, 2),
                "top10_ir_20d": round(float(ev["top10_ir_20d"]), 3),
                "rank_ic_5d": round(float(ev["rank_ic_5d"]), 4),
                "rank_ic_ir_5d": round(float(ev["rank_ic_ir_5d"]), 3),
                "rank_autocorr_1d": round(float(ev["rank_autocorr_1d"]), 4),
                "one_sided_to_1d": round(float(ev["one_sided_turnover"]), 4),
                "to10_5d": round(float(ev["top10_one_sided_turnover_5d"]), 4),
                "corr_vol": round(float(ev["corr_vol"]), 4),
                "corr_size": round(float(ev["corr_size"]), 4),
                "corr_liq": round(float(ev["corr_liq"]), 4),
                "fee_bps": float(ev["fee_bps"]),
                "end_date": end_date,
            }
        )
    return rows


def run_step0_preflights(study: int) -> dict[str, Any]:
    """Run read-only Step 0 Track 1 preflights on [68490, 68503] and [68490, 68494]."""
    common: dict[str, Any] = {
        "study": study,
        "build_id": FROZEN_BUILD_ID,
        "alpha_id": 68490,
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
    p_68503 = run_preflight(alpha_b_id=68503, name_prefix="h24p1_f68503", **common)
    p_68494 = run_preflight(alpha_b_id=68494, name_prefix="h24p1_f68494", **common)
    for tag, res in (("f68503", p_68503), ("f68494", p_68494)):
        if not (res["passed"] and res["freeze_eligible"]):
            raise AssertionError(f"Step 0 preflight failed for {tag}: {res['errors']}")
    return {"f68503": p_68503, "f68494": p_68494}


def compute_h24p1_jaccards(study: int, export_base: Path) -> dict[str, Any]:
    """Compute exact 1,455-day realized holdings Jaccard overlaps (OOS-guarded)."""
    pos_map: dict[int, pd.DataFrame] = {}
    for rid in (2332, 2351, 2352, 2331, 2350, 2349):
        _, pos = load_export_bundle(rid, study, export_base)
        assert_oos_clean(pos["trade_date"], f"BT#{rid}:positions")
        pos_map[rid] = pos
    return {
        "f68503_h50_bt2351_vs_base_h50_bt2332": compute_holdings_jaccard(
            pos_map[2351], pos_map[2332]
        ),
        "f68494_h50_bt2352_vs_base_h50_bt2332": compute_holdings_jaccard(
            pos_map[2352], pos_map[2332]
        ),
        "f68503_h50_bt2351_vs_f68494_h50_bt2352": compute_holdings_jaccard(
            pos_map[2351], pos_map[2352]
        ),
        "f68503_h40_bt2350_vs_base_h40_bt2331": compute_holdings_jaccard(
            pos_map[2350], pos_map[2331]
        ),
        "f68494_h40_bt2349_vs_base_h40_bt2331": compute_holdings_jaccard(
            pos_map[2349], pos_map[2331]
        ),
    }


def compute_active_attribution(study: int, export_base: Path) -> dict[str, Any]:
    """Compare daily correlation, H1/H2 yearly active gaps, and worst active months vs BT#2332."""
    curves: dict[int, pd.DataFrame] = {}
    monthly: dict[int, pd.Series] = {}
    for rid in (2332, 2351, 2352):
        data, _ = load_export_bundle(rid, study, export_base)
        eq = pd.DataFrame(data["equity_curve"])
        assert_oos_clean(eq["trade_date"], f"BT#{rid}:equity_curve")
        eq["v"] = eq["total_equity"].astype(float)
        eq["ret"] = eq["v"].pct_change().fillna(0.0)
        eq["ym"] = eq["trade_date"].str.slice(0, 7)
        m = eq.groupby("ym")["v"].last()
        m_ret = m.pct_change()
        m_ret.iloc[0] = m.iloc[0] / eq["v"].iloc[0] - 1.0
        monthly[rid] = m_ret * 100.0
        curves[rid] = eq.set_index("trade_date")

    out: dict[str, Any] = {}
    for rid, key in ((2351, "f68503_h50_vs_bt2332"), (2352, "f68494_h50_vs_bt2332")):
        b = curves[2332]["ret"]
        c = curves[rid]["ret"]
        diff_d = c - b
        half_year: dict[str, dict[str, float]] = {}
        for yr in ("2019", "2020", "2021", "2022", "2023", "2024"):
            sb = curves[2332].loc[curves[2332].index.str.startswith(yr)]
            sc = curves[rid].loc[curves[rid].index.str.startswith(yr)]
            h1b = sb.loc[sb.index < f"{yr}-07-01"]
            h2b = sb.loc[sb.index >= f"{yr}-07-01"]
            h1c = sc.loc[sc.index < f"{yr}-07-01"]
            h2c = sc.loc[sc.index >= f"{yr}-07-01"]
            half_year[yr] = {
                "h1_delta_pct": round(
                    (
                        (h1c["v"].iloc[-1] / h1c["v"].iloc[0])
                        - (h1b["v"].iloc[-1] / h1b["v"].iloc[0])
                    )
                    * 100.0,
                    2,
                ),
                "h2_delta_pct": round(
                    (
                        (h2c["v"].iloc[-1] / h2c["v"].iloc[0])
                        - (h2b["v"].iloc[-1] / h2b["v"].iloc[0])
                    )
                    * 100.0,
                    2,
                ),
            }
        mdiff = (monthly[rid] - monthly[2332]).sort_values()
        out[key] = {
            "daily_return_corr": round(float(b.corr(c)), 4),
            "active_ann_vol_pct": round(float(diff_d.std() * np.sqrt(242) * 100.0), 2),
            "half_year_deltas": half_year,
            "worst_5_months": [
                {
                    "ym": str(ym),
                    "cand_pct": round(float(monthly[rid][ym]), 2),
                    "base_pct": round(float(monthly[2332][ym]), 2),
                    "delta_pct": round(float(val), 2),
                }
                for ym, val in mdiff.head(5).items()
            ],
            "best_3_months": [
                {
                    "ym": str(ym),
                    "cand_pct": round(float(monthly[rid][ym]), 2),
                    "base_pct": round(float(monthly[2332][ym]), 2),
                    "delta_pct": round(float(val), 2),
                }
                for ym, val in mdiff.tail(3).items()
            ],
        }
    return out


def compute_lot_aware_pr254_audit(
    bt_ids: list[int],
    study: int,
    export_base: Path,
) -> list[dict[str, Any]]:
    """Run PR #254 closure audit using the upgraded lot- & dividend-aware public reconciler.

    Delegates directly to `run_pr254_with_delist` (backed by the upgraded
    `analyze_v2_backlog1.reconcile_delist_settlements`), eliminating duplicate
    `positions.csv` ex-div scanning while retaining historical diagnostic fields
    (`legacy_residual_unround_*`, `delist_prior_exdiv_*`, `lot_aware_*`) for
    H24-P1 report schema compatibility.
    """
    raw_map = run_pr254_with_delist(bt_ids, study, export_base)
    raw_rows = {r["bt"]: r for r in summarize_pr254_rows(raw_map)}
    audited: list[dict[str, Any]] = []

    for rid in bt_ids:
        item = raw_map[rid]
        base_row = dict(raw_rows[rid])
        dr = item["delist_reconciliation"]
        nc = item["nav_closure"]
        init_cap = float(nc["initial_capital"])

        delist_events = dr.get("delist_events") or []
        prior_exdiv_yuan = float(dr.get("total_prior_closed_exdiv_adj_yuan", 0.0))
        prior_exdiv_events: list[dict[str, Any]] = []
        for ev in delist_events:
            prior_exdiv_events.extend(ev.get("prior_closed_exdiv_events") or [])

        legacy_delist_total = sum(
            float(ev.get("legacy_all_time_unbooked_pnl_yuan", ev["unbooked_delist_pnl_yuan"]))
            for ev in delist_events
        )
        legacy_res_yuan = (
            float(nc["residual_after_clean_unround_yuan"]) + legacy_delist_total
        )
        legacy_res_bps = legacy_res_yuan / init_cap * 1e4

        lot_res_yuan = float(dr["residual_after_delist_unround_yuan"])
        lot_res_bps = float(dr["residual_after_delist_unround_bps"])

        base_row["legacy_residual_unround_yuan"] = round(legacy_res_yuan, 2)
        base_row["legacy_residual_unround_bps"] = round(legacy_res_bps, 6)
        base_row["delist_prior_exdiv_adj_yuan"] = round(prior_exdiv_yuan, 2)
        base_row["delist_prior_exdiv_events"] = prior_exdiv_events
        base_row["lot_aware_residual_yuan"] = round(lot_res_yuan, 2)
        base_row["lot_aware_residual_bps"] = round(lot_res_bps, 6)
        base_row["lot_aware_pass"] = bool(base_row["pass"])
        audited.append(base_row)
    return audited


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Analyze Study 24 P2P Fast Pillar 2.0 (Hypothesis H24-P1)."
    )
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args(argv)

    args.export_base.mkdir(parents=True, exist_ok=True)
    study_guard = validate_study_guard_payload(fetch_study_json(args.study), args.study)
    preflights = run_step0_preflights(args.study)
    factor_evals = collect_factor_evals(args.study)

    all_ids = sorted(
        set(
            [x["bt"] for x in STEP1_CORE_RUNS]
            + [x["bt"] for x in STEP2_WORST_RUNS]
        )
    )
    _hydrate_exports(all_ids, args.export_base)

    records: dict[int, dict[str, Any]] = {}
    for rid in all_ids:
        rec = extract_run_record(rid, args.study)
        rec["pnl_identity"] = compute_exact_pnl_identity(rec, None, args.study)
        assert_pnl_identity_closed(rec["pnl_identity"], rid)
        rec["v22_gates"] = evaluate_v22_gates(rec)
        records[rid] = rec

    step1_rows: list[dict[str, Any]] = []
    for meta in STEP1_CORE_RUNS:
        rid = meta["bt"]
        rec = records[rid]
        sq = compute_924_squeeze_diagnostics(rid, args.study, args.export_base, rec)
        mc = compute_microcap_window_diagnostics(rid, args.study, args.export_base, None)
        step1_rows.append(summarize_row(rec, meta=meta, mc_diag=mc, sq_diag=sq))

    step2_worst_rows: list[dict[str, Any]] = []
    for meta in STEP2_WORST_RUNS:
        rid = meta["bt"]
        rec = records[rid]
        base_rec = records[meta["base_bt"]]
        sq = compute_924_squeeze_diagnostics(rid, args.study, args.export_base, rec)
        mc = compute_microcap_window_diagnostics(rid, args.study, args.export_base, None)
        row = summarize_row(rec, meta=meta, mc_diag=mc, sq_diag=sq)
        row["delta_cagr_vs_base_pct"] = round((rec["cagr"] - base_rec["cagr"]) * 100.0, 3)
        row["delta_mdd_vs_base_pct"] = round((rec["max_dd"] - base_rec["max_dd"]) * 100.0, 2)
        row["delta_sharpe_vs_base"] = round(rec["sharpe"] - base_rec["sharpe"], 3)
        step2_worst_rows.append(row)

    jaccards = compute_h24p1_jaccards(args.study, args.export_base)
    active_attr = compute_active_attribution(args.study, args.export_base)
    delist_000413 = compute_delisting_impact(
        [2332, 2351, 2352, 2331, 2350, 2349, 2333, 2353],
        args.study,
        args.export_base,
        symbol="000413.SZ",
    )
    delist_600317 = compute_delisting_impact(
        [2332, 2351, 2352, 2331, 2350, 2349, 2333, 2353],
        args.study,
        args.export_base,
        symbol="600317.SH",
    )
    pr254_rows = compute_lot_aware_pr254_audit(PR254_NEW_RUN_IDS, args.study, args.export_base)

    # Check conditional h=60% probe trigger
    r2351 = next(r for r in step1_rows if r["bt"] == 2351)
    r2352 = next(r for r in step1_rows if r["bt"] == 2352)
    h60_trigger_met = (
        r2351["mdd_pct"] <= 9.60
        or r2351["microcap_rt_g7"]["window_mdd_pct"] < 8.50
        or r2352["mdd_pct"] <= 9.60
        or r2352["microcap_rt_g7"]["window_mdd_pct"] < 8.50
    )

    worst_base = next(r for r in step2_worst_rows if r["bt"] == 2333)
    worst_68503 = next(r for r in step2_worst_rows if r["bt"] == 2353)

    verdict = {
        "hypothesis": "H24-P1",
        "overall_verdict": "FALSIFIED_KEEP_F66308_REJECT_F68503_F68494",
        "h60_conservative_probe_triggered": h60_trigger_met,
        "step2_branch": "SCENARIO_B_LIGHTWEIGHT_STOPLOSS",
        "delta_h50_f68503_vs_bt2332": {
            "cagr_pct": round((records[2351]["cagr"] - records[2332]["cagr"]) * 100.0, 2),
            "mdd_pct": round((records[2351]["max_dd"] - records[2332]["max_dd"]) * 100.0, 2),
            "sharpe": round(records[2351]["sharpe"] - records[2332]["sharpe"], 3),
            "calmar": round(records[2351]["calmar"] - records[2332]["calmar"], 3),
            "pos_years": f"{records[2351]['pos_years']}/{records[2351]['total_years']}",
        },
        "delta_h40_f68503_vs_bt2331": {
            "cagr_pct": round((records[2350]["cagr"] - records[2331]["cagr"]) * 100.0, 2),
            "mdd_pct": round((records[2350]["max_dd"] - records[2331]["max_dd"]) * 100.0, 2),
            "sharpe": round(records[2350]["sharpe"] - records[2331]["sharpe"], 3),
            "calmar": round(records[2350]["calmar"] - records[2331]["calmar"], 3),
            "pos_years": f"{records[2350]['pos_years']}/{records[2350]['total_years']}",
        },
        "delta_h50_f68494_vs_bt2332": {
            "cagr_pct": round((records[2352]["cagr"] - records[2332]["cagr"]) * 100.0, 2),
            "mdd_pct": round((records[2352]["max_dd"] - records[2332]["max_dd"]) * 100.0, 2),
            "sharpe": round(records[2352]["sharpe"] - records[2332]["sharpe"], 3),
            "calmar": round(records[2352]["calmar"] - records[2332]["calmar"], 3),
            "pos_years": f"{records[2352]['pos_years']}/{records[2352]['total_years']}",
        },
        "delta_h40_f68494_vs_bt2331": {
            "cagr_pct": round((records[2349]["cagr"] - records[2331]["cagr"]) * 100.0, 2),
            "mdd_pct": round((records[2349]["max_dd"] - records[2331]["max_dd"]) * 100.0, 2),
            "sharpe": round(records[2349]["sharpe"] - records[2331]["sharpe"], 3),
            "calmar": round(records[2349]["calmar"] - records[2331]["calmar"], 3),
            "pos_years": f"{records[2349]['pos_years']}/{records[2349]['total_years']}",
        },
        "worst_case_friction_slope_comparison": {
            "base_f66308_loss_pct": worst_base["delta_cagr_vs_base_pct"],
            "f68503_loss_pct": worst_68503["delta_cagr_vs_base_pct"],
            "friction_saving_pct": round(
                worst_68503["delta_cagr_vs_base_pct"] - worst_base["delta_cagr_vs_base_pct"], 3
            ),
            "worst_case_cagr_gap_pct": round(
                (records[2353]["cagr"] - records[2333]["cagr"]) * 100.0, 2
            ),
            "worst_case_924_eod_mu_delta_pct": round(
                worst_68503["squeeze_924"]["eod_peak_mu_924_pct"]
                - worst_base["squeeze_924"]["eod_peak_mu_924_pct"],
                2,
            ),
        },
        "pr254_lot_aware_all_pass": all(r["lot_aware_pass"] for r in pr254_rows),
        "champions_unchanged": [2255, 2332, 2331],
    }

    payload: dict[str, Any] = {
        "study_guard": study_guard,
        "preflights": {
            k: {
                "passed": v["passed"],
                "freeze_eligible": v["freeze_eligible"],
                "overall_track": v["overall_track"],
                "factors": v["factors"],
            }
            for k, v in preflights.items()
        },
        "factor_evals": factor_evals,
        "seg1_spearman_corr": SEG1_SPEARMAN_CORR_FC3346,
        "step1_core_runs": step1_rows,
        "step2_worst_runs": step2_worst_rows,
        "jaccards": jaccards,
        "active_attribution": active_attr,
        "delisting_forensics": {
            "000413.SZ": delist_000413,
            "600317.SH": delist_600317,
        },
        "pr254_audit": pr254_rows,
        "verdict": verdict,
    }

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    print(json.dumps(verdict, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
