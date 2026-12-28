"""Read-only end-to-end analysis for Study 24 PR #250 native post_neutralize vs BT#2024.

Covers:
  1. Full 100M head-to-head comparison (v2-M1, v1 anchor, v2-M1.5 F#66253, PR #250 F#66259/F#66260).
  2. Exact 6-year PnL identity (stock net, exact IF/IC spot hedge, unbiased basis drag).
  3. Yearly returns/MDD (2019-2024) & 5 canonical historical stress windows.
  4. Quantitative verification of the two Ridgeford laws:
     - ~78% pure-stock -> 80/20 hedged Alpha pass-through law;
     - +3.0-3.3% MaxDD per +10% w_other slope law (and PR #250 downward intercept shift).
  5. Conditional 50M/200M scale audit gate check & v2.2 hard-gate exact gaps.
  6. Optional PR #254 realized_pnl Delta-NAV closure & IF/IC telemetry audit on winning new runs.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
        python scripts/analyze_v2_pr250_e2e.py --study 24 --check-pr254
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_m15_hotswap import (
    V22_GATES,
    compute_exact_pnl_identity,
    evaluate_v22_gates,
)
from analyze_v2_stage1bc import extract_run_record, fetch_show
from verify_wave1_pr254_pr242 import (
    assert_in_sample,
    audit_futures_legs,
    audit_stock_and_nav_closure,
    ensure_export,
)

# Study 24 run IDs: baselines + 6 new PR #250 native post_neutralize runs
BASELINE_RUN_IDS: list[int] = [
    1971,  # v2-M1 F#66249 pure stock (vol50)
    2000,  # v2-M1 F#66249 80/20 vol50 100M
    2014,  # v2-M1 F#66249 85/15 vol50 100M
    2028,  # v1 anchor F#66254 pure stock (vol0)
    2031,  # v1 anchor F#66254 80/20 vol50 100M
    2026,  # v2-M1.5 F#66253 pure stock (vol50)
    2024,  # v2-M1.5 F#66253 80/20 vol50 100M (current champion)
    2025,  # v2-M1.5 F#66253 85/15 vol50 100M
    2023,  # v2-M1.5 F#66253 80/20 vol0 100M
    2033,  # v2-M1.5 F#66253 80/20 vol50 50M (scale audit ref)
    2034,  # v2-M1.5 F#66253 80/20 vol50 200M (scale audit ref)
]

PR250_RUN_IDS: list[int] = [
    2041,  # PR #250 F#66259 (s=0.50) pure stock (vol0)
    2037,  # PR #250 F#66259 (s=0.50) 80/20 vol0 100M
    2036,  # PR #250 F#66259 (s=0.50) 85/15 vol0 100M (best new PR #250 run)
    2040,  # PR #250 F#66260 (s=0.75) pure stock (vol0)
    2039,  # PR #250 F#66260 (s=0.75) 80/20 vol0 100M
    2038,  # PR #250 F#66260 (s=0.75) 85/15 vol0 100M
]

DEFAULT_RUN_IDS: list[int] = BASELINE_RUN_IDS + PR250_RUN_IDS

PURE_STOCK_PAIR: dict[int, int] = {
    2000: 1971,
    2014: 1971,
    2031: 2028,
    2024: 2026,
    2025: 2026,
    2023: 2026,
    2033: 2026,
    2034: 2026,
    2037: 2041,
    2036: 2041,
    2039: 2040,
    2038: 2040,
}

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXPORT_BASE = Path(
    os.environ.get(
        "RIDGEFORD_PR250_EXPORT_BASE",
        os.environ.get("RIDGEFORD_EXPORT_BASE", str(REPO_ROOT / "scratch" / "exports")),
    )
).expanduser()

CANONICAL_STRESS_KEYS: list[str] = [
    "2019.04-08",
    "2020.09-2021.02",
    "2022.01-04",
    "2023.11-2024.02",
    "2024.09-12",
]


def fetch_factor_eval(factor_id: int, study: int) -> dict[str, Any]:
    out = subprocess.check_output(
        ["qsuite", "factor", "show", str(factor_id), "--study", str(study), "--json"],
        text=True,
    )
    data = json.loads(out)
    ev = data["eval"]
    return {
        "id": data["factor"]["id"],
        "name": data["factor"]["name"],
        "ann_excess_return": ev["ann_excess_return"],
        "ann_excess_vol": ev["ann_excess_vol"],
        "ir": ev["ir"],
        "max_drawdown": ev["max_drawdown"],
        "calmar": ev["calmar"],
        "rank_ic_5d": ev["rank_ic_5d"],
        "rank_ic_ir_5d": ev["rank_ic_ir_5d"],
        "top5_ann_excess_5d": ev["top5_ann_excess_5d"],
        "top10_ann_excess_5d": ev["top10_ann_excess_5d"],
        "corr_size": ev["corr_size"],
        "corr_vol": ev["corr_vol"],
        "corr_liq": ev["corr_liq"],
        "one_sided_turnover": ev["one_sided_turnover"],
    }


def check_study_guard(study: int) -> dict[str, Any]:
    out = subprocess.check_output(
        ["qsuite", "study", "show", str(study), "--json"],
        text=True,
    )
    data = json.loads(out)
    seg2 = next(s for s in data["study"]["segments"] if s["seq"] == 2)
    if seg2["unlocked_at"] is not None:
        raise AssertionError(f"Study {study} Seg2 is NOT LOCKED!")
    return {
        "study_id": data["study"]["id"],
        "fee_bps": data["study"]["fee_bps"],
        "current_segment_seq": data["study"]["current_segment_seq"],
        "seg2_unlocked_at": seg2["unlocked_at"],
    }


def verify_two_laws(records: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """Quantitatively test the 78% Alpha pass-through law and +3.0-3.3% MaxDD / +10% w_other law."""
    # Law 1: Pure-stock -> 80/20 hedged CAGR pass-through
    pairs_8020 = [
        ("v2-M1 -> v2-M1.5 (F#66249 -> F#66253)", 1971, 2000, 2026, 2024),
        ("v2-M1 -> PR#250 s=0.50 (F#66249 -> F#66259)", 1971, 2000, 2041, 2037),
        ("v2-M1 -> PR#250 s=0.75 (F#66249 -> F#66260)", 1971, 2000, 2040, 2039),
        ("v2-M1.5 -> PR#250 s=0.50 (F#66253 -> F#66259)", 2026, 2024, 2041, 2037),
        ("v2-M1.5 -> PR#250 s=0.75 (F#66253 -> F#66260)", 2026, 2024, 2040, 2039),
        ("PR#250 s=0.50 -> s=0.75 (F#66259 -> F#66260)", 2041, 2037, 2040, 2039),
    ]
    pt_rows: list[dict[str, Any]] = []
    for label, s_a, h_a, s_b, h_b in pairs_8020:
        if all(x in records for x in (s_a, h_a, s_b, h_b)):
            ds = (records[s_b]["cagr"] - records[s_a]["cagr"]) * 100.0
            dh = (records[h_b]["cagr"] - records[h_a]["cagr"]) * 100.0
            ratio = (dh / ds * 100.0) if abs(ds) > 1e-9 else None
            pt_rows.append(
                {
                    "pair": label,
                    "delta_stock_cagr_pct": round(ds, 4),
                    "delta_hedged_cagr_pct": round(dh, 4),
                    "pass_through_pct": round(ratio, 2) if ratio is not None else None,
                }
            )

    # OLS across all 5 matched (pure_stock, 80/20) anchors
    ols_points = [(1971, 2000), (2026, 2024), (2028, 2031), (2041, 2037), (2040, 2039)]
    xs = np.array([records[s]["cagr"] * 100.0 for s, _ in ols_points if s in records])
    ys = np.array([records[h]["cagr"] * 100.0 for _, h in ols_points if h in records])
    slope_pt, intercept_pt = np.polyfit(xs, ys, 1)
    r2_pt = float(np.corrcoef(xs, ys)[0, 1] ** 2)

    # 85/15 vs 80/20 capital efficiency uplift
    uplift_8515: list[dict[str, Any]] = []
    for label, h80, h85 in [
        ("v2-M1 F#66249", 2000, 2014),
        ("v2-M1.5 F#66253 (vol50)", 2024, 2025),
        ("PR#250 F#66259 (s=0.50)", 2037, 2036),
        ("PR#250 F#66260 (s=0.75)", 2039, 2038),
    ]:
        if h80 in records and h85 in records:
            uplift_8515.append(
                {
                    "signal": label,
                    "delta_cagr_pct": round((records[h85]["cagr"] - records[h80]["cagr"]) * 100.0, 4),
                    "delta_mdd_pct": round((records[h85]["max_dd"] - records[h80]["max_dd"]) * 100.0, 4),
                    "delta_sharpe": round(records[h85]["sharpe"] - records[h80]["sharpe"], 4),
                    "delta_calmar": round(records[h85]["calmar"] - records[h80]["calmar"], 4),
                }
            )

    # Law 2: w_other -> MaxDD slope law fitted on legacy 3 anchors (BT#2000, BT#2024, BT#2031)
    legacy_anchors = [2000, 2024, 2031]
    wx = np.array([records[r]["telemetry"]["w_other_pct"] for r in legacy_anchors])
    my = np.array([records[r]["max_dd"] * 100.0 for r in legacy_anchors])
    slope_w, intercept_w = np.polyfit(wx, my, 1)  # % MDD per 1% w_other

    w_other_eval: list[dict[str, Any]] = []
    for rid in [2000, 2023, 2024, 2031, 2037, 2039, 2014, 2025, 2036, 2038]:
        if rid not in records:
            continue
        r = records[rid]
        w_o = float(r["telemetry"]["w_other_pct"])
        act_mdd = r["max_dd"] * 100.0
        pred_8020 = float(slope_w * w_o + intercept_w)
        w_other_eval.append(
            {
                "run_id": rid,
                "name": r["name"],
                "w_other_pct": round(w_o, 2),
                "actual_mdd_pct": round(act_mdd, 2),
                "legacy_8020_pred_mdd_pct": round(pred_8020, 2),
                "residual_vs_legacy_8020_pct": round(act_mdd - pred_8020, 2),
            }
        )

    return {
        "law1_alpha_pass_through": {
            "pairwise": pt_rows,
            "ols_5pt_slope_pct": round(float(slope_pt * 100.0), 2),
            "ols_5pt_intercept_pct": round(float(intercept_pt), 3),
            "ols_5pt_r2": round(r2_pt, 4),
            "uplift_8515_vs_8020": uplift_8515,
        },
        "law2_w_other_mdd_slope": {
            "legacy_3pt_slope_per_10pct_w_other": round(float(slope_w * 10.0), 3),
            "legacy_3pt_intercept_pct": round(float(intercept_w), 3),
            "points": w_other_eval,
        },
    }


def run_pr254_closure_for_run(run_id: int, study: int, export_base: Path) -> dict[str, Any]:
    out_dir = ensure_export(run_id, study, export_base / f"bt_{run_id}")
    exp = json.loads((out_dir / "export.json").read_text(encoding="utf-8"))
    pos = pd.read_csv(out_dir / "positions.csv")
    logs = (out_dir / "logs.txt").read_text(encoding="utf-8")
    assert_in_sample(exp, pos, f"BT#{run_id}")

    fut_res, fut_act, fg, fo, fn = audit_futures_legs(exp, pos, logs)
    nav_res, stk_act = audit_stock_and_nav_closure(exp, pos, fg, fo, fn)
    all_acts = {
        **{k: v.to_dict() for k, v in sorted(stk_act.items())},
        **{k: v.to_dict() for k, v in sorted(fut_act.items())},
    }
    close_keys = (
        "stock_full_close",
        "stock_partial_sell",
        "fut_close_today",
        "fut_roll_close",
        "fut_full_close_yd",
        "fut_partial_reduce_yd",
    )
    open_keys = ("stock_open_buy", "stock_add_buy", "fut_open_short", "fut_add_short")
    close_cnt = sum(all_acts[k]["count"] for k in close_keys if k in all_acts)
    close_nn = sum(all_acts[k]["non_null"] for k in close_keys if k in all_acts)
    open_cnt = sum(all_acts[k]["count"] for k in open_keys if k in all_acts)
    open_null = sum(all_acts[k]["null"] for k in open_keys if k in all_acts)
    any_nan = sum(v["nan_inf"] for v in all_acts.values())
    any_zero_close = sum(all_acts[k]["zero"] for k in close_keys if k in all_acts)

    return {
        "run_id": run_id,
        "total_fills": len(exp["trades"]),
        "closed_trades_metric": exp["summary"]["metrics"]["closed_trades"],
        "close_count": close_cnt,
        "close_non_null": close_nn,
        "close_coverage_pct": round(100.0 * close_nn / close_cnt, 4) if close_cnt else 0.0,
        "open_count": open_cnt,
        "open_null": open_null,
        "open_null_pct": round(100.0 * open_null / open_cnt, 4) if open_cnt else 0.0,
        "nan_inf_count": any_nan,
        "close_zero_count": any_zero_close,
        "by_action": all_acts,
        "nav_closure": nav_res,
        "futures_leg_audit": fut_res,
    }


def evaluate_scale_audit_trigger(records: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """Check whether any PR #250 hedged run beats BT#2024 while keeping MaxDD <= 12% and 6/6 pos years."""
    ref = records[2024]
    candidates = [2037, 2036, 2039, 2038]
    evals: list[dict[str, Any]] = []
    any_triggered = False
    for rid in candidates:
        r = records[rid]
        mdd_ok = r["max_dd"] <= V22_GATES["mdd_max"]
        pos_ok = r["pos_years"] >= V22_GATES["pos_years_min"]
        beats_cagr = r["cagr"] > ref["cagr"]
        beats_sharpe = r["sharpe"] > ref["sharpe"]
        beats_calmar = r["calmar"] > ref["calmar"]
        triggered = mdd_ok and pos_ok and beats_cagr
        any_triggered = any_triggered or triggered
        evals.append(
            {
                "run_id": rid,
                "name": r["name"],
                "cagr_pct": round(r["cagr"] * 100.0, 2),
                "delta_cagr_vs_2024_pct": round((r["cagr"] - ref["cagr"]) * 100.0, 2),
                "mdd_pct": round(r["max_dd"] * 100.0, 2),
                "mdd_le_12": mdd_ok,
                "pos_years": f"{r['pos_years']}/{r['total_years']}",
                "pos_6_of_6": pos_ok,
                "beats_2024_cagr": beats_cagr,
                "beats_2024_sharpe": beats_sharpe,
                "beats_2024_calmar": beats_calmar,
                "triggers_scale_audit": triggered,
            }
        )
    return {"triggered": any_triggered, "candidates": evals}


