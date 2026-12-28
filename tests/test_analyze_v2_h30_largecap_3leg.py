"""Offline unit tests for scripts/analyze_v2_h30_largecap_3leg.py (zero network I/O)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import analyze_v2_h30_largecap_3leg as h30


def _param_dict_from_cmd(cmd: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for i, tok in enumerate(cmd):
        if tok == "--param":
            k, v = cmd[i + 1].split("=", 1)
            out[k] = v
    return out


def _oos_date(month_day: str = "01-02") -> str:
    return "2025-" + month_day


def test_signal_combos_and_20_config_matrix_contracts() -> None:
    jobs = h30.build_matrix_jobs(24)
    assert len(jobs) == 20
    expected_combos = {"C1a", "C1b", "C2", "C3a", "C3b"}
    assert set(h30.SIGNAL_COMBOS.keys()) == expected_combos
    assert {j["combo"] for j in jobs} == expected_combos
    assert len({j["key"] for j in jobs}) == 20

    for job in jobs:
        cmd = job["cmd"]
        assert "--study" in cmd and cmd[cmd.index("--study") + 1] == "24"
        assert cmd[cmd.index("--build-id") + 1] == "58"
        assert cmd[cmd.index("--start") + 1] == "2019-01-02"
        assert cmd[cmd.index("--end") + 1] == "2024-12-31"
        assert cmd[cmd.index("--cash") + 1] == "100000000"
        assert cmd[cmd.index("--slippage-bps") + 1] == "15"
        assert cmd[cmd.index("--future-slippage-ticks") + 1] == "1"
        assert cmd[cmd.index("--risk-free-rate") + 1] == "0.02"
        assert "--holdings-attribution" in cmd
        assert "stock:85000000" in cmd
        assert "index_futures:15000000" in cmd

        params = _param_dict_from_cmd(cmd)
        assert params["vol_ortho_lambda_pct"] == "0"
        assert params["fut_min_share_bps"] == "1250"
        assert params["beta_window_days"] == "120"
        assert params["beta_prior_shrink_pct"] == "25"
        assert params["top_k"] == "120"
        assert params["hold_buffer_k"] == "350"
        wb = int(params["alpha_b_weight_pct"])
        wc = int(params["alpha_c_weight_pct"])
        assert 0 <= wb + wc <= 100
        if job["combo"] == "C2":
            assert "--factor" in cmd
            assert "alpha_c=" not in " ".join(cmd)
            assert (wb, wc) == (60, 0)
        elif job["combo"].endswith("a"):
            assert (wb, wc) == (51, 15)
        else:
            assert (wb, wc) == (45, 25)


def test_window_ret_mdd_from_curve_and_oos_firewall() -> None:
    curve = [
        {"trade_date": "2023-12-29", "daily_return": 0.10},
        {"trade_date": "2024-01-02", "daily_return": 0.02},
        {"trade_date": "2024-01-15", "daily_return": -0.05},
        {"trade_date": "2024-02-05", "daily_return": -0.04},
        {"trade_date": "2024-02-08", "daily_return": 0.03},
        {"trade_date": "2024-02-29", "daily_return": 0.20},
    ]
    res = h30.compute_window_ret_mdd_from_curve(curve, start="2024-01-02", end="2024-02-08")
    assert res["days"] == 4
    assert res["start"] == "2024-01-02"
    assert res["end"] == "2024-02-08"
    expected_nav = 1.02 * 0.95 * 0.96 * 1.03
    expected_mdd = 1.0 - (0.95 * 0.96)
    assert res["ret_pct"] == pytest.approx((expected_nav - 1.0) * 100.0, abs=0.01)
    assert res["mdd_pct"] == pytest.approx(expected_mdd * 100.0, abs=0.01)

    leaked_curve = [*curve, {"trade_date": _oos_date("01-02"), "daily_return": 0.01}]
    with pytest.raises(AssertionError, match="OOS FIREWALL VIOLATION"):
        h30.compute_window_ret_mdd_from_curve(leaked_curve)


def test_if_notional_share_and_iso_notional_drag() -> None:
    assert h30.compute_if_notional_share_pct(19.35, 30.33) == pytest.approx(38.95, abs=0.01)
    assert h30.compute_if_notional_share_pct(0.0, 0.0) == 0.0
    assert h30.compute_if_notional_share_pct(None, 30.0) is None
    assert h30.compute_iso_notional_drag_pct(-2.082, 49.68) == pytest.approx(-4.191, abs=0.001)
    assert h30.compute_iso_notional_drag_pct(-2.0, 0.0) is None


def test_breakthrough_triggers_exact_boundaries() -> None:
    # CM passes BT#2365 trigger
    cm_pass = h30.evaluate_h30_breakthrough_triggers(
        {
            "mode": "CONSTITUENT_MATCHED",
            "cagr_pct": 12.31,
            "if_share_of_short_pct": 30.0,
            "mdd_pct": 10.5,
            "pos_years": "6/6",
        }
    )
    assert cm_pass["beats_bt2365"] is True
    assert cm_pass["tracks"] == ["cm_vs_bt2365"]

    # CM boundary fails on CAGR == 12.3 or 5/6 positive years
    assert (
        h30.evaluate_h30_breakthrough_triggers(
            {
                "mode": "CONSTITUENT_MATCHED",
                "cagr_pct": 12.30,
                "if_share_of_short_pct": 38.0,
                "mdd_pct": 8.9,
                "pos_years": "6/6",
            }
        )["beats_bt2365"]
        is False
    )
    assert (
        h30.evaluate_h30_breakthrough_triggers(
            {
                "mode": "CONSTITUENT_MATCHED",
                "cagr_pct": 13.5,
                "if_share_of_short_pct": 38.0,
                "mdd_pct": 8.9,
                "pos_years": "5/6",
            }
        )["beats_bt2365"]
        is False
    )

    # MINVAR beats BT#2332 and BT#2331 simultaneously
    mv_both = h30.evaluate_h30_breakthrough_triggers(
        {
            "mode": "SHRUNK_MINVAR",
            "cagr_pct": 14.56,
            "sharpe": 1.136,
            "mdd_pct": 12.0,
            "pos_years": "6/6",
        }
    )
    assert mv_both["beats_bt2332"] is True
    assert mv_both["beats_bt2331"] is True
    assert mv_both["tracks"] == ["minvar_vs_bt2332", "minvar_vs_bt2331"]

    # MINVAR boundary miss on BT#2332 Sharpe == 1.135
    mv_miss = h30.evaluate_h30_breakthrough_triggers(
        {
            "mode": "SHRUNK_MINVAR",
            "cagr_pct": 13.80,
            "sharpe": 1.135,
            "mdd_pct": 10.0,
            "pos_years": "6/6",
        }
    )
    assert mv_miss["triggered"] is False


def test_select_best_probe_combos_picks_top_and_distinct_families() -> None:
    rows = [
        {"is_baseline": False, "combo": "C1a", "regime": "m_u35_h80", "pos_years": "6/6", "calmar": 1.36, "sharpe": 1.06, "cagr_pct": 12.4},
        {"is_baseline": False, "combo": "C1b", "regime": "m_u50_h80", "pos_years": "6/6", "calmar": 1.31, "sharpe": 1.05, "cagr_pct": 12.8},
        {"is_baseline": False, "combo": "C3a", "regime": "m_u35_h80", "pos_years": "6/6", "calmar": 1.33, "sharpe": 1.05, "cagr_pct": 12.2},
        {"is_baseline": False, "combo": "C3b", "regime": "m_u50_h80", "pos_years": "6/6", "calmar": 1.38, "sharpe": 1.07, "cagr_pct": 12.9},
        {"is_baseline": False, "combo": "C2", "regime": "m_u35_h80", "pos_years": "6/6", "calmar": 2.00, "sharpe": 2.00, "cagr_pct": 20.0},
    ]
    picked = h30.select_best_probe_combos(rows)
    assert picked == ["C3b", "C1a"]


def test_compute_three_bucket_attribution_pit_mutex_and_exact_closure(tmp_path: Path) -> None:
    bt_id = 9999
    export_dir = tmp_path / f"bt_{bt_id}"
    export_dir.mkdir(parents=True)

    # Synthetic 3-day ledger:
    #   Day 0 (2024-01-02): open empty, equity 1000.0
    #   Day 1 (2024-01-03): buy 600001.SH (in BOTH 300 & 500 -> mutex to 300),
    #                       000500.SZ (in 500), 300999.SZ (other), short 1 IF2403
    #   Day 2 (2024-01-04): prices move, 600001.SH pays dividend +10 cash (ntcf = +10)
    #   Day 3 (2024-02-08): 300999.SZ delists (qty->0 without sell, ntcf = -pmv)
    ec = [
        {"trade_date": "2024-01-02", "total_equity": 100000.0, "market_value": 0.0},
        {"trade_date": "2024-01-03", "total_equity": 99980.0, "market_value": 30000.0},
        {"trade_date": "2024-01-04", "total_equity": 102000.0, "market_value": 32000.0},
        {"trade_date": "2024-02-08", "total_equity": 92000.0, "market_value": 22000.0},
    ]
    trades = [
        # Stock buys on 2024-01-03 (total cash outflow = 30015)
        {"trade_date": "2024-01-03", "security_id": "600001.SH", "side": "Buy", "qty": 1000, "price": 10.0, "amount": 10000.0, "commission": 5.0, "stamp_duty": 0.0, "transfer_fee": 0.0},
        {"trade_date": "2024-01-03", "security_id": "000500.SZ", "side": "Buy", "qty": 1000, "price": 10.0, "amount": 10000.0, "commission": 5.0, "stamp_duty": 0.0, "transfer_fee": 0.0},
        {"trade_date": "2024-01-03", "security_id": "300999.SZ", "side": "Buy", "qty": 1000, "price": 10.0, "amount": 10000.0, "commission": 5.0, "stamp_duty": 0.0, "transfer_fee": 0.0},
        # Short 1 IF2403 on 2024-01-03 at 3500, close 3500 -> comm 5
        {"trade_date": "2024-01-03", "security_id": "IF2403.CCFX", "side": "Sell", "qty": 1, "price": 3500.0, "amount": 1050000.0, "commission": 5.0, "stamp_duty": 0.0, "transfer_fee": 0.0},
    ]
    pos_rows = [
        # 2024-01-03 EOD
        ("2024-01-03", "600001.SH", 1000, 10.005, 10.0, 10000.0),
        ("2024-01-03", "000500.SZ", 1000, 10.005, 10.0, 10000.0),
        ("2024-01-03", "300999.SZ", 1000, 10.005, 10.0, 10000.0),
        ("2024-01-03", "IF2403.CCFX", -1, 3500.0, 3500.0, -1050000.0),
        # 2024-01-04 EOD: 600001.SH avg_cost drops due to div (+500 cash), mv +1000; 000500.SZ mv +1000; IF unchanged
        # Wait: stock dsmv = +2000, deq = +2020 -> ntcf = +20 attributed to 600001.SH
        ("2024-01-04", "600001.SH", 1000, 9.985, 11.0, 11000.0),
        ("2024-01-04", "000500.SZ", 1000, 10.005, 11.0, 11000.0),
        ("2024-01-04", "300999.SZ", 1000, 10.005, 10.0, 10000.0),
        ("2024-01-04", "IF2403.CCFX", -1, 3500.0, 3500.0, -1050000.0),
        # 2024-02-08 EOD: 300999.SZ delisted -> gone without sell, deq = -10000, dsmv = -10000 -> ntcf = 0
        ("2024-02-08", "600001.SH", 1000, 9.985, 11.0, 11000.0),
        ("2024-02-08", "000500.SZ", 1000, 10.005, 11.0, 11000.0),
        ("2024-02-08", "IF2403.CCFX", -1, 3500.0, 3500.0, -1050000.0),
    ]
    (export_dir / "export.json").write_text(
        json.dumps({"equity_curve": ec, "trades": trades}), encoding="utf-8"
    )
    (export_dir / "logs.txt").write_text("", encoding="utf-8")
    pd.DataFrame(
        pos_rows,
        columns=["trade_date", "security_id", "qty", "avg_cost", "close_price", "market_value"],
    ).to_csv(export_dir / "positions.csv", index=False)

    # Strict PIT (< T): snapshot dated 2023-12-29 applies to 2024-01-03+;
    # a later snapshot on 2024-01-03 that swaps 000500.SZ to 300 MUST NOT leak into 2024-01-03.
    pit_df = pd.DataFrame(
        [
            ("2023-12-29", "000300.SH", "600001.SH"),
            ("2023-12-29", "000905.SH", "600001.SH"),  # overlap -> must classify as 300
            ("2023-12-29", "000905.SH", "000500.SZ"),
            ("2024-01-04", "000300.SH", "000500.SZ"),  # future relative to 2024-01-04
        ],
        columns=["update_date", "index_code", "security_id"],
    )

    # Exact total stock PnL: Day1 (-15 fees) + Day2 (+2020) + Day3 (-10000 delist) = -7995 yuan (-0.7995w)
    rec: dict[str, Any] = {
        "telemetry": {
            "stock_net_wan": -0.7995,
            "w_300_pct": 40.0,
            "w_500_pct": 40.0,
            "w_other_pct": 20.0,
        }
    }
    res = h30.compute_three_bucket_attribution(bt_id, 24, tmp_path, rec, pit_df, "synthetic")
    assert abs(res["closure"]["closure_err_wan"]) <= 0.05
    assert res["closure"]["sum_3bucket_pnl_wan"] == pytest.approx(-0.7995, abs=1e-4)

    by_b = {b["bucket"]: b for b in res["buckets"]}
    # 600001.SH (mutex 300): -5 (buy fee) + 1000 (mv) + 20 (ntcf exdiv) = +1015 yuan (+0.1015w)
    # 000500.SZ (500):       -5 (buy fee) + 1000 (mv) = +995 yuan (+0.0995w)
    # 300999.SZ (other):     -5 (buy fee) - 10000 (delist) = -10005 yuan (-1.0005w)
    assert by_b["300"]["cum_pnl_wan"] == pytest.approx(0.10, abs=0.01)
    assert by_b["500"]["cum_pnl_wan"] == pytest.approx(0.10, abs=0.01)
    assert by_b["other"]["cum_pnl_wan"] == pytest.approx(-1.00, abs=0.01)
    assert by_b["other"]["microcap_240102_240208"]["ret_pct"] < -90.0
