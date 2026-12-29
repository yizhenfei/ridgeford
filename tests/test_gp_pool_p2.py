"""Offline reconciliation of P2 training comparisons, paired runs and admissions."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import gp_pool_budget as p1
import gp_pool_p2 as p2


def test_incomplete_inventory_and_invalid_comparisons():
    ev = {
        "total": 31,
        "available": 31,
        "cache_hits": 29,
        "missing": 2,
        "backfilled": 2,
        "failed": 0,
        "unreadable": 0,
        "dimension_mismatch": 0,
        "query_failures": 0,
        "compared": 165,
        "penalized": 13,
    }
    final = {"total": 31, "screened": 3, "exact": 2}
    counters = {"evolution": ev, "final_review": final}
    run = {
        "viable": 73,
        "total_evaluated": 400,
        "elite_count": 60,
        "elite_outcomes": {"gate2_dup": 1},
        "total_accepted": 2,
    }
    p2.check_counters(counters, 31, run)
    p2.check_counters({**counters, "final_review": {**final, "screened": 1}}, 31, run)
    p2.check_counters(
        {**counters, "final_review": {**final, "screened": 4}},
        31,
        {**run, "elite_outcomes": {"gate2_dup": 1, "quota_exceeded": 1}},
    )
    for k, v in (
        ("available", 30),
        ("backfilled", 1),
        ("failed", 1),
        ("missing", 0),
        ("cache_hits", 28),
        ("compared", 72),
        ("compared", 401),
        ("penalized", 74),
        ("penalized", -1),
    ):
        with pytest.raises(ValueError):
            p2.check_counters({**counters, "evolution": {**ev, k: v}}, 31, run)
    for k, v in (("total", 32), ("screened", 4), ("exact", 0)):
        with pytest.raises(ValueError, match="final review"):
            p2.check_counters({**counters, "final_review": {**final, k: v}}, 31, run)
    p2.check_counters(
        {**counters, "final_review": dict.fromkeys(final, 0)},
        31,
        {**run, "total_accepted": 0, "elite_outcomes": {"gate1_failed": 60}},
    )


def test_manifest_traverses_pages_and_rejects_missing_binding(monkeypatch):
    event = {"event_kind": "snapshot_bound", "detail_json": '{"manifest_id": "abc"}'}
    items = [event]

    def read(*args):
        assert args[:5] == ("tasks", "events", 12, "--limit", 100)
        if len(args) == 5:
            return {"items": [{"event_kind": "stage"}], "next_before_event_id": 51}
        assert args[5:] == ("--before-event-id", 51)
        return {"items": items, "next_before_event_id": None}

    monkeypatch.setattr(p2, "read", read)
    assert p2.manifest(12) == "abc"
    items.clear()
    with pytest.raises(ValueError, match="snapshot binding"):
        p2.manifest(12)


def test_mismatched_seeds_cannot_be_paired():
    with pytest.raises(ValueError, match="seed"):
        p2.pair_stats({"run": {"rng_seed": 1}}, {"run": {"rng_seed": 2}})


def test_study_linked_jobs_are_not_independent_arena_tasks(monkeypatch):
    task = {
        "status": "completed",
        "task_id": 1,
        "scope_kind": "mining_arena",
        "scope_id": 11,
        "study_id": None,
        "mining_arena_id": 11,
    }
    monkeypatch.setattr(p2, "read", lambda *args: task)
    assert p2.arena_task(1) == task
    task["study_id"] = 24
    with pytest.raises(ValueError, match="task scope"):
        p2.arena_task(1)


def test_study_transition_blocks_submission_even_after_arena_audit(
    monkeypatch, tmp_path
):
    def study(_, sid, *args):
        return {
            "study": {
                "id": sid,
                "current_segment_seq": 2 if sid == 24 else 1,
                "ignore_discovery_watermark": False,
                "holdout_policy": "rolling_continuation",
                "segments": [
                    {"seq": 1, "end_date": "2024-12-31"},
                    {"seq": 2, "unlocked_at": None},
                ],
            }
        }

    dest = tmp_path / "arena.json"
    monkeypatch.setattr(p2, "read", study)
    monkeypatch.setattr(p2, "collect", lambda: {"arena_id": 11})
    monkeypatch.setattr(sys, "argv", ["gp_pool_p2.py", "--out", str(dest)])
    with pytest.raises(SystemExit) as exc:
        p2.main()
    assert exc.value.code == 2
    assert json.loads(dest.read_text()) == {"arena_id": 11}


def test_incomplete_p1_history_cannot_shorten_the_matched_prefix():
    archived = {
        "run_id": 1,
        "seed": 2,
        "total_evaluated": 8,
        "elite_count": 1,
        "accepted_ids": [3],
    }
    detail = {
        "run": {
            "task_id": 1,
            "rng_seed": 2,
            "status": "completed",
            "total_evaluated": 8,
        },
        "generations": [{"generation": 0}, {"generation": 1}],
        "elites": [{"outcome": "accepted", "factor_id": 3}],
    }
    p2.check_reference(detail, archived, 2)
    for key in ("generations", "elites"):
        with pytest.raises(ValueError, match="archived"):
            p2.check_reference({**detail, key: detail[key][:-1]}, archived, 2)
    with pytest.raises(ValueError, match="archived"):
        p2.check_reference(detail, {**archived, "accepted_ids": [5]}, 2)


def test_p2_snapshot_matches_p1_and_reconciles_admissions():
    plan = json.loads(p1.PLAN.read_text())
    history = json.loads(p2.P1_DATA.read_text())
    baseline = history["arms"]["400x25"]
    data = json.loads(p2.P1_DATA.with_name("gp_pool_p2_fingerprints.json").read_text())
    p1.assert_no_forbidden_keys_or_oos(data)
    assert data["arena_id"] == 11 and data["p1_arena_id"] == baseline["arena_id"] == 9
    assert data["same_manifest"] and data["end_date"] == plan["arena"]["end_date"]
    assert data["scope_kind"] == "mining_arena" and data["study_id"] is None
    assert data["total_evaluated"] == baseline["total_evaluated"] == 30_000
    runs = data["runs"]
    assert tuple(r["run_id"] for r in runs) == p2.TASK_IDS
    assert [r["seed"] for r in runs] == plan["rng_seeds"][:3]
    pool = set(history["imported_ids"])
    assert data["initial_count"] == len(pool) == 31
    for old, new in zip(baseline["runs"], runs, strict=True):
        assert new["pair"]["p1_task"] == old["run_id"]
        assert new["seed"] == old["seed"]
        assert new["total_evaluated"] == old["total_evaluated"] == 10_000
        assert sum(new["elite_outcomes"].values()) == new["elite_count"] == 60
        assert new["total_accepted"] == len(new["accepted_ids"])
        assert new["accepted_ids"] == sorted(map(int, new["accepted_metrics"]))
        assert new["total_accepted"] == new["elite_outcomes"].get("accepted", 0)
        p2.check_counters(new["gp_correlation"], len(pool), new)
        assert new["gp_correlation"]["evolution"]["penalized"] > 0
        assert pool.isdisjoint(new["accepted_ids"])
        pool.update(new["accepted_ids"])
    for key, expected in p1.aggregate(runs, plan["source_ids"]).items():
        assert data[key] == expected
    new_ids = pool - set(plan["source_ids"])
    assert data["shared_with_p1_reference"] == sorted(
        new_ids & set(baseline["new_ids"])
    )
    assert data["not_in_any_p1_arm"] == sorted(new_ids - set(history["union_ids"]))
