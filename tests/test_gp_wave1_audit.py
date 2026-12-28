"""Deterministic offline unit tests for v2-M2 GP Wave 1 audit logic."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest


def _load_audit_module() -> Any:
    mod_path = Path(__file__).resolve().parents[1] / "scripts" / "audit_v2_m2_gp_wave1.py"
    spec = importlib.util.spec_from_file_location("audit_v2_m2_gp_wave1", mod_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_AUDIT = _load_audit_module()
analyze_hof_sign_crowding = _AUDIT.analyze_hof_sign_crowding
assert_no_eval_key = _AUDIT.assert_no_eval_key
check_leg_field_group_isolation = _AUDIT.check_leg_field_group_isolation
classify_style_compliance = _AUDIT.classify_style_compliance
compare_parent_vs_offspring = _AUDIT.compare_parent_vs_offspring
extract_field_groups_from_toml = _AUDIT.extract_field_groups_from_toml
filter_gp_factors = _AUDIT.filter_gp_factors
filter_gp_rejections = _AUDIT.filter_gp_rejections
sanitize_factor_record = _AUDIT.sanitize_factor_record
summarize_style_distribution = _AUDIT.summarize_style_distribution

MOCK_FIELD_TO_GROUP = {
    "close": "ohlcv",
    "volume": "ohlcv",
    "open": "ohlcv",
    "pb": "cap_valuation",
    "circ_cap": "cap_valuation",
    "dv_ratio": "cap_valuation",
    "fin_ocf_ttm": "fundamental",
    "fin_net_profit_sq": "fundamental",
    "evt_forecast_net_profit": "event",
    "mf_sell_elg_amount": "flow_margin",
    "id_skew": "intraday",
    "is_soe": "ownership",
    "bench_close": "benchmark",
}


def test_filter_gp_factors_and_rejections_prevents_wave5_llm_mixing() -> None:
    mixed_factors = [
        {"factor": {"id": 70001, "source": "gp", "discovery_end_date": "2024-12-31"}},
        {"factor": {"id": 70002, "source": "llm", "discovery_end_date": "2024-12-31"}},
        {"factor": {"id": 70003, "source": "manual", "discovery_end_date": "2024-12-31"}},
        {"factor": {"id": 70004, "source": "gp", "discovery_end_date": "2025-03-01"}},
        {"factor": {"id": 70005, "source": "gru", "discovery_end_date": "2024-12-31"}},
    ]
    kept_factors = filter_gp_factors(mixed_factors)
    assert [x["factor"]["id"] for x in kept_factors] == [70001]

    mixed_rejections = [
        {"candidate_id": 1, "origin": "gp", "reason": "quality_failed"},
        {"candidate_id": 2, "origin": "llm", "reason": "quality_failed"},
        {"candidate_id": 3, "origin": "gru", "reason": "dedup_failed"},
        {"candidate_id": 4, "origin": "gp", "reason": "dedup_failed"},
    ]
    kept_rejs = filter_gp_rejections(mixed_rejections)
    assert [x["candidate_id"] for x in kept_rejs] == [1, 4]


def test_physical_field_groups_zero_leak_validation() -> None:
    groups_a, _ = extract_field_groups_from_toml(
        '[steps]\noutput = "cs_rank(fin_ocf_ttm / pb)"',
        MOCK_FIELD_TO_GROUP,
    )
    assert check_leg_field_group_isolation("leg_a", groups_a)["clean"] is True

    groups_b_clean, _ = extract_field_groups_from_toml(
        '[steps]\noutput = "cs_rank(evt_forecast_net_profit / circ_cap) + cs_rank(mf_sell_elg_amount)"',
        MOCK_FIELD_TO_GROUP,
    )
    assert check_leg_field_group_isolation("leg_b", groups_b_clean)["clean"] is True

    groups_b_leak, _ = extract_field_groups_from_toml(
        '[steps]\noutput = "cs_rank(fin_ocf_ttm) + cs_rank(id_skew)"',
        MOCK_FIELD_TO_GROUP,
    )
    iso_b_leak = check_leg_field_group_isolation("leg_b", groups_b_leak)
    assert iso_b_leak["clean"] is False
    assert iso_b_leak["forbidden_hits"] == ["fundamental", "intraday"]

    groups_c_clean, _ = extract_field_groups_from_toml(
        '[steps]\noutput = "cs_rank(id_skew) * cs_rank(circ_cap)"',
        MOCK_FIELD_TO_GROUP,
    )
    assert check_leg_field_group_isolation("leg_c", groups_c_clean)["clean"] is True

    groups_c_leak, _ = extract_field_groups_from_toml(
        '[steps]\noutput = "cs_rank(id_skew) + cs_rank(fin_net_profit_sq)"',
        MOCK_FIELD_TO_GROUP,
    )
    iso_c_leak = check_leg_field_group_isolation("leg_c", groups_c_leak)
    assert iso_c_leak["clean"] is False
    assert iso_c_leak["forbidden_hits"] == ["fundamental"]


def test_parent_vs_offspring_gain_comparison() -> None:
    parents = {
        69070: {
            "id": 69070,
            "arena4_metrics": {
                "steps_count": 12,
                "two_sided_turnover": 0.0637,
                "ir": 0.96,
                "margin_bps": 16.3,
                "top5_ann_excess_5d": 0.020,
                "corr_vol": -0.135,
                "corr_size": 0.317,
                "corr_liq": 0.155,
            },
        },
        68742: {
            "id": 68742,
            "arena4_metrics": {
                "steps_count": 10,
                "two_sided_turnover": 0.0573,
                "ir": 1.697,
                "margin_bps": 34.8,
                "top5_ann_excess_5d": 0.053,
                "corr_vol": -0.190,
                "corr_size": 0.263,
                "corr_liq": 0.052,
            },
        },
    }
    offspring = [
        {
            "id": 70100,
            "name": "gp_hoist_pruned_child",
            "parent_ids": [69070, 68742],
            "arena4_metrics": {
                "steps_count": 5,
                "two_sided_turnover": 0.0405,
                "ir": 1.500,
                "margin_bps": 40.55,
                "top5_ann_excess_5d": 0.0465,
                "corr_vol": -0.140,
                "corr_size": 0.310,
                "corr_liq": 0.120,
            },
        }
    ]
    rows = compare_parent_vs_offspring(parents, offspring)
    assert len(rows) == 1
    delta = rows[0]["offspring_vs_parent_delta"]
    assert delta["steps_count"] == pytest.approx(-6.0)
    assert delta["two_sided_turnover"] == pytest.approx(-0.02)
    assert delta["margin_bps"] == pytest.approx(15.0)
    assert delta["top5_ann_excess_5d"] == pytest.approx(0.01)


def test_style_compliance_classification_and_summary() -> None:
    full3d = {"corr_vol": -0.12, "corr_size": 0.30, "corr_liq": 0.10}
    track1_only = {"corr_vol": -0.20, "corr_size": 0.20, "corr_liq": 0.02}
    neg_vol_degenerate = {"corr_vol": -0.40, "corr_size": 0.45, "corr_liq": 0.05}
    missing = {"corr_vol": None, "corr_size": None, "corr_liq": None}

    assert classify_style_compliance(full3d) == {
        "track1_pass": True,
        "full3d_pass": True,
        "strong_neg_vol": False,
    }
    assert classify_style_compliance(track1_only) == {
        "track1_pass": True,
        "full3d_pass": False,
        "strong_neg_vol": False,
    }
    assert classify_style_compliance(neg_vol_degenerate) == {
        "track1_pass": False,
        "full3d_pass": False,
        "strong_neg_vol": True,
    }
    assert classify_style_compliance(missing)["track1_pass"] is None

    summary = summarize_style_distribution([full3d, track1_only, neg_vol_degenerate, missing])
    assert summary["total_records"] == 4
    assert summary["with_style_metrics"] == 3
    assert summary["track1_count"] == 2
    assert summary["full3d_count"] == 1
    assert summary["strong_neg_vol_count"] == 1


def test_hof_sign_crowding_and_auto_flip_blocking() -> None:
    elites = [
        {
            "elite_index": 0,
            "train_icir": -7.234,
            "val_icir": -10.278,
            "outcome": "gate1_failed",
            "ast_nodes": 5,
            "ast_depth": 3,
            "parent_factor_ids": [],
            "expr_toml": '[steps]\noutput = "cs_zscore(volume / pb)"',
            "diagnostic_json": json.dumps({"failures": ["weak_rank_ic", "low_rank_ic_ir"]}),
        },
        {
            "elite_index": 1,
            "train_icir": 6.793,
            "val_icir": 9.404,
            "outcome": "gate1_failed",
            "ast_nodes": 7,
            "ast_depth": 4,
            "parent_factor_ids": [67210],
            "expr_toml": '[steps]\noutput = "cs_rank(fin_ocf_ttm / pb)"',
            "diagnostic_json": json.dumps({"failures": ["high_turnover", "low_turnover_margin"]}),
        },
        {
            "elite_index": 2,
            "train_icir": -5.500,
            "val_icir": -6.000,
            "outcome": "window_probe_failed",
            "ast_nodes": 3,
            "ast_depth": 2,
            "parent_factor_ids": [69070],
            "expr_toml": '[steps]\noutput = "ts_argmax(pb, 60)"',
            "diagnostic_json": json.dumps(
                {
                    "gate1": {"passed": False, "failures": ["weak_rank_ic"]},
                    "window_probe": {"tested_windows": [10, 20, 90]},
                }
            ),
        },
    ]
    audit = analyze_hof_sign_crowding(
        elites=elites,
        hall_of_fame_size=4,
        field_to_group=MOCK_FIELD_TO_GROUP,
        leg="leg_a",
    )
    assert audit["unrecorded_exact_dedup_survivor_indices"] == [3]
    assert audit["negative_train_icir_count"] == 2
    assert audit["positive_train_icir_count"] == 1
    assert audit["auto_flip_sign_false_strictly_enforced"] is True
    assert audit["wasted_window_probe_evals_on_negative_elites"] == 3
    assert audit["field_group_leak_count"] == 0


def test_recursive_no_eval_key_hard_assertion_and_snapshot_check() -> None:
    clean = {"a": [{"b": {"arena4_metrics": {"ir": 1.2}}}]}
    assert_no_eval_key(clean)

    nested_bad = {"outer": [{"inner": {"eval": {"ir": 1.2}}}]}
    with pytest.raises(ValueError, match="Forbidden key 'eval'"):
        assert_no_eval_key(nested_bad)

    raw_item = {
        "factor": {
            "id": 69070,
            "name": "cash_backed_margin_persistence",
            "source": "llm",
            "status": "accepted",
            "discovery_end_date": "2024-12-31",
            "field_groups": ["fundamental", "cap_valuation"],
            "expr_toml": "[params]\nhistory = 190\n[steps]\noutput = 'cs_rank(fin_ocf_ttm / pb)'\n",
        },
        "eval": {"corr_vol": -0.135, "corr_size": 0.317, "corr_liq": 0.155, "ir": 0.96},
    }
    sanitized = sanitize_factor_record(raw_item, MOCK_FIELD_TO_GROUP)
    assert_no_eval_key(sanitized)
    assert sanitized["arena4_metrics"]["ir"] == pytest.approx(0.96)

    snapshot_path = Path("docs/experiments/data/v2_m2_gp_wave1_snapshot.json")
    if snapshot_path.exists():
        data = json.loads(snapshot_path.read_text(encoding="utf-8"))
        assert_no_eval_key(data)