def print_report(
    study_guard: dict[str, Any],
    factors: dict[int, dict[str, Any]],
    records: dict[int, dict[str, Any]],
    laws: dict[str, Any],
    scale_trigger: dict[str, Any],
    pr254_audits: dict[int, dict[str, Any]],
) -> None:
    print("=== STUDY GUARD ===")
    print(json.dumps(study_guard, ensure_ascii=False))

    print("\n=== FACTOR EVAL SNAPSHOT (Study 24, 2018-2024) ===")
    for fid in (66253, 66259, 66260):
        f = factors[fid]
        print(
            f"F#{fid} {f['name']:36s} | ann_ex={f['ann_excess_return']*100:.2f}% "
            f"vol={f['ann_excess_vol']*100:.2f}% IR={f['ir']:.3f} MDD={f['max_drawdown']*100:.2f}% "
            f"Cal={f['calmar']:.2f} RIC5={f['rank_ic_5d']:.4f} RICIR5={f['rank_ic_ir_5d']:.3f} "
            f"T5={f['top5_ann_excess_5d']*100:.2f}% T10={f['top10_ann_excess_5d']*100:.2f}% "
            f"cSize={f['corr_size']:+.3f} cVol={f['corr_vol']:+.3f} cLiq={f['corr_liq']:+.3f} "
            f"TO={f['one_sided_turnover']*100:.2f}%"
        )

    print("\n=== CORE 100M COMPARISON (BASELINES vs PR #250) ===")
    order = [2028, 2031, 1971, 2000, 2014, 2026, 2024, 2025, 2023, 2041, 2037, 2036, 2040, 2039, 2038]
    for rid in order:
        if rid not in records:
            continue
        r = records[rid]
        t = r["telemetry"]
        md = r["mdd_detail"]
        p = r["pnl_identity"]
        y22 = next((y["ret"] * 100.0 for y in r["yearly"] if y["year"] == 2022), 0.0)
        print(
            f"BT#{rid} {r['name']:32s} lam={r['vol_ortho_lambda_pct']:>2s} | "
            f"CAGR={r['cagr']*100:5.2f}% MDD={r['max_dd']*100:5.2f}% ({md['peak_date']}~{md['trough_date']},{md['recovery_tdays']}td) "
            f"Vol={r['ann_vol']*100:5.2f}% Shp={r['sharpe']:.2f} Srt={r['sortino']:.2f} Cal={r['calmar']:.2f} "
            f"Pos={r['pos_years']}/{r['total_years']}({y22:+.2f}%) YrMDD={r['max_year_mdd']*100:.2f}%"
        )
        print(
            f"   EXEC: TO={r['turnover']:.2f}x (stk={t['stock_ann_to']}/fut={t['fut_ann_to']}) "
            f"Cap={r['capacity_wan']:.0f}w PeakMU={t['peak_mu_pct']} "
            f"CapW={[round(x*100,1) for x in r['cap_weights']]} "
            f"Bkt=[{t['w_300_pct']:.1f},{t['w_500_pct']:.1f},{t['w_other_pct']:.1f}] "
            f"AvgCap={r['mean_circ_cap_yi']:.1f}yi IF={t['if_share_of_short_pct']}%/{t['if_days_pct']}%/f={t['if_flips']} "
            f"NetExp={t['mean_net_exp_pct']}% P/R/L={r['partial_fills']}/{r['rejected']}/{r['liquidations']}"
        )
        if p["stock_net_wan"] is not None:
            print(
                f"   PNL : stk={p['stock_net_wan']:+.2f}w({p['stock_ann_on_eq_pct']:+.2f}%/y; pure*w={p['pure_stk_contrib_pct']:.2f}%) "
                f"spot={p['exact_spot_tot_wan']:+.2f}w({p['exact_spot_ann_pct']:+.2f}%/y; IF={p['exact_spot_if_wan']:+.2f},IC={p['exact_spot_ic_wan']:+.2f}) "
                f"drag={p['exact_basis_drag_wan']:+.2f}w({p['exact_basis_drag_ann_pct']:+.2f}%/y) "
                f"net={p['tot_pnl_wan']:+.2f}w err={p['identity_err_wan']:+.4f}w"
            )

    print("\n=== TWO QUANTITATIVE LAWS VERIFICATION ===")
    print(json.dumps(laws, indent=2, ensure_ascii=False))

    print("\n=== CONDITIONAL SCALE AUDIT TRIGGER ===")
    print(json.dumps(scale_trigger, indent=2, ensure_ascii=False))

    print("\n=== V2.2 GATE GAPS (BT#2024 vs BT#2037 vs BT#2036 vs BT#2039 vs BT#2038) ===")
    spread_2024 = (
        max(records[x]["cagr"] for x in (2033, 2024, 2034))
        - min(records[x]["cagr"] for x in (2033, 2024, 2034))
        if all(x in records for x in (2033, 2024, 2034))
        else None
    )
    for rid, sp in [(2024, spread_2024), (2023, None), (2025, None), (2037, None), (2036, None), (2039, None), (2038, None)]:
        print(f"BT#{rid}: {json.dumps(evaluate_v22_gates(records[rid], sp))}")

    if pr254_audits:
        print("\n=== PR #254 REALIZED_PNL NAV CLOSURE ===")
        for rid, res in pr254_audits.items():
            nc = res["nav_closure"]
            fl = res["futures_leg_audit"]
            pf = nc["csv_4dp_rounding_proof"]
            print(
                f"BT#{rid}: fills={res['total_fills']} close={res['close_non_null']}/{res['close_count']} ({res['close_coverage_pct']}%) "
                f"open_null={res['open_null']}/{res['open_count']} ({res['open_null_pct']}%) | "
                f"dNAV={nc['actual_delta_nav_yuan']} rec={nc['reconstructed_delta_nav_csv_yuan']} "
                f"res={nc['residual_csv_yuan']}y({nc['residual_csv_bps']}bps) "
                f"unround={nc['residual_after_clean_unround_yuan']}y({nc['residual_after_clean_unround_bps']}bps) | "
                f"exceed_4dp={pf['days_exceeding_2sided_4dp_bound']}/{pf['total_trading_days_checked']} "
                f"clean_ep={pf['clean_closed_stock_episodes']}(max={pf['clean_closed_stock_max_abs_diff_yuan']}) | "
                f"IF={fl['legs']['IF']['leg_total_net_wan']}w(diff={fl['legs']['IF']['total_diff']}) "
                f"IC={fl['legs']['IC']['leg_total_net_wan']}w(diff={fl['legs']['IC']['total_diff']}) "
                f"fut_tot={fl['combined_fut_net_wan']}w vs log={fl['logs_fut_net_wan']}w"
            )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Analyze Study 24 PR #250 native post_neutralize E2E backtests.")
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--run-ids", type=int, nargs="+", default=DEFAULT_RUN_IDS)
    parser.add_argument("--check-pr254", action="store_true", help="Run PR #254 realized_pnl NAV closure on BT#2036/2037.")
    parser.add_argument("--pr254-run-ids", type=int, nargs="+", default=[2036, 2037])
    parser.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    parser.add_argument("--out-json", type=Path, default=None)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    study_guard = check_study_guard(args.study)
    factors = {fid: fetch_factor_eval(fid, args.study) for fid in (66253, 66259, 66260)}

    records: dict[int, dict[str, Any]] = {}
    for rid in args.run_ids:
        payload = fetch_show(rid, args.study)
        vol_lam = str(payload["summary"]["params"].get("vol_ortho_lambda_pct", ""))
        if rid in PR250_RUN_IDS and vol_lam != "0":
            raise AssertionError(f"Iron rule violation: PR #250 BT#{rid} has vol_ortho_lambda_pct={vol_lam} != 0")
        rec = extract_run_record(rid, args.study)
        rec["vol_ortho_lambda_pct"] = vol_lam
        records[rid] = rec

    for rid, rec in records.items():
        pair_id = PURE_STOCK_PAIR.get(rid)
        pure_cagr = records[pair_id]["cagr"] if pair_id in records else None
        rec["pnl_identity"] = compute_exact_pnl_identity(rec, pure_cagr, args.study)

    laws = verify_two_laws(records)
    scale_trigger = evaluate_scale_audit_trigger(records)

    pr254_audits: dict[int, dict[str, Any]] = {}
    if args.check_pr254:
        for rid in args.pr254_run_ids:
            pr254_audits[rid] = run_pr254_closure_for_run(rid, args.study, args.export_base)

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        out_payload = {
            "study_guard": study_guard,
            "factors": factors,
            "records": records,
            "laws": laws,
            "scale_trigger": scale_trigger,
            "pr254_audits": pr254_audits,
        }
        args.out_json.write_text(json.dumps(out_payload, indent=2, ensure_ascii=False), encoding="utf-8")

    print_report(study_guard, factors, records, laws, scale_trigger, pr254_audits)


if __name__ == "__main__":
    main()
