"""GP pool P0. Generate submission arguments, or analyze in-sample exports.

`command B EQ_ID LGBM_ID` prints JSON argv without submitting a backtest.
`analyze --arm B BT_ID EQ_ID LGBM_ID ... --out PATH` includes A and D by
default. Repeat with --offline against the same cache for local reproduction.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any

import pandas as pd
from analyze_v2_h32_4fut_im_ih_hedge import (
    IN_SAMPLE_START_DATE,
    audit_4fut_pr254_closure,
    load_or_fetch_4_index_bars,
    reconstruct_4fut_daily_ledger,
)
from analyze_v2_h35a_csi1000_dualpool_cm3 import (
    assert_no_forbidden_keys_or_oos,
    verify_task_snapshot,
)
from analyze_v2_h35b_dualpool_bucket_routing_cm3 import parse_dualpool_routing_log
from analyze_v2_h36a_dual_5d_arena_cm3 import (
    EXPECTED_H36A_MANIFEST_ID,
    H36A_MATRIX_SPECS,
    build_h36a_dualpool_bt_command,
)
from analyze_v2_stage1bc import parse_v2_logs
from v2_m2_intake_pipeline import fetch_study_json, validate_study_guard_payload
from v2_redteam_stress_suite import IN_SAMPLE_MAX_DATE, load_export_bundle

STUDY = 24
TAG = "gp_pool_p0"
BASELINES = {"A": (2619, 73654, 73655), "D": (2649, 74717, 74718)}
EXPERIMENTS = ("B", "C", "E")
CACHE = Path(__file__).resolve().parents[1] / "scratch" / TAG / "backtests"
SPEC = next(s for s in H36A_MATRIX_SPECS if s["key"] == "c1000_aug_ens__h65")
YEARS = tuple(str(y) for y in range(2019, 2025))


def build_command(arm: str, eq_id: int, lgbm_id: int) -> list[str]:
    if arm not in EXPERIMENTS or min(eq_id, lgbm_id) <= 0 or eq_id == lgbm_id:
        raise ValueError("Expected B, C or E and distinct positive signal IDs")
    cmd = build_h36a_dualpool_bt_command(
        study=STUDY,
        spec={**SPEC, "alpha_d": eq_id, "alpha_e": lgbm_id},
        run_name=f"{TAG}_{arm.lower()}_h65",
        tags=[TAG],
    )
    cmd[0] = "qsuite"
    cmd[cmd.index("--wait")] = "--no-wait"
    timeout = cmd.index("--wait-timeout-secs")
    del cmd[timeout:timeout + 2]
    return cmd


def validate_summary(
    summary: dict[str, Any], arm: str, ids: tuple[int, int, int], reference: dict[str, Any]
) -> None:
    """Require the H36b D engine inputs with only the two intended slot changes."""
    bt_id, eq_id, lgbm_id = ids
    expected = {
        "id": bt_id, "study_id": STUDY, "segment_seq": 1,
        "strategy_id": 26, "strategy_build_id": 60,
        "start_date": IN_SAMPLE_START_DATE, "end_date": IN_SAMPLE_MAX_DATE,
    }
    for key in ("params", "config", "plugin_sha256", "data_latest_date", "benchmark", "initial_cash"):
        expected[key] = reference[key]
    if arm in EXPERIMENTS:
        expected["name"] = f"{TAG}_{arm.lower()}_h65"
    for key, value in expected.items():
        if summary.get(key) != value:
            raise ValueError(f"BT#{bt_id} {arm} mismatched {key}")
    expected_slots = {
        "alpha": (72089, "linear"), "alpha_b": (72079, "linear"), "alpha_c": (72106, "linear"),
        "alpha_d": (eq_id, "linear"), "alpha_e": (lgbm_id, "lgbm"),
    }
    slots = {f["slot"]: (f["factor_id"], f["factor_kind"]) for f in summary["factor_bindings"]}
    if slots != expected_slots or len(summary["factor_bindings"]) != len(expected_slots):
        raise ValueError(f"BT#{bt_id} {arm} mismatched signal bindings")


def _check_live_inputs(runs: dict[str, tuple[int, int, int]]) -> None:
    payload = fetch_study_json(STUDY)
    validate_study_guard_payload(payload, STUDY)
    study = payload["study"]
    if study["ignore_discovery_watermark"] or study["holdout_policy"] != "rolling_continuation":
        raise ValueError("Study 24 holdout policy changed")
    # Resolve user-supplied IDs within the unlocked segment before any detail export.
    if runs.keys() - BASELINES.keys():
        query = ["qsuite", "backtest", "list", "--study", str(STUDY), "--segment", "1",
                 "--tag", TAG, "--limit", "100", "--json"]
        available = {
            (int(row["id"]), row["name"]) for row in json.loads(subprocess.check_output(query))["items"]
            if row["start_date"] == IN_SAMPLE_START_DATE and row["end_date"] == IN_SAMPLE_MAX_DATE
        }
        for arm in runs.keys() - BASELINES.keys():
            if (runs[arm][0], f"{TAG}_{arm.lower()}_h65") not in available:
                raise ValueError(f"Missing in-sample tagged P0 run for {arm}")


def pnl_attribution(ledger: pd.DataFrame, initial_cash: float) -> dict[str, dict[str, float]]:
    """Attribute each year's actual equity change using the same opening NAV for both legs."""
    out = {}
    for year, block in ledger.groupby(ledger["trade_date"].str[:4]):
        end = float(block["total_equity"].iloc[-1])
        total = end - initial_cash
        fut = float(block["fut_pnl_total"].sum())
        # Stocks are the residual of the net equity movement and the reconstructed futures ledger.
        out[year] = {
            "net_wan": round(total / 1e4, 8), "stock_net_wan": round((total - fut) / 1e4, 8),
            "fut_net_wan": round(fut / 1e4, 8),
            "stock_contribution_pct": round(100 * (total - fut) / initial_cash, 8),
            "fut_contribution_pct": round(100 * fut / initial_cash, 8),
        }
        initial_cash = end
    return out


