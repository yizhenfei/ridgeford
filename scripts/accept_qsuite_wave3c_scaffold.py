"""Parameterized dual-mode acceptance scaffold for QSuite Wave 3C (PR #279 / #281 / #271 / #275).

Supports two execution modes:
1. `--dry-run-fixture [PATH]` (DEFAULT, 100% offline): runs deterministic verification against
   either the built-in canonical Wave 3C fixture (when omitted or no path passed) or a local
   fixture JSON file. ZERO `qworker`, ZERO `qsuite` CLI calls, ZERO network access.
2. `--live`: strictly read-only live acceptance checks against `qsuite` CLI after Wave 3C PRs
   are deployed (guarded by an explicit read-only subcommand allowlist; NEVER calls
   `factor show`, `factor corr`, `gp start`, `llm-mine propose`, `factor-set`, `combine`,
   `study seed`, `backtest`, or `mining-arena create`). Gracefully returns `NOT_DEPLOYED` /
   `PENDING` / `SKIPPED` when target fields, arenas, or optional result JSON inputs are not
   yet present.

Covers 4 mandatory Wave 3C verification gates (C1..C4):
- Gate C1 (PR #279): composite `qsuite factor corr` nested-slot deadlock fix verification
  across `n=2` (`F#68490, F#69596`), `n=6`, and `n=15` on `Study 24` (`< 300s`, `failures == 0`,
  `worker_elapsed_ms > 0`, `attempts <= 2`), exact `fc_3322` Spearman anchor check
  (`max_abs_diff < 1e-6`), and `export-scores` calibration consistency (`MAE < 0.025`).
- Gate C2 (PR #281): GP `ExactDedup >110d` dynamic warmup + `auto_flip_sign=false` positive
  ICIR selection on `v2m2_gp_w1_smoke_30x3` (baseline `task 3363`, `f49b1f5`): `completed`,
  `0` `ExactDedup` warmup errors, `0` `worker disconnected`, `0` cross-leg `field_groups`
  leaks, `0.0%` negative HoF crowding (baseline `14/36 = 38.9%`), `0` wasted `gate1`
  negative-failed `window_probe` calls (baseline `18/42 = 42.9%`), plus non-blocking
  `CONDITIONAL` advisory probe for canonical `capabilities.factor_dsl` enum compatibility
  (`fundamental / cap_valuation / ohlcv`).
- Gate C3 (PR #271): dual PM-frozen `5d` primary admission arena contract validation
  (`--profile {all_stock_5d,csi800_5d,both}`):
  - `all_stock_5d` (`b9279fc`, `cn_a_sector_size_5d_2018_2024`): `0.009 / 0.22 / 15.0 / 0.25 / 0.80`;
  - `csi800_5d` (PM frozen `arena_id = 6`, `cn_a_csi800_sector_size_5d_2018_2024`):
    `0.009 / 0.22 / 15.0 / 0.10 / 0.80` (`universe == "000906.SH"`, `benchmark == "H00300.CSI"`,
    `fee_bps == 15.0`, `discovery_end_date == "2024-12-31"`),
  plus optional `F-9` `allow_replace` contract, fail-closed `Seg2 LOCKED`, and recursive
  zero-`"eval"`/`"evals"`-key hard guards.
- Gate C4 (PR #275): structured `proposal_id` / `job_id` foreign-key verification on
  `qsuite factor list --arena <ID> --limit 200 --json` and
  `qsuite mining-arena rejections <ID> --json` (configurable `--arena-id`, default `5`),
  enforcing field presence, non-null positive-int coverage, and clear `FAIL` / `PENDING`
  diagnostics with recursive `"eval"`/`"evals"` stripping on live responses.

Usage:
    # Default 100% offline dry-run (built-in canonical fixture):
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/accept_qsuite_wave3c_scaffold.py --dry-run-fixture

    # Dry-run with custom fixture JSON and checked report output:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/accept_qsuite_wave3c_scaffold.py \\
        --dry-run-fixture /path/to/wave3c_fixture.json \\
        --out scratch/wave3c_dryrun_report.json

    # Live read-only mode (after Wave 3C deployment; gracefully skips missing inputs):
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/accept_qsuite_wave3c_scaffold.py --live \\
        --c1-results-json scratch/c1_live_results.json \\
        --c2-results-json scratch/c2_live_results.json \\
        --out scratch/wave3c_live_report.json
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

# ---------------------------------------------------------------------------
# Wave 3C Constants & Read-Only Allowlist
# ---------------------------------------------------------------------------

IN_SAMPLE_CUTOFF = "2024-12-31"
STUDY_ID = 24

# Gate C1 (PR #279)
C1_REQUIRED_NS: tuple[int, ...] = (2, 6, 15)
C1_N2_ANCHOR_FACTORS: frozenset[int] = frozenset({68490, 69596})
C1_MAX_WALL_SECONDS = 300.0
C1_MAX_WORKER_MS = 300_000.0
C1_MAX_ATTEMPTS = 2
C1_FC3322_MAX_ABS_DIFF = 1e-6
C1_EXPORT_SCORES_MAX_MAE = 0.025
C1_OK_STATUSES: frozenset[str] = frozenset({"completed", "succeeded", "ok"})

# Gate C2 (PR #281)
C2_SMOKE_RUN_NAME = "v2m2_gp_w1_smoke_30x3"
C2_BASELINE_TASK_ID = 3363
C2_BASELINE_SHA = "f49b1f5"
C2_BASELINE_NEG_HOF_RATIO: tuple[int, int] = (14, 36)
C2_BASELINE_WASTED_PROBE_RATIO: tuple[int, int] = (18, 42)
C2_MIN_DYNAMIC_WARMUP_DAYS = 110
C2_CANONICAL_FIELD_GROUPS: tuple[str, ...] = ("fundamental", "cap_valuation", "ohlcv")

# Gate C3 (PR #271 + optional F-9 allow_replace): dual PM-frozen 5d reference profiles
EXPECTED_ARENA5: dict[str, Any] = {
    "name": "cn_a_sector_size_5d_2018_2024",
    "universe": "all-stock",
    "benchmark": "H00300.CSI",
    "end_date": IN_SAMPLE_CUTOFF,
    "discovery_end_date": IN_SAMPLE_CUTOFF,
    "fee_bps": 15.0,
    "neutralize": "sector_size",
    "min_rank_ic_5d": 0.009,
    "min_rank_ic_ir_5d": 0.22,
    "min_margin_bps": 15.0,
    "max_two_sided_turnover": 0.25,
    "min_rank_autocorr_1d": 0.80,
}

EXPECTED_ARENA6_CSI800: dict[str, Any] = {
    "arena_id": 6,
    "name": "cn_a_csi800_sector_size_5d_2018_2024",
    "universe": "000906.SH",
    "benchmark": "H00300.CSI",
    "end_date": IN_SAMPLE_CUTOFF,
    "discovery_end_date": IN_SAMPLE_CUTOFF,
    "fee_bps": 15.0,
    "neutralize": "sector_size",
    "min_rank_ic_5d": 0.009,
    "min_rank_ic_ir_5d": 0.22,
    "min_margin_bps": 15.0,
    "max_two_sided_turnover": 0.10,
    "min_rank_autocorr_1d": 0.80,
}

ARENA_5D_REFERENCE_PROFILES: dict[str, dict[str, Any]] = {
    "all_stock_5d": EXPECTED_ARENA5,
    "csi800_5d": EXPECTED_ARENA6_CSI800,
}

C3_VALID_PROFILES: tuple[str, ...] = ("all_stock_5d", "csi800_5d", "both")

# Gate C4 (PR #275): structured proposal_id / job_id foreign-key checks
C4_DEFAULT_ARENA_ID = 5
C4_FACTOR_LIST_LIMIT = 200
C4_REQUIRED_FOREIGN_KEYS: tuple[str, ...] = ("proposal_id", "job_id")

F9_DEFAULT_SCOPE = "intra_wave"
F9_MIN_DELTA_IR = 0.15
F9_MAX_CORR_VOL_DROP = 0.05
F9_MAX_CORR_LIQ_DROP = 0.15
F9_MIN_DUP_CORR_ABS = 0.60
F9_ALLOWED_LOCKED_SEG2_STATUSES: frozenset[str] = frozenset({"locked", "sealed", "pending"})
F9_FORBIDDEN_POST_STATUSES: frozenset[str] = frozenset({"deleted", "removed", "purged"})

READONLY_LIVE_SUBCOMMAND_ALLOWLIST: frozenset[tuple[str, ...]] = frozenset(
    {
        ("capabilities",),
        ("auth", "whoami"),
        ("study", "show"),
        ("factor", "list"),
        ("mining-arena", "list"),
        ("mining-arena", "show"),
        ("mining-arena", "rejections"),
        ("tasks", "show"),
        ("tasks", "events"),
        ("tasks", "list"),
    }
)

_BUILTIN_FIXTURE_SENTINEL = "__BUILTIN__"
_FLOAT_TOL = 1e-9

# ---------------------------------------------------------------------------
# Security, Redaction, Personal-Path & Blind-State Scanners (Fail-Closed)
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

_REDACTED_PLACEHOLDER_RE = re.compile(
    r"^(?:<REDACTED>|\[REDACTED\]|REDACTED|\*{3,}|<HIDDEN>|null|none|)$",
    flags=re.IGNORECASE,
)

_PERSONAL_PATH_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_])/(?:Users|home)/[A-Za-z0-9._-]+(?:/|(?=['\"\s`)\],;]|$))"
    r"|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+\\)"
)

_AUTO_NEG_RE = re.compile(r'output\s*=\s*["\']-\(')

_EXACT_DEDUP_ERROR_RE = re.compile(
    r"exact[\s_\-]*dedup[^\n]{0,120}(?:error|fail|crash|panic|overflow|exceed|insufficient|warmup\s+too\s+short|110d?\s+(?:limit|exceed|overflow|error|fail|short))"
    r"|(?:warmup\s+error|insufficient\s+warmup|110d?\s+(?:limit|exceed|overflow|fail))[^\n]{0,120}exact[\s_\-]*dedup",
    flags=re.IGNORECASE,
)

_WORKER_DISCONNECTED_RE = re.compile(
    r"\b(?:worker\s+disconnected|worker\s+lost|connection\s+reset|broken\s+pipe)\b",
    flags=re.IGNORECASE,
)

_ISO_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _normalize_key(key: Any) -> str:
    return str(key).strip().lower().replace("-", "_")


def _is_nonempty_unredacted(value: Any) -> bool:
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, str):
        return not bool(_REDACTED_PLACEHOLDER_RE.match(value.strip()))
    if isinstance(value, (list, dict)):
        return len(value) > 0
    return True


def _is_finite_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _float_eq(actual: Any, expected: float, tol: float = _FLOAT_TOL) -> bool:
    if not _is_finite_number(actual):
        return False
    return abs(float(actual) - expected) <= tol


def _extract_iso_date_prefix(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    m = _ISO_DATE_ONLY_RE.match(cleaned)
    return m.group(0) if m else None


def find_eval_keys_recursive(obj: Any, path: str = "$") -> list[str]:
    """Recursively locate any dictionary key named `"eval"` or `"evals"` at any nesting depth."""
    hits: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            child = f"{path}.{key}"
            if str(key) in {"eval", "evals"}:
                hits.append(child)
            hits.extend(find_eval_keys_recursive(value, child))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hits.extend(find_eval_keys_recursive(item, f"{path}[{idx}]"))
    return hits


def strip_eval_keys_recursive(obj: Any) -> Any:
    """Return a sanitized deep copy with any `"eval"` or `"evals"` dictionary keys removed.

    Used strictly when ingesting raw read-only live CLI list responses inside
    `collect_live_bundle()`; pre-write and acceptance guards remain fail-closed.
    """
    if isinstance(obj, dict):
        return {
            key: strip_eval_keys_recursive(value)
            for key, value in obj.items()
            if str(key) not in {"eval", "evals"}
        }
    if isinstance(obj, list):
        return [strip_eval_keys_recursive(item) for item in obj]
    return obj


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


def find_personal_paths_recursive(obj: Any, path: str = "$") -> list[dict[str, str]]:
    """Recursively scan string values for hardcoded personal home directories."""
    hits: list[dict[str, str]] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            hits.extend(find_personal_paths_recursive(value, f"{path}.{key}"))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hits.extend(find_personal_paths_recursive(item, f"{path}[{idx}]"))
    elif isinstance(obj, str):
        match = _PERSONAL_PATH_RE.search(obj)
        if match:
            hits.append({"path": path, "matched": match.group(0)})
    return hits


def assert_payload_safe_before_write(payload: Any) -> None:
    """Mandatory fail-closed pre-write blind-state, credential, and personal-path guard."""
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
    path_hits = find_personal_paths_recursive(payload)
    if path_hits:
        raise RuntimeError(
            f"Sanitization guard triggered: personal path(s) found at {path_hits[:5]}"
        )


def write_json_checked(payload: dict[str, Any], out_path: Path) -> None:
    """Validate zero-'eval', zero-credential, and zero-personal-path BEFORE writing JSON."""
    assert_payload_safe_before_write(payload)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Gate C1 — PR #279: Composite `qsuite factor corr` Nested-Slot Deadlock Fix
# ---------------------------------------------------------------------------


def _normalize_c1_runs(raw_runs: Any) -> list[dict[str, Any]]:
    if isinstance(raw_runs, dict):
        out: list[dict[str, Any]] = []
        for label, item in raw_runs.items():
            if not isinstance(item, dict):
                continue
            rec = dict(item)
            if "n" not in rec and isinstance(label, str) and label.lower().startswith("n"):
                suffix = label[1:]
                if suffix.isdigit():
                    rec["n"] = int(suffix)
            out.append(rec)
        return out
    if isinstance(raw_runs, list):
        return [dict(item) for item in raw_runs if isinstance(item, dict)]
    return []


def _extract_pair_lookup_from_runs(runs: list[dict[str, Any]]) -> dict[tuple[int, int], float]:
    lookup: dict[tuple[int, int], float] = {}
    for run in runs:
        pairs = run.get("pairs")
        if isinstance(pairs, list):
            for p in pairs:
                if not isinstance(p, dict):
                    continue
                fa = p.get("factor_a")
                fb = p.get("factor_b")
                val = p.get("corr") if p.get("corr") is not None else p.get("spearman")
                if _is_positive_int(fa) and _is_positive_int(fb) and _is_finite_number(val):
                    key = (min(fa, fb), max(fa, fb))
                    lookup[key] = float(val)
        matrix = run.get("matrix")
        fids = run.get("factor_ids")
        if isinstance(matrix, list) and isinstance(fids, list) and len(matrix) == len(fids):
            for i, row in enumerate(matrix):
                if not isinstance(row, list) or len(row) != len(fids):
                    continue
                for j, val in enumerate(row):
                    fa, fb = fids[i], fids[j]
                    if _is_positive_int(fa) and _is_positive_int(fb) and _is_finite_number(val):
                        key = (min(fa, fb), max(fa, fb))
                        lookup[key] = float(val)
    return lookup


def verify_gate_c1_factor_corr(
    c1_bundle: dict[str, Any],
    *,
    expected_study_id: int = STUDY_ID,
    required_ns: tuple[int, ...] = C1_REQUIRED_NS,
    n2_anchor_factors: frozenset[int] = C1_N2_ANCHOR_FACTORS,
    max_wall_seconds: float = C1_MAX_WALL_SECONDS,
    max_attempts: int = C1_MAX_ATTEMPTS,
    fc3322_max_abs_diff: float = C1_FC3322_MAX_ABS_DIFF,
    export_scores_max_mae: float = C1_EXPORT_SCORES_MAX_MAE,
) -> dict[str, Any]:
    """Gate C1: Verify PR #279 `factor corr` timing, deadlock absence, and numerical parity."""
    eval_hits = find_eval_keys_recursive(c1_bundle)
    cred_leaks = find_credential_leaks_recursive(c1_bundle)

    runs = _normalize_c1_runs(c1_bundle.get("runs"))
    pair_lookup = _extract_pair_lookup_from_runs(runs)

    runs_by_n: dict[int, dict[str, Any]] = {}
    tier_summaries: list[dict[str, Any]] = []
    all_study_ok = len(runs) > 0
    all_completed_ok = len(runs) > 0
    all_under_300s = len(runs) > 0
    all_worker_ms_pos = len(runs) > 0
    all_attempts_ok = len(runs) > 0
    all_dates_ok = True

    for run in runs:
        fids = run.get("factor_ids")
        fid_list = [int(x) for x in fids if _is_positive_int(x)] if isinstance(fids, list) else []
        n_val = run.get("n") if _is_positive_int(run.get("n")) else (len(fid_list) or None)
        if n_val is not None:
            runs_by_n[int(n_val)] = run

        study_ok = run.get("study_id") == expected_study_id
        status_str = str(run.get("status") or "").strip().lower()
        failures = run.get("failures")
        has_error = bool(run.get("error"))
        completed_ok = (
            status_str in C1_OK_STATUSES
            and isinstance(failures, int)
            and not isinstance(failures, bool)
            and failures == 0
            and not has_error
        )

        wall_s = run.get("wall_elapsed_s")
        worker_ms = run.get("worker_elapsed_ms")
        wall_ok = _is_finite_number(wall_s) and 0.0 < float(wall_s) < max_wall_seconds
        worker_pos_ok = _is_finite_number(worker_ms) and float(worker_ms) > 0.0
        worker_bound_ok = _is_finite_number(worker_ms) and float(worker_ms) < max_wall_seconds * 1000.0
        attempts = run.get("attempts")
        attempts_ok = (
            isinstance(attempts, int)
            and not isinstance(attempts, bool)
            and 1 <= attempts <= max_attempts
        )

        date_ok = True
        for dk in ("end_date", "segment_end_date"):
            if run.get(dk) is not None:
                parsed = _extract_iso_date_prefix(run.get(dk))
                if parsed is None or parsed > IN_SAMPLE_CUTOFF:
                    date_ok = False

        all_study_ok = all_study_ok and study_ok
        all_completed_ok = all_completed_ok and completed_ok
        all_under_300s = all_under_300s and wall_ok and worker_bound_ok
        all_worker_ms_pos = all_worker_ms_pos and worker_pos_ok
        all_attempts_ok = all_attempts_ok and attempts_ok
        all_dates_ok = all_dates_ok and date_ok

        tier_summaries.append(
            {
                "n": n_val,
                "study_id": run.get("study_id"),
                "factor_ids_count": len(fid_list),
                "status": status_str,
                "failures": failures,
                "wall_elapsed_s": wall_s,
                "worker_elapsed_ms": worker_ms,
                "attempts": attempts,
                "under_300s": wall_ok and worker_bound_ok,
                "worker_elapsed_ms_positive": worker_pos_ok,
                "attempts_le_max": attempts_ok,
                "in_sample_ok": date_ok,
            }
        )

    present_ns = sorted(runs_by_n)
    all_required_tiers_present = all(n in runs_by_n for n in required_ns)

    n2_run = runs_by_n.get(2)
    n2_fids = (
        frozenset(int(x) for x in n2_run.get("factor_ids", []) if _is_positive_int(x))
        if isinstance(n2_run, dict) and isinstance(n2_run.get("factor_ids"), list)
        else frozenset()
    )
    n2_anchor_exact = n2_fids == n2_anchor_factors

    # fc_3322 exact Spearman anchor reconciliation
    raw_anchors = c1_bundle.get("fc_3322_anchors")
    anchors_list = raw_anchors if isinstance(raw_anchors, list) else []
    anchor_diffs: list[float] = []
    anchors_all_matched = len(anchors_list) > 0
    anchor_details: list[dict[str, Any]] = []
    for item in anchors_list:
        if not isinstance(item, dict):
            anchors_all_matched = False
            continue
        fa = item.get("factor_a")
        fb = item.get("factor_b")
        exp_val = item.get("expected_corr")
        obs_val = item.get("observed_corr")
        if obs_val is None and _is_positive_int(fa) and _is_positive_int(fb):
            obs_val = pair_lookup.get((min(fa, fb), max(fa, fb)))
        if _is_finite_number(exp_val) and _is_finite_number(obs_val):
            diff = abs(float(obs_val) - float(exp_val))
            anchor_diffs.append(diff)
            anchor_details.append(
                {
                    "factor_a": fa,
                    "factor_b": fb,
                    "expected_corr": float(exp_val),
                    "observed_corr": float(obs_val),
                    "abs_diff": diff,
                }
            )
        else:
            anchors_all_matched = False

    fc_max_abs_diff = max(anchor_diffs) if anchor_diffs else None
    fc_diff_ok = anchors_all_matched and fc_max_abs_diff is not None and fc_max_abs_diff < fc3322_max_abs_diff

    # export-scores calibration consistency (strictly <= 2024-12-31)
    cal_blk = c1_bundle.get("export_scores_calibration")
    cal_dict = cal_blk if isinstance(cal_blk, dict) else {}
    for dk in ("end_date", "segment_end_date"):
        if cal_dict.get(dk) is not None:
            parsed = _extract_iso_date_prefix(cal_dict.get(dk))
            if parsed is None or parsed > IN_SAMPLE_CUTOFF:
                all_dates_ok = False

    raw_cal_pairs = cal_dict.get("pairs")
    cal_pairs = raw_cal_pairs if isinstance(raw_cal_pairs, list) else []
    cal_diffs: list[float] = []
    cal_all_matched = len(cal_pairs) > 0
    for item in cal_pairs:
        if not isinstance(item, dict):
            cal_all_matched = False
            continue
        fa = item.get("factor_a")
        fb = item.get("factor_b")
        exp_sc = item.get("export_scores_corr")
        fc_val = item.get("factor_corr")
        if fc_val is None and _is_positive_int(fa) and _is_positive_int(fb):
            fc_val = pair_lookup.get((min(fa, fb), max(fa, fb)))
        if _is_finite_number(exp_sc) and _is_finite_number(fc_val):
            cal_diffs.append(abs(float(fc_val) - float(exp_sc)))
        else:
            cal_all_matched = False

    cal_mae = mean(cal_diffs) if cal_diffs else None
    cal_mae_ok = cal_all_matched and cal_mae is not None and cal_mae < export_scores_max_mae

    checks = {
        "all_required_tiers_present": all_required_tiers_present,
        "n2_anchor_factors_exact": n2_anchor_exact,
        "all_runs_study_24": all_study_ok,
        "all_runs_completed_zero_failures": all_completed_ok,
        "all_runs_under_300s": all_under_300s,
        "all_runs_worker_elapsed_ms_positive": all_worker_ms_pos,
        "all_runs_attempts_le_2": all_attempts_ok,
        "all_dates_in_sample_le_2024_12_31": all_dates_ok,
        "fc_3322_anchors_matched": anchors_all_matched,
        "fc_3322_max_abs_diff_lt_1e6": fc_diff_ok,
        "export_scores_calibration_matched": cal_all_matched,
        "export_scores_mae_lt_0_025": cal_mae_ok,
        "zero_eval_keys": len(eval_hits) == 0,
        "zero_credential_leaks": len(cred_leaks) == 0,
    }
    passed = all(checks.values())
    return {
        "gate": "C1",
        "pr": "#279",
        "status": "PASS" if passed else "FAIL",
        "pass": passed,
        "checks": checks,
        "observed": {
            "present_ns": present_ns,
            "n2_factor_ids": sorted(n2_fids),
            "tiers": tier_summaries,
            "fc_3322_anchor_count": len(anchor_details),
            "fc_3322_max_abs_diff": fc_max_abs_diff,
            "fc_3322_anchors": anchor_details,
            "export_scores_pair_count": len(cal_diffs),
            "export_scores_mae": round(cal_mae, 8) if cal_mae is not None else None,
            "eval_key_hits": eval_hits,
            "credential_leaks": cred_leaks,
        },
    }


