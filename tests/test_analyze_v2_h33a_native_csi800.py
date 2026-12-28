"""Unit tests for H33a native CSI 800 parallel study runner and sanitizer."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import analyze_v2_h33a_native_csi800 as h33a


def _valid_study_payload(
    *,
    study_id: int = 26,
    universe: str = "000906.SH",
    fee_bps: float = 15.0,
    holdout_policy: str = "rolling_continuation",
    ignore_watermark: bool = False,
    is_default: bool = False,
    cur_seq: int = 1,
    seg2_unlocked_at: str | None = None,
) -> dict:
    return {
        "study": {
            "id": study_id,
            "name": "ridgeford_abs_v2_csi800",
            "universe": universe,
            "benchmark": "H00300.CSI",
            "neutralize": "sector_size",
            "fee_bps": fee_bps,
            "exec_price": "open",
            "min_list_days": 60,
            "holdout_policy": holdout_policy,
            "ignore_discovery_watermark": ignore_watermark,
            "is_default": is_default,
            "current_segment_seq": cur_seq,
            "segments": [
                {"seq": 1, "start_date": "2018-01-02", "end_date": "2024-12-31", "unlocked_at": "2026-12-27T17:28:47Z"},
                {"seq": 2, "start_date": "2025-01-02", "end_date": None, "unlocked_at": seg2_unlocked_at},
            ],
        }
    }


def test_validate_native_study_payload_accepts_locked_csi800() -> None:
    guard = h33a.validate_native_study_payload(_valid_study_payload(), 26)
    assert guard["universe"] == "000906.SH"
    assert guard["fee_bps"] == 15.0
    assert guard["seg2_status"] == "LOCKED"
    assert guard["is_default"] is False


@pytest.mark.parametrize(
    "kwargs",
    [
        {"universe": "all-stock"},
        {"fee_bps": 0.0},
        {"holdout_policy": "frozen_last_fold"},
        {"ignore_watermark": True},
        {"is_default": True},
        {"cur_seq": 2},
        {"seg2_unlocked_at": "2026-12-28T00:00:00Z"},
    ],
)
def test_validate_native_study_payload_rejects_violations(kwargs: dict) -> None:
    with pytest.raises(AssertionError):
        h33a.validate_native_study_payload(_valid_study_payload(**kwargs), 26)


def test_rolling_factor_set_specs_exclude_manual_and_omit_cost() -> None:
    expected_to = {
        "csi800_nat_r5d_fund_to06": 0.06,
        "csi800_nat_r5d_flow_to08": 0.08,
        "csi800_nat_r5d_intra_to08": 0.08,
        "csi800_nat_r5d_intra_to10": 0.10,
        "csi800_nat_r5d_all_to08": 0.08,
    }
    for name, exp_to in expected_to.items():
        spec = h33a.build_rolling_factor_set_spec(name, parent_set_id=101)
        assert spec["exclude_sources"] == ["manual"]
        assert "round_trip_cost_bps" not in spec
        assert spec["max_two_sided_turnover"] == exp_to
        assert spec["max_abs_corr_vol"] == 0.25
        assert spec["rolling"]["eval_horizon"] == 5
        assert spec["rolling"]["auto_import_global"] is False
        assert spec["max_discovery_end_date"] == "2024-12-31"


def test_combine_overrides_ema5_and_gain_share_sorting() -> None:
    ov_ema = h33a.build_combine_overrides("nat_all_eq_ema5")
    assert ov_ema["label_horizon"] == 5
    assert ov_ema["signal_ema_halflife"] == 5.0
    assert ov_ema["post_neutralize"]["strength"] == 0.50
    assert "lgbm" not in ov_ema

    ov_sh = h33a.build_combine_overrides("nat_all_lgbm_shallow")
    assert ov_sh["signal_ema_halflife"] == 5.0
    assert ov_sh["lgbm"]["max_depth"] == 3
    assert ov_sh["lgbm"]["num_leaves"] == 7
    assert ov_sh["lgbm"]["min_data_in_leaf"] == 100
    assert ov_sh["lgbm"]["learning_rate"] == 0.04
    assert ov_sh["lgbm"]["num_boost_round"] == 60
    assert ov_sh["lgbm"]["lambda_l2"] == 5.0

    # Ensure sorting is by `gain_share`, NOT raw per-fold `gain`.
    fi = [
        {"factor_id": 1, "name": "f_high_raw_low_share", "gain": 999.0, "gain_share": 0.05, "split_share": 0.04, "active_folds": 1, "total_folds": 80},
        {"factor_id": 2, "name": "f_top1", "gain": 120.0, "gain_share": 0.35, "split_share": 0.30, "active_folds": 70, "total_folds": 80},
        {"factor_id": 3, "name": "f_2", "gain": 100.0, "gain_share": 0.20, "split_share": 0.20, "active_folds": 60, "total_folds": 80},
        {"factor_id": 4, "name": "f_3", "gain": 90.0, "gain_share": 0.15, "split_share": 0.15, "active_folds": 50, "total_folds": 80},
        {"factor_id": 5, "name": "f_4", "gain": 80.0, "gain_share": 0.15, "split_share": 0.15, "active_folds": 45, "total_folds": 80},
        {"factor_id": 6, "name": "f_5", "gain": 70.0, "gain_share": 0.10, "split_share": 0.16, "active_folds": 40, "total_folds": 80},
    ]
    gc = h33a.extract_gain_concentration(fi)
    assert gc["top1_gain_share"] == 0.35
    assert gc["top5_gain_share"] == 0.95
    assert gc["top5_features"][0]["factor_id"] == 2
    assert gc["sum_gain_share"] == 1.0


def test_backtest_command_builder_regimes_turnover_and_slots() -> None:
    fmap = {k: 80000 + i for i, k in enumerate(h33a.COMBINE_DEFS)}
    cmd_h80 = h33a.build_h33a_backtest_command(
        study=26,
        run_name="test_h80",
        combo_key="N_all_lgbm",
        regime_key="cm_h80_k80",
        factor_id_map=fmap,
    )
    assert "stock:80000000" in cmd_h80
    assert "index_futures:20000000" in cmd_h80
    assert "fut_min_share_bps=1600" in cmd_h80
    assert "satellite_max_pct=0" in cmd_h80
    assert "hedge_mode=CONSTITUENT_MATCHED" in cmd_h80
    assert "top_k=80" in cmd_h80
    assert "hold_buffer_k=250" in cmd_h80
    assert "rebalance_days=5" in cmd_h80
    assert "deadband_bps=15" in cmd_h80
    assert not any(tok.startswith("alpha_b=") for tok in cmd_h80)

    cmd_lowto = h33a.build_h33a_backtest_command(
        study=26,
        run_name="test_lowto",
        combo_key="N_3leg_eq34_ema5",
        regime_key="mv_h50_k80_lowto",
        factor_id_map=fmap,
        slippage_bps=25,
    )
    assert "stock:85000000" in cmd_lowto
    assert "index_futures:15000000" in cmd_lowto
    assert "fut_min_share_bps=1250" in cmd_lowto
    assert "hedge_mode=SHRUNK_MINVAR" in cmd_lowto
    assert "hedge_ratio_pct=50" in cmd_lowto
    assert "rebalance_days=10" in cmd_lowto
    assert "hold_buffer_k=350" in cmd_lowto
    assert "deadband_bps=25" in cmd_lowto
    assert "alpha_b_weight_pct=33" in cmd_lowto
    assert "alpha_c_weight_pct=33" in cmd_lowto
    assert "25" in cmd_lowto


def test_slippage_slope_per_5bps() -> None:
    assert h33a.compute_slippage_slope_per_5bps(10.0, 8.82) == -0.59
    assert h33a.compute_slippage_slope_per_5bps(10.0, 9.40) == -0.3


def test_assert_sanitized_snapshot_blocks_eval_keys_and_oos_dates() -> None:
    h33a.assert_sanitized_snapshot({"signal_metrics": {"ir": 1.2, "period_end": "2024-12-31"}})
    with pytest.raises(AssertionError, match="FORBIDDEN KEY"):
        h33a.assert_sanitized_snapshot({"nested": [{"eval": {"ir": 1.0}}]})
    with pytest.raises(AssertionError, match="FORBIDDEN KEY"):
        h33a.assert_sanitized_snapshot({"a": {"evals": []}})
    with pytest.raises(AssertionError, match="FORBIDDEN KEY"):
        h33a.assert_sanitized_snapshot({"Eval": {}})
    with pytest.raises(AssertionError, match=">=2025 DATE"):
        h33a.assert_sanitized_snapshot({"note": "leaked 2025-01-02 row"})


def test_committed_snapshot_if_present_is_clean() -> None:
    snap = Path(__file__).resolve().parents[1] / "docs/experiments/v2-h33a-native-csi800-study-and-lgbm-results.json"
    if snap.is_file():
        data = json.loads(snap.read_text(encoding="utf-8"))
        h33a.assert_sanitized_snapshot(data)
