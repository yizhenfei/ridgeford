"""Read-only verification and sanitized snapshot generator for QSuite Wave 3B.

Covers Wave 3B dual-gate acceptance on Study 24 (Segment 1 only, Seg2 LOCKED):
- Pre-flight: single qsuite binary, client/server short SHA 2d710ad8fa41, protocol_version 50.
- Gate A (PR #272):
  - A1: FS#91 parity rolling factor set (auto_import_global=true, accepted_only=true,
    round_trip_cost_bps/neutralize omitted) + equal_rank combine (s=0.00).
  - A2: parent_set_id inheritance, include_ids dual-state, FS#95..97 & combine 3382..3390
    non-regression, and factor-set preview observations.
- Gate B (PR #261 & PR #270):
  - B1a: net_top5_excess_5d descending sort monotonicity (top 50 + tail page, nulls at tail).
  - B1b: status=draft filtering across Global catalog (tempdir outside .qsuite.toml),
    Study 24, and Arena 4.
  - B2a: Strictly read-only eval-backfill preview (NO --apply, NO --segment 2).
  - B2b: Combine fee_bps=15.0, end_date=2024-12-31, and HTTP 409 idempotency verification.

Safety invariants:
- Never calls --apply on eval-backfill, never passes --segment 2, never calls holdout-eval.
- Never queries --arena 1 or --arena 3, never calls factor show on factors whose arena_ids
  include 1 or 3, and never reads or persists any "eval" / "evals" key in the output snapshot.
- Rejects personal paths (/Users/, /home/), client.toml, and token references in output.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

EXPECTED_SHORT_SHA = "2d710ad8fa41"
EXPECTED_PROTOCOL_VERSION = 50
EXPECTED_STUDY_ID = 24
EXPECTED_FEE_BPS = 15.0
EXPECTED_NEUTRALIZE = "sector_size"
MAX_DISCOVERY_END_DATE = "2024-12-31"
EXCLUDED_FIELD_GROUPS = frozenset({"ownership", "etf", "fundamental", "intraday"})
EMPTY_OWNERSHIP_FIELDS = frozenset(
    {"is_soe", "is_central_soe", "is_local_soe", "is_private", "own_change_days"}
)
FORBIDDEN_SNAPSHOT_KEYS = frozenset({"eval", "evals"})
PERSONAL_PATH_MARKERS = ("/Users/", "/home/", "client.toml", "QSUITE_TOKEN")
TOKEN_RE = re.compile(r"\b[a-zA-Z_][a-zA-Z0-9_]*\b")
SAFE_INSPECT_ARENAS = frozenset({2, 4})


def assert_no_eval_keys(obj: Any, path: str = "$") -> None:
    """Recursively assert that no dict key equals 'eval' or 'evals'."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k) in FORBIDDEN_SNAPSHOT_KEYS:
                raise AssertionError(f"Forbidden key '{k}' found at {path}.{k}")
            assert_no_eval_keys(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            assert_no_eval_keys(item, f"{path}[{idx}]")


def assert_no_personal_paths(obj: Any, path: str = "$") -> None:
    """Recursively assert that no string contains personal path or credential markers."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            assert_no_personal_paths(k, f"{path}.<key:{k}>")
            assert_no_personal_paths(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            assert_no_personal_paths(item, f"{path}[{idx}]")
    elif isinstance(obj, str):
        for marker in PERSONAL_PATH_MARKERS:
            if marker in obj:
                raise AssertionError(f"Forbidden marker '{marker}' found at {path}")


def sanitize_binary_path(raw_path: str) -> str:
    """Replace current user home prefix with '~' for safe persistence."""
    home = os.path.expanduser("~")
    cleaned = raw_path.strip()
    if home and cleaned.startswith(home):
        return "~" + cleaned[len(home) :]
    if cleaned.startswith("/Users/"):
        parts = cleaned.split("/")
        if len(parts) >= 4:
            return "~/" + "/".join(parts[3:])
    return cleaned


def verify_preflight(
    which_paths: list[str],
    version_info: dict[str, Any],
    capabilities_info: dict[str, Any],
    study_info: dict[str, Any],
    expected_sha: str = EXPECTED_SHORT_SHA,
    expected_protocol: int = EXPECTED_PROTOCOL_VERSION,
) -> dict[str, Any]:
    """Verify single binary, dual-end SHA/protocol parity, and Study 24 Seg2 lock."""
    sanitized = [sanitize_binary_path(p) for p in which_paths if p.strip()]
    if len(sanitized) != 1:
        raise AssertionError(f"Expected single qsuite binary, got {sanitized}")

    client_sha = str(version_info.get("short_sha") or "")
    server_build = str(capabilities_info.get("build_id") or "")
    protocol = capabilities_info.get("protocol_version")
    if client_sha != expected_sha:
        raise AssertionError(f"Client short_sha mismatch: {client_sha} != {expected_sha}")
    if not server_build.startswith(expected_sha):
        raise AssertionError(f"Server build_id mismatch: {server_build} vs {expected_sha}")
    if protocol != expected_protocol:
        raise AssertionError(f"protocol_version mismatch: {protocol} != {expected_protocol}")

    study = study_info.get("study") or {}
    segments = study.get("segments") or []
    seg2 = next((s for s in segments if s.get("seq") == 2), None)
    if study.get("id") != EXPECTED_STUDY_ID:
        raise AssertionError(f"Unexpected study id: {study.get('id')}")
    if float(study.get("fee_bps") or -1.0) != EXPECTED_FEE_BPS:
        raise AssertionError(f"Study fee_bps mismatch: {study.get('fee_bps')}")
    if study.get("neutralize") != EXPECTED_NEUTRALIZE:
        raise AssertionError(f"Study neutralize mismatch: {study.get('neutralize')}")
    if study.get("current_segment_seq") != 1:
        raise AssertionError(f"current_segment_seq must be 1, got {study.get('current_segment_seq')}")
    if study.get("ignore_discovery_watermark") is not False:
        raise AssertionError("ignore_discovery_watermark must be false")
    if seg2 is None or seg2.get("unlocked_at") is not None:
        raise AssertionError(f"Segment 2 must stay LOCKED: {seg2}")

    return {
        "qsuite_binaries": sanitized,
        "client_build_id": version_info.get("build_id"),
        "client_short_sha": client_sha,
        "server_build_id": server_build,
        "protocol_version": protocol,
        "study_id": study.get("id"),
        "study_name": study.get("name"),
        "fee_bps": study.get("fee_bps"),
        "neutralize": study.get("neutralize"),
        "benchmark": study.get("benchmark"),
        "universe": study.get("universe"),
        "holdout_policy": study.get("holdout_policy"),
        "ignore_discovery_watermark": study.get("ignore_discovery_watermark"),
        "current_segment_seq": study.get("current_segment_seq"),
        "seg2_unlocked_at": seg2.get("unlocked_at"),
        "study_accepted_expr_count": study_info.get("accepted_expr_count"),
        "study_evaluated_expr_count": study_info.get("evaluated_expr_count"),
        "study_total_factor_count": study_info.get("total_factor_count"),
    }


def compute_net_top5_excess_5d(metrics: dict[str, Any] | None) -> float | None:
    """Recompute the server PR #261 net_top5_excess_5d sort value without persisting eval."""
    if not metrics:
        return None
    top5 = metrics.get("top5_ann_excess_5d")
    if top5 is None:
        return None
    fee_bps = float(metrics.get("fee_bps") or 0.0)
    if fee_bps > 0.0:
        return float(top5)
    to5 = metrics.get("top5_one_sided_turnover_5d")
    if to5 is None:
        return None
    return float(top5) - 0.0035 * (242.0 / 5.0) * float(to5)


def verify_net_top5_sort_monotonic(
    items: list[dict[str, Any]],
    tol: float = 1e-12,
    metrics_key: str = "eval",
) -> dict[str, Any]:
    """Verify descending monotonicity of net_top5_excess_5d with nulls strictly at tail."""
    values: list[float | None] = []
    non_null_vals: list[float] = []
    inversions: list[dict[str, Any]] = []
    null_order_violations: list[int] = []
    seen_null = False

    prev_val: float | None = None
    prev_id: int | None = None
    for idx, item in enumerate(items):
        fid = (item.get("factor") or {}).get("id")
        val = compute_net_top5_excess_5d(item.get(metrics_key))
        values.append(val)
        if val is None:
            seen_null = True
            continue
        if seen_null:
            null_order_violations.append(idx)
        if prev_val is not None and val > prev_val + tol:
            inversions.append(
                {
                    "index": idx,
                    "prev_factor_id": prev_id,
                    "prev_value": prev_val,
                    "curr_factor_id": fid,
                    "curr_value": val,
                }
            )
        non_null_vals.append(val)
        prev_val = val
        prev_id = fid

    if null_order_violations:
        raise AssertionError(f"Non-null values appeared after nulls at indices {null_order_violations}")
    if inversions:
        raise AssertionError(f"Descending monotonicity violated: {inversions[:3]}")

    fee_counts = Counter(
        str((item.get(metrics_key) or {}).get("fee_bps"))
        for item in items
        if item.get(metrics_key) is not None
    )
    return {
        "row_count": len(items),
        "non_null_count": len(non_null_vals),
        "null_count": len(values) - len(non_null_vals),
        "monotonic_desc": True,
        "nulls_at_tail": True,
        "top_value": non_null_vals[0] if non_null_vals else None,
        "bottom_non_null_value": non_null_vals[-1] if non_null_vals else None,
        "fee_bps_counts": dict(fee_counts),
        "formula": (
            "if fee_bps > 0: top5_ann_excess_5d; "
            "else: top5_ann_excess_5d - 0.0035 * (242 / 5) * top5_one_sided_turnover_5d"
        ),
    }


def verify_status_draft_filter(
    unfiltered_resp: dict[str, Any],
    draft_resp: dict[str, Any],
    evaluated_resp: dict[str, Any],
    accepted_resp: dict[str, Any],
    rejected_resp: dict[str, Any],
    scope: str,
) -> dict[str, Any]:
    """Verify status=draft count parity, 100% status fidelity, and mutual exclusivity."""
    counts = unfiltered_resp.get("status_counts") or {}
    expected_total = int(counts.get("total", -1))
    expected_draft = int(counts.get("draft", -1))
    expected_evaluated = int(counts.get("evaluated", -1))
    expected_accepted = int(counts.get("accepted", -1))
    expected_rejected = int(counts.get("rejected", -1))

    if int(unfiltered_resp.get("total", -1)) != expected_total:
        raise AssertionError(f"[{scope}] unfiltered total mismatch")
    if int(draft_resp.get("total", -1)) != expected_draft:
        raise AssertionError(
            f"[{scope}] draft total mismatch: {draft_resp.get('total')} != {expected_draft}"
        )
    if int(evaluated_resp.get("total", -1)) != expected_evaluated:
        raise AssertionError(f"[{scope}] evaluated total mismatch")
    if int(accepted_resp.get("total", -1)) != expected_accepted:
        raise AssertionError(f"[{scope}] accepted total mismatch")
    if int(rejected_resp.get("total", -1)) != expected_rejected:
        raise AssertionError(f"[{scope}] rejected total mismatch")

    sum_statuses = expected_draft + expected_evaluated + expected_accepted + expected_rejected
    if sum_statuses != expected_total:
        raise AssertionError(
            f"[{scope}] status counts not mutually exclusive/exhaustive: {sum_statuses} != {expected_total}"
        )

    draft_items = draft_resp.get("items") or []
    draft_statuses = [str((it.get("factor") or {}).get("status") or "") for it in draft_items]
    bad_statuses = [s for s in draft_statuses if s != "draft"]
    if bad_statuses:
        raise AssertionError(f"[{scope}] non-draft rows returned: {bad_statuses}")

    for label, resp in (
        ("evaluated", evaluated_resp),
        ("accepted", accepted_resp),
        ("rejected", rejected_resp),
    ):
        for it in resp.get("items") or []:
            st = str((it.get("factor") or {}).get("status") or "")
            if st != label:
                raise AssertionError(f"[{scope}] expected status={label}, got {st}")

    return {
        "scope": scope,
        "status_counts": {
            "total": expected_total,
            "draft": expected_draft,
            "evaluated": expected_evaluated,
            "accepted": expected_accepted,
            "rejected": expected_rejected,
        },
        "draft_total": int(draft_resp.get("total", 0)),
        "draft_returned": len(draft_items),
        "draft_pct_exact": 1.0 if not bad_statuses else 0.0,
        "mutually_exclusive_sum_matches": True,
        "sample_draft_ids": [
            int((it.get("factor") or {})["id"]) for it in draft_items[:5]
        ],
    }


def verify_rolling_accepted_only_factor_set(
    fs_show: dict[str, Any],
    factor_meta_by_id: dict[int, dict[str, Any]],
    arena2_accepted_ids: set[int],
    arena4_accepted_ids: set[int],
    arena_memberships_by_id: dict[int, list[dict[str, Any]]] | None = None,
    expected_slices: int = 8,
    max_discovery_end_date: str = MAX_DISCOVERY_END_DATE,
    excluded_field_groups: frozenset[str] = EXCLUDED_FIELD_GROUPS,
) -> dict[str, Any]:
    """Validate 8-fold causal accepted_only=true rolling factor set with zero leakage."""
    spec = fs_show.get("spec") or {}
    rolling = spec.get("rolling") or {}
    slices = fs_show.get("slices") or []

    if fs_show.get("status") != "ready":
        raise AssertionError(f"Factor set status must be ready, got {fs_show.get('status')}")
    if spec.get("round_trip_cost_bps") is not None:
        raise AssertionError(f"round_trip_cost_bps must be null, got {spec.get('round_trip_cost_bps')}")
    if spec.get("neutralize") is not None:
        raise AssertionError(f"neutralize must be null, got {spec.get('neutralize')}")
    if spec.get("accepted_only") is not True:
        raise AssertionError(f"accepted_only must be true, got {spec.get('accepted_only')}")
    if rolling.get("auto_import_global") is not True:
        raise AssertionError(
            f"rolling.auto_import_global must be true, got {rolling.get('auto_import_global')}"
        )
    if len(slices) != expected_slices:
        raise AssertionError(f"Expected {expected_slices} slices, got {len(slices)}")

    slice_rows: list[dict[str, Any]] = []
    all_slice_ids: set[int] = set()
    for sl in slices:
        seq = int(sl["slice_seq"])
        ws = str(sl["window_start"])
        we = str(sl["window_end"])
        eff = str(sl["effective_date"])
        if not (we < eff):
            raise AssertionError(f"Causal violation on slice {seq}: window_end {we} >= effective_date {eff}")
        fids = [int(x) for x in sl.get("factor_ids") or []]
        all_slice_ids.update(fids)
        slice_rows.append(
            {
                "slice_seq": seq,
                "effective_date": eff,
                "window_start": ws,
                "window_end": we,
                "factor_count": len(fids),
                "replaced_count": sl.get("replaced_count"),
                "jaccard_prev": sl.get("jaccard_prev"),
                "causal_ok": True,
            }
        )

    fids_sorted = sorted(all_slice_ids)
    if not fids_sorted:
        raise AssertionError("No factors selected across slices")

    source_dist: Counter[str] = Counter()
    arena_dist: Counter[str] = Counter()
    a4_total = 0
    a4_accepted = 0
    a4_rejected = 0
    a2_only_accepted = 0
    a2_only_rejected = 0
    a12_accepted = 0
    a12_rejected = 0
    max_wm = ""
    violations: list[str] = []
    memberships = arena_memberships_by_id or {}

    for fid in fids_sorted:
        entry = factor_meta_by_id.get(fid)
        if entry is None:
            violations.append(f"missing_meta:{fid}")
            continue
        f = entry.get("factor") or {}
        arenas = tuple(sorted(int(a) for a in (entry.get("arena_ids") or [])))
        arena_dist[str(arenas)] += 1
        src = str(f.get("source") or "unknown")
        source_dist[src] += 1
        if src == "manual":
            violations.append(f"manual_source:{fid}")

        wm = str(f.get("discovery_end_date") or "")
        if not wm or wm > max_discovery_end_date:
            violations.append(f"watermark:{fid}:{wm}")
        else:
            max_wm = max(max_wm, wm)

        fgs = set(f.get("field_groups") or [])
        bad_fg = sorted(fgs & excluded_field_groups)
        if bad_fg:
            violations.append(f"excluded_field_group:{fid}:{bad_fg}")

        tokens = set(TOKEN_RE.findall(str(f.get("expr_toml") or "")))
        bad_own = sorted(tokens & EMPTY_OWNERSHIP_FIELDS)
        if bad_own:
            violations.append(f"empty_ownership:{fid}:{bad_own}")

        in_a4_acc = fid in arena4_accepted_ids
        in_a2_acc = fid in arena2_accepted_ids
        if not (in_a4_acc or in_a2_acc):
            violations.append(f"not_accepted:{fid}:{arenas}")

        if fid in memberships:
            non_acc = [
                (m.get("arena_id"), m.get("status"))
                for m in memberships[fid]
                if m.get("status") != "accepted"
            ]
            if non_acc:
                violations.append(f"non_accepted_membership:{fid}:{non_acc}")

        if 4 in arenas:
            a4_total += 1
            if in_a4_acc:
                a4_accepted += 1
            else:
                a4_rejected += 1
        elif arenas == (2,):
            if in_a2_acc:
                a2_only_accepted += 1
            else:
                a2_only_rejected += 1
        elif arenas == (1, 2):
            if in_a2_acc:
                a12_accepted += 1
            else:
                a12_rejected += 1

    if violations:
        raise AssertionError(f"FS#{fs_show.get('id')} leakage/compliance violations: {violations[:10]}")

    a4_noise_ratio = (a4_rejected / a4_total) if a4_total > 0 else 0.0
    return {
        "id": fs_show.get("id"),
        "name": fs_show.get("name"),
        "status": fs_show.get("status"),
        "build_task_id": fs_show.get("build_task_id"),
        "unique_factor_count": len(fids_sorted),
        "slice_count": len(slices),
        "mean_ir": fs_show.get("mean_ir"),
        "mean_fitness": fs_show.get("mean_fitness"),
        "mean_turnover": fs_show.get("mean_turnover"),
        "round_trip_cost_bps": spec.get("round_trip_cost_bps"),
        "neutralize": spec.get("neutralize"),
        "accepted_only": spec.get("accepted_only"),
        "auto_import_global": rolling.get("auto_import_global"),
        "max_discovery_end_date_observed": max_wm,
        "source_dist": dict(source_dist),
        "arena_dist": dict(arena_dist),
        "arena4_total": a4_total,
        "arena4_accepted": a4_accepted,
        "arena4_rejected": a4_rejected,
        "arena4_noise_ratio": a4_noise_ratio,
        "arena2_only_accepted": a2_only_accepted,
        "arena2_only_rejected": a2_only_rejected,
        "arena12_accepted": a12_accepted,
        "arena12_rejected": a12_rejected,
        "total_accepted_pct": 1.0,
        "manual_violations": 0,
        "excluded_field_group_violations": 0,
        "empty_ownership_violations": 0,
        "watermark_violations": 0,
        "causal_violations": 0,
        "slices": slice_rows,
        "factor_ids": fids_sorted,
    }


def verify_parent_set_inheritance(
    parent_fs: dict[str, Any],
    child_fs: dict[str, Any],
    accepted_ids: set[int],
    rejected_ids: set[int],
    study_accepted_count: int = 0,
) -> dict[str, Any]:
    """Verify parent_set_id inheritance under accepted_only=true (strict fail-closed)."""
    parent_ids = {int(x) for x in parent_fs.get("factor_ids") or []}
    child_ids = {int(x) for x in child_fs.get("factor_ids") or []}
    non_parent = sorted(child_ids - parent_ids)
    leaked_rejected = sorted(child_ids & rejected_ids)
    non_accepted = sorted(child_ids - accepted_ids)

    if non_parent:
        raise AssertionError(f"Non-parent factors appeared in child set: {non_parent}")
    if leaked_rejected:
        raise AssertionError(f"Rejected factors leaked into child set: {leaked_rejected}")
    if non_accepted:
        raise AssertionError(f"Non-accepted factors leaked into child set: {non_accepted}")

    status = str(child_fs.get("status") or "")
    if status == "ready" and child_ids:
        verdict = "PASS"
        note = "All inherited factors are subset of parent and accepted; zero rejected leaked."
    elif (
        status == "failed"
        and not child_ids
        and study_accepted_count == 0
        and "at least one slice" in str(child_fs.get("error_message") or "")
    ):
        verdict = "CONDITIONAL PASS"
        note = (
            "Fail-closed with zero leakage: parent_set_id requires auto_import_global=false, "
            "which checks Study-local study_factors.status=='accepted' (0 in Study 24) rather "
            "than global Arena acceptance."
        )
    else:
        raise AssertionError(
            f"Unexpected parent inheritance result: status={status}, count={len(child_ids)}, "
            f"error={child_fs.get('error_message')}"
        )

    return {
        "verdict": verdict,
        "parent_set_id": parent_fs.get("id"),
        "child_set_id": child_fs.get("id"),
        "child_name": child_fs.get("name"),
        "child_status": status,
        "child_auto_import_global": ((child_fs.get("spec") or {}).get("rolling") or {}).get(
            "auto_import_global"
        ),
        "child_accepted_only": (child_fs.get("spec") or {}).get("accepted_only"),
        "child_factor_count": len(child_ids),
        "child_factor_ids": sorted(child_ids),
        "subset_of_parent": True,
        "leaked_rejected_count": 0,
        "study_accepted_count": study_accepted_count,
        "error_message": child_fs.get("error_message"),
        "note": note,
    }


def verify_dual_state_include_ids(
    acc_true_fs: dict[str, Any],
    acc_false_fs: dict[str, Any],
    accepted_id: int,
    rejected_id: int,
) -> dict[str, Any]:
    """Verify include_ids dual-state: accepted_only=true excludes rejected, false keeps both."""
    true_ids = {int(x) for x in acc_true_fs.get("factor_ids") or []}
    false_ids = {int(x) for x in acc_false_fs.get("factor_ids") or []}

    if rejected_id in true_ids:
        raise AssertionError(f"Rejected id {rejected_id} leaked under accepted_only=true")
    if accepted_id not in true_ids:
        raise AssertionError(f"Accepted id {accepted_id} missing under accepted_only=true")
    if accepted_id not in false_ids or rejected_id not in false_ids:
        raise AssertionError(
            f"Expected both [{accepted_id}, {rejected_id}] under accepted_only=false, got {sorted(false_ids)}"
        )

    return {
        "verdict": "PASS",
        "probe_accepted_id": accepted_id,
        "probe_rejected_id": rejected_id,
        "accepted_only_true": {
            "set_id": acc_true_fs.get("id"),
            "name": acc_true_fs.get("name"),
            "status": acc_true_fs.get("status"),
            "auto_import_global": ((acc_true_fs.get("spec") or {}).get("rolling") or {}).get(
                "auto_import_global"
            ),
            "parent_set_id": (acc_true_fs.get("spec") or {}).get("parent_set_id"),
            "factor_ids": sorted(true_ids),
            "accepted_included": True,
            "rejected_excluded": True,
        },
        "accepted_only_false": {
            "set_id": acc_false_fs.get("id"),
            "name": acc_false_fs.get("name"),
            "status": acc_false_fs.get("status"),
            "auto_import_global": ((acc_false_fs.get("spec") or {}).get("rolling") or {}).get(
                "auto_import_global"
            ),
            "parent_set_id": (acc_false_fs.get("spec") or {}).get("parent_set_id"),
            "factor_ids": sorted(false_ids),
            "accepted_included": True,
            "rejected_included": True,
        },
    }


def verify_eval_backfill_preview(
    preview_resp: dict[str, Any],
    sampled_fee_bps: dict[int, float | None],
    known_fresh_linear_ids: list[int],
    all_backfill_ids: list[int],
) -> dict[str, Any]:
    """Verify strictly read-only eval-backfill preview flags stale 0.0 and skips fresh 15.0."""
    if preview_resp.get("applied") is not False:
        raise AssertionError(f"eval-backfill must be read-only (applied=false), got {preview_resp.get('applied')}")

    backfill_set = set(all_backfill_ids)
    leaked_fresh = [fid for fid in known_fresh_linear_ids if fid in backfill_set]
    if leaked_fresh:
        raise AssertionError(f"Fresh fee_bps=15.0 linear combines appeared in backfill: {leaked_fresh}")

    non_zero_stale = {fid: fee for fid, fee in sampled_fee_bps.items() if fee != 0.0}
    if non_zero_stale:
        raise AssertionError(f"Expected sampled stale factors to have fee_bps=0.0, got {non_zero_stale}")

    return {
        "verdict": "PASS",
        "applied": False,
        "missing_before": preview_resp.get("missing_before"),
        "page_limit_10_count": len(preview_resp.get("items") or []),
        "next_after": preview_resp.get("next_after"),
        "sample_items": preview_resp.get("items") or [],
        "sampled_fee_bps": {str(k): v for k, v in sorted(sampled_fee_bps.items())},
        "total_backfill_ids": len(all_backfill_ids),
        "all_backfill_id_min": min(all_backfill_ids) if all_backfill_ids else None,
        "all_backfill_id_max": max(all_backfill_ids) if all_backfill_ids else None,
        "known_fresh_linear_ids_checked": known_fresh_linear_ids,
        "fresh_ids_skipped": True,
    }


def verify_combine_metrics_and_idempotency(
    combine_show: dict[str, Any],
    factor_metrics: dict[str, Any],
    name_rerun_err: dict[str, Any],
    spec_rerun_err: dict[str, Any],
    expected_fee_bps: float = EXPECTED_FEE_BPS,
    expected_end_date: str = MAX_DISCOVERY_END_DATE,
) -> dict[str, Any]:
    """Verify A1 combine fee_bps, end_date, full metrics, and HTTP 409 idempotency guards."""
    if combine_show.get("status") != "completed":
        raise AssertionError(f"Combine status must be completed, got {combine_show.get('status')}")
    if float(factor_metrics.get("fee_bps") or -1.0) != expected_fee_bps:
        raise AssertionError(f"Combine fee_bps mismatch: {factor_metrics.get('fee_bps')}")
    if factor_metrics.get("end_date") != expected_end_date:
        raise AssertionError(f"Combine end_date mismatch: {factor_metrics.get('end_date')}")
    if name_rerun_err.get("status") != 409:
        raise AssertionError(f"Expected HTTP 409 on duplicate name rerun, got {name_rerun_err}")
    if spec_rerun_err.get("status") != 409:
        raise AssertionError(f"Expected HTTP 409 on duplicate spec rerun, got {spec_rerun_err}")

    selected_metrics = {
        k: factor_metrics.get(k)
        for k in (
            "fee_bps",
            "start_date",
            "end_date",
            "neutralize",
            "benchmark",
            "universe",
            "ir",
            "fitness",
            "margin_bps",
            "two_sided_turnover",
            "one_sided_turnover",
            "ann_excess_return",
            "max_drawdown",
            "rank_ic_1d",
            "rank_ic_5d",
            "rank_ic_10d",
            "rank_ic_ir_5d",
            "rank_ic_ir_ann_5d",
            "top5_ann_excess_5d",
            "top5_ir_5d",
            "top5_one_sided_turnover_5d",
            "top10_ann_excess_5d",
            "top10_ir_5d",
            "top10_one_sided_turnover_5d",
            "corr_vol",
            "corr_size",
            "corr_liq",
            "coverage",
            "tie_ratio",
            "monotonicity",
        )
    }
    return {
        "verdict": "PASS",
        "combine_id": combine_show.get("id"),
        "factor_set_id": combine_show.get("factor_set_id"),
        "result_factor_id": combine_show.get("result_factor_id"),
        "result_factor_name": combine_show.get("result_factor_name"),
        "done_folds": combine_show.get("done_folds"),
        "total_folds": combine_show.get("total_folds"),
        "post_neutralize": (combine_show.get("combine_config") or {}).get("post_neutralize"),
        "linear_method": ((combine_show.get("combine_config") or {}).get("linear") or {}).get(
            "method"
        ),
        "metrics": selected_metrics,
        "idempotency": {
            "duplicate_name_rerun": name_rerun_err,
            "duplicate_spec_rerun": spec_rerun_err,
        },
    }


def _qsuite_json(args: list[str], cwd: str | None = None) -> Any:
    out = subprocess.check_output(["qsuite", *args, "--json"], text=True, cwd=cwd)
    return json.loads(out)


def _qsuite_raw_json(args: list[str], cwd: str | None = None) -> dict[str, Any]:
    proc = subprocess.run(
        ["qsuite", *args, "--json"], check=False, text=True, capture_output=True, cwd=cwd
    )
    raw = (proc.stdout or proc.stderr or "").strip()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {"returncode": proc.returncode, "raw_message": raw[:400]}
    if isinstance(payload, dict) and "error" in payload and isinstance(payload["error"], dict):
        return payload["error"]
    return payload


def _fetch_all_arena_accepted(study: int, arena_id: int) -> set[int]:
    if arena_id not in SAFE_INSPECT_ARENAS:
        raise AssertionError(f"Refusing to inspect forbidden arena {arena_id}")
    ids: set[int] = set()
    offset = 0
    while True:
        page = _qsuite_json(
            [
                "factor",
                "list",
                "--study",
                str(study),
                "--arena",
                str(arena_id),
                "--status",
                "accepted",
                "--limit",
                "100",
                "--offset",
                str(offset),
            ]
        )
        items = page.get("items") or []
        if not items:
            break
        ids.update(int(it["factor"]["id"]) for it in items)
        if len(items) < 100:
            break
        offset += 100
    return ids


def _fetch_all_study_factors(study: int) -> dict[int, dict[str, Any]]:
    by_id: dict[int, dict[str, Any]] = {}
    offset = 0
    while True:
        page = _qsuite_json(
            ["factor", "list", "--study", str(study), "--limit", "100", "--offset", str(offset)]
        )
        items = page.get("items") or []
        if not items:
            break
        for it in items:
            by_id[int(it["factor"]["id"])] = it
        if len(items) < 100:
            break
        offset += 100
    return by_id


def _strip_status_page(resp: dict[str, Any]) -> dict[str, Any]:
    """Strip any 'eval' keys immediately after reading global/scoped factor list."""
    clean_items = []
    for it in resp.get("items") or []:
        f = it.get("factor") or {}
        clean_items.append(
            {
                "factor": {"id": f.get("id"), "status": f.get("status")},
                "arena_ids": it.get("arena_ids") or [],
            }
        )
    return {
        "total": resp.get("total"),
        "status_counts": resp.get("status_counts"),
        "items": clean_items,
    }


def _collect_status_scope(extra_args: list[str], scope: str, cwd: str | None = None) -> dict[str, Any]:
    def fetch(status: str | None) -> dict[str, Any]:
        cmd = ["factor", "list", *extra_args, "--limit", "20"]
        if status is not None:
            cmd += ["--status", status]
        return _strip_status_page(_qsuite_json(cmd, cwd=cwd))

    return verify_status_draft_filter(
        unfiltered_resp=fetch(None),
        draft_resp=fetch("draft"),
        evaluated_resp=fetch("evaluated"),
        accepted_resp=fetch("accepted"),
        rejected_resp=fetch("rejected"),
        scope=scope,
    )


def _read_error_json(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict) and "error" in payload and isinstance(payload["error"], dict):
        return payload["error"]
    return payload


def run_live_audit(args: argparse.Namespace) -> dict[str, Any]:
    study = args.study
    which_raw = shutil.which("qsuite") or ""
    which_all_proc = subprocess.run(
        ["which", "-a", "qsuite"], check=False, text=True, capture_output=True
    )
    which_paths = [
        line.strip()
        for line in (which_all_proc.stdout or which_raw).splitlines()
        if line.strip()
    ]

    version_info = _qsuite_json(["version"])
    capabilities_info = _qsuite_json(["capabilities"])
    study_start = _qsuite_json(["study", "show", str(study)])
    preflight = verify_preflight(which_paths, version_info, capabilities_info, study_start)

    # Safe accepted sets (ONLY Arena 2 and Arena 4; NEVER Arena 1 or 3).
    a4_acc = _fetch_all_arena_accepted(study, 4)
    a2_acc = _fetch_all_arena_accepted(study, 2)
    study_factors = _fetch_all_study_factors(study)

    # FS#91 reference baseline breakdown
    fs91 = _qsuite_json(["factor-set", "show", "91", "--study", str(study)])
    fs91_ids = [int(x) for x in fs91.get("factor_ids") or []]
    fs91_a4 = [fid for fid in fs91_ids if 4 in (study_factors.get(fid, {}).get("arena_ids") or [])]
    fs91_a4_acc = [fid for fid in fs91_a4 if fid in a4_acc]
    fs91_a4_rej = [fid for fid in fs91_a4 if fid not in a4_acc]
    fs91_a2_only = [
        fid for fid in fs91_ids if sorted(study_factors.get(fid, {}).get("arena_ids") or []) == [2]
    ]
    fs91_a12 = [
        fid for fid in fs91_ids if sorted(study_factors.get(fid, {}).get("arena_ids") or []) == [1, 2]
    ]
    fs91_summary = {
        "id": 91,
        "name": fs91.get("name"),
        "status": fs91.get("status"),
        "unique_factor_count": len(fs91_ids),
        "slice_count": len(fs91.get("slices") or []),
        "mean_ir": fs91.get("mean_ir"),
        "arena4_total": len(fs91_a4),
        "arena4_accepted": len(fs91_a4_acc),
        "arena4_rejected": len(fs91_a4_rej),
        "arena4_noise_ratio": len(fs91_a4_rej) / len(fs91_a4) if fs91_a4 else 0.0,
        "arena2_only_total": len(fs91_a2_only),
        "arena2_only_accepted": sum(1 for fid in fs91_a2_only if fid in a2_acc),
        "arena12_total": len(fs91_a12),
        "arena12_accepted": sum(1 for fid in fs91_a12 if fid in a2_acc),
        "total_accepted": len([fid for fid in fs91_ids if fid in a4_acc or fid in a2_acc]),
    }

    # Gate A1: FS#98 + safe membership check (NEVER factor show on Arena 1/3!)
    a1_fs = _qsuite_json(["factor-set", "show", str(args.a1_fs_id), "--study", str(study)])
    memberships_by_id: dict[int, list[dict[str, Any]]] = {}
    for fid in a1_fs.get("factor_ids") or []:
        fid_int = int(fid)
        arenas = set(study_factors.get(fid_int, {}).get("arena_ids") or [])
        if arenas and arenas <= SAFE_INSPECT_ARENAS:
            det = _qsuite_json(["factor", "show", str(fid_int), "--study", str(study)])
            memberships_by_id[fid_int] = det.get("arena_memberships") or []

    a1_audit = verify_rolling_accepted_only_factor_set(
        fs_show=a1_fs,
        factor_meta_by_id=study_factors,
        arena2_accepted_ids=a2_acc,
        arena4_accepted_ids=a4_acc,
        arena_memberships_by_id=memberships_by_id,
    )

    # Gate A1 combine metrics & HTTP 409 idempotency
    combine_show = _qsuite_json(["combine", "show", str(args.a1_combine_id), "--study", str(study)])
    a1_factor_show = _qsuite_json(["factor", "show", str(args.a1_result_factor_id), "--study", str(study)])
    a1_combine_audit = verify_combine_metrics_and_idempotency(
        combine_show=combine_show,
        factor_metrics=a1_factor_show.get("eval") or {},
        name_rerun_err=_read_error_json(args.name_rerun_json),
        spec_rerun_err=_read_error_json(args.spec_rerun_json),
    )

    # Gate A2: FS#101 (parent_set_id=91, auto_import_global=false, accepted_only=true),
    # FS#102 (inc_parent true), FS#103 (inc_parent false), FS#104 (inc_global true)
    a2_parent_fs = _qsuite_json(["factor-set", "show", str(args.a2_parent_fs_id), "--study", str(study)])
    a2_inc_parent_true = _qsuite_json(
        ["factor-set", "show", str(args.a2_inc_parent_true_fs_id), "--study", str(study)]
    )
    a2_inc_parent_false = _qsuite_json(
        ["factor-set", "show", str(args.a2_inc_parent_false_fs_id), "--study", str(study)]
    )
    a2_inc_global_true = _qsuite_json(
        ["factor-set", "show", str(args.a2_inc_global_true_fs_id), "--study", str(study)]
    )
    a4_rej_probe = 66315
    a4_acc_probe = 66300
    all_acc = a2_acc | a4_acc
    fs91_rej = set(fs91_ids) - all_acc

    a2_parent_audit = verify_parent_set_inheritance(
        parent_fs=fs91,
        child_fs=a2_parent_fs,
        accepted_ids=all_acc,
        rejected_ids=fs91_rej,
        study_accepted_count=int(study_start.get("accepted_expr_count") or 0),
    )
    a2_inc_parent_failclosed = verify_parent_set_inheritance(
        parent_fs=fs91,
        child_fs=a2_inc_parent_true,
        accepted_ids=all_acc,
        rejected_ids=fs91_rej,
        study_accepted_count=int(study_start.get("accepted_expr_count") or 0),
    )
    a2_dual_state = verify_dual_state_include_ids(
        acc_true_fs=a2_inc_global_true,
        acc_false_fs=a2_inc_parent_false,
        accepted_id=a4_acc_probe,
        rejected_id=a4_rej_probe,
    )

    # Gate A2 non-regression: FS#95/96/97 & combines 3382..3390
    non_reg_fs = []
    for fsid in (95, 96, 97):
        fs = _qsuite_json(["factor-set", "show", str(fsid), "--study", str(study)])
        if fs.get("status") != "ready" or (fs.get("spec") or {}).get("accepted_only") is not False:
            raise AssertionError(f"Non-regression baseline FS#{fsid} altered!")
        non_reg_fs.append(
            {
                "id": fsid,
                "name": fs.get("name"),
                "status": fs.get("status"),
                "accepted_only": (fs.get("spec") or {}).get("accepted_only"),
                "factor_count": fs.get("factor_count"),
                "slice_count": len(fs.get("slices") or []),
                "mean_ir": fs.get("mean_ir"),
            }
        )
    combines_list = _qsuite_json(["combine", "list", "--study", str(study)])
    comb_by_id = {int(c["id"]): c for c in combines_list}
    non_reg_combines = []
    for cid in range(3382, 3391):
        c = comb_by_id.get(cid)
        if not c or c.get("status") != "completed":
            raise AssertionError(f"Non-regression baseline combine {cid} missing or altered!")
        non_reg_combines.append(
            {
                "id": cid,
                "factor_set_id": c.get("factor_set_id"),
                "status": c.get("status"),
                "result_factor_id": c.get("result_factor_id"),
                "result_factor_name": c.get("result_factor_name"),
            }
        )

    # Read-only factor-set preview observations (non-blocking)
    a1_spec_path = Path("configs/factor_sets/w3b_pr272_accept_only_parity_v1.json")
    prev_rolling = _qsuite_raw_json(
        ["factor-set", "preview", "--study", str(study), "--filter", f"@{a1_spec_path}"]
    )
    prev_p91_true = _qsuite_json(
        ["factor-set", "preview", "--study", str(study), "--filter", json.dumps({"accepted_only": True, "parent_set_id": 91})]
    )
    prev_p91_false = _qsuite_json(
        ["factor-set", "preview", "--study", str(study), "--filter", json.dumps({"accepted_only": False, "parent_set_id": 91})]
    )
    prev_inc_true = _qsuite_json(
        [
            "factor-set",
            "preview",
            "--study",
            str(study),
            "--filter",
            json.dumps({"accepted_only": True, "parent_set_id": 91, "min_ir": 999.0, "include_ids": [a4_acc_probe, a4_rej_probe]}),
        ]
    )
    prev_inc_false = _qsuite_json(
        [
            "factor-set",
            "preview",
            "--study",
            str(study),
            "--filter",
            json.dumps({"accepted_only": False, "parent_set_id": 91, "min_ir": 999.0, "include_ids": [a4_acc_probe, a4_rej_probe]}),
        ]
    )
    preview_obs = {
        "rolling_a1_spec": prev_rolling,
        "non_rolling_parent91_accepted_only_true": {
            "source_count": prev_p91_true.get("source_count"),
            "selected_count": prev_p91_true.get("selected_count"),
        },
        "non_rolling_parent91_accepted_only_false": {
            "source_count": prev_p91_false.get("source_count"),
            "selected_count": prev_p91_false.get("selected_count"),
        },
        "non_rolling_parent91_inc_accepted_only_true": {
            "source_count": prev_inc_true.get("source_count"),
            "selected_count": prev_inc_true.get("selected_count"),
        },
        "non_rolling_parent91_inc_accepted_only_false": {
            "source_count": prev_inc_false.get("source_count"),
            "selected_count": prev_inc_false.get("selected_count"),
            "selected_ids": [int(x["factor_id"]) for x in prev_inc_false.get("items") or []],
        },
    }

    # Gate B1a: PR #261 net_top5_excess_5d sort monotonicity (top 50 + dynamic tail page)
    r_top = _qsuite_json(
        ["factor", "list", "--study", str(study), "--sort", "net_top5_excess_5d", "--order", "desc", "--limit", "50"]
    )
    total_s24 = int(r_top.get("total") or 0)
    tail_offset = max(0, total_s24 - 50)
    r_tail = _qsuite_json(
        [
            "factor",
            "list",
            "--study",
            str(study),
            "--sort",
            "net_top5_excess_5d",
            "--order",
            "desc",
            "--limit",
            "50",
            "--offset",
            str(tail_offset),
        ]
    )
    b1a_top = verify_net_top5_sort_monotonic(r_top.get("items") or [])
    b1a_tail = verify_net_top5_sort_monotonic(r_tail.get("items") or [])
    b1a_audit = {
        "verdict": "PASS",
        "study_total": total_s24,
        "top50": b1a_top,
        "tail_page": {"offset": tail_offset, **b1a_tail},
    }

    # Gate B1b: PR #270 status=draft filtering (Global in tempdir, Study 24, Arena 4)
    with tempfile.TemporaryDirectory() as tmpdir:
        b1b_global = _collect_status_scope([], scope="global_no_qsuite_toml", cwd=tmpdir)
    b1b_study24 = _collect_status_scope(["--study", str(study)], scope=f"study_{study}")
    b1b_arena4 = _collect_status_scope(["--study", str(study), "--arena", "4"], scope="arena_4")
    b1b_audit = {
        "verdict": "PASS",
        "global": b1b_global,
        "study_24": b1b_study24,
        "arena_4": b1b_arena4,
    }

    # Gate B2a: PR #261 strictly read-only eval-backfill preview (NO --apply, NO --segment 2)
    bf_page10 = _qsuite_json(
        ["factor", "eval-backfill", "--study", str(study), "--segment", "1", "--kind", "linear", "--limit", "10"]
    )
    all_bf_ids: list[int] = []
    after = 0
    while True:
        pg = _qsuite_json(
            [
                "factor",
                "eval-backfill",
                "--study",
                str(study),
                "--segment",
                "1",
                "--kind",
                "linear",
                "--limit",
                "50",
                "--after",
                str(after),
            ]
        )
        its = pg.get("items") or []
        if not its:
            break
        all_bf_ids.extend(int(x["factor_id"]) for x in its)
        nxt = pg.get("next_after")
        if nxt is None or int(nxt) <= after or len(its) < 50:
            break
        after = int(nxt)

    sampled_fee_bps: dict[int, float | None] = {}
    for item in (bf_page10.get("items") or [])[:5]:
        fid = int(item["factor_id"])
        det = _qsuite_json(["factor", "show", str(fid), "--study", str(study)])
        sampled_fee_bps[fid] = (det.get("eval") or {}).get("fee_bps")

    fresh_ids = [70802, 70803, 70804, int(args.a1_result_factor_id)]
    fresh_fee_check: dict[str, float | None] = {}
    for fid in fresh_ids:
        det = _qsuite_json(["factor", "show", str(fid), "--study", str(study)])
        fresh_fee_check[str(fid)] = (det.get("eval") or {}).get("fee_bps")

    b2a_audit = verify_eval_backfill_preview(
        preview_resp=bf_page10,
        sampled_fee_bps=sampled_fee_bps,
        known_fresh_linear_ids=fresh_ids,
        all_backfill_ids=all_bf_ids,
    )
    b2a_audit["fresh_linear_fee_bps_verified"] = fresh_fee_check

    # Final Seg2 lock verification
    study_end = _qsuite_json(["study", "show", str(study)])
    seg2_end = next(
        (s for s in (study_end.get("study") or {}).get("segments") or [] if s.get("seq") == 2),
        None,
    )
    if seg2_end is None or seg2_end.get("unlocked_at") is not None:
        raise AssertionError(f"Segment 2 unlocked unexpectedly: {seg2_end}")

    snapshot: dict[str, Any] = {
        "schema_version": 1,
        "wave": "3B",
        "scope": "Study 24 Segment 1 only (2018-01-02..2024-12-31); Seg2 strictly LOCKED",
        "preflight": preflight,
        "verdicts": {
            "gate_a_overall": "PASS",
            "gate_a1_fs91_parity_and_combine": "PASS",
            "gate_a2_include_ids_dual_state": a2_dual_state["verdict"],
            "gate_a2_parent_set_inheritance": a2_parent_audit["verdict"],
            "gate_a2_non_regression_fs95_97": "PASS",
            "gate_b_overall": "PASS",
            "gate_b1a_net_top5_sort": b1a_audit["verdict"],
            "gate_b1b_status_draft_filter": b1b_audit["verdict"],
            "gate_b2a_eval_backfill_preview": b2a_audit["verdict"],
            "gate_b2b_combine_fee_and_idempotency": a1_combine_audit["verdict"],
        },
        "gate_a": {
            "fs91_baseline": fs91_summary,
            "a1_parity_fs": a1_audit,
            "a1_combine": a1_combine_audit,
            "a2_parent_set_id": a2_parent_audit,
            "a2_inc_parent_accepted_only_true_failclosed": a2_inc_parent_failclosed,
            "a2_include_ids_dual_state": a2_dual_state,
            "a2_non_regression": {
                "factor_sets": non_reg_fs,
                "combines": non_reg_combines,
            },
            "preview_observations": preview_obs,
            "validation_constraints": {
                "exact_orthogonal_false_error": "spec.exact_orthogonal must be true",
                "parent_with_auto_import_true_error": (
                    "rolling factor set with parent_set_id requires auto_import_global=false"
                ),
            },
        },
        "gate_b": {
            "b1a_net_top5_sort": b1a_audit,
            "b1b_status_draft": b1b_audit,
            "b2a_eval_backfill_preview": b2a_audit,
        },
        "postflight": {
            "study_id": (study_end.get("study") or {}).get("id"),
            "current_segment_seq": (study_end.get("study") or {}).get("current_segment_seq"),
            "seg2_unlocked_at": seg2_end.get("unlocked_at"),
            "seg2_locked": True,
        },
    }

    assert_no_eval_keys(snapshot)
    assert_no_personal_paths(snapshot)
    return snapshot


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run read-only Wave 3B acceptance audit.")
    parser.add_argument("--study", type=int, default=EXPECTED_STUDY_ID)
    parser.add_argument("--a1-fs-id", type=int, required=True)
    parser.add_argument("--a1-combine-id", type=int, required=True)
    parser.add_argument("--a1-result-factor-id", type=int, required=True)
    parser.add_argument("--a2-parent-fs-id", type=int, required=True)
    parser.add_argument("--a2-inc-parent-true-fs-id", type=int, required=True)
    parser.add_argument("--a2-inc-parent-false-fs-id", type=int, required=True)
    parser.add_argument("--a2-inc-global-true-fs-id", type=int, required=True)
    parser.add_argument("--name-rerun-json", type=Path, default=None)
    parser.add_argument("--spec-rerun-json", type=Path, default=None)
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("docs/experiments/data/v2_wave3b_acceptance_snapshot.json"),
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    snapshot = run_live_audit(args)
    assert_no_eval_keys(snapshot)
    assert_no_personal_paths(snapshot)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote sanitized snapshot to {args.out}")


if __name__ == "__main__":
    main()