# ---------------------------------------------------------------------------
# Gate C2 — PR #281: GP `ExactDedup >110d` Warmup & `auto_flip_sign=false`
# ---------------------------------------------------------------------------


def _collect_text_lines(obj: Any) -> list[str]:
    lines: list[str] = []
    if isinstance(obj, str):
        lines.append(obj)
    elif isinstance(obj, list):
        for item in obj:
            lines.extend(_collect_text_lines(item))
    elif isinstance(obj, dict):
        for key in ("message", "error", "detail", "log", "text", "reason"):
            val = obj.get(key)
            if isinstance(val, str):
                lines.append(val)
    return lines


def _is_negative_hof_elite(elite: dict[str, Any]) -> bool:
    if elite.get("sign_flipped") is True or elite.get("auto_negated") is True:
        return True
    expr_toml = elite.get("expr_toml")
    if isinstance(expr_toml, str) and _AUTO_NEG_RE.search(expr_toml):
        return True
    for key in ("raw_rank_ic_ir", "rank_ic_ir", "raw_ir"):
        val = elite.get(key)
        if _is_finite_number(val) and float(val) < 0.0:
            return True
    return False


def _is_gate1_neg_failed_candidate(cand: dict[str, Any]) -> bool:
    if cand.get("gate1_passed") is not False:
        return False
    if cand.get("sign_negative") is True or cand.get("sign_flipped") is True:
        return True
    for key in ("raw_rank_ic_ir", "rank_ic_ir", "raw_ir"):
        val = cand.get(key)
        if _is_finite_number(val) and float(val) < 0.0:
            return True
    reason = str(cand.get("gate1_fail_reason") or "").lower()
    return any(tok in reason for tok in ("neg", "flip", "negative"))


