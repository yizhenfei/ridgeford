"""Offline GP admission checks."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import gp_pool_admission as gp


@pytest.fixture
def sample():
    arena = dict(gp.ARENA, id=7, universe="000852.SH", benchmark="H00852.CSI")
    arena.update(dict.fromkeys(gp.GATES, 0.1))
    cfg = {"dedup_gate": {"allow_replace": False}, "evolution": {"max_accepted": 1}, "quality_gate": {}}
    run = {
        "task_id": 1,
        "mining_arena_id": 7,
        "status": "completed",
        "total_evaluated": 200,
        "total_accepted": 1,
        "core_secs": 12.5,
        "config_json": json.dumps(cfg),
    }
    elites = [{"run_id": 1, "outcome": "accepted", "factor_id": 11}]
    for hist, intra in [(True, False), (False, True), (True, True)]:
        diag = {
            "historical_conflict": {"factor_id": 99} if hist else None,
            "intra_conflict": {"candidate_pos": 0} if intra else None,
        }
        elites.append({"run_id": 1, "outcome": "gate2_dup", "diagnostic_json": json.dumps(diag)})
    row = {
        "arena_id": 7,
        "job_id": 1,
        "origin": "gp",
        "status": "accepted",
        "factor_id": 11,
        "discovery_end_date": arena["end_date"],
        "eval": {"ignored": True},
    }
    return arena, {"run": run, "elites": elites}, [row]


def test_counts_overlap_and_uses_actual_budget(sample):
    result = gp.summarize(*sample)
    assert result["accepted_per_1000"] == 5 and result["cap_reached"]
    assert result["gate2_dup"] == {
        "historical": 2,
        "intra_batch": 2,
        "both": 1,
        "neither": 0,
        "historical_factor_hits": {"99": 2},
    }
    gp.assert_no_forbidden_keys_or_oos(result)


@pytest.mark.parametrize("case", ["running", "replace", "duplicate", "origin", "factor_id", "count"])
def test_invalid_run_or_inconsistent_membership(sample, case):
    _, detail, members = sample
    run = detail["run"]
    if case == "running":
        run["status"] = case
    elif case == "replace":
        run["config_json"] = json.dumps({"dedup_gate": {"allow_replace": True}})
    elif case == "duplicate":
        detail["elites"].append(detail["elites"][0])
    elif case == "count":
        run["total_accepted"] = 2
    else:
        members[0][case] = "wrong"
    with pytest.raises(ValueError):
        gp.summarize(*sample)


def test_scope_checked_before_fetching_runs(monkeypatch, sample):
    def read(*args):
        assert args == ("mining-arena", "show", 7)
        return {"arena": dict(sample[0], end_date="2024-12-30")}

    monkeypatch.setattr(gp, "read", read)
    with pytest.raises(ValueError, match="scope"):
        gp.audit(7, 1)


def test_snapshot_keeps_zero_admissions():
    report = json.loads((ROOT / "docs/experiments/data/gp_pool_admission.json").read_text())
    gp.assert_no_forbidden_keys_or_oos(report)
    a, b = report["runs"]
    assert a["accepted_ids"] == list(range(73658, 73663))
    assert a["accepted_per_1000"] == 6.25 and a["gate2_dup"]["both"] == 15
    assert b["total_evaluated"] == 800 and b["accepted_per_1000"] == 0
    assert b["gate2_dup"]["historical_factor_hits"] == {"72530": 60}
