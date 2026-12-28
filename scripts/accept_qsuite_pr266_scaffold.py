"""Parameterized platform acceptance scaffold for QSuite PR #264 & PR #266 (Alpha side).

Supports two execution modes:
1. `--dry-run-fixture <path.json>`: 100% offline deterministic smoke test against a local
   fixture JSON (ZERO `qsuite` CLI calls, ZERO `qworker`, ZERO network access).
2. `--live`: read-only live platform acceptance against `qsuite` CLI after PR #264 / PR #266
   deployment (plus optional deterministic negative RBAC 403 / 404 checks; NEVER creates
   proposals, arenas, studies, factors, or jobs).

Covers 4 mandatory verification suites (S1..S4):
- S1 (`capabilities` contract): server `build_id` / `protocol_version`, `auth` role,
  `mining` / `providers` capability declarations (`requires_approval: false` e.g. `codex_cli`
  vs `requires_approval: true` paid providers), and PR #264 `tasks` / `mining_arenas`
  extensions.
- S2 (Approval-exempt fast-path vs approval-required RBAC): verifies `requires_approval == false`
  proposals auto-enqueue directly (`approved` / `running` / non-null `job_id`, zero manual
  approval block), while `requires_approval == true` proposals stay strictly `pending` with
  `job_id = null` and `research` self-approve returns HTTP `403 forbidden_role`.
- S3 (`qsuite tasks list / show / events` redaction & timeline): recursively scans task list,
  details, and event stream JSON for ZERO credential/token/API-key/Bearer/secret leaks,
  ZERO `research`-role billing/cost-privacy leaks, and valid state-machine/timeline schema.
- S4 (`requires_approval == true` task `404` isolation & blind-state guard): verifies
  restricted / cross-role tasks return exact HTTP `404 not_found` without leaking existence
  or cost details, are absent from `tasks list`, and enforces recursive zero-`"eval"`-key
  and zero-credential self-checks BEFORE writing any report or snapshot to disk.

Usage:
    # Offline smoke test via built-in sample fixture or custom fixture file:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/accept_qsuite_pr266_scaffold.py --dry-run-builtin \\
        --out scratch/pr266_dryrun_report.json

    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/accept_qsuite_pr266_scaffold.py \\
        --dry-run-fixture /path/to/fixture.json \\
        --out scratch/pr266_dryrun_report.json

    # Live read-only acceptance (after Suhe deploys PR #264 & PR #266):
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/accept_qsuite_pr266_scaffold.py --live \\
        --auto-approve-proposal-id 42 --gated-proposal-id 43 \\
        --verify-self-approve-403 --visible-task-id 3501 \\
        --restricted-task-ids 3078,3502 \\
        --out scratch/pr266_live_report.json
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_AUTO_APPROVE_PROVIDER = "codex_cli"
DEFAULT_MIN_PROTOCOL_VERSION = 50
DEFAULT_EXPECTED_ROLE = "research"

VALID_TASK_STATUSES: frozenset[str] = frozenset(
    {
        "queued",
        "running",
        "pausing",
        "paused",
        "cancelling",
        "cancelled",
        "completed",
        "failed",
    }
)

AUTO_ENQUEUED_PROPOSAL_STATUSES: frozenset[str] = frozenset(
    {"approved", "queued", "running", "completed"}
)

AUTO_ENQUEUED_JOB_STATUSES: frozenset[str] = frozenset({"queued", "running", "completed"})

AUTO_APPROVER_MARKERS: frozenset[str] = frozenset(
    {"system", "auto", "auto_approve", "policy:auto", "auto-approve"}
)

# ---------------------------------------------------------------------------
# Security, Redaction & Blind-State Scanners
# ---------------------------------------------------------------------------

_CREDENTIAL_VALUE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{12,}", flags=re.IGNORECASE)),
    ("basic_auth", re.compile(r"\bBasic\s+[A-Za-z0-9+/=]{16,}", flags=re.IGNORECASE)),
    ("openai_or_sk_key", re.compile(r"\bsk-(?:proj-|live-|ant-)?[A-Za-z0-9_\-]{16,}\b")),
    ("sk_live_key", re.compile(r"\bsk_live_[A-Za-z0-9]{12,}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    (
        "private_key_block",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----"),
    ),
    (
        "jwt_token",
        re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),
    ),
    (
        "url_embedded_creds",
        re.compile(r"\bhttps?://[^/\s:@]+:[^/\s@]{6,}@[^\s/]+", flags=re.IGNORECASE),
    ),
]

_SENSITIVE_CREDENTIAL_KEYS: frozenset[str] = frozenset(
    {
        "api_key",
        "apikey",
        "api_secret",
        "access_token",
        "refresh_token",
        "auth_token",
        "bearer_token",
        "session_token",
        "qsuite_token",
        "secret_key",
        "client_secret",
        "private_key",
        "password",
        "passwd",
        "authorization",
        "cookie",
        "set_cookie",
        "x_api_key",
        "x-api-key",
        "provider_api_key",
        "openai_api_key",
        "anthropic_api_key",
        "deepseek_api_key",
    }
)

# Research-role billing/cost privacy redaction contract for `qsuite tasks`
_RESEARCH_REDACTED_BILLING_KEYS: frozenset[str] = frozenset(
    {
        "actual_cost",
        "actual_cost_usd",
        "total_cost",
        "total_cost_usd",
        "cost_usd",
        "prompt_cost_usd",
        "completion_cost_usd",
        "input_cost_usd",
        "output_cost_usd",
        "unit_price_usd",
        "spend_usd",
        "spending_usd",
        "billing_account",
        "billing_email",
        "billing_tier",
        "account_balance",
        "credit_balance",
        "invoice_id",
        "org_billing_id",
        "organization_id",
        "raw_http_headers",
        "env_vars",
        "process_env",
    }
)

_404_FORBIDDEN_LEAK_KEYS: frozenset[str] = frozenset(
    {
        "actual_cost",
        "actual_cost_usd",
        "total_cost",
        "total_cost_usd",
        "cost_usd",
        "provider",
        "provider_name",
        "model_id",
        "approved_model_id",
        "requires_approval",
        "job_status",
        "owner",
        "submitted_by_subject",
        "reviewer_subject",
    }
)

_REDACTED_PLACEHOLDER_RE = re.compile(
    r"^(?:<REDACTED>|\[REDACTED\]|REDACTED|\*{3,}|<HIDDEN>|null|none|)$",
    flags=re.IGNORECASE,
)


def _normalize_key(key: Any) -> str:
    return str(key).strip().lower().replace("-", "_")


def _is_nonempty_unredacted(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, str):
        return not bool(_REDACTED_PLACEHOLDER_RE.match(value.strip()))
    if isinstance(value, (list, dict)):
        return len(value) > 0
    return True


def find_eval_keys_recursive(obj: Any, path: str = "$") -> list[str]:
    """Recursively locate any dictionary key named `"eval"` at any nesting depth."""
    hits: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            child = f"{path}.{key}"
            if str(key) == "eval":
                hits.append(child)
            hits.extend(find_eval_keys_recursive(value, child))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hits.extend(find_eval_keys_recursive(item, f"{path}[{idx}]"))
    return hits


def find_credential_leaks_recursive(obj: Any, path: str = "$") -> list[dict[str, str]]:
    """Recursively scan all keys and string values for leaked tokens, secrets, or keys."""
    leaks: list[dict[str, str]] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            child = f"{path}.{key}"
            norm = _normalize_key(key)
            if norm in _SENSITIVE_CREDENTIAL_KEYS and _is_nonempty_unredacted(value):
                leaks.append({"path": child, "kind": f"sensitive_key:{norm}"})
            leaks.extend(find_credential_leaks_recursive(value, child))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            leaks.extend(find_credential_leaks_recursive(item, f"{path}[{idx}]"))
    elif isinstance(obj, str):
        for pat_name, pattern in _CREDENTIAL_VALUE_PATTERNS:
            if pattern.search(obj):
                leaks.append({"path": path, "kind": f"pattern:{pat_name}"})
    return leaks


def find_billing_privacy_leaks_recursive(
    obj: Any,
    path: str = "$",
    extra_redacted_keys: frozenset[str] = frozenset(),
) -> list[dict[str, str]]:
    """Recursively scan `tasks` JSON for research-role billing/cost-privacy leaks."""
    banned_keys = _RESEARCH_REDACTED_BILLING_KEYS | extra_redacted_keys
    leaks: list[dict[str, str]] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            child = f"{path}.{key}"
            norm = _normalize_key(key)
            if norm in banned_keys and _is_nonempty_unredacted(value):
                leaks.append({"path": child, "kind": f"billing_or_privacy_key:{norm}"})
            leaks.extend(
                find_billing_privacy_leaks_recursive(
                    value, child, extra_redacted_keys=extra_redacted_keys
                )
            )
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            leaks.extend(
                find_billing_privacy_leaks_recursive(
                    item, f"{path}[{idx}]", extra_redacted_keys=extra_redacted_keys
                )
            )
    return leaks


def assert_payload_safe_before_write(payload: Any) -> None:
    """Mandatory pre-write blind-state & zero-credential guard (fail-closed)."""
    eval_hits = find_eval_keys_recursive(payload)
    if eval_hits:
        raise RuntimeError(
            f"Blind-state guard triggered: forbidden 'eval' key(s) found at {eval_hits[:5]}"
        )
    cred_leaks = find_credential_leaks_recursive(payload)
    if cred_leaks:
        raise RuntimeError(
            f"Security guard triggered: credential leak(s) found at {cred_leaks[:5]}"
        )


def write_json_checked(payload: dict[str, Any], out_path: Path) -> None:
    """Validate zero-'eval' and zero-credential invariants BEFORE writing JSON to disk."""
    assert_payload_safe_before_write(payload)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Schema-Resilient Helpers
# ---------------------------------------------------------------------------


def _extract_task_id(item: dict[str, Any]) -> int | None:
    raw = item.get("id") if item.get("id") is not None else item.get("task_id")
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    if isinstance(raw, str) and raw.strip().isdigit():
        return int(raw.strip())
    return None


def extract_models_from_capabilities(caps: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract raw model entries from `capabilities.llm_mining.models` when present."""
    for container_key in ("llm_mining", "mining", "llm_mine"):
        blk = caps.get(container_key)
        if isinstance(blk, dict) and isinstance(blk.get("models"), list):
            return [m for m in blk["models"] if isinstance(m, dict)]
    return []


