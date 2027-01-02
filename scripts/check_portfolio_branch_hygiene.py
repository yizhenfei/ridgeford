#!/usr/bin/env python3
"""Read-only Portfolio Branch Pre-Merge Hygiene, Blind-State & Consistency Audit CLI.

Delivers 7 automated read-only pre-merge gates (G1-G7) for the Ridgeford v2
portfolio/risk/strategy branch relative to `--base` (default: `origin/main`):

  - G1: Zero unexpected modification/deletion of existing `origin/main` files
        (all portfolio changes must be strictly additive; `.qsuite.toml`,
        `strategies/ridgeford_abs_hedged/`, `README.md` untouched).
  - G2: Zero OOS (`>= 2025-01-01`) data/date leakage across added scripts, tests,
        strategies, and docs (distinguishing explicit firewall assertions/guards &
        document dates from true OOS ranges/results), plus optional read-only
        `--check-study24` verifying `Study 24 Seg2 == LOCKED`.
  - G3: Zero private/other-branch/cache artifacts mixed into the branch
        (enforces portfolio namespace allowlist & blocks `__pycache__`, `*.pyc`,
        `scratch/`, `target/`, `.DS_Store`, secrets, etc.).
  - G4: Zero hardcoded personal paths (`/Users/<user>/`, `/home/<user>/`) in
        production core tools, strategies, and tests, and zero plaintext
        credentials/tokens anywhere (while transparently reporting historical
        one-off experiment scripts and `docs/` `file:///Users/...` links as
        non-blocking WARNINGs).
  - G5: Cross-artifact champion numeric consistency check across
        `scripts/v2_m2_intake_pipeline.py`, `scripts/v2_eod_reconcile.py`, and
        the three core design/ops manuals (`ridgeford-v2-portfolio-architecture.md`,
        `ridgeford-v2-production-runbook.md`, `ridgeford-v2-prefreeze-review-dossier.md`)
        for `BT#2255 / BT#2332 / BT#2331`.
  - G6: Strategy dual-version isolation & deterministic `bundle.py --check`
        zero-drift check for `ridgeford_abs_v2_pre` and `ridgeford_abs_v2`.
  - G7: Categorized merge-to-`main` manifest generation (`--json` / `--markdown`)
        for PM review.

HARD SAFETY GUARANTEES:
  - 100% read-only on git state, repository files, and QSuite state.
  - Zero `qsuite backtest run`, zero `qsuite strategy push/build/compile`.
  - Zero hardcoded local user paths.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/check_portfolio_branch_hygiene.py --check-study24 --markdown
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_BASE_REF = "origin/main"
DEFAULT_STUDY_ID = 24
IN_SAMPLE_CUTOFF = "2024-12-31"
OOS_CUTOFF = "2025-01-01"

PROTECTED_BASE_PATHS: tuple[str, ...] = (
    ".qsuite.toml",
    "README.md",
    "strategies/ridgeford_abs_hedged/",
)

# Production core tools where hardcoded personal paths MUST be a hard FAIL (G4).
PRODUCTION_CORE_SCRIPTS: frozenset[str] = frozenset(
    {
        "scripts/v2_m2_intake_pipeline.py",
        "scripts/v2_eod_reconcile.py",
        "scripts/v2_release_gate.py",
        "scripts/accept_qsuite_req3_req5_scaffold.py",
        "scripts/check_portfolio_branch_hygiene.py",
        "scripts/audit_v2_offline_attribution.py",
        "scripts/audit_v2_delisting_tail.py",
        "scripts/v2_redteam_stress_suite.py",
        "scripts/analyze_v2_stage1bc.py",
    }
)

# Historical one-off experiment scripts where legacy cache defaults are reported
# transparently as WARNING rather than silently ignored or forcing rewrites.
LEGACY_EXPERIMENT_SCRIPT_RE = re.compile(
    r"^scripts/(?:analyze_v2_(?!stage1bc\.py$)[a-z0-9_]+\.py|verify_wave[a-z0-9_]+\.py)$"
)

# Allowed portfolio/risk/strategy/ops namespaces for G3.
ALLOWED_NAMESPACE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^strategies/ridgeford_[a-z0-9_]+/.+$"),
    re.compile(r"^scripts/(?:.*v2.*|.*portfolio.*|.*wave.*|accept_qsuite_[a-z0-9_]+)\.py$"),
    re.compile(r"^tests/(?:.*v2.*|.*portfolio.*|test_accept_qsuite_[a-z0-9_]+)\.py$"),
    re.compile(r"^docs/design/.+$"),
    re.compile(r"^docs/experiments/.+$"),
    re.compile(r"^docs/archive/.+$"),
)

# Forbidden transient / cache / private artifact patterns for G3.
FORBIDDEN_ARTIFACT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("pycache", re.compile(r"(?:^|/)__pycache__(?:/|$)")),
    ("pyc", re.compile(r"\.py[co]$")),
    ("scratch_dir", re.compile(r"(?:^|/)scratch(?:/|$)")),
    ("rust_target", re.compile(r"(?:^|/)target(?:/|$)")),
    ("ds_store", re.compile(r"(?:^|/)\.DS_Store$")),
    ("cargo_lock_in_strategy", re.compile(r"^strategies/.+/Cargo\.lock$")),
    ("env_or_secret", re.compile(r"(?:^|/)\.env(?:\..+)?$|\.(?:pem|key)$")),
)

# G5 authoritative champion specification (BT#2255 / BT#2332 / BT#2331).
EXPECTED_CHAMPION_IDS: tuple[int, ...] = (2255, 2332, 2331)

EXPECTED_CHAMPION_SPECS: dict[int, dict[str, Any]] = {
    2255: {
        "tier": "稳健档总冠 (<=8%)",
        "split": "80/20",
        "hedge_ratio_pct": 60,
        "required_tokens": ("2255", "10.56%", "7.42%", "1.423"),
    },
    2332: {
        "tier": "均衡/Sharpe总冠 (<=10%)",
        "split": "85/15",
        "hedge_ratio_pct": 50,
        "required_tokens": ("2332", "13.57%", "10.28%", "1.131", "1.320"),
    },
    2331: {
        "tier": "合规CAGR总冠 (<=12%)",
        "split": "85/15",
        "hedge_ratio_pct": 40,
        "required_tokens": ("2331", "14.48%", "11.80%", "1.091"),
    },
}

DESIGN_MANUALS: tuple[str, ...] = (
    "docs/archive/v2/ridgeford-v2-portfolio-architecture.md",
    "docs/archive/v2/ridgeford-v2-production-runbook.md",
    "docs/archive/v2/ridgeford-v2-prefreeze-review-dossier.md",
)

# Stale champion preset patterns that must not appear as the *current* champions preset.
STALE_CHAMPION_PRESET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "stale_champions_p1ss",
        re.compile(r"`?champions`?\s*[:=]\s*(?:BT#)?2255\s*/\s*(?:BT#)?2282\s*/\s*(?:BT#)?2287"),
    ),
    (
        "stale_champions_p1star",
        re.compile(r"`?champions`?\s*[:=]\s*(?:BT#)?2255\s*/\s*(?:BT#)?2242\s*/\s*(?:BT#)?2244"),
    ),
    (
        "stale_champions_p2",
        re.compile(r"`?champions`?\s*[:=]\s*(?:BT#)?2221\s*/\s*(?:BT#)?2167\s*/\s*(?:BT#)?2193"),
    ),
)

# Regex patterns for G2 (OOS dates) and G4 (personal paths & credentials).
_ISO_DATE_RE = re.compile(
    r"\b(202[5-9]|20[3-9]\d)-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b"
)
_ISO_TIMESTAMP_RE = re.compile(r"\b202[5-9]-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")

_PERSONAL_PATH_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_])/(?:Users|home)/[A-Za-z0-9_][A-Za-z0-9._-]*(?:/|(?=['\"\s`)\],;]|$))"
    r"|[A-Za-z]:\\Users\\[A-Za-z0-9_][A-Za-z0-9._-]*\\)"
)

_CREDENTIAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("openai_or_sk_key", re.compile(r"\bsk-(?:proj-|live-)?[A-Za-z0-9_\-]{16,}\b")),
    ("sk_live_key", re.compile(r"\bsk_live_[A-Za-z0-9]{12,}\b")),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{12,}")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    (
        "private_key_block",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----"),
    ),
    (
        "secret_assignment",
        re.compile(
            r"\b(?:api_key|api_secret|access_token|secret_key|auth_token|private_token|password|passwd)\b"
            r"\s*[:=]\s*['\"]?([A-Za-z0-9_\-./+=]{8,})['\"]?",
            flags=re.IGNORECASE,
        ),
    ),
)

_PLACEHOLDER_SECRET_RE = re.compile(
    r"^(?:<[^>]+>|YOUR_[A-Z0-9_]+|REDACTED|EXAMPLE[_A-Z0-9]*|PLACEHOLDER|DUMMY[_A-Z0-9]*|\*+)$",
    flags=re.IGNORECASE,
)

# Explicit OOS date whitelist markers (distinguish firewall assertions & doc dates from leaks).
_DOC_DATE_MARKERS: tuple[str, ...] = (
    "编制日期",
    "交付日期",
    "实验日期",
    "验收日期",
    "审计日期",
    "生成日期",
    "快照采集时间",
    "提交时间",
    "生成时间",
    "created_at",
    "updated_at",
    "generated_at",
    "captured_at_utc",
    "started_at",
    "finished_at",
    "Date:",
)

_FIREWALL_GUARD_MARKERS: tuple[str, ...] = (
    "OOS_CUTOFF",
    "IN_SAMPLE_CUTOFF",
    "< 2025-01-01",
    ">= 2025-01-01",
    '< "2025-01-01"',
    '>= "2025-01-01"',
    'pd.Timestamp("2025-01-01")',
    "> 2024-12-31",
    "OOS firewall",
    "OOS Firewall",
    "OOS FIREWALL",
    "OOS_FIREWALL",
    "FIREWALL",
    "防火墙",
    "零查询",
    "零读取",
    "零引用",
    "零泄露",
    "零解锁",
    "严禁",
    "盲态",
    "Seg2",
    "Segment 2",
    "segment 2",
    "LOCKED",
    "unlocked_at",
    "未解锁",
    "holdout",
    "留出段",
    "assert_oos_clean",
    "assert_as_of_in_sample",
    "OosFirewallViolation",
    "must be < 2025-01-01",
    "must satisfy < 2025-01-01",
    "2025-01-02:",
    "never allow any date",
    "strictly prohibited",
    "双签解锁",
    "不泄露",
    "firewall-guard-marker",
)

# Explicit negative-test context markers allowed only under `tests/`.
_TEST_FIREWALL_FIXTURE_MARKERS: tuple[str, ...] = (
    "assert_as_of_in_sample",
    "assert_oos_clean",
    "seg2_unlocked_at",
    "unlocked_at",
    "oos_cutoff",
    "leaked_oos",
    "leaked_curve",
    "OosFirewallViolation",
    "pytest.raises",
    "--as-of",
    "check_oos_date_leakage",
    "scan_text_for_oos_leakage",
    "evaluate_g2_oos_blind_state",
    "\"seq\": 2",
    "'seq': 2",
)

TEXT_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".py",
        ".rs",
        ".toml",
        ".md",
        ".json",
        ".yaml",
        ".yml",
        ".txt",
        ".sh",
        ".csv",
    }
)


@dataclass(frozen=True)
class ChangedFile:
    status: str  # A, M, D, R, C, T, U
    path: str
    old_path: str | None = None


# ---------------------------------------------------------------------------
# Read-Only Git & QSuite Helpers
# ---------------------------------------------------------------------------
def _run_git(repo_root: Path, args: list[str]) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout


def resolve_git_metadata(repo_root: Path, base_ref: str) -> dict[str, Any]:
    """Read-only git branch/commit metadata relative to `base_ref`."""
    branch = _run_git(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
    head_sha = _run_git(repo_root, ["rev-parse", "--short", "HEAD"]).strip()
    base_sha = _run_git(repo_root, ["rev-parse", "--short", base_ref]).strip()
    merge_base = _run_git(repo_root, ["merge-base", base_ref, "HEAD"]).strip()[:7]
    return {
        "branch": branch,
        "head_sha": head_sha,
        "base_ref": base_ref,
        "base_sha": base_sha,
        "merge_base": merge_base,
    }


def collect_changed_files(
    repo_root: Path,
    base_ref: str,
    *,
    include_worktree: bool = True,
) -> list[ChangedFile]:
    """Collect changed files vs `base_ref` (read-only).

    When `include_worktree=True`, compares `base_ref` against the current working
    tree AND includes non-ignored untracked files as status `A` so the script
    works identically both pre-commit and post-commit.
    """
    diff_args = (
        ["diff", "--name-status", "-M", base_ref]
        if include_worktree
        else ["diff", "--name-status", "-M", f"{base_ref}...HEAD"]
    )
    raw = _run_git(repo_root, diff_args)
    by_path: dict[str, ChangedFile] = {}
    for line in raw.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        code = parts[0].strip()
        primary = code[0]
        if primary in {"R", "C"} and len(parts) >= 3:
            old_p, new_p = parts[1].strip(), parts[2].strip()
            by_path[new_p] = ChangedFile(status=primary, path=new_p, old_path=old_p)
        elif len(parts) >= 2:
            p = parts[1].strip()
            by_path[p] = ChangedFile(status=primary, path=p)

    if include_worktree:
        untracked = _run_git(repo_root, ["ls-files", "--others", "--exclude-standard"])
        for line in untracked.splitlines():
            p = line.strip()
            if p and p not in by_path:
                by_path[p] = ChangedFile(status="A", path=p)

    return [by_path[k] for k in sorted(by_path.keys())]


def fetch_study24_json(study_id: int = DEFAULT_STUDY_ID) -> dict[str, Any]:
    """Read-only `qsuite study show <id> --json` fetcher."""
    proc = subprocess.run(
        ["qsuite", "study", "show", str(study_id), "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def evaluate_study24_blind_state(
    payload: dict[str, Any], expected_study_id: int = DEFAULT_STUDY_ID
) -> dict[str, Any]:
    """Validate Study 24 Seg2 == LOCKED blind-state contract (pure)."""
    study = payload.get("study") if isinstance(payload, dict) else None
    issues: list[str] = []
    if not isinstance(study, dict):
        return {
            "status": "FAIL",
            "study_id": expected_study_id,
            "seg2_locked": False,
            "issues": ["missing 'study' object in qsuite study show payload"],
        }

    sid = study.get("id")
    cur_seq = study.get("current_segment_seq")
    fee_bps = study.get("fee_bps")
    segments = study.get("segments") or []
    seg2 = next((s for s in segments if isinstance(s, dict) and s.get("seq") == 2), None)

    if sid != expected_study_id:
        issues.append(f"unexpected study.id={sid!r} (expected {expected_study_id})")
    if cur_seq != 1:
        issues.append(f"current_segment_seq={cur_seq!r} (expected 1; Seg2 must remain LOCKED)")
    if fee_bps is not None and abs(float(fee_bps) - 15.0) > 1e-9:
        issues.append(f"fee_bps={fee_bps!r} (expected 15.0)")
    if seg2 is None:
        issues.append("missing segment seq=2 definition")
    elif seg2.get("unlocked_at") is not None:
        issues.append(
            f"Seg2 unlocked_at={seg2.get('unlocked_at')!r} (CRITICAL: Seg2 is NOT LOCKED!)"
        )

    return {
        "status": "PASS" if not issues else "FAIL",
        "study_id": sid,
        "study_name": study.get("name"),
        "current_segment_seq": cur_seq,
        "fee_bps": fee_bps,
        "seg2_start_date": seg2.get("start_date") if isinstance(seg2, dict) else None,
        "seg2_unlocked_at": seg2.get("unlocked_at") if isinstance(seg2, dict) else None,
        "seg2_locked": (cur_seq == 1 and isinstance(seg2, dict) and seg2.get("unlocked_at") is None),
        "issues": issues,
    }


# ---------------------------------------------------------------------------
# Gate G1: Zero Unexpected Modification/Deletion of Existing Base Files
# ---------------------------------------------------------------------------
def evaluate_g1_base_integrity(changed_files: list[ChangedFile]) -> dict[str, Any]:
    """G1: Assert zero modifications/deletions/renames of existing `origin/main` files."""
    added: list[str] = []
    violations: list[dict[str, str]] = []
    protected_hits: list[dict[str, str]] = []

    for cf in changed_files:
        if cf.status == "A":
            added.append(cf.path)
            continue
        item = {"status": cf.status, "path": cf.path}
        if cf.old_path:
            item["old_path"] = cf.old_path
        violations.append(item)
        for prot in PROTECTED_BASE_PATHS:
            if (
                cf.path == prot
                or cf.path.startswith(prot)
                or (cf.old_path and (cf.old_path == prot or cf.old_path.startswith(prot)))
            ):
                protected_hits.append(item)
                break

    return {
        "gate": "G1",
        "name": "既有 origin/main 文件零意外改写",
        "status": "PASS" if not violations else "FAIL",
        "added_file_count": len(added),
        "modified_or_deleted_count": len(violations),
        "violations": violations,
        "protected_path_violations": protected_hits,
    }


# ---------------------------------------------------------------------------
# Gate G2: Zero OOS (>= 2025-01-01) Leakage & Optional Study 24 Blind State
# ---------------------------------------------------------------------------
def _classify_oos_date_line(
    file_path: str, line: str, date_str: str, neighbor_window: str = ""
) -> str:
    """Classify a `>= 2025-01-01` date occurrence as whitelisted or OOS leak."""
    if _ISO_TIMESTAMP_RE.search(line) or any(m in line for m in _DOC_DATE_MARKERS):
        return "WHITELIST_DOC_OR_TIMESTAMP"

    if any(m in line for m in _FIREWALL_GUARD_MARKERS):
        return "WHITELIST_FIREWALL_GUARD"

    # Dedicated negative-test fixtures inside tests/ (line or +/-2 line assertion window)
    if file_path.startswith("tests/") and (
        any(m in line for m in _TEST_FIREWALL_FIXTURE_MARKERS)
        or any(m in neighbor_window for m in _TEST_FIREWALL_FIXTURE_MARKERS)
    ):
        return "WHITELIST_TEST_FIXTURE"

    # Special case: Study 24 segment 2 boundary metadata (firewall-guard-marker)
    if date_str in {OOS_CUTOFF, "2025-01-02"} and (  # firewall-guard-marker
        "start_date" in line and "end_date" in line and "None" in line
    ):
        return "WHITELIST_SEG2_META"

    return "LEAK"


def scan_text_for_oos_leakage(file_path: str, text: str) -> dict[str, Any]:
    """Scan a single file's text for unwhitelisted `>= 2025-01-01` dates (pure)."""
    leaks: list[dict[str, Any]] = []
    whitelisted: dict[str, int] = defaultdict(int)
    all_lines = text.splitlines()

    for idx, line in enumerate(all_lines):
        lineno = idx + 1
        lo = max(0, idx - 2)
        hi = min(len(all_lines), idx + 3)
        neighbor_window = "\n".join(all_lines[lo:hi])
        for match in _ISO_DATE_RE.finditer(line):
            date_str = match.group(0)
            category = _classify_oos_date_line(file_path, line, date_str, neighbor_window)
            if category == "LEAK":
                leaks.append(
                    {
                        "file": file_path,
                        "line": lineno,
                        "date": date_str,
                        "excerpt": line.strip()[:160],
                    }
                )
            else:
                whitelisted[category] += 1

    return {
        "file": file_path,
        "status": "PASS" if not leaks else "FAIL",
        "leak_count": len(leaks),
        "leaks": leaks,
        "whitelisted_counts": dict(sorted(whitelisted.items())),
    }


