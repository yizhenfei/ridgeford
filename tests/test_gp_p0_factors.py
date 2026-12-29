"""Offline checks for the GP exclusion, rolling selections and matched trade results."""

import json
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import gp_p0_factors as p0
from gp_p0_backtest import contrast

DATA = ROOT / "docs/experiments/data"


def read(name):
    result = json.loads((DATA / f"gp_pool_p0_{name}.json").read_text())
    p0.assert_no_forbidden_keys_or_oos(result)
    return result


def test_parent_identity_matters_even_when_size_is_unchanged():
    a = set(range(173))
    b = a | set(range(173, 182))
    d = b | p0.GP
    parents = {"A": a, "B": b, "C": a | p0.GP, "D": d, "E": d - {73662}}
    sources = dict.fromkeys(p0.GP, "gp") | dict.fromkeys(b - a, "llm")
    assert p0.validate_parents(parents, sources) == b - a
    with pytest.raises(ValueError, match="E parent mismatch"):
        p0.validate_parents(parents | {"E": d - {73661}}, sources)
    with pytest.raises(ValueError, match="GP cohort"):
        p0.validate_parents(parents, sources | {73658: "manual"})


def test_slice_controls_reject_members_outside_pool_and_calendar_drift():
    ids = list(range(24))
    slices = [
        {"slice_seq": i, "segment_seq": 1, "factor_ids": ids, "effective_date": "2023-02-01",
         "window_start": "2021-01-01", "window_end": "2023-01-20", "eval_config_hash": "fixed"}
        for i in range(8)
    ]
    fs = {"id": 1, "spec": {"parent_set_id": 2}, "parent_set_id": 2, "factor_ids": ids,
          "slices": slices, "items": [{"factor_id": i, "active_slices": 8} for i in ids]}
    assert len(p0.validate_slices(fs, set(ids), fs)) == 8
    with pytest.raises(ValueError, match="distinct pool members"):
        p0.validate_slices(fs, set(ids[1:]), fs)
    bad = fs | {"slices": [slices[0] | {"window_end": "2023-01-25"}, *slices[1:]]}
    with pytest.raises(ValueError, match="window"):
        p0.validate_slices(bad, set(ids), fs)


def test_published_five_arm_inputs_and_portfolios_match():
    data = read("factors")
    result = read("backtests")
    assert set(data["arms"]) == set(result["runs"]) == set("ABCDE")
    assert all(s["seg2_status"] == "LOCKED" for s in data["studies"])
    assert data["folds_by_slice"]["linear"] == [1] * 8
    assert data["folds_by_slice"]["lgbm"] == [12] * 6 + [10, 0]
    a, llm, gp = map(set, (data["base_ids"], data["llm_added"], data["gp_added"]))
    assert len(a) == 173 and len(llm) == 9 and gp == p0.GP
    d = a | llm | gp
    parents = {"A": a, "B": a | llm, "C": a | gp, "D": d, "E": d - {73662}}
    for arm, row in data["arms"].items():
        assert row["parent_count"] == len(parents[arm])
        assert len(row["slices"]) == 8
        assert all(len(set(s)) == len(s) == 24 and set(s) <= parents[arm] for s in row["slices"])
        counts = Counter(i for s in row["slices"] for i in s)
        assert len(counts) == row["unique_count"]
        if arm == "D":
            assert {k: counts[k] for k in counts if k in gp} == {73658: 1, 73661: 2, 73662: 6}
        run = result["runs"][arm]
        assert run["slots"]["alpha_d"] == row["linear"]["factor_id"]
        assert run["slots"]["alpha_e"] == row["lgbm"]["factor_id"]
        assert run["pr254"]["status"] == "PASS"
    pairs = result["comparisons"]
    for key in ("D-B", "C-A", "D-E", "E-B", "D-A", "B-A", "D-C", "(D-B)-(C-A)"):
        plus, minus = ("DA", "BC") if key.startswith("(") else key.split("-")
        for metric, value in contrast(result["runs"], plus, minus).items():
            assert pairs[key][metric] == value
    for metric in ("cagr_pp", "net_wan", "sharpe", "mdd_pp"):
        assert pairs["D-B"][metric] == pytest.approx(
            pairs["D-E"][metric] + pairs["E-B"][metric], abs=2e-8
        )