def _evaluate_field_groups_enum_compat(
    c2_bundle: dict[str, Any],
    capabilities: dict[str, Any] | None,
) -> dict[str, Any]:
    """Non-blocking advisory check for canonical `capabilities.factor_dsl` field_groups."""
    canonical = set(C2_CANONICAL_FIELD_GROUPS)
    dsl_groups: set[str] = set()
    if isinstance(capabilities, dict):
        dsl_blk = capabilities.get("factor_dsl")
        if isinstance(dsl_blk, dict) and isinstance(dsl_blk.get("builtin_fields"), list):
            for entry in dsl_blk["builtin_fields"]:
                if isinstance(entry, dict) and isinstance(entry.get("field_group"), str):
                    dsl_groups.add(entry["field_group"])

    probe = c2_bundle.get("field_groups_compat_probe")
    if isinstance(probe, dict):
        req = {str(g) for g in (probe.get("requested_field_groups") or [])}
        resolved = {str(g) for g in (probe.get("resolved_groups") or req)}
        accepted = probe.get("accepted") is True
        covers_canonical = canonical.issubset(req | resolved) if req or resolved else False
        compatible = accepted and canonical.issubset(req) and (
            not probe.get("resolved_groups") or canonical.issubset(resolved)
        )
        return {
            "advisory_status": "PASS" if compatible else "CONDITIONAL",
            "source": "field_groups_compat_probe",
            "canonical_required": list(C2_CANONICAL_FIELD_GROUPS),
            "canonical_present_in_factor_dsl": sorted(canonical & dsl_groups) if dsl_groups else None,
            "requested_field_groups": sorted(req),
            "resolved_groups": sorted(resolved) if probe.get("resolved_groups") else None,
            "accepted": accepted,
            "covers_canonical": covers_canonical,
            "error": probe.get("error"),
            "note": (
                "GP space.field_groups accepts canonical factor_dsl enums"
                if compatible
                else "Non-blocking CONDITIONAL: GP space.field_groups has not yet confirmed "
                "full compatibility with canonical factor_dsl enums (fundamental/cap_valuation/ohlcv)"
            ),
        }

    # Fallback: inspect capabilities.gp.field_groups when explicit probe is absent
    gp_cap = capabilities.get("gp") if isinstance(capabilities, dict) else None
    if isinstance(gp_cap, dict):
        gp_groups = gp_cap.get("field_groups")
        if not isinstance(gp_groups, list):
            space = gp_cap.get("space")
            gp_groups = space.get("field_groups") if isinstance(space, dict) else None
        if isinstance(gp_groups, list):
            gp_set = {str(g) for g in gp_groups}
            compatible = canonical.issubset(gp_set)
            return {
                "advisory_status": "PASS" if compatible else "CONDITIONAL",
                "source": "capabilities.gp.field_groups",
                "canonical_required": list(C2_CANONICAL_FIELD_GROUPS),
                "gp_field_groups": sorted(gp_set),
                "missing_canonical": sorted(canonical - gp_set),
                "note": (
                    "capabilities.gp.field_groups includes all canonical enums"
                    if compatible
                    else "Non-blocking CONDITIONAL: missing canonical enum(s) in capabilities.gp.field_groups"
                ),
            }

    return {
        "advisory_status": "CONDITIONAL",
        "source": "unavailable",
        "canonical_required": list(C2_CANONICAL_FIELD_GROUPS),
        "canonical_present_in_factor_dsl": sorted(canonical & dsl_groups) if dsl_groups else None,
        "note": (
            "Non-blocking CONDITIONAL: no GP field_groups enum compatibility probe or "
            "capabilities.gp.field_groups metadata supplied"
        ),
    }


def verify_gate_c2_gp_dedup_and_hof(
    c2_bundle: dict[str, Any],
    capabilities: dict[str, Any] | None = None,
    *,
    expected_run_name: str = C2_SMOKE_RUN_NAME,
    min_warmup_days: int = C2_MIN_DYNAMIC_WARMUP_DAYS,
) -> dict[str, Any]:
    """Gate C2: Verify PR #281 GP ExactDedup >110d warmup, auto_flip_sign=false, and HoF purity."""
    combined_for_scan = {"gate_c2": c2_bundle}
    eval_hits = find_eval_keys_recursive(combined_for_scan)
    cred_leaks = find_credential_leaks_recursive(combined_for_scan)

    gp_run = c2_bundle.get("gp_run") if isinstance(c2_bundle.get("gp_run"), dict) else {}
    run_name = gp_run.get("name")
    run_status = str(gp_run.get("status") or "").strip().lower()
    auto_flip_sign = gp_run.get("auto_flip_sign")
    max_lookback_days = gp_run.get("max_lookback_days")

    allowed_groups = {str(g) for g in (gp_run.get("allowed_field_groups") or [])}
    forbidden_groups = {str(g) for g in (gp_run.get("forbidden_field_groups") or [])}

    # Explicit counters + event/log text scanning
    explicit_dedup_errs = gp_run.get("exact_dedup_warmup_errors", 0)
    explicit_disc_errs = gp_run.get("worker_disconnected_errors", 0)
    text_lines = _collect_text_lines(gp_run.get("events")) + _collect_text_lines(gp_run.get("logs"))
    if isinstance(gp_run.get("error"), str):
        text_lines.append(gp_run["error"])
    if isinstance(gp_run.get("stop_reason"), str):
        text_lines.append(gp_run["stop_reason"])

    dedup_regex_hits = [ln for ln in text_lines if _EXACT_DEDUP_ERROR_RE.search(ln)]
    disc_regex_hits = [ln for ln in text_lines if _WORKER_DISCONNECTED_RE.search(ln)]

    dedup_err_count = (
        int(explicit_dedup_errs)
        if isinstance(explicit_dedup_errs, int) and not isinstance(explicit_dedup_errs, bool)
        else 1
    ) + len(dedup_regex_hits)
    disc_err_count = (
        int(explicit_disc_errs)
        if isinstance(explicit_disc_errs, int) and not isinstance(explicit_disc_errs, bool)
        else 1
    ) + len(disc_regex_hits)

    # HoF negative-sign crowding audit
    hof_raw = c2_bundle.get("hof_elites")
    hof_elites = [e for e in hof_raw if isinstance(e, dict)] if isinstance(hof_raw, list) else []
    hof_total = len(hof_elites)
    neg_hof_items: list[Any] = []
    cross_leg_leaks: list[dict[str, Any]] = []

    for elite in hof_elites:
        eid = elite.get("id") or elite.get("name")
        if _is_negative_hof_elite(elite):
            neg_hof_items.append(eid)
        egs = {str(g) for g in (elite.get("field_groups") or [])}
        leaked = sorted((egs & forbidden_groups) | ((egs - allowed_groups) if allowed_groups else set()))
        if leaked:
            cross_leg_leaks.append({"scope": "hof_elite", "id": eid, "leaked_groups": leaked})

    neg_hof_count = len(neg_hof_items)
    neg_hof_rate = (neg_hof_count / hof_total) if hof_total > 0 else None

    # Candidate window_probe waste & cross-leg audit
    cands_raw = c2_bundle.get("candidates")
    candidates = [c for c in cands_raw if isinstance(c, dict)] if isinstance(cands_raw, list) else []
    wasted_probe_ids: list[Any] = []
    gate1_neg_failed_total = 0

    for cand in candidates:
        cid = cand.get("id") or cand.get("name")
        cgs = {str(g) for g in (cand.get("field_groups") or [])}
        if cgs:
            leaked = sorted(
                (cgs & forbidden_groups) | ((cgs - allowed_groups) if allowed_groups else set())
            )
            if leaked:
                cross_leg_leaks.append({"scope": "candidate", "id": cid, "leaked_groups": leaked})

        if _is_gate1_neg_failed_candidate(cand):
            gate1_neg_failed_total += 1
            calls = cand.get("window_probe_calls")
            probed = cand.get("window_probe_executed") is True or (
                isinstance(calls, int) and not isinstance(calls, bool) and calls > 0
            )
            if probed:
                wasted_probe_ids.append(cid)

    wp_stats = (
        c2_bundle.get("window_probe_stats")
        if isinstance(c2_bundle.get("window_probe_stats"), dict)
        else {}
    )
    stat_waste = wp_stats.get("gate1_neg_failed_window_probe_waste", 0)
    stat_waste_int = (
        int(stat_waste)
        if isinstance(stat_waste, int) and not isinstance(stat_waste, bool)
        else 1
    )
    wasted_probe_count = stat_waste_int + len(wasted_probe_ids)

    # Non-blocking canonical enum compatibility advisory
    enum_compat = _evaluate_field_groups_enum_compat(c2_bundle, capabilities)

    checks = {
        "run_name_matches_smoke_target": run_name == expected_run_name,
        "status_is_completed": run_status == "completed",
        "auto_flip_sign_is_false": auto_flip_sign is False,
        "exact_dedup_warmup_gt_110d_exercised": (
            _is_finite_number(max_lookback_days) and float(max_lookback_days) > float(min_warmup_days)
        ),
        "zero_exact_dedup_warmup_errors": dedup_err_count == 0,
        "zero_worker_disconnected_errors": disc_err_count == 0,
        "zero_cross_leg_field_group_leaks": len(cross_leg_leaks) == 0,
        "hof_nonempty": hof_total > 0,
        "neg_hof_crowding_rate_zero": neg_hof_count == 0 and neg_hof_rate == 0.0,
        "gate1_neg_failed_window_probe_waste_zero": wasted_probe_count == 0,
        "zero_eval_keys": len(eval_hits) == 0,
        "zero_credential_leaks": len(cred_leaks) == 0,
    }
    hard_pass = all(checks.values())
    if not hard_pass:
        status = "FAIL"
    elif enum_compat["advisory_status"] == "CONDITIONAL":
        status = "CONDITIONAL_PASS"
    else:
        status = "PASS"

    return {
        "gate": "C2",
        "pr": "#281",
        "status": status,
        "pass": hard_pass,
        "checks": checks,
        "advisories": {"field_groups_canonical_enum_compat": enum_compat},
        "observed": {
            "run_name": run_name,
            "baseline_ref": {"task_id": C2_BASELINE_TASK_ID, "sha": C2_BASELINE_SHA},
            "status": run_status,
            "auto_flip_sign": auto_flip_sign,
            "max_lookback_days": max_lookback_days,
            "exact_dedup_error_count": dedup_err_count,
            "exact_dedup_regex_hits": dedup_regex_hits[:5],
            "worker_disconnected_count": disc_err_count,
            "worker_disconnected_regex_hits": disc_regex_hits[:5],
            "hof_total": hof_total,
            "neg_hof_count": neg_hof_count,
            "neg_hof_rate": round(neg_hof_rate, 6) if neg_hof_rate is not None else None,
            "baseline_neg_hof_rate": round(
                C2_BASELINE_NEG_HOF_RATIO[0] / C2_BASELINE_NEG_HOF_RATIO[1], 4
            ),
            "neg_hof_ids": neg_hof_items[:10],
            "gate1_neg_failed_total": gate1_neg_failed_total,
            "wasted_window_probe_count": wasted_probe_count,
            "wasted_window_probe_ids": wasted_probe_ids[:10],
            "baseline_wasted_probe_rate": round(
                C2_BASELINE_WASTED_PROBE_RATIO[0] / C2_BASELINE_WASTED_PROBE_RATIO[1], 4
            ),
            "cross_leg_leaks": cross_leg_leaks[:10],
            "eval_key_hits": eval_hits,
            "credential_leaks": cred_leaks,
        },
    }