def evaluate_g2_oos_blind_state(
    repo_root: Path,
    file_paths: list[str],
    *,
    study24_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """G2: Scan all added/changed text files for OOS leakage + optional Study 24 check."""
    leaks: list[dict[str, Any]] = []
    whitelisted_totals: dict[str, int] = defaultdict(int)
    scanned_files = 0

    for rel in file_paths:
        full = repo_root / rel
        if not full.is_file() or full.suffix.lower() not in TEXT_EXTENSIONS:
            continue
        scanned_files += 1
        text = full.read_text(encoding="utf-8", errors="replace")
        res = scan_text_for_oos_leakage(rel, text)
        leaks.extend(res["leaks"])
        for k, v in res["whitelisted_counts"].items():
            whitelisted_totals[k] += v

    study_check: dict[str, Any] | None = None
    study_ok = True
    if study24_payload is not None:
        study_check = evaluate_study24_blind_state(study24_payload)
        study_ok = study_check["status"] == "PASS"

    passed = (len(leaks) == 0) and study_ok
    return {
        "gate": "G2",
        "name": "零样本外数据/日期泄露与盲态完整性",
        "status": "PASS" if passed else "FAIL",
        "scanned_files": scanned_files,
        "leak_count": len(leaks),
        "leaks": leaks,
        "whitelisted_counts": dict(sorted(whitelisted_totals.items())),
        "study24_check": study_check,
    }


# ---------------------------------------------------------------------------
# Gate G3: Zero Private / Other-Branch / Cache Artifacts
# ---------------------------------------------------------------------------
def evaluate_g3_namespace_and_artifacts(file_paths: list[str]) -> dict[str, Any]:
    """G3: Verify all added files belong to portfolio namespaces with zero cache/junk."""
    forbidden_hits: list[dict[str, str]] = []
    out_of_namespace: list[str] = []

    for rel in sorted(file_paths):
        matched_forbidden = False
        for kind, pat in FORBIDDEN_ARTIFACT_PATTERNS:
            if pat.search(rel):
                forbidden_hits.append({"path": rel, "reason": kind})
                matched_forbidden = True
                break
        if matched_forbidden:
            continue
        if not any(pat.match(rel) for pat in ALLOWED_NAMESPACE_PATTERNS):
            out_of_namespace.append(rel)

    passed = not forbidden_hits and not out_of_namespace
    return {
        "gate": "G3",
        "name": "零私有/他人分支/缓存产物混入",
        "status": "PASS" if passed else "FAIL",
        "checked_files": len(file_paths),
        "forbidden_hits": forbidden_hits,
        "out_of_namespace": out_of_namespace,
    }


# ---------------------------------------------------------------------------
# Gate G4: Zero Hardcoded Personal Paths & Credentials
# ---------------------------------------------------------------------------
def classify_path_policy(file_path: str) -> str:
    """Return path enforcement tier for a file: 'STRICT', 'LEGACY_SCRIPT_WARN', or 'DOC_WARN'."""
    if file_path.startswith("docs/"):
        return "DOC_WARN"
    if file_path in PRODUCTION_CORE_SCRIPTS:
        return "STRICT"
    if LEGACY_EXPERIMENT_SCRIPT_RE.match(file_path):
        return "LEGACY_SCRIPT_WARN"
    return "STRICT"


def scan_text_for_paths_and_secrets(file_path: str, text: str) -> dict[str, Any]:
    """Scan a file for plaintext credentials (ALWAYS FAIL) and personal paths (tiered)."""
    policy = classify_path_policy(file_path)
    failures: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    for lineno, line in enumerate(text.splitlines(), start=1):
        # 1. Plaintext credentials/tokens: ALWAYS HARD FAIL everywhere.
        for cred_kind, pattern in _CREDENTIAL_PATTERNS:
            for match in pattern.finditer(line):
                if cred_kind == "secret_assignment":
                    captured = match.group(1)
                    if _PLACEHOLDER_SECRET_RE.match(captured):
                        continue
                failures.append(
                    {
                        "file": file_path,
                        "line": lineno,
                        "kind": f"credential:{cred_kind}",
                        "excerpt": line.strip()[:140],
                    }
                )

        # 2. Hardcoded personal paths (/Users/<user>/, /home/<user>/, C:\Users\<user>\).
        for match in _PERSONAL_PATH_RE.finditer(line):
            finding = {
                "file": file_path,
                "line": lineno,
                "kind": (
                    "hardcoded_personal_path"
                    if policy == "STRICT"
                    else (
                        "legacy_experiment_script_personal_path"
                        if policy == "LEGACY_SCRIPT_WARN"
                        else "doc_personal_file_link"
                    )
                ),
                "policy": policy,
                "matched": match.group(0),
                "excerpt": line.strip()[:140],
            }
            if policy == "STRICT":
                failures.append(finding)
            else:
                warnings.append(finding)

    return {
        "file": file_path,
        "policy": policy,
        "status": "PASS" if not failures else "FAIL",
        "failures": failures,
        "warnings": warnings,
    }


def evaluate_g4_paths_and_secrets(repo_root: Path, file_paths: list[str]) -> dict[str, Any]:
    """G4: Scan all added/changed files for credentials and personal paths."""
    failures: list[dict[str, Any]] = []
    legacy_script_warnings: list[dict[str, Any]] = []
    doc_warnings_by_file: dict[str, int] = defaultdict(int)
    doc_warning_total = 0
    scanned_files = 0

    for rel in file_paths:
        full = repo_root / rel
        if not full.is_file() or full.suffix.lower() not in TEXT_EXTENSIONS:
            continue
        scanned_files += 1
        text = full.read_text(encoding="utf-8", errors="replace")
        res = scan_text_for_paths_and_secrets(rel, text)
        failures.extend(res["failures"])
        for w in res["warnings"]:
            if w["policy"] == "LEGACY_SCRIPT_WARN":
                legacy_script_warnings.append(w)
            else:
                doc_warnings_by_file[rel] += 1
                doc_warning_total += 1

    return {
        "gate": "G4",
        "name": "零硬编码本机路径（核心工具/策略/单测）与零敏感凭证",
        "status": "PASS" if not failures else "FAIL",
        "scanned_files": scanned_files,
        "failure_count": len(failures),
        "failures": failures,
        "legacy_script_warning_count": len(legacy_script_warnings),
        "legacy_script_warnings": legacy_script_warnings,
        "doc_personal_link_warning_total": doc_warning_total,
        "doc_personal_link_warning_files": len(doc_warnings_by_file),
        "doc_personal_link_warnings_by_file": dict(sorted(doc_warnings_by_file.items())),
    }


# ---------------------------------------------------------------------------
# Gate G5: Cross-Code & Three-Manual Champion Numeric Self-Consistency
# ---------------------------------------------------------------------------
def _extract_intake_champion_tiers_ast(source_text: str) -> list[dict[str, Any]] | None:
    """Safely parse `CANONICAL_CHAMPION_TIERS` or `CHAMPION_PRESETS['champions']` via AST."""
    tree = ast.parse(source_text)
    for node in tree.body:
        target_name: str | None = None
        value_node: ast.AST | None = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_name = node.target.id
            value_node = node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(
            node.targets[0], ast.Name
        ):
            target_name = node.targets[0].id
            value_node = node.value

        if target_name == "CANONICAL_CHAMPION_TIERS" and value_node is not None:
            val = ast.literal_eval(value_node)
            if isinstance(val, list):
                return val
        if target_name == "CHAMPION_PRESETS" and value_node is not None:
            val = ast.literal_eval(value_node)
            if isinstance(val, dict) and isinstance(val.get("champions"), list):
                return val["champions"]
    return None


def _extract_eod_champion_ids_ast(
    source_text: str, intake_ids: list[int] | None
) -> tuple[list[int] | None, str]:
    """Safely inspect `scripts/v2_eod_reconcile.py` for champion preset IDs via AST."""
    tree = ast.parse(source_text)
    for node in tree.body:
        target_name: str | None = None
        value_node: ast.AST | None = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_name = node.target.id
            value_node = node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(
            node.targets[0], ast.Name
        ):
            target_name = node.targets[0].id
            value_node = node.value

        if target_name == "CHAMPION_DEFAULT_IDS" and value_node is not None:
            val = ast.literal_eval(value_node)
            if isinstance(val, (list, tuple)):
                return [int(x) for x in val], "CHAMPION_DEFAULT_IDS"

        if target_name == "PRESET_DEFINITIONS" and isinstance(value_node, ast.Dict):
            for k_node, v_node in zip(value_node.keys, value_node.values, strict=True):
                if isinstance(k_node, ast.Constant) and k_node.value == "champions":
                    # Case 1: list comprehension iterating over CANONICAL_CHAMPION_TIERS
                    if isinstance(v_node, ast.ListComp):
                        for gen in v_node.generators:
                            if (
                                isinstance(gen.iter, ast.Name)
                                and gen.iter.id == "CANONICAL_CHAMPION_TIERS"
                            ):
                                return intake_ids, "PRESET_DEFINITIONS['champions']->CANONICAL_CHAMPION_TIERS"
                    # Case 2: literal list of dicts with 'bt' key
                    try:
                        val = ast.literal_eval(v_node)
                        if isinstance(val, list):
                            return [int(item["bt"]) for item in val], "PRESET_DEFINITIONS['champions']"
                    except (ValueError, KeyError, TypeError):
                        pass
    return None, "NOT_FOUND"


def evaluate_g5_champion_consistency(repo_root: Path) -> dict[str, Any]:
    """G5: Verify BT#2255 / BT#2332 / BT#2331 IDs & hard metrics across 2 scripts + 3 manuals."""
    issues: list[str] = []
    sources: dict[str, Any] = {}

    # 1. scripts/v2_m2_intake_pipeline.py
    intake_rel = "scripts/v2_m2_intake_pipeline.py"
    intake_path = repo_root / intake_rel
    intake_ids: list[int] | None = None
    if not intake_path.is_file():
        issues.append(f"missing {intake_rel}")
        sources[intake_rel] = {"status": "FAIL", "error": "file missing"}
    else:
        intake_text = intake_path.read_text(encoding="utf-8")
        tiers = _extract_intake_champion_tiers_ast(intake_text)
        if tiers is None:
            issues.append(f"{intake_rel}: could not parse CANONICAL_CHAMPION_TIERS / CHAMPION_PRESETS")
            sources[intake_rel] = {"status": "FAIL", "error": "tiers symbol not found"}
        else:
            intake_ids = [int(t["base_bt"]) for t in tiers if "base_bt" in t]
            intake_issues: list[str] = []
            if tuple(intake_ids) != EXPECTED_CHAMPION_IDS:
                intake_issues.append(
                    f"champion IDs {intake_ids} != expected {list(EXPECTED_CHAMPION_IDS)}"
                )
            for tier in tiers:
                bt = int(tier.get("base_bt", -1))
                spec = EXPECTED_CHAMPION_SPECS.get(bt)
                if spec is None:
                    continue
                if tier.get("split") != spec["split"]:
                    intake_issues.append(
                        f"BT#{bt} split={tier.get('split')!r} != {spec['split']!r}"
                    )
                if int(tier.get("hedge_ratio_pct", -1)) != spec["hedge_ratio_pct"]:
                    intake_issues.append(
                        f"BT#{bt} hedge_ratio_pct={tier.get('hedge_ratio_pct')!r} != {spec['hedge_ratio_pct']}"
                    )
            for stale_kind, pat in STALE_CHAMPION_PRESET_PATTERNS:
                if pat.search(intake_text):
                    intake_issues.append(f"stale preset conflict detected: {stale_kind}")
            issues.extend(f"{intake_rel}: {msg}" for msg in intake_issues)
            sources[intake_rel] = {
                "status": "PASS" if not intake_issues else "FAIL",
                "champion_ids": intake_ids,
                "issues": intake_issues,
            }

    # 2. scripts/v2_eod_reconcile.py
    eod_rel = "scripts/v2_eod_reconcile.py"
    eod_path = repo_root / eod_rel
    if not eod_path.is_file():
        issues.append(f"missing {eod_rel}")
        sources[eod_rel] = {"status": "FAIL", "error": "file missing"}
    else:
        eod_text = eod_path.read_text(encoding="utf-8")
        eod_ids, eod_origin = _extract_eod_champion_ids_ast(eod_text, intake_ids)
        eod_issues: list[str] = []
        if eod_ids is None or tuple(eod_ids) != EXPECTED_CHAMPION_IDS:
            eod_issues.append(
                f"champion IDs {eod_ids} (via {eod_origin}) != expected {list(EXPECTED_CHAMPION_IDS)}"
            )
        for stale_kind, pat in STALE_CHAMPION_PRESET_PATTERNS:
            if pat.search(eod_text):
                eod_issues.append(f"stale preset conflict detected: {stale_kind}")
        issues.extend(f"{eod_rel}: {msg}" for msg in eod_issues)
        sources[eod_rel] = {
            "status": "PASS" if not eod_issues else "FAIL",
            "origin": eod_origin,
            "champion_ids": eod_ids,
            "issues": eod_issues,
        }

    # 3-5. Three core design & ops manuals
    for doc_rel in DESIGN_MANUALS:
        doc_path = repo_root / doc_rel
        if not doc_path.is_file():
            issues.append(f"missing {doc_rel}")
            sources[doc_rel] = {"status": "FAIL", "error": "file missing"}
            continue
        text = doc_path.read_text(encoding="utf-8")
        doc_issues: list[str] = []
        missing_by_bt: dict[str, list[str]] = {}
        for bt, spec in EXPECTED_CHAMPION_SPECS.items():
            missing = [tok for tok in spec["required_tokens"] if tok not in text]
            if missing:
                missing_by_bt[f"BT#{bt}"] = missing
                doc_issues.append(f"BT#{bt} missing tokens {missing}")
        for stale_kind, pat in STALE_CHAMPION_PRESET_PATTERNS:
            if pat.search(text):
                doc_issues.append(f"stale preset conflict detected: {stale_kind}")
        issues.extend(f"{doc_rel}: {msg}" for msg in doc_issues)
        sources[doc_rel] = {
            "status": "PASS" if not doc_issues else "FAIL",
            "missing_tokens": missing_by_bt,
            "issues": doc_issues,
        }

    return {
        "gate": "G5",
        "name": "最新三冠 BT#2255/2332/2331 跨代码与三手册强自洽",
        "status": "PASS" if not issues else "FAIL",
        "expected_champion_ids": list(EXPECTED_CHAMPION_IDS),
        "sources": sources,
        "issues": issues,
    }


# ---------------------------------------------------------------------------
# Gate G6: Strategy Dual-Version Isolation & `bundle.py --check` Zero Drift
# ---------------------------------------------------------------------------
def evaluate_g6_strategy_bundles(repo_root: Path) -> dict[str, Any]:
    """G6: Verify strategy version isolation and deterministic `bundle.py --check`."""
    strat_root = repo_root / "strategies"
    results: list[dict[str, Any]] = []
    issues: list[str] = []

    candidates = sorted(
        p for p in strat_root.glob("ridgeford_abs_v2*") if p.is_dir() and (p / "bundle.py").is_file()
    )
    if not candidates:
        return {
            "gate": "G6",
            "name": "策略双版本隔离与 bundle.py --check 零漂移",
            "status": "FAIL",
            "strategies": [],
            "issues": ["no ridgeford_abs_v2* strategy directories with bundle.py found"],
        }

    for sdir in candidates:
        rel_dir = sdir.relative_to(repo_root).as_posix()
        strat_issues: list[str] = []
        bundle_py = sdir / "bundle.py"
        proc = subprocess.run(
            [sys.executable, str(bundle_py), "--check"],
            capture_output=True,
            text=True,
            check=False,
        )
        bundle_ok = proc.returncode == 0
        if not bundle_ok:
            err_msg = (proc.stderr or proc.stdout).strip()
            strat_issues.append(f"bundle.py --check failed (rc={proc.returncode}): {err_msg}")

        # Verify metadata & telemetry prefix isolation
        strat_toml = (sdir / "strategy.toml").read_text(encoding="utf-8") if (sdir / "strategy.toml").is_file() else ""
        cargo_toml = (sdir / "Cargo.toml").read_text(encoding="utf-8") if (sdir / "Cargo.toml").is_file() else ""
        tel_rs = (sdir / "src" / "telemetry.rs").read_text(encoding="utf-8") if (sdir / "src" / "telemetry.rs").is_file() else ""

        if sdir.name == "ridgeford_abs_v2":
            if 'name = "ridgeford_abs_v2"' not in strat_toml:
                strat_issues.append('strategy.toml missing name = "ridgeford_abs_v2"')
            if 'version = "2.2.0"' not in strat_toml:
                strat_issues.append('strategy.toml missing version = "2.2.0"')
            if 'name = "ridgeford_abs_v2"' not in cargo_toml:
                strat_issues.append('Cargo.toml missing name = "ridgeford_abs_v2"')
            if 'version = "2.2.0"' not in cargo_toml:
                strat_issues.append('Cargo.toml missing version = "2.2.0"')
            if "v2_pre_" in tel_rs:
                strat_issues.append("src/telemetry.rs still contains v2_pre_ prefix")
            for tag in ("v2_buckets:", "v2_hedge:", "v2_rolls:", "v2_pnl_exact:"):
                if tag not in tel_rs:
                    strat_issues.append(f"src/telemetry.rs missing production prefix {tag}")
        elif sdir.name == "ridgeford_abs_v2_pre":
            if 'name = "ridgeford_abs_v2_pre"' not in strat_toml:
                strat_issues.append('strategy.toml missing name = "ridgeford_abs_v2_pre"')
            for tag in ("v2_pre_buckets:", "v2_pre_hedge:", "v2_pre_rolls:", "v2_pre_pnl_exact:"):
                if tag not in tel_rs:
                    strat_issues.append(f"src/telemetry.rs missing legacy prefix {tag}")

        issues.extend(f"{rel_dir}: {m}" for m in strat_issues)
        results.append(
            {
                "strategy": sdir.name,
                "path": rel_dir,
                "bundle_check_ok": bundle_ok,
                "bundle_output": (proc.stdout or proc.stderr).strip(),
                "status": "PASS" if not strat_issues else "FAIL",
                "issues": strat_issues,
            }
        )

    return {
        "gate": "G6",
        "name": "策略双版本隔离与 bundle.py --check 零漂移",
        "status": "PASS" if not issues else "FAIL",
        "strategies": results,
        "issues": issues,
    }


# ---------------------------------------------------------------------------
# Gate G7: Categorized Merge-to-Main Manifest
# ---------------------------------------------------------------------------
def classify_merge_category(file_path: str) -> str:
    """Classify an added file into PM-readable merge manifest categories."""
    if file_path.startswith("strategies/ridgeford_abs_v2/"):
        return "dryrun_production_strategy"
    if file_path.startswith("strategies/ridgeford_abs_v2_pre/"):
        return "frozen_prestudy_strategy"
    if file_path.startswith("strategies/ridgeford_roll_probe_pre/"):
        return "probe_strategy_prestudy"
    if file_path in PRODUCTION_CORE_SCRIPTS or file_path.startswith("tests/"):
        return "core_tools_and_tests"
    if file_path.startswith(("docs/design/", "docs/archive/")):
        return "architecture_and_ops_manuals"
    if file_path.startswith("docs/experiments/"):
        return "insample_experiment_ledgers"
    if file_path.startswith("scripts/"):
        return "legacy_experiment_scripts"
    return "other"


CATEGORY_LABELS: dict[str, str] = {
    "dryrun_production_strategy": "演练预览项｜正式投产策略迁名干跑 (`ridgeford_abs_v2` v2.2.0)",
    "frozen_prestudy_strategy": "正式在役预研策略 (`ridgeford_abs_v2_pre` v2.2.0-pre, build 58)",
    "probe_strategy_prestudy": "历史探针策略 (`ridgeford_roll_probe_pre`)",
    "core_tools_and_tests": "投产核心工具与自动化单测 (`scripts/` + `tests/`)",
    "architecture_and_ops_manuals": "架构、运维与预冻结评审手册 (`docs/design/`)",
    "insample_experiment_ledgers": "样本内实验台账与归因报告 (`docs/experiments/`)",
    "legacy_experiment_scripts": "样本内归档分析脚本 (`scripts/analyze_v2_*` / `verify_wave*`)",
    "other": "其他未分类项",
}


def evaluate_g7_merge_manifest(changed_files: list[ChangedFile]) -> dict[str, Any]:
    """G7: Build categorized merge-to-`main` manifest for PM review."""
    grouped: dict[str, list[str]] = defaultdict(list)
    for cf in changed_files:
        cat = classify_merge_category(cf.path)
        grouped[cat].append(cf.path)

    categories: list[dict[str, Any]] = []
    for key, label in CATEGORY_LABELS.items():
        files = sorted(grouped.get(key, []))
        if files:
            categories.append(
                {
                    "key": key,
                    "label": label,
                    "count": len(files),
                    "files": files,
                }
            )

    return {
        "gate": "G7",
        "name": "待合入 main 分类文件清点表",
        "status": "PASS",
        "total_files": len(changed_files),
        "categories": categories,
    }


# ---------------------------------------------------------------------------
# Full Audit Orchestrator & Renderers
# ---------------------------------------------------------------------------
def run_hygiene_audit(
    repo_root: Path,
    *,
    base_ref: str = DEFAULT_BASE_REF,
    include_worktree: bool = True,
    check_study24: bool = False,
    study24_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run all 7 read-only portfolio branch hygiene gates (G1-G7)."""
    meta = resolve_git_metadata(repo_root, base_ref)
    changed_files = collect_changed_files(
        repo_root, base_ref, include_worktree=include_worktree
    )
    active_paths = [cf.path for cf in changed_files if cf.status != "D"]

    if check_study24 and study24_payload is None:
        study24_payload = fetch_study24_json(DEFAULT_STUDY_ID)

    g1 = evaluate_g1_base_integrity(changed_files)
    g2 = evaluate_g2_oos_blind_state(
        repo_root, active_paths, study24_payload=study24_payload
    )
    g3 = evaluate_g3_namespace_and_artifacts(active_paths)
    g4 = evaluate_g4_paths_and_secrets(repo_root, active_paths)
    g5 = evaluate_g5_champion_consistency(repo_root)
    g6 = evaluate_g6_strategy_bundles(repo_root)
    g7 = evaluate_g7_merge_manifest(changed_files)

    gates = [g1, g2, g3, g4, g5, g6, g7]
    failed_gates = [g["gate"] for g in gates if g["status"] != "PASS"]
    overall_pass = len(failed_gates) == 0

    return {
        "overall_status": "PASS" if overall_pass else "FAIL",
        "exit_code": 0 if overall_pass else 1,
        "failed_gates": failed_gates,
        "git": meta,
        "gates": {g["gate"]: g for g in gates},
    }


def render_markdown(report: dict[str, Any]) -> str:
    """Render a PM-ready Markdown hygiene & merge manifest report."""
    meta = report["git"]
    gates = report["gates"]
    lines: list[str] = [
        "# Ridgeford v2 组合分支合入 `main` 前自动化卫生与自洽预检报告",
        "",
        f"- **总判定**：**`{report['overall_status']}`**（`exit_code = {report['exit_code']}`）",
        f"- **分支快照**：`{meta['branch']}` (`{meta['head_sha']}`) vs `{meta['base_ref']}` (`{meta['base_sha']}` / merge-base `{meta['merge_base']}`)",
        "",
        "## 1. 七项核心卫生门禁总览（G1–G7）",
        "",
        "| 门禁 | 检验项 | 结果 | 关键指标摘要 |",
        "| :--- | :--- | :---: | :--- |",
    ]

    g1 = gates["G1"]
    lines.append(
        f"| **G1** | {g1['name']} | **`{g1['status']}`** | "
        f"纯增量新增 `{g1['added_file_count']}` 文件，既有 `main` 修改/删除 `{g1['modified_or_deleted_count']}` |"
    )

    g2 = gates["G2"]
    s24 = g2.get("study24_check")
    s24_txt = (
        f"Study 24 Seg2={'LOCKED' if s24['seg2_locked'] else 'UNLOCKED'} (`{s24['status']}`)"
        if s24
        else "Study 24 未请求在线核查"
    )
    lines.append(
        f"| **G2** | {g2['name']} | **`{g2['status']}`** | "
        f"扫描 `{g2['scanned_files']}` 文件，OOS 泄露 `{g2['leak_count']}` 处；{s24_txt} |"
    )

    g3 = gates["G3"]
    lines.append(
        f"| **G3** | {g3['name']} | **`{g3['status']}`** | "
        f"核验 `{g3['checked_files']}` 文件，禁区产物 `{len(g3['forbidden_hits'])}`、越界路径 `{len(g3['out_of_namespace'])}` |"
    )

    g4 = gates["G4"]
    lines.append(
        f"| **G4** | {g4['name']} | **`{g4['status']}`** | "
        f"硬拦截 FAIL `{g4['failure_count']}`；历史实验脚本路径提示 `{g4['legacy_script_warning_count']}`；文档 `file://` 链接提示 `{g4['doc_personal_link_warning_total']}` ({g4['doc_personal_link_warning_files']} 文件) |"
    )

    g5 = gates["G5"]
    lines.append(
        f"| **G5** | {g5['name']} | **`{g5['status']}`** | "
        f"跨 2 脚本 + 3 核心手册核验 `BT#2255 / 2332 / 2331`，冲突 `{len(g5['issues'])}` |"
    )

    g6 = gates["G6"]
    strat_names = ", ".join(
        f"`{s['strategy']}`={s['status']}" for s in g6["strategies"]
    )
    lines.append(
        f"| **G6** | {g6['name']} | **`{g6['status']}`** | "
        f"{strat_names or 'none'} |"
    )

    g7 = gates["G7"]
    lines.append(
        f"| **G7** | {g7['name']} | **`{g7['status']}`** | "
        f"共 `{g7['total_files']}` 个待合入/演练增量文件，分 `{len(g7['categories'])}` 类 |"
    )

    # Details on any failures
    sec_num = 2
    if report["failed_gates"]:
        lines.extend(["", f"## {sec_num}. 失败门禁明细", ""])
        sec_num += 1
        for gid in report["failed_gates"]:
            g = gates[gid]
            lines.append(f"### {gid} — {g['name']}")
            lines.append("```json")
            lines.append(json.dumps(g, ensure_ascii=False, indent=2))
            lines.append("```")

    # Transparent G4 warning summary
    if g4["legacy_script_warnings"] or g4["doc_personal_link_warning_total"]:
        lines.extend(["", f"## {sec_num}. G4 透明风险提示（非阻断历史项）", ""])
        sec_num += 1
        if g4["legacy_script_warnings"]:
            lines.append(
                f"- **历史一次性实验脚本本机缓存路径常量**（共 `{len(g4['legacy_script_warnings'])}` 处，未强行改写旧归档脚本）："
            )
            by_file: dict[str, list[int]] = defaultdict(list)
            for w in g4["legacy_script_warnings"]:
                by_file[w["file"]].append(int(w["line"]))
            for fp, lns in sorted(by_file.items()):
                ln_str = ", ".join(f"L{n}" for n in sorted(set(lns)))
                lines.append(f"  - `{fp}` ({ln_str})")
        if g4["doc_personal_link_warning_total"]:
            lines.append(
                f"- **归档文档 `file:///Users/...` 点击链接**：共 `{g4['doc_personal_link_warning_total']}` 处，分布在 `{g4['doc_personal_link_warning_files']}` 个 `docs/` 文件中（合入 `main` 前可按需统一转为仓库相对链接）。"
            )

    # G7 categorized merge manifest
    lines.extend(["", f"## {sec_num}. G7 待合入 `main` 分类文件清点表", ""])
    for cat in g7["categories"]:
        lines.append(f"### {cat['label']}（`{cat['count']}` 文件）")
        lines.append("")
        for fp in cat["files"]:
            lines.append(f"- `{fp}`")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read-only Ridgeford v2 portfolio branch pre-merge hygiene & consistency CLI"
    )
    parser.add_argument(
        "--base",
        default=DEFAULT_BASE_REF,
        help=f"Git base ref to diff against (default: {DEFAULT_BASE_REF}).",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root directory (default: repo containing this script).",
    )
    parser.add_argument(
        "--committed-only",
        action="store_true",
        help="Inspect only committed diff (`base...HEAD`) instead of including working tree/untracked files.",
    )
    parser.add_argument(
        "--check-study24",
        action="store_true",
        help="Run read-only `qsuite study show 24 --json` check verifying Study 24 Seg2 == LOCKED.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="emit_json",
        help="Print structured JSON report to stdout.",
    )
    parser.add_argument(
        "--markdown",
        action="store_true",
        dest="emit_markdown",
        help="Print Markdown hygiene & merge manifest report to stdout.",
    )
    parser.add_argument("--out-json", type=Path, help="Optional path to write JSON report.")
    parser.add_argument("--out-md", type=Path, help="Optional path to write Markdown report.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = run_hygiene_audit(
        args.repo.resolve(),
        base_ref=args.base,
        include_worktree=not args.committed_only,
        check_study24=args.check_study24,
    )
    md_text = render_markdown(report)

    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    if args.out_md:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(md_text, encoding="utf-8")

    if args.emit_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.emit_markdown or (not args.out_json and not args.out_md):
        print(md_text, end="")

    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
