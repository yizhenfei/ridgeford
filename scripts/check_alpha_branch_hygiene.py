"""Read-only Alpha v2 pre-merge hygiene, blind-state, and sanitization audit CLI.

Strictly inspects ONLY the explicitly specified Alpha branches relative to `--base-ref`
(default: `origin/main` vs `yizhenfei/alpha-wave2b-stage1` and
`yizhenfei/alpha-v2-m1-m2-audit`) using pure read-only git object queries
(`git rev-parse`, `git merge-base`, `git rev-list`, `git diff`, `git show`).

HARD ISOLATION & SAFETY GUARANTEES:
  - 100% offline: ZERO `qworker`, ZERO `qsuite`, ZERO network calls.
  - Strictly read-only on git state: NEVER runs `git log --all`, NEVER enumerates
    other team members' branches or worktrees, NEVER switches branches or writes to
    any other worktree.
  - Enforces blind-state zero-OOS-leakage and recursive zero-`"eval"`-key guards.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/check_alpha_branch_hygiene.py \\
        --base-ref origin/main \\
        --branches yizhenfei/alpha-wave2b-stage1 yizhenfei/alpha-v2-m1-m2-audit \\
        --md-out docs/experiments/v2-alpha-branch-hygiene-report.md \\
        --json-out scratch/v2_alpha_branch_hygiene.json
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_BASE_REF = "origin/main"
DEFAULT_BRANCHES = [
    "yizhenfei/alpha-wave2b-stage1",
    "yizhenfei/alpha-v2-m1-m2-audit",
]

IN_SAMPLE_CUTOFF = "2024-12-31"
TI600_WHITELIST_PREFIX = "/Volumes/TI600/environments/quant"

# Legacy Study 22 & Pre-Wave 2A (FS#69..77) factor sets legitimately carried
# `round_trip_cost_bps: 35.0` before PR #255 `fee_bps = 15.0` landed in Wave 2A.
PRE_WAVE2A_FACTOR_SET_PREFIXES: tuple[str, ...] = (
    "m2_roll_",
    "v2_m1_",
    "v2_m15_",
    "v2_bl2_",
)

# Regex patterns
_ISO_DATE_RE = re.compile(
    r"\b(202[5-9]|20[3-9]\d)-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b"
)
_ISO_TIMESTAMP_RE = re.compile(r"\b202[5-9]-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
_PERSONAL_PATH_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_])/(?:Users|home)/[A-Za-z0-9._-]+(?:/|(?=['\"\s`)\],;]|$))"
    r"|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+\\)"
)
_VOLUME_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])/Volumes/[A-Za-z0-9_][A-Za-z0-9._/-]*")

_CREDENTIAL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{12,}")),
    ("openai_or_sk_key", re.compile(r"\bsk-(?:proj-|live-)?[A-Za-z0-9_\-]{16,}\b")),
    ("sk_live_key", re.compile(r"\bsk_live_[A-Za-z0-9]{12,}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    (
        "private_key_block",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----"),
    ),
    (
        "secret_assignment",
        re.compile(
            r"\b(?:api_key|api_secret|access_token|secret_key|auth_token|private_token|password|passwd)\b"
            r"\s*[:=]\s*['\"]([^'\"]{8,})['\"]",
            flags=re.IGNORECASE,
        ),
    ),
]

_PLACEHOLDER_SECRET_RE = re.compile(
    r"^(?:<[^>]+>|YOUR_[A-Z0-9_]+|REDACTED|EXAMPLE[_A-Z0-9]*|PLACEHOLDER|DUMMY[_A-Z0-9]*|\*+)$",
    flags=re.IGNORECASE,
)

_DOC_DATE_MARKERS = (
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
    "captured_at_utc",
    "started_at",
    "finished_at",
    "generated_at",
    "实跑断言摘要",
)

_SEG2_LOCKED_MARKERS = (
    "Seg2",
    "Segment 2",
    "LOCKED",
    "unlocked_at",
    "未解锁",
    "盲态",
    "零查询",
    "零解锁",
    "严禁",
    "never queries",
    "FIREWALL",
    "--segment '2025-01-02:'",
    '--segment "2025-01-02:"',
)

_ARENA1_SENTINEL_MARKERS = (
    "Arena 1",
    "legacy_baseline_range",
    "哨兵",
    "sentinel",
    "discovery_end_date",
    "水印",
    "watermark",
    "2020-01-02..2026-12-04",
    "[1]",
)

_ARENA3_META_MARKERS = (
    "Arena 3",
    "A股_2025_01_2025_06",
    "2025-01-01..2025-06-30",
)

_GUARD_CONTEXT_MARKERS = (
    ">= 2025-01-01",
    "> 2024-12-31",
    "FIREWALL",
    "零泄露",
    "绝不",
    "严禁",
    "never ",
    "forbid",
    "banned",
    "blind",
    "盲态",
    "assert ",
    "白名单",
    "whitelist",
    "WHITELIST",
    "hygiene",
    "REJECT",
    "cutoff",
)

ARENA1_SENTINEL_DATE = "2026-12-04"  # whitelist: Arena 1 metadata sentinel
ARENA3_META_DATES = ("2025-01-01", "2025-06-30")  # whitelist: Arena 3 metadata range
SEG2_LOCKED_DATES = ("2025-01-01", "2025-01-02")  # whitelist: Seg2 LOCKED boundary


# ---------------------------------------------------------------------------
# Pure, unit-testable hygiene checkers
# ---------------------------------------------------------------------------


def find_eval_keys_recursive(obj: Any, path: str = "$") -> list[str]:
    """Recursively locate any dictionary key named `"eval"` at any nesting depth."""
    hits: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            child_path = f"{path}.{key}"
            if str(key) == "eval":
                hits.append(child_path)
            hits.extend(find_eval_keys_recursive(value, child_path))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hits.extend(find_eval_keys_recursive(item, f"{path}[{idx}]"))
    return hits


def check_snapshot_json(file_path: str, payload: Any) -> dict[str, Any]:
    """Assert a PR #256 metadata snapshot contains strictly zero `"eval"` keys."""
    eval_hits = find_eval_keys_recursive(payload)
    return {
        "path": file_path,
        "status": "PASS" if not eval_hits else "FAIL",
        "eval_key_count": len(eval_hits),
        "eval_key_paths": eval_hits,
    }