# ---------------------------------------------------------------------------
# Gate C3 — PR #271: Arena 5 (5d) Contract, Optional F-9 `allow_replace`, Seg2
# ---------------------------------------------------------------------------


def validate_allow_replace_event(
    event: dict[str, Any],
    *,
    min_delta_ir: float = F9_MIN_DELTA_IR,
    max_corr_vol_drop: float = F9_MAX_CORR_VOL_DROP,
    max_corr_liq_drop: float = F9_MAX_CORR_LIQ_DROP,
) -> dict[str, Any]:
    """Validate a single executed F-9 `allow_replace` event against all guardrails."""
    issues: list[str] = []

    scope = str(event.get("scope") or "").strip().lower()
    explicit_cross = event.get("explicit_cross_wave_override") is True
    scope_ok = scope == F9_DEFAULT_SCOPE or (scope == "cross_wave" and explicit_cross)
    if not scope_ok:
        issues.append(f"invalid_scope:{scope!r}(explicit_override={explicit_cross})")

    anc_ir = event.get("anchor_ir")
    cand_ir = event.get("candidate_ir")
    delta_ir = (
        float(cand_ir) - float(anc_ir)
        if _is_finite_number(anc_ir) and _is_finite_number(cand_ir)
        else (float(event["delta_ir"]) if _is_finite_number(event.get("delta_ir")) else None)
    )
    delta_ir_ok = delta_ir is not None and delta_ir >= min_delta_ir - _FLOAT_TOL
    if not delta_ir_ok:
        issues.append(f"delta_ir_below_threshold:{delta_ir}")

    anc_flip = event.get("anchor_auto_negated")
    cand_flip = event.get("candidate_auto_negated")
    flip_replace_ok = not (anc_flip is False and cand_flip is True)
    if not flip_replace_ok:
        issues.append("sign_flipped_candidate_replaced_native_positive_anchor")

    anc_cvol = event.get("anchor_corr_vol")
    cand_cvol = event.get("candidate_corr_vol")
    cvol_ok = True
    if _is_finite_number(anc_cvol) and _is_finite_number(cand_cvol):
        if float(cand_cvol) - float(anc_cvol) < -max_corr_vol_drop - _FLOAT_TOL:
            cvol_ok = False
            issues.append(f"corr_vol_degraded:{float(anc_cvol):.4f}->{float(cand_cvol):.4f}")
    else:
        cvol_ok = False
        issues.append("missing_corr_vol_metrics")

    anc_cliq = event.get("anchor_corr_liq")
    cand_cliq = event.get("candidate_corr_liq")
    cliq_ok = True
    if _is_finite_number(anc_cliq) and _is_finite_number(cand_cliq):
        a_liq = float(anc_cliq)
        c_liq = float(cand_cliq)
        if a_liq >= 0.0 and c_liq < 0.0:
            cliq_ok = False
            issues.append(f"corr_liq_flipped_negative:{a_liq:.4f}->{c_liq:.4f}")
        elif c_liq - a_liq < -max_corr_liq_drop - _FLOAT_TOL:
            cliq_ok = False
            issues.append(f"corr_liq_drop_exceeded:{a_liq:.4f}->{c_liq:.4f}")
        elif a_liq < 0.0 and c_liq < a_liq - _FLOAT_TOL:
            cliq_ok = False
            issues.append(f"corr_liq_further_degraded:{a_liq:.4f}->{c_liq:.4f}")
    else:
        cliq_ok = False
        issues.append("missing_corr_liq_metrics")

    post_status = event.get("anchor_post_status")
    post_status_ok = True
    if post_status is not None:
        ps_norm = str(post_status).strip().lower()
        if ps_norm in F9_FORBIDDEN_POST_STATUSES or ps_norm != "superseded":
            post_status_ok = False
            issues.append(f"invalid_anchor_post_status:{post_status!r}")

    # Optional structured lineage fields validation (only enforced when present)
    struct_keys = ("dup_of_factor_id", "dup_corr", "replaced_by_factor_id")
    has_any_struct = any(k in event and event.get(k) is not None for k in struct_keys)
    struct_ok = True
    if has_any_struct:
        if "dup_of_factor_id" in event and event.get("dup_of_factor_id") is not None:
            dof = event["dup_of_factor_id"]
            if not _is_positive_int(dof) or (
                _is_positive_int(event.get("anchor_id")) and dof != event["anchor_id"]
            ):
                struct_ok = False
                issues.append(f"invalid_dup_of_factor_id:{dof!r}")
        if "dup_corr" in event and event.get("dup_corr") is not None:
            dc = event["dup_corr"]
            if not _is_finite_number(dc) or not (
                F9_MIN_DUP_CORR_ABS - _FLOAT_TOL <= abs(float(dc)) <= 1.0 + _FLOAT_TOL
            ):
                struct_ok = False
                issues.append(f"invalid_dup_corr:{dc!r}")
        if "replaced_by_factor_id" in event and event.get("replaced_by_factor_id") is not None:
            rbf = event["replaced_by_factor_id"]
            if not _is_positive_int(rbf) or (
                _is_positive_int(event.get("candidate_id")) and rbf != event["candidate_id"]
            ):
                struct_ok = False
                issues.append(f"invalid_replaced_by_factor_id:{rbf!r}")

    return {
        "anchor_id": event.get("anchor_id"),
        "candidate_id": event.get("candidate_id"),
        "scope_ok": scope_ok,
        "delta_ir": round(delta_ir, 6) if delta_ir is not None else None,
        "delta_ir_ok": delta_ir_ok,
        "flip_replace_ok": flip_replace_ok,
        "style_non_degradation_ok": cvol_ok and cliq_ok,
        "post_status_ok": post_status_ok,
        "structured_fields_present": has_any_struct,
        "structured_fields_ok": struct_ok,
        "pass": scope_ok and delta_ir_ok and flip_replace_ok and cvol_ok and cliq_ok and post_status_ok and struct_ok,
        "issues": issues,
    }


def verify_study24_seg2_locked(study_payload: dict[str, Any] | None) -> dict[str, Any]:
    """Verify Study 24 remains at Segment 1 (`<= 2024-12-31`) with Segment 2 strictly LOCKED."""
    raw = study_payload if isinstance(study_payload, dict) else {}
    study = raw.get("study") if isinstance(raw.get("study"), dict) else raw
    segs = study.get("segments") if isinstance(study.get("segments"), list) else []

    seg1: dict[str, Any] | None = None
    seg2: dict[str, Any] | None = None
    for idx, seg in enumerate(segs):
        if not isinstance(seg, dict):
            continue
        seq = seg.get("seq") if seg.get("seq") is not None else seg.get("segment_seq")
        if seq == 1 or (seq is None and idx == 0):
            seg1 = seg
        elif seq == 2 or (seq is None and idx == 1):
            seg2 = seg

    seg1_end = _extract_iso_date_prefix(seg1.get("end_date")) if seg1 else None
    seg2_status = (
        str(seg2.get("status")).strip().lower()
        if seg2 is not None and seg2.get("status") is not None
        else None
    )
    seg2_locked = (
        seg2 is not None
        and seg2.get("unlocked_at") is None
        and not bool(seg2.get("is_unlocked", False))
        and (seg2_status is None or seg2_status in F9_ALLOWED_LOCKED_SEG2_STATUSES)
    )

    checks = {
        "study24_present_and_id_24": study.get("id") == STUDY_ID,
        "study24_current_segment_seq_is_1": study.get("current_segment_seq") == 1,
        "study24_seg1_end_date_le_2024_12_31": seg1_end == IN_SAMPLE_CUTOFF,
        "study24_seg2_locked": seg2_locked,
    }
    return {
        "pass": all(checks.values()),
        "checks": checks,
        "observed": {
            "study_id": study.get("id"),
            "current_segment_seq": study.get("current_segment_seq"),
            "seg1_end_date": seg1_end,
            "seg2_unlocked_at": seg2.get("unlocked_at") if seg2 else "<missing>",
            "seg2_status": seg2_status,
            "seg2_is_unlocked": seg2.get("is_unlocked") if seg2 else None,
        },
    }


def verify_arena_5d_profile(
    arena_wrap: dict[str, Any],
    *,
    profile: str = "all_stock_5d",
) -> dict[str, Any]:
    """Validate an arena metadata payload against one PM-frozen `5d` reference profile."""
    if profile not in ARENA_5D_REFERENCE_PROFILES:
        raise ValueError(
            f"Unsupported Gate C3 profile {profile!r}; expected one of {sorted(ARENA_5D_REFERENCE_PROFILES)}"
        )
    expected = ARENA_5D_REFERENCE_PROFILES[profile]
    raw_wrap = arena_wrap if isinstance(arena_wrap, dict) else {}
    arena = raw_wrap.get("arena") if isinstance(raw_wrap.get("arena"), dict) else raw_wrap
    raw_horizon = (
        arena["primary_ic_horizon"]
        if "primary_ic_horizon" in arena
        else arena.get("ic_horizon")
    )
    horizon_ok = raw_horizon is None or str(raw_horizon).strip().lower() in {"5", "5d"}
    raw_min_ic = (
        arena["min_rank_ic_5d"]
        if "min_rank_ic_5d" in arena
        else arena.get("min_rank_ic")
    )
    if "min_rank_ic_ir_5d" in arena:
        min_ic_ir_ok = _float_eq(arena.get("min_rank_ic_ir_5d"), expected["min_rank_ic_ir_5d"])
        observed_min_ic_ir = arena.get("min_rank_ic_ir_5d")
        observed_min_ic_ann_ir = None
    elif "min_rank_ic_ann_ir" in arena:
        ann_ir = arena.get("min_rank_ic_ann_ir")
        expected_ann_ir = 1.531
        min_ic_ir_ok = _is_finite_number(ann_ir) and (
            abs(float(ann_ir) - expected_ann_ir) <= 1e-6
            or abs(float(ann_ir) / math.sqrt(242.0 / 5.0) - expected["min_rank_ic_ir_5d"]) <= 1e-3
        )
        observed_min_ic_ir = None
        observed_min_ic_ann_ir = ann_ir
    else:
        min_ic_ir_ok = False
        observed_min_ic_ir = None
        observed_min_ic_ann_ir = None

    if profile == "all_stock_5d":
        checks: dict[str, bool] = {
            "arena_name_matches": arena.get("name") == expected["name"],
            "arena_end_date_is_2024_12_31": (
                _extract_iso_date_prefix(arena.get("end_date")) == expected["end_date"]
            ),
            "arena_fee_bps_is_15": _float_eq(arena.get("fee_bps"), expected["fee_bps"]),
            "arena_neutralize_is_sector_size": arena.get("neutralize") == expected["neutralize"],
            "arena_min_rank_ic_5d_is_0_009": _float_eq(
                raw_min_ic, expected["min_rank_ic_5d"]
            ),
            "arena_min_rank_ic_ir_5d_is_0_22": min_ic_ir_ok,
            "arena_min_margin_bps_is_15": _float_eq(
                arena.get("min_margin_bps"), expected["min_margin_bps"]
            ),
            "arena_max_two_sided_turnover_is_0_25": _float_eq(
                arena.get("max_two_sided_turnover"), expected["max_two_sided_turnover"]
            ),
            "arena_min_rank_autocorr_1d_is_0_80": _float_eq(
                arena.get("min_rank_autocorr_1d"), expected["min_rank_autocorr_1d"]
            ),
            "arena_primary_ic_horizon_valid_if_present": horizon_ok,
        }
    else:
        raw_disc = (
            arena["discovery_end_date"]
            if "discovery_end_date" in arena
            else arena.get("end_date")
        )
        raw_end = (
            arena["end_date"]
            if "end_date" in arena
            else arena.get("discovery_end_date")
        )
        aid = arena.get("id") if "id" in arena else arena.get("arena_id")
        checks = {
            "arena_name_matches": arena.get("name") == expected["name"],
            "arena_id_is_6_if_present": aid is None or aid == expected["arena_id"],
            "arena_universe_is_000906_sh": arena.get("universe") == expected["universe"],
            "arena_benchmark_is_h00300_csi": arena.get("benchmark") == expected["benchmark"],
            "arena_fee_bps_is_15": _float_eq(arena.get("fee_bps"), expected["fee_bps"]),
            "arena_neutralize_is_sector_size": arena.get("neutralize") == expected["neutralize"],
            "arena_discovery_end_date_is_2024_12_31": (
                _extract_iso_date_prefix(raw_disc) == expected["discovery_end_date"]
            ),
            "arena_end_date_is_2024_12_31": (
                _extract_iso_date_prefix(raw_end) == expected["end_date"]
            ),
            "arena_min_rank_ic_5d_is_0_009": _float_eq(
                raw_min_ic, expected["min_rank_ic_5d"]
            ),
            "arena_min_rank_ic_ir_5d_is_0_22": min_ic_ir_ok,
            "arena_min_margin_bps_is_15": _float_eq(
                arena.get("min_margin_bps"), expected["min_margin_bps"]
            ),
            "arena_max_two_sided_turnover_is_0_10": _float_eq(
                arena.get("max_two_sided_turnover"), expected["max_two_sided_turnover"]
            ),
            "arena_min_rank_autocorr_1d_is_0_80": _float_eq(
                arena.get("min_rank_autocorr_1d"), expected["min_rank_autocorr_1d"]
            ),
            "arena_primary_ic_horizon_valid_if_present": horizon_ok,
        }

    return {
        "profile": profile,
        "status": "PASS" if all(checks.values()) else "FAIL",
        "pass": all(checks.values()),
        "checks": checks,
        "observed": {
            "id": arena.get("id") if "id" in arena else arena.get("arena_id"),
            "name": arena.get("name"),
            "universe": arena.get("universe"),
            "benchmark": arena.get("benchmark"),
            "end_date": arena.get("end_date"),
            "discovery_end_date": arena.get("discovery_end_date"),
            "fee_bps": arena.get("fee_bps"),
            "neutralize": arena.get("neutralize"),
            "primary_ic_horizon": raw_horizon,
            "min_rank_ic_5d": raw_min_ic,
            "min_rank_ic_ir_5d": observed_min_ic_ir,
            "min_rank_ic_ann_ir": observed_min_ic_ann_ir,
            "min_margin_bps": arena.get("min_margin_bps"),
            "max_two_sided_turnover": arena.get("max_two_sided_turnover"),
            "min_rank_autocorr_1d": arena.get("min_rank_autocorr_1d"),
        },
    }


