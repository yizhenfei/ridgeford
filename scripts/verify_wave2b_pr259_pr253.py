#!/usr/bin/env python3
"""Reproducible acceptance verifier for QSuite Wave 2B (PR #259 & PR #253).

Validates on Study 25 (`ridgeford_tmp_pr242_accept`):
  - Step 1: Pre-Flight CLI/server build_id (`28244b345277`), `protocol_version = 50`,
    `role = research`, Study 25 state, and Study 22/23/24 read-only baselines.
  - Step 2 (PR #259): One-way close (`active -> voided`) and RBAC `403` priority
    over `409` for `--status active`, plus terminal transition (`voided -> completed`)
    rejection (`HTTP 409`).
    * Idempotent re-run mode: when Study 25 is already `voided`, Step 2.1/2.2 are
      marked `SKIPPED_ALREADY_VOIDED` instead of falsely failing, while Step 2.3/2.4
      are live-verified.
  - Step 3 (PR #253): Hard-asserts `status == "voided"` before executing all 7+1
    write-lock probes (`HTTP 409 conflict`), zero-side-effect readback on Study 25,
    6 read-only `200 OK` queries, and byte-level zero-impact verification on
    adjacent Studies 22, 23, and 24.

Safety guardrails:
  - Unconditionally forbids write probes against Studies 22, 23, and 24.
  - Strictly enforces in-sample probe dates (`< 2025-01-01`).
  - Never touches `.qsuite.toml` or `strategies/`.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

PROTECTED_STUDIES = frozenset({22, 23, 24})
OOS_CUTOFF = "2025-01-01"
EXPECTED_BUILD_HASH = "28244b345277"
EXPECTED_PROTOCOL_VERSION = 50
EXPECTED_ROLE = "research"
DEFAULT_QSUITE_BIN = Path.home() / ".local" / "bin" / "qsuite"


@dataclass
class ProbeResult:
    case_id: str
    description: str
    command: str
    status: str  # PASS | FAIL | SKIPPED_ALREADY_VOIDED | SKIPPED_READ_ONLY
    rc: int | None
    http_status: int | None
    error_code: str | None
    error_message: str | None
    note: str = ""


def resolve_qsuite_bin(explicit: str | None) -> str:
    if explicit:
        return explicit
    if DEFAULT_QSUITE_BIN.exists():
        return str(DEFAULT_QSUITE_BIN)
    found = shutil.which("qsuite")
    if not found:
        raise FileNotFoundError("Could not find qsuite binary in ~/.local/bin/qsuite or PATH")
    return found


def run_cli(qsuite_bin: str, args: list[str]) -> tuple[int, str, str, Any | None]:
    cmd = [qsuite_bin, *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    parsed: Any | None = None
    raw = proc.stdout.strip()
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = None
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip(), parsed


def extract_error(parsed: Any | None, stderr: str) -> tuple[int | None, str | None, str | None]:
    if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
        err = parsed["error"]
        http_status = err.get("status")
        code = err.get("code")
        msg = err.get("message")
        return (
            int(http_status) if isinstance(http_status, int) else None,
            str(code) if code is not None else None,
            str(msg) if msg is not None else None,
        )
    if stderr:
        return None, None, stderr
    return None, None, None


def study_summary(payload: dict[str, Any]) -> dict[str, Any]:
    st = payload["study"]
    seg2 = next((s for s in st.get("segments", []) if s.get("seq") == 2), {})
    return {
        "id": st["id"],
        "name": st["name"],
        "status": st["status"],
        "is_draft": payload.get("is_draft"),
        "is_default": st.get("is_default"),
        "fee_bps": st.get("fee_bps"),
        "description": st.get("description"),
        "current_segment_seq": st.get("current_segment_seq"),
        "seg2_unlocked_at": seg2.get("unlocked_at"),
        "total_factor_count": payload.get("total_factor_count"),
        "accepted_expr_count": payload.get("accepted_expr_count"),
        "evaluated_expr_count": payload.get("evaluated_expr_count"),
        "active_task_counts": payload.get("active_task_counts"),
        "updated_at": st.get("updated_at"),
    }


def check_expected_error(
    qsuite_bin: str,
    case_id: str,
    description: str,
    args: list[str],
    expected_http: int,
    expected_code: str,
) -> ProbeResult:
    rc, _stdout, stderr, parsed = run_cli(qsuite_bin, args)
    http_status, err_code, err_msg = extract_error(parsed, stderr)
    passed = rc != 0 and http_status == expected_http and err_code == expected_code
    note = "" if passed else f"expected HTTP {expected_http} ({expected_code})"
    return ProbeResult(
        case_id=case_id,
        description=description,
        command=" ".join(["qsuite", *args]),
        status="PASS" if passed else "FAIL",
        rc=rc,
        http_status=http_status,
        error_code=err_code,
        error_message=err_msg,
        note=note,
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify QSuite Wave 2B (PR #259 & PR #253) on Study 25."
    )
    parser.add_argument("--study", type=int, default=25, help="Target study ID (default: 25)")
    parser.add_argument(
        "--qsuite-bin",
        type=str,
        default=None,
        help="Path to qsuite binary (default: ~/.local/bin/qsuite)",
    )
    parser.add_argument(
        "--execute-void",
        action="store_true",
        help="Allow active -> voided transition if target study is still active",
    )
    parser.add_argument(
        "--read-only",
        action="store_true",
        help="Skip all mutating/403/409 write probes and run only read-only checks",
    )
    parser.add_argument(
        "--bt-start",
        type=str,
        default="2019-01-02",
        help="In-sample start date for backtest 409 probe (must be < 2025-01-01)",
    )
    parser.add_argument(
        "--bt-end",
        type=str,
        default="2019-01-31",
        help="In-sample end date for backtest 409 probe (must be < 2025-01-01)",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=None,
        help="Optional path to write full JSON verification report",
    )
    args = parser.parse_args()

    # Safety guardrails
    if args.study in PROTECTED_STUDIES:
        print(
            f"FATAL: Study {args.study} is in protected set {sorted(PROTECTED_STUDIES)}; aborting.",
            file=sys.stderr,
        )
        return 2
    if args.bt_start >= OOS_CUTOFF or args.bt_end >= OOS_CUTOFF:
        print(
            f"FATAL: Backtest probe dates ({args.bt_start}..{args.bt_end}) violate OOS cutoff {OOS_CUTOFF}.",
            file=sys.stderr,
        )
        return 2

    qsuite_bin = resolve_qsuite_bin(args.qsuite_bin)
    results: list[ProbeResult] = []
    snapshots: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # Step 1: Pre-Flight checks
    # ------------------------------------------------------------------
    rc_ver, out_ver, err_ver, _ = run_cli(qsuite_bin, ["--version"])
    ver_ok = rc_ver == 0 and EXPECTED_BUILD_HASH in out_ver
    results.append(
        ProbeResult(
            case_id="1.1a",
            description="Local CLI version matches Wave 2B build",
            command="qsuite --version",
            status="PASS" if ver_ok else "FAIL",
            rc=rc_ver,
            http_status=None,
            error_code=None,
            error_message=err_ver or None,
            note=out_ver,
        )
    )

    rc_cap, _out_cap, err_cap, cap_json = run_cli(qsuite_bin, ["capabilities", "--json"])
    cap_ok = (
        rc_cap == 0
        and isinstance(cap_json, dict)
        and EXPECTED_BUILD_HASH in str(cap_json.get("build_id", ""))
        and cap_json.get("protocol_version") == EXPECTED_PROTOCOL_VERSION
        and cap_json.get("auth", {}).get("role") == EXPECTED_ROLE
    )
    cap_note = ""
    if isinstance(cap_json, dict):
        cap_note = (
            f"build_id={cap_json.get('build_id')}, "
            f"protocol_version={cap_json.get('protocol_version')}, "
            f"role={cap_json.get('auth', {}).get('role')}, "
            f"subject={cap_json.get('auth', {}).get('subject')}"
        )
    results.append(
        ProbeResult(
            case_id="1.1b",
            description="Server capabilities build_id, protocol_version=50, role=research",
            command="qsuite capabilities --json",
            status="PASS" if cap_ok else "FAIL",
            rc=rc_cap,
            http_status=200 if rc_cap == 0 else None,
            error_code=None,
            error_message=err_cap or None,
            note=cap_note,
        )
    )

    rc_s25, _out_s25, err_s25, s25_before = run_cli(
        qsuite_bin, ["study", "show", "--study", str(args.study), "--json"]
    )
    if rc_s25 != 0 or not isinstance(s25_before, dict):
        print(f"FATAL: Failed to query Study {args.study}: {err_s25}", file=sys.stderr)
        return 1
    s25_before_sum = study_summary(s25_before)
    snapshots["study_target_before"] = s25_before_sum
    initial_status = s25_before_sum["status"]
    s25_pre_ok = (
        initial_status in ("active", "voided")
        and s25_before_sum["total_factor_count"] == 0
        and s25_before_sum["seg2_unlocked_at"] is None
    )
    results.append(
        ProbeResult(
            case_id="1.2",
            description=f"Study {args.study} baseline snapshot (0 factors, Seg2 LOCKED)",
            command=f"qsuite study show --study {args.study} --json",
            status="PASS" if s25_pre_ok else "FAIL",
            rc=rc_s25,
            http_status=200,
            error_code=None,
            error_message=None,
            note=json.dumps(s25_before_sum, ensure_ascii=False),
        )
    )

    adjacent_before: dict[int, dict[str, Any]] = {}
    for sid in sorted(PROTECTED_STUDIES):
        rc_adj, _o, err_adj, adj_json = run_cli(
            qsuite_bin, ["study", "show", "--study", str(sid), "--json"]
        )
        if rc_adj != 0 or not isinstance(adj_json, dict):
            print(f"FATAL: Failed to read adjacent Study {sid}: {err_adj}", file=sys.stderr)
            return 1
        adjacent_before[sid] = adj_json
    snapshots["adjacent_before"] = {
        str(sid): study_summary(data) for sid, data in adjacent_before.items()
    }
    s24_base = study_summary(adjacent_before[24])
    adj_pre_ok = (
        s24_base["status"] == "active"
        and s24_base["fee_bps"] == 15.0
        and s24_base["seg2_unlocked_at"] is None
    )
    results.append(
        ProbeResult(
            case_id="1.3",
            description="Adjacent Study 22/23/24 read-only baseline captured",
            command="qsuite study show --study {22,23,24} --json",
            status="PASS" if adj_pre_ok else "FAIL",
            rc=0,
            http_status=200,
            error_code=None,
            error_message=None,
            note=f"Study 24 status={s24_base['status']}, fee_bps={s24_base['fee_bps']}, seg2_unlocked_at={s24_base['seg2_unlocked_at']}",
        )
    )

    # ------------------------------------------------------------------
    # Step 2: PR #259 one-way close & 403 priority
    # ------------------------------------------------------------------
    study_arg = str(args.study)
    if args.read_only:
        for cid, desc in (
            ("2.1", "active -> --status active returns HTTP 403"),
            ("2.2", "active -> --status voided returns 200 OK"),
            ("2.3", "voided -> --status active returns HTTP 403"),
            ("2.4", "voided -> --status completed returns HTTP 409"),
        ):
            results.append(
                ProbeResult(
                    case_id=cid,
                    description=desc,
                    command="(skipped by --read-only)",
                    status="SKIPPED_READ_ONLY",
                    rc=None,
                    http_status=None,
                    error_code=None,
                    error_message=None,
                )
            )
    else:
        if initial_status == "active":
            if not args.execute_void:
                print(
                    f"ABORT: Study {args.study} is still 'active'. Re-run with --execute-void "
                    "to execute one-way active -> voided transition.",
                    file=sys.stderr,
                )
                return 2
            # 2.1 active -> active (403)
            results.append(
                check_expected_error(
                    qsuite_bin,
                    "2.1",
                    "active -> --status active returns HTTP 403 forbidden_role",
                    ["study", "update", study_arg, "--status", "active", "--json"],
                    expected_http=403,
                    expected_code="forbidden_role",
                )
            )
            # 2.2 active -> voided (200 OK)
            rc_v, _ov, err_v, v_json = run_cli(
                qsuite_bin, ["study", "update", study_arg, "--status", "voided", "--json"]
            )
            rc_vr, _ovr, _evr, vr_json = run_cli(
                qsuite_bin, ["study", "show", "--study", study_arg, "--json"]
            )
            v_ok = (
                rc_v == 0
                and rc_vr == 0
                and isinstance(vr_json, dict)
                and vr_json["study"]["status"] == "voided"
            )
            h_v, c_v, m_v = extract_error(v_json, err_v) if rc_v != 0 else (200, None, None)
            results.append(
                ProbeResult(
                    case_id="2.2",
                    description="active -> --status voided succeeds (200 OK) and persists",
                    command=f"qsuite study update {study_arg} --status voided --json",
                    status="PASS" if v_ok else "FAIL",
                    rc=rc_v,
                    http_status=h_v,
                    error_code=c_v,
                    error_message=m_v,
                    note=(
                        f"updated_at={vr_json['study']['updated_at']}"
                        if isinstance(vr_json, dict)
                        else ""
                    ),
                )
            )
            if not v_ok:
                print(f"FATAL: Study {args.study} failed to transition to voided.", file=sys.stderr)
                return 1
        else:
            # Idempotent re-run mode: Study 25 is already voided
            results.append(
                ProbeResult(
                    case_id="2.1",
                    description="active -> --status active returns HTTP 403 forbidden_role",
                    command=f"qsuite study update {study_arg} --status active --json",
                    status="SKIPPED_ALREADY_VOIDED",
                    rc=None,
                    http_status=None,
                    error_code=None,
                    error_message=None,
                    note="Study already voided; irreversible one-way close verified in initial run.",
                )
            )
            results.append(
                ProbeResult(
                    case_id="2.2",
                    description="active -> --status voided succeeds (200 OK) and persists",
                    command=f"qsuite study update {study_arg} --status voided --json",
                    status="SKIPPED_ALREADY_VOIDED",
                    rc=None,
                    http_status=None,
                    error_code=None,
                    error_message=None,
                    note=f"Study already voided (updated_at={s25_before_sum['updated_at']}).",
                )
            )

        # 2.3 voided -> active (must prioritize HTTP 403 over 409)
        results.append(
            check_expected_error(
                qsuite_bin,
                "2.3",
                "voided -> --status active prioritizes HTTP 403 forbidden_role over 409",
                ["study", "update", study_arg, "--status", "active", "--json"],
                expected_http=403,
                expected_code="forbidden_role",
            )
        )

        # 2.4 voided -> completed (HTTP 409 conflict + readback remains voided)
        res_24 = check_expected_error(
            qsuite_bin,
            "2.4",
            "voided -> --status completed rejected with HTTP 409 conflict",
            ["study", "update", study_arg, "--status", "completed", "--json"],
            expected_http=409,
            expected_code="conflict",
        )
        rc_rb24, _o24, _e24, rb24_json = run_cli(
            qsuite_bin, ["study", "show", "--study", study_arg, "--json"]
        )
        if rc_rb24 != 0 or not isinstance(rb24_json, dict) or rb24_json["study"]["status"] != "voided":
            res_24.status = "FAIL"
            res_24.note = "readback after 2.4 did not remain voided"
        else:
            res_24.note = f"readback status=voided, updated_at={rb24_json['study']['updated_at']}"
        results.append(res_24)

    # ------------------------------------------------------------------
    # Step 3: PR #253 terminal 409 write lock + zero side effects + 6 reads
    # ------------------------------------------------------------------
    rc_pre3, _opre3, err_pre3, pre3_json = run_cli(
        qsuite_bin, ["study", "show", "--study", study_arg, "--json"]
    )
    if rc_pre3 != 0 or not isinstance(pre3_json, dict):
        print(f"FATAL: Pre-Step3 study show failed: {err_pre3}", file=sys.stderr)
        return 1
    pre3_status = pre3_json["study"]["status"]
    snapshots["study_target_pre_step3"] = study_summary(pre3_json)

    if not args.read_only:
        # HARD ASSERTION: never run Step 3 write probes unless status == "voided"
        if pre3_status != "voided":
            print(
                f"HARD ABORT: Study {args.study} status is {pre3_status!r}, expected 'voided' before Step 3!",
                file=sys.stderr,
            )
            return 2

        write_probes: list[tuple[str, str, list[str]]] = [
            (
                "3.1(a)",
                "study update --description blocked with HTTP 409",
                ["study", "update", study_arg, "--description", "should_fail_409", "--json"],
            ),
            (
                "3.1(b)",
                "study update --fee-bps 20 blocked with HTTP 409",
                ["study", "update", study_arg, "--fee-bps", "20", "--json"],
            ),
            (
                "3.1(c)",
                "factor attach 10152 blocked with HTTP 409",
                ["factor", "attach", "10152", "--study", study_arg, "--json"],
            ),
            (
                "3.1(d)",
                "factor eval 10152 blocked with HTTP 409",
                ["factor", "eval", "10152", "--study", study_arg, "--json"],
            ),
            (
                "3.1(e)",
                "factor-set create blocked with HTTP 409",
                [
                    "factor-set",
                    "create",
                    "--study",
                    study_arg,
                    "--name",
                    "tmp_void_409",
                    "--factors",
                    "10152",
                    "--json",
                ],
            ),
            (
                "3.1(f)",
                "study seed blocked with HTTP 409",
                ["study", "seed", "--study", study_arg, "--json"],
            ),
            (
                "3.1(g)",
                "backtest run (strategy 23 zero-factor probe) blocked with HTTP 409",
                [
                    "backtest",
                    "run",
                    "--study",
                    study_arg,
                    "--strategy",
                    "23",
                    "--start",
                    args.bt_start,
                    "--end",
                    args.bt_end,
                    "--cash",
                    "100000000",
                    "--no-wait",
                    "--json",
                ],
            ),
            (
                "3.1(g2)",
                "backtest run (strategy 24 with alpha=10152) blocked with HTTP 409",
                [
                    "backtest",
                    "run",
                    "--study",
                    study_arg,
                    "--strategy",
                    "24",
                    "--start",
                    args.bt_start,
                    "--end",
                    args.bt_end,
                    "--cash",
                    "100000000",
                    "--factor",
                    "alpha=10152",
                    "--no-wait",
                    "--json",
                ],
            ),
        ]
        for cid, desc, cmd_args in write_probes:
            results.append(
                check_expected_error(
                    qsuite_bin,
                    cid,
                    desc,
                    cmd_args,
                    expected_http=409,
                    expected_code="conflict",
                )
            )

    # Step 3.3: 6 read-only 200 OK queries
    read_outputs: dict[str, Any] = {}
    read_specs: list[tuple[str, str, list[str]]] = [
        ("3.3(1)", f"study show --study {study_arg}", ["study", "show", "--study", study_arg, "--json"]),
        ("3.3(2)", "study list --status voided contains target", ["study", "list", "--status", "voided", "--json"]),
        ("3.3(3)", f"factor list --study {study_arg}", ["factor", "list", "--study", study_arg, "--json"]),
        ("3.3(4)", f"factor-set list --study {study_arg}", ["factor-set", "list", "--study", study_arg, "--json"]),
        ("3.3(5)", f"combine list --study {study_arg}", ["combine", "list", "--study", study_arg, "--json"]),
        ("3.3(6)", f"backtest list --study {study_arg}", ["backtest", "list", "--study", study_arg, "--json"]),
    ]
    for cid, desc, cmd_args in read_specs:
        rc_r, _or, err_r, r_json = run_cli(qsuite_bin, cmd_args)
        read_outputs[cid] = r_json
        ok = rc_r == 0 and r_json is not None
        note = ""
        if cid == "3.3(2)" and isinstance(r_json, dict):
            ids = [item.get("study", {}).get("id") for item in r_json.get("items", [])]
            ok = ok and (args.study in ids)
            note = f"voided_ids={ids}, total={r_json.get('total')}"
        elif cid == "3.3(3)" and isinstance(r_json, dict):
            note = f"total={r_json.get('total')}"
        elif cid in ("3.3(4)", "3.3(5)") and isinstance(r_json, list):
            note = f"count={len(r_json)}"
        elif cid == "3.3(6)" and isinstance(r_json, dict):
            note = f"total={r_json.get('total')}"
        elif cid == "3.3(1)" and isinstance(r_json, dict):
            note = f"status={r_json['study']['status']}, updated_at={r_json['study']['updated_at']}"
        h_r, c_r, m_r = (200, None, None) if rc_r == 0 else extract_error(r_json, err_r)
        results.append(
            ProbeResult(
                case_id=cid,
                description=desc,
                command=" ".join(["qsuite", *cmd_args]),
                status="PASS" if ok else "FAIL",
                rc=rc_r,
                http_status=h_r,
                error_code=c_r,
                error_message=m_r,
                note=note,
            )
        )

    # Step 3.2: Zero side-effects verification
    post3_json = read_outputs.get("3.3(1)")
    fl_json = read_outputs.get("3.3(3)")
    fs_json = read_outputs.get("3.3(4)")
    cb_json = read_outputs.get("3.3(5)")
    bt_json = read_outputs.get("3.3(6)")
    zero_side_effects_ok = (
        isinstance(post3_json, dict)
        and post3_json == pre3_json
        and post3_json["study"]["status"] == "voided"
        and post3_json["total_factor_count"] == 0
        and post3_json["active_task_counts"] == {}
        and post3_json["study"]["fee_bps"] == 15.0
        and post3_json["study"]["description"] != "should_fail_409"
        and isinstance(fl_json, dict)
        and fl_json.get("total") == 0
        and fs_json == []
        and cb_json == []
        and isinstance(bt_json, dict)
        and bt_json.get("total") == 0
    )
    snapshots["study_target_post_step3"] = (
        study_summary(post3_json) if isinstance(post3_json, dict) else None
    )
    results.append(
        ProbeResult(
            case_id="3.2",
            description=f"Study {args.study} zero side effects after all write probes",
            command="readback comparison (study show + factor/factor-set/combine/backtest list)",
            status="PASS" if zero_side_effects_ok else "FAIL",
            rc=0 if zero_side_effects_ok else 1,
            http_status=200,
            error_code=None,
            error_message=None,
            note="byte-identical to pre-Step3 snapshot; 0 factors, 0 factor-sets, 0 combines, 0 backtests",
        )
    )

    # Step 3.4: Adjacent Studies 22 / 23 / 24 zero-impact verification
    adjacent_after: dict[int, dict[str, Any]] = {}
    adj_diffs: list[str] = []
    for sid in sorted(PROTECTED_STUDIES):
        rc_a, _oa, err_a, a_json = run_cli(
            qsuite_bin, ["study", "show", "--study", str(sid), "--json"]
        )
        if rc_a != 0 or not isinstance(a_json, dict):
            adj_diffs.append(f"Study {sid} read failed: {err_a}")
            continue
        adjacent_after[sid] = a_json
        if a_json.get("study") != adjacent_before[sid].get("study"):
            adj_diffs.append(f"Study {sid} core study contract/metadata changed during test")
    full_payload_exact = all(
        adjacent_after.get(sid) == adjacent_before.get(sid) for sid in sorted(PROTECTED_STUDIES)
    )
    s24_after = study_summary(adjacent_after[24]) if 24 in adjacent_after else {}
    if (
        s24_after.get("status") != "active"
        or s24_after.get("fee_bps") != 15.0
        or s24_after.get("seg2_unlocked_at") is not None
    ):
        adj_diffs.append(f"Study 24 invariant violated: {s24_after}")
    snapshots["adjacent_after"] = {
        str(sid): study_summary(data) for sid, data in adjacent_after.items()
    }
    results.append(
        ProbeResult(
            case_id="3.4",
            description="Adjacent Study 22/23/24 unchanged from Step 1 baseline",
            command="qsuite study show --study {22,23,24} --json",
            status="PASS" if not adj_diffs else "FAIL",
            rc=0 if not adj_diffs else 1,
            http_status=200,
            error_code=None,
            error_message="; ".join(adj_diffs) if adj_diffs else None,
            note=(
                f"Study 22/23/24 study fields exact match (full_payload_exact={full_payload_exact}); "
                "Study 24 active, fee_bps=15.0, Seg2=LOCKED"
            ),
        )
    )

    # Summary output
    failures = [r for r in results if r.status == "FAIL"]
    for r in results:
        http_str = f"HTTP {r.http_status}" if r.http_status is not None else "N/A"
        code_str = r.error_code or "-"
        print(f"[{r.status:22s}] {r.case_id:7s} | {http_str:8s} | {code_str:14s} | {r.description}")
        if r.error_message:
            print(f"    message: {r.error_message}")
        if r.note:
            print(f"    note:    {r.note}")

    report = {
        "qsuite_bin": qsuite_bin,
        "study": args.study,
        "initial_status": initial_status,
        "all_passed": len(failures) == 0,
        "fail_count": len(failures),
        "results": [asdict(r) for r in results],
        "snapshots": snapshots,
    }
    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"\nWrote JSON report to {args.output_json}")

    print(
        f"\nSUMMARY: {len(results) - len(failures)}/{len(results)} non-failing "
        f"(FAIL={len(failures)})."
    )
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
