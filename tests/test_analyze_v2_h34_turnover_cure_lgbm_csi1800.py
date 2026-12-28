"""Offline unit tests for scripts/analyze_v2_h34_turnover_cure_lgbm_csi1800.py (zero network)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import analyze_v2_h34_turnover_cure_lgbm_csi1800 as h34


def _mock_p1_factor_ids() -> dict[str, int]:
    return {
        "s24_flow_to08_raw": 90001,
        "s24_flow_to08_ema5": 90002,
        "s24_fund_ema5": 90003,
        "s24_intra_ema5": 90004,
        "s24_all800_ema5": 90005,
        "s24_lgbm50yi_csi800_d3_ema5": 90006,
        "s24_lgbm50yi_accfund_d3_ema5": 90007,
        "s24_lgbm50yi_multi_d3_ema5": 90008,
        "s24_lgbm_all_multi_d3_ema5": 90009,
    }


def test_phase1_combine_specs_and_overrides() -> None:
    assert len(h34.PHASE1_COMBINE_SPECS) == 9
    linear_specs = [s for s in h34.PHASE1_COMBINE_SPECS if s["model_type"] == "equal_rank"]
    lgbm_specs = [s for s in h34.PHASE1_COMBINE_SPECS if s["model_type"] == "lgbm"]
    assert len(linear_specs) == 5
    assert len(lgbm_specs) == 4

    raw_ov = h34.build_combine_overrides(h34.PHASE1_COMBINE_MAP["s24_flow_to08_raw"])
    assert raw_ov["label_horizon"] == 5
    assert "signal_ema_halflife" not in raw_ov
    assert raw_ov["post_neutralize"]["strength"] == 0.50

    ema_ov = h34.build_combine_overrides(h34.PHASE1_COMBINE_MAP["s24_fund_ema5"])
    assert ema_ov["signal_ema_halflife"] == 5.0
    assert ema_ov["post_neutralize"]["strength"] == 0.15

    filt_ov = h34.build_combine_overrides(h34.PHASE1_COMBINE_MAP["s24_lgbm50yi_csi800_d3_ema5"])
    assert filt_ov["sample_filter"]["min_circ_cap_yi"] == 50.0
    assert filt_ov["predict_scope"] == "all"
    assert filt_ov["lgbm"]["max_depth"] == 3
    assert filt_ov["lgbm"]["num_leaves"] == 7
    assert filt_ov["lgbm"]["min_data_in_leaf"] == 100
    assert filt_ov["lgbm"]["lambda_l2"] == 5.0
    assert filt_ov["signal_ema_halflife"] == 5.0

    retry_ov = h34.build_combine_overrides(
        h34.PHASE1_COMBINE_MAP["s24_lgbm50yi_multi_d3_ema5"],
        predict_scope_override="filtered",
    )
    assert retry_ov["predict_scope"] == "filtered"

    ctrl_ov = h34.build_combine_overrides(h34.PHASE1_COMBINE_MAP["s24_lgbm_all_multi_d3_ema5"])
    assert "sample_filter" not in ctrl_ov
    assert "predict_scope" not in ctrl_ov


def test_select_best_lgbm50yi_filters_concentrated_models() -> None:
    rows = [
        {
            "key": "s24_lgbm50yi_csi800_d3_ema5",
            "status": "completed",
            "metrics": {"ir": 3.0, "top5_ir_5d": 2.0, "top10_ir_5d": 2.0, "top5_5d_pct": 12.0, "cvol": -0.20},
            "gain_concentration": {"top1_gain_share": 0.45},  # rejected (>0.35)
        },
        {
            "key": "s24_lgbm50yi_accfund_d3_ema5",
            "status": "completed",
            "metrics": {"ir": 2.4, "top5_ir_5d": 1.3, "top10_ir_5d": 1.2, "top5_5d_pct": 10.0, "cvol": -0.21},
            "gain_concentration": {"top1_gain_share": 0.18},
        },
        {
            "key": "s24_lgbm50yi_multi_d3_ema5",
            "status": "completed",
            "metrics": {"ir": 2.7, "top5_ir_5d": 1.5, "top10_ir_5d": 1.4, "top5_5d_pct": 11.5, "cvol": -0.22},
            "gain_concentration": {"top1_gain_share": 0.21},
        },
        {
            "key": "s24_lgbm_all_multi_d3_ema5",
            "status": "completed",
            "metrics": {"ir": 9.9, "top5_ir_5d": 9.9, "top10_ir_5d": 9.9, "top5_5d_pct": 99.0, "cvol": -0.10},
            "gain_concentration": {"top1_gain_share": 0.10},  # ignored (control)
        },
    ]
    assert h34.select_best_lgbm50yi(rows) == "s24_lgbm50yi_multi_d3_ema5"


def test_matrix_counts_cli_builder_and_redteam_param_preservation() -> None:
    specs = h34.build_h34_matrix_specs(_mock_p1_factor_ids(), "s24_lgbm50yi_multi_d3_ema5")
    assert len(specs) == 30
    keys = [s["key"] for s in specs]
    assert len(keys) == len(set(keys))

    by_prong: dict[str, int] = {}
    for s in specs:
        by_prong[s["prong"]] = by_prong.get(s["prong"], 0) + 1
    assert by_prong == {"A": 15, "B": 9, "C": 6}

    by_key = {s["key"]: s for s in specs}

    # Sweet-spot specs (MV h45 + CM3 U35 h60 x2)
    cmd_mv45 = h34.build_h34_backtest_command(study=24, spec=by_key["pa_p3eq_b450_d15__mv_h45"])
    assert "58" in cmd_mv45 and "hedge_ratio_pct=45" in cmd_mv45 and "hold_buffer_k=450" in cmd_mv45
    cmd_cm60 = h34.build_h34_backtest_command(study=24, spec=by_key["pa_p3eq_b450_d15__cm3_u35_h60"])
    assert "59" in cmd_cm60 and "hedge_ratio_pct=60" in cmd_cm60 and "enable_ih=0" in cmd_cm60 and "enable_im=1" in cmd_cm60

    # Prong A MV b600/d25 (build_id=58, no enable_im/enable_ih)
    cmd_a = h34.build_h34_backtest_command(study=24, spec=by_key["pa_p3eq_b600_d25__mv_h40"])
    assert "ridgeford_abs_v2_pre" in cmd_a
    assert "58" in cmd_a
    assert "hold_buffer_k=600" in cmd_a
    assert "deadband_bps=25" in cmd_a
    assert not any("enable_im=" in x or "enable_ih=" in x or "pre_im_cap_mode=" in x for x in cmd_a)

    # Prong B pure800 blend uses s24_lgbm50yi_csi800_d3_ema5 (90006)
    cmd_b = h34.build_h34_backtest_command(study=24, spec=by_key["pb_ens_pure800_lgbm__cm3_u35_h70"])
    assert "ridgeford_abs_v2_4fut" in cmd_b
    assert "59" in cmd_b
    assert "alpha_c=90006" in cmd_b
    assert "alpha_b_weight_pct=30" in cmd_b
    assert "alpha_c_weight_pct=35" in cmd_b
    assert "hold_buffer_k=450" in cmd_b
    assert "deadband_bps=15" in cmd_b
    assert "enable_ih=0" in cmd_b and "enable_im=1" in cmd_b and "pre_im_cap_mode=0" in cmd_b

    # Prong C pure CSI1800 U_sat=0
    cmd_c = h34.build_h34_backtest_command(study=24, spec=by_key["pc_cur__cm3_u0_h70_8020"])
    assert "59" in cmd_c
    assert "satellite_max_pct=0" in cmd_c
    assert "hold_buffer_k=400" in cmd_c
    assert "deadband_bps=15" in cmd_c
    assert "enable_ih=0" in cmd_c and "enable_im=1" in cmd_c and "pre_im_cap_mode=0" in cmd_c
    assert "stock:80000000" in cmd_c and "index_futures:20000000" in cmd_c
    assert "fut_min_share_bps=1600" in cmd_c

    # Red-Team preserves candidate hold_buffer_k and deadband_bps
    jobs, fixed = h34.build_redteam_jobs(24, "pa_p3eq_b600_d25__mv_h40", by_key["pa_p3eq_b600_d25__mv_h40"], 9999)
    assert len(jobs) == 7
    assert fixed == {"100m_r1": 9999}
    for _, jcmd in jobs:
        assert "hold_buffer_k=600" in jcmd
        assert "deadband_bps=25" in jcmd


def test_redteam_trigger_and_max2_selection() -> None:
    def _row(key: str, fam: str, cagr: float, mdd: float, shp: float, to: float, pos: str = "6/6", base: bool = False) -> dict:
        r = {
            "key": key,
            "is_baseline": base,
            "regime_family": fam,
            "stock_ann_to": to,
            "full": {"cagr_pct": cagr, "mdd_pct": mdd, "sharpe": shp, "pos_years": pos},
        }
        r["redteam_trigger"] = h34.evaluate_h34_redteam_trigger(r)
        return r

    r_base = _row("base", "MV", 16.0, 9.0, 1.30, 4.0, base=True)
    r_t1_best = _row("t1_best", "MV", 15.6, 10.5, 1.18, 5.2)
    r_t1_low = _row("t1_low", "MV", 15.1, 11.0, 1.15, 7.0)
    r_t2_best = _row("t2_best", "MV", 14.5, 9.2, 1.21, 5.0)
    r_t3_best = _row("t3_best", "CM3", 13.9, 8.8, 1.14, 4.8)
    r_fail_to = _row("fail_to", "MV", 14.2, 9.0, 1.25, 6.8)  # fails <=6.2x

    assert not r_base["redteam_trigger"]["triggered"]
    assert r_t1_best["redteam_trigger"]["breakthrough_15_12"]
    assert r_t1_best["redteam_trigger"]["sharpe_lowto"]
    assert not r_fail_to["redteam_trigger"]["triggered"]
    assert r_t3_best["redteam_trigger"]["cm3_record"]

    # t1_best wins T1; t2_best wins T2 (sharpe 1.21 > 1.18); capped at 2 so t3 excluded
    sel = h34.select_h34_redteam_candidates([r_base, r_t1_low, r_t1_best, r_t2_best, r_t3_best, r_fail_to])
    assert sel == ["t1_best", "t2_best"]


def test_frozen_ids_and_redteam_grids_populated() -> None:
    assert h34.FROZEN_UNION_SET_ID == 137
    assert len(h34.FROZEN_COMBINE_IDS) == 9
    assert len(h34.FROZEN_FACTOR_IDS) == 9
    assert h34.FROZEN_BEST_LGBM50YI_KEY == "s24_lgbm50yi_accfund_d3_ema5"
    assert len(h34.FROZEN_BT_IDS) == 30
    assert h34.FROZEN_BT_IDS["pa_p3eq_b450_d15__mv_h45"] == 2522
    assert h34.FROZEN_BT_IDS["pa_p3eq_b450_d15__cm3_u35_h60"] == 2526
    assert h34.FROZEN_BT_IDS["pa_p3to08_b450_d15__cm3_u35_h60"] == 2529
    assert len(h34.FROZEN_REDTEAM_GRIDS) == 6
    expected_cells = {
        "50m_r1", "100m_r1", "200m_r1", "200m_r3a",
        "300m_r3a", "100m_25bps_r1", "100m_3t_r1", "worst_200m_25bps_3t_r3a",
    }
    non_center: list[int] = []
    for rk, grid in h34.FROZEN_REDTEAM_GRIDS.items():
        assert set(grid.keys()) == expected_cells, f"{rk} incomplete"
        non_center.extend(v for c, v in grid.items() if c != "100m_r1")
    assert len(non_center) == 42 and len(set(non_center)) == 42
    assert h34.FROZEN_REDTEAM_DEFERRAL["status"] == "RESOLVED_COMPLETED"
    h34.assert_no_forbidden_keys_or_oos(h34.FROZEN_REDTEAM_DEFERRAL)


def test_sanitizer_rejects_forbidden_keys_and_oos_dates() -> None:
    clean = {"experiment": "H34", "period_end": "2024-12-31", "metrics": {"ir": 2.1}}
    h34.assert_no_forbidden_keys_or_oos(clean)

    with pytest.raises(AssertionError, match="eval"):
        h34.assert_no_forbidden_keys_or_oos({"nested": [{"eval": {"fee_bps": 15}}]})
    with pytest.raises(AssertionError, match="evals"):
        h34.assert_no_forbidden_keys_or_oos({"evals": []})
    leaked_oos = {"note": "bad date 2025-01-02"}  # firewall-guard-marker
    with pytest.raises(AssertionError, match="2025-01-02"):
        h34.assert_no_forbidden_keys_or_oos(leaked_oos)
    leaked_oos_ts = {"ts": "2026-12-28T00:00:00Z"}  # firewall-guard-marker
    with pytest.raises(AssertionError, match="2026-12-28"):
        h34.assert_no_forbidden_keys_or_oos(leaked_oos_ts)
