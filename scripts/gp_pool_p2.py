"""Read-only comparison of the P2 training-fingerprint rerun with P1 Arena 9."""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from gp_pool_admission import ARENA, read
from gp_pool_budget import (
    PLAN,
    aggregate,
    audit_run,
    compare_depth,
    read_arena,
    run_config,
    write_json,
)
from v2_m2_intake_pipeline import validate_study_guard_payload

P1_DATA = PLAN.parents[2] / "docs/experiments/data/gp_pool_p1_budget.json"
REFERENCE = "400x25"
ARENA_ID = 11
IMPORT_TASK = 7528
TASK_IDS = (7529, 7530, 7531)
# Recorded when submitting the three jobs. A later audit may run on a newer server.
BUILD = "3f0e5d125bf7-linux-x86_64"


def manifest(task_id: int) -> str:
    """Compare snapshot bindings in memory without exporting the event payload."""
    args = ["tasks", "events", task_id, "--limit", 100]
    page = read(*args)
    while True:
        for event in page["items"]:
            if event["event_kind"] == "snapshot_bound":
                value = json.loads(event["detail_json"])["manifest_id"]
                if value:
                    return value
        cursor = page["next_before_event_id"]
        if not cursor:
            raise ValueError(f"Task {task_id} has no snapshot binding")
        page = read(*args, "--before-event-id", cursor)


def check_counters(counters: dict, pool: int, run: dict) -> None:
    ev, final = counters["evolution"], counters["final_review"]
    if any(n < 0 for n in (*ev.values(), *final.values())):
        raise ValueError("Negative correlation count")
    if not (
        pool == ev["total"] == ev["available"] == ev["cache_hits"] + ev["backfilled"]
        and ev["failed"] == 0
        and ev["backfilled"]
        == ev["missing"] + ev["unreadable"] + ev["dimension_mismatch"]
    ):
        raise ValueError("Inconsistent training fingerprint inventory")
    # Comparisons precede the signed IC filter. Only scored candidates can be penalized.
    if (
        not 0
        <= ev["penalized"]
        <= run["viable"]
        <= ev["compared"]
        <= run["total_evaluated"]
    ):
        raise ValueError("Inconsistent evolution counters")
    outcomes = run["elite_outcomes"]
    dup = outcomes.get("gate2_dup", 0)
    # Quotas apply after screening. Failures can occur before or during dedup.
    minimum = dup + run["total_accepted"] + outcomes.get("quota_exceeded", 0)
    maximum = minimum + outcomes.get("eval_failed", 0) + outcomes.get("hash_dup", 0)
    # A candidate can go straight to exact comparison without coarse screening.
    if not (
        final["total"] in (0, pool)
        and (
            final["total"] == pool
            or not (minimum or final["screened"] or final["exact"])
        )
        and dup <= final["exact"] <= maximum <= run["elite_count"]
        and final["screened"] <= maximum
    ):
        raise ValueError("Inconsistent final review counters")


def check_reference(detail: dict, archived: dict, generations: int) -> None:
    """Do not interpret incomplete historical GP results as a change in search."""
    run, elites = detail["run"], detail["elites"]
    if (
        run["status"] != "completed"
        or run["task_id"] != archived["run_id"]
        or run["rng_seed"] != archived["seed"]
        or run["total_evaluated"] != archived["total_evaluated"]
        or [g["generation"] for g in detail["generations"]] != list(range(generations))
        or len(elites) != archived["elite_count"]
        or sorted(e["factor_id"] for e in elites if e["outcome"] == "accepted")
        != archived["accepted_ids"]
    ):
        raise ValueError("P1 task differs from archived run")


def pair_stats(old: dict, new: dict) -> dict:
    """The same seeds can diverge after the first score or a change in arena history."""
    if old["run"]["rng_seed"] != new["run"]["rng_seed"]:
        raise ValueError("Unpaired GP seeds")
    a, b = old["generations"][0], new["generations"][0]
    keys = (
        "evaluated_count",
        "viable_count",
        "dedup_skipped_count",
        "unique_skeletons",
        "best_train_icir",
        "median_train_icir",
        "mean_ast_depth",
        "mean_ast_nodes",
    )
    metrics = compare_depth(old, new)
    return {
        "p1_task": old["run"]["task_id"],
        "initial_metrics_differ": [k for k in keys if a[k] != b[k]],
        "initial_best_fitness": [a["best_fitness"], b["best_fitness"]],
        "matching_prefix_generations": metrics["matching_prefix_generations"],
        "shared_elite_expressions": metrics["shared_elite_expressions"],
    }


def check_studies() -> None:
    """Enforce the separate repository submission check without exporting dates."""
    failed = []
    for sid in (24, 26, 27):
        payload = read("--study", sid, "study", "show")
        st = payload["study"]
        if (
            st["ignore_discovery_watermark"]
            or st["holdout_policy"] != "rolling_continuation"
            or st["segments"][0]["end_date"] != ARENA["end_date"]
        ):
            failed.append(sid)
            continue
        try:
            validate_study_guard_payload(payload, sid)
        except AssertionError:
            failed.append(sid)
    if failed:
        raise ValueError(f"Study guard failed for {failed}. Do not commit.")


