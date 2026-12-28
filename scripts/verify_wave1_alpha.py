"""Reproducible read-only acceptance suite for QSuite Wave 1 (Alpha side, 6 PRs).

Covers:
- Step 0: CLI / server build_id, protocol_version, auth role, capabilities
- PR #248: 13 canonical field_groups, expr_toml AST/lexer vs server field_groups
           100% consistency audit across intraday/fundamental/flow_margin/event/ownership
           (plus static factor-set preview post-quota truncation check)
- PR #244: removal of `factor-set accept` and `spec.neutralize` parity/rejection
- PR #252: server-side `factor list` filters, full-scan (non-sampled) watermark/source
           compliance check, and exact set-diff investigation of 20547 vs 20545
- PR #250: `combine run --dry-run` validation matrix for `post_neutralize`
- PR #245: `mining-arena list` schema and `research` RBAC 403 rejection on `create`
- PR #247: `llm-mine` CLI/list inspection and `research` RBAC 403 rejection on `approve`
           (strictly NEVER invokes `llm-mine propose`)

Strict blind-state discipline:
- Never reads or stores `eval` payloads during `factor list` scans.
- Explicit `--study 24` on all study-scoped calls; zero writes to Study 22/23/24.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
        python scripts/verify_wave1_alpha.py --out scratch/wave1_verify_results.json
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import random
import re
import subprocess
import time
import tomllib
from collections import Counter
from pathlib import Path
from typing import Any

CANONICAL_13_GROUPS = [
    "ohlcv",
    "benchmark",
    "industry",
    "cap_valuation",
    "fundamental",
    "flow_margin",
    "intraday",
    "ownership",
    "event",
    "etf",
    "crypto_orderflow",
    "crypto_perp",
    "crypto_sentiment",
]

INDUSTRY_OPERATORS = {
    "cs_ind_neutralize_sector",
    "cs_ind_neutralize_industry",
    "cs_ind_neutralize_subindustry",
}

IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")


def run_cli(args: list[str], retries: int = 3) -> tuple[int, str, str]:
    last_res: tuple[int, str, str] | None = None
    for attempt in range(retries):
        proc = subprocess.run(["qsuite", *args], check=False, capture_output=True, text=True)
        last_res = (proc.returncode, proc.stdout.strip(), proc.stderr.strip())
        if proc.returncode == 0 or attempt + 1 == retries:
            return last_res
        # Do not retry deterministic CLI/HTTP 4xx validation or permission errors
        combined = (proc.stdout + proc.stderr).lower()
        if any(
            tok in combined
            for tok in (
                "unrecognized subcommand",
                "invalid_request",
                "invalid_json",
                "invalid_argument",
                "forbidden_role",
                "status\":400",
                "status\":403",
                "status\":422",
            )
        ):
            return last_res
        time.sleep(0.5 * (2**attempt))
    assert last_res is not None
    return last_res


def run_cli_json(args: list[str], retries: int = 4) -> Any:
    last_err: str = ""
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


def fetch_all_factor_metadata(base_args: list[str], page_size: int = 200, max_workers: int = 8) -> dict[str, Any]:
    """Paginate `qsuite factor list` extracting ONLY metadata (never reading `eval`)."""
    first = run_cli_json(["factor", "list", *base_args, "--sort", "id", "--order", "asc", "--limit", str(page_size), "--offset", "0"])
    total = int(first["total"])

    def extract_meta(item: dict[str, Any]) -> dict[str, Any]:
        f = item["factor"]
        return {
            "id": int(f["id"]),
            "name": f.get("name"),
            "kind": f.get("kind"),
            "source": f.get("source"),
            "status": f.get("status"),
            "discovery_end_date": f.get("discovery_end_date"),
            "created_at": f.get("created_at"),
            "field_groups": list(f.get("field_groups") or []),
            "arena_ids": list(item.get("arena_ids") or []),
            "expr_toml": f.get("expr_toml"),
        }

    records: dict[int, dict[str, Any]] = {}
    for it in first.get("items", []):
        m = extract_meta(it)
        records[m["id"]] = m

    offsets = list(range(page_size, total, page_size))

    def fetch_page(offset: int) -> list[dict[str, Any]]:
        page = run_cli_json(
            [
                "factor",
                "list",
                *base_args,
                "--sort",
                "id",
                "--order",
                "asc",
                "--limit",
                str(page_size),
                "--offset",
                str(offset),
            ]
        )
        return [extract_meta(it) for it in page.get("items", [])]

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        for batch in pool.map(fetch_page, offsets):
            for m in batch:
                records[m["id"]] = m

    return {"reported_total": total, "fetched_count": len(records), "records": records}


def infer_field_groups_from_expr(
    expr_toml: str,
    field_to_group: dict[str, str],
    operator_names: set[str],
) -> tuple[set[str], list[str]]:
    """Parse expr_toml [steps] and traverse ONLY steps reachable from `output`."""
    doc = tomllib.loads(expr_toml)
    params = set((doc.get("params") or {}).keys())
    steps = doc.get("steps") or {}
    step_names = set(steps.keys())

    # Traverse dependency DAG starting from `output` (mirrors server live-AST pruning)
    root = "output" if "output" in steps else (next(reversed(steps)) if steps else None)
    visited: set[str] = set()
    stack: list[str] = [root] if root is not None else []

    referenced_fields: set[str] = set()
    derived_groups: set[str] = set()

    while stack:
        step_key = stack.pop()
        if step_key in visited:
            continue
        visited.add(step_key)
        expr_str = steps.get(step_key)
        if not isinstance(expr_str, str):
            continue
        cleaned = re.sub(r'"[^"]*"|\'[^\']*\'', " ", expr_str)
        for tok in IDENT_RE.findall(cleaned):
            if tok in step_names:
                if tok not in visited:
                    stack.append(tok)
                continue
            if tok in INDUSTRY_OPERATORS:
                derived_groups.add("industry")
                continue
            if tok in operator_names or tok in params:
                continue
            if tok in field_to_group:
                referenced_fields.add(tok)
                derived_groups.add(field_to_group[tok])

    return derived_groups, sorted(referenced_fields)


def verify_step0() -> tuple[dict[str, Any], dict[str, Any]]:
    _, ver_out, _ = run_cli(["--version"])
    whoami = run_cli_json(["auth", "whoami"])
    caps = run_cli_json(["capabilities"])

    builtin_fields = caps["factor_dsl"]["builtin_fields"]
    builtin_groups = sorted({f["field_group"] for f in builtin_fields})
    summary = {
        "cli_version": ver_out,
        "whoami": whoami,
        "server_build_id": caps.get("build_id"),
        "protocol_version": caps.get("protocol_version"),
        "server_version": caps.get("server_version"),
        "combine_post_neutralize_schema": caps.get("combine", {}).get("post_neutralize"),
        "builtin_field_count": len(builtin_fields),
        "builtin_field_groups": builtin_groups,
        "canonical_13_groups": CANONICAL_13_GROUPS,
    }
    return summary, caps


def verify_pr248(
    caps: dict[str, Any],
    arena2_records: dict[int, dict[str, Any]],
    study_id: int = 24,
) -> dict[str, Any]:
    field_to_group = {f["name"]: f["field_group"] for f in caps["factor_dsl"]["builtin_fields"]}
    operator_names = {o["name"] for o in caps["factor_dsl"]["operators"]}

    # Verify all 13 canonical groups are declared in CLI --field-group help
    _, help_out, _ = run_cli(["factor", "list", "--help"])
    cli_groups_present = all(g in help_out for g in CANONICAL_13_GROUPS)

    # Filter Arena 2 strictly <= 2024-12-31, source != manual
    eligible = [
        r
        for r in arena2_records.values()
        if r["source"] != "manual"
        and r["discovery_end_date"] is not None
        and r["discovery_end_date"] <= "2024-12-31"
        and r["expr_toml"]
    ]

    rng = random.Random(20261227)
    target_families = ["intraday", "fundamental", "flow_margin", "event", "ownership"]
    sample_audit: dict[str, Any] = {}
    all_sample_mismatches: list[dict[str, Any]] = []

    for fam in target_families:
        pool = [r for r in eligible if fam in r["field_groups"]]
        pool.sort(key=lambda x: x["id"])
        sample_size = len(pool) if fam == "ownership" else min(20, len(pool))
        chosen = pool if fam == "ownership" else rng.sample(pool, sample_size)
        mismatches = []
        for r in chosen:
            expected, ref_fields = infer_field_groups_from_expr(
                r["expr_toml"], field_to_group, operator_names
            )
            actual = set(r["field_groups"])
            if expected != actual:
                item = {
                    "id": r["id"],
                    "name": r["name"],
                    "family": fam,
                    "expected": sorted(expected),
                    "actual": sorted(actual),
                    "missing": sorted(expected - actual),
                    "extra": sorted(actual - expected),
                    "ref_fields": ref_fields,
                }
                mismatches.append(item)
                all_sample_mismatches.append(item)
        sample_audit[fam] = {
            "arena2_eligible_count": len(pool),
            "sampled_count": len(chosen),
            "exact_match_count": len(chosen) - len(mismatches),
            "mismatch_count": len(mismatches),
            "sampled_ids": [r["id"] for r in chosen],
            "mismatches": mismatches,
        }

    # Bonus: Full-corpus AST vs field_groups audit across ALL 20,545 Arena 2 factors!
    full_mismatches: list[dict[str, Any]] = []
    full_parse_errors: list[int] = []
    for r in eligible:
        try:
            expected, ref_fields = infer_field_groups_from_expr(
                r["expr_toml"], field_to_group, operator_names
            )
        except (tomllib.TOMLDecodeError, KeyError, TypeError, ValueError):
            full_parse_errors.append(r["id"])
            continue
        actual = set(r["field_groups"])
        if expected != actual:
            if len(full_mismatches) < 20:
                full_mismatches.append(
                    {
                        "id": r["id"],
                        "name": r["name"],
                        "expected": sorted(expected),
                        "actual": sorted(actual),
                        "missing": sorted(expected - actual),
                        "extra": sorted(actual - expected),
                        "ref_fields": ref_fields,
                    }
                )
            else:
                full_mismatches.append({"id": r["id"], "truncated": True})

    # Preview behavior check on Study 24
    rolling_spec = json.loads(Path("configs/factor_sets/v2_m15_balanced_quota_v1.json").read_text())
    rc_roll, out_roll, err_roll = run_cli(
        ["factor-set", "preview", "--study", str(study_id), "--filter", json.dumps(rolling_spec), "--json"]
    )
    static_quota_spec = {
        "accepted_only": False,
        "exclude_sources": ["manual"],
        "exclude_field_groups": ["ownership", "etf"],
        "max_discovery_end_date": "2024-12-31",
        "max_factors": 36,
        "field_group_quotas": {
            "fundamental": {"min": 9, "min_ratio": 0.20},
            "flow_margin": {"min": 5, "min_ratio": 0.10},
            "event": {"min": 3, "min_ratio": 0.05},
            "intraday": {"min": 6, "max": 12, "min_ratio": 0.15, "max_ratio": 0.35},
            "ohlcv": {"max": 15, "max_ratio": 0.42},
        },
    }
    rc_st, out_st, err_st = run_cli(
        ["factor-set", "preview", "--study", str(study_id), "--filter", json.dumps(static_quota_spec), "--json"]
    )
    static_preview_summary: dict[str, Any] = {"exit_code": rc_st}
    if rc_st == 0:
        sp = json.loads(out_st)
        static_preview_summary.update(
            {
                "source_count": sp.get("source_count"),
                "metric_passed_count": sp.get("metric_passed_count"),
                "selected_count": sp.get("selected_count"),
                "items_len": len(sp.get("items") or []),
                "field_group_counts": sp.get("field_group_counts"),
                "respects_max_factors_36": (sp.get("selected_count") or 0) <= 36,
                "respects_ohlcv_max_15": (sp.get("field_group_counts") or {}).get("ohlcv", 0) <= 15,
                "respects_intraday_max_12": (sp.get("field_group_counts") or {}).get("intraday", 0) <= 12,
            }
        )
    else:
        static_preview_summary["error"] = out_st or err_st

    return {
        "canonical_group_count": len(CANONICAL_13_GROUPS),
        "cli_declares_all_13_groups": cli_groups_present,
        "stratified_sample_audit": sample_audit,
        "sample_total_checked": sum(v["sampled_count"] for v in sample_audit.values()),
        "sample_total_mismatches": len(all_sample_mismatches),
        "full_arena2_checked": len(eligible),
        "full_arena2_parse_errors": len(full_parse_errors),
        "full_arena2_mismatches_count": len(full_mismatches),
        "full_arena2_mismatches_sample": full_mismatches[:10],
        "preview_rolling_rejection": {"exit_code": rc_roll, "output": out_roll or err_roll},
        "preview_static_quota_behavior": static_preview_summary,
    }


def verify_pr244(study_id: int = 24) -> dict[str, Any]:
    rc_help, out_help, err_help = run_cli(["factor-set", "accept", "--help"])
    rc_call, out_call, err_call = run_cli(["factor-set", "accept", "73", "--study", str(study_id)])
    _, fs_help, _ = run_cli(["factor-set", "--help"])

    base_spec = {
        "accepted_only": False,
        "exclude_sources": ["manual"],
        "exclude_field_groups": ["ownership", "etf"],
        "max_discovery_end_date": "2024-12-31",
        "max_factors": 36,
    }
    rc_a, out_a, err_a = run_cli(
        ["factor-set", "preview", "--study", str(study_id), "--filter", json.dumps(base_spec), "--json"]
    )
    rc_b, out_b, _err_b = run_cli(
        [
            "factor-set",
            "preview",
            "--study",
            str(study_id),
            "--filter",
            json.dumps({**base_spec, "neutralize": "sector_size"}),
            "--json",
        ]
    )
    rc_c, out_c, err_c = run_cli(
        [
            "factor-set",
            "preview",
            "--study",
            str(study_id),
            "--filter",
            json.dumps({**base_spec, "neutralize": "sector"}),
            "--json",
        ]
    )

    ja = json.loads(out_a) if rc_a == 0 else None
    jb = json.loads(out_b) if rc_b == 0 else None
    return {
        "accept_in_factor_set_help": "accept" in fs_help.lower(),
        "accept_help_probe": {"exit_code": rc_help, "output": err_help or out_help},
        "accept_call_probe": {"exit_code": rc_call, "output": err_call or out_call},
        "neutralize_omit_exit": rc_a,
        "neutralize_same_exit": rc_b,
        "neutralize_cross_exit": rc_c,
        "omit_equals_same_exact_json": ja is not None and ja == jb,
        "omit_summary": {k: ja[k] for k in ja if k != "items"} if ja else (out_a or err_a),
        "cross_rejection_output": out_c or err_c,
    }


def verify_pr252(
    filtered_expr: dict[str, Any],
    arena2_expr: dict[str, Any],
) -> dict[str, Any]:
    # 1. Parameter matrix
    queries = {
        "all_cn_a": ["--market", "cn_a"],
        "cn_a_expr": ["--market", "cn_a", "--kind", "expr"],
        "cn_a_wm2024": ["--market", "cn_a", "--max-discovery-end-date", "2024-12-31"],
        "cn_a_ex_manual": ["--market", "cn_a", "--exclude-source", "manual"],
        "cn_a_wm2024_ex_manual": [
            "--market",
            "cn_a",
            "--max-discovery-end-date",
            "2024-12-31",
            "--exclude-source",
            "manual",
        ],
        "cn_a_expr_wm2024_ex_manual": [
            "--market",
            "cn_a",
            "--kind",
            "expr",
            "--max-discovery-end-date",
            "2024-12-31",
            "--exclude-source",
            "manual",
        ],
        "arena2_all": ["--arena", "2"],
        "arena2_expr": ["--arena", "2", "--kind", "expr"],
        "fg_fundamental": [
            "--market",
            "cn_a",
            "--kind",
            "expr",
            "--max-discovery-end-date",
            "2024-12-31",
            "--exclude-source",
            "manual",
            "--field-group",
            "fundamental",
        ],
        "fg_flow_margin": [
            "--market",
            "cn_a",
            "--kind",
            "expr",
            "--max-discovery-end-date",
            "2024-12-31",
            "--exclude-source",
            "manual",
            "--field-group",
            "flow_margin",
        ],
        "fg_fundamental_or_flow_margin": [
            "--market",
            "cn_a",
            "--kind",
            "expr",
            "--max-discovery-end-date",
            "2024-12-31",
            "--exclude-source",
            "manual",
            "--field-group",
            "fundamental",
            "--field-group",
            "flow_margin",
        ],
    }
    totals: dict[str, int] = {}
    for label, qargs in queries.items():
        res = run_cli_json(["factor", "list", *qargs, "--limit", "1"])
        totals[label] = int(res["total"])

    # Verify repeatable --field-group OR semantics on first 200 items + exact count vs full scan
    fg_page = run_cli_json(["factor", "list", *queries["fg_fundamental_or_flow_margin"], "--limit", "200"])
    fg_page_valid_or = all(
        ("fundamental" in (it["factor"].get("field_groups") or []))
        or ("flow_margin" in (it["factor"].get("field_groups") or []))
        for it in fg_page.get("items", [])
    )

    # 2. Full-scan compliance checks on filtered_expr (20,547)
    recs_f = filtered_expr["records"]
    recs_a2 = arena2_expr["records"]

    gt_watermark = [r["id"] for r in recs_f.values() if r["discovery_end_date"] and r["discovery_end_date"] > "2024-12-31"]
    null_watermark = [r["id"] for r in recs_f.values() if r["discovery_end_date"] is None]
    manual_leaks = [r["id"] for r in recs_f.values() if r["source"] == "manual"]
    source_dist = Counter(r["source"] for r in recs_f.values())
    kind_dist = Counter(r["kind"] for r in recs_f.values())
    max_wm = max((r["discovery_end_date"] for r in recs_f.values() if r["discovery_end_date"]), default=None)
    min_wm = min((r["discovery_end_date"] for r in recs_f.values() if r["discovery_end_date"]), default=None)

    # Cross-check OR union count from local full scan
    local_fun = sum(1 for r in recs_f.values() if "fundamental" in r["field_groups"])
    local_flw = sum(1 for r in recs_f.values() if "flow_margin" in r["field_groups"])
    local_or = sum(
        1 for r in recs_f.values() if ("fundamental" in r["field_groups"] or "flow_margin" in r["field_groups"])
    )
    local_and = sum(
        1 for r in recs_f.values() if ("fundamental" in r["field_groups"] and "flow_margin" in r["field_groups"])
    )

    # 3. Exact bidirectional diff: filtered_expr vs arena2_expr (metadata only, NEVER eval)
    only_in_filtered = sorted(set(recs_f.keys()) - set(recs_a2.keys()))
    only_in_arena2 = sorted(set(recs_a2.keys()) - set(recs_f.keys()))

    def strip_expr(r: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in r.items() if k != "expr_toml"}

    return {
        "parameter_totals": totals,
        "field_group_repeat_semantics": {
            "mode": "OR",
            "server_fundamental": totals["fg_fundamental"],
            "server_flow_margin": totals["fg_flow_margin"],
            "server_repeated": totals["fg_fundamental_or_flow_margin"],
            "local_full_scan_fundamental": local_fun,
            "local_full_scan_flow_margin": local_flw,
            "local_full_scan_or": local_or,
            "local_full_scan_and": local_and,
            "exact_count_match": (
                totals["fg_fundamental"] == local_fun
                and totals["fg_flow_margin"] == local_flw
                and totals["fg_fundamental_or_flow_margin"] == local_or
            ),
            "sample_200_all_satisfy_or": fg_page_valid_or,
        },
        "full_scan_compliance": {
            "reported_total": filtered_expr["reported_total"],
            "fetched_unique_ids": filtered_expr["fetched_count"],
            "gt_2024_12_31_count": len(gt_watermark),
            "null_watermark_count": len(null_watermark),
            "manual_source_count": len(manual_leaks),
            "min_discovery_end_date": min_wm,
            "max_discovery_end_date": max_wm,
            "source_distribution": dict(source_dist),
            "kind_distribution": dict(kind_dist),
        },
        "diff_filtered_vs_arena2": {
            "filtered_count": len(recs_f),
            "arena2_count": len(recs_a2),
            "only_in_filtered_count": len(only_in_filtered),
            "only_in_arena2_count": len(only_in_arena2),
            "only_in_filtered_metadata": [strip_expr(recs_f[i]) for i in only_in_filtered],
            "only_in_arena2_metadata": [strip_expr(recs_a2[i]) for i in only_in_arena2],
        },
    }


def verify_pr250_dry_run(study_id: int = 24, factor_set_id: int = 73) -> list[dict[str, Any]]:
    cases = [
        ("valid_ss_lb20_s050", True, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"style": "vol", "controls": "sector_size", "lookback_days": 20, "strength": 0.50}}),
        ("valid_ss_lb20_s075", True, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"style": "vol", "controls": "sector_size", "lookback_days": 20, "strength": 0.75}}),
        ("valid_ss_lb20_s100", True, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"style": "vol", "controls": "sector_size", "lookback_days": 20, "strength": 1.00}}),
        ("valid_none_lb20_s100", True, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"style": "vol", "controls": "none", "lookback_days": 20, "strength": 1.00}}),
        ("valid_lb5_min", True, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"style": "vol", "controls": "sector_size", "lookback_days": 5, "strength": 0.50}}),
        ("valid_lb250_max", True, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"style": "vol", "controls": "sector_size", "lookback_days": 250, "strength": 1.00}}),
        ("valid_defaults_style_and_strength", True, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"style": "vol", "strength": 0.50}}),
        ("invalid_missing_style", False, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"strength": 0.50}}),
        ("invalid_missing_strength", False, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"style": "vol"}}),
        ("invalid_strength_0", False, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"style": "vol", "controls": "sector_size", "lookback_days": 20, "strength": 0.0}}),
        ("invalid_strength_1.5", False, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"style": "vol", "controls": "sector_size", "lookback_days": 20, "strength": 1.5}}),
        ("invalid_strength_neg", False, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"style": "vol", "controls": "sector_size", "lookback_days": 20, "strength": -0.2}}),
        ("invalid_lb_3", False, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"style": "vol", "controls": "sector_size", "lookback_days": 3, "strength": 0.50}}),
        ("invalid_lb_251", False, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"style": "vol", "controls": "sector_size", "lookback_days": 251, "strength": 0.50}}),
        ("invalid_style_size", False, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"style": "size", "controls": "sector_size", "lookback_days": 20, "strength": 0.50}}),
        ("invalid_controls_sector", False, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"style": "vol", "controls": "sector", "lookback_days": 20, "strength": 0.50}}),
        ("invalid_styles_array_key", False, {"label_horizon": 5, "preprocess": "cs_zscore", "post_neutralize": {"styles": ["vol"], "controls": "sector_size", "lookback_days": 20, "strength": 0.50}}),
    ]
    out_rows = []
    for name, expect_ok, ov in cases:
        rc, out, err = run_cli(
            [
                "combine",
                "run",
                "--study",
                str(study_id),
                "--factor-set",
                str(factor_set_id),
                "--model-type",
                "equal_rank",
                "--dry-run",
                "--overrides",
                json.dumps(ov),
                "--json",
            ]
        )
        passed = (rc == 0) == expect_ok
        rec: dict[str, Any] = {"case": name, "expect_ok": expect_ok, "exit_code": rc, "assertion_passed": passed}
        if rc == 0:
            rec["resolved_post_neutralize"] = json.loads(out).get("resolved_config", {}).get("post_neutralize")
        else:
            rec["error"] = out or err
        out_rows.append(rec)
    return out_rows


def verify_pr245_and_pr247() -> dict[str, Any]:
    arenas = run_cli_json(["mining-arena", "list"])
    arena_fields_ok = all(
        all(k in it["arena"] for k in ("max_two_sided_turnover", "min_margin_bps", "min_rank_autocorr_1d"))
        for it in arenas.get("items", [])
    )
    rc_create, out_create, err_create = run_cli(
        [
            "mining-arena",
            "create",
            "--name",
            "rbac_probe_do_not_create",
            "--universe",
            "all-stock",
            "--benchmark",
            "H00300.CSI",
            "--start-date",
            "2018-01-02",
            "--end-date",
            "2024-12-31",
            "--json",
        ]
    )
    if rc_create == 0:
        raise RuntimeError(f"P0 SECURITY DEFECT: mining-arena create succeeded as research role: {out_create}")

    llm_list = run_cli_json(["llm-mine", "list"])
    _, propose_help, _ = run_cli(["llm-mine", "propose", "--help"])
    rc_app, out_app, err_app = run_cli(["llm-mine", "approve", "999999", "--json"])
    if rc_app == 0:
        raise RuntimeError(f"P0 SECURITY DEFECT: llm-mine approve succeeded as research role: {out_app}")

    return {
        "pr245": {
            "arena_total": arenas.get("total"),
            "all_gate_fields_exposed": arena_fields_ok,
            "create_rbac_exit_code": rc_create,
            "create_rbac_output": out_create or err_create,
            "create_rbac_is_403": '"status":403' in (out_create + err_create),
        },
        "pr247": {
            "llm_mine_list_count": len(llm_list) if isinstance(llm_list, list) else None,
            "propose_help_has_arena": "--arena" in propose_help,
            "propose_help_has_topic": "--topic" in propose_help,
            "propose_help_has_prefer_groups": "--prefer-groups" in propose_help,
            "propose_help_has_max_candidates": "--max-candidates" in propose_help,
            "propose_help_has_max_rounds": "--max-rounds" in propose_help,
            "propose_help_has_max_turnover": "--max-turnover" in propose_help,
            "approve_rbac_exit_code": rc_app,
            "approve_rbac_output": out_app or err_app,
            "approve_rbac_is_403": '"status":403' in (out_app + err_app),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Wave 1 Alpha 6-PR read-only acceptance suite.")
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--out", type=Path, default=Path("scratch/wave1_verify_results.json"))
    args = parser.parse_args()

    t0 = time.time()
    step0, caps = verify_step0()
    print(f"[Step 0] CLI={step0['cli_version']} server={step0['server_build_id']} proto={step0['protocol_version']}")

    print("[Scan] Fetching full metadata for filtered cn_a (expr, <=2024-12-31, exclude manual)...")
    filtered_expr = fetch_all_factor_metadata(
        ["--market", "cn_a", "--kind", "expr", "--max-discovery-end-date", "2024-12-31", "--exclude-source", "manual"]
    )
    print(f"       fetched {filtered_expr['fetched_count']} / {filtered_expr['reported_total']}")

    print("[Scan] Fetching full metadata for Arena 2 (expr)...")
    arena2_expr = fetch_all_factor_metadata(["--arena", "2", "--kind", "expr"])
    print(f"       fetched {arena2_expr['fetched_count']} / {arena2_expr['reported_total']}")

    pr248 = verify_pr248(caps, arena2_expr["records"], study_id=args.study)
    pr244 = verify_pr244(study_id=args.study)
    pr252 = verify_pr252(filtered_expr, arena2_expr)
    pr250_dry = verify_pr250_dry_run(study_id=args.study, factor_set_id=73)
    pr245_247 = verify_pr245_and_pr247()

    report = {
        "elapsed_seconds": round(time.time() - t0, 2),
        "step0": step0,
        "pr248": pr248,
        "pr244": pr244,
        "pr252": pr252,
        "pr250_dry_run": pr250_dry,
        "pr245": pr245_247["pr245"],
        "pr247": pr245_247["pr247"],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved full results to {args.out} in {report['elapsed_seconds']}s")
    print("Summary:")
    print(
        f"  PR #248: 13 groups={pr248['cli_declares_all_13_groups']}, "
        f"sample={pr248['sample_total_checked']} mismatches={pr248['sample_total_mismatches']}, "
        f"full_arena2={pr248['full_arena2_checked']} mismatches={pr248['full_arena2_mismatches_count']} "
        f"parse_err={pr248['full_arena2_parse_errors']}, "
        f"static_preview_selected={pr248['preview_static_quota_behavior'].get('selected_count')}"
    )
    print(
        f"  PR #244: accept_removed={not pr244['accept_in_factor_set_help'] and pr244['accept_call_probe']['exit_code'] != 0}, "
        f"omit==same={pr244['omit_equals_same_exact_json']}, cross_exit={pr244['neutralize_cross_exit']}"
    )
    print(
        f"  PR #252: scanned={pr252['full_scan_compliance']['fetched_unique_ids']}, "
        f"gt_wm={pr252['full_scan_compliance']['gt_2024_12_31_count']}, "
        f"null_wm={pr252['full_scan_compliance']['null_watermark_count']}, "
        f"manual={pr252['full_scan_compliance']['manual_source_count']}, "
        f"only_in_filtered={pr252['diff_filtered_vs_arena2']['only_in_filtered_count']}, "
        f"only_in_arena2={pr252['diff_filtered_vs_arena2']['only_in_arena2_count']}"
    )
    print(
        f"  PR #250 dry-run: {sum(1 for r in pr250_dry if r['assertion_passed'])}/{len(pr250_dry)} passed"
    )
    print(
        f"  PR #245: gate_fields={pr245_247['pr245']['all_gate_fields_exposed']}, create_403={pr245_247['pr245']['create_rbac_is_403']}"
    )
    print(
        f"  PR #247: approve_403={pr245_247['pr247']['approve_rbac_is_403']}"
    )


if __name__ == "__main__":
    main()
