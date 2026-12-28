"""Read-only audit and snapshot builder for Ridgeford v2-M2 GP Wave 1 (Arena 4).

Strictly enforces:
1. Arena 4 isolation (2018-01-02..2024-12-31, sector_size, fee_bps=15.0) and zero OOS (> 2024-12-31).
2. Strict source == "gp" / origin == "gp" filtering to prevent mixing parallel Wave 5r2 LLM runs.
3. Physical field_groups zero-leakage verification per leg against capabilities.factor_dsl.builtin_fields.
4. Parent-vs-offspring pruning/metric comparison, Hall of Fame sign-crowding audit, and style compliance.
5. Recursive hard assertion that zero "eval" keys exist anywhere in persisted JSON snapshots.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
        python scripts/audit_v2_m2_gp_wave1.py --scratch-dir <dir> --capabilities-file <path> \
        --out docs/experiments/data/v2_m2_gp_wave1_snapshot.json
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

MAX_DISCOVERY_END_DATE = "2024-12-31"
ARENA_ID = 4

LEG_ALLOWED_FIELD_GROUPS: dict[str, set[str]] = {
    "leg_a": {"fundamental", "cap_valuation", "ohlcv"},
    "leg_b": {"event", "cap_valuation", "flow_margin", "ohlcv"},
    "leg_c": {"intraday", "ohlcv", "cap_valuation"},
}

LEG_FORBIDDEN_FIELD_GROUPS: dict[str, set[str]] = {
    "leg_a": {"intraday", "event", "flow_margin", "ownership", "benchmark", "etf"},
    "leg_b": {"fundamental", "intraday", "ownership", "benchmark", "etf"},
    "leg_c": {"fundamental", "event", "flow_margin", "ownership", "benchmark", "etf"},
}

DEFAULT_LEG_A_SEEDS = [69070, 68742, 68511, 67210, 67655, 67016]
DEFAULT_LEG_B_SEEDS = [67341, 67518, 68846, 66300, 68748, 68801, 68884]
DEFAULT_LEG_C_SEEDS = [68388, 68301, 68484, 68679, 68719]
EXCLUDED_CANDIDATE_SEEDS = {
    68781: "corr_size=+0.117 < +0.15 native positive size threshold",
    67447: "uses benchmark field (bench_close) outside Leg B field_groups",
}

STAGE1_422_ENUM_MISMATCH = {
    "attempted_field_groups": ["fundamental", "cap_valuation", "ohlcv"],
    "http_status": 422,
    "error_code": "invalid_json",
    "error_field": "config.space.field_groups[0]",
    "error_message": (
        'invalid field "config.space.field_groups[0]": unknown variant `fundamental`, '
        "expected one of `price_volume`, `daily_basic`, `money_flow`, `margin_trading`, "
        "`financial_report`, `events`, `intraday`, `ownership`"
    ),
    "accepted_legacy_variants": [
        "price_volume",
        "daily_basic",
        "money_flow",
        "margin_trading",
        "financial_report",
        "events",
        "intraday",
        "ownership",
    ],
    "canonical_to_legacy_mapping": {
        "ohlcv": ["price_volume"],
        "cap_valuation": ["daily_basic"],
        "fundamental": ["financial_report"],
        "event": ["events"],
        "flow_margin": ["money_flow", "margin_trading"],
        "intraday": ["intraday"],
        "ownership": ["ownership"],
    },
}

GP_SCHEMA_SIGN_FILTER_AUDIT = {
    "server_build_id": "34767852d2f4-linux-x86_64",
    "has_fitness_positive_only_switch": False,
    "has_hof_sign_filter_switch": False,
    "quality_gate_auto_flip_sign_effective_stage": "gp_finalizing_only",
    "quality_gate_hidden_default_discovered": {
        "field": "quality_gate.min_rank_autocorr_1d",
        "server_default_value": 0.75,
        "distinct_from": "fitness.min_rank_autocorr",
    },
}


def assert_no_eval_key(obj: Any, path: str = "$") -> None:
    """Recursively assert that no dict at any nesting depth contains the key 'eval'."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key == "eval":
                raise ValueError(f"Forbidden key 'eval' found at {path}.{key}")
            assert_no_eval_key(value, f"{path}.{key}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            assert_no_eval_key(item, f"{path}[{idx}]")


def extract_field_groups_from_toml(
    expr_toml: str,
    field_to_group: dict[str, str],
) -> tuple[list[str], list[str]]:
    """Parse builtin field identifiers from expr_toml and return (sorted groups, sorted fields)."""
    tokens = set(re.findall(r"\b[a-zA-Z_][a-zA-Z0-9_]*\b", expr_toml or ""))
    fields = sorted(tok for tok in tokens if tok in field_to_group)
    groups = sorted({field_to_group[fld] for fld in fields})
    return groups, fields


def count_toml_steps(expr_toml: str) -> int:
    """Count non-comment assignment lines in [steps] as a proxy for expression complexity."""
    in_steps = False
    count = 0
    for raw_line in (expr_toml or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            in_steps = line == "[steps]"
            continue
        if in_steps and "=" in line:
            count += 1
    return count


def estimate_max_single_window(expr_toml: str) -> int:
    """Estimate maximum single rolling window parameter from [params] and inline ts_* literals."""
    params = [
        int(m.group(2))
        for m in re.finditer(r"^([a-zA-Z_]\w*)\s*=\s*(\d+)\s*$", expr_toml or "", re.MULTILINE)
    ]
    inline = [
        int(x) for x in re.findall(r"ts_\w+\([^)]*?,\s*(\d+)\s*(?:,|\))", expr_toml or "")
    ]
    return max(params + inline + [0])


def filter_gp_factors(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strictly retain only Arena 4 in-sample GP factors (source == 'gp', watermark <= 2024-12-31)."""
    filtered: list[dict[str, Any]] = []
    for item in items:
        factor = item.get("factor", item)
        if factor.get("source") != "gp":
            continue
        ded = factor.get("discovery_end_date")
        if ded is not None and str(ded) > MAX_DISCOVERY_END_DATE:
            continue
        filtered.append(item)
    return filtered


def filter_gp_rejections(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strictly retain only GP-origin rejections (origin == 'gp'), excluding LLM/GRU runs."""
    return [item for item in items if item.get("origin") == "gp"]


def check_leg_field_group_isolation(
    leg: str,
    parsed_groups: list[str] | set[str],
) -> dict[str, Any]:
    """Verify whether parsed field groups stay strictly within a leg's allowed space."""
    if leg not in LEG_ALLOWED_FIELD_GROUPS:
        raise ValueError(f"Unknown leg '{leg}'; expected one of {sorted(LEG_ALLOWED_FIELD_GROUPS)}")
    groups_set = set(parsed_groups)
    allowed = LEG_ALLOWED_FIELD_GROUPS[leg]
    forbidden = LEG_FORBIDDEN_FIELD_GROUPS[leg]
    leaked_groups = sorted(groups_set - allowed)
    forbidden_hits = sorted(groups_set & forbidden)
    return {
        "leg": leg,
        "parsed_groups": sorted(groups_set),
        "leaked_groups": leaked_groups,
        "forbidden_hits": forbidden_hits,
        "clean": len(leaked_groups) == 0 and len(forbidden_hits) == 0,
    }


def classify_style_compliance(metrics: dict[str, Any]) -> dict[str, bool | None]:
    """Classify Track 1, Full 3D, and strong negative-vol proxy flags from Arena 4 metrics."""
    corr_vol = metrics.get("corr_vol")
    corr_size = metrics.get("corr_size")
    corr_liq = metrics.get("corr_liq")
    if corr_vol is None or corr_size is None:
        return {
            "track1_pass": None,
            "full3d_pass": None,
            "strong_neg_vol": None,
        }
    track1 = abs(float(corr_vol)) <= 0.25 and float(corr_size) >= 0.15
    full3d = (
        float(corr_vol) >= -0.15
        and float(corr_size) >= 0.25
        and (corr_liq is not None and float(corr_liq) >= 0.08)
    )
    strong_neg_vol = float(corr_vol) < -0.25
    return {
        "track1_pass": track1,
        "full3d_pass": full3d,
        "strong_neg_vol": strong_neg_vol,
    }


def summarize_style_distribution(metric_records: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate Track 1, Full 3D, and style exposure medians across a set of factor metrics."""
    vols: list[float] = []
    sizes: list[float] = []
    liqs: list[float] = []
    track1_count = 0
    full3d_count = 0
    strong_neg_vol_count = 0
    with_style = 0

    for rec in metric_records:
        cls = classify_style_compliance(rec)
        if cls["track1_pass"] is None:
            continue
        with_style += 1
        vols.append(float(rec["corr_vol"]))
        sizes.append(float(rec["corr_size"]))
        if rec.get("corr_liq") is not None:
            liqs.append(float(rec["corr_liq"]))
        if cls["track1_pass"]:
            track1_count += 1
        if cls["full3d_pass"]:
            full3d_count += 1
        if cls["strong_neg_vol"]:
            strong_neg_vol_count += 1

    return {
        "total_records": len(metric_records),
        "with_style_metrics": with_style,
        "track1_count": track1_count,
        "track1_rate": round(track1_count / with_style, 4) if with_style else None,
        "full3d_count": full3d_count,
        "full3d_rate": round(full3d_count / with_style, 4) if with_style else None,
        "strong_neg_vol_count": strong_neg_vol_count,
        "strong_neg_vol_rate": round(strong_neg_vol_count / with_style, 4) if with_style else None,
        "median_corr_vol": round(statistics.median(vols), 4) if vols else None,
        "median_corr_size": round(statistics.median(sizes), 4) if sizes else None,
        "median_corr_liq": round(statistics.median(liqs), 4) if liqs else None,
    }


def compare_parent_vs_offspring(
    parents_by_id: dict[int, dict[str, Any]],
    offspring: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Compare each GP offspring against the mean of its matched LLM parent seeds."""
    comparisons: list[dict[str, Any]] = []
    metric_keys = [
        "steps_count",
        "two_sided_turnover",
        "ir",
        "margin_bps",
        "top5_ann_excess_5d",
        "corr_vol",
        "corr_size",
        "corr_liq",
    ]
    for child in offspring:
        parent_ids = [pid for pid in (child.get("parent_ids") or []) if pid in parents_by_id]
        if not parent_ids:
            continue
        child_metrics = child.get("arena4_metrics", child)
        deltas: dict[str, float | None] = {}
        parent_means: dict[str, float | None] = {}
        for key in metric_keys:
            p_vals = [
                float(parents_by_id[pid].get("arena4_metrics", parents_by_id[pid])[key])
                for pid in parent_ids
                if parents_by_id[pid].get("arena4_metrics", parents_by_id[pid]).get(key) is not None
            ]
            c_val = child_metrics.get(key)
            if p_vals and c_val is not None:
                p_mean = sum(p_vals) / len(p_vals)
                parent_means[key] = round(p_mean, 6)
                deltas[key] = round(float(c_val) - p_mean, 6)
            else:
                parent_means[key] = None
                deltas[key] = None
        comparisons.append(
            {
                "offspring_id": child.get("id"),
                "offspring_name": child.get("name"),
                "parent_ids": parent_ids,
                "parent_mean_metrics": parent_means,
                "offspring_vs_parent_delta": deltas,
            }
        )
    return comparisons


def analyze_hof_sign_crowding(
    elites: list[dict[str, Any]],
    hall_of_fame_size: int,
    field_to_group: dict[str, str],
    leg: str = "leg_a",
) -> dict[str, Any]:
    """Audit Hall of Fame sign crowding, auto_flip_sign=false blocking, and field_group leaks."""
    recorded_indices = sorted(int(e["elite_index"]) for e in elites if "elite_index" in e)
    missing_indices = sorted(set(range(hall_of_fame_size)) - set(recorded_indices))

    pos_elites = [e for e in elites if float(e.get("train_icir") or 0.0) > 0.0]
    neg_elites = [e for e in elites if float(e.get("train_icir") or 0.0) < 0.0]
    zero_elites = [e for e in elites if float(e.get("train_icir") or 0.0) == 0.0]

    neg_outcomes = Counter(e.get("outcome") for e in neg_elites)
    pos_outcomes = Counter(e.get("outcome") for e in pos_elites)
    all_outcomes = Counter(e.get("outcome") for e in elites)

    neg_leaked_accepted = [e for e in neg_elites if e.get("outcome") == "accepted"]
    wasted_window_probes_on_neg = 0
    neg_window_probe_elites: list[int] = []
    gate1_failure_counts: Counter[str] = Counter()
    pos_gate1_failures: Counter[str] = Counter()
    neg_gate1_failures: Counter[str] = Counter()
    leaks: list[dict[str, Any]] = []
    seed_derived_count = 0
    ast_nodes_list: list[int] = []
    ast_depths_list: list[int] = []

    for elite in elites:
        if elite.get("parent_factor_ids"):
            seed_derived_count += 1
        if elite.get("ast_nodes") is not None:
            ast_nodes_list.append(int(elite["ast_nodes"]))
        if elite.get("ast_depth") is not None:
            ast_depths_list.append(int(elite["ast_depth"]))

        parsed_groups, used_fields = extract_field_groups_from_toml(
            elite.get("expr_toml") or "",
            field_to_group,
        )
        iso = check_leg_field_group_isolation(leg, parsed_groups)
        if not iso["clean"]:
            leaks.append(
                {
                    "elite_index": elite.get("elite_index"),
                    "leaked_groups": iso["leaked_groups"],
                    "forbidden_hits": iso["forbidden_hits"],
                    "used_fields": used_fields,
                }
            )

        raw_diag = elite.get("diagnostic_json")
        diag = json.loads(raw_diag) if isinstance(raw_diag, str) and raw_diag else (raw_diag or {})
        is_neg = float(elite.get("train_icir") or 0.0) < 0.0
        fails = diag.get("failures") or (diag.get("gate1") or {}).get("failures") or []
        for fail_reason in fails:
            gate1_failure_counts[fail_reason] += 1
            if is_neg:
                neg_gate1_failures[fail_reason] += 1
            else:
                pos_gate1_failures[fail_reason] += 1

        if is_neg and elite.get("outcome") == "window_probe_failed":
            wp = diag.get("window_probe") or {}
            tested = wp.get("tested_windows") or []
            wasted_window_probes_on_neg += len(tested)
            neg_window_probe_elites.append(int(elite["elite_index"]))

    top11_neg = [
        int(e["elite_index"])
        for e in elites
        if int(e.get("elite_index", 999)) <= 10 and float(e.get("train_icir") or 0.0) < 0.0
    ]

    return {
        "hall_of_fame_size": hall_of_fame_size,
        "recorded_elites_count": len(elites),
        "unrecorded_exact_dedup_survivor_indices": missing_indices,
        "unrecorded_exact_dedup_survivor_count": len(missing_indices),
        "outcomes_recorded": dict(all_outcomes),
        "positive_train_icir_count": len(pos_elites),
        "negative_train_icir_count": len(neg_elites),
        "zero_train_icir_count": len(zero_elites),
        "negative_share_of_recorded": round(len(neg_elites) / len(elites), 4) if elites else 0.0,
        "negative_min_share_of_total_hof": (
            round(len(neg_elites) / hall_of_fame_size, 4) if hall_of_fame_size else 0.0
        ),
        "top11_negative_indices": sorted(top11_neg),
        "negative_outcomes": dict(neg_outcomes),
        "positive_outcomes": dict(pos_outcomes),
        "negative_leaked_to_accepted_count": len(neg_leaked_accepted),
        "auto_flip_sign_false_strictly_enforced": len(neg_leaked_accepted) == 0,
        "negative_elites_still_window_probed_indices": sorted(neg_window_probe_elites),
        "wasted_window_probe_evals_on_negative_elites": wasted_window_probes_on_neg,
        "gate1_failure_counts_all": dict(gate1_failure_counts),
        "gate1_failure_counts_positive": dict(pos_gate1_failures),
        "gate1_failure_counts_negative": dict(neg_gate1_failures),
        "seed_derived_elites_count": seed_derived_count,
        "seed_derived_share": round(seed_derived_count / len(elites), 4) if elites else 0.0,
        "mean_ast_nodes": round(sum(ast_nodes_list) / len(ast_nodes_list), 2) if ast_nodes_list else None,
        "min_ast_nodes": min(ast_nodes_list) if ast_nodes_list else None,
        "max_ast_nodes": max(ast_nodes_list) if ast_nodes_list else None,
        "mean_ast_depth": round(sum(ast_depths_list) / len(ast_depths_list), 2) if ast_depths_list else None,
        "field_group_leak_count": len(leaks),
        "field_group_leak_rate": round(len(leaks) / len(elites), 4) if elites else 0.0,
        "field_group_leaks": leaks,
    }


def sanitize_factor_record(
    item: dict[str, Any],
    field_to_group: dict[str, str],
) -> dict[str, Any]:
    """Convert raw qsuite factor list item into a sanitized record with zero 'eval' key."""
    factor = item["factor"]
    metrics_src = item.get("eval") or item.get("arena4_metrics") or {}
    parsed_groups, used_fields = extract_field_groups_from_toml(
        factor.get("expr_toml") or "",
        field_to_group,
    )
    arena4_metrics = {
        "corr_vol": metrics_src.get("corr_vol"),
        "corr_size": metrics_src.get("corr_size"),
        "corr_liq": metrics_src.get("corr_liq"),
        "ir": metrics_src.get("ir"),
        "fitness": metrics_src.get("fitness"),
        "rank_ic_1d": metrics_src.get("rank_ic_1d"),
        "rank_ic_5d": metrics_src.get("rank_ic_5d"),
        "rank_ic_ann_ir": metrics_src.get("rank_ic_ann_ir"),
        "top5_ann_excess_5d": metrics_src.get("top5_ann_excess_5d"),
        "margin_bps": metrics_src.get("margin_bps"),
        "two_sided_turnover": metrics_src.get("two_sided_turnover"),
        "rank_autocorr_1d": metrics_src.get("rank_autocorr_1d"),
        "steps_count": count_toml_steps(factor.get("expr_toml") or ""),
        "max_single_window": estimate_max_single_window(factor.get("expr_toml") or ""),
    }
    style_flags = classify_style_compliance(arena4_metrics)
    return {
        "id": factor["id"],
        "name": factor["name"],
        "source": factor["source"],
        "status": factor.get("status"),
        "discovery_end_date": factor.get("discovery_end_date"),
        "parent_ids": factor.get("parent_ids") or [],
        "api_field_groups": factor.get("field_groups") or [],
        "parsed_field_groups": parsed_groups,
        "fields_used": used_fields,
        "arena4_metrics": arena4_metrics,
        "style_compliance": style_flags,
    }


def sanitize_elites_summary(
    elites: list[dict[str, Any]],
    field_to_group: dict[str, str],
) -> list[dict[str, Any]]:
    """Return compact, sanitized elite records for snapshot persistence."""
    rows: list[dict[str, Any]] = []
    for elite in sorted(elites, key=lambda x: int(x.get("elite_index", 0))):
        parsed_groups, used_fields = extract_field_groups_from_toml(
            elite.get("expr_toml") or "",
            field_to_group,
        )
        raw_diag = elite.get("diagnostic_json")
        diag = json.loads(raw_diag) if isinstance(raw_diag, str) and raw_diag else (raw_diag or {})
        g1_fails = diag.get("failures") or (diag.get("gate1") or {}).get("failures") or []
        rows.append(
            {
                "elite_index": elite.get("elite_index"),
                "generation_found": elite.get("generation_found"),
                "outcome": elite.get("outcome"),
                "train_icir": elite.get("train_icir"),
                "val_icir": elite.get("val_icir"),
                "rank_autocorr_1d": elite.get("rank_autocorr_1d"),
                "ast_nodes": elite.get("ast_nodes"),
                "ast_depth": elite.get("ast_depth"),
                "parent_factor_ids": elite.get("parent_factor_ids") or [],
                "parsed_field_groups": parsed_groups,
                "fields_used": used_fields,
                "gate1_failures": g1_fails,
                "val_reason": diag.get("reason"),
                "window_probe": diag.get("window_probe"),
                "expr_hash": elite.get("expr_hash"),
                "expr_toml": (elite.get("expr_toml") or "").strip(),
            }
        )
    return rows


def build_wave1_snapshot(
    *,
    capabilities: dict[str, Any],
    arena_info: dict[str, Any],
    accepted_llm_items: list[dict[str, Any]],
    pre_gp_factors: list[dict[str, Any]],
    pre_gp_rejections: list[dict[str, Any]],
    pre_max_factor_id: int,
    post_gp_factors: list[dict[str, Any]],
    post_gp_rejections: list[dict[str, Any]],
    smoke_gp_show: dict[str, Any],
    smoke_task_show: dict[str, Any],
    smoke_task_events: list[dict[str, Any]],
    smoke_task_logs: str,
) -> dict[str, Any]:
    """Assemble the complete sanitized GP Wave 1 audit snapshot with recursive zero-'eval' assertion."""
    field_to_group = {
        fld["name"]: fld["field_group"]
        for fld in capabilities["factor_dsl"]["builtin_fields"]
    }

    sanitized_llm = [sanitize_factor_record(it, field_to_group) for it in accepted_llm_items]
    llm_by_id = {rec["id"]: rec for rec in sanitized_llm}
    warmup_gt_110_count = sum(
        1 for rec in sanitized_llm if (rec["arena4_metrics"]["max_single_window"] or 0) > 110
    )

    gp_pre_filtered = filter_gp_factors(pre_gp_factors)
    gp_post_filtered = filter_gp_factors(post_gp_factors)
    rej_pre_filtered = filter_gp_rejections(pre_gp_rejections)
    rej_post_filtered = filter_gp_rejections(post_gp_rejections)

    sanitized_gp_post = [sanitize_factor_record(it, field_to_group) for it in gp_post_filtered]
    gp_post_style = summarize_style_distribution(
        [rec["arena4_metrics"] for rec in sanitized_gp_post]
    )
    parent_vs_offspring = compare_parent_vs_offspring(llm_by_id, sanitized_gp_post)

    run = smoke_gp_show["run"]
    elites = smoke_gp_show.get("elites") or []
    hof_audit = analyze_hof_sign_crowding(
        elites=elites,
        hall_of_fame_size=int(run.get("hall_of_fame_size") or 0),
        field_to_group=field_to_group,
        leg="leg_a",
    )

    key_events = [
        {
            "event_id": ev.get("event_id"),
            "created_at": ev.get("created_at"),
            "event_kind": ev.get("event_kind"),
            "stage": ev.get("stage"),
            "to_status": ev.get("to_status"),
            "wait_reason": ev.get("wait_reason"),
            "detail_json": ev.get("detail_json"),
        }
        for ev in smoke_task_events
        if ev.get("event_kind") in ("status", "stage", "snapshot_bound")
        or "work_units\":10" in (ev.get("detail_json") or "")
        or "EvalCandidates" in (ev.get("detail_json") or "")
    ][:30]

    log_lines = smoke_task_logs.splitlines()

    snapshot: dict[str, Any] = {
        "schema_version": 1,
        "experiment": "v2-M2 GP Wave 1",
        "arena": {
            "id": arena_info["arena"]["id"],
            "name": arena_info["arena"]["name"],
            "start_date": arena_info["arena"]["start_date"],
            "end_date": arena_info["arena"]["end_date"],
            "neutralize": arena_info["arena"]["neutralize"],
            "fee_bps": arena_info["arena"]["fee_bps"],
            "universe": arena_info["arena"]["universe"],
            "benchmark": arena_info["arena"]["benchmark"],
            "max_two_sided_turnover": arena_info["arena"]["max_two_sided_turnover"],
            "min_rank_autocorr_1d": arena_info["arena"]["min_rank_autocorr_1d"],
        },
        "environment": {
            "server_version": capabilities.get("server_version"),
            "build_id": capabilities.get("build_id"),
            "protocol_version": capabilities.get("protocol_version"),
            "latest_trade_date": capabilities.get("data_store", {}).get("latest_trade_date"),
            "auth_role": capabilities.get("auth", {}).get("role"),
        },
        "preflight_baseline": {
            "accepted_llm_count": len(sanitized_llm),
            "accepted_llm_single_window_gt_110d_count": warmup_gt_110_count,
            "gp_factors_before": len(gp_pre_filtered),
            "gp_rejections_before": len(rej_pre_filtered),
            "max_factor_id_before": pre_max_factor_id,
            "verified_seed_pools": {
                "leg_a": [llm_by_id[fid] for fid in DEFAULT_LEG_A_SEEDS if fid in llm_by_id],
                "leg_b": [llm_by_id[fid] for fid in DEFAULT_LEG_B_SEEDS if fid in llm_by_id],
                "leg_c": [llm_by_id[fid] for fid in DEFAULT_LEG_C_SEEDS if fid in llm_by_id],
                "excluded_candidates": EXCLUDED_CANDIDATE_SEEDS,
            },
        },
        "stage1_smoke": {
            "attempt1_canonical_enum_422": STAGE1_422_ENUM_MISMATCH,
            "attempt2_legacy_enum_run": {
                "run_id": run["task_id"],
                "task_id": run["task_id"],
                "name": run["name"],
                "status": run["status"],
                "stage": run["stage"],
                "error_message": run["error_message"],
                "zero_worker_disconnected": (run.get("error_message") or "") != "worker disconnected",
                "created_at": run["created_at"],
                "started_at": run["started_at"],
                "finished_at": run["finished_at"],
                "core_secs": run["core_secs"],
                "generations_completed": run["generations_completed"],
                "generations_total": run["generations_total"],
                "population_size": run["population_size"],
                "total_evaluated": run["total_evaluated"],
                "total_dedup_skipped": run["total_dedup_skipped"],
                "hall_of_fame_size": run["hall_of_fame_size"],
                "total_accepted": run["total_accepted"],
                "best_train_icir": run["best_train_icir"],
                "best_val_icir": run["best_val_icir"],
                "config": json.loads(run["config_json"]),
                "generations": smoke_gp_show.get("generations") or [],
                "biz_counters": smoke_task_show.get("biz_counters"),
                "stage_durations": smoke_task_show.get("stage_durations"),
                "key_events": key_events,
                "log_line_count": len(log_lines),
                "log_tail": log_lines[-20:],
                "hof_sign_and_isolation_audit": hof_audit,
                "recorded_elites": sanitize_elites_summary(elites, field_to_group),
            },
            "gp_schema_sign_filter_audit": GP_SCHEMA_SIGN_FILTER_AUDIT,
        },
        "stage2_three_leg_wave": {
            "status": "aborted_by_stage1_hard_circuit_breaker",
            "reason": (
                "Stage 1 smoke (task 3363) failed in gp_finalizing -> ExactDedup with "
                "'factor warmup of 200 days exceeds context maximum of 110 days'. "
                "Because 66/128 Arena 4 accepted LLM factors have rolling windows > 110 days, "
                "any GP run producing >= 1 Gate-1 survivor deterministically crashes at ExactDedup."
            ),
            "runs": [],
        },
        "postrun_gp_delta": {
            "gp_factors_after": len(gp_post_filtered),
            "gp_factors_delta": len(gp_post_filtered) - len(gp_pre_filtered),
            "gp_rejections_after": len(rej_post_filtered),
            "gp_rejections_delta": len(rej_post_filtered) - len(rej_pre_filtered),
            "gp_rejection_reasons": dict(Counter(r.get("reason") for r in rej_post_filtered)),
            "gp_accepted_style_summary": gp_post_style,
            "parent_vs_offspring_comparisons": parent_vs_offspring,
            "study24_tier1_gp_candidates": [],
        },
        "hypothesis_gp1_verdict": {
            "status": "BLOCKED_BY_P1_EXACT_DEDUP_WARMUP",
            "worker_disconnected_recurred": False,
            "canonical_field_groups_supported": False,
            "physical_field_group_zero_leak_verified_stage1": hof_audit["field_group_leak_count"] == 0,
            "auto_flip_sign_false_strictly_enforced_stage1": hof_audit["auto_flip_sign_false_strictly_enforced"],
            "style_compliance_empirical_verdict": "UNOBSERVABLE_PENDING_P1_FIX",
        },
        "platform_friction_items": [
            {
                "id": "FRIC-GP-1",
                "severity": "P1-BLOCKER",
                "title": "ExactDedup crashes entire GP run on warmup > 110d context cap",
                "detail": (
                    "ExactDedup failed task 3363 with 'factor warmup of 200 days exceeds context "
                    "maximum of 110 days' after 4/40 elites passed EvalCandidates + CurateScreen, "
                    "discarding all survivors and 866.4 core-secs."
                ),
            },
            {
                "id": "FRIC-GP-2",
                "severity": "P2-SCHEMA",
                "title": "GP space.field_groups rejects canonical capabilities.factor_dsl enum names",
                "detail": (
                    "Server 34767852d2f4 returns HTTP 422 on 'fundamental', requiring legacy enum "
                    "names (financial_report, daily_basic, price_volume, events, money_flow, "
                    "margin_trading, intraday, ownership)."
                ),
            },
            {
                "id": "FRIC-GP-3",
                "severity": "P2-EFFICIENCY",
                "title": "GP evolution ranks Hall of Fame by |train_icir| even when auto_flip_sign=false",
                "detail": (
                    "No fitness/HoF positive-only config switch exists; 14/36 (38.9%) recorded HoF "
                    "elites (including #0 overall -7.234) were negative-ICIR, crowding out positive elites."
                ),
            },
            {
                "id": "FRIC-GP-4",
                "severity": "P2-EFFICIENCY",
                "title": "gp_finalizing still runs window_probe on negative elites that already failed Gate 1",
                "detail": (
                    "6 negative elites (indices 7, 8, 10, 14, 19, 23) failed Gate 1 on sign yet still "
                    "triggered 18 wasted neighbor-window EvalCandidates runs."
                ),
            },
            {
                "id": "FRIC-GP-5",
                "severity": "P3-OBSERVABILITY",
                "title": "mining-arena rejections (origin=gp) summary_json omits style & return metrics",
                "detail": (
                    "GP rejection summary_json only stores gate1/window_probe pass flags, omitting "
                    "corr_vol/corr_size/corr_liq/ir/margin_bps/two_sided_turnover needed for GP-1 diagnostics."
                ),
            },
            {
                "id": "FRIC-GP-6",
                "severity": "P3-SCHEDULING",
                "title": "EvalGpBatch screening retry escalated work_units 1->10 causing 6.5m memory/worker ping-pong",
                "detail": (
                    "During gp_screening chunk_start=19, a 300s failure triggered retry with work_units=10 "
                    "and estimated_memory_mb=0, oscillating wait=memory/wait=worker for ~6.5m before recovering."
                ),
            },
        ],
    }

    assert_no_eval_key(snapshot)
    return snapshot


def _run_qsuite_json(args: list[str]) -> Any:
    proc = subprocess.run(
        ["qsuite", *args, "--json"],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(proc.stdout)


def _load_capabilities_file(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    if "---CAPABILITIES---\n" in raw:
        raw = raw.split("---CAPABILITIES---\n", 1)[1]
    return json.loads(raw)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Audit v2-M2 GP Wave 1 on Arena 4 and emit a sanitized zero-'eval' JSON snapshot."
    )
    parser.add_argument("--scratch-dir", type=Path, help="Read collected JSON bundles from scratch dir")
    parser.add_argument("--capabilities-file", type=Path, help="Path to saved capabilities JSON")
    parser.add_argument("--run-id", type=int, default=3363, help="Stage 1 GP run/task ID")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("docs/experiments/data/v2_m2_gp_wave1_snapshot.json"),
        help="Output JSON snapshot path",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.scratch_dir:
        s = args.scratch_dir
        capabilities = (
            _load_capabilities_file(args.capabilities_file)
            if args.capabilities_file
            else _run_qsuite_json(["capabilities"])
        )
        arena_info = json.loads((s / "a4_arena_post.json").read_text(encoding="utf-8"))
        accepted_llm_items = json.loads(
            (s / "a4_accepted_llm.json").read_text(encoding="utf-8")
        )["items"]
        pre_gp_factors = json.loads(
            (s / "a4_gp_baseline.json").read_text(encoding="utf-8")
        )["items"]
        pre_gp_rejections = json.loads(
            (s / "a4_gp_rej_baseline.json").read_text(encoding="utf-8")
        )["items"]
        pre_max_factor_id = int(
            json.loads((s / "a4_max_id.json").read_text(encoding="utf-8"))["items"][0]["factor"]["id"]
        )
        post_gp_factors = json.loads((s / "a4_gp_post.json").read_text(encoding="utf-8"))["items"]
        post_gp_rejections = json.loads(
            (s / "a4_gp_rej_post.json").read_text(encoding="utf-8")
        )["items"]
        smoke_gp_show = json.loads(
            (s / f"gp_{args.run_id}_final_show.json").read_text(encoding="utf-8")
        )
        smoke_task_show = json.loads(
            (s / f"task_{args.run_id}_final_show.json").read_text(encoding="utf-8")
        )
        raw_events = json.loads(
            (s / f"task_{args.run_id}_final_events.json").read_text(encoding="utf-8")
        )
        smoke_task_events = raw_events.get("items", raw_events) if isinstance(raw_events, dict) else raw_events
        smoke_task_logs = json.loads(
            (s / f"task_{args.run_id}_final_logs.json").read_text(encoding="utf-8")
        )["content"]
    else:
        capabilities = _run_qsuite_json(["capabilities"])
        arena_info = _run_qsuite_json(["mining-arena", "show", str(ARENA_ID)])
        accepted_llm_items = _run_qsuite_json(
            [
                "factor",
                "list",
                "--arena",
                str(ARENA_ID),
                "--status",
                "accepted",
                "--source",
                "llm",
                "--max-discovery-end-date",
                MAX_DISCOVERY_END_DATE,
                "--limit",
                "200",
            ]
        )["items"]
        pre_gp_factors = []
        pre_gp_rejections = []
        pre_max_factor_id = 69661
        post_gp_factors = _run_qsuite_json(
            ["factor", "list", "--arena", str(ARENA_ID), "--source", "gp", "--limit", "200"]
        )["items"]
        post_gp_rejections = _run_qsuite_json(
            ["mining-arena", "rejections", str(ARENA_ID), "--origin", "gp", "--limit", "200"]
        )["items"]
        smoke_gp_show = _run_qsuite_json(["gp", "show", "--arena", str(ARENA_ID), str(args.run_id)])
        smoke_task_show = _run_qsuite_json(["tasks", "show", str(args.run_id)])
        raw_events = _run_qsuite_json(["tasks", "events", str(args.run_id), "--limit", "200"])
        smoke_task_events = raw_events.get("items", raw_events) if isinstance(raw_events, dict) else raw_events
        smoke_task_logs = _run_qsuite_json(["tasks", "logs", str(args.run_id)])["content"]

    snapshot = build_wave1_snapshot(
        capabilities=capabilities,
        arena_info=arena_info,
        accepted_llm_items=accepted_llm_items,
        pre_gp_factors=pre_gp_factors,
        pre_gp_rejections=pre_gp_rejections,
        pre_max_factor_id=pre_max_factor_id,
        post_gp_factors=post_gp_factors,
        post_gp_rejections=post_gp_rejections,
        smoke_gp_show=smoke_gp_show,
        smoke_task_show=smoke_task_show,
        smoke_task_events=smoke_task_events,
        smoke_task_logs=smoke_task_logs,
    )
    assert_no_eval_key(snapshot)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote sanitized snapshot (zero 'eval' keys verified) to {args.out}")


if __name__ == "__main__":
    main()
