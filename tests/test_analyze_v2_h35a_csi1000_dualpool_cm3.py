"""Offline unit tests for Ridgeford v2 H35a analyzer, dual-arena scaffold, and snapshot."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import analyze_v2_h35a_csi1000_dualpool_cm3 as h35a
import propose_dual_5d_arenas_wave as wave

RESULTS_JSON = REPO_ROOT / "docs/experiments/v2-h35a-csi1000-native-and-dualpool-cm3-results.json"
REPORT_MD = REPO_ROOT / "docs/experiments/v2-h35a-csi1000-native-and-dualpool-cm3-report.md"


def test_ex_ante_leg_classification_disjoint() -> None:
    assert h35a.classify_ex_ante_leg({"fundamental", "cap_valuation"}) == "slow_fund_cap_event"
    assert h35a.classify_ex_ante_leg({"event", "cap_valuation", "ohlcv"}) == "slow_fund_cap_event"
    assert h35a.classify_ex_ante_leg({"flow_margin", "fundamental"}) == "fast_flow_price_intra"
    assert h35a.classify_ex_ante_leg({"intraday", "ohlcv"}) == "fast_flow_price_intra"
    assert h35a.classify_ex_ante_leg({"benchmark", "cap_valuation"}) == "fast_flow_price_intra"
    assert h35a.classify_ex_ante_leg({"ohlcv"}) == "fast_flow_price_intra"


def test_rolling_5d_spec_avoids_fs127_and_double_fee() -> None:
    spec = h35a.build_rolling_5d_spec(parent_set_id=140, max_two_sided_turnover=0.08, max_factors=24)
    assert spec["parent_set_id"] == 140
    assert spec["rolling"]["auto_import_global"] is False
    assert "include_ids" not in spec
    assert "round_trip_cost_bps" not in spec
    assert spec["exclude_sources"] == ["manual"]
    assert spec["rolling"]["eval_horizon"] == 5
    assert spec["max_discovery_end_date"] == "2024-12-31"


def test_calibration_freezes_baseline_when_in_band() -> None:
    rows = []
    for i in range(100):
        passing = i < 5
        rows.append(
            {
                "two_sided_turnover": 0.03 if passing else 0.07,
                "rank_ic_5d": 0.015 if passing else 0.004,
                "rank_ic_ir_ann_5d": 2.0 if passing else 0.8,
                "margin_bps": 25.0 if passing else 5.0,
                "rank_autocorr_1d": 0.95,
                "ir": 1.2 if passing else 0.2,
                "fitness": 0.5 if passing else 0.1,
                "coverage": 0.9,
            }
        )
    cal = h35a.calibrate_csi1000_arena7_gates(rows)
    ch = cal["chosen_arena7_gates"]
    assert ch["mode"] == "frozen_baseline_in_band"
    assert ch["min_rank_ic_5d"] == 0.009
    assert ch["min_rank_ic_ann_ir_5d"] == 1.531
    assert ch["max_two_sided_turnover"] == 0.10
    assert ch["full_pass_pct"] == 5.0


def test_s27_and_s24_backtest_command_builders() -> None:
    s27_specs = h35a.build_s27_backtest_specs(72114, 72115)
    assert len(s27_specs) == 4
    cmd_long = h35a.build_4fut_bt_command(study=27, spec=s27_specs[0], run_name="s27_long")
    assert "--subportfolio" not in cmd_long
    assert "pre_im_cap_mode=1" in cmd_long
    assert "satellite_max_pct=100" in cmd_long
    assert "hedge_ratio_pct=0" in cmd_long

    s24_specs = h35a.build_s24_dualpool_matrix_specs(
        f_csi1000_primary=72116, f_csi1000_alt=72117, primary_label="F#72116", alt_label="F#72117"
    )
    assert len(s24_specs) == 16
    cmd_cm3 = h35a.build_4fut_bt_command(study=24, spec=s24_specs[0], run_name="s24_cm3")
    assert "--subportfolio" in cmd_cm3
    assert "pre_im_cap_mode=0" in cmd_cm3
    assert "enable_im=1" in cmd_cm3
    assert "enable_ih=0" in cmd_cm3
    assert "hold_buffer_k=450" in cmd_cm3
    assert "deadband_bps=15" in cmd_cm3
    assert "vol_ortho_lambda_pct=0" in cmd_cm3


def test_redteam_trigger_thresholds() -> None:
    base_row = {
        "is_baseline": False,
        "u_sat": 35,
        "full": {"cagr_pct": 12.49, "mdd_pct": 12.24, "sharpe": 0.949, "pos_years": "5/6"},
    }
    assert h35a.evaluate_h35a_redteam_trigger(base_row)["triggered"] is False

    bt_2509_beat = {
        "is_baseline": False,
        "u_sat": 35,
        "full": {"cagr_pct": 14.20, "mdd_pct": 7.70, "sharpe": 1.21, "pos_years": "6/6"},
    }
    assert "beats_bt2509_cagr_sharpe" in h35a.evaluate_h35a_redteam_trigger(bt_2509_beat)["reasons"]

    u0_beat = {
        "is_baseline": False,
        "u_sat": 0,
        "full": {"cagr_pct": 10.60, "mdd_pct": 5.80, "sharpe": 1.05, "pos_years": "6/6"},
    }
    assert "pure1800_1050_6of6" in h35a.evaluate_h35a_redteam_trigger(u0_beat)["reasons"]


def test_dual_5d_wave_routes_model28_batching_and_flags() -> None:
    routes = wave.build_route_specs()
    wave.validate_route_specs(routes)
    assert wave.DEFAULT_MODEL_ID == 28
    assert wave.DEFAULT_MODEL_API_NAME == "gpt-5.6-luna"
    assert wave.DEFAULT_MAX_TOTAL_COST == "10.00"
    assert wave.DEFAULT_ARENA_6_ID == 6
    assert wave.DEFAULT_ARENA_7_ID == 7
    assert wave.DEFAULT_ARENA_6_MAX_TURNOVER == 0.048
    assert wave.DEFAULT_ARENA_7_MAX_TURNOVER == 0.060

    for b in (1, 2):
        sub = [r for r in routes if r["batch"] == b]
        assert len(sub) == 4
        assert sum(1 for r in sub if r["arena_id"] == 6) == 2
        assert sum(1 for r in sub if r["arena_id"] == 7) == 2

    for r in routes:
        argv = wave.build_propose_command(r)
        assert argv[argv.index("--model-id") + 1] == "28"
        assert argv[argv.index("--reasoning-effort") + 1] == "low"
        assert argv[argv.index("--max-rounds") + 1] == "25"
        assert argv[argv.index("--batch-size") + 1] == "8"
        assert argv[argv.index("--max-candidates") + 1] == "200"
        assert argv[argv.index("--max-total-cost") + 1] == "10.00"
        assert argv[argv.index("--min-corr-vol") + 1] == "-0.25"
        assert "--no-auto-flip" in argv
        assert "--max-two-sided-turnover" not in argv
        if r["arena_id"] == 6:
            assert argv[argv.index("--max-turnover") + 1] == "0.048"
            assert argv[argv.index("--min-corr-size") + 1] == "0.0"
        else:
            assert argv[argv.index("--max-turnover") + 1] == "0.060"
            assert argv[argv.index("--min-corr-size") + 1] == "-0.1"


def test_dual_5d_wave_idempotency_and_verify_batch_parser() -> None:
    routes = wave.build_route_specs()
    b1 = [r for r in routes if r["batch"] == 1]
    existing = [
        {
            "id": 901,
            "mining_arena_id": 6,
            "title": b1[0]["title"],
            "status": "approved",
            "job_progress": {"job_status": "failed"},
        }
    ]
    plan = wave.plan_idempotent_submissions(b1, existing)
    assert plan[0]["action"] == "SKIP_EXISTING_VERIFY_ONLY"
    assert plan[0]["existing_proposal_id"] == 901
    assert all(p["action"] == "SUBMIT_NEW" for p in plan[1:])

    good_prop = {
        "id": 902,
        "status": "approved",
        "job_id": 1001,
        "task_id": "1001",
        "requested_model_id": 28,
        "approved_model_id": 28,
        "effective_reasoning_effort": "low",
        "effective_auto_flip_sign": False,
        "max_candidates": 200,
        "effective_max_rounds": 25,
        "effective_batch_size": 8,
        "max_total_cost": "10.00",
        "total_cost_usd": 3.45,
        "job_progress": {
            "job_status": "completed",
            "rounds_completed": 25,
            "generated_candidates": 196,
            "accepted_count": 7,
            "stop_reason": "max_rounds",
        },
    }
    row = wave.evaluate_proposal_verification_row(
        b1[1], good_prop, arena_factors_meta={"total": 196, "accepted_count": 7, "rejected_count": 189}
    )
    assert row["verdict"] == "PASS"
    assert row["settled_cost_usd"] == 3.45
    assert row["issues"] == []

    bad_cost = {**good_prop, "total_cost_usd": 12.50}
    row_bad = wave.evaluate_proposal_verification_row(b1[1], bad_cost)
    assert row_bad["verdict"] == "CHECK_REQUIRED"
    assert any("cost_exceeded_cap" in x for x in row_bad["issues"])


def test_committed_snapshot_and_report_sanitized() -> None:
    if not RESULTS_JSON.is_file():
        pytest.skip("Snapshot JSON not exported yet")
    data = json.loads(RESULTS_JSON.read_text(encoding="utf-8"))
    h35a.assert_no_forbidden_keys_or_oos(data)
    assert data["blind_state_guards"]["study_24"]["seg2_status"] == "LOCKED"
    assert data["blind_state_guards"]["study_26"]["seg2_status"] == "LOCKED"
    assert data["blind_state_guards"]["study_27"]["seg2_status"] == "LOCKED"
    assert data["arena_1_to_6_zero_drift_verified"] is True
    assert data["arena_7"]["id"] == 7
    assert data["arena_7"]["universe"] == "000852.SH"
    assert data["pr254_summary"]["passed"] == data["pr254_summary"]["total"]
    assert data["pr254_summary"]["max_prod_diff_yuan"] <= 0.01
    assert data["study_24_overlap_audit"]["zero_child_overlap_count"] == 0
    assert len(data["study_27_backtests"]) == 4
    assert len(data["study_24_dualpool_cm3_runs"]) == 16
    assert data["data_latest_date_verified"] is True

    if REPORT_MD.is_file():
        txt = REPORT_MD.read_text(encoding="utf-8")
        assert "行业历史时点口径待核" in txt
        assert "Study 27" in txt
        assert "Arena 7" in txt
        assert "gpt-5.6-luna" in txt or "--model-id 28" in txt