def _run_metrics(
    exp: dict[str, Any], pos: pd.DataFrame, log: str, indices: pd.DataFrame
) -> dict[str, Any]:
    summary = exp["summary"]
    m = summary["metrics"]
    bt = summary["id"]
    tel = parse_v2_logs(log)
    routing = parse_dualpool_routing_log(log)
    if not routing or routing["mode"] != 1:
        raise ValueError(f"BT#{bt} missing dualpool routing")
    yearly = {str(y["year"]): 100 * y["total_return"] for y in m["yearly"]}
    if set(yearly) != set(YEARS):
        raise ValueError(f"BT#{bt} missing or unexpected years")

    ledger = reconstruct_4fut_daily_ledger(exp, pos, indices)
    audit = audit_4fut_pr254_closure(bt, exp, pos, ledger)
    initial_cash = float(summary["initial_cash"])
    net = (float(summary["final_equity"]) - initial_cash) / 1e4
    fut = float(ledger["fut_pnl_total"].sum()) / 1e4
    error = tel.stock_net_wan + tel.exact_spot_tot_wan + tel.exact_basis_drag_wan - net
    audit["pnl_identity_err_wan"] = round(error, 6)
    if (not audit["closed_fut_trades"] or audit["status"] != "PASS"
            or abs(audit["delta_nav_residual_bps"]) > 0.05 or abs(error) > 0.05
            or abs(fut - tel.fut_net_wan) > 0.05):
        raise ValueError(f"BT#{bt} failed accounting checks: {audit}")
    yearly_pnl = pnl_attribution(ledger, initial_cash)
    for year in YEARS:
        attr = yearly_pnl[year]
        error_pp = attr["stock_contribution_pct"] + attr["fut_contribution_pct"] - yearly[year]
        if abs(error_pp) > 1e-6:
            raise ValueError(f"BT#{bt} {year} return attribution error {error_pp} pp")

    return {
        "bt": bt, "task_id": summary["task_id"],
        "slots": {f["slot"]: f["factor_id"] for f in summary["factor_bindings"]},
        "cagr_pct": 100 * m["cagr"], "total_return_pct": 100 * m["total_return"],
        "mdd_pct": 100 * m["max_drawdown"], "sharpe": m["sharpe"], "calmar": m["calmar"],
        "stock_ann_to": tel.stock_ann_to, "fut_ann_to": tel.fut_ann_to,
        "net_wan": round(net, 8), "stock_net_wan": round(net - fut, 8), "fut_net_wan": round(fut, 8),
        "yearly_pct": yearly, "yearly_pnl": yearly_pnl,
        "rejected": m["reject_stats"]["total_rejected"],
        "liquidations": summary["liquidation_count"], "routing": routing, "pr254": audit,
    }


def contrast(rows: dict[str, dict[str, Any]], plus: str, minus: str) -> dict[str, Any]:
    """Apply paired differences (including D + A - B - C) before presentation rounding."""
    def delta(values: dict[str, float]) -> float:
        return round(sum(values[a] - values[b] for a, b in zip(plus, minus, strict=True)), 8)

    keys = ("cagr_pct", "total_return_pct", "mdd_pct", "sharpe", "calmar",
            "stock_ann_to", "fut_ann_to", "net_wan", "stock_net_wan", "fut_net_wan")
    return {
        **{k.replace("_pct", "_pp"): delta({a: r[k] for a, r in rows.items()}) for k in keys},
        "yearly_pp": {y: delta({a: r["yearly_pct"][y] for a, r in rows.items()}) for y in YEARS},
        "yearly_pnl": {
            y: {
                key.replace("_pct", "_pp"): delta({a: r["yearly_pnl"][y][key] for a, r in rows.items()})
                for key in rows[plus[0]]["yearly_pnl"][y]
            }
            for y in YEARS
        },
    }


def stock_weights(frame: pd.DataFrame) -> pd.Series:
    stocks = frame.loc[~frame["security_id"].str.endswith(".CCFX") & (frame["qty"] > 0)]
    weights = stocks.set_index(["trade_date", "security_id"])["weight"]
    if not weights.index.is_unique or weights.isna().any():
        raise ValueError("Duplicate or missing stock position weights")
    return weights


