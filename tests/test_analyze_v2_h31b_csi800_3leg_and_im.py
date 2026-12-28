"""Offline unit tests for scripts/analyze_v2_h31b_csi800_3leg_and_im.py (zero network)."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import analyze_v2_h31b_csi800_3leg_and_im as h31b


def test_matrix_counts_and_signal_definitions() -> None:
    assert len(h31b.BASELINE_SPECS) == 7
    assert len(h31b.SIGNAL_SPECS) == 8
    assert len(h31b.PRIMARY_SPECS) == 22
    assert len(h31b.MV_H50_CANDIDATE_SPECS) == 4
    keys = [s["key"] for s in h31b.PRIMARY_SPECS]
    assert len(keys) == len(set(keys))

    by_block: dict[str, int] = {}
    for s in h31b.PRIMARY_SPECS:
        by_block[s["block"]] = by_block.get(s["block"], 0) + 1
    assert by_block == {
        "CM2_U35_K80": 6,
        "CM2_U35_K120": 2,
        "CM2_U0_K80": 2,
        "CM3_U35_H70_K80": 5,
        "CM3_U35_H80_K80": 3,
        "MV_H40_K80": 4,
    }
    p1 = h31b.SIGNAL_SPECS["P1_all"]
    assert p1["alpha"] == 72091
    assert p1["alpha_b"] is None
    assert p1["alpha_c"] is None
    assert p1["wb"] == 0 and p1["wc"] == 0


def test_cli_builder_cm2_cm3_mv_single_slot_and_r3a() -> None:
    # CM2 P1_all single-slot on v2_pre (build_id=58), NO enable_ih/enable_im/pre_im_cap_mode
    cm2_p1 = h31b.ALL_H31B_SPECS["cm2_u35_k80__p1_all"]
    cmd = h31b.build_h31b_backtest_command(study=24, spec=cm2_p1)
    assert "ridgeford_abs_v2_pre" in cmd
    assert "58" in cmd
    assert "alpha=72091" in cmd
    assert not any(x.startswith("alpha_b=") for x in cmd)
    assert not any(x.startswith("alpha_c=") for x in cmd)
    assert "top_k=80" in cmd
    assert "hold_buffer_k=250" in cmd
    assert "stock:85000000" in cmd
    assert "index_futures:15000000" in cmd
    assert "fut_min_share_bps=1250" in cmd
    assert not any("enable_ih=" in x or "enable_im=" in x or "pre_im_cap_mode=" in x for x in cmd)

    # CM2 k=120 / 350 and CM2 U0 80/20
    cm2_120 = h31b.ALL_H31B_SPECS["cm2_u35_k120__p3_eq"]
    cmd120 = h31b.build_h31b_backtest_command(study=24, spec=cm2_120)
    assert "top_k=120" in cmd120
    assert "hold_buffer_k=350" in cmd120
    assert "alpha=72089" in cmd120 and "alpha_b=72079" in cmd120 and "alpha_c=72090" in cmd120
    assert "alpha_b_weight_pct=33" in cmd120 and "alpha_c_weight_pct=33" in cmd120

    cm2_u0 = h31b.ALL_H31B_SPECS["cm2_u0_k80__p3_eq"]
    cmd_u0 = h31b.build_h31b_backtest_command(study=24, spec=cm2_u0)
    assert "satellite_max_pct=0" in cmd_u0
    assert "stock:80000000" in cmd_u0 and "index_futures:20000000" in cmd_u0
    assert "fut_min_share_bps=1600" in cmd_u0

    # CM3 (build_id=59, enable_ih=0, enable_im=1, pre_im_cap_mode=0)
    cm3 = h31b.ALL_H31B_SPECS["cm3_u35_h70_k80__h3_all"]
    cmd_cm3 = h31b.build_h31b_backtest_command(study=24, spec=cm3)
    assert "ridgeford_abs_v2_4fut" in cmd_cm3
    assert "59" in cmd_cm3
    assert "enable_ih=0" in cmd_cm3
    assert "enable_im=1" in cmd_cm3
    assert "pre_im_cap_mode=0" in cmd_cm3
    assert "hedge_ratio_pct=70" in cmd_cm3
    assert "alpha_c=72091" in cmd_cm3 and "alpha_b_weight_pct=45" in cmd_cm3 and "alpha_c_weight_pct=25" in cmd_cm3

    # MV h=40
    mv = h31b.ALL_H31B_SPECS["mv_h40_k80__h3_flow"]
    cmd_mv = h31b.build_h31b_backtest_command(study=24, spec=mv)
    assert "hedge_mode=SHRUNK_MINVAR" in cmd_mv
    assert "satellite_max_pct=-1" in cmd_mv
    assert "hedge_ratio_pct=40" in cmd_mv

    # Red-Team R3a uses STAGGERED D-4 (roll_lead_days=4, roll_split_days=3)
    jobs, fixed = h31b.build_redteam_jobs(24, "mv_h40_k80__h3_all", 9999)
    assert fixed == {"100m_r1": 9999}
    assert len(jobs) == 7
    jmap = dict(jobs)
    assert "roll_policy=STAGGERED" in jmap["mv_h40_k80__h3_all__200m_r3a"]
    assert "roll_lead_days=4" in jmap["mv_h40_k80__h3_all__200m_r3a"]
    assert "roll_split_days=3" in jmap["mv_h40_k80__h3_all__200m_r3a"]
    assert "roll_lead_days=4" in jmap["mv_h40_k80__h3_all__worst_200m_25bps_3t_r3a"]


def test_select_top2_mv_h40_signals() -> None:
    distinct_rows = [
        {"signal": "P3_eq", "pos_years": "6/6", "sharpe": 1.15, "cagr_pct": 14.5, "calmar": 1.25},
        {"signal": "P1_all", "pos_years": "6/6", "sharpe": 1.10, "cagr_pct": 15.2, "calmar": 1.28},
        {"signal": "H3_flow", "pos_years": "6/6", "sharpe": 1.08, "cagr_pct": 14.1, "calmar": 1.20},
        {"signal": "H3_all", "pos_years": "5/6", "sharpe": 1.20, "cagr_pct": 16.0, "calmar": 1.30},
    ]
    assert h31b.select_top2_mv_h40_signals(distinct_rows) == ["P3_eq", "P1_all"]

    same_winner = [
        {"signal": "H3_all", "pos_years": "6/6", "sharpe": 1.18, "cagr_pct": 15.5, "calmar": 1.32},
        {"signal": "H3_flow", "pos_years": "6/6", "sharpe": 1.13, "cagr_pct": 14.9, "calmar": 1.27},
        {"signal": "P3_eq", "pos_years": "6/6", "sharpe": 1.09, "cagr_pct": 14.2, "calmar": 1.21},
        {"signal": "P1_all", "pos_years": "6/6", "sharpe": 1.05, "cagr_pct": 13.8, "calmar": 1.19},
    ]
    assert h31b.select_top2_mv_h40_signals(same_winner) == ["H3_all", "H3_flow"]


def test_redteam_triggers_boundaries() -> None:
    def mk(fam: str, cagr: float, mdd: float, shp: float, pos: str = "6/6") -> dict:
        return {
            "is_baseline": False,
            "regime_family": fam,
            "full": {"cagr_pct": cagr, "mdd_pct": mdd, "sharpe": shp, "pos_years": pos},
        }

    assert h31b.evaluate_h31b_redteam_trigger(mk("MV", 15.0, 12.0, 1.10))["breakthrough_15_12"] is True
    assert h31b.evaluate_h31b_redteam_trigger(mk("MV", 15.0, 12.01, 1.10))["triggered"] is False
    assert h31b.evaluate_h31b_redteam_trigger(mk("CM2", 12.51, 9.8, 1.05))["cm2_record"] is True
    assert h31b.evaluate_h31b_redteam_trigger(mk("CM2", 12.50, 9.8, 1.05))["triggered"] is False
    assert h31b.evaluate_h31b_redteam_trigger(mk("CM3", 13.31, 9.9, 1.08))["cm3_record"] is True
    assert h31b.evaluate_h31b_redteam_trigger(mk("CM3", 13.30, 9.9, 1.08))["triggered"] is False
    assert h31b.evaluate_h31b_redteam_trigger(mk("MV", 13.9, 10.1, 1.141))["sharpe_record"] is True
    assert h31b.evaluate_h31b_redteam_trigger(mk("MV", 13.9, 10.1, 1.140))["triggered"] is False


def test_rt_g5_roll_extraction_both_v2_pre_and_v2_4fut() -> None:
    leg_parsed = {
        "rolls_4fut": None,
        "legacy": {"ic_vol_share_pct": 0.312, "ic_rolls": 72, "ic_d0": 1, "non_dom_fallbacks": 0},
    }
    m_leg = h31b.extract_roll_metrics_for_rt_g5(leg_parsed)
    assert m_leg["source"] == "legacy_v2_pre"
    assert m_leg["max_ic_im_vol_share_pct"] == 0.312
    assert math.isclose(m_leg["max_d0_pct"], 1 / 72 * 100.0, abs_tol=0.01)

    f4_parsed = {
        "rolls_4fut": {
            "IC": {"rolls": 72, "d0": 1, "vol_share_pct": 0.25},
            "IM": {"rolls": 29, "d0": 1, "vol_share_pct": 0.41},
        },
        "legacy": {"non_dom_fallbacks": 0},
    }
    m_f4 = h31b.extract_roll_metrics_for_rt_g5(f4_parsed)
    assert m_f4["source"] == "rolls_4fut"
    assert m_f4["max_ic_im_vol_share_pct"] == 0.41
    assert math.isclose(m_f4["max_d0_pct"], 1 / 29 * 100.0, abs_tol=0.01)


def test_dual_3_5_bucket_attribution_closure_and_oos_guard() -> None:
    dates = ["2024-07-22", "2024-07-23", "2024-07-24"]
    pit_df = pd.DataFrame(
        [
            ("2024-07-01", "000016.SH", "600519.SH"),
            ("2024-07-01", "000300.SH", "600519.SH"),
            ("2024-07-01", "000300.SH", "000001.SZ"),
            ("2024-07-01", "000905.SH", "000002.SZ"),
            ("2024-07-01", "000852.SH", "002405.SZ"),
        ],
        columns=["update_date", "index_code", "security_id"],
    )
    syms = ["600519.SH", "000001.SZ", "000002.SZ", "002405.SZ", "300999.SZ"]
    pos_rows = [
        {
            "trade_date": d,
            "security_id": s,
            "qty": 1000.0,
            "avg_cost": 1000.0,
            "close_price": (1_000_000.0 + di * 10_000.0) / 1000.0,
            "market_value": 1_000_000.0 + di * 10_000.0,
        }
        for di, d in enumerate(dates)
        for s in syms
    ]
    pos = pd.DataFrame(pos_rows)
    curve = [
        {"trade_date": dates[0], "total_equity": 10_000_000.0, "market_value": 5_000_000.0, "daily_return": 0.0},
        {"trade_date": dates[1], "total_equity": 10_050_000.0, "market_value": 5_050_000.0, "daily_return": 0.005},
        {"trade_date": dates[2], "total_equity": 10_100_000.0, "market_value": 5_100_000.0, "daily_return": 0.00497512},
    ]
    exp = {"equity_curve": curve, "trades": []}
    ledger = pd.DataFrame(
        {
            "trade_date": dates,
            "lots_IH": [0.0, 0.0, 0.0],
            "lots_IM": [0.0, 0.0, 0.0],
            "fut_pnl_IH": [0.0, 0.0, 0.0],
            "spot_pnl_IH": [0.0, 0.0, 0.0],
            "drag_IH": [0.0, 0.0, 0.0],
            "fut_pnl_IF": [0.0, 0.0, 0.0],
            "spot_pnl_IF": [0.0, 0.0, 0.0],
            "drag_IF": [0.0, 0.0, 0.0],
            "fut_pnl_IC": [0.0, 0.0, 0.0],
            "spot_pnl_IC": [0.0, 0.0, 0.0],
            "drag_IC": [0.0, 0.0, 0.0],
            "fut_pnl_IM": [0.0, 0.0, 0.0],
            "spot_pnl_IM": [0.0, 0.0, 0.0],
            "drag_IM": [0.0, 0.0, 0.0],
            "fut_pnl_total": [0.0, 0.0, 0.0],
            "spot_pnl_total": [0.0, 0.0, 0.0],
            "drag_total": [0.0, 0.0, 0.0],
        }
    )
    res = h31b.compute_dual_3_5_bucket_attribution(
        1, exp, pos, {"telemetry": {"stock_net_wan": 10.0}}, pit_df, "synthetic", ledger, {"buckets_eod": None}
    )
    assert abs(res["closure_err_wan"]) < 1e-6
    b3 = {r["bucket"]: r for r in res["three_bucket"]["full"]["buckets"]}
    assert math.isclose(b3["300"]["stock_pnl_wan"], 4.0, abs_tol=1e-6)
    assert math.isclose(b3["500"]["stock_pnl_wan"], 2.0, abs_tol=1e-6)
    assert math.isclose(b3["csi800_core"]["stock_pnl_wan"], 6.0, abs_tol=1e-6)
    assert math.isclose(b3["non_800"]["stock_pnl_wan"], 4.0, abs_tol=1e-6)

    # OOS firewall check (synthetic post-cutoff date must be rejected by assert_oos_clean)
    oos_pit = pd.DataFrame(
        [("2025-01-02", "000300.SH", "600519.SH")],  # OOS firewall guard fixture
        columns=["update_date", "index_code", "security_id"],
    )
    with pytest.raises(AssertionError, match="OOS"):
        h31b.compute_dual_3_5_bucket_attribution(
            1, exp, pos, {"telemetry": {"stock_net_wan": 10.0}}, oos_pit, "synthetic", ledger, {"buckets_eod": None}
        )
