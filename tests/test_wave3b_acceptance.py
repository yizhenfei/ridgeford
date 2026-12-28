"""Deterministic offline unit tests for QSuite Wave 3B acceptance validators."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "accept_qsuite_wave3b.py"
SNAPSHOT_PATH = REPO_ROOT / "docs" / "experiments" / "data" / "v2_wave3b_acceptance_snapshot.json"


def _load_module() -> Any:
    spec = importlib.util.spec_from_file_location("accept_qsuite_wave3b", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


w3b = _load_module()


def _make_8_slices(factor_ids_per_slice: list[list[int]] | None = None) -> list[dict[str, Any]]:
    dates = [
        ("2015-12-31", "2017-12-22", "2018-01-02"),
        ("2016-12-28", "2018-12-20", "2018-12-28"),
        ("2017-12-25", "2019-12-19", "2019-12-27"),
        ("2018-12-21", "2020-12-18", "2020-12-28"),
        ("2019-12-20", "2021-12-17", "2021-12-27"),
        ("2020-12-21", "2022-12-16", "2022-12-26"),
        ("2021-12-20", "2023-12-15", "2023-12-25"),
        ("2022-12-19", "2024-12-17", "2024-12-25"),
    ]
    rows = []
    for seq, (ws, we, eff) in enumerate(dates):
        fids = factor_ids_per_slice[seq] if factor_ids_per_slice is not None else [101, 102]
        rows.append(
            {
                "slice_seq": seq,
                "window_start": ws,
                "window_end": we,
                "effective_date": eff,
                "factor_ids": fids,
                "replaced_count": 0 if seq == 0 else 1,
                "jaccard_prev": None if seq == 0 else 0.8,
            }
        )
    return rows


def _make_valid_a1_fs() -> tuple[dict[str, Any], dict[int, dict[str, Any]], set[int], set[int]]:
    fs = {
        "id": 98,
        "name": "w3b_parity_mock",
        "status": "ready",
        "build_task_id": 1,
        "mean_ir": 0.5,
        "mean_fitness": 0.25,
        "mean_turnover": 0.06,
        "spec": {
            "accepted_only": True,
            "round_trip_cost_bps": None,
            "neutralize": None,
            "rolling": {"auto_import_global": True},
        },
        "slices": _make_8_slices(),
    }
    meta = {
        101: {
            "factor": {
                "id": 101,
                "source": "llm",
                "discovery_end_date": "2024-12-31",
                "field_groups": ["ohlcv", "flow_margin"],
                "expr_toml": "[steps]\noutput = 'close'\n",
            },
            "arena_ids": [4],
        },
        102: {
            "factor": {
                "id": 102,
                "source": "llm",
                "discovery_end_date": "2024-12-14",
                "field_groups": ["cap_valuation", "event"],
                "expr_toml": "[steps]\noutput = 'evt_pledge_ratio'\n",
            },
            "arena_ids": [2],
        },
    }
    return fs, meta, {102}, {101}


def test_a1_8fold_accepted_only_happy_path() -> None:
    fs, meta, a2_acc, a4_acc = _make_valid_a1_fs()
    mems = {
        101: [{"arena_id": 4, "status": "accepted"}],
        102: [{"arena_id": 2, "status": "accepted"}],
    }
    res = w3b.verify_rolling_accepted_only_factor_set(fs, meta, a2_acc, a4_acc, mems)
    assert res["slice_count"] == 8
    assert res["arena4_accepted"] == 1
    assert res["arena4_rejected"] == 0
    assert res["arena4_noise_ratio"] == 0.0
    assert res["arena2_only_accepted"] == 1
    assert res["total_accepted_pct"] == 1.0


@pytest.mark.parametrize(
    "mutator,match",
    [
        (lambda fs, meta, a2, a4: fs["spec"].update({"round_trip_cost_bps": 35.0}), "round_trip_cost_bps"),
        (lambda fs, meta, a2, a4: fs["spec"].update({"neutralize": "sector_size"}), "neutralize"),
        (lambda fs, meta, a2, a4: fs.update({"slices": fs["slices"][:7]}), "Expected 8 slices"),
        (
            lambda fs, meta, a2, a4: fs["slices"][3].update({"window_end": "2020-12-28"}),
            "Causal violation",
        ),
        (lambda fs, meta, a2, a4: a4.discard(101), "not_accepted"),
        (lambda fs, meta, a2, a4: meta[101]["factor"].update({"source": "manual"}), "manual_source"),
        (
            lambda fs, meta, a2, a4: meta[101]["factor"].update({"discovery_end_date": "2025-01-02"}),
            "watermark",
        ),
        (
            lambda fs, meta, a2, a4: meta[101]["factor"].update({"field_groups": ["fundamental"]}),
            "excluded_field_group",
        ),
        (
            lambda fs, meta, a2, a4: meta[101]["factor"].update({"expr_toml": "x = 'is_soe'"}),
            "empty_ownership",
        ),
    ],
)
def test_a1_8fold_accepted_only_catches_violations(mutator: Any, match: str) -> None:
    fs, meta, a2_acc, a4_acc = _make_valid_a1_fs()
    mutator(fs, meta, a2_acc, a4_acc)
    with pytest.raises(AssertionError, match=match):
        w3b.verify_rolling_accepted_only_factor_set(fs, meta, a2_acc, a4_acc)


def test_a1_catches_non_accepted_membership() -> None:
    fs, meta, a2_acc, a4_acc = _make_valid_a1_fs()
    mems = {101: [{"arena_id": 4, "status": "draft"}]}
    with pytest.raises(AssertionError, match="non_accepted_membership"):
        w3b.verify_rolling_accepted_only_factor_set(fs, meta, a2_acc, a4_acc, mems)


def test_parent_set_inheritance_states() -> None:
    parent = {"id": 91, "factor_ids": [1, 2, 3]}
    child_ok = {
        "id": 200,
        "name": "child_ok",
        "status": "ready",
        "factor_ids": [1],
        "spec": {"accepted_only": True, "rolling": {"auto_import_global": False}},
    }
    res_ok = w3b.verify_parent_set_inheritance(parent, child_ok, {1}, {2, 3}, study_accepted_count=1)
    assert res_ok["verdict"] == "PASS"

    child_failclosed = {
        "id": 101,
        "name": "child_fc",
        "status": "failed",
        "factor_ids": [],
        "error_message": "rolling factor set must produce at least one slice",
        "spec": {"accepted_only": True, "rolling": {"auto_import_global": False}},
    }
    res_fc = w3b.verify_parent_set_inheritance(
        parent, child_failclosed, {1}, {2, 3}, study_accepted_count=0
    )
    assert res_fc["verdict"] == "CONDITIONAL PASS"
    assert res_fc["leaked_rejected_count"] == 0

    child_leak_rej = dict(child_ok, factor_ids=[1, 2])
    with pytest.raises(AssertionError, match="Rejected factors leaked"):
        w3b.verify_parent_set_inheritance(parent, child_leak_rej, {1}, {2, 3}, study_accepted_count=1)

    child_non_parent = dict(child_ok, factor_ids=[1, 99])
    with pytest.raises(AssertionError, match="Non-parent factors"):
        w3b.verify_parent_set_inheritance(parent, child_non_parent, {1, 99}, {2, 3}, study_accepted_count=1)


def test_dual_state_include_ids() -> None:
    acc_true = {
        "id": 104,
        "name": "inc_true",
        "status": "ready",
        "factor_ids": [66300],
        "spec": {"parent_set_id": None, "rolling": {"auto_import_global": True}},
    }
    acc_false = {
        "id": 103,
        "name": "inc_false",
        "status": "ready",
        "factor_ids": [66300, 66315],
        "spec": {"parent_set_id": 91, "rolling": {"auto_import_global": False}},
    }
    res = w3b.verify_dual_state_include_ids(acc_true, acc_false, 66300, 66315)
    assert res["verdict"] == "PASS"

    with pytest.raises(AssertionError, match="Rejected id 66315 leaked"):
        w3b.verify_dual_state_include_ids(
            dict(acc_true, factor_ids=[66300, 66315]), acc_false, 66300, 66315
        )
    with pytest.raises(AssertionError, match="Accepted id 66300 missing"):
        w3b.verify_dual_state_include_ids(dict(acc_true, factor_ids=[]), acc_false, 66300, 66315)
    with pytest.raises(AssertionError, match="Expected both"):
        w3b.verify_dual_state_include_ids(
            acc_true, dict(acc_false, factor_ids=[66300]), 66300, 66315
        )


def test_net_top5_sort_monotonic_mixed_fee_and_null_tail() -> None:
    # row 1: fee=15 -> 0.1280
    # row 2: fee=0  -> 0.1600 - 0.0035 * (242/5) * 0.20 = 0.12612
    # row 3: fee=15 -> 0.1200
    # row 4: null eval -> tail
    items = [
        {"factor": {"id": 1}, "eval": {"fee_bps": 15.0, "top5_ann_excess_5d": 0.1280, "top5_one_sided_turnover_5d": 0.2}},
        {"factor": {"id": 2}, "eval": {"fee_bps": 0.0, "top5_ann_excess_5d": 0.1600, "top5_one_sided_turnover_5d": 0.2}},
        {"factor": {"id": 3}, "eval": {"fee_bps": 15.0, "top5_ann_excess_5d": 0.1200, "top5_one_sided_turnover_5d": 0.1}},
        {"factor": {"id": 4}, "eval": None},
    ]
    res = w3b.verify_net_top5_sort_monotonic(items)
    assert res["monotonic_desc"] is True
    assert res["non_null_count"] == 3
    assert res["null_count"] == 1

    with pytest.raises(AssertionError, match="Descending monotonicity violated"):
        w3b.verify_net_top5_sort_monotonic([items[1], items[0], items[3]])

    with pytest.raises(AssertionError, match="Non-null values appeared after nulls"):
        w3b.verify_net_top5_sort_monotonic([items[0], items[3], items[2]])


def test_status_draft_filter_and_exclusivity() -> None:
    counts = {"total": 10, "draft": 4, "evaluated": 3, "accepted": 2, "rejected": 1}
    res = w3b.verify_status_draft_filter(
        unfiltered_resp={"total": 10, "status_counts": counts, "items": []},
        draft_resp={"total": 4, "items": [{"factor": {"id": 1, "status": "draft"}}]},
        evaluated_resp={"total": 3, "items": [{"factor": {"id": 2, "status": "evaluated"}}]},
        accepted_resp={"total": 2, "items": [{"factor": {"id": 3, "status": "accepted"}}]},
        rejected_resp={"total": 1, "items": [{"factor": {"id": 4, "status": "rejected"}}]},
        scope="mock",
    )
    assert res["draft_total"] == 4
    assert res["mutually_exclusive_sum_matches"] is True

    with pytest.raises(AssertionError, match="draft total mismatch"):
        w3b.verify_status_draft_filter(
            unfiltered_resp={"total": 10, "status_counts": counts, "items": []},
            draft_resp={"total": 5, "items": [{"factor": {"id": 1, "status": "draft"}}]},
            evaluated_resp={"total": 3, "items": []},
            accepted_resp={"total": 2, "items": []},
            rejected_resp={"total": 1, "items": []},
            scope="mock",
        )

    with pytest.raises(AssertionError, match="non-draft rows returned"):
        w3b.verify_status_draft_filter(
            unfiltered_resp={"total": 10, "status_counts": counts, "items": []},
            draft_resp={"total": 4, "items": [{"factor": {"id": 1, "status": "evaluated"}}]},
            evaluated_resp={"total": 3, "items": []},
            accepted_resp={"total": 2, "items": []},
            rejected_resp={"total": 1, "items": []},
            scope="mock",
        )


def test_eval_backfill_and_combine_idempotency() -> None:
    res = w3b.verify_eval_backfill_preview(
        preview_resp={"applied": False, "missing_before": 2, "items": [{"factor_id": 10}], "next_after": 10},
        sampled_fee_bps={10: 0.0},
        known_fresh_linear_ids=[70804, 70805],
        all_backfill_ids=[10, 11],
    )
    assert res["fresh_ids_skipped"] is True

    with pytest.raises(AssertionError, match="read-only"):
        w3b.verify_eval_backfill_preview({"applied": True, "items": []}, {}, [], [])
    with pytest.raises(AssertionError, match="Fresh fee_bps=15.0"):
        w3b.verify_eval_backfill_preview({"applied": False, "items": []}, {}, [70805], [10, 70805])

    cres = w3b.verify_combine_metrics_and_idempotency(
        combine_show={"id": 3400, "status": "completed", "factor_set_id": 98, "result_factor_id": 70805, "combine_config": {"linear": {"method": "equal_rank"}}},
        factor_metrics={"fee_bps": 15.0, "end_date": "2024-12-31", "ir": 1.4},
        name_rerun_err={"status": 409, "message": "already has name"},
        spec_rerun_err={"status": 409, "message": "same combination already exists"},
    )
    assert cres["verdict"] == "PASS"

    with pytest.raises(AssertionError, match="fee_bps mismatch"):
        w3b.verify_combine_metrics_and_idempotency(
            {"status": "completed"}, {"fee_bps": 0.0, "end_date": "2024-12-31"}, {"status": 409}, {"status": 409}
        )


def test_recursive_no_eval_keys_and_real_snapshot_sanitized() -> None:
    w3b.assert_no_eval_keys({"ok": [{"nested": {"metrics": 1.2}}]})
    with pytest.raises(AssertionError, match="Forbidden key 'eval'"):
        w3b.assert_no_eval_keys({"a": [{"b": {"eval": {"ir": 1.0}}}]})
    with pytest.raises(AssertionError, match="Forbidden key 'evals'"):
        w3b.assert_no_eval_keys({"a": {"evals": []}})
    sample_personal_bin = "/" + "Users" + "/alice/.local/bin/qsuite"
    with pytest.raises(AssertionError, match="Forbidden marker"):
        w3b.assert_no_personal_paths({"bin": sample_personal_bin})

    assert w3b.sanitize_binary_path(sample_personal_bin) == "~/.local/bin/qsuite"

    assert SNAPSHOT_PATH.exists(), f"Missing snapshot file: {SNAPSHOT_PATH}"
    snapshot = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    w3b.assert_no_eval_keys(snapshot)
    w3b.assert_no_personal_paths(snapshot)
    assert snapshot["postflight"]["seg2_locked"] is True
    assert snapshot["postflight"]["seg2_unlocked_at"] is None