def extract_providers_from_capabilities(caps: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract normalized provider capability entries from `capabilities` JSON."""
    candidates: list[Any] = []
    for container_key in ("mining", "llm_mining", "llm_mine"):
        blk = caps.get(container_key)
        if isinstance(blk, dict):
            if isinstance(blk.get("providers"), list):
                candidates = blk["providers"]
                break
            if isinstance(blk.get("models"), list):
                candidates = blk["models"]
                break
    if not candidates and isinstance(caps.get("providers"), list):
        candidates = caps["providers"]

    normalized: list[dict[str, Any]] = []
    for item in candidates:
        if not isinstance(item, dict):
            continue
        name = (
            item.get("name")
            or item.get("provider_id")
            or item.get("provider")
            or item.get("key")
            or item.get("id")
        )
        normalized.append(
            {
                "name": str(name) if name is not None else "",
                "model_id": item.get("id") if isinstance(item.get("id"), int) else None,
                "requires_approval": item.get("requires_approval"),
                "enabled": item.get("enabled", True),
                "raw": item,
            }
        )
    return normalized


def _extract_error_obj(probe: dict[str, Any]) -> dict[str, Any]:
    payload = probe.get("payload")
    if isinstance(payload, dict):
        if isinstance(payload.get("error"), dict):
            return payload["error"]
        return payload
    return {}


def _extract_http_status(probe: dict[str, Any]) -> int | None:
    if isinstance(probe.get("http_status"), int):
        return int(probe["http_status"])
    err = _extract_error_obj(probe)
    if isinstance(err.get("status"), int):
        return int(err["status"])
    return None


def _extract_error_code(probe: dict[str, Any]) -> str | None:
    err = _extract_error_obj(probe)
    code = err.get("code")
    return str(code) if code is not None else None


def _parse_iso_timestamp(ts: Any) -> float | None:
    if not isinstance(ts, str) or not ts.strip():
        return None
    try:
        cleaned = ts.strip().replace("Z", "+00:00")
        return datetime.fromisoformat(cleaned).timestamp()
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# S1..S4 Acceptance Verification Modules
# ---------------------------------------------------------------------------


def verify_s1_capabilities(
    caps: dict[str, Any],
    whoami: dict[str, Any] | None = None,
    *,
    expected_build_id: str | None = None,
    expected_min_protocol: int = DEFAULT_MIN_PROTOCOL_VERSION,
    expected_role: str = DEFAULT_EXPECTED_ROLE,
    auto_approve_provider: str = DEFAULT_AUTO_APPROVE_PROVIDER,
) -> dict[str, Any]:
    """S1: Verify `capabilities` contract (`build_id`, `protocol_version`, providers, tasks/arena)."""
    build_id = caps.get("build_id")
    proto = caps.get("protocol_version")
    auth_role = (caps.get("auth") or {}).get("role")
    whoami_role = (whoami or {}).get("role") if isinstance(whoami, dict) else auth_role

    providers = extract_providers_from_capabilities(caps)
    provider_map: dict[str, bool] = {}
    model_map: dict[int, bool] = {}
    all_have_bool_flag = len(providers) > 0
    for p in providers:
        if not p["name"] or not isinstance(p["requires_approval"], bool):
            all_have_bool_flag = False
        else:
            prev = provider_map.get(p["name"])
            if prev is not None and prev != p["requires_approval"]:
                all_have_bool_flag = False
            provider_map[p["name"]] = p["requires_approval"]
            if isinstance(p.get("model_id"), int):
                model_map[int(p["model_id"])] = p["requires_approval"]

    exempt_providers = sorted(k for k, v in provider_map.items() if v is False)
    gated_providers = sorted(k for k, v in provider_map.items() if v is True)

    # PR #264 optional tasks / mining_arenas capability extensions
    tasks_cap = caps.get("tasks") if isinstance(caps.get("tasks"), dict) else None
    arenas_cap = (
        caps.get("mining_arenas")
        if isinstance(caps.get("mining_arenas"), dict)
        else (caps.get("mining") or {}).get("arenas")
        if isinstance(caps.get("mining"), dict)
        and isinstance((caps.get("mining") or {}).get("arenas"), dict)
        else None
    )

    tasks_cap_valid = True
    if tasks_cap is not None:
        # If declared, restricted isolation must specify 404 semantics when present
        iso_status = tasks_cap.get("restricted_task_status") or tasks_cap.get(
            "unauthorized_task_status"
        )
        if iso_status is not None and iso_status != 404:
            tasks_cap_valid = False

    checks = {
        "build_id_present": isinstance(build_id, str) and len(build_id.strip()) > 0,
        "build_id_matches_expected": (
            expected_build_id is None or build_id == expected_build_id
        ),
        "protocol_version_ge_min": (
            isinstance(proto, int) and proto >= expected_min_protocol
        ),
        "auth_role_matches": auth_role == expected_role and whoami_role == expected_role,
        "providers_declared": len(providers) >= 2,
        "providers_explicit_requires_approval_bool": all_have_bool_flag,
        "auto_approve_provider_is_false": (
            provider_map.get(auto_approve_provider) is False
        ),
        "gated_provider_exists_with_true": len(gated_providers) >= 1,
        "tasks_capability_contract_valid": tasks_cap_valid,
        "capabilities_zero_eval_keys": len(find_eval_keys_recursive(caps)) == 0,
        "capabilities_zero_credential_leaks": (
            len(find_credential_leaks_recursive(caps)) == 0
        ),
    }

    return {
        "pass": all(checks.values()),
        "checks": checks,
        "observed": {
            "build_id": build_id,
            "server_version": caps.get("server_version"),
            "protocol_version": proto,
            "auth_role": auth_role,
            "provider_requires_approval_map": provider_map,
            "model_requires_approval_map": model_map,
            "exempt_providers": exempt_providers,
            "gated_providers": gated_providers,
            "tasks_capability_declared": tasks_cap is not None,
            "tasks_capability": tasks_cap,
            "mining_arenas_capability_declared": arenas_cap is not None,
            "mining_arenas_capability": arenas_cap,
        },
    }


def _resolve_proposal_requires_approval(
    proposal: dict[str, Any],
    provider_map: dict[str, bool],
    model_map: dict[int, bool] | None = None,
) -> bool | None:
    if isinstance(proposal.get("requires_approval"), bool):
        return proposal["requires_approval"]
    if model_map:
        for key in ("approved_model_id", "requested_model_id", "model_id"):
            mid = proposal.get(key)
            if isinstance(mid, int) and mid in model_map:
                return model_map[mid]
    prov = (
        proposal.get("provider")
        or proposal.get("provider_id")
        or proposal.get("provider_name")
        or proposal.get("requested_provider")
        or proposal.get("model_provider")
    )
    if isinstance(prov, str) and prov in provider_map:
        return provider_map[prov]
    return None


def verify_s2_approval_state_machine(
    auto_proposal: dict[str, Any],
    gated_proposal: dict[str, Any],
    gated_self_approve_probe: dict[str, Any],
    *,
    provider_map: dict[str, bool],
    model_map: dict[int, bool] | None = None,
    gated_proposal_after_probe: dict[str, Any] | None = None,
    allow_cancelled_smoke: bool = False,
) -> dict[str, Any]:
    """S2: Verify `requires_approval=false` auto-enqueue vs `requires_approval=true` pending+403."""
    # --- Part A: requires_approval == False fast-path ---
    auto_req = _resolve_proposal_requires_approval(auto_proposal, provider_map, model_map)
    auto_status = str(auto_proposal.get("status") or "")
    auto_job_id = auto_proposal.get("job_id")
    auto_jp = auto_proposal.get("job_progress") or {}
    auto_job_status = auto_jp.get("job_status") if isinstance(auto_jp, dict) else None
    auto_reviewer = auto_proposal.get("reviewer_subject")
    auto_review_note = auto_proposal.get("review_note")
    auto_approved_flag = auto_proposal.get("auto_approved")

    valid_job_statuses = (
        AUTO_ENQUEUED_JOB_STATUSES | {"cancelling", "cancelled"}
        if allow_cancelled_smoke
        else AUTO_ENQUEUED_JOB_STATUSES
    )

    auto_checks = {
        "provider_requires_approval_is_false": auto_req is False,
        "status_auto_enqueued_not_pending": auto_status in AUTO_ENQUEUED_PROPOSAL_STATUSES,
        "job_id_assigned_positive_int": (
            isinstance(auto_job_id, int) and auto_job_id > 0
        ),
        "job_status_valid_if_present": (
            auto_job_status is None or str(auto_job_status) in valid_job_statuses
        ),
        "zero_manual_approval_block": (
            auto_reviewer is None
            or str(auto_reviewer).strip().lower() in AUTO_APPROVER_MARKERS
        ),
        "auto_approved_flag_true_if_present": (
            auto_approved_flag is None or auto_approved_flag is True
        ),
        "auto_review_note_valid_if_present": (
            auto_review_note is None or str(auto_review_note).strip().lower() == "auto-approved"
        ),
    }

    # --- Part B: requires_approval == True strictly pending + research 403 ---
    gated_req = _resolve_proposal_requires_approval(gated_proposal, provider_map, model_map)
    gated_status = str(gated_proposal.get("status") or "")
    gated_after = gated_proposal_after_probe or gated_proposal

    probe_rc = gated_self_approve_probe.get("rc")
    probe_http = _extract_http_status(gated_self_approve_probe)
    probe_code = _extract_error_code(gated_self_approve_probe)

    gated_checks = {
        "provider_requires_approval_is_true": gated_req is True,
        "remains_strictly_pending": gated_status == "pending",
        "job_id_is_null": gated_proposal.get("job_id") is None,
        "task_id_is_null": gated_proposal.get("task_id") is None,
        "reviewer_and_reviewed_at_null": (
            gated_proposal.get("reviewed_at") is None
            and gated_proposal.get("reviewer_subject") is None
        ),
        "self_approve_probe_nonzero_rc": isinstance(probe_rc, int) and probe_rc != 0,
        "self_approve_probe_http_403": probe_http == 403,
        "self_approve_probe_forbidden_role": probe_code == "forbidden_role",
        "post_403_state_unchanged_pending": (
            gated_after.get("status") == "pending"
            and gated_after.get("job_id") is None
            and gated_after.get("task_id") is None
        ),
    }

    all_checks = {
        **{f"auto_{k}": v for k, v in auto_checks.items()},
        **{f"gated_{k}": v for k, v in gated_checks.items()},
    }
    return {
        "pass": all(all_checks.values()),
        "checks": all_checks,
        "auto_proposal_summary": {
            "id": auto_proposal.get("id"),
            "provider": auto_proposal.get("provider") or auto_proposal.get("requested_provider"),
            "requires_approval": auto_req,
            "status": auto_status,
            "job_id": auto_job_id,
            "job_status": auto_job_status,
            "auto_approved": auto_approved_flag,
        },
        "gated_proposal_summary": {
            "id": gated_proposal.get("id"),
            "provider": gated_proposal.get("provider") or gated_proposal.get("requested_provider"),
            "requires_approval": gated_req,
            "status": gated_status,
            "job_id": gated_proposal.get("job_id"),
            "self_approve_http_status": probe_http,
            "self_approve_error_code": probe_code,
        },
    }


def _extract_task_list_items(tasks_list_payload: Any) -> list[dict[str, Any]]:
    if isinstance(tasks_list_payload, list):
        return [x for x in tasks_list_payload if isinstance(x, dict)]
    if isinstance(tasks_list_payload, dict):
        for k in ("items", "tasks"):
            if isinstance(tasks_list_payload.get(k), list):
                return [x for x in tasks_list_payload[k] if isinstance(x, dict)]
    return []


def _extract_task_events_items(tasks_events_payload: Any) -> list[dict[str, Any]]:
    if isinstance(tasks_events_payload, list):
        return [x for x in tasks_events_payload if isinstance(x, dict)]
    if isinstance(tasks_events_payload, dict):
        for k in ("events", "items"):
            if isinstance(tasks_events_payload.get(k), list):
                return [x for x in tasks_events_payload[k] if isinstance(x, dict)]
    return []


def verify_s3_tasks_redaction_and_timeline(
    tasks_list_payload: Any,
    tasks_show_payload: dict[str, Any],
    tasks_events_payload: Any,
    *,
    visible_task_id: int,
    extra_redacted_keys: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """S3: Verify `tasks list / show / events` zero leaks, redaction contract, and timeline."""
    bundle = {
        "tasks_list": tasks_list_payload,
        "tasks_show": tasks_show_payload,
        "tasks_events": tasks_events_payload,
    }
    cred_leaks = find_credential_leaks_recursive(bundle)
    billing_leaks = find_billing_privacy_leaks_recursive(
        bundle, extra_redacted_keys=extra_redacted_keys
    )
    eval_hits = find_eval_keys_recursive(bundle)

    list_items = _extract_task_list_items(tasks_list_payload)
    list_ids = [
        tid
        for it in list_items
        if (tid := _extract_task_id(it)) is not None
    ]
    visible_in_list = visible_task_id in list_ids

    # Task show state-machine fields
    show_obj = (
        tasks_show_payload.get("task")
        if isinstance(tasks_show_payload.get("task"), dict)
        else tasks_show_payload
    )
    show_id = _extract_task_id(show_obj)
    show_kind = show_obj.get("kind")
    show_status = show_obj.get("status")
    show_created = _parse_iso_timestamp(show_obj.get("created_at"))

    # Events timeline fields & chronological ordering
    events = _extract_task_events_items(tasks_events_payload)
    events_nonempty = len(events) >= 1
    events_schema_ok = events_nonempty
    parsed_ts: list[float] = []
    event_types: list[str] = []
    for ev in events:
        ev_id = ev.get("id") if ev.get("id") is not None else ev.get("event_id")
        ev_type = (
            ev.get("event_type")
            or ev.get("event_kind")
            or ev.get("kind")
            or ev.get("type")
        )
        ev_ts = _parse_iso_timestamp(ev.get("created_at") or ev.get("timestamp"))
        if ev_id is None or not isinstance(ev_type, str) or not ev_type.strip() or ev_ts is None:
            events_schema_ok = False
        else:
            parsed_ts.append(ev_ts)
            event_types.append(ev_type)

    # Accept either ascending (oldest->newest) or descending (newest->oldest) monotonic timeline
    is_asc = all(parsed_ts[i] <= parsed_ts[i + 1] for i in range(len(parsed_ts) - 1))
    is_desc = all(parsed_ts[i] >= parsed_ts[i + 1] for i in range(len(parsed_ts) - 1))
    timeline_monotonic = events_nonempty and len(parsed_ts) == len(events) and (is_asc or is_desc)

    checks = {
        "zero_credential_leaks": len(cred_leaks) == 0,
        "zero_billing_or_privacy_leaks": len(billing_leaks) == 0,
        "zero_eval_keys": len(eval_hits) == 0,
        "visible_task_present_in_list": visible_in_list,
        "task_show_id_matches": show_id == visible_task_id,
        "task_show_kind_present": isinstance(show_kind, str) and len(show_kind.strip()) > 0,
        "task_show_status_valid": str(show_status) in VALID_TASK_STATUSES,
        "task_show_created_at_valid_iso": show_created is not None,
        "events_nonempty": events_nonempty,
        "events_schema_complete": events_schema_ok,
        "events_timeline_monotonic": timeline_monotonic,
    }

    return {
        "pass": all(checks.values()),
        "checks": checks,
        "observed": {
            "list_item_count": len(list_items),
            "visible_task_id": visible_task_id,
            "task_show_kind": show_kind,
            "task_show_status": show_status,
            "event_count": len(events),
            "event_types": event_types,
            "credential_leaks": cred_leaks,
            "billing_privacy_leaks": billing_leaks,
            "eval_key_hits": eval_hits,
        },
    }


def verify_s4_restricted_isolation_and_blind_guard(
    restricted_probes: list[dict[str, Any]],
    tasks_list_payload: Any,
    full_input_bundle: dict[str, Any],
) -> dict[str, Any]:
    """S4: Verify `requires_approval == true` tasks return exact `404` & blind-state guard."""
    list_items = _extract_task_list_items(tasks_list_payload)
    list_ids = {
        tid
        for it in list_items
        if (tid := _extract_task_id(it)) is not None
    }

    probe_results: list[dict[str, Any]] = []
    all_404_exact = len(restricted_probes) >= 1
    all_absent_from_list = True
    all_404_no_leak = True

    for probe in restricted_probes:
        tid = probe.get("task_id")
        endpoint = str(probe.get("endpoint") or "show")
        rc = probe.get("rc")
        http_status = _extract_http_status(probe)
        err_code = _extract_error_code(probe)
        payload = probe.get("payload")

        absent_from_list = not (isinstance(tid, int) and tid in list_ids)
        is_exact_404 = (
            isinstance(rc, int)
            and rc != 0
            and http_status == 404
            and err_code == "not_found"
        )

        # Verify 404 response payload leaks neither credentials nor existence/cost/provider hints
        cred_leaks = find_credential_leaks_recursive(payload)
        hint_leaks = find_billing_privacy_leaks_recursive(
            payload, extra_redacted_keys=_404_FORBIDDEN_LEAK_KEYS
        )
        no_payload_leak = len(cred_leaks) == 0 and len(hint_leaks) == 0

        all_404_exact = all_404_exact and is_exact_404
        all_absent_from_list = all_absent_from_list and absent_from_list
        all_404_no_leak = all_404_no_leak and no_payload_leak

        probe_results.append(
            {
                "task_id": tid,
                "endpoint": endpoint,
                "rc": rc,
                "http_status": http_status,
                "error_code": err_code,
                "exact_404": is_exact_404,
                "absent_from_tasks_list": absent_from_list,
                "zero_existence_or_cost_leak": no_payload_leak,
                "leaks": cred_leaks + hint_leaks,
            }
        )

    global_eval_hits = find_eval_keys_recursive(full_input_bundle)
    global_cred_leaks = find_credential_leaks_recursive(full_input_bundle)

    checks = {
        "restricted_probes_nonempty": len(restricted_probes) >= 1,
        "all_restricted_probes_exact_404_not_found": all_404_exact,
        "all_restricted_tasks_absent_from_list": all_absent_from_list,
        "all_404_responses_zero_existence_or_cost_leak": all_404_no_leak,
        "global_bundle_zero_eval_keys": len(global_eval_hits) == 0,
        "global_bundle_zero_credential_leaks": len(global_cred_leaks) == 0,
    }

    return {
        "pass": all(checks.values()),
        "checks": checks,
        "probe_results": probe_results,
        "global_eval_key_hits": global_eval_hits,
        "global_credential_leaks": global_cred_leaks,
    }


def run_acceptance_from_bundle(
    bundle: dict[str, Any],
    *,
    expected_build_id: str | None = None,
    expected_min_protocol: int = DEFAULT_MIN_PROTOCOL_VERSION,
    expected_role: str = DEFAULT_EXPECTED_ROLE,
    auto_approve_provider: str = DEFAULT_AUTO_APPROVE_PROVIDER,
) -> dict[str, Any]:
    """Run all 4 acceptance modules (S1..S4) deterministically on a collected payload bundle."""
    caps = bundle["capabilities"]
    whoami = bundle.get("whoami")

    s1 = verify_s1_capabilities(
        caps,
        whoami,
        expected_build_id=expected_build_id,
        expected_min_protocol=expected_min_protocol,
        expected_role=expected_role,
        auto_approve_provider=auto_approve_provider,
    )
    provider_map = s1["observed"]["provider_requires_approval_map"]
    model_map = s1["observed"].get("model_requires_approval_map") or {}

    s2 = verify_s2_approval_state_machine(
        bundle["auto_proposal"],
        bundle["gated_proposal"],
        bundle["gated_self_approve_probe"],
        provider_map=provider_map,
        model_map=model_map,
        gated_proposal_after_probe=bundle.get("gated_proposal_after_probe"),
        allow_cancelled_smoke=bool(bundle.get("allow_cancelled_smoke", False)),
    )

    visible_task_id = int(bundle["visible_task_id"])
    tasks_cap = s1["observed"].get("tasks_capability") or {}
    declared_redacted = frozenset(
        _normalize_key(k) for k in (tasks_cap.get("research_redacted_fields") or [])
    )
    s3 = verify_s3_tasks_redaction_and_timeline(
        bundle["tasks_list"],
        bundle["tasks_show"],
        bundle["tasks_events"],
        visible_task_id=visible_task_id,
        extra_redacted_keys=declared_redacted,
    )

    s4 = verify_s4_restricted_isolation_and_blind_guard(
        bundle["restricted_task_probes"],
        bundle["tasks_list"],
        bundle,
    )

    summary = {
        "S1_capabilities_contract": s1["pass"],
        "S2_approval_state_machine": s2["pass"],
        "S3_tasks_redaction_and_timeline": s3["pass"],
        "S4_restricted_404_and_blind_guard": s4["pass"],
        "overall_pass": s1["pass"] and s2["pass"] and s3["pass"] and s4["pass"],
    }

    return {
        "generated_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": bundle.get("mode", "fixture"),
        "summary": summary,
        "S1": s1,
        "S2": s2,
        "S3": s3,
        "S4": s4,
    }


# ---------------------------------------------------------------------------
# Wave 3A (PR #264 + PR #266) Extended Gate Verifiers (G1 / G2 / G5)
# ---------------------------------------------------------------------------

DEFAULT_WAVE3A_MODEL_COUNT = 30
DEFAULT_WAVE3A_EXEMPT_MODEL_IDS: frozenset[int] = frozenset(range(20, 29))
ARENA1_SENTINEL_WATERMARK_DATE = "2026-12-04"  # Arena 1 sentinel metadata baseline


def verify_g1_models_contract(
    models_payload: list[dict[str, Any]],
    caps_payload: dict[str, Any],
    *,
    expected_total: int = DEFAULT_WAVE3A_MODEL_COUNT,
    expected_exempt_ids: frozenset[int] = DEFAULT_WAVE3A_EXEMPT_MODEL_IDS,
    expected_exempt_provider: str = "codex",
) -> dict[str, Any]:
    """G1: Verify `llm-mine models` count, approval flags, capabilities parity, and zero leaks."""
    cap_models = extract_models_from_capabilities(caps_payload)
    models_list = [m for m in models_payload if isinstance(m, dict)]

    exempt_ids = {
        int(m["id"])
        for m in models_list
        if isinstance(m.get("id"), int) and m.get("requires_approval") is False
    }
    gated_ids = {
        int(m["id"])
        for m in models_list
        if isinstance(m.get("id"), int) and m.get("requires_approval") is True
    }
    exempt_providers = {
        str(m.get("provider_id"))
        for m in models_list
        if m.get("requires_approval") is False
    }
    all_bool_flags = len(models_list) > 0 and all(
        isinstance(m.get("requires_approval"), bool) for m in models_list
    )

    cred_leaks = find_credential_leaks_recursive({"models": models_list, "caps": caps_payload})
    eval_hits = find_eval_keys_recursive({"models": models_list, "caps": caps_payload})

    checks = {
        "models_total_matches_expected": len(models_list) == expected_total,
        "all_models_explicit_requires_approval_bool": all_bool_flags,
        "exempt_ids_exact_match": exempt_ids == set(expected_exempt_ids),
        "exempt_provider_matches": exempt_providers == {expected_exempt_provider},
        "all_other_models_require_approval": (
            len(gated_ids) == len(models_list) - len(expected_exempt_ids)
            and exempt_ids.isdisjoint(gated_ids)
        ),
        "models_exact_parity_with_capabilities": models_list == cap_models,
        "zero_credential_leaks": len(cred_leaks) == 0,
        "zero_eval_keys": len(eval_hits) == 0,
    }
    return {
        "pass": all(checks.values()),
        "checks": checks,
        "observed": {
            "total_models": len(models_list),
            "exempt_model_ids": sorted(exempt_ids),
            "gated_model_count": len(gated_ids),
            "exempt_providers": sorted(exempt_providers),
            "capabilities_models_count": len(cap_models),
            "credential_leaks": cred_leaks,
            "eval_key_hits": eval_hits,
        },
    }


def verify_g2_propose_validation(g2_bundle: dict[str, Any]) -> dict[str, Any]:
    """G2: Verify PR #264 required `--model-id`, preflight param rejection, and gated cancel."""
    p_missing = g2_bundle["missing_model_id"]
    p_temp = g2_bundle["unsupported_temperature"]
    p_effort = g2_bundle["invalid_reasoning_effort"]
    new_ids_after_neg = g2_bundle.get("after_negative_new_ids", [])

    before_app = g2_bundle["gated_show_before_approve"]
    probe_403 = g2_bundle["gated_self_approve_403"]
    after_app = g2_bundle["gated_show_after_approve"]
    after_cancel = g2_bundle["gated_show_after_cancel"]

    checks = {
        "missing_model_id_rejected_nonzero": int(p_missing.get("rc", 0)) != 0,
        "unsupported_temperature_rejected_400": (
            int(p_temp.get("rc", 0)) != 0 and _extract_http_status(p_temp) == 400
        ),
        "invalid_reasoning_effort_rejected_400": (
            int(p_effort.get("rc", 0)) != 0 and _extract_http_status(p_effort) == 400
        ),
        "negative_probes_created_zero_proposals": len(new_ids_after_neg) == 0,
        "gated_created_pending_with_null_job": (
            before_app.get("status") == "pending"
            and before_app.get("job_id") is None
            and before_app.get("requested_model_id") == 1
            and before_app.get("batch_size") == 4
        ),
        "gated_research_self_approve_403": (
            int(probe_403.get("rc", 0)) != 0
            and _extract_http_status(probe_403) == 403
            and _extract_error_code(probe_403) == "forbidden_role"
        ),
        "gated_post_403_unchanged_pending": (
            after_app.get("status") == "pending" and after_app.get("job_id") is None
        ),
        "gated_cancelled_cleanly_zero_cost": (
            after_cancel.get("status") == "cancelled" and after_cancel.get("job_id") is None
        ),
    }
    return {
        "pass": all(checks.values()),
        "checks": checks,
        "observed": {
            "gated_proposal_id": before_app.get("id"),
            "gated_terminal_status": after_cancel.get("status"),
            "negative_new_proposal_ids": list(new_ids_after_neg),
        },
    }


def verify_g5_watermark_sentinels(
    sentinels_post: list[dict[str, Any]],
    *,
    expected_count: int = 10,
    expected_date: str = ARENA1_SENTINEL_WATERMARK_DATE,
) -> dict[str, Any]:
    """G5: Verify all Arena 1 watermark sentinels remain intact with zero `eval` keys."""
    eval_hits = find_eval_keys_recursive(sentinels_post)
    intact_ids = [
        s.get("id")
        for s in sentinels_post
        if isinstance(s, dict) and s.get("discovery_end_date") == expected_date
    ]
    checks = {
        "sentinel_count_matches": len(sentinels_post) == expected_count,
        "all_sentinels_discovery_end_date_intact": len(intact_ids) == expected_count,
        "zero_eval_keys": len(eval_hits) == 0,
    }
    return {
        "pass": all(checks.values()),
        "checks": checks,
        "observed": {
            "total_sentinels": len(sentinels_post),
            "intact_count": len(intact_ids),
            "expected_discovery_end_date": expected_date,
            "eval_key_hits": eval_hits,
        },
    }


# ---------------------------------------------------------------------------
# Built-in Deterministic Dry-Run Fixture Builder
# ---------------------------------------------------------------------------


def build_sample_dry_run_fixture() -> dict[str, Any]:
    """Construct a clean, passing offline fixture simulating PR #264 & PR #266 contracts."""
    return {
        "mode": "dry_run_fixture",
        "capabilities": {
            "build_id": "pr266-preview-linux-x86_64",
            "server_version": "0.1.0",
            "protocol_version": 51,
            "auth": {"role": "research", "subject": "agent-research-mac"},
            "mining": {
                "providers": [
                    {
                        "name": "codex_cli",
                        "requires_approval": False,
                        "enabled": True,
                        "concurrency": 8,
                    },
                    {
                        "name": "openai_api",
                        "requires_approval": True,
                        "enabled": True,
                        "concurrency": 4,
                    },
                    {
                        "name": "deepseek_api",
                        "requires_approval": True,
                        "enabled": True,
                        "concurrency": 4,
                    },
                ],
                "arenas": {
                    "supported_ic_horizons": ["1d", "5d"],
                    "supports_5d_horizon": True,
                },
            },
            "tasks": {
                "research_visible_kinds": ["mining", "combine", "backtest", "factor_set"],
                "restricted_task_status": 404,
                "research_redacted_fields": [
                    "actual_cost_usd",
                    "billing_account",
                    "provider_api_key",
                ],
            },
        },
        "whoami": {
            "authenticated": True,
            "enabled": True,
            "role": "research",
            "username": "agent-research-mac",
            "via_token": True,
        },
        "auto_proposal": {
            "id": 42,
            "mining_arena_id": 4,
            "title": "v2m2_w4_01_fund_2022_cash_defensive_mid",
            "provider": "codex_cli",
            "requires_approval": False,
            "auto_approved": True,
            "status": "approved",
            "job_id": 3501,
            "task_id": 3501,
            "reviewer_subject": "auto",
            "reviewed_at": "2026-12-27T10:15:00Z",
            "job_progress": {
                "job_status": "running",
                "rounds_completed": 1,
                "generated_candidates": 8,
                "accepted_count": 0,
            },
        },
        "gated_proposal": {
            "id": 43,
            "mining_arena_id": 4,
            "title": "v2m2_paid_api_gated_probe",
            "provider": "openai_api",
            "requires_approval": True,
            "auto_approved": False,
            "status": "pending",
            "job_id": None,
            "task_id": None,
            "reviewer_subject": None,
            "reviewed_at": None,
        },
        "gated_self_approve_probe": {
            "rc": 1,
            "http_status": 403,
            "payload": {
                "error": {
                    "status": 403,
                    "code": "forbidden_role",
                    "message": "research role cannot approve proposals requiring admin review",
                }
            },
        },
        "gated_proposal_after_probe": {
            "id": 43,
            "mining_arena_id": 4,
            "provider": "openai_api",
            "requires_approval": True,
            "status": "pending",
            "job_id": None,
            "task_id": None,
            "reviewer_subject": None,
            "reviewed_at": None,
        },
        "visible_task_id": 3501,
        "tasks_list": {
            "total": 1,
            "items": [
                {
                    "id": 3501,
                    "kind": "mining",
                    "status": "running",
                    "proposal_id": 42,
                    "arena_id": 4,
                    "provider": "codex_cli",
                    "requires_approval": False,
                    "created_at": "2026-12-27T10:15:00Z",
                    "updated_at": "2026-12-27T10:16:30Z",
                }
            ],
        },
        "tasks_show": {
            "id": 3501,
            "kind": "mining",
            "status": "running",
            "proposal_id": 42,
            "arena_id": 4,
            "provider": "codex_cli",
            "requires_approval": False,
            "created_at": "2026-12-27T10:15:00Z",
            "started_at": "2026-12-27T10:15:03Z",
            "updated_at": "2026-12-27T10:16:30Z",
            "progress": {
                "rounds_completed": 1,
                "max_rounds": 25,
                "generated_candidates": 8,
            },
        },
        "tasks_events": {
            "task_id": 3501,
            "events": [
                {
                    "id": 9001,
                    "event_type": "task_queued",
                    "created_at": "2026-12-27T10:15:00Z",
                    "message": "auto-enqueued approval-exempt provider codex_cli",
                },
                {
                    "id": 9002,
                    "event_type": "task_started",
                    "created_at": "2026-12-27T10:15:03Z",
                    "message": "worker claimed mining task 3501",
                },
                {
                    "id": 9003,
                    "event_type": "round_completed",
                    "created_at": "2026-12-27T10:16:30Z",
                    "message": "round 1 completed (8 candidates)",
                },
            ],
        },
        "restricted_task_probes": [
            {
                "task_id": 3078,
                "endpoint": "show",
                "rc": 1,
                "http_status": 404,
                "payload": {
                    "error": {
                        "status": 404,
                        "code": "not_found",
                        "message": "task was not found",
                    }
                },
            },
            {
                "task_id": 3078,
                "endpoint": "events",
                "rc": 1,
                "http_status": 404,
                "payload": {
                    "error": {
                        "status": 404,
                        "code": "not_found",
                        "message": "task was not found",
                    }
                },
            },
        ],
    }


# ---------------------------------------------------------------------------
# Live Read-Only CLI Collector (Used ONLY when `--live` is explicitly passed)
# ---------------------------------------------------------------------------


def _run_cli(args: list[str], retries: int = 3) -> tuple[int, str, str]:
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


def _run_cli_json(args: list[str]) -> Any:
    full = [*args, "--json"] if "--json" not in args else list(args)
    rc, out, err = _run_cli(full)
    if rc != 0:
        raise RuntimeError(f"qsuite {' '.join(full)} failed (rc={rc}): {out or err}")
    return json.loads(out)


def _run_cli_probe(args: list[str]) -> dict[str, Any]:
    full = [*args, "--json"] if "--json" not in args else list(args)
    rc, out, err = _run_cli(full)
    raw = out or err
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        payload = {"raw": raw}
    http_status = (payload.get("error") or {}).get("status") if isinstance(payload, dict) else None
    return {"rc": rc, "http_status": http_status, "payload": payload}


def collect_live_bundle(
    *,
    auto_approve_proposal_id: int,
    gated_proposal_id: int,
    visible_task_id: int,
    restricted_task_ids: list[int],
    verify_self_approve_403: bool,
) -> dict[str, Any]:
    """Collect read-only live acceptance bundle from `qsuite` CLI (zero proposal creation)."""
    caps = _run_cli_json(["capabilities"])
    whoami = _run_cli_json(["auth", "whoami"])
    auto_prop = _run_cli_json(["llm-mine", "show", str(auto_approve_proposal_id)])
    gated_prop = _run_cli_json(["llm-mine", "show", str(gated_proposal_id)])

    if verify_self_approve_403:
        if gated_prop.get("status") != "pending":
            raise RuntimeError(
                f"Refusing self-approve 403 probe: proposal {gated_proposal_id} is not pending "
                f"(status={gated_prop.get('status')!r})"
            )
        self_approve_probe = _run_cli_probe(["llm-mine", "approve", str(gated_proposal_id)])
        gated_after = _run_cli_json(["llm-mine", "show", str(gated_proposal_id)])
    else:
        raise RuntimeError(
            "--live mode requires --verify-self-approve-403 to verify S2 research 403 RBAC "
            "against a known requires_approval=true pending proposal."
        )

    tasks_list = _run_cli_json(["tasks", "list", "--kind", "mining", "--limit", "100"])
    tasks_show = _run_cli_json(["tasks", "show", str(visible_task_id)])
    tasks_events = _run_cli_json(["tasks", "events", str(visible_task_id), "--limit", "100"])

    restricted_probes: list[dict[str, Any]] = []
    for tid in restricted_task_ids:
        for endpoint, cmd in (
            ("show", ["tasks", "show", str(tid)]),
            ("events", ["tasks", "events", str(tid), "--limit", "20"]),
        ):
            probe = _run_cli_probe(cmd)
            restricted_probes.append({"task_id": tid, "endpoint": endpoint, **probe})

    return {
        "mode": "live",
        "capabilities": caps,
        "whoami": whoami,
        "auto_proposal": auto_prop,
        "gated_proposal": gated_prop,
        "gated_self_approve_probe": self_approve_probe,
        "gated_proposal_after_probe": gated_after,
        "visible_task_id": visible_task_id,
        "tasks_list": tasks_list,
        "tasks_show": tasks_show,
        "tasks_events": tasks_events,
        "restricted_task_probes": restricted_probes,
    }


def _parse_int_csv(raw: str) -> list[int]:
    return [int(x.strip()) for x in raw.split(",") if x.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="PR #264 / PR #266 Alpha-side independent acceptance scaffold."
    )
    mode_grp = parser.add_mutually_exclusive_group(required=True)
    mode_grp.add_argument(
        "--dry-run-fixture",
        type=Path,
        help="Run 100% offline smoke test against a fixture JSON file.",
    )
    mode_grp.add_argument(
        "--dry-run-builtin",
        action="store_true",
        help="Run 100% offline smoke test against the built-in canonical PR #264/#266 fixture.",
    )
    mode_grp.add_argument(
        "--live",
        action="store_true",
        help="Run live read-only acceptance against qsuite CLI after PR #264/#266 deployment.",
    )

    parser.add_argument("--expected-build-id", type=str, default=None)
    parser.add_argument("--expected-min-protocol", type=int, default=DEFAULT_MIN_PROTOCOL_VERSION)
    parser.add_argument("--expected-role", type=str, default=DEFAULT_EXPECTED_ROLE)
    parser.add_argument("--auto-approve-provider", type=str, default=DEFAULT_AUTO_APPROVE_PROVIDER)

    # Live-mode IDs
    parser.add_argument("--auto-approve-proposal-id", type=int, default=None)
    parser.add_argument("--gated-proposal-id", type=int, default=None)
    parser.add_argument("--verify-self-approve-403", action="store_true")
    parser.add_argument("--visible-task-id", type=int, default=None)
    parser.add_argument("--restricted-task-ids", type=str, default="")

    parser.add_argument("--out", type=Path, default=None, help="Checked JSON report output path.")
    args = parser.parse_args(argv)

    if args.dry_run_fixture is not None:
        bundle = json.loads(args.dry_run_fixture.read_text(encoding="utf-8"))
        bundle.setdefault("mode", "dry_run_fixture")
    elif args.dry_run_builtin:
        bundle = build_sample_dry_run_fixture()
    else:
        missing = [
            name
            for name, val in (
                ("--auto-approve-proposal-id", args.auto_approve_proposal_id),
                ("--gated-proposal-id", args.gated_proposal_id),
                ("--visible-task-id", args.visible_task_id),
                ("--restricted-task-ids", args.restricted_task_ids.strip() or None),
            )
            if val is None
        ]
        if missing:
            raise SystemExit(f"--live mode missing required arguments: {', '.join(missing)}")
        bundle = collect_live_bundle(
            auto_approve_proposal_id=args.auto_approve_proposal_id,
            gated_proposal_id=args.gated_proposal_id,
            visible_task_id=args.visible_task_id,
            restricted_task_ids=_parse_int_csv(args.restricted_task_ids),
            verify_self_approve_403=args.verify_self_approve_403,
        )

    report = run_acceptance_from_bundle(
        bundle,
        expected_build_id=args.expected_build_id,
        expected_min_protocol=args.expected_min_protocol,
        expected_role=args.expected_role,
        auto_approve_provider=args.auto_approve_provider,
    )

    if args.out is not None:
        write_json_checked(report, args.out)

    print(json.dumps(report["summary"], indent=2))
    return 0 if report["summary"]["overall_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