def arena_task(tid: int) -> dict:
    task = read("tasks", "show", tid)
    if (
        task["task_id"] != tid
        or task["status"] != "completed"
        or task["study_id"] is not None
        or task["scope_kind"] != "mining_arena"
        or task["scope_id"] != ARENA_ID
        or task["mining_arena_id"] != ARENA_ID
    ):
        raise ValueError(f"Unexpected task scope or status for {tid}")
    return task


def collect() -> dict:
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    history = json.loads(P1_DATA.read_text(encoding="utf-8"))
    ref = next(a for a in plan["arms"] if a["arena_id"] == 9)
    p1 = history["arms"][REFERENCE]
    caps = read("capabilities")
    fields = {f["name"] for f in caps["factor_dsl"]["builtin_fields"]}
    imported = arena_task(IMPORT_TASK)
    arena, initial, conflicts, previous = read_arena(
        plan, {"arena_id": ARENA_ID, "import_task_id": IMPORT_TASK}
    )
    if (
        initial != history["imported_ids"]
        or conflicts != history["import_conflicts"]
        or any(arena.get(k) is not None for k in caps["gp_mining"]["style_gate_fields"])
    ):
        raise ValueError("P2 initial inventory or style gates differ from P1")
    jobs = sorted(j["task_id"] for j in read("gp", "list", "--arena", ARENA_ID))
    if tuple(jobs) != TASK_IDS or len(jobs) != ref["runs"]:
        raise ValueError("Unexpected GP tasks in the P2 arena")
    snapshot = manifest(ref["import_task_id"])
    if manifest(IMPORT_TASK) != snapshot:
        raise ValueError("P2 import snapshot differs from P1")
    page = read(
        "mining-arena", "factors", ARENA_ID, "--status", "accepted", "--limit", 100
    )
    rows = page["items"]
    if (
        len(rows) != page["total"]
        or sorted(m["factor_id"] for m in rows if m["origin"] == "import") != initial
        or any(
            m["source"] == "manual"
            or not m["discovery_end_date"]
            or m["discovery_end_date"] > arena["end_date"]
            for m in rows
        )
    ):
        raise ValueError("Unexpected P2 membership")
    runs = []
    pool = list(initial)
    for i, tid in enumerate(jobs):
        pid = ref["task_ids"][i]
        old = read("gp", "show", pid, "--arena", ref["arena_id"])
        check_reference(old, p1["runs"][i], ref["generations"])
        new = read("gp", "show", tid, "--arena", ARENA_ID)
        cfg = run_config(plan, ref, i)
        if (
            old["run"]["task_id"] != pid
            or json.loads(old["run"]["config_json"]) != cfg
            or manifest(pid) != snapshot
            or manifest(tid) != snapshot
        ):
            raise ValueError(f"Configuration or snapshot mismatch for {pid} and {tid}")
        cfg["name"] = cfg["name"].replace("_p1_", "_p2_")
        run = new["run"]
        if (
            run["task_id"] != tid
            or run["status"] != "completed"
            or datetime.fromisoformat(run["started_at"])
            < datetime.fromisoformat(previous)
        ):
            raise ValueError("Unexpected P2 task order")
        members = [m for m in rows if m["job_id"] == tid]
        audit = audit_run(arena, new, cfg, members, fields)
        counters = arena_task(tid)["biz_counters"]
        stats = counters["gp_correlation"]
        check_counters(stats, len(pool), audit)
        runs.append(
            {
                **audit,
                "gp_correlation": stats,
                "pair": pair_stats(old, new),
                "compute_core_secs": {
                    key: round(row["compute_core_secs"], 3)
                    for key, row in counters["compute"].items()
                },
            }
        )
        pool.extend(audit["accepted_ids"])
        previous = run["finished_at"]
    summary = aggregate(runs, plan["source_ids"])
    if (
        sorted(pool) != sorted(m["factor_id"] for m in rows)
        or summary["total_evaluated"] != p1["total_evaluated"]
        or p1["total_evaluated"] != plan["budget_per_arm"]
    ):
        raise ValueError("Final inventory or evaluation budget mismatch")
    return {
        "arena_id": ARENA_ID,
        "import_task_id": IMPORT_TASK,
        "build_id": BUILD,
        "scope_kind": imported["scope_kind"],
        "study_id": imported["study_id"],
        "end_date": arena["end_date"],
        "p1_arena_id": ref["arena_id"],
        "same_manifest": True,
        "initial_count": len(initial),
        "runs": runs,
        **summary,
        "shared_with_p1_reference": sorted(
            set(summary["new_ids"]) & set(p1["new_ids"])
        ),
        "not_in_any_p1_arm": sorted(
            set(summary["new_ids"]) - set(history["union_ids"])
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="arena-only snapshot")
    write_json(parser.parse_args().out, collect())
    try:
        check_studies()
    except ValueError as exc:
        parser.exit(2, f"Arena audit complete. {exc}\n")


if __name__ == "__main__":
    main()
