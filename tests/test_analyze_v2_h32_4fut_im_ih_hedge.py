"""Offline unit tests for scripts/analyze_v2_h32_4fut_im_ih_hedge.py (zero network)."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import analyze_v2_h32_4fut_im_ih_hedge as h32


def test_fut_mult_4prod_exact() -> None:
    assert h32.fut_mult_4prod("IH2208.CCFX") == 300.0
    assert h32.fut_mult_4prod("IF2409.CCFX") == 300.0
    assert h32.fut_mult_4prod("IC2306.CCFX") == 200.0
    assert h32.fut_mult_4prod("IM2412.CCFX") == 200.0
    with pytest.raises(ValueError, match="Unsupported futures symbol prefix"):
        h32.fut_mult_4prod("TL2412.CCFX")


def test_cli_builder_8515_8020_u0_and_3leg() -> None:
    g0_cmd = h32.build_h32_backtest_command(study=24, spec=h32.G0_SPEC)
    assert "ridgeford_abs_v2_4fut" in g0_cmd
    assert "stock:85000000" in g0_cmd
    assert "index_futures:15000000" in g0_cmd
    assert "enable_ih=0" in g0_cmd
    assert "enable_im=0" in g0_cmd
    assert "pre_im_cap_mode=0" in g0_cmd
    assert "fut_min_share_bps=1250" in g0_cmd
    assert "satellite_max_pct=35" in g0_cmd
    assert "--future-slippage-ticks" in g0_cmd

    u0_spec = h32.ALL_H32_SPECS["f4_m0_u0_h80_8020"]
    u0_cmd = h32.build_h32_backtest_command(study=24, spec=u0_spec)
    assert "stock:80000000" in u0_cmd
    assert "index_futures:20000000" in u0_cmd
    assert "enable_ih=1" in u0_cmd
    assert "enable_im=1" in u0_cmd
    assert "fut_min_share_bps=1600" in u0_cmd
    assert "satellite_max_pct=0" in u0_cmd

    leg3_spec = h32.ALL_H32_SPECS["f4_3leg_m0_u20_h80_8020"]
    leg3_cmd = h32.build_h32_backtest_command(study=24, spec=leg3_spec)
    assert "alpha_c=70808" in leg3_cmd
    assert "alpha_b_weight_pct=45" in leg3_cmd
    assert "alpha_c_weight_pct=25" in leg3_cmd


def test_parse_4fut_logs_both_legacy_and_4fut() -> None:
    sample = (
        "[2024-12-31 Finish INFO] v2_pre_buckets: days=1455, w_300=25.25%, w_500=41.44%, w_other=33.31%\n"
        "[2024-12-31 Finish INFO] v2_4fut_buckets_eod: days=1455, w_50=8.10%, w_300_ex50=17.15%, w_500=30.00%, w_1000=26.50%, w_other=18.25%\n"
        "[2024-12-31 Finish INFO] v2_pre_hedge: mode=CONSTITUENT_MATCHED, roll=FIXED_D_MINUS, days=1455, mean_if=12.00%, mean_ic=20.00%, if_share_of_short=25.00%, if_days=100.0%, if_flips=0, mean_b_if=0.950, mean_b_ic=0.910, mean_net_exp=30.00%, mean_mu=32.00%, peak_mu=45.00%, dd_act=0, dd_days=0, xfer_fut=10, xfer_stk=5\n"
        "[2024-12-31 Finish INFO] v2_4fut_hedge: im_tradable_days=592, mean_ih=6.00%, mean_if=12.00%, mean_ic=20.00%, mean_im=10.00%, lots_ih=7.50, lots_if=9.00, lots_ic=15.00, lots_im=8.25, share_ih=12.50%, share_if=25.00%, share_ic=41.67%, share_im=20.83%, b_ih=0.940, b_if=0.950, b_ic=0.910, b_im=0.980\n"
        "[2024-12-31 Finish INFO] v2_4fut_rolls: ih_rolls=72/d0=0/td=4.90/vs=0.120%, if_rolls=72/d0=0/td=4.90/vs=0.200%, ic_rolls=72/d0=0/td=4.90/vs=0.300%, im_rolls=29/d0=0/td=4.95/vs=0.150%, non_dom_fallbacks=0\n"
        "[2024-12-31 Finish INFO] v2_4fut_pnl_exact: fut_ih_wan=-100.00, fut_if_wan=-200.00, fut_ic_wan=-300.00, fut_im_wan=-150.00, spot_ih_wan=-80.00, spot_if_wan=-150.00, spot_ic_wan=-180.00, spot_im_wan=-90.00, drag_ih_wan=-20.00, drag_if_wan=-50.00, drag_ic_wan=-120.00, drag_im_wan=-60.00, ann_drag_ih_pct=-0.030%, ann_drag_if_pct=-0.080%, ann_drag_ic_pct=-0.200%, ann_drag_im_pct=-0.100%, short_drag_ih_pct=-0.500%, short_drag_if_pct=-0.800%, short_drag_ic_pct=-1.200%, short_drag_im_pct=-1.500%"
    )
    parsed = h32.parse_4fut_logs(sample)
    assert parsed["buckets_eod"]["w_50_pct"] == 8.10
    assert parsed["buckets_eod"]["w_1000_pct"] == 26.50
    assert parsed["hedge_4fut"]["im_tradable_days"] == 592
    assert parsed["hedge_4fut"]["share_pct"]["IM"] == 20.83
    assert parsed["rolls_4fut"]["IM"]["rolls"] == 29
    assert parsed["pnl_4fut"]["short_drag_pct"]["IH"] == -0.500
    assert parsed["pnl_4fut"]["short_drag_pct"]["IM"] == -1.500


def test_reconstruct_4fut_daily_ledger_and_pr254_closure() -> None:
    # Synthetic 3-day test exercising all 4 products with exact multipliers (IH/IF=300, IC/IM=200)
    dates = ["2024-07-22", "2024-07-23", "2024-07-24"]
    curve = [
        {"trade_date": dates[0], "total_equity": 100_000_000.0, "margin_used": 0.0, "daily_return": 0.0},
        {"trade_date": dates[1], "total_equity": 100_000_000.0, "margin_used": 0.0, "daily_return": 0.0},
        {"trade_date": dates[2], "total_equity": 100_000_000.0, "margin_used": 0.0, "daily_return": 0.0},
    ]
    trades = [
        {"trade_date": dates[0], "security_id": "IH2408.CCFX", "side": "Sell", "qty": 1, "price": 2500.0, "commission": 10.0, "realized_pnl": None},
        {"trade_date": dates[0], "security_id": "IM2408.CCFX", "side": "Sell", "qty": 2, "price": 5000.0, "commission": 20.0, "realized_pnl": None},
        {"trade_date": dates[2], "security_id": "IH2408.CCFX", "side": "Buy", "qty": 1, "price": 2480.0, "commission": 10.0, "realized_pnl": 5980.0},
        {"trade_date": dates[2], "security_id": "IM2408.CCFX", "side": "Buy", "qty": 2, "price": 5010.0, "commission": 20.0, "realized_pnl": -4040.0},
    ]
    pos = pd.DataFrame(
        [
            {"trade_date": dates[0], "security_id": "IH2408.CCFX", "qty": -1, "close_price": 2495.0, "avg_cost": 2500.0, "market_value": 0.0},
            {"trade_date": dates[0], "security_id": "IM2408.CCFX", "qty": -2, "close_price": 5005.0, "avg_cost": 5000.0, "market_value": 0.0},
            {"trade_date": dates[1], "security_id": "IH2408.CCFX", "qty": -1, "close_price": 2490.0, "avg_cost": 2500.0, "market_value": 0.0},
            {"trade_date": dates[1], "security_id": "IM2408.CCFX", "qty": -2, "close_price": 4990.0, "avg_cost": 5000.0, "market_value": 0.0},
        ]
    )
    idx_rows = []
    for p, idx_code in h32.PROD_TO_INDEX.items():
        base = {"IH": 2500.0, "IF": 3500.0, "IC": 5500.0, "IM": 5000.0}[p]
        for i, d in enumerate(dates):
            idx_rows.append(
                {
                    "index_id": idx_code,
                    "trade_date": d,
                    "pre_close": base,
                    "open": base + i * 5.0,
                    "close": base + i * 10.0,
                }
            )
    idx_df = pd.DataFrame(idx_rows)
    exp = {
        "equity_curve": curve,
        "trades": trades,
        "summary": {"config": {"initial_cash": 100_000_000.0}},
    }

    ledger = h32.reconstruct_4fut_daily_ledger(exp, pos, idx_df)
    # IH: sold 1 @ 2500, bought 1 @ 2480 -> +20 * 300 - 20 = +5980
    assert math.isclose(float(ledger["fut_pnl_IH"].sum()), 5980.0, abs_tol=1e-6)
    # IM: sold 2 @ 5000, bought 2 @ 5010 -> -10 * 2 * 200 - 40 = -4040
    assert math.isclose(float(ledger["fut_pnl_IM"].sum()), -4040.0, abs_tol=1e-6)
    assert math.isclose(float(ledger["fut_pnl_IF"].sum()), 0.0, abs_tol=1e-6)
    assert math.isclose(float(ledger["fut_pnl_IC"].sum()), 0.0, abs_tol=1e-6)

    closure = h32.audit_4fut_pr254_closure(9999, exp, pos, ledger)
    assert closure["status"] == "PASS"
    assert closure["closed_fut_trades"] == 2
    assert closure["max_diff_by_prod_yuan"]["IH"] == 0.0
    assert closure["max_diff_by_prod_yuan"]["IM"] == 0.0
    assert abs(closure["delta_nav_residual_bps"]) < 1e-9


def test_five_bucket_attribution_mutual_exclusion_and_closure() -> None:
    dates = ["2024-07-22", "2024-07-23", "2024-07-24"]
    pit_rows = [
        ("2024-07-01", "000016.SH", "600519.SH"),
        ("2024-07-01", "000300.SH", "600519.SH"),  # overlap -> must stay in B_50
        ("2024-07-01", "000300.SH", "000001.SZ"),
        ("2024-07-01", "000905.SH", "000002.SZ"),
        ("2024-07-01", "000852.SH", "002405.SZ"),
    ]
    pit_df = pd.DataFrame(pit_rows, columns=["update_date", "index_code", "security_id"])
    # 5 stocks held evenly across 5 buckets, each starts at 1,000,000 MV and moves by +10,000 on d1 and d2
    syms = ["600519.SH", "000001.SZ", "000002.SZ", "002405.SZ", "300999.SZ"]
    pos_rows = []
    for di, d in enumerate(dates):
        for s in syms:
            mv = 1_000_000.0 + di * 10_000.0
            pos_rows.append(
                {
                    "trade_date": d,
                    "security_id": s,
                    "qty": 1000.0,
                    "avg_cost": 1000.0,
                    "close_price": mv / 1000.0,
                    "market_value": mv,
                }
            )
    pos = pd.DataFrame(pos_rows)
    curve = [
        {"trade_date": dates[0], "total_equity": 10_000_000.0, "market_value": 5_000_000.0, "margin_used": 0.0, "daily_return": 0.0},
        {"trade_date": dates[1], "total_equity": 10_050_000.0, "market_value": 5_050_000.0, "margin_used": 0.0, "daily_return": 0.005},
        {"trade_date": dates[2], "total_equity": 10_100_000.0, "market_value": 5_100_000.0, "margin_used": 0.0, "daily_return": 0.00497512},
    ]
    exp = {"equity_curve": curve, "trades": []}
    ledger = pd.DataFrame(
        {
            "trade_date": dates,
            "lots_IH": [0.0, 0.0, 0.0],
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
    rec = {"telemetry": {"stock_net_wan": 10.0}}
    res = h32.compute_five_bucket_attribution(
        1, exp, pos, rec, pit_df, "synthetic", ledger, {"buckets_eod": None}
    )
    assert abs(res["closure_err_wan"]) < 1e-6
    for b in h32.BUCKETS_5:
        assert math.isclose(res["recon_eod_weights_full_pct"][b], 20.0, abs_tol=1e-6)
    by_b = {r["bucket"]: r for r in res["full"]["buckets"]}
    for b in h32.BUCKETS_5:
        assert math.isclose(by_b[b]["stock_pnl_wan"], 2.0, abs_tol=1e-6)


def test_g0_parity_and_redteam_trigger_and_oos_guard() -> None:
    base = {
        "metrics": {"cagr": 0.1211, "max_drawdown": 0.0899},
        "final_equity": 193_604_442.84,
        "config": {"initial_cash": 100_000_000.0},
    }
    ok = h32.check_g0_parity(base, base)
    assert ok["passed"] is True
    assert ok["cagr_diff_bps"] == 0.0

    bad = {
        "metrics": {"cagr": 0.121105, "max_drawdown": 0.0899},
        "final_equity": 193_604_442.84,
        "config": {"initial_cash": 100_000_000.0},
    }
    assert h32.check_g0_parity(bad, base)["passed"] is False

    hit = h32.evaluate_h32_redteam_trigger(
        {"is_baseline": False, "full": {"cagr_pct": 12.6, "mdd_pct": 9.2, "sharpe": 1.09, "pos_years": "6/6"}}
    )
    assert hit["triggered"] is True
    assert hit["beats_bt2365"] is True

    miss = h32.evaluate_h32_redteam_trigger(
        {"is_baseline": False, "full": {"cagr_pct": 12.2, "mdd_pct": 9.2, "sharpe": 1.08, "pos_years": "6/6"}}
    )
    assert miss["triggered"] is False

    with pytest.raises(AssertionError, match="OOS FIREWALL VIOLATION"):
        h32.compute_window_metrics_from_curve([], start="2025-01-02", end="2025-02-01")


def test_dual_window_metrics_and_short_drag_normalization() -> None:
    # 252 trading days at +0.05% daily -> ~13.42% CAGR, 0% MDD
    ec = [
        {"trade_date": f"2023-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}", "daily_return": 0.0005}
        for i in range(252)
    ]
    m = h32.compute_window_metrics_from_curve(ec, start="2023-01-01", end="2023-12-28", rf=0.02)
    assert m["days"] == 252
    assert math.isclose(m["cagr_pct"], (1.0005**252 - 1.0) * 100.0, abs_tol=0.02)
    assert m["mdd_pct"] == 0.0
    assert m["yearly_pct"]["2023"] > 13.0

    # Short drag normalization: -500k drag over 252 days with 10M notional -> -5.0% per 100% short
    ledger = pd.DataFrame(
        {
            "trade_date": [f"2023-01-{i+1:02d}" for i in range(252)],
            "total_equity": [100_000_000.0] * 252,
            "lots_IH": [0.0] * 252,
            "lots_IF": [10.0] * 252,
            "lots_IC": [0.0] * 252,
            "lots_IM": [0.0] * 252,
            "notional_IH": [0.0] * 252,
            "notional_IF": [10_000_000.0] * 252,
            "notional_IC": [0.0] * 252,
            "notional_IM": [0.0] * 252,
            "fut_pnl_IH": [0.0] * 252,
            "fut_pnl_IF": [-500_000.0 / 252.0] * 252,
            "fut_pnl_IC": [0.0] * 252,
            "fut_pnl_IM": [0.0] * 252,
            "spot_pnl_IH": [0.0] * 252,
            "spot_pnl_IF": [0.0] * 252,
            "spot_pnl_IC": [0.0] * 252,
            "spot_pnl_IM": [0.0] * 252,
            "drag_IH": [0.0] * 252,
            "drag_IF": [-500_000.0 / 252.0] * 252,
            "drag_IC": [0.0] * 252,
            "drag_IM": [0.0] * 252,
            "comm_IH": [0.0] * 252,
            "comm_IF": [0.0] * 252,
            "comm_IC": [0.0] * 252,
            "comm_IM": [0.0] * 252,
            "fut_pnl_total": [-500_000.0 / 252.0] * 252,
            "spot_pnl_total": [0.0] * 252,
            "drag_total": [-500_000.0 / 252.0] * 252,
        }
    )
    summary = h32.summarize_4fut_drag_window(ledger, start="2023-01-01", end="2023-01-99")
    assert math.isclose(summary["products"]["IF"]["ann_drag_eq_pct"], -0.5, abs_tol=1e-3)
    assert math.isclose(summary["products"]["IF"]["ann_drag_per_100pct_short_pct"], -5.0, abs_tol=1e-3)