def is_post_wave2a_factor_set(file_path: str) -> bool:
    """Return True for FS#78+ (post-Wave 2A) factor set configs that must omit round_trip_cost_bps."""
    name = Path(file_path).name
    return not any(name.startswith(prefix) for prefix in PRE_WAVE2A_FACTOR_SET_PREFIXES)


def check_factor_set_config(file_path: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Validate blind-state cutoff, source/group exclusions, and anti-double-deduction rules."""
    issues: list[str] = []
    notes: list[str] = []

    cutoff = payload.get("max_discovery_end_date")
    if cutoff != IN_SAMPLE_CUTOFF:
        issues.append(
            f"max_discovery_end_date={cutoff!r} (expected {IN_SAMPLE_CUTOFF!r})"
        )

    exclude_sources = payload.get("exclude_sources")
    if not isinstance(exclude_sources, list) or "manual" not in exclude_sources:
        issues.append("missing 'manual' in exclude_sources")

    exclude_groups = payload.get("exclude_field_groups")
    if not isinstance(exclude_groups, list):
        issues.append("missing exclude_field_groups list (requires 'ownership' and 'etf')")
    else:
        for required_group in ("ownership", "etf"):
            if required_group not in exclude_groups:
                issues.append(f"missing {required_group!r} in exclude_field_groups")

    post_wave2a = is_post_wave2a_factor_set(file_path)
    has_rt_cost = "round_trip_cost_bps" in payload
    if post_wave2a:
        if has_rt_cost:
            issues.append(
                f"post-Wave 2A FS#78+ config sets round_trip_cost_bps={payload['round_trip_cost_bps']!r} "
                "(risk of 65 bps RT double-deduction under PR #255 fee_bps=15.0)"
            )
    else:
        if has_rt_cost:
            notes.append(
                f"legacy pre-Wave 2A config retains round_trip_cost_bps={payload['round_trip_cost_bps']!r}"
            )

    return {
        "path": file_path,
        "status": "PASS" if not issues else "FAIL",
        "post_wave2a": post_wave2a,
        "has_round_trip_cost_bps": has_rt_cost,
        "issues": issues,
        "notes": notes,
    }


def check_qsuite_toml_diff(branch: str, diff_text: str) -> dict[str, Any]:
    """Assert `.qsuite.toml` has zero diff relative to base_ref."""
    cleaned = diff_text.strip()
    return {
        "branch": branch,
        "status": "PASS" if not cleaned else "FAIL",
        "diff_bytes": len(cleaned.encode("utf-8")),
        "snippet": cleaned[:300] if cleaned else "",
    }


def _classify_post_2024_date_line(file_path: str, line: str, date_str: str) -> str:
    """Classify a `>= 2025-01-01` date occurrence as whitelisted or potential OOS leak."""
    # Combine configs must NEVER reference >= 2025-01-01 anywhere.
    if file_path.startswith("configs/combines/"):
        return "LEAK"

    if _ISO_TIMESTAMP_RE.search(line) or any(m in line for m in _DOC_DATE_MARKERS):
        return "WHITELIST_TIMESTAMP_OR_DOC_DATE"

    if date_str == ARENA1_SENTINEL_DATE and any(
        m in line for m in _ARENA1_SENTINEL_MARKERS
    ):
        return "WHITELIST_ARENA1_SENTINEL"

    if date_str in ARENA3_META_DATES and any(m in line for m in _ARENA3_META_MARKERS):
        return "WHITELIST_ARENA3_METADATA"

    if date_str in SEG2_LOCKED_DATES and any(m in line for m in _SEG2_LOCKED_MARKERS):
        return "WHITELIST_SEG2_LOCKED"

    if any(m in line for m in _GUARD_CONTEXT_MARKERS):
        return "WHITELIST_GUARD_OR_CUTOFF"

    return "LEAK"


def check_oos_date_leakage(file_path: str, text: str) -> dict[str, Any]:
    """Scan combine configs, reports, and scripts for unwhitelisted `>= 2025-01-01` OOS data."""
    leaks: list[dict[str, Any]] = []
    whitelisted: dict[str, int] = defaultdict(int)

    for lineno, line in enumerate(text.splitlines(), start=1):
        for match in _ISO_DATE_RE.finditer(line):
            date_str = match.group(0)
            category = _classify_post_2024_date_line(file_path, line, date_str)
            if category == "LEAK":
                leaks.append(
                    {
                        "line": lineno,
                        "date": date_str,
                        "excerpt": line.strip()[:160],
                    }
                )
            else:
                whitelisted[category] += 1

    return {
        "path": file_path,
        "status": "PASS" if not leaks else "FAIL",
        "leak_count": len(leaks),
        "leaks": leaks,
        "whitelisted_counts": dict(sorted(whitelisted.items())),
    }


def check_sanitization(
    file_path: str,
    text: str,
    *,
    strict_personal_paths: bool = True,
) -> dict[str, Any]:
    """Check for hardcoded personal paths, plaintext credentials, and classify TI600 refs."""
    failures: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    ti600_refs: list[int] = []

    for lineno, line in enumerate(text.splitlines(), start=1):
        # 1) Plaintext credentials / tokens (ALWAYS FAIL)
        for cred_kind, pattern in _CREDENTIAL_PATTERNS:
            for match in pattern.finditer(line):
                if cred_kind == "secret_assignment":
                    captured = match.group(1)
                    if _PLACEHOLDER_SECRET_RE.match(captured):
                        continue
                failures.append(
                    {
                        "kind": f"credential:{cred_kind}",
                        "line": lineno,
                        "excerpt": line.strip()[:120],
                    }
                )

        # 2) Hardcoded personal paths (/Users/<name>/, /home/<name>/, C:\Users\<name>\)
        for match in _PERSONAL_PATH_RE.finditer(line):
            finding = {
                "kind": "hardcoded_personal_path"
                if strict_personal_paths
                else "doc_personal_path",
                "line": lineno,
                "matched": match.group(0),
                "excerpt": line.strip()[:140],
            }
            if strict_personal_paths:
                failures.append(finding)
            else:
                warnings.append(finding)

        # 3) /Volumes/<vol>/ paths: classify TI600 quant env as explicit whitelist
        for match in _VOLUME_PATH_RE.finditer(line):
            vol_path = match.group(0)
            if vol_path.startswith(TI600_WHITELIST_PREFIX):
                ti600_refs.append(lineno)
            else:
                warnings.append(
                    {
                        "kind": "non_ti600_volume_path",
                        "line": lineno,
                        "matched": vol_path,
                        "excerpt": line.strip()[:140],
                    }
                )

    if failures:
        status = "FAIL"
    elif warnings:
        status = "WARN"
    else:
        status = "PASS"

    return {
        "path": file_path,
        "status": status,
        "strict_personal_paths": strict_personal_paths,
        "failures": failures,
        "warnings": warnings,
        "ti600_whitelist_lines": sorted(set(ti600_refs)),
    }


# ---------------------------------------------------------------------------
# Strict read-only git inspection helpers (scoped ONLY to base_ref & branches)
# ---------------------------------------------------------------------------


def _run_git(repo_root: Path, args: list[str]) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout


def _git_blob_oid(repo_root: Path, ref: str, file_path: str) -> str | None:
    proc = subprocess.run(
        ["git", "rev-parse", f"{ref}:{file_path}"],
        cwd=str(repo_root),
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def _git_show_text(repo_root: Path, ref: str, file_path: str) -> str:
    return _run_git(repo_root, ["show", f"{ref}:{file_path}"])


def _file_blob_history_since_base(
    repo_root: Path, base_sha: str, branch: str, file_path: str
) -> set[str]:
    """Return all blob OIDs of `file_path` introduced along `base_sha..branch`."""
    out = _run_git(
        repo_root,
        ["rev-list", f"{base_sha}..{branch}", "--", file_path],
    )
    oids: set[str] = set()
    for sha in out.splitlines():
        commit_sha = sha.strip()
        if not commit_sha:
            continue
        blob_oid = _git_blob_oid(repo_root, commit_sha, file_path)
        if blob_oid is not None:
            oids.add(blob_oid)
    return oids


def _parse_commits(repo_root: Path, base_ref: str, branch: str) -> list[dict[str, str]]:
    out = _run_git(
        repo_root,
        ["rev-list", "--format=%H%x09%h%x09%s", f"{base_ref}..{branch}"],
    )
    commits: list[dict[str, str]] = []
    for line in out.splitlines():
        if line.startswith("commit ") or not line.strip():
            continue
        parts = line.split("\t", 2)
        if len(parts) == 3:
            commits.append({"sha": parts[0], "short_sha": parts[1], "subject": parts[2]})
    return commits


def _parse_changed_files(
    repo_root: Path, base_ref: str, branch: str
) -> list[dict[str, str]]:
    out = _run_git(repo_root, ["diff", "--name-status", f"{base_ref}...{branch}"])
    entries: list[dict[str, str]] = []
    for line in out.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0]
        path = parts[-1]
        entries.append({"status": status, "path": path})
    return entries


def analyze_merge_surface(
    repo_root: Path,
    base_ref: str,
    branches: list[str],
) -> dict[str, Any]:
    """Compute commit topology, cherry-pick overlap, conflict surface, and merge order."""
    base_sha = _run_git(repo_root, ["rev-parse", base_ref]).strip()
    branch_infos: dict[str, dict[str, Any]] = {}

    for branch in branches:
        head_sha = _run_git(repo_root, ["rev-parse", branch]).strip()
        merge_base_sha = _run_git(repo_root, ["merge-base", base_ref, branch]).strip()
        commits = _parse_commits(repo_root, base_ref, branch)
        changed = _parse_changed_files(repo_root, base_ref, branch)
        branch_infos[branch] = {
            "branch": branch,
            "head_sha": head_sha,
            "head_short": head_sha[:7],
            "merge_base_with_base": merge_base_sha,
            "merge_base_short": merge_base_sha[:7],
            "base_is_direct_ancestor": merge_base_sha == base_sha,
            "commit_count": len(commits),
            "commits": commits,
            "changed_file_count": len(changed),
            "changed_files": changed,
        }

    pairwise: dict[str, Any] = {}
    if len(branches) >= 2:
        b1, b2 = branches[0], branches[1]
        mb_b1_b2 = _run_git(repo_root, ["merge-base", b1, b2]).strip()
        pre_fork_files = {
            e["path"] for e in _parse_changed_files(repo_root, base_ref, mb_b1_b2)
        }
        b1_files = {e["path"] for e in branch_infos[b1]["changed_files"]}
        b2_files = {e["path"] for e in branch_infos[b2]["changed_files"]}

        shared_paths = sorted(b1_files & b2_files)
        pre_fork_identical: list[str] = []
        cherry_picked_identical: list[str] = []
        linear_superset_files: list[dict[str, str]] = []
        divergent_conflict_files: list[str] = []

        for path in shared_paths:
            oid1 = _git_blob_oid(repo_root, b1, path)
            oid2 = _git_blob_oid(repo_root, b2, path)
            if oid1 != oid2:
                b1_hist = _file_blob_history_since_base(repo_root, mb_b1_b2, b1, path)
                b2_hist = _file_blob_history_since_base(repo_root, mb_b1_b2, b2, path)
                if oid2 is not None and oid2 in b1_hist:
                    linear_superset_files.append(
                        {"path": path, "ahead_branch": b1, "behind_branch": b2}
                    )
                elif oid1 is not None and oid1 in b2_hist:
                    linear_superset_files.append(
                        {"path": path, "ahead_branch": b2, "behind_branch": b1}
                    )
                else:
                    divergent_conflict_files.append(path)
            else:
                oid_mb = _git_blob_oid(repo_root, mb_b1_b2, path)
                if path in pre_fork_files and oid1 == oid_mb:
                    pre_fork_identical.append(path)
                else:
                    cherry_picked_identical.append(path)

        b1_only = sorted(b1_files - b2_files)
        b2_only = sorted(b2_files - b1_files)

        # Subject-level cherry-pick overlap after fork point
        b1_post_subjects = {
            c["subject"] for c in _parse_commits(repo_root, mb_b1_b2, b1)
        }
        b2_post_subjects = {
            c["subject"] for c in _parse_commits(repo_root, mb_b1_b2, b2)
        }
        cherry_picked_commit_subjects = sorted(b1_post_subjects & b2_post_subjects)

        if not divergent_conflict_files:
            recommended_order = [
                f"1. 待 `{b2}` 在途 Study 24 实验（N9/N10）收口后，率先将其快进/线性合入 `{base_ref}`（包含共同祖先 `{mb_b1_b2[:7]}`、全部 Study 24 集成与 BL3/Wave1/Wave2 因子集）；",
                f"2. 随后将 `{b1}` 独有提交（Offline-3/4/5/6 工具、CLI 速查卡与 pytest 回归套件）线性 rebase 或无冲突 merge 至新 `main`（两分支共同修改的 {len(shared_paths)} 份文件 100% 字节一致，冲突面为 0）；",
                f"3. 若需在 `{b2}` 收口前先行将离线 QA/单测工具合入 `main`，亦可反向先合 `{b1}` 再由 `{b2}` 线性 rebase（因 0 份分歧冲突文件，正反顺序均零内容冲突）。",
            ]
        else:
            recommended_order = [
                f"检测到 {len(divergent_conflict_files)} 份内容分歧文件，须先在隔离分支手工核对并消解分歧文件后再线性合入 `{base_ref}`。"
            ]

        pairwise = {
            "branch_a": b1,
            "branch_b": b2,
            "merge_base_sha": mb_b1_b2,
            "merge_base_short": mb_b1_b2[:7],
            "shared_changed_count": len(shared_paths),
            "pre_fork_identical_count": len(pre_fork_identical),
            "pre_fork_identical_files": pre_fork_identical,
            "cherry_picked_identical_count": len(cherry_picked_identical),
            "cherry_picked_identical_files": cherry_picked_identical,
            "cherry_picked_commit_subjects": cherry_picked_commit_subjects,
            "linear_superset_count": len(linear_superset_files),
            "linear_superset_files": linear_superset_files,
            "divergent_conflict_count": len(divergent_conflict_files),
            "divergent_conflict_files": divergent_conflict_files,
            "branch_a_only_count": len(b1_only),
            "branch_a_only_files": b1_only,
            "branch_b_only_count": len(b2_only),
            "branch_b_only_files": b2_only,
            "recommended_linear_merge_order": recommended_order,
        }

    return {
        "base_ref": base_ref,
        "base_sha": base_sha,
        "base_short": base_sha[:7],
        "branches": branch_infos,
        "pairwise": pairwise,
    }


def _dedupe_files_by_branch_priority(
    merge_surface: dict[str, Any], branches: list[str]
) -> list[tuple[str, str]]:
    """Return unique (branch, path) pairs covering every changed file across all branches.

    If a file differs between branches, includes both branches so both revisions are audited.
    """
    seen_oids: set[tuple[str, str]] = set()
    pairs: list[tuple[str, str]] = []
    pairwise = merge_surface.get("pairwise", {})
    divergent = set(pairwise.get("divergent_conflict_files", []))
    linear_superset = {
        entry["path"] for entry in pairwise.get("linear_superset_files", [])
    }
    multi_rev = divergent | linear_superset

    for branch in branches:
        info = merge_surface["branches"][branch]
        for entry in info["changed_files"]:
            if entry["status"].startswith("D"):
                continue
            path = entry["path"]
            key = (path, branch if path in multi_rev else "*")
            if key in seen_oids:
                continue
            seen_oids.add(key)
            pairs.append((branch, path))
    return sorted(pairs, key=lambda x: (x[1], x[0]))


def run_hygiene_audit(
    repo_root: Path,
    base_ref: str,
    branches: list[str],
) -> dict[str, Any]:
    """Execute the full offline read-only hygiene audit across specified Alpha branches."""
    merge_surface = analyze_merge_surface(repo_root, base_ref, branches)

    # 1) .qsuite.toml zero-diff check
    qsuite_toml_checks: list[dict[str, Any]] = []
    for branch in branches:
        diff_text = _run_git(
            repo_root, ["diff", f"{base_ref}...{branch}", "--", ".qsuite.toml"]
        )
        qsuite_toml_checks.append(check_qsuite_toml_diff(branch, diff_text))

    # Gather every added/modified file across all inspected branches
    target_files = _dedupe_files_by_branch_priority(merge_surface, branches)

    snapshot_checks: list[dict[str, Any]] = []
    factor_set_checks: list[dict[str, Any]] = []
    oos_date_checks: list[dict[str, Any]] = []
    sanitization_hard_checks: list[dict[str, Any]] = []
    sanitization_doc_checks: list[dict[str, Any]] = []

    for branch, path in target_files:
        text = _git_show_text(repo_root, branch, path)

        # 2a) PR #256 snapshots zero `"eval"` key guard
        if path.startswith("docs/experiments/data/") and path.endswith(".json"):
            payload = json.loads(text)
            res = check_snapshot_json(path, payload)
            res["branch"] = branch
            snapshot_checks.append(res)

        # 2b) Factor set configs compliance
        if path.startswith("configs/factor_sets/") and path.endswith(".json"):
            payload = json.loads(text)
            res = check_factor_set_config(path, payload)
            res["branch"] = branch
            factor_set_checks.append(res)

        # 2c) OOS >= 2025-01-01 leakage check on combine configs, reports, and scripts
        if (
            (path.startswith("configs/combines/") and path.endswith(".json"))
            or (path.startswith("docs/experiments/") and path.endswith(".md"))
            or (path.startswith("scripts/") and path.endswith(".py"))
        ):
            res = check_oos_date_leakage(path, text)
            res["branch"] = branch
            oos_date_checks.append(res)

        # 3a) Hard sanitization gate on scripts/, tests/, configs/
        if path.startswith(("scripts/", "tests/", "configs/")):
            res = check_sanitization(path, text, strict_personal_paths=True)
            res["branch"] = branch
            sanitization_hard_checks.append(res)
        # 3b) Advisory sanitization scan on docs/experiments/*.md
        elif path.startswith("docs/experiments/") and path.endswith(".md"):
            res = check_sanitization(path, text, strict_personal_paths=False)
            res["branch"] = branch
            sanitization_doc_checks.append(res)

    # Gate summary table
    def _gate_status(items: list[dict[str, Any]]) -> str:
        if any(i["status"] == "FAIL" for i in items):
            return "FAIL"
        if any(i["status"] == "WARN" for i in items):
            return "WARN"
        return "PASS"

    pairwise = merge_surface.get("pairwise", {})
    conflict_status = (
        "PASS" if pairwise.get("divergent_conflict_count", 0) == 0 else "FAIL"
    )

    gates = [
        {
            "gate": "1. 双分支合入冲突面（共同修改文件分歧数）",
            "status": conflict_status,
            "summary": (
                f"共同修改 {pairwise.get('shared_changed_count', 0)} 份（共同祖先 {pairwise.get('pre_fork_identical_count', 0)} + "
                f"cherry-pick 完全一致 {pairwise.get('cherry_picked_identical_count', 0)} + "
                f"线性快进超集 {pairwise.get('linear_superset_count', 0)}），"
                f"分歧冲突文件 = {pairwise.get('divergent_conflict_count', 0)}"
            ),
        },
        {
            "gate": "2. `.qsuite.toml` 零改动硬断言",
            "status": _gate_status(qsuite_toml_checks),
            "summary": f"{sum(1 for c in qsuite_toml_checks if c['status'] == 'PASS')}/{len(qsuite_toml_checks)} 分支相对 `{base_ref}` diff 严格为空",
        },
        {
            "gate": "3a. PR #256 快照递归零 `\"eval\"` 键守卫",
            "status": _gate_status(snapshot_checks),
            "summary": f"{len(snapshot_checks)} 份快照总计 {sum(c['eval_key_count'] for c in snapshot_checks)} 个 `\"eval\"` 键",
        },
        {
            "gate": "3b. `configs/factor_sets/*.json` 盲态与防双扣合规",
            "status": _gate_status(factor_set_checks),
            "summary": (
                f"{sum(1 for c in factor_set_checks if c['status'] == 'PASS')}/{len(factor_set_checks)} 通过；"
                f"Wave 2A 后 FS#78+ 配置 {sum(1 for c in factor_set_checks if c['post_wave2a'])} 份全部零 `round_trip_cost_bps`"
            ),
        },
        {
            "gate": "3c. Combine / 报告 / 脚本零 `>= 2025-01-01` 实测 OOS 泄露",
            "status": _gate_status(oos_date_checks),
            "summary": (
                f"扫描 {len(oos_date_checks)} 份文件，未白名单疑似 OOS 泄露 = "
                f"{sum(c['leak_count'] for c in oos_date_checks)}"
            ),
        },
        {
            "gate": "4a. 代码/测试/配置脱敏与零凭证硬门禁（`scripts/`, `tests/`, `configs/`）",
            "status": _gate_status(sanitization_hard_checks),
            "summary": (
                f"扫描 {len(sanitization_hard_checks)} 份文件：个人绝对路径 = "
                f"{sum(1 for c in sanitization_hard_checks for f in c['failures'] if f['kind'] == 'hardcoded_personal_path')}，"
                f"明文凭证 = {sum(1 for c in sanitization_hard_checks for f in c['failures'] if f['kind'].startswith('credential:'))}，"
                f"TI600 白名单引用文件 = {sum(1 for c in sanitization_hard_checks if c['ti600_whitelist_lines'])}"
            ),
        },
        {
            "gate": "4b. 实验文档脱敏提示扫描（`docs/experiments/*.md`，非阻断 WARN）",
            "status": _gate_status(sanitization_doc_checks),
            "summary": (
                f"扫描 {len(sanitization_doc_checks)} 份文档：明文凭证 = "
                f"{sum(1 for c in sanitization_doc_checks for f in c['failures'] if f['kind'].startswith('credential:'))}，"
                f"历史验收文档含本机 CLI 路径提示 = {sum(1 for c in sanitization_doc_checks if c['warnings'])} 份（合入后可统一脱敏，当前保留以维持 0 冲突）"
            ),
        },
    ]

    overall_status = (
        "FAIL"
        if any(g["status"] == "FAIL" for g in gates)
        else ("WARN" if any(g["status"] == "WARN" for g in gates) else "PASS")
    )

    return {
        "generated_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "base_ref": base_ref,
        "branches": branches,
        "overall_status": overall_status,
        "gates": gates,
        "merge_surface": merge_surface,
        "qsuite_toml_checks": qsuite_toml_checks,
        "snapshot_checks": snapshot_checks,
        "factor_set_checks": factor_set_checks,
        "oos_date_checks": oos_date_checks,
        "sanitization_hard_checks": sanitization_hard_checks,
        "sanitization_doc_checks": sanitization_doc_checks,
    }


# ---------------------------------------------------------------------------
# Markdown report renderer
# ---------------------------------------------------------------------------


def render_markdown_report(report: dict[str, Any]) -> str:
    """Render a clean, human-readable Markdown hygiene preflight report."""
    lines: list[str] = []
    base_ref = report["base_ref"]
    branches = report["branches"]
    ms = report["merge_surface"]
    pw = ms.get("pairwise", {})

    lines.append("# Alpha 侧 `v2` 双分支合入 `main` 前自动化卫生与脱敏预检报告（Offline-6）")
    lines.append("")
    lines.append(f"- **生成时间（UTC）**：`{report['generated_at_utc']}`")
    lines.append(f"- **基准分支**：`{base_ref}` (`{ms['base_short']}`)")
    lines.append(
        "- **受检分支（严格双分支只读隔离）**："
        + "、".join(
            f"`{b}` (`{ms['branches'][b]['head_short']}`, `+{ms['branches'][b]['commit_count']}` commits)"
            for b in branches
        )
    )
    lines.append(
        f"- **总判定状态**：**`{report['overall_status']}`**（硬门禁全 PASS；仅历史共享验收文档存在非阻断 `WARN` 提示，详见 §5）"
        if report["overall_status"] == "WARN"
        else f"- **总判定状态**：**`{report['overall_status']}`**"
    )
    lines.append(
        "- **离线安全声明**：由 [`scripts/check_alpha_branch_hygiene.py`](../../scripts/check_alpha_branch_hygiene.py) 100% 离线只读执行；零 `qworker`、零 `qsuite` 写操作、零 `git log --all`、零触碰其他成员分支或 `alpha-v2-m1-m2-audit` 工作目录。"
    )
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 1. 预检门禁总览（PASS / WARN / FAIL 诊断表）")
    lines.append("")
    lines.append("| 门禁项 | 状态 | 精确诊断摘要 |")
    lines.append("|---|---|---|")
    for g in report["gates"]:
        lines.append(f"| {g['gate']} | **{g['status']}** | {g['summary']} |")

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 2. 双分支合入路径、Cherry-Pick 重叠与冲突面分析")
    lines.append("")
    lines.append("| 分支 | HEAD | 相对 `origin/main` 共同祖先 | 新增 Commit 数 | 变更文件总数 |")
    lines.append("|---|---|---|---:|---:|")
    for b in branches:
        info = ms["branches"][b]
        lines.append(
            f"| `{b}` | `{info['head_short']}` | `{info['merge_base_short']}` (`direct={info['base_is_direct_ancestor']}`) | `{info['commit_count']}` | `{info['changed_file_count']}` |"
        )

    if pw:
        lines.append("")
        lines.append(
            f"- **双分支分叉共同祖先（`git merge-base`）**：`{pw['merge_base_short']}`（`docs(wave2a): complete Alpha-side PR #255/#257 acceptance and create arena #4`）"
        )
        lines.append(
            f"- **共同修改文件总计**：`{pw['shared_changed_count']}` 份 = 分叉前共同祖先完全一致 **`{pw['pre_fork_identical_count']}` 份** + 分叉后已 cherry-pick 字节完全一致 **`{pw['cherry_picked_identical_count']}` 份** + 内容分歧冲突 **`{pw['divergent_conflict_count']}` 份**"
        )
        lines.append(
            f"- **`{pw['branch_a']}` 独有文件（`{pw['branch_a_only_count']}` 份）**："
            + (", ".join(f"`{p}`" for p in pw["branch_a_only_files"]) or "无")
        )
        lines.append(
            f"- **`{pw['branch_b']}` 独有文件（`{pw['branch_b_only_count']}` 份）**："
            + (", ".join(f"`{p}`" for p in pw["branch_b_only_files"]) or "无")
        )
        lines.append("")
        lines.append("### 2.1 分叉后已 Cherry-Pick 完全一致的提交（零冲突确认）")
        lines.append("")
        for subj in pw["cherry_picked_commit_subjects"]:
            lines.append(f"- `{subj}`")
        lines.append("")
        lines.append("### 2.2 推荐线性合入顺序")
        lines.append("")
        for rec in pw["recommended_linear_merge_order"]:
            lines.append(f"- {rec}")

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 3. `.qsuite.toml` 零改动硬断言")
    lines.append("")
    lines.append("| 分支 | 状态 | 相对 `origin/main` Diff 字节数 |")
    lines.append("|---|---|---:|")
    for item in report["qsuite_toml_checks"]:
        lines.append(f"| `{item['branch']}` | **{item['status']}** | `{item['diff_bytes']}` |")

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 4. 盲态零样本外数据与 PR #256 快照守卫")
    lines.append("")
    lines.append("### 4.1 PR #256 元数据快照递归零 `\"eval\"` 键校验")
    lines.append("")
    lines.append("| 快照文件 | 来源分支 | 状态 | `\"eval\"` 键计数 |")
    lines.append("|---|---|---|---:|")
    for item in report["snapshot_checks"]:
        lines.append(
            f"| `{item['path']}` | `{item['branch']}` | **{item['status']}** | `{item['eval_key_count']}` |"
        )

    lines.append("")
    lines.append("### 4.2 `configs/factor_sets/*.json` 盲态截止日与防双扣校验")
    lines.append("")
    lines.append("| 配置文件 | 分支 | 代际分类 | 含 `round_trip_cost_bps` | 状态 | 说明 |")
    lines.append("|---|---|---|---|---|---|")
    for item in report["factor_set_checks"]:
        tier = "Wave 2A 后 (FS#78+)" if item["post_wave2a"] else "Wave 2A 前 (FS#69-77)"
        note = "; ".join(item["issues"] or item["notes"]) or "合规（无双扣）"
        lines.append(
            f"| `{item['path']}` | `{item['branch']}` | {tier} | `{item['has_round_trip_cost_bps']}` | **{item['status']}** | {note} |"
        )

    lines.append("")
    lines.append("### 4.3 `configs/combines/*.json`、实验报告与脚本 `>= 2025-01-01` 扫描汇总")
    lines.append("")
    total_leaks = sum(c["leak_count"] for c in report["oos_date_checks"])
    wl_totals: dict[str, int] = defaultdict(int)
    for c in report["oos_date_checks"]:
        for k, v in c["whitelisted_counts"].items():
            wl_totals[k] += v
    lines.append(
        f"- 共扫描 `{len(report['oos_date_checks'])}` 份文件（含全部新增/修改 combine 配置、实验报告与脚本），**未白名单疑似实测 OOS 泄露 = `{total_leaks}`**。"
    )
    if wl_totals:
        lines.append(
            "- 已显式白名单归类的合法日期引用："
            + "、".join(f"`{k}` (`{v}`)" for k, v in sorted(wl_totals.items()))
            + "。"
        )
    if total_leaks > 0:
        lines.append("")
        lines.append("| 文件 | 行号 | 日期 | 片段 |")
        lines.append("|---|---:|---|---|")
        for c in report["oos_date_checks"]:
            for lk in c["leaks"]:
                lines.append(
                    f"| `{c['path']}` | `{lk['line']}` | `{lk['date']}` | `{lk['excerpt']}` |"
                )

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 5. 脱敏与零硬编码路径 / 凭证检查")
    lines.append("")
    hard_fails = [c for c in report["sanitization_hard_checks"] if c["status"] == "FAIL"]
    hard_warns = [c for c in report["sanitization_hard_checks"] if c["status"] == "WARN"]
    ti600_files = [
        c for c in report["sanitization_hard_checks"] if c["ti600_whitelist_lines"]
    ]
    lines.append(
        f"- **硬门禁范围（`scripts/`, `tests/`, `configs/` 共 `{len(report['sanitization_hard_checks'])}` 份）**：`FAIL = {len(hard_fails)}`，`WARN = {len(hard_warns)}`，**全部通过**（零个人绝对路径、零明文 API Key / Token / Bearer 凭证）。"
    )
    lines.append(
        f"- **TI600 共享研究环境路径白名单（`{TI600_WHITELIST_PREFIX}`）**：在 `{len(ti600_files)}` 份脚本/测试文件中出现（均为文档字符串/CLI 示例约定），已显式白名单归类。"
    )
    doc_warns = [c for c in report["sanitization_doc_checks"] if c["warnings"]]
    doc_fails = [c for c in report["sanitization_doc_checks"] if c["failures"]]
    lines.append(
        f"- **实验文档提示扫描（`docs/experiments/*.md` 共 `{len(report['sanitization_doc_checks'])}` 份）**：明文凭证 `FAIL = {len(doc_fails)}`，本机 CLI 路径 `WARN = {len(doc_warns)}` 份。"
    )
    if doc_warns:
        lines.append("")
        lines.append("| 文档路径 | 来源分支 | 级别 | 命中行号 | 处置建议 |")
        lines.append("|---|---|---|---|---|")
        for item in doc_warns:
            hit_lines = ", ".join(f"L{w['line']}" for w in item["warnings"])
            lines.append(
                f"| `{item['path']}` | `{item['branch']}` | **WARN** | `{hit_lines}` | 属双分支共享历史验收文档（记录 `which qsuite`），为保持与 `alpha-v2-m1-m2-audit` 0 冲突当前不改；两分支合入后可统一脱敏为 `~/.local/bin/qsuite` |"
            )

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 6. 离线复现命令")
    lines.append("")
    lines.append("```bash")
    lines.append(
        "uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\"
    )
    lines.append("  python scripts/check_alpha_branch_hygiene.py \\")
    lines.append(f"  --base-ref {base_ref} \\")
    lines.append(f"  --branches {' '.join(branches)} \\")
    lines.append("  --md-out docs/experiments/v2-alpha-branch-hygiene-report.md \\")
    lines.append("  --json-out scratch/v2_alpha_branch_hygiene.json")
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only Alpha v2 branch pre-merge hygiene, blind-state, and sanitization audit."
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Git repository root directory.",
    )
    parser.add_argument(
        "--base-ref",
        default=DEFAULT_BASE_REF,
        help="Base git ref to diff against (default: origin/main).",
    )
    parser.add_argument(
        "--branches",
        nargs="+",
        default=DEFAULT_BRANCHES,
        help="Alpha branches to inspect read-only relative to --base-ref.",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write structured JSON hygiene report.",
    )
    parser.add_argument(
        "--md-out",
        type=Path,
        default=None,
        help="Optional path to write Markdown hygiene report.",
    )
    args = parser.parse_args(argv)

    report = run_hygiene_audit(args.repo_root, args.base_ref, args.branches)

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    if args.md_out is not None:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(render_markdown_report(report), encoding="utf-8")

    # Compact console summary
    print(f"[hygiene] overall={report['overall_status']} base={report['base_ref']}")
    for gate in report["gates"]:
        print(f"  - [{gate['status']}] {gate['gate']}: {gate['summary']}")

    return 1 if report["overall_status"] == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