def verify_dual_arena_5d_profiles(
    all_stock_arena: dict[str, Any],
    csi800_arena: dict[str, Any],
) -> dict[str, Any]:
    """One-call helper validating both PM-frozen `5d` reference arena profiles together."""
    all_stock_res = verify_arena_5d_profile(all_stock_arena, profile="all_stock_5d")
    csi800_res = verify_arena_5d_profile(csi800_arena, profile="csi800_5d")
    return {
        "pass": all_stock_res["pass"] and csi800_res["pass"],
        "profiles": {
            "all_stock_5d": all_stock_res,
            "csi800_5d": csi800_res,
        },
    }


def verify_gate_c3_arena5_and_allow_replace(
    c3_bundle: dict[str, Any],
    study_24: dict[str, Any] | None = None,
    *,
    profile: str = "both",
) -> dict[str, Any]:
    """Gate C3: Verify PR #271 dual `5d` arena contract(s), optional F-9 allow_replace, and Seg2."""
    if profile not in C3_VALID_PROFILES:
        raise ValueError(f"Unsupported Gate C3 profile {profile!r}; expected one of {C3_VALID_PROFILES}")

    scan_target = {"gate_c3": c3_bundle, "study_24": study_24}
    eval_hits = find_eval_keys_recursive(scan_target)
    cred_leaks = find_credential_leaks_recursive(scan_target)

    arena_wrap = c3_bundle.get("arena") if isinstance(c3_bundle.get("arena"), dict) else {}
    csi800_wrap = (
        c3_bundle.get("arena_csi800") if isinstance(c3_bundle.get("arena_csi800"), dict) else None
    )

    checks: dict[str, bool] = {}
    profiles_observed: dict[str, Any] = {}
    primary_observed: dict[str, Any] = {}

    if profile == "all_stock_5d":
        res_all = verify_arena_5d_profile(arena_wrap, profile="all_stock_5d")
        checks.update(res_all["checks"])
        profiles_observed["all_stock_5d"] = res_all
        primary_observed = res_all["observed"]
    elif profile == "csi800_5d":
        target = csi800_wrap if csi800_wrap is not None else arena_wrap
        res_csi = verify_arena_5d_profile(target, profile="csi800_5d")
        checks.update(res_csi["checks"])
        profiles_observed["csi800_5d"] = res_csi
        primary_observed = res_csi["observed"]
    else:
        res_all = verify_arena_5d_profile(arena_wrap, profile="all_stock_5d")
        checks.update(res_all["checks"])
        profiles_observed["all_stock_5d"] = res_all
        primary_observed = res_all["observed"]
        if csi800_wrap is not None:
            res_csi = verify_arena_5d_profile(csi800_wrap, profile="csi800_5d")
            for k, v in res_csi["checks"].items():
                checks[f"csi800_{k}"] = v
            profiles_observed["csi800_5d"] = res_csi
        else:
            profiles_observed["csi800_5d"] = {"status": "NOT_PRESENT_OPTIONAL"}

    # Optional F-9 allow_replace verification
    ar_cfg = c3_bundle.get("allow_replace")
    allow_replace_summary: dict[str, Any]
    if not isinstance(ar_cfg, dict) or ar_cfg.get("deployed") is False:
        allow_replace_summary = {
            "status": "NOT_DEPLOYED",
            "structured_fields_status": "NOT_APPLICABLE",
            "event_count": 0,
            "event_results": [],
            "blocked_probe_count": 0,
        }
    else:
        default_scope = ar_cfg.get("default_scope")
        min_dir = ar_cfg.get("min_delta_ir")
        forbid_flip = ar_cfg.get("forbid_flip_replace_native_pos")
        preserve_lineage = ar_cfg.get("preserve_lineage")

        events_raw = ar_cfg.get("events") if isinstance(ar_cfg.get("events"), list) else []
        executed_results = [
            validate_allow_replace_event(ev)
            for ev in events_raw
            if isinstance(ev, dict) and ev.get("executed", True) is True
        ]
        blocked_raw = (
            ar_cfg.get("blocked_probes") if isinstance(ar_cfg.get("blocked_probes"), list) else []
        )
        blocked_ok = all(isinstance(bp, dict) and bp.get("executed") is False for bp in blocked_raw)

        any_struct_present = any(r["structured_fields_present"] for r in executed_results)
        all_struct_ok = all(r["structured_fields_ok"] for r in executed_results)

        checks["allow_replace_default_scope_intra_wave"] = default_scope == F9_DEFAULT_SCOPE
        checks["allow_replace_min_delta_ir_ge_0_15"] = (
            _is_finite_number(min_dir) and float(min_dir) >= F9_MIN_DELTA_IR - _FLOAT_TOL
        )
        checks["allow_replace_forbids_flip_replace_native_pos_flag"] = (
            forbid_flip is None or forbid_flip is True
        )
        checks["allow_replace_preserves_lineage_flag"] = (
            preserve_lineage is None or preserve_lineage is True
        )
        checks["allow_replace_scope_respected"] = all(r["scope_ok"] for r in executed_results)
        checks["allow_replace_delta_ir_ge_0_15"] = all(r["delta_ir_ok"] for r in executed_results)
        checks["allow_replace_zero_flip_replace_native_pos"] = all(
            r["flip_replace_ok"] for r in executed_results
        )
        checks["allow_replace_style_non_degradation"] = all(
            r["style_non_degradation_ok"] for r in executed_results
        )
        checks["allow_replace_anchor_superseded_not_deleted"] = all(
            r["post_status_ok"] for r in executed_results
        )
        checks["allow_replace_blocked_probes_not_executed"] = blocked_ok
        checks["allow_replace_structured_fields_valid"] = all_struct_ok

        ar_ok = all(
            v for k, v in checks.items() if k.startswith("allow_replace_")
        )
        allow_replace_summary = {
            "status": "PASS" if ar_ok else "FAIL",
            "default_scope": default_scope,
            "min_delta_ir": min_dir,
            "structured_fields_status": (
                ("PRESENT_VALID" if all_struct_ok else "PRESENT_INVALID")
                if any_struct_present
                else "NOT_PRESENT_OPTIONAL"
            ),
            "event_count": len(executed_results),
            "event_results": executed_results,
            "blocked_probe_count": len(blocked_raw),
            "blocked_probes_ok": blocked_ok,
        }

    # Study 24 Seg2 LOCKED assertion
    seg2_check = verify_study24_seg2_locked(
        study_24 if study_24 is not None else c3_bundle.get("study_24")
    )
    checks.update(seg2_check["checks"])
    checks["zero_eval_keys"] = len(eval_hits) == 0
    checks["zero_credential_leaks"] = len(cred_leaks) == 0

    passed = all(checks.values())
    return {
        "gate": "C3",
        "pr": "#271",
        "status": "PASS" if passed else "FAIL",
        "pass": passed,
        "checks": checks,
        "observed": {
            "profile": profile,
            "arena": primary_observed,
            "profiles": profiles_observed,
            "allow_replace": allow_replace_summary,
            "study_24_seg2": seg2_check["observed"],
            "eval_key_hits": eval_hits,
            "credential_leaks": cred_leaks,
        },
    }


# ---------------------------------------------------------------------------
# Gate C4 — PR #275: Structured `proposal_id` / `job_id` Foreign Keys
# ---------------------------------------------------------------------------


def _extract_record_items(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        items = raw.get("items")
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict)]
    return []


def _extract_fk_field(
    record: dict[str, Any],
    key: str,
    nested_keys: tuple[str, ...],
) -> tuple[bool, Any]:
    if key in record:
        return True, record[key]
    for nested_name in nested_keys:
        sub = record.get(nested_name)
        if isinstance(sub, dict) and key in sub:
            return True, sub[key]
    return False, None


def _audit_fk_collection(
    records: list[dict[str, Any]],
    *,
    nested_keys: tuple[str, ...],
) -> dict[str, Any]:
    total = len(records)
    prop_present = 0
    job_present = 0
    prop_valid = 0
    job_valid = 0
    both_valid = 0
    distinct_proposals: set[int] = set()
    distinct_jobs: set[int] = set()
    missing_field_count = 0
    null_or_invalid_count = 0

    for rec in records:
        p_pres, p_val = _extract_fk_field(rec, "proposal_id", nested_keys)
        j_pres, j_val = _extract_fk_field(rec, "job_id", nested_keys)
        if p_pres:
            prop_present += 1
        if j_pres:
            job_present += 1
        if not (p_pres and j_pres):
            missing_field_count += 1

        p_ok = p_pres and _is_positive_int(p_val)
        j_ok = j_pres and _is_positive_int(j_val)
        if p_ok:
            prop_valid += 1
            distinct_proposals.add(int(p_val))
        if j_ok:
            job_valid += 1
            distinct_jobs.add(int(j_val))
        if p_ok and j_ok:
            both_valid += 1
        elif (p_pres and not p_ok) or (j_pres and not j_ok):
            null_or_invalid_count += 1

    if total == 0:
        state = "EMPTY"
    elif prop_present == 0 and job_present == 0:
        state = "MISSING_FIELDS"
    elif prop_present < total or job_present < total:
        state = "PARTIAL_FIELDS_MISSING"
    elif both_valid < total:
        state = "NULL_OR_INVALID_VALUES"
    else:
        state = "FULL_COVERAGE"

    return {
        "total": total,
        "proposal_id_present_count": prop_present,
        "job_id_present_count": job_present,
        "proposal_id_non_null_count": prop_valid,
        "job_id_non_null_count": job_valid,
        "both_non_null_count": both_valid,
        "proposal_id_coverage": round(prop_valid / total, 6) if total > 0 else 0.0,
        "job_id_coverage": round(job_valid / total, 6) if total > 0 else 0.0,
        "both_coverage": round(both_valid / total, 6) if total > 0 else 0.0,
        "distinct_proposal_ids": sorted(distinct_proposals),
        "distinct_job_ids": sorted(distinct_jobs),
        "missing_field_count": missing_field_count,
        "null_or_invalid_count": null_or_invalid_count,
        "state": state,
    }


