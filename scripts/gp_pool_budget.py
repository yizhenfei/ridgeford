"""Reconstruct GP P1 input configs and audit the matched CSI 1000 arena runs (read-only)."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from statistics import median

from analyze_v2_h35a_csi1000_dualpool_cm3 import assert_no_forbidden_keys_or_oos
from gp_pool_admission import ARENA, read, summarize
from v2_m2_intake_pipeline import fetch_study_json, validate_study_guard_payload

PLAN = Path(__file__).resolve().parents[1] / "configs/gp/gp_pool_p1_budget.json"


def run_config(plan: dict, arm: dict, index: int) -> dict:
    pop, generations = arm["population_size"], arm["generations"]
    if (
        pop * generations * arm["runs"] != plan["budget_per_arm"]
        or not 0 <= index < arm["runs"]
    ):
        raise ValueError("P1 budget or round mismatch")
    cfg = deepcopy(plan["common_config"])
    cfg["name"] = f"gp_pool_p1_{pop}x{generations}_r{index + 1}"
    cfg["evolution"].update(
        population_size=pop, generations=generations, rng_seed=plan["rng_seeds"][index]
    )
    return cfg


def read_arena(plan: dict, arm: dict) -> tuple[dict, list[int], list[dict], str]:
    aid, task_id = arm["arena_id"], arm["import_task_id"]
    arena = read("mining-arena", "show", aid)["arena"]
    if arena["id"] != aid or any(
        arena[k] != v for k, v in (plan["arena"] | ARENA).items()
    ):
        raise ValueError(f"Arena {aid} settings changed")
    snapshot = read("mining-arena", "import-show", aid, task_id, "--items-limit", 100)
    run, items = snapshot["run"], snapshot["items"]
    options = plan["import_options"] | {"factor_ids": plan["source_ids"]}
    if (
        run["status"] != "completed"
        or run["arena_id"] != aid
        or run["task_id"] != task_id
        or run["ic_horizon"] != arena["ic_horizon"]
        or run["options"] != options
        or snapshot["items_total"] != len(items)
        or sorted(row["factor_id"] for row in items) != plan["source_ids"]
        or any(row["run_id"] != run["run_id"] for row in items)
    ):
        raise ValueError(f"Arena {aid} import mismatch")
    baseline = sorted(row["factor_id"] for row in items if row["outcome"] == "accepted")
    conflicts = []
    for row in items:
        if row["outcome"] == "accepted":
            continue
        if (
            row["outcome"] != "too_correlated"
            or row["conflict_factor_id"] not in baseline
        ):
            raise ValueError(f"Arena {aid} unexpected rejection during import")
        conflicts.append(
            {
                "factor_id": row["factor_id"],
                "conflict_id": row["conflict_factor_id"],
                "abs_corr": round(row["max_abs_corr"], 8),
            }
        )
    return (
        arena,
        baseline,
        sorted(conflicts, key=lambda x: x["factor_id"]),
        run["finished_at"],
    )


def elite_stats(elites: list[dict], fields: set[str]) -> dict:
    """Each field and ancestor receives at most one hit per finalist."""
    field_hits, parent_hits = Counter(), Counter()
    accepted_fields = {}
    rejected_turnover = []
    for e in elites:
        used = fields.intersection(re.findall(r"\b[a-zA-Z_]\w*\b", e["expr_toml"]))
        field_hits.update(used)
        parent_hits.update(str(i) for i in set(e["parent_factor_ids"]))
        if e["outcome"] == "accepted":
            accepted_fields[str(e["factor_id"])] = sorted(used)
        if e["outcome"] in {"gate1_failed", "window_probe_failed"}:
            turnover = json.loads(e["diagnostic_json"]).get("two_sided_turnover")
            if turnover is not None:
                rejected_turnover.append(turnover)
    return {
        "elite_count": len(elites),
        "field_hits": dict(field_hits),
        "accepted_fields": accepted_fields,
        "parent_hits": dict(parent_hits),
        "failed_turnover_count": len(rejected_turnover),
        "failed_turnover_median": round(median(rejected_turnover), 6)
        if rejected_turnover
        else None,
        "accepted_generations": {
            str(e["factor_id"]): e["generation_found"]
            for e in elites
            if e["outcome"] == "accepted"
        },
    }


def accepted_metrics(arena: dict, member: dict) -> dict:
    report = member["eval"]
    if (
        any(arena[k] != report[k] for k in (*ARENA, "universe", "benchmark"))
        or report["rank_ic_mean"] < arena["min_rank_ic"]
        or report["rank_ic_ann_ir"] < arena["min_rank_ic_ann_ir"]
        or report["rank_autocorr_1d"] < arena["min_rank_autocorr_1d"]
        or report["two_sided_turnover"] > arena["max_two_sided_turnover"]
        or report["margin_bps"] < arena["min_margin_bps"]
    ):
        raise ValueError(f"Factor {member['factor_id']} outside arena criteria")
    return {
        k: round(report[k], 8)
        for k in (
            "rank_ic_mean",
            "rank_ic_ann_ir",
            "rank_autocorr_1d",
            "two_sided_turnover",
            "margin_bps",
        )
    }


def audit_run(
    arena: dict, detail: dict, cfg: dict, members: list[dict], fields: set[str]
) -> dict:
    run, gens = detail["run"], detail["generations"]
    task_id = run["task_id"]
    evo = cfg["evolution"]
    if json.loads(run["config_json"]) != cfg or run["rng_seed"] != evo["rng_seed"]:
        raise ValueError(f"GP {task_id} configuration mismatch")
    if (
        [g["generation"] for g in gens] != list(range(evo["generations"]))
        or any(
            g["run_id"] != task_id or g["evaluated_count"] != evo["population_size"]
            for g in gens
        )
        or sum(g["evaluated_count"] for g in gens) != run["total_evaluated"]
        or sum(g["dedup_skipped_count"] for g in gens) != run["total_dedup_skipped"]
    ):
        raise ValueError(f"GP {task_id} generation mismatch")
    audit = summarize(arena, detail, members)
    keys = (
        "run_id",
        "total_evaluated",
        "total_accepted",
        "core_secs",
        "accepted_ids",
        "elite_outcomes",
        "gate1_failure_hits",
        "gate2_dup",
        "cap_reached",
    )
    return {
        **{k: audit[k] for k in keys},
        "seed": run["rng_seed"],
        "total_skipped": run["total_dedup_skipped"],
        "viable": sum(g["viable_count"] for g in gens),
        "last_generation_best_fitness": round(gens[-1]["best_fitness"], 6),
        "accepted_metrics": {
            str(m["factor_id"]): accepted_metrics(arena, m) for m in members
        },
        **elite_stats(detail["elites"], fields),
    }


def aggregate(runs: list[dict], source_ids: list[int]) -> dict:
    """Count the union relative to the original inventory, retaining zero-yield rounds."""
    seen = set(source_ids)
    new = []
    for run in runs:
        ids = set(run["accepted_ids"])
        new.append(sorted(ids - seen))
        seen.update(ids)
    evaluated = sum(r["total_evaluated"] for r in runs)
    hours = sum(r["core_secs"] for r in runs) / 3600
    ids = sorted(seen - set(source_ids))
    outcomes = Counter()
    for r in runs:
        outcomes.update(r["elite_outcomes"])
    return {
        "new_ids_by_round": new,
        "new_ids": ids,
        "new_count": len(ids),
        "total_evaluated": evaluated,
        "core_hours": round(hours, 6),
        "per_1000": round(1000 * len(ids) / evaluated, 6) if evaluated else None,
        "per_core_hour": round(len(ids) / hours, 6) if hours else None,
        "elite_outcomes": dict(outcomes),
    }


def compare_depth(short: dict, long: dict) -> dict:
    """Compare paired runs on reported metrics, omitting task IDs and elapsed time."""

    def metrics(g):
        return {
            k: v
            for k, v in g.items()
            if k not in {"run_id", "created_at", "elapsed_ms"}
        }

    prefix = 0
    for a, b in zip(short["generations"], long["generations"]):
        if metrics(a) != metrics(b):
            break
        prefix += 1
    hashes = {e["expr_hash"] for e in short["elites"]}
    return {
        "seed": short["run"]["rng_seed"],
        "matching_prefix_generations": prefix,
        "shared_elite_expressions": len(
            hashes.intersection(e["expr_hash"] for e in long["elites"])
        ),
    }


def collect(plan: dict) -> dict:
    fields = {f["name"] for f in read("capabilities")["factor_dsl"]["builtin_fields"]}
    guards = []
    for sid in (24, 26, 27):
        payload = fetch_study_json(sid)
        st = payload["study"]
        if (
            st["ignore_discovery_watermark"]
            or st["holdout_policy"] != "rolling_continuation"
            or st["segments"][0]["end_date"] != ARENA["end_date"]
        ):
            raise ValueError(f"Study {sid} watermark or period mismatch")
        guards.append(validate_study_guard_payload(payload, sid))
    arms, details = {}, {}
    start = None
    for arm in plan["arms"]:
        aid = arm["arena_id"]
        arena, baseline, conflicts, previous = read_arena(plan, arm)
        if start is None:
            start = baseline, conflicts
        elif start != (baseline, conflicts):
            raise ValueError(f"Arena {aid} has a different starting set")
        jobs = read("gp", "list", "--arena", aid)
        if (
            sorted(j["task_id"] for j in jobs) != arm["task_ids"]
            or len(jobs) != arm["runs"]
        ):
            raise ValueError(f"Arena {aid} unexpected GP runs")
        page = read(
            "mining-arena", "factors", aid, "--status", "accepted", "--limit", 100
        )
        rows = page["items"]
        if (
            len(rows) != page["total"]
            or sorted(m["factor_id"] for m in rows if m["origin"] == "import")
            != baseline
            or any(
                m["source"] == "manual"
                or not m["discovery_end_date"]
                or m["discovery_end_date"] > arena["end_date"]
                for m in rows
            )
        ):
            raise ValueError(f"Arena {aid} unexpected inventory")
        key = f"{arm['population_size']}x{arm['generations']}"
        runs = []
        for index, task_id in enumerate(arm["task_ids"]):
            cfg = run_config(plan, arm, index)
            detail = read("gp", "show", task_id, "--arena", aid)
            run = detail["run"]
            if (
                run["task_id"] != task_id
                or run["status"] != "completed"
                or datetime.fromisoformat(run["started_at"])
                < datetime.fromisoformat(previous)
            ):
                raise ValueError(f"GP {task_id} status or sequence mismatch")
            previous = run["finished_at"]
            members = [m for m in rows if m["job_id"] == task_id]
            runs.append(audit_run(arena, detail, cfg, members, fields))
            details[key, run["rng_seed"]] = detail
        summary = aggregate(runs, plan["source_ids"])
        expected = baseline + [i for r in runs for i in r["accepted_ids"]]
        if sorted(m["factor_id"] for m in rows) != sorted(expected):
            raise ValueError(f"Arena {aid} final inventory mismatch")
        if summary["total_evaluated"] != plan["budget_per_arm"]:
            raise ValueError(f"Arena {aid} evaluation budget mismatch")
        arms[key] = {"arena_id": aid, "runs": runs, **summary}
    combined = sorted({i for arm in arms.values() for i in arm["new_ids"]})
    paired = [
        compare_depth(details["200x30", seed], details["200x50", seed])
        for seed in plan["rng_seeds"]
        if ("200x50", seed) in details
    ]
    return {
        "studies": guards,
        "imported_ids": start[0],
        "import_conflicts": start[1],
        "arms": arms,
        "depth_pairs": paired,
        "union_ids": combined,
        "union_count": len(combined),
    }


def write_json(path: Path, value: dict) -> None:
    assert_no_forbidden_keys_or_oos(value)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2)
        + "\n",
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    output = parser.add_mutually_exclusive_group(required=True)
    output.add_argument(
        "--config-dir", type=Path, help="render the 11 GP configs locally"
    )
    output.add_argument(
        "--out", type=Path, help="audit all completed runs and save JSON"
    )
    args = parser.parse_args()
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    if args.config_dir:
        for arm in plan["arms"]:
            for i in range(arm["runs"]):
                cfg = run_config(plan, arm, i)
                write_json(args.config_dir / f"{cfg['name']}.json", cfg)
    else:
        write_json(args.out, collect(plan))


if __name__ == "__main__":
    main()