def holdings_diff(a: pd.Series, b: pd.Series) -> dict[str, Any]:
    """Daily stock-basket Jaccard and half of the L1 distance in NAV weights."""
    if set(a.index.levels[0]) != set(b.index.levels[0]):
        raise ValueError("Mismatched invested dates")
    left, right = a.align(b)
    intersection = (left.notna() & right.notna()).groupby(level=0).sum()
    union = left.groupby(level=0).size()
    jac = intersection / union
    distance = left.sub(right, fill_value=0).abs().groupby(level=0).sum() / 2
    return {
        "days": len(jac), "mean_jaccard": round(float(jac.mean()), 6),
        "min_jaccard": round(float(jac.min()), 6),
        "yearly_mean_jaccard": jac.groupby(jac.index.str[:4]).mean().round(6).to_dict(),
        "mean_half_abs_weight_diff_pct": round(100 * float(distance.mean()), 6),
    }


def analyze(arms: dict[str, tuple[int, int, int]], cache: Path, offline: bool) -> dict[str, Any]:
    if arms.keys() - set(EXPERIMENTS):
        raise ValueError("Only B, C and E can be supplied")
    runs = {**BASELINES, **arms}
    index_path = cache / "index.csv"
    if offline:
        # Existing project readers fetch missing files automatically. Require all inputs first.
        required = [index_path]
        for bt, _, _ in runs.values():
            files = ("export.json", "logs.txt", "positions.csv", "snapshot.json")
            required.extend(cache / f"bt_{bt}" / part for part in files)
        for filename in required:
            if not filename.is_file():
                raise FileNotFoundError(filename)
    else:
        _check_live_inputs(runs)

    indices = load_or_fetch_4_index_bars(STUDY, index_path)
    rows, positions = {}, {}
    for arm in ("D", "A", *sorted(arms)):
        bt, _, _ = runs[arm]
        folder = cache / f"bt_{bt}"
        exp, pos = load_export_bundle(bt, STUDY, cache)
        if arm == "D":
            reference = exp["summary"]
            days = [row["trade_date"] for row in exp["equity_curve"]]
        validate_summary(exp["summary"], arm, runs[arm], reference)
        if [row["trade_date"] for row in exp["equity_curve"]] != days:
            raise ValueError(f"BT#{bt} backtest dates differ from D")
        task_id = exp["summary"]["task_id"]
        snapshot = folder / "snapshot.json"
        if not offline:
            meta = verify_task_snapshot(task_id, expected_manifest_id=EXPECTED_H36A_MANIFEST_ID)
            snapshot.write_text(json.dumps(meta), encoding="utf-8")
        elif json.loads(snapshot.read_text(encoding="utf-8")) != {
            "task_id": str(task_id), "manifest_id": EXPECTED_H36A_MANIFEST_ID, "status": "completed"
        }:
            raise ValueError(f"BT#{bt} cached task mismatch")
        rows[arm] = _run_metrics(exp, pos, (folder / "logs.txt").read_text(encoding="utf-8"), indices)
        positions[arm] = stock_weights(pos)
        if len(positions[arm].index.levels[0]) != exp["summary"]["holdings_attribution"]["invested_days"]:
            raise ValueError(f"BT#{bt} stock position coverage mismatch")

    comparisons = {}
    for a, b in ("DB", "CA", "DE", "DA", "BA", "DC", "EB"):
        if a in rows and b in rows:
            comparisons[f"{a}-{b}"] = {
                **contrast(rows, a, b), "holdings": holdings_diff(positions[a], positions[b])
            }
    if "B" in rows and "C" in rows:
        comparisons["(D-B)-(C-A)"] = contrast(rows, "DA", "BC")
    result = {
        "study_id": STUDY, "segment": 1, "start_date": days[0], "end_date": days[-1],
        "manifest_id": EXPECTED_H36A_MANIFEST_ID, "strategy_build_id": reference["strategy_build_id"],
        "plugin_sha256": reference["plugin_sha256"], "params": reference["params"],
        "config": reference["config"], "runs": rows, "comparisons": comparisons,
        "industry_note": "行业历史时点口径待核",
    }
    assert_no_forbidden_keys_or_oos(result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    command = sub.add_parser("command")
    command.add_argument("arm", choices=EXPERIMENTS)
    command.add_argument("eq_id", type=int)
    command.add_argument("lgbm_id", type=int)
    analysis = sub.add_parser("analyze")
    analysis.add_argument("--arm", action="append", nargs=4, default=[],
                          metavar=("ARM", "BT_ID", "EQ_ID", "LGBM_ID"))
    analysis.add_argument("--cache", type=Path, default=CACHE)
    analysis.add_argument("--offline", action="store_true")
    analysis.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "command":
        print(json.dumps(build_command(args.arm, args.eq_id, args.lgbm_id)))
        return
    arms = {a: (int(bt), int(eq), int(lgbm)) for a, bt, eq, lgbm in args.arm}
    if len(arms) != len(args.arm):
        parser.error("Repeated arm")
    result = analyze(arms, args.cache, args.offline)
    data = json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(data + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