def verify_gate_c4_pr275_foreign_keys(
    c4_bundle: dict[str, Any],
    *,
    expected_arena_id: int | None = None,
    min_non_null_coverage: float = 1.0,
    allow_pending_on_missing_fields: bool = False,
) -> dict[str, Any]:
    """Gate C4: Verify PR #275 structured `proposal_id` / `job_id` foreign keys."""
    eval_hits = find_eval_keys_recursive(c4_bundle)
    cred_leaks = find_credential_leaks_recursive(c4_bundle)

    bundle_arena_id = c4_bundle.get("arena_id")
    if expected_arena_id is not None:
        arena_id_ok = bundle_arena_id == expected_arena_id
    else:
        arena_id_ok = _is_positive_int(bundle_arena_id)

    allow_pending = allow_pending_on_missing_fields or bool(
        c4_bundle.get("allow_pending_on_missing_fields", False)
    )

    factors = _extract_record_items(c4_bundle.get("factor_list"))
    rejections = _extract_record_items(c4_bundle.get("rejections"))

    f_audit = _audit_fk_collection(factors, nested_keys=("factor", "arena_membership"))
    r_audit = _audit_fk_collection(rejections, nested_keys=("candidate",))

    observed_proposals = set(f_audit["distinct_proposal_ids"]) | set(r_audit["distinct_proposal_ids"])
    observed_jobs = set(f_audit["distinct_job_ids"]) | set(r_audit["distinct_job_ids"])

    raw_exp_props = c4_bundle.get("expected_proposal_ids")
    exp_props = (
        {int(x) for x in raw_exp_props if _is_positive_int(x)}
        if isinstance(raw_exp_props, list)
        else None
    )
    raw_exp_jobs = c4_bundle.get("expected_job_ids")
    exp_jobs = (
        {int(x) for x in raw_exp_jobs if _is_positive_int(x)}
        if isinstance(raw_exp_jobs, list)
        else None
    )

    exp_props_ok = exp_props is None or exp_props.issubset(observed_proposals)
    exp_jobs_ok = exp_jobs is None or exp_jobs.issubset(observed_jobs)

    checks = {
        "arena_id_matches": arena_id_ok,
        "factor_list_nonempty": f_audit["total"] > 0,
        "factor_list_fields_present": (
            f_audit["total"] > 0 and f_audit["missing_field_count"] == 0
        ),
        "factor_list_non_null_coverage_ok": (
            f_audit["total"] > 0
            and f_audit["both_coverage"] >= min_non_null_coverage - _FLOAT_TOL
        ),
        "rejections_nonempty": r_audit["total"] > 0,
        "rejections_fields_present": (
            r_audit["total"] > 0 and r_audit["missing_field_count"] == 0
        ),
        "rejections_non_null_coverage_ok": (
            r_audit["total"] > 0
            and r_audit["both_coverage"] >= min_non_null_coverage - _FLOAT_TOL
        ),
        "expected_proposal_ids_covered": exp_props_ok,
        "expected_job_ids_covered": exp_jobs_ok,
        "zero_eval_keys": len(eval_hits) == 0,
        "zero_credential_leaks": len(cred_leaks) == 0,
    }

    passed = all(checks.values())
    pending_eligible = (
        not passed
        and len(eval_hits) == 0
        and len(cred_leaks) == 0
        and allow_pending
        and arena_id_ok
        and (f_audit["state"] == "MISSING_FIELDS" or r_audit["state"] == "MISSING_FIELDS")
        and f_audit["state"] not in {"NULL_OR_INVALID_VALUES", "PARTIAL_FIELDS_MISSING"}
        and r_audit["state"] not in {"NULL_OR_INVALID_VALUES", "PARTIAL_FIELDS_MISSING"}
    )

    if passed:
        status = "PASS"
        diagnosis = (
            "PR #275 structured proposal_id/job_id foreign keys present with full required coverage"
        )
    elif pending_eligible:
        status = "PENDING"
        diagnosis = (
            "PENDING: PR #275 foreign-key fields (proposal_id/job_id) are not yet deployed "
            f"(factor_list={f_audit['state']}, rejections={r_audit['state']})"
        )
    else:
        status = "FAIL"
        failed_keys = [k for k, v in checks.items() if not v]
        diagnosis = (
            f"FAIL: PR #275 foreign-key check failed "
            f"(factor_list={f_audit['state']}, rejections={r_audit['state']}, "
            f"failed={failed_keys})"
        )

    return {
        "gate": "C4",
        "pr": "#275",
        "status": status,
        "pass": passed,
        "diagnosis": diagnosis,
        "checks": checks,
        "observed": {
            "arena_id": bundle_arena_id,
            "min_non_null_coverage": min_non_null_coverage,
            "factor_list": f_audit,
            "rejections": r_audit,
            "expected_proposal_ids_missing": (
                sorted(exp_props - observed_proposals) if exp_props is not None else []
            ),
            "expected_job_ids_missing": (
                sorted(exp_jobs - observed_jobs) if exp_jobs is not None else []
            ),
            "eval_key_hits": eval_hits,
            "credential_leaks": cred_leaks,
        },
    }


# ---------------------------------------------------------------------------
# Top-Level Orchestrator
# ---------------------------------------------------------------------------


def _is_deferred_gate(gate_input: Any) -> bool:
    return isinstance(gate_input, dict) and gate_input.get("status") in {
        "SKIPPED",
        "NOT_DEPLOYED",
        "PENDING",
    }


def _deferred_gate_result(gate_id: str, pr: str, gate_input: dict[str, Any]) -> dict[str, Any]:
    st = str(gate_input["status"])
    return {
        "gate": gate_id,
        "pr": pr,
        "status": st,
        "pass": False,
        "reason": str(gate_input.get("reason") or f"{gate_id} deferred ({st})"),
        "checks": {},
        "observed": {},
    }


def run_wave3c_acceptance(
    bundle: dict[str, Any],
    *,
    profile: str | None = None,
) -> dict[str, Any]:
    """Execute Wave 3C Gates C1..C4 plus global blind-state & security guards."""
    capabilities = bundle.get("capabilities") if isinstance(bundle.get("capabilities"), dict) else None
    study_24 = bundle.get("study_24") if isinstance(bundle.get("study_24"), dict) else None
    resolved_profile = profile if profile is not None else str(bundle.get("profile") or "both")
    if resolved_profile not in C3_VALID_PROFILES:
        raise ValueError(
            f"Unsupported Gate C3 profile {resolved_profile!r}; expected one of {C3_VALID_PROFILES}"
        )

    raw_c1 = bundle.get("gate_c1")
    if raw_c1 is None:
        c1 = _deferred_gate_result("C1", "#279", {"status": "SKIPPED", "reason": "missing gate_c1 input"})
    elif _is_deferred_gate(raw_c1):
        c1 = _deferred_gate_result("C1", "#279", raw_c1)
    else:
        c1 = verify_gate_c1_factor_corr(raw_c1)

    raw_c2 = bundle.get("gate_c2")
    if raw_c2 is None:
        c2 = _deferred_gate_result("C2", "#281", {"status": "SKIPPED", "reason": "missing gate_c2 input"})
    elif _is_deferred_gate(raw_c2):
        c2 = _deferred_gate_result("C2", "#281", raw_c2)
    else:
        c2 = verify_gate_c2_gp_dedup_and_hof(raw_c2, capabilities=capabilities)

    raw_c3 = bundle.get("gate_c3")
    if raw_c3 is None:
        c3 = _deferred_gate_result("C3", "#271", {"status": "SKIPPED", "reason": "missing gate_c3 input"})
    elif _is_deferred_gate(raw_c3):
        c3 = _deferred_gate_result("C3", "#271", raw_c3)
    else:
        c3 = verify_gate_c3_arena5_and_allow_replace(
            raw_c3,
            study_24=study_24,
            profile=resolved_profile,
        )

    raw_c4 = bundle.get("gate_c4")
    if raw_c4 is None:
        c4 = _deferred_gate_result("C4", "#275", {"status": "SKIPPED", "reason": "missing gate_c4 input"})
    elif _is_deferred_gate(raw_c4):
        c4 = _deferred_gate_result("C4", "#275", raw_c4)
    else:
        c4 = verify_gate_c4_pr275_foreign_keys(raw_c4)

    global_eval_hits = find_eval_keys_recursive(bundle)
    global_cred_leaks = find_credential_leaks_recursive(bundle)
    global_personal_paths = find_personal_paths_recursive(bundle)
    global_seg2_ok = verify_study24_seg2_locked(study_24)["pass"] if study_24 is not None else True

    global_guards_pass = (
        len(global_eval_hits) == 0
        and len(global_cred_leaks) == 0
        and len(global_personal_paths) == 0
        and global_seg2_ok
    )

    gate_statuses = [c1["status"], c2["status"], c3["status"], c4["status"]]
    if not global_guards_pass or "FAIL" in gate_statuses:
        overall_status = "FAIL"
    elif "NOT_DEPLOYED" in gate_statuses:
        overall_status = "NOT_DEPLOYED"
    elif "PENDING" in gate_statuses:
        overall_status = "PENDING"
    elif "SKIPPED" in gate_statuses:
        overall_status = "SKIPPED"
    elif "CONDITIONAL_PASS" in gate_statuses:
        overall_status = "CONDITIONAL_PASS"
    else:
        overall_status = "PASS"

    return {
        "generated_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": str(bundle.get("mode") or "dry_run_fixture"),
        "summary": {
            "C1_pr279_factor_corr": c1["status"],
            "C2_pr281_gp_dedup_hof": c2["status"],
            "C3_pr271_arena5_allow_replace": c3["status"],
            "C3_profile": resolved_profile,
            "C4_pr275_foreign_keys": c4["status"],
            "global_guards_pass": global_guards_pass,
            "overall_status": overall_status,
            "overall_pass": overall_status in {"PASS", "CONDITIONAL_PASS"},
        },
        "global_guards": {
            "zero_eval_keys": len(global_eval_hits) == 0,
            "eval_key_hits": global_eval_hits,
            "zero_credential_leaks": len(global_cred_leaks) == 0,
            "credential_leaks": global_cred_leaks,
            "zero_personal_paths": len(global_personal_paths) == 0,
            "personal_path_hits": global_personal_paths,
            "study24_seg2_locked": global_seg2_ok,
        },
        "C1": c1,
        "C2": c2,
        "C3": c3,
        "C4": c4,
    }


# ---------------------------------------------------------------------------
# Built-in Canonical Offline Dry-Run Fixture
# ---------------------------------------------------------------------------


