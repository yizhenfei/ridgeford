"""Offline checks for matched search budgets and incremental admissions."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import gp_pool_budget as p1


def test_matched_budget_and_seeds():
    plan = json.loads(p1.PLAN.read_text())
    assert plan["budget_per_arm"] == 30_000
    assert len(set(plan["source_ids"])) == 44
    assert set(plan["common_config"]["seed"]["seed_factor_ids"]) <= set(
        plan["source_ids"]
    )
    assert plan["common_config"]["dedup_gate"]["allow_replace"] is False
    assert not {"ownership", "etf"} & set(
        plan["common_config"]["space"]["field_groups"]
    )
    names = set()
    for arm in plan["arms"]:
        assert arm["runs"] * arm["generations"] * arm["population_size"] == 30_000
        for i in range(arm["runs"]):
            cfg = p1.run_config(plan, arm, i)
            names.add(cfg.pop("name"))
            evo = cfg["evolution"]
            assert evo.pop("rng_seed") == plan["rng_seeds"][i]
            assert evo.pop("population_size") == arm["population_size"]
            assert evo.pop("generations") == arm["generations"]
            assert cfg == plan["common_config"]
    assert len(names) == 11
    with pytest.raises(ValueError, match="budget"):
        p1.run_config(plan, {**plan["arms"][0], "runs": 3}, 0)


def test_incremental_credits_and_efficiency_keep_zero_runs():
    def sample(ids):
        return {
            "accepted_ids": ids,
            "total_evaluated": 100,
            "core_secs": 1200,
            "elite_outcomes": {"accepted": len(ids)},
        }

    rows = [sample([1, 2, 3]), sample([]), sample([3, 4])]
    out = p1.aggregate(rows, [1, 9])
    assert out["new_ids_by_round"] == [[2, 3], [], [4]]
    assert out["new_count"] == out["per_core_hour"] == 3
    assert out["per_1000"] == 10 and out["total_evaluated"] == 300
    assert p1.aggregate([sample([])], [])["per_1000"] == 0


def test_refuse_off_scope_before_reading_members(monkeypatch):
    def read(*args):
        assert args == ("mining-arena", "show", 8)
        return {"arena": {**p1.ARENA, "id": 8, "ic_horizon": 1}}

    monkeypatch.setattr(p1, "read", read)
    with pytest.raises(ValueError, match="settings changed"):
        p1.read_arena({"arena": p1.ARENA}, {"arena_id": 8, "import_task_id": 7396})


def test_field_and_parent_counts_are_per_elite():
    elite = {
        "expr_toml": "turnover_rate_f turnover_rate_f",
        "parent_factor_ids": [1, 1, 2],
        "outcome": "window_probe_failed",
        "diagnostic_json": '{"two_sided_turnover": 0.25}',
    }
    report = p1.elite_stats([elite], {"turnover_rate", "turnover_rate_f"})
    assert report["field_hits"] == {"turnover_rate_f": 1}
    assert report["parent_hits"] == {"1": 1, "2": 1}
    assert report["failed_turnover_median"] == 0.25


def test_check_accepted_metrics_on_the_original_scale():
    arena = json.loads(p1.PLAN.read_text())["arena"]
    metrics = {
        **arena,
        "rank_ic_mean": 0.03,
        "rank_ic_ann_ir": 2.0,
        "margin_bps": 25,
        "rank_autocorr_1d": 0.93,
        "two_sided_turnover": 0.06,
    }
    member = {"factor_id": 1, "eval": metrics}
    assert p1.accepted_metrics(arena, member)["two_sided_turnover"] == 0.06
    for key, value in [("two_sided_turnover", 0.060000001), ("ic_horizon", 1)]:
        with pytest.raises(ValueError, match="outside arena criteria"):
            p1.accepted_metrics(arena, {**member, "eval": {**metrics, key: value}})


def test_prefix_agreement_and_finalist_overlap_are_distinct():
    short = {
        "run": {"rng_seed": 11},
        "generations": [{"run_id": 1, "viable_count": i} for i in (5, 7)],
        "elites": [{"expr_hash": x} for x in ("a", "b")],
    }
    long = {
        "run": {"rng_seed": 11},
        "generations": [{"run_id": 2, "viable_count": i} for i in (5, 6, 8)],
        "elites": [{"expr_hash": x} for x in ("b", "c")],
    }
    assert p1.compare_depth(short, long) == {
        "seed": 11,
        "matching_prefix_generations": 1,
        "shared_elite_expressions": 1,
    }


def test_p1_snapshot_reconciles_task_budgets_and_unique_admissions():
    plan = json.loads(p1.PLAN.read_text())
    path = p1.PLAN.parents[2] / "docs/experiments/data/gp_pool_p1_budget.json"
    snapshot = json.loads(path.read_text())
    p1.assert_no_forbidden_keys_or_oos(snapshot)
    assert len(snapshot["imported_ids"]) == 31
    conflicts = [row["factor_id"] for row in snapshot["import_conflicts"]]
    assert sorted(snapshot["imported_ids"] + conflicts) == plan["source_ids"]
    assert len(snapshot["depth_pairs"]) == 3
    assert [s["study_id"] for s in snapshot["studies"]] == [24, 26, 27]
    unique, tasks = set(), set()
    for arm in plan["arms"]:
        entry = snapshot["arms"][f"{arm['population_size']}x{arm['generations']}"]
        assert entry["arena_id"] == arm["arena_id"]
        assert entry["total_evaluated"] == plan["budget_per_arm"]
        runs = entry["runs"]
        assert [r["run_id"] for r in runs] == arm["task_ids"]
        assert [r["seed"] for r in runs] == plan["rng_seeds"][: arm["runs"]]
        for r in runs:
            tasks.add(r["run_id"])
            assert r["total_evaluated"] == arm["population_size"] * arm["generations"]
            assert sum(r["elite_outcomes"].values()) == r["elite_count"] == 60
            assert r["total_accepted"] == r["elite_outcomes"].get("accepted", 0)
            ids = sorted(map(int, r["accepted_metrics"]))
            assert (
                ids == r["accepted_ids"] == sorted(map(int, r["accepted_generations"]))
            )
            assert len(ids) == r["total_accepted"]
        for key, expected in p1.aggregate(runs, plan["source_ids"]).items():
            assert entry[key] == expected
        unique.update(entry["new_ids"])
    assert len(tasks) == 11
    assert unique.isdisjoint(plan["source_ids"])
    assert snapshot["union_ids"] == sorted(unique)
    assert snapshot["union_count"] == len(unique)
