"""Reproducible read-only acceptance verification script for QSuite Wave 2A (Alpha side).

Covers:
- Test Suite A (PR #255 — Study-level fee_bps=15.0 end-to-end penetration & accounting):
  - A1: Pre-flight CLI PATH / version, server build_id, protocol_version, auth role
  - A2: eval-backfill preview, single-factor F#54562 & F#59689 fee=15.0 inheritance,
        paired 0.0 vs 15.0 invariant check (<= 1e-6), accounting closure, exact
        margin_bps net-of-fee proof (delta == 15.000000 bps), and factor list sorting
  - A3: Controlled combine F#66277 (C#2960, fee=15.0) vs F#66262 (C#2880, fee=0.0)
        exact 35-field invariance, 9-horizon accounting reconciliation, and margin_bps proof
  - A4: Factor-set preview anti-double-deduction boundary probe (omitted vs 0.0 vs 35.0)
        and Study 22 read-only backward compatibility
- Test Suite B (PR #257 — research mining-arena create RBAC & official arena #4):
  - B1: RBAC 403 negative gates (mining-arena update/archive, llm-mine approve 999999)
        and invalid mining-arena create parameter rejections (400/422, zero side effects)
  - B2: FS#73 margin_bps net-of-fee calibration audit, official arena #4
        (`cn_a_sector_size_2018_2024`) exact persisted field assertions, and post-create
        self-edit / self-archive 403 verification

Strict safety & blind-state discipline:
- Read-only / deterministic 4xx-rejected commands ONLY (zero new evals, combines, or arenas).
- NEVER invokes `study seed`, `study advance`, `llm-mine propose`, or `eval-backfill --apply`.
- Explicit `--study 24` on Study 24 calls; read-only `factor list --study 22 --limit 2` only.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/verify_wave2a_alpha.py --out scratch/wave2a_verify_results.json
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import numpy as np

EXPECTED_SERVER_BUILD = "527cf16baf07-linux-x86_64"
EXPECTED_CLI_BUILD = "527cf16baf07-macos-aarch64"
EXPECTED_PROTOCOL = 50
STUDY_ID = 24
FS73_ID = 73
SINGLE_FACTORS = (54562, 59689)
OLD_COMBINE_FACTOR_ID = 66262
NEW_COMBINE_FACTOR_ID = 66277
OFFICIAL_ARENA_ID = 4
OFFICIAL_ARENA_NAME = "cn_a_sector_size_2018_2024"

INVARIANT_FIELDS_SINGLE = [
    "ic_mean",
    "rank_ic_mean",
    "rank_ic_1d",
    "rank_ic_5d",
    "rank_ic_10d",
    "rank_ic_20d",
    "rank_ic_ir_5d",
    "corr_vol",
    "corr_size",
    "corr_liq",
    "two_sided_turnover",
    "one_sided_turnover",
    "top5_one_sided_turnover",
    "top5_one_sided_turnover_5d",
    "top5_one_sided_turnover_10d",
    "top5_one_sided_turnover_20d",
    "top10_one_sided_turnover",
    "top10_one_sided_turnover_5d",
    "top10_one_sided_turnover_10d",
    "top10_one_sided_turnover_20d",
    "coverage",
    "tie_ratio",
    "rank_autocorr_1d",
    "ic_decay_5d",
]

INVARIANT_FIELDS_COMBINE = [
    *INVARIANT_FIELDS_SINGLE,
    "ic_ann_ir",
    "rank_ic_ir_1d",
    "rank_ic_ir_10d",
    "rank_ic_ir_20d",
    "rank_ic_ir_ann_1d",
    "rank_ic_ir_ann_5d",
    "rank_ic_ir_ann_10d",
    "rank_ic_ir_ann_20d",
    "monotonicity",
    "avg_long_count",
    "avg_pool_count",
]


def run_cli(args: list[str], retries: int = 3) -> tuple[int, str, str]:
    last_res: tuple[int, str, str] | None = None
    for attempt in range(retries):
        proc = subprocess.run(["qsuite", *args], check=False, capture_output=True, text=True)
        last_res = (proc.returncode, proc.stdout.strip(), proc.stderr.strip())
        if proc.returncode == 0 or attempt + 1 == retries:
            return last_res
        combined = (proc.stdout + proc.stderr).lower()
        if any(
            tok in combined
            for tok in (
                "forbidden_role",
                "invalid_request",
                "invalid_query",
                "invalid_argument",
                "conflict",
                '"status":400',
                '"status":403',
                '"status":409',
                '"status":422',
            )
        ):
            return last_res
        time.sleep(0.5 * (2**attempt))
    assert last_res is not None
    return last_res


def run_cli_json(args: list[str], retries: int = 3) -> Any:
    last_err = ""
    for attempt in range(retries):
        rc, out, err = run_cli([*args, "--json"], retries=1)
        if rc == 0:
            try:
                return json.loads(out)
            except json.JSONDecodeError as exc:
                last_err = f"JSONDecodeError: {exc}: {out[:200]}"
        else:
            last_err = f"rc={rc} stdout={out[:200]} stderr={err[:200]}"
        if attempt + 1 < retries:
            time.sleep(0.5 * (2**attempt))
    raise RuntimeError(f"qsuite {' '.join(args)} failed: {last_err}")


def parse_json_or_raw(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw": text}


def reconcile_eval_pair(e0: dict[str, Any], e15: dict[str, Any], inv_fields: list[str]) -> dict[str, Any]:
    diffs: dict[str, float] = {}
    for k in inv_fields:
        v0, v15 = e0.get(k), e15.get(k)
        if v0 is not None and v15 is not None:
            diffs[k] = abs(float(v0) - float(v15))
    max_inv_diff = max(diffs.values()) if diffs else 0.0

    days = int(e0["trading_days"])
    ls_delta = float(e0["ann_excess_return"]) - float(e15["ann_excess_return"])
    ls_lin_242 = float(e0["two_sided_turnover"]) * 0.0015 * 242.0
    day0_ann = 0.0015 / (days / 242.0)

    horizons: dict[str, dict[str, float]] = {
        "ls_1d": {
            "old": float(e0["ann_excess_return"]),
            "new": float(e15["ann_excess_return"]),
            "delta": ls_delta,
            "theory_linear_242": ls_lin_242,
            "residual_bps": (ls_delta - ls_lin_242) * 1e4,
            "day0_amortized_bps": day0_ann * 1e4,
        }
    }
    for pfx in ("top5", "top10"):
        for h in (1, 5, 10, 20):
            suf = "" if h == 1 else f"_{h}d"
            rk = f"{pfx}_ann_excess{suf}"
            tk = f"{pfx}_one_sided_turnover{suf}"
            if e0.get(rk) is None or e15.get(rk) is None:
                continue
            r0, r15, to = float(e0[rk]), float(e15[rk]), float(e0[tk])
            dr = r0 - r15
            th = to * 0.0030 * (242.0 / h)
            horizons[f"{pfx}_{h}d"] = {
                "old": r0,
                "new": r15,
                "delta": dr,
                "one_sided_turnover": to,
                "theory_linear_30bp_rt": th,
                "residual_bps": (dr - th) * 1e4,
            }

    margin_old = float(e0["margin_bps"])
    margin_new = float(e15["margin_bps"])
    return {
        "eval_id_0": int(e0["id"]),
        "eval_id_15": int(e15["id"]),
        "start_date": e0["start_date"],
        "end_date": e0["end_date"],
        "trading_days": days,
        "max_invariant_diff": max_inv_diff,
        "invariant_pass_le_1e6": max_inv_diff <= 1e-6,
        "margin_bps_old": margin_old,
        "margin_bps_new": margin_new,
        "margin_bps_delta": margin_old - margin_new,
        "margin_bps_exact_15": abs((margin_old - margin_new) - 15.0) <= 1e-6,
        "spread_ann_old": float(e0["top_bottom_spread_ann"]),
        "spread_ann_new": float(e15["top_bottom_spread_ann"]),
        "spread_ann_delta": float(e0["top_bottom_spread_ann"]) - float(e15["top_bottom_spread_ann"]),
        "monotonicity_old": float(e0["monotonicity"]),
        "monotonicity_new": float(e15["monotonicity"]),
        "ir_old": float(e0["ir"]),
        "ir_new": float(e15["ir"]),
        "fitness_old": float(e0["fitness"]),
        "fitness_new": float(e15["fitness"]),
        "horizons": horizons,
    }


def check_a1() -> dict[str, Any]:
    which_qsuite = shutil.which("qsuite")
    _, cli_ver, _ = run_cli(["--version"])
    local_bin = Path.home() / ".local/bin/qsuite"
    local_ver = subprocess.check_output([str(local_bin), "--version"], text=True).strip()
    whoami = run_cli_json(["auth", "whoami"])
    caps = run_cli_json(["capabilities"])
    study24 = run_cli_json(["study", "show", "--study", str(STUDY_ID)])

    passed = (
        which_qsuite == str(local_bin)
        and EXPECTED_CLI_BUILD in cli_ver
        and cli_ver == local_ver
        and caps.get("build_id") == EXPECTED_SERVER_BUILD
        and caps.get("protocol_version") == EXPECTED_PROTOCOL
        and whoami.get("role") == "research"
        and study24["study"]["fee_bps"] == 15.0
        and study24["study"]["current_segment_seq"] == 1
        and study24["study"]["segments"][1]["unlocked_at"] is None
    )
    return {
        "pass": passed,
        "which_qsuite": which_qsuite,
        "cli_version": cli_ver,
        "local_bin_version": local_ver,
        "whoami": whoami,
        "server_build_id": caps.get("build_id"),
        "protocol_version": caps.get("protocol_version"),
        "study24_fee_bps": study24["study"]["fee_bps"],
        "study24_segment_seq": study24["study"]["current_segment_seq"],
        "study24_seg2_unlocked_at": study24["study"]["segments"][1]["unlocked_at"],
    }


def check_a2() -> dict[str, Any]:
    backfill_all = run_cli_json(["factor", "eval-backfill", "--study", str(STUDY_ID), "--segment", "1", "--limit", "5"])
    backfill_expr = run_cli_json(
        ["factor", "eval-backfill", "--study", str(STUDY_ID), "--segment", "1", "--kind", "expr", "--limit", "5"]
    )
    backfill_lin = run_cli_json(
        ["factor", "eval-backfill", "--study", str(STUDY_ID), "--segment", "1", "--kind", "linear", "--limit", "5"]
    )

    factors_out: dict[str, Any] = {}
    for fid in SINGLE_FACTORS:
        sh = run_cli_json(["factor", "show", str(fid), "--study", str(STUDY_ID)])
        ev = sh.get("eval")
        assert ev is not None and ev["fee_bps"] == 15.0, f"F#{fid} missing Study 24 fee=15.0 eval"
        # Collect paired 0.0 vs 15.0 rolling slices on Study 24 config
        by_win: dict[tuple[str, str], dict[float, dict[str, Any]]] = {}
        for item in sh.get("evals") or []:
            if (
                item.get("benchmark") == "H00300.CSI"
                and item.get("neutralize") == "sector_size"
                and item.get("universe") == "all-stock"
            ):
                by_win.setdefault((item["start_date"], item["end_date"]), {})[float(item["fee_bps"])] = item
        paired_reports = [
            reconcile_eval_pair(v[0.0], v[15.0], INVARIANT_FIELDS_SINGLE)
            for _, v in sorted(by_win.items())
            if 0.0 in v and 15.0 in v
        ]
        factors_out[str(fid)] = {
            "name": sh["factor"]["name"],
            "field_groups": sh["factor"].get("field_groups"),
            "full_segment_eval_15": {
                "eval_id": ev["id"],
                "fee_bps": ev["fee_bps"],
                "start_date": ev["start_date"],
                "end_date": ev["end_date"],
                "two_sided_turnover": ev["two_sided_turnover"],
                "top5_one_sided_turnover_5d": ev["top5_one_sided_turnover_5d"],
                "ann_excess_return": ev["ann_excess_return"],
                "top5_ann_excess_5d": ev["top5_ann_excess_5d"],
                "top10_ann_excess_5d": ev["top10_ann_excess_5d"],
                "margin_bps": ev["margin_bps"],
                "rank_ic_5d": ev["rank_ic_5d"],
                "ir": ev["ir"],
                "fitness": ev["fitness"],
            },
            "paired_slice_count": len(paired_reports),
            "all_paired_invariants_pass": all(r["invariant_pass_le_1e6"] for r in paired_reports),
            "all_paired_margin_exact_15": all(r["margin_bps_exact_15"] for r in paired_reports),
            "paired_slices": paired_reports,
        }

    # Factor list sorting checks
    list_fitness = run_cli_json(
        ["factor", "list", "--study", str(STUDY_ID), "--kind", "expr", "--sort", "fitness", "--order", "desc", "--limit", "5"]
    )
    list_top5d = run_cli_json(
        [
            "factor",
            "list",
            "--study",
            str(STUDY_ID),
            "--kind",
            "expr",
            "--sort",
            "top5_ann_excess_5d",
            "--order",
            "desc",
            "--limit",
            "5",
        ]
    )
    rc_sort_bug, out_sort_bug, err_sort_bug = run_cli(
        [
            "factor",
            "list",
            "--study",
            str(STUDY_ID),
            "--kind",
            "expr",
            "--sort",
            "net_top5_excess_5d",
            "--order",
            "desc",
            "--limit",
            "5",
            "--json",
        ]
    )

    top2_fitness = [
        (it["factor"]["id"], (it.get("eval") or {}).get("fee_bps")) for it in list_fitness["items"][:2]
    ]
    top2_top5d = [
        (it["factor"]["id"], (it.get("eval") or {}).get("fee_bps")) for it in list_top5d["items"][:2]
    ]

    core_pass = (
        all(
            factors_out[str(fid)]["full_segment_eval_15"]["fee_bps"] == 15.0
            and factors_out[str(fid)]["paired_slice_count"] >= 1
            and factors_out[str(fid)]["all_paired_invariants_pass"]
            and factors_out[str(fid)]["all_paired_margin_exact_15"]
            for fid in SINGLE_FACTORS
        )
        and top2_fitness == [(54562, 15.0), (59689, 15.0)]
        and top2_top5d == [(54562, 15.0), (59689, 15.0)]
    )
    return {
        "core_pass": core_pass,
        "eval_backfill_preview": {
            "all": backfill_all,
            "expr": backfill_expr,
            "linear": backfill_lin,
            "observation_missing_before_zero_despite_30_fee0_linear": backfill_lin.get("missing_before") == 0,
        },
        "single_factors": factors_out,
        "list_sort_top2_fitness": top2_fitness,
        "list_sort_top2_top5_ann_excess_5d": top2_top5d,
        "sort_net_top5_excess_5d_mismatch": {
            "exit_code": rc_sort_bug,
            "response": parse_json_or_raw(out_sort_bug or err_sort_bug),
        },
    }


def check_a3() -> dict[str, Any]:
    f_old = run_cli_json(["factor", "show", str(OLD_COMBINE_FACTOR_ID), "--study", str(STUDY_ID)])
    f_new = run_cli_json(["factor", "show", str(NEW_COMBINE_FACTOR_ID), "--study", str(STUDY_ID)])
    e0, e15 = f_old["eval"], f_new["eval"]
    recon = reconcile_eval_pair(e0, e15, INVARIANT_FIELDS_COMBINE)

    cfg_orig = Path("configs/combines/v2_bl1_fs73_eqrank_pn_ss_lb60_s50.json").read_bytes()
    cfg_copy = Path("configs/combines/v2_w2a_accept_fs73_eqrank_pn_ss_lb60_s50_fee15.json").read_bytes()

    passed = (
        cfg_orig == cfg_copy
        and e0["fee_bps"] == 0.0
        and e15["fee_bps"] == 15.0
        and recon["invariant_pass_le_1e6"]
        and recon["margin_bps_exact_15"]
        and abs(recon["horizons"]["top5_5d"]["residual_bps"]) < 5.0
    )
    return {
        "pass": passed,
        "config_byte_identical": cfg_orig == cfg_copy,
        "old_factor_id": OLD_COMBINE_FACTOR_ID,
        "new_factor_id": NEW_COMBINE_FACTOR_ID,
        "old_fee_bps": e0["fee_bps"],
        "new_fee_bps": e15["fee_bps"],
        "reconciliation": recon,
    }


def check_a4() -> dict[str, Any]:
    probes: list[dict[str, Any]] = []
    for thr in (0.06, 0.07, 0.08, 0.09, 0.095):
        base = {
            "accepted_only": False,
            "max_discovery_end_date": "2024-12-31",
            "exclude_sources": ["manual"],
            "min_net_top5_excess_5d": thr,
        }
        r_def = run_cli_json(["factor-set", "preview", "--study", str(STUDY_ID), "--filter", json.dumps(base)])
        r_rt0 = run_cli_json(
            [
                "factor-set",
                "preview",
                "--study",
                str(STUDY_ID),
                "--filter",
                json.dumps({**base, "round_trip_cost_bps": 0.0}),
            ]
        )
        r_rt35 = run_cli_json(
            [
                "factor-set",
                "preview",
                "--study",
                str(STUDY_ID),
                "--filter",
                json.dumps({**base, "round_trip_cost_bps": 35.0}),
            ]
        )
        probes.append(
            {
                "threshold": thr,
                "omitted_selected": r_def["selected_count"],
                "rt0_selected": r_rt0["selected_count"],
                "rt35_selected": r_rt35["selected_count"],
            }
        )

    s22 = run_cli_json(["factor", "list", "--study", "22", "--limit", "2"])
    s22_fees = [(it["factor"]["id"], (it.get("eval") or {}).get("fee_bps")) for it in s22["items"]]

    default_matches_rt0 = all(p["omitted_selected"] == p["rt0_selected"] for p in probes)
    rt35_adds_extra_cost = any(p["threshold"] == 0.08 and p["omitted_selected"] >= 1 and p["rt35_selected"] == 0 for p in probes)
    s22_ok = s22["total"] > 0 and all(fee == 0.0 for _, fee in s22_fees)

    return {
        "pass": default_matches_rt0 and s22_ok,
        "default_matches_rt0_no_double_deduction": default_matches_rt0,
        "explicit_rt35_stacks_additional_cost": rt35_adds_extra_cost,
        "threshold_probes": probes,
        "study22_backward_compat": {"total": s22["total"], "sample_fees": s22_fees, "pass": s22_ok},
    }


def check_b1() -> dict[str, Any]:
    before = run_cli_json(["mining-arena", "list"])
    count_before = int(before["total"])

    rbac_cases = [
        ("update_2_desc", ["mining-arena", "update", "2", "--description", "rbac_test", "--json"]),
        ("update_2_archived", ["mining-arena", "update", "2", "--status", "archived", "--json"]),
        ("archive_2", ["mining-arena", "archive", "2", "--json"]),
        ("llm_mine_approve_999999", ["llm-mine", "approve", "999999", "--json"]),
    ]
    rbac_results = []
    for label, cmd in rbac_cases:
        rc, out, err = run_cli(cmd)
        payload = parse_json_or_raw(out or err)
        status = (payload.get("error") or {}).get("status") if isinstance(payload, dict) else None
        code = (payload.get("error") or {}).get("code") if isinstance(payload, dict) else None
        rbac_results.append(
            {
                "case": label,
                "exit_code": rc,
                "http_status": status,
                "error_code": code,
                "pass": rc != 0 and status == 403 and code == "forbidden_role",
            }
        )

    base_create = [
        "mining-arena",
        "create",
        "--market",
        "cn_a",
        "--universe",
        "all-stock",
        "--benchmark",
        "H00300.CSI",
        "--bar-interval",
        "1d",
        "--neutralize",
        "sector_size",
        "--exec-price",
        "open",
        "--min-list-days",
        "60",
    ]
    invalid_cases = [
        (
            "end_lt_start",
            [
                *base_create,
                "--name",
                "w2a_invalid_dates_recheck",
                "--fee-bps",
                "15",
                "--start-date",
                "2024-12-31",
                "--end-date",
                "2018-01-02",
                "--json",
            ],
        ),
        (
            "negative_fee_bps",
            [
                *base_create,
                "--name",
                "w2a_invalid_fee_recheck",
                "--fee-bps=-1",
                "--start-date",
                "2018-01-02",
                "--end-date",
                "2024-12-31",
                "--json",
            ],
        ),
        (
            "zero_max_turnover",
            [
                *base_create,
                "--name",
                "w2a_invalid_to_recheck",
                "--fee-bps",
                "15",
                "--start-date",
                "2018-01-02",
                "--end-date",
                "2024-12-31",
                "--max-turnover",
                "0",
                "--json",
            ],
        ),
    ]
    invalid_results = []
    for label, cmd in invalid_cases:
        rc, out, err = run_cli(cmd)
        payload = parse_json_or_raw(out or err)
        status = (payload.get("error") or {}).get("status") if isinstance(payload, dict) else None
        invalid_results.append(
            {
                "case": label,
                "exit_code": rc,
                "http_status": status,
                "response": payload,
                "pass": rc != 0 and status in (400, 422),
            }
        )

    after = run_cli_json(["mining-arena", "list"])
    count_after = int(after["total"])
    passed = (
        count_before == count_after
        and all(r["pass"] for r in rbac_results)
        and all(r["pass"] for r in invalid_results)
    )
    return {
        "pass": passed,
        "arena_count_before": count_before,
        "arena_count_after": count_after,
        "rbac_results": rbac_results,
        "invalid_param_results": invalid_results,
    }


def check_b2() -> dict[str, Any]:
    fs73 = run_cli_json(["factor-set", "show", str(FS73_ID), "--study", str(STUDY_ID)])
    items = fs73["items"]
    gross_m = np.array([float(it["margin_bps"]) for it in items], dtype=float)
    net15_m = gross_m - 15.0
    to_2s = np.array([float(it["two_sided_turnover"]) for it in items], dtype=float)
    ac_1d = np.array([float(it["rank_autocorr_1d"]) for it in items], dtype=float)

    calib = {
        "n_factors": len(items),
        "gross_quantiles": {f"p{q}": float(np.percentile(gross_m, q)) for q in (0, 5, 10, 25, 50, 75, 100)},
        "net15_quantiles": {f"p{q}": float(np.percentile(net15_m, q)) for q in (0, 5, 10, 25, 50, 75, 100)},
        "pass_rate_min_margin_5": float(np.mean(net15_m >= 5.0)),
        "pass_rate_min_margin_1": float(np.mean(net15_m >= 1.0)),
        "pass_rate_min_margin_0": float(np.mean(net15_m >= 0.0)),
        "pass_rate_min_margin_null": 1.0,
        "pass_rate_max_turnover_035": float(np.mean(to_2s <= 0.35)),
        "pass_rate_min_autocorr_075": float(np.mean(ac_1d >= 0.75)),
    }

    show4 = run_cli_json(["mining-arena", "show", str(OFFICIAL_ARENA_ID)])
    a = show4["arena"]
    expected = {
        "id": OFFICIAL_ARENA_ID,
        "name": OFFICIAL_ARENA_NAME,
        "market": "cn_a",
        "universe": "all-stock",
        "benchmark": "H00300.CSI",
        "bar_interval": "1d",
        "neutralize": "sector_size",
        "exec_price": "open",
        "min_list_days": 60,
        "fee_bps": 15.0,
        "start_date": "2018-01-02",
        "end_date": "2024-12-31",
        "max_two_sided_turnover": 0.35,
        "min_rank_autocorr_1d": 0.75,
        "min_margin_bps": None,
        "status": "active",
    }
    field_matches = {k: (a.get(k) == v) for k, v in expected.items()}

    rc_upd, out_upd, err_upd = run_cli(
        ["mining-arena", "update", str(OFFICIAL_ARENA_ID), "--description", "self_edit_should_fail", "--json"]
    )
    rc_arc, out_arc, err_arc = run_cli(["mining-arena", "archive", str(OFFICIAL_ARENA_ID), "--json"])
    upd_json = parse_json_or_raw(out_upd or err_upd)
    arc_json = parse_json_or_raw(out_arc or err_arc)
    self_edit_403 = rc_upd != 0 and (upd_json.get("error") or {}).get("status") == 403
    self_archive_403 = rc_arc != 0 and (arc_json.get("error") or {}).get("status") == 403

    return {
        "pass": all(field_matches.values()) and self_edit_403 and self_archive_403,
        "fs73_calibration": calib,
        "arena": a,
        "field_matches": field_matches,
        "self_edit_403": {"pass": self_edit_403, "exit_code": rc_upd, "response": upd_json},
        "self_archive_403": {"pass": self_archive_403, "exit_code": rc_arc, "response": arc_json},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify QSuite Wave 2A Alpha-side acceptance gates (read-only).")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output path (e.g. scratch/wave2a.json)")
    args = parser.parse_args()

    results = {
        "A1_preflight": check_a1(),
        "A2_single_factor_fee15": check_a2(),
        "A3_combine_fee15_vs_66262": check_a3(),
        "A4_factorset_and_study22": check_a4(),
        "B1_rbac_and_param_validation": check_b1(),
        "B2_calibration_and_arena4": check_b2(),
    }

    summary = {
        "A1": results["A1_preflight"]["pass"],
        "A2_core": results["A2_single_factor_fee15"]["core_pass"],
        "A3": results["A3_combine_fee15_vs_66262"]["pass"],
        "A4": results["A4_factorset_and_study22"]["pass"],
        "B1": results["B1_rbac_and_param_validation"]["pass"],
        "B2": results["B2_calibration_and_arena4"]["pass"],
    }
    results["summary"] = summary

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(json.dumps(summary, indent=2))
    if not all(summary.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