def build_wave3c_dry_run_fixture() -> dict[str, Any]:
    """Return a clean, deterministic, 100% offline canonical Wave 3C fixture (ALL PASS)."""
    n6_ids = [68490, 69596, 68742, 69912, 70089, 70773]
    n15_ids = [
        68490,
        69596,
        68742,
        69912,
        70089,
        70773,
        69685,
        69687,
        69699,
        69791,
        69796,
        69984,
        69985,
        70132,
        70313,
    ]
    return {
        "mode": "dry_run_fixture",
        "capabilities": {
            "build_id": "wave3c-fixture-linux-x86_64",
            "server_version": "0.1.0",
            "protocol_version": 52,
            "auth": {"role": "research", "subject": "agent-research-offline"},
            "factor_dsl": {
                "builtin_fields": [
                    {"name": "ocf_ttm", "field_group": "fundamental", "markets": ["cn_a"]},
                    {"name": "circ_cap", "field_group": "cap_valuation", "markets": ["cn_a"]},
                    {"name": "close", "field_group": "ohlcv", "markets": ["cn_a"]},
                ]
            },
            "gp": {
                "auto_flip_sign_supported": True,
                "exact_dedup_dynamic_warmup": True,
                "space": {"field_groups": ["fundamental", "cap_valuation", "ohlcv"]},
            },
        },
        "study_24": {
            "study": {
                "id": 24,
                "name": "ridgeford_abs_v2",
                "fee_bps": 15.0,
                "current_segment_seq": 1,
                "segments": [
                    {
                        "seq": 1,
                        "start_date": "2018-01-02",
                        "end_date": "2024-12-31",
                        "status": "active",
                        "unlocked_at": "2026-12-27T05:27:18Z",
                    },
                    {
                        "seq": 2,
                        "start_date": "2025-01-02",  # Seg2 LOCKED boundary
                        "end_date": None,
                        "status": "locked",
                        "is_unlocked": False,
                        "unlocked_at": None,
                    },
                ],
            }
        },
        "gate_c1": {
            "runs": [
                {
                    "n": 2,
                    "study_id": 24,
                    "factor_ids": [68490, 69596],
                    "status": "completed",
                    "failures": 0,
                    "wall_elapsed_s": 4.2,
                    "worker_elapsed_ms": 3850,
                    "attempts": 1,
                    "end_date": "2024-12-31",
                    "pairs": [
                        {"factor_a": 68490, "factor_b": 69596, "corr": 0.2810453},
                    ],
                },
                {
                    "n": 6,
                    "study_id": 24,
                    "factor_ids": n6_ids,
                    "status": "completed",
                    "failures": 0,
                    "wall_elapsed_s": 11.8,
                    "worker_elapsed_ms": 10940,
                    "attempts": 1,
                    "end_date": "2024-12-31",
                    "pairs": [
                        {"factor_a": 68490, "factor_b": 68742, "corr": 0.4125002},
                        {"factor_a": 69596, "factor_b": 69912, "corr": 0.1942000},
                    ],
                },
                {
                    "n": 15,
                    "study_id": 24,
                    "factor_ids": n15_ids,
                    "status": "completed",
                    "failures": 0,
                    "wall_elapsed_s": 28.4,
                    "worker_elapsed_ms": 26720,
                    "attempts": 1,
                    "end_date": "2024-12-31",
                    "pairs": [
                        {"factor_a": 68490, "factor_b": 69687, "corr": 0.2431000},
                        {"factor_a": 69596, "factor_b": 70089, "corr": 0.1758000},
                    ],
                },
            ],
            "fc_3322_anchors": [
                {
                    "factor_a": 68490,
                    "factor_b": 69596,
                    "expected_corr": 0.2810450,
                    "observed_corr": 0.2810453,
                },
                {
                    "factor_a": 68490,
                    "factor_b": 68742,
                    "expected_corr": 0.4125000,
                },
            ],
            "export_scores_calibration": {
                "end_date": "2024-12-31",
                "pairs": [
                    {"factor_a": 68490, "factor_b": 69596, "export_scores_corr": 0.2855},
                    {"factor_a": 68490, "factor_b": 68742, "export_scores_corr": 0.4080},
                    {"factor_a": 69596, "factor_b": 69912, "export_scores_corr": 0.2005},
                    {"factor_a": 68490, "factor_b": 69687, "export_scores_corr": 0.2470},
                ],
            },
        },
        "gate_c2": {
            "gp_run": {
                "name": "v2m2_gp_w1_smoke_30x3",
                "task_id": 3410,
                "status": "completed",
                "auto_flip_sign": False,
                "max_lookback_days": 120,
                "allowed_field_groups": ["fundamental", "cap_valuation", "ohlcv"],
                "forbidden_field_groups": ["intraday", "ownership", "etf"],
                "exact_dedup_warmup_errors": 0,
                "worker_disconnected_errors": 0,
                "events": [
                    {
                        "event_id": 1,
                        "message": "ExactDedup dynamic warmup initialized for lookback=120d",
                    },
                    {
                        "event_id": 2,
                        "message": "GP generation 3/3 completed cleanly with auto_flip_sign=false",
                    },
                ],
            },
            "hof_elites": [
                {
                    "id": "gp_e1",
                    "sign_flipped": False,
                    "auto_negated": False,
                    "raw_rank_ic_ir": 0.31,
                    "expr_toml": 'output = "cs_rank(ocf_ttm)"',
                    "field_groups": ["fundamental", "cap_valuation"],
                },
                {
                    "id": "gp_e2",
                    "sign_flipped": False,
                    "auto_negated": False,
                    "raw_rank_ic_ir": 0.28,
                    "expr_toml": 'output = "ts_decay_linear(cs_rank(ocf_ttm), 16)"',
                    "field_groups": ["fundamental", "ohlcv"],
                },
                {
                    "id": "gp_e3",
                    "sign_flipped": False,
                    "auto_negated": False,
                    "raw_rank_ic_ir": 0.26,
                    "expr_toml": 'output = "div(ocf_ttm, circ_cap)"',
                    "field_groups": ["fundamental", "cap_valuation", "ohlcv"],
                },
            ],
            "candidates": [
                {
                    "id": "gp_c1",
                    "gate1_passed": True,
                    "sign_negative": False,
                    "raw_rank_ic_ir": 0.31,
                    "window_probe_executed": True,
                    "window_probe_calls": 1,
                    "field_groups": ["fundamental", "cap_valuation"],
                },
                {
                    "id": "gp_c2",
                    "gate1_passed": False,
                    "sign_negative": True,
                    "raw_rank_ic_ir": -0.19,
                    "gate1_fail_reason": "negative_raw_rank_ic_ir",
                    "window_probe_executed": False,
                    "window_probe_calls": 0,
                    "field_groups": ["fundamental", "ohlcv"],
                },
                {
                    "id": "gp_c3",
                    "gate1_passed": False,
                    "sign_negative": True,
                    "raw_rank_ic_ir": -0.11,
                    "gate1_fail_reason": "auto_flip_disabled_negative",
                    "window_probe_executed": False,
                    "window_probe_calls": 0,
                    "field_groups": ["cap_valuation", "ohlcv"],
                },
            ],
            "window_probe_stats": {
                "gate1_neg_failed_window_probe_waste": 0,
            },
            "field_groups_compat_probe": {
                "requested_field_groups": ["fundamental", "cap_valuation", "ohlcv"],
                "resolved_groups": ["fundamental", "cap_valuation", "ohlcv"],
                "accepted": True,
            },
        },
        "gate_c3": {
            "arena": {
                "id": 5,
                "name": "cn_a_sector_size_5d_2018_2024",
                "market": "cn_a",
                "universe": "all-stock",
                "benchmark": "H00300.CSI",
                "start_date": "2018-01-02",
                "end_date": "2024-12-31",
                "discovery_end_date": "2024-12-31",
                "fee_bps": 15.0,
                "neutralize": "sector_size",
                "primary_ic_horizon": "5d",
                "min_rank_ic_5d": 0.009,
                "min_rank_ic_ir_5d": 0.22,
                "min_margin_bps": 15.0,
                "max_two_sided_turnover": 0.25,
                "min_rank_autocorr_1d": 0.80,
            },
            "arena_csi800": {
                "id": 6,
                "name": "cn_a_csi800_sector_size_5d_2018_2024",
                "market": "cn_a",
                "universe": "000906.SH",
                "benchmark": "H00300.CSI",
                "start_date": "2018-01-02",
                "end_date": "2024-12-31",
                "discovery_end_date": "2024-12-31",
                "fee_bps": 15.0,
                "neutralize": "sector_size",
                "primary_ic_horizon": "5d",
                "min_rank_ic_5d": 0.009,
                "min_rank_ic_ir_5d": 0.22,
                "min_margin_bps": 15.0,
                "max_two_sided_turnover": 0.10,
                "min_rank_autocorr_1d": 0.80,
            },
            "allow_replace": {
                "deployed": True,
                "default_scope": "intra_wave",
                "min_delta_ir": 0.15,
                "forbid_flip_replace_native_pos": True,
                "preserve_lineage": True,
                "events": [
                    {
                        "anchor_id": 69685,
                        "candidate_id": 70744,
                        "scope": "intra_wave",
                        "executed": True,
                        "anchor_ir": 0.919,
                        "candidate_ir": 1.314,
                        "anchor_auto_negated": False,
                        "candidate_auto_negated": False,
                        "anchor_corr_vol": -0.281,
                        "candidate_corr_vol": -0.265,
                        "anchor_corr_liq": 0.266,
                        "candidate_corr_liq": 0.200,
                        "anchor_post_status": "superseded",
                        "dup_of_factor_id": 69685,
                        "dup_corr": 0.824,
                        "replaced_by_factor_id": 70744,
                    },
                    {
                        "anchor_id": 70558,
                        "candidate_id": 70687,
                        "scope": "intra_wave",
                        "executed": True,
                        "anchor_ir": 0.823,
                        "candidate_ir": 1.036,
                        "anchor_auto_negated": False,
                        "candidate_auto_negated": False,
                        "anchor_corr_vol": -0.293,
                        "candidate_corr_vol": -0.288,
                        "anchor_corr_liq": 0.156,
                        "candidate_corr_liq": 0.184,
                        "anchor_post_status": "superseded",
                        "dup_of_factor_id": 70558,
                        "dup_corr": 0.602,
                        "replaced_by_factor_id": 70687,
                    },
                ],
                "blocked_probes": [
                    {
                        "reason": "cross_wave_default_blocked",
                        "scope": "cross_wave",
                        "executed": False,
                    },
                    {
                        "reason": "flip_replace_native_pos_blocked",
                        "scope": "intra_wave",
                        "executed": False,
                    },
                ],
            },
        },
        "gate_c4": {
            "arena_id": 5,
            "expected_proposal_ids": [60, 65, 66],
            "expected_job_ids": [3448, 3453, 3454],
            "factor_list": {
                "total": 3,
                "items": [
                    {
                        "factor": {"id": 71716, "name": "peer_adjusted_closing_exuberance"},
                        "arena_ids": [5],
                        "proposal_id": 60,
                        "job_id": 3448,
                    },
                    {
                        "factor": {"id": 71189, "name": "dividend_overnight_dislocation"},
                        "arena_ids": [5],
                        "proposal_id": 65,
                        "job_id": 3453,
                    },
                    {
                        "factor": {"id": 70931, "name": "execution_capture_tail_control"},
                        "arena_ids": [5],
                        "proposal_id": 66,
                        "job_id": 3454,
                    },
                ],
            },
            "rejections": {
                "total": 2,
                "items": [
                    {
                        "candidate_id": 7011,
                        "reason": "quality_failed",
                        "proposal_id": 60,
                        "job_id": 3448,
                    },
                    {
                        "candidate_id": 7092,
                        "reason": "too_correlated",
                        "proposal_id": 66,
                        "job_id": 3454,
                    },
                ],
            },
        },
    }


# ---------------------------------------------------------------------------
# Strictly Read-Only Live Collector (Guard-Railed by Allowlist)
# ---------------------------------------------------------------------------


def _assert_readonly_cli_args(args: list[str]) -> None:
    if not args:
        raise RuntimeError("Refusing empty qsuite command in read-only live mode")
    prefix1 = (args[0],)
    prefix2 = (args[0], args[1]) if len(args) >= 2 else ()
    if prefix1 not in READONLY_LIVE_SUBCOMMAND_ALLOWLIST and prefix2 not in READONLY_LIVE_SUBCOMMAND_ALLOWLIST:
        raise RuntimeError(
            f"Read-only safety guard blocked disallowed qsuite command: {' '.join(args[:3])}"
        )


