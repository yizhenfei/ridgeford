"""Reproducible read-only acceptance verification script for QSuite Wave 2B Stage 1 (Alpha side).

Covers (all pre-approval, $0 LLM spend):
- S1: Pre-flight CLI PATH / version (`28244b345277-macos-aarch64`), server build_id
      (`28244b345277-linux-x86_64`), protocol_version=50, auth role=`research`,
      capabilities canonical `field_groups` (`flow_margin`, `event`), and official
      Arena 4 (`cn_a_sector_size_2018_2024`) exact config & idle state.
- S2: PR #256 pre-run watermark baseline snapshot integrity check
      (`docs/experiments/data/wave2b_pr256_prerun_snapshot.json`) + live metadata-only
      consistency check (zero `eval` metric reads on Arena 1/3; strict blind isolation).
- S3: PR #247 negative parameter rejection checks (`--arena 999999`,
      `--max-candidates 0`, `--max-turnover 0`, `--max-total-cost=-1`) verifying
      zero new proposals created.
- S4: Unique Arena 4 pilot proposal (`proposal_id = 1`) persisted fields & budget cap
      assertions, `status == "pending"` (pending approval, zero execution), and
      `research` self-approve RBAC rejection (`HTTP 403 forbidden_role`).

Strict safety & blind-state discipline:
- Read-only + deterministic 4xx/exit-2 rejected negative checks ONLY.
- NEVER submits a valid `llm-mine propose` or calls `study seed`, `factor eval`,
  `combine run`, `factor-set create`, or `llm-mine cancel/reject`.
- NEVER reads or outputs any `eval` performance metric from Arena 1 or Arena 3.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/verify_wave2b_stage1.py --out scratch/wave2b_stage1_verify.json
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

EXPECTED_SERVER_BUILD = "28244b345277-linux-x86_64"
EXPECTED_CLI_BUILD = "28244b345277-macos-aarch64"
EXPECTED_PROTOCOL = 50
OFFICIAL_ARENA_ID = 4
OFFICIAL_ARENA_NAME = "cn_a_sector_size_2018_2024"
PILOT_PROPOSAL_ID = 1
DEFAULT_SNAPSHOT_PATH = Path("docs/experiments/data/wave2b_pr256_prerun_snapshot.json")

EXPECTED_PROPOSAL_FIELDS: dict[str, Any] = {
    "id": PILOT_PROPOSAL_ID,
    "mining_arena_id": OFFICIAL_ARENA_ID,
    "mining_arena_name": OFFICIAL_ARENA_NAME,
    "title": "v2_m2_pilot_pr256_accept_largecap_flow_event",
    "topic": (
        "Large-mid cap institutional flow, margin balance momentum, and corporate "
        "event signals (non-fundamental, vol-neutral)"
    ),
    "preferred_field_groups": ["flow_margin", "event"],
    "guidance_notes": (
        "Target low-turnover (5d-20d holding, two-sided turnover <= 0.25), "
        "sector_size neutralized, large-mid cap friendly (high corr_size >= +0.32), "
        "near volatility-neutral alpha signals (avoid heavy negative corr_vol low-vol "
        "crowding). Strictly exclude fundamental fields (fin_*) and unavailable "
        "security_ownership fields (is_soe, is_central_soe, is_local_soe, is_private, "
        "own_change_days)."
    ),
    "max_candidates": 24,
    "max_rounds": 2,
    "max_two_sided_turnover": 0.25,
    "max_total_cost": "5.00",
    "max_ast_nodes": None,
    "max_ast_depth": None,
    "max_total_output_tokens": None,
    "requested_model_id": None,
    "approved_model_id": None,
    "status": "pending",
    "job_id": None,
    "task_id": None,
    "reviewed_at": None,
    "reviewer_subject": None,
    "review_note": None,
    "submitted_by_subject": "agent-research-mac",
}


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
                "not_found",
                '"status":400',
                '"status":403',
                '"status":404',
                '"status":422',
            )
        ):
            return last_res
        time.sleep(0.5 * (2**attempt))
    assert last_res is not None
    return last_res


def run_cli_json(args: list[str]) -> Any:
    full = [*args, "--json"] if "--json" not in args else list(args)
    rc, out, err = run_cli(full)
    if rc != 0:
        raise RuntimeError(f"qsuite {' '.join(full)} failed (rc={rc}): {out or err}")
    return json.loads(out)


def parse_json_or_raw(text: str) -> dict[str, Any]:
    if not text:
        return {}
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except json.JSONDecodeError:
        return {"raw": text}


def contains_forbidden_key(obj: Any, forbidden: str = "eval") -> bool:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == forbidden or contains_forbidden_key(v, forbidden):
                return True
    elif isinstance(obj, list):
        return any(contains_forbidden_key(item, forbidden) for item in obj)
    return False


def check_s1_preflight() -> dict[str, Any]:
    which_path = shutil.which("qsuite")
    expected_bin = str(Path.home() / ".local" / "bin" / "qsuite")
    path_ok = which_path is not None and Path(which_path).resolve() == Path(expected_bin).resolve()

    rc_v, cli_ver, _ = run_cli(["--version"])
    proc_local = subprocess.run([expected_bin, "--version"], check=False, capture_output=True, text=True)
    local_ver = proc_local.stdout.strip()
    cli_ver_ok = (
        rc_v == 0
        and proc_local.returncode == 0
        and EXPECTED_CLI_BUILD in cli_ver
        and cli_ver == local_ver
    )

    whoami = run_cli_json(["auth", "whoami"])
    whoami_ok = (
        whoami.get("authenticated") is True
        and whoami.get("enabled") is True
        and whoami.get("role") == "research"
        and whoami.get("via_token") is True
    )

    caps = run_cli_json(["capabilities"])
    cn_a_groups = sorted(
        {
            f["field_group"]
            for f in caps.get("factor_dsl", {}).get("builtin_fields", [])
            if "cn_a" in f.get("markets", [])
        }
    )
    caps_ok = (
        caps.get("build_id") == EXPECTED_SERVER_BUILD
        and caps.get("protocol_version") == EXPECTED_PROTOCOL
        and (caps.get("auth") or {}).get("role") == "research"
        and "flow_margin" in cn_a_groups
        and "event" in cn_a_groups
    )

    show4 = run_cli_json(["mining-arena", "show", str(OFFICIAL_ARENA_ID)])
    a = show4["arena"]
    expected_arena4 = {
        "id": OFFICIAL_ARENA_ID,
        "name": OFFICIAL_ARENA_NAME,
        "market": "cn_a",
        "universe": "all-stock",
        "benchmark": "H00300.CSI",
        "bar_interval": "1d",
        "exec_price": "open",
        "fee_bps": 15.0,
        "neutralize": "sector_size",
        "start_date": "2018-01-02",
        "end_date": "2024-12-31",
        "min_list_days": 60,
        "max_two_sided_turnover": 0.35,
        "min_rank_autocorr_1d": 0.75,
        "min_margin_bps": None,
        "status": "active",
    }
    arena4_fields_ok = {k: (a.get(k) == v) for k, v in expected_arena4.items()}
    arena4_idle_ok = (
        show4.get("job_count") == 0
        and show4.get("active_task_count") == 0
        and show4.get("accepted_factor_count") == 0
        and show4.get("rejected_factor_count") == 0
        and show4.get("is_locked") is False
    )

    passed = path_ok and cli_ver_ok and whoami_ok and caps_ok and all(arena4_fields_ok.values()) and arena4_idle_ok
    return {
        "pass": passed,
        "which_qsuite": which_path,
        "cli_version": cli_ver,
        "local_bin_version": local_ver,
        "server_build_id": caps.get("build_id"),
        "protocol_version": caps.get("protocol_version"),
        "auth_whoami": whoami,
        "cn_a_field_groups": cn_a_groups,
        "arena4_field_matches": arena4_fields_ok,
        "arena4_idle_ok": arena4_idle_ok,
        "arena4_counts": {
            "job_count": show4.get("job_count"),
            "active_task_count": show4.get("active_task_count"),
            "accepted_factor_count": show4.get("accepted_factor_count"),
            "rejected_factor_count": show4.get("rejected_factor_count"),
            "is_locked": show4.get("is_locked"),
        },
    }


def check_s2_watermark_snapshot(snapshot_path: Path) -> dict[str, Any]:
    snap = json.loads(snapshot_path.read_text(encoding="utf-8"))
    no_eval_in_snapshot = not contains_forbidden_key(snap, "eval")

    sentinels = snap.get("arena1_only_watermark_sentinels", [])
    sentinels_ok = (
        len(sentinels) == 10
        and all(
            s.get("arena_ids") == [1]
            and isinstance(s.get("discovery_end_date"), str)
            and s["discovery_end_date"] > "2024-12-31"
            for s in sentinels
        )
        and sum(1 for s in sentinels if s.get("status") == "accepted") == 5
        and sum(1 for s in sentinels if s.get("status") == "rejected") == 5
    )

    # Live read-only count checks (strictly totals & arena counts; zero eval fields inspected)
    live_wm_all = run_cli_json(
        [
            "factor",
            "list",
            "--market",
            "cn_a",
            "--max-discovery-end-date",
            "2024-12-31",
            "--exclude-source",
            "manual",
            "--limit",
            "1",
        ]
    )["total"]
    live_wm_expr = run_cli_json(
        [
            "factor",
            "list",
            "--market",
            "cn_a",
            "--max-discovery-end-date",
            "2024-12-31",
            "--exclude-source",
            "manual",
            "--kind",
            "expr",
            "--limit",
            "1",
        ]
    )["total"]
    live_non_manual_expr = run_cli_json(
        [
            "factor",
            "list",
            "--market",
            "cn_a",
            "--exclude-source",
            "manual",
            "--kind",
            "expr",
            "--limit",
            "1",
        ]
    )["total"]
    live_non_manual_all = run_cli_json(
        [
            "factor",
            "list",
            "--market",
            "cn_a",
            "--exclude-source",
            "manual",
            "--limit",
            "1",
        ]
    )["total"]

    wc = snap["watermark_counts"]
    counts_match = {
        "wm_le_2024_all_exact": live_wm_all == wc["cn_a_le_2024_12_31_exclude_manual_all"]["total"],
        "wm_le_2024_expr_exact": live_wm_expr == wc["cn_a_le_2024_12_31_exclude_manual_expr"]["total"],
        "non_manual_expr_exact": live_non_manual_expr == wc["cn_a_exclude_manual_expr"]["total"],
        "non_manual_all_monotonic": live_non_manual_all >= wc["cn_a_exclude_manual_all"]["total"],
    }

    arenas_live = {
        item["arena"]["id"]: item for item in run_cli_json(["mining-arena", "list"])["items"]
    }
    arena_checks: dict[str, bool] = {}
    for expected in snap["arenas"]:
        aid = expected["arena_id"]
        live = arenas_live.get(aid)
        ok = (
            live is not None
            and live["accepted_factor_count"] == expected["accepted_factor_count"]
            and live["rejected_factor_count"] == expected["rejected_factor_count"]
            and live["job_count"] == expected["job_count"]
        )
        arena_checks[f"arena_{aid}_counts_exact"] = ok

    passed = no_eval_in_snapshot and sentinels_ok and all(counts_match.values()) and all(arena_checks.values())
    return {
        "pass": passed,
        "snapshot_path": str(snapshot_path),
        "no_eval_in_snapshot": no_eval_in_snapshot,
        "sentinels_ok": sentinels_ok,
        "sentinel_count": len(sentinels),
        "live_counts": {
            "cn_a_le_2024_12_31_exclude_manual_all": live_wm_all,
            "cn_a_le_2024_12_31_exclude_manual_expr": live_wm_expr,
            "cn_a_exclude_manual_expr": live_non_manual_expr,
            "cn_a_exclude_manual_all": live_non_manual_all,
        },
        "counts_match": counts_match,
        "arena_checks": arena_checks,
    }


def check_s3_pr247_negative() -> dict[str, Any]:
    before_ids = [p["id"] for p in run_cli_json(["llm-mine", "list"])]

    cases = [
        (
            "invalid_arena_999999",
            ["llm-mine", "propose", "--arena", "999999", "--topic", "neg_verify_arena", "--json"],
            {400, 404, 422},
        ),
        (
            "invalid_max_candidates_0",
            [
                "llm-mine",
                "propose",
                "--arena",
                str(OFFICIAL_ARENA_ID),
                "--topic",
                "neg_verify_candidates",
                "--max-candidates",
                "0",
                "--json",
            ],
            {400, 422},
        ),
        (
            "invalid_max_turnover_0",
            [
                "llm-mine",
                "propose",
                "--arena",
                str(OFFICIAL_ARENA_ID),
                "--topic",
                "neg_verify_turnover",
                "--max-turnover",
                "0",
                "--json",
            ],
            {400, 422},
        ),
        (
            "invalid_max_total_cost_neg1",
            [
                "llm-mine",
                "propose",
                "--arena",
                str(OFFICIAL_ARENA_ID),
                "--topic",
                "neg_verify_cost",
                "--max-total-cost=-1",
                "--json",
            ],
            {None, 400, 422},
        ),
    ]

    results: dict[str, Any] = {}
    all_rejected = True
    for name, cmd, allowed_statuses in cases:
        rc, out, err = run_cli(cmd)
        payload = parse_json_or_raw(out or err)
        err_status = (payload.get("error") or {}).get("status")
        ok = rc != 0 and err_status in allowed_statuses
        all_rejected = all_rejected and ok
        results[name] = {
            "pass": ok,
            "exit_code": rc,
            "http_status": err_status,
            "error_code": (payload.get("error") or {}).get("code"),
            "response": payload,
        }

    after_ids = [p["id"] for p in run_cli_json(["llm-mine", "list"])]
    zero_side_effects = after_ids == before_ids

    return {
        "pass": all_rejected and zero_side_effects,
        "before_proposal_ids": before_ids,
        "after_proposal_ids": after_ids,
        "zero_side_effects": zero_side_effects,
        "cases": results,
    }


def check_s4_pilot_and_rbac() -> dict[str, Any]:
    proposals = run_cli_json(["llm-mine", "list"])
    sole_proposal_ok = len(proposals) == 1 and proposals[0].get("id") == PILOT_PROPOSAL_ID

    shown = run_cli_json(["llm-mine", "show", str(PILOT_PROPOSAL_ID)])
    field_matches = {k: (shown.get(k) == v) for k, v in EXPECTED_PROPOSAL_FIELDS.items()}

    rc_app, out_app, err_app = run_cli(["llm-mine", "approve", str(PILOT_PROPOSAL_ID), "--json"])
    app_payload = parse_json_or_raw(out_app or err_app)
    approve_403_ok = (
        rc_app != 0
        and (app_payload.get("error") or {}).get("status") == 403
        and (app_payload.get("error") or {}).get("code") == "forbidden_role"
    )

    shown_after = run_cli_json(["llm-mine", "show", str(PILOT_PROPOSAL_ID)])
    post_approve_unchanged = (
        shown_after.get("status") == "pending"
        and shown_after.get("job_id") is None
        and shown_after.get("task_id") is None
        and shown_after.get("reviewed_at") is None
        and shown_after.get("reviewer_subject") is None
    )

    show4 = run_cli_json(["mining-arena", "show", str(OFFICIAL_ARENA_ID)])
    arena4_still_zero = show4.get("job_count") == 0 and show4.get("active_task_count") == 0

    passed = (
        sole_proposal_ok
        and all(field_matches.values())
        and approve_403_ok
        and post_approve_unchanged
        and arena4_still_zero
    )
    return {
        "pass": passed,
        "sole_proposal_ok": sole_proposal_ok,
        "proposal_count": len(proposals),
        "field_matches": field_matches,
        "approve_403": {
            "pass": approve_403_ok,
            "exit_code": rc_app,
            "response": app_payload,
        },
        "post_approve_unchanged": post_approve_unchanged,
        "arena4_still_zero": arena4_still_zero,
        "proposal": shown_after,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Verify QSuite Wave 2B Stage 1 Alpha-side acceptance gates (read-only)."
    )
    parser.add_argument(
        "--snapshot",
        type=Path,
        default=DEFAULT_SNAPSHOT_PATH,
        help="Path to PR #256 pre-run watermark snapshot JSON.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional JSON output path (e.g. scratch/wave2b_stage1_verify.json).",
    )
    args = parser.parse_args()

    results = {
        "S1_preflight_and_arena4": check_s1_preflight(),
        "S2_pr256_watermark_snapshot": check_s2_watermark_snapshot(args.snapshot),
        "S3_pr247_negative_validation": check_s3_pr247_negative(),
        "S4_pilot_proposal_and_rbac_403": check_s4_pilot_and_rbac(),
    }
    summary = {
        "S1": results["S1_preflight_and_arena4"]["pass"],
        "S2": results["S2_pr256_watermark_snapshot"]["pass"],
        "S3": results["S3_pr247_negative_validation"]["pass"],
        "S4": results["S4_pilot_proposal_and_rbac_403"]["pass"],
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