def _run_readonly_cli(args: list[str], retries: int = 2) -> tuple[int, str, str]:
    _assert_readonly_cli_args(args)
    last_res: tuple[int, str, str] | None = None
    for attempt in range(retries):
        proc = subprocess.run(["qsuite", *args], check=False, capture_output=True, text=True)
        last_res = (proc.returncode, proc.stdout.strip(), proc.stderr.strip())
        if proc.returncode == 0 or attempt + 1 == retries:
            return last_res
        time.sleep(0.5 * (2**attempt))
    assert last_res is not None
    return last_res


def _run_readonly_cli_json(args: list[str]) -> Any:
    full = [*args, "--json"] if "--json" not in args else list(args)
    rc, out, err = _run_readonly_cli(full)
    if rc != 0:
        raise RuntimeError(f"qsuite {' '.join(full)} failed (rc={rc}): {out or err}")
    return json.loads(out)


def _extract_arena_items(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("items", "arenas"):
            if isinstance(payload.get(key), list):
                return [x for x in payload[key] if isinstance(x, dict)]
        if isinstance(payload.get("arena"), dict):
            return [payload["arena"]]
    return []


def _unwrap_arena_show(resp: Any) -> dict[str, Any] | None:
    if isinstance(resp, dict) and isinstance(resp.get("arena"), dict):
        return resp["arena"]
    return resp if isinstance(resp, dict) else None


def _has_5d_gate_fields(arena: dict[str, Any] | None) -> bool:
    if not isinstance(arena, dict):
        return False
    has_legacy = "min_rank_ic_5d" in arena and "min_rank_ic_ir_5d" in arena
    has_live_pr271 = (
        "min_rank_ic" in arena
        and "min_rank_ic_ann_ir" in arena
        and str(arena.get("ic_horizon")).strip().lower() in {"5", "5d"}
    )
    return has_legacy or has_live_pr271


def collect_live_bundle(
    *,
    c1_results_json: Path | None = None,
    c2_results_json: Path | None = None,
    c4_results_json: Path | None = None,
    gp_task_id: int | None = None,
    arena5_id: int | None = None,
    arena6_id: int | None = None,
    arena_id: int = C4_DEFAULT_ARENA_ID,
    profile: str = "both",
    allow_replace_json: Path | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Collect strictly read-only live Wave 3C bundle with graceful NOT_DEPLOYED / PENDING / SKIPPED."""
    if profile not in C3_VALID_PROFILES:
        raise ValueError(f"Unsupported Gate C3 profile {profile!r}; expected one of {C3_VALID_PROFILES}")

    caps = strip_eval_keys_recursive(_run_readonly_cli_json(["capabilities"]))
    study_24 = strip_eval_keys_recursive(_run_readonly_cli_json(["study", "show", "--study", str(STUDY_ID)]))

    # Gate C1: never run `qsuite factor corr` automatically; consume pre-collected JSON only
    if c1_results_json is not None and c1_results_json.exists():
        gate_c1: dict[str, Any] = json.loads(c1_results_json.read_text(encoding="utf-8"))
    else:
        gate_c1 = {
            "status": "SKIPPED",
            "reason": "PR #279 live check requires explicit --c1-results-json (never invokes factor corr)",
        }

    # Gate C2: consume explicit JSON or read-only task inspection; degrade gracefully if undeployed
    gp_cap = caps.get("gp") if isinstance(caps, dict) else None
    if c2_results_json is not None and c2_results_json.exists():
        gate_c2: dict[str, Any] = json.loads(c2_results_json.read_text(encoding="utf-8"))
    elif gp_task_id is not None:
        try:
            task_show = strip_eval_keys_recursive(_run_readonly_cli_json(["tasks", "show", str(gp_task_id)]))
            task_events = strip_eval_keys_recursive(
                _run_readonly_cli_json(["tasks", "events", str(gp_task_id), "--limit", "100"])
            )
            if not isinstance(gp_cap, dict):
                gate_c2 = {
                    "status": "NOT_DEPLOYED",
                    "reason": "capabilities.gp not yet declared on live server; GP PR #281 not deployed",
                    "task_status": task_show.get("status") if isinstance(task_show, dict) else None,
                    "event_count": len(task_events.get("events", [])) if isinstance(task_events, dict) else 0,
                }
            else:
                gate_c2 = {
                    "status": "SKIPPED",
                    "reason": "Pass --c2-results-json with HoF & candidate probe records for full Gate C2 check",
                }
        except RuntimeError as exc:
            gate_c2 = {
                "status": "NOT_DEPLOYED",
                "reason": f"Unable to inspect gp task {gp_task_id} read-only: {exc}",
            }
    else:
        gate_c2 = {
            "status": "SKIPPED",
            "reason": "PR #281 live check requires explicit --c2-results-json or --gp-task-id (never invokes gp start)",
        }

    # Gate C3: read-only arena discovery for all_stock_5d and/or csi800_5d (arena_id = 6)
    need_all = profile in {"all_stock_5d", "both"}
    need_csi = profile in {"csi800_5d", "both"}
    target_arena: dict[str, Any] | None = None
    target_csi800: dict[str, Any] | None = None
    gate_c3: dict[str, Any] | None = None
    try:
        arenas_list_cache: list[dict[str, Any]] | None = None

        def _get_arenas_list() -> list[dict[str, Any]]:
            nonlocal arenas_list_cache
            if arenas_list_cache is None:
                resp = strip_eval_keys_recursive(_run_readonly_cli_json(["mining-arena", "list"]))
                arenas_list_cache = _extract_arena_items(resp)
            return arenas_list_cache

        if need_all:
            if arena5_id is not None:
                target_arena = _unwrap_arena_show(
                    strip_eval_keys_recursive(_run_readonly_cli_json(["mining-arena", "show", str(arena5_id)]))
                )
            else:
                for cand in _get_arenas_list():
                    if cand.get("name") == EXPECTED_ARENA5["name"]:
                        target_arena = cand
                        break

        if need_csi:
            if arena6_id is not None:
                target_csi800 = _unwrap_arena_show(
                    strip_eval_keys_recursive(_run_readonly_cli_json(["mining-arena", "show", str(arena6_id)]))
                )
            else:
                for cand in _get_arenas_list():
                    if cand.get("name") == EXPECTED_ARENA6_CSI800["name"]:
                        target_csi800 = cand
                        break
    except RuntimeError as exc:
        gate_c3 = {
            "status": "NOT_DEPLOYED",
            "reason": f"5d arena read-only discovery unavailable: {exc}",
        }

    if gate_c3 is None:
        missing_reasons: list[str] = []
        if need_all:
            if target_arena is None:
                missing_reasons.append(f"Arena {EXPECTED_ARENA5['name']!r} not yet created")
            elif not _has_5d_gate_fields(target_arena):
                missing_reasons.append("Arena 5 5d admission fields not yet deployed")
        if need_csi:
            if target_csi800 is None:
                missing_reasons.append(f"Arena {EXPECTED_ARENA6_CSI800['name']!r} (arena_id=6) not yet created")
            elif not _has_5d_gate_fields(target_csi800):
                missing_reasons.append("CSI 800 arena_id=6 5d admission fields not yet deployed")

        if missing_reasons:
            gate_c3 = {
                "status": "NOT_DEPLOYED",
                "reason": "; ".join(missing_reasons),
            }
        else:
            allow_replace: dict[str, Any] = {"deployed": False}
            ref_for_ar = target_arena if target_arena is not None else target_csi800
            if allow_replace_json is not None and allow_replace_json.exists():
                allow_replace = json.loads(allow_replace_json.read_text(encoding="utf-8"))
            elif isinstance(ref_for_ar, dict) and isinstance(ref_for_ar.get("allow_replace"), dict):
                allow_replace = ref_for_ar["allow_replace"]
            gate_c3 = {"allow_replace": allow_replace}
            if target_arena is not None:
                gate_c3["arena"] = target_arena
            elif target_csi800 is not None:
                gate_c3["arena"] = target_csi800
            if target_csi800 is not None:
                gate_c3["arena_csi800"] = target_csi800

    # Gate C4: read-only PR #275 proposal_id / job_id foreign-key check (strip eval/evals immediately)
    if c4_results_json is not None and c4_results_json.exists():
        gate_c4: dict[str, Any] = json.loads(c4_results_json.read_text(encoding="utf-8"))
    else:
        try:
            raw_factors = _run_readonly_cli_json(
                ["factor", "list", "--arena", str(arena_id), "--limit", str(C4_FACTOR_LIST_LIMIT)]
            )
            raw_rejs = _run_readonly_cli_json(["mining-arena", "rejections", str(arena_id)])
            gate_c4 = {
                "arena_id": arena_id,
                "factor_list": strip_eval_keys_recursive(raw_factors),
                "rejections": strip_eval_keys_recursive(raw_rejs),
                "allow_pending_on_missing_fields": not strict,
            }
        except RuntimeError as exc:
            gate_c4 = {
                "status": "NOT_DEPLOYED",
                "reason": f"PR #275 read-only discovery unavailable for arena {arena_id}: {exc}",
            }

    return {
        "mode": "live",
        "profile": profile,
        "capabilities": caps,
        "study_24": study_24,
        "gate_c1": gate_c1,
        "gate_c2": gate_c2,
        "gate_c3": gate_c3,
        "gate_c4": gate_c4,
    }


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Wave 3C (PR #279 / #281 / #271 / #275) dual-mode acceptance scaffold."
    )
    mode_grp = parser.add_mutually_exclusive_group(required=False)
    mode_grp.add_argument(
        "--dry-run-fixture",
        nargs="?",
        const=_BUILTIN_FIXTURE_SENTINEL,
        default=None,
        metavar="PATH",
        help="100%% offline dry-run against built-in canonical fixture (default) or JSON PATH.",
    )
    mode_grp.add_argument(
        "--live",
        action="store_true",
        help="Strictly read-only live checks after Wave 3C deploy (graceful NOT_DEPLOYED/PENDING/SKIPPED).",
    )

    parser.add_argument(
        "--profile",
        choices=C3_VALID_PROFILES,
        default="both",
        help="Gate C3 5d reference profile(s) to validate (default: both).",
    )
    parser.add_argument(
        "--arena-id",
        type=int,
        default=C4_DEFAULT_ARENA_ID,
        help="Arena ID for Gate C4 PR #275 foreign-key checks (default: 5).",
    )
    parser.add_argument("--c1-results-json", type=Path, default=None)
    parser.add_argument("--c2-results-json", type=Path, default=None)
    parser.add_argument("--c4-results-json", type=Path, default=None)
    parser.add_argument("--gp-task-id", type=int, default=None)
    parser.add_argument("--arena5-id", type=int, default=None)
    parser.add_argument("--arena6-id", type=int, default=None)
    parser.add_argument("--allow-replace-json", type=Path, default=None)
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit 1 on NOT_DEPLOYED, PENDING, or SKIPPED.",
    )
    parser.add_argument("--out", type=Path, default=None, help="Checked JSON report output path.")
    args = parser.parse_args(argv)

    if args.live:
        bundle = collect_live_bundle(
            c1_results_json=args.c1_results_json,
            c2_results_json=args.c2_results_json,
            c4_results_json=args.c4_results_json,
            gp_task_id=args.gp_task_id,
            arena5_id=args.arena5_id,
            arena6_id=args.arena6_id,
            arena_id=args.arena_id,
            profile=args.profile,
            allow_replace_json=args.allow_replace_json,
            strict=args.strict,
        )
    elif args.dry_run_fixture is None or args.dry_run_fixture == _BUILTIN_FIXTURE_SENTINEL:
        bundle = build_wave3c_dry_run_fixture()
        bundle["profile"] = args.profile
    else:
        fixture_path = Path(args.dry_run_fixture)
        bundle = json.loads(fixture_path.read_text(encoding="utf-8"))
        bundle.setdefault("mode", "dry_run_fixture")
        bundle["profile"] = args.profile

    report = run_wave3c_acceptance(bundle, profile=args.profile)

    if args.out is not None:
        write_json_checked(report, args.out)
    else:
        assert_payload_safe_before_write(report)

    print(json.dumps(report["summary"], indent=2))
    status = report["summary"]["overall_status"]
    if status in {"PASS", "CONDITIONAL_PASS"}:
        return 0
    if args.live and not args.strict and status in {"NOT_DEPLOYED", "PENDING", "SKIPPED"}:
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
