"""Offline unit tests for scripts/v2_eod_reconcile.py (zero live backtests)."""

from __future__ import annotations

import dataclasses
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import analyze_v2_backlog1 as bl1
import analyze_v2_stage1bc as s1bc
import v2_eod_reconcile as eod


# ---------------------------------------------------------------------------
# Synthetic Fixture Builders
# ---------------------------------------------------------------------------
def _make_pr254_audit(
    *,
    close_cov_pct: float = 100.0,
    nan_inf_count: int = 0,
    clean_max_diff: float = 0.0,
    fut_pass: bool = True,
    if_diff: float = 0.0,
    ic_diff: float = -0.000019,
    unbooked_delist_yuan: float = 0.0,
    delist_events: list[dict[str, Any]] | None = None,
    resid_yuan: float = -54.75,
    resid_bps: float = -0.005475,
) -> dict[str, Any]:
    return {
        "total_fills": 15800,
        "close_count": 6800,
        "close_non_null": 6800 if close_cov_pct == 100.0 else 6799,
        "close_coverage_pct": close_cov_pct,
        "nan_inf_count": nan_inf_count,
        "nav_closure": {
            "initial_capital": 100_000_000.0,
            "csv_4dp_rounding_proof": {
                "clean_closed_stock_max_abs_diff_yuan": clean_max_diff,
            },
        },
        "futures_leg_audit": {
            "pass": fut_pass,
            "legs": {
                "IF": {"total_diff": if_diff},
                "IC": {"total_diff": ic_diff},
            },
        },
        "delist_reconciliation": {
            "delist_events": delist_events or [],
            "total_unbooked_delist_pnl_yuan": unbooked_delist_yuan,
            "residual_after_delist_unround_yuan": resid_yuan,
            "residual_after_delist_unround_bps": resid_bps,
        },
    }


def _make_synthetic_bundle(
    *,
    dates: list[str] | None = None,
    stock_prices: dict[str, list[float]] | None = None,
    n_dummy_stocks: int = 120,
    peak_sector_weight: float = 0.175,
    eod_margin_used: float = 4_500_000.0,
    split: str = "85/15",
    roll_policy: str = "FIXED_D_MINUS",
    ic_vol_share_pct: float = 0.42,
    partial_fill_count: int = 0,
    total_rejected: int = 0,
    liquidation_count: int = 0,
) -> tuple[dict[str, Any], pd.DataFrame, str]:
    dates = dates or [
        "2024-06-03",
        "2024-06-04",
        "2024-06-05",
        "2024-06-06",
        "2024-06-07",
        "2024-06-11",
        "2024-06-12",
    ]
    is_80_20 = split == "80/20"
    stk_init = 80_000_000.0 if is_80_20 else 85_000_000.0
    fut_init = 20_000_000.0 if is_80_20 else 15_000_000.0

    ec = [
        {
            "trade_date": d,
            "total_equity": 100_000_000.0,
            "cash": 20_000_000.0,
            "market_value": 80_000_000.0,
            "margin_used": eod_margin_used,
        }
        for d in dates
    ]

    pos_rows: list[dict[str, Any]] = []
    special = stock_prices or {}
    total_syms = n_dummy_stocks + len(special)
    per_mv = 80_000_000.0 / total_syms
    per_w = per_mv / 100_000_000.0

    for idx_d, d in enumerate(dates):
        for i in range(n_dummy_stocks):
            sym = f"60{i:04d}.SH"
            px = round(10.0 + (i % 5) + 0.05 * idx_d, 2)
            pos_rows.append(
                {
                    "trade_date": d,
                    "security_id": sym,
                    "qty": int(per_mv / px),
                    "sellable_qty": int(per_mv / px),
                    "avg_cost": px,
                    "close_price": px,
                    "market_value": per_mv,
                    "weight": per_w,
                }
            )
        for sym, px_list in special.items():
            px = px_list[idx_d]
            pos_rows.append(
                {
                    "trade_date": d,
                    "security_id": sym,
                    "qty": int(per_mv / max(px, 0.1)),
                    "sellable_qty": int(per_mv / max(px, 0.1)),
                    "avg_cost": px_list[0],
                    "close_price": px,
                    "market_value": per_mv,
                    "weight": per_w,
                }
            )

    exp = {
        "summary": {
            "id": 9999,
            "name": "synthetic_bt",
            "initial_cash": 100_000_000.0,
            "strategy_build_id": 58,
            "liquidation_count": liquidation_count,
            "config": {
                "subportfolios": [
                    {"name": "stock", "initial_cash": stk_init},
                    {"name": "index_futures", "initial_cash": fut_init},
                ]
            },
            "params": {
                "hedge_ratio_pct": "60" if is_80_20 else "50",
                "fut_target_share_bps": "2000" if is_80_20 else "1500",
                "fut_min_share_bps": "1600" if is_80_20 else "1250",
                "fut_max_share_bps": "2500" if is_80_20 else "1900",
                "roll_policy": roll_policy,
            },
            "holdings_attribution": {
                "sector_coverage": 1.0,
                "peak_sector_weight": peak_sector_weight,
            },
            "metrics": {
                "total_fills": 10000,
                "reject_stats": {
                    "total_rejected": total_rejected,
                    "limit_down_blocked": 0,
                    "limit_up_blocked": 0,
                    "suspended": 0,
                    "partial_fill_count": partial_fill_count,
                },
                "yearly": [
                    {
                        "year": 2024,
                        "reject_stats": {"partial_fill_count": partial_fill_count},
                    }
                ],
            },
        },
        "equity_curve": ec,
        "trades": [
            {
                "trade_date": dates[0],
                "security_id": "600000.SH",
                "side": "Buy",
                "qty": 1000,
                "price": 10.0,
                "amount": 10000.0,
                "commission": 3.0,
                "stamp_duty": 0.0,
                "transfer_fee": 0.1,
                "slippage_cost": 15.0,
                "realized_pnl": None,
            }
        ],
    }

    logs = (
        f"v2_pre_hedge: mode=SHRUNK_MINVAR roll={roll_policy} days=7 peak_mu=30.0% xfer_fut=0 xfer_stk=0\n"
        f"v2_pre_rolls: if_rolls=72 if_d0=1 if_mean_td=4.0 if_vol_share=0.10% "
        f"ic_rolls=72 ic_d0=1 ic_mean_td=4.0 ic_vol_share={ic_vol_share_pct:.3f}% non_dom_fallbacks=0\n"
    )
    return exp, pd.DataFrame(pos_rows), logs


# ---------------------------------------------------------------------------
# 1. RL1: Futures EOD Margin Utilization & Maintenance Coverage
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("split", "eod_mu", "cov", "expected"),
    [
        ("80/20", 54.99, 2.73, eod.STATUS_OK),
        ("80/20", 55.00, 2.72, eod.STATUS_WARNING),
        ("80/20", 64.99, 2.31, eod.STATUS_WARNING),
        ("80/20", 65.00, 2.30, eod.STATUS_CRITICAL),
        ("80/20", 75.00, 2.00, eod.STATUS_CRITICAL),
        ("85/15", 49.99, 3.00, eod.STATUS_OK),
        ("85/15", 50.00, 3.00, eod.STATUS_WARNING),
        ("85/15", 65.00, 2.31, eod.STATUS_CRITICAL),
        ("85/15", 40.00, 2.00, eod.STATUS_CRITICAL),  # low maint_cov alone triggers CRITICAL
    ],
)
def test_rl1_eod_margin_boundaries(split: str, eod_mu: float, cov: float, expected: str) -> None:
    res = eod.evaluate_rl1_fut_eod_margin(eod_mu_pct=eod_mu, maint_cov_x=cov, split=split)
    assert res["status"] == expected


# ---------------------------------------------------------------------------
# 2. RL2: Cross-Subportfolio Top-Up Frequency & 85% Cash Cap
# ---------------------------------------------------------------------------
def test_rl2_cash_transfer_boundaries() -> None:
    ok = eod.evaluate_rl2_cash_transfer(
        rolling_5d_to_fut_count=1,
        max_single_to_fut_pct_of_fut_init=25.0,
        max_consec_cash_cap_days=1,
    )
    assert ok["status"] == eod.STATUS_OK

    warn_5d = eod.evaluate_rl2_cash_transfer(
        rolling_5d_to_fut_count=2,
        max_single_to_fut_pct_of_fut_init=10.0,
        max_consec_cash_cap_days=0,
    )
    assert warn_5d["status"] == eod.STATUS_WARNING

    warn_single = eod.evaluate_rl2_cash_transfer(
        rolling_5d_to_fut_count=1,
        max_single_to_fut_pct_of_fut_init=25.01,
        max_consec_cash_cap_days=0,
    )
    assert warn_single["status"] == eod.STATUS_WARNING

    crit = eod.evaluate_rl2_cash_transfer(
        rolling_5d_to_fut_count=3,
        max_single_to_fut_pct_of_fut_init=30.0,
        max_consec_cash_cap_days=2,
    )
    assert crit["status"] == eod.STATUS_CRITICAL


# ---------------------------------------------------------------------------
# 3. RL3: IC Roll Market Volume Share & D-0 Delivery Clearance
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("policy", "ic_vol", "d0", "fb", "d0_open", "expected"),
    [
        ("STAGGERED", 0.449, 1.39, 0, 0, eod.STATUS_OK),
        ("STAGGERED", 0.450, 1.39, 0, 0, eod.STATUS_WARNING),
        ("STAGGERED", 0.500, 1.39, 0, 0, eod.STATUS_CRITICAL),
        ("FIXED_D_MINUS", 0.849, 2.00, 0, 0, eod.STATUS_OK),
        ("FIXED_D_MINUS", 0.850, 2.00, 0, 0, eod.STATUS_WARNING),
        ("FIXED_D_MINUS", 1.000, 2.00, 0, 0, eod.STATUS_CRITICAL),
        ("FIXED_D_MINUS", 0.300, 2.01, 0, 0, eod.STATUS_CRITICAL),
        ("STAGGERED", 0.250, 1.39, 1, 0, eod.STATUS_CRITICAL),
        ("STAGGERED", 0.250, 1.39, 0, 5, eod.STATUS_CRITICAL),
    ],
)
def test_rl3_ic_roll_and_d0_boundaries(
    policy: str, ic_vol: float, d0: float, fb: int, d0_open: int, expected: str
) -> None:
    res = eod.evaluate_rl3_ic_roll_and_d0(
        roll_policy=policy,
        ic_vol_share_pct=ic_vol,
        d0_roll_share_pct=d0,
        non_dom_fallbacks=fb,
        d0_open_residual_contracts=d0_open,
    )
    assert res["status"] == expected


# ---------------------------------------------------------------------------
# 4. RL4: Stock Partial Fill Rate & Non-Limit Rejections
# ---------------------------------------------------------------------------
def test_rl4_exec_partial_and_reject_boundaries() -> None:
    ok = eod.evaluate_rl4_exec_partial_and_reject(
        total_fills=15000,
        partial_fill_count=1,
        monthly_partial_fills=1,
        rolling_20d_partial_bps=20.0,
        non_limit_suspended_rejected=0,
        consec_partial_fill_days=1,
        liquidations=0,
    )
    assert ok["status"] == eod.STATUS_OK

    warn_m = eod.evaluate_rl4_exec_partial_and_reject(
        total_fills=15000,
        partial_fill_count=2,
        monthly_partial_fills=2,
        rolling_20d_partial_bps=5.0,
        non_limit_suspended_rejected=0,
    )
    assert warn_m["status"] == eod.STATUS_WARNING

    warn_bps = eod.evaluate_rl4_exec_partial_and_reject(
        total_fills=15000,
        partial_fill_count=1,
        monthly_partial_fills=1,
        rolling_20d_partial_bps=20.01,
        non_limit_suspended_rejected=0,
    )
    assert warn_bps["status"] == eod.STATUS_WARNING

    crit_rej = eod.evaluate_rl4_exec_partial_and_reject(
        total_fills=15000,
        partial_fill_count=0,
        monthly_partial_fills=0,
        rolling_20d_partial_bps=0.0,
        non_limit_suspended_rejected=1,
    )
    assert crit_rej["status"] == eod.STATUS_CRITICAL

    crit_consec = eod.evaluate_rl4_exec_partial_and_reject(
        total_fills=15000,
        partial_fill_count=2,
        monthly_partial_fills=2,
        rolling_20d_partial_bps=10.0,
        non_limit_suspended_rejected=0,
        consec_partial_fill_days=2,
    )
    assert crit_consec["status"] == eod.STATUS_CRITICAL

    crit_liq = eod.evaluate_rl4_exec_partial_and_reject(
        total_fills=15000,
        partial_fill_count=0,
        monthly_partial_fills=0,
        rolling_20d_partial_bps=0.0,
        non_limit_suspended_rejected=0,
        liquidations=1,
    )
    assert crit_liq["status"] == eod.STATUS_CRITICAL


# ---------------------------------------------------------------------------
# 5. RL5: Sector 20% Cap, Top-10, N_eff >= 110 & Single-Stock 300 bps
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("sec", "sec_days", "top10", "neff", "single", "expected"),
    [
        (18.99, 0, 12.49, 110.0, 3.00, eod.STATUS_OK),
        (19.00, 0, 9.50, 128.0, 0.90, eod.STATUS_WARNING),
        (20.10, 2, 9.50, 128.0, 0.90, eod.STATUS_WARNING),  # <= 2 days transient drift
        (20.10, 3, 9.50, 128.0, 0.90, eod.STATUS_CRITICAL),  # > 2 consecutive days
        (18.00, 0, 12.50, 128.0, 0.90, eod.STATUS_WARNING),
        (18.00, 0, 9.50, 109.9, 0.90, eod.STATUS_WARNING),
        (18.00, 0, 9.50, 128.0, 3.01, eod.STATUS_CRITICAL),  # > 300 bps single stock
    ],
)
def test_rl5_sector_and_concentration_boundaries(
    sec: float, sec_days: int, top10: float, neff: float, single: float, expected: str
) -> None:
    res = eod.evaluate_rl5_sector_and_concentration(
        peak_sector_weight_pct=sec,
        sector_over_20_consec_days=sec_days,
        top10_stk_pct=top10,
        n_eff=neff,
        max_single_nav_weight_pct=single,
    )
    assert res["status"] == expected


# ---------------------------------------------------------------------------
# 6. RL6: Low Price (<1.50 / <1.20), Suspension, Limit-Down & Delisting
# ---------------------------------------------------------------------------
def test_rl6_lockin_and_delisting_boundaries() -> None:
    ok = eod.evaluate_rl6_lockin_and_delisting(
        lt120_alerts=[], lt150_alerts=[], susp_alerts=[], limit_down_alerts=[], delist_events=[]
    )
    assert ok["status"] == eod.STATUS_OK

    warn_150 = eod.evaluate_rl6_lockin_and_delisting(
        lt120_alerts=[],
        lt150_alerts=[{"security_id": "600467.SH", "min_close_price": 1.38}],
        susp_alerts=[],
        limit_down_alerts=[],
        delist_events=[],
    )
    assert warn_150["status"] == eod.STATUS_WARNING

    warn_susp = eod.evaluate_rl6_lockin_and_delisting(
        lt120_alerts=[],
        lt150_alerts=[],
        susp_alerts=[{"security_id": "600575.SH", "susp_days": 5}],
        limit_down_alerts=[],
        delist_events=[],
    )
    assert warn_susp["status"] == eod.STATUS_WARNING

    warn_ld = eod.evaluate_rl6_lockin_and_delisting(
        lt120_alerts=[],
        lt150_alerts=[],
        susp_alerts=[],
        limit_down_alerts=[{"security_id": "600277.SH", "consec_limit_down_days": 2}],
        delist_events=[],
    )
    assert warn_ld["status"] == eod.STATUS_WARNING

    crit_120 = eod.evaluate_rl6_lockin_and_delisting(
        lt120_alerts=[{"security_id": "600811.SH", "min_close_price": 1.15}],
        lt150_alerts=[],
        susp_alerts=[],
        limit_down_alerts=[],
        delist_events=[],
    )
    assert crit_120["status"] == eod.STATUS_CRITICAL

    crit_delist = eod.evaluate_rl6_lockin_and_delisting(
        lt120_alerts=[],
        lt150_alerts=[],
        susp_alerts=[],
        limit_down_alerts=[],
        delist_events=[{"security_id": "000413.SZ", "delist_date": "2024-10-11"}],
    )
    assert crit_delist["status"] == eod.STATUS_CRITICAL

    crit_ext = eod.evaluate_rl6_lockin_and_delisting(
        lt120_alerts=[],
        lt150_alerts=[],
        susp_alerts=[],
        limit_down_alerts=[],
        delist_events=[],
        external_risk_alerts=["000413.SZ 未按期披露年报风险提示"],
    )
    assert crit_ext["status"] == eod.STATUS_CRITICAL


# ---------------------------------------------------------------------------
# 7. PR #254 Trade-Level Closure & Delisting Reconciliation
# ---------------------------------------------------------------------------
def test_pr254_closure_pass_with_delisting_reconcile_and_failures() -> None:
    delist_ev = [
        {
            "delist_date": "2024-10-11",
            "last_pos_date": "2024-10-10",
            "security_id": "000413.SZ",
            "qty": 747500,
            "last_mv_yuan": 276575.0,
            "unbooked_delist_pnl_yuan": -1071400.0,
        }
    ]
    ok = eod.evaluate_pr254_closure_pure(
        _make_pr254_audit(
            unbooked_delist_yuan=-1071400.0,
            delist_events=delist_ev,
            resid_yuan=-184.56,
            resid_bps=-0.018456,
        )
    )
    assert ok["status"] == eod.PR254_PASS
    assert ok["delist_events"][0]["security_id"] == "000413.SZ"
    assert "东旭光电" in ok["delist_events"][0]["name"]

    # Boundary: |resid_bps| == 0.05 passes, 0.050001 fails
    assert eod.evaluate_pr254_closure_pure(_make_pr254_audit(resid_bps=0.05))["status"] == eod.PR254_PASS
    fail_bps = eod.evaluate_pr254_closure_pure(_make_pr254_audit(resid_bps=-0.051))
    assert fail_bps["status"] == eod.PR254_FAIL

    # Coverage < 100%, NaN, clean diff > 0.0001, futures fail all fail
    assert eod.evaluate_pr254_closure_pure(_make_pr254_audit(close_cov_pct=99.98))["status"] == eod.PR254_FAIL
    assert eod.evaluate_pr254_closure_pure(_make_pr254_audit(nan_inf_count=1))["status"] == eod.PR254_FAIL
    assert eod.evaluate_pr254_closure_pure(_make_pr254_audit(clean_max_diff=0.01))["status"] == eod.PR254_FAIL
    assert eod.evaluate_pr254_closure_pure(_make_pr254_audit(fut_pass=False))["status"] == eod.PR254_FAIL


# ---------------------------------------------------------------------------
# 8. OOS Firewall Enforcement & Exit Code Semantics (0 / 1 / 2)
# ---------------------------------------------------------------------------
def test_oos_firewall_blocks_2025_as_of_and_exports() -> None:
    assert eod.assert_as_of_in_sample(None) is None
    assert eod.assert_as_of_in_sample("2024-12-31") == "2024-12-31"

    with pytest.raises(eod.OosFirewallViolation):
        eod.assert_as_of_in_sample("2025-01-01")
    with pytest.raises(eod.OosFirewallViolation):
        eod.assert_as_of_in_sample("2025-03-15")
    with pytest.raises(ValueError):
        eod.assert_as_of_in_sample("2024/12/31")

    exp, pos, _ = _make_synthetic_bundle(dates=["2024-12-31", "2025-01-02"])
    with pytest.raises(eod.OosFirewallViolation):
        eod.assert_export_in_sample(exp, pos, "synthetic_oos")


def test_cli_main_returns_exit_2_on_oos_as_of(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out_json = tmp_path / "oos_err.json"
    code = eod.main(["--bt-id", "2242", "--as-of", "2025-01-02", "--out-json", str(out_json)])
    assert code == eod.EXIT_CRITICAL
    err = capsys.readouterr().err
    assert "OOS_FIREWALL_VIOLATION" in err
    saved = json.loads(out_json.read_text(encoding="utf-8"))
    assert saved["oos_firewall"]["passed"] is False
    assert saved["exit_code"] == 2


def test_cli_main_returns_exit_2_when_study_seg2_unlocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unlocked_study = {
        "study": {
            "id": 24,
            "name": "ridgeford_abs_v2",
            "fee_bps": 15.0,
            "current_segment_seq": 2,
            "segments": [
                {"seq": 1, "start_date": "2018-01-02", "end_date": "2024-12-31", "unlocked_at": "2026-12-26"},
                {"seq": 2, "start_date": "2025-01-02", "end_date": None, "unlocked_at": "2026-12-27"},
            ],
        }
    }
    monkeypatch.setattr(eod, "fetch_study_json", lambda _study: unlocked_study)
    code = eod.main(["--bt-id", "2242"])
    assert code == eod.EXIT_CRITICAL


# ---------------------------------------------------------------------------
# 9. End-to-End Synthetic Bundle & --as-of Cross-Section + Exit Codes 0/1/2
# ---------------------------------------------------------------------------
def test_reconcile_synthetic_bundle_ok_warning_critical_and_as_of() -> None:
    dates = [
        "2024-06-03",
        "2024-06-04",
        "2024-06-05",
        "2024-06-06",
        "2024-06-07",
        "2024-06-11",
        "2024-06-12",
    ]
    # All-OK bundle -> exit 0
    exp_ok, pos_ok, logs_ok = _make_synthetic_bundle(dates=dates)
    rep_ok = eod.reconcile_export_bundle(
        bt_id=9001, exp=exp_ok, pos=pos_ok, logs_text=logs_ok, pr254_audit=_make_pr254_audit()
    )
    assert rep_ok["overall_status"] == eod.STATUS_OK
    assert rep_ok["exit_code"] == eod.EXIT_OK
    assert all(r["status"] == eod.STATUS_OK for r in rep_ok["redlines"])
    assert rep_ok["pr254_closure"]["status"] == eod.PR254_PASS

    # Trajectory: gentle normal decline (>=1.50) on day 0..3 -> <1.50 (1.35) on day 4 -> <1.20 (1.15) on day 5..6
    exp_px, pos_px, logs_px = _make_synthetic_bundle(
        dates=dates,
        stock_prices={"000413.SZ": [1.80, 1.76, 1.72, 1.68, 1.35, 1.15, 1.09]},
    )
    # Cross-section on 2024-06-06 (price 1.55) -> OK (exit 0)
    rep_d3 = eod.reconcile_export_bundle(
        bt_id=9002,
        exp=exp_px,
        pos=pos_px,
        logs_text=logs_px,
        pr254_audit=_make_pr254_audit(),
        as_of="2024-06-06",
    )
    assert rep_d3["overall_status"] == eod.STATUS_OK
    assert rep_d3["exit_code"] == eod.EXIT_OK

    # Cross-section on 2024-06-07 (price 1.35 < 1.50) -> WARNING (exit 1)
    rep_d4 = eod.reconcile_export_bundle(
        bt_id=9002,
        exp=exp_px,
        pos=pos_px,
        logs_text=logs_px,
        pr254_audit=_make_pr254_audit(),
        as_of="2024-06-07",
    )
    assert rep_d4["overall_status"] == eod.STATUS_WARNING
    assert rep_d4["exit_code"] == eod.EXIT_WARNING
    rl6_d4 = rep_d4["redlines"][5]
    assert rl6_d4["lt150_count"] == 1
    assert rl6_d4["lt120_count"] == 0

    # Cross-section on 2024-06-11 (price 1.15 < 1.20) -> CRITICAL (exit 2)
    rep_d5 = eod.reconcile_export_bundle(
        bt_id=9002,
        exp=exp_px,
        pos=pos_px,
        logs_text=logs_px,
        pr254_audit=_make_pr254_audit(),
        as_of="2024-06-11",
    )
    assert rep_d5["overall_status"] == eod.STATUS_CRITICAL
    assert rep_d5["exit_code"] == eod.EXIT_CRITICAL
    assert rep_d5["redlines"][5]["lt120_count"] == 1

    # PR #254 FAIL overrides all-OK redlines -> CRITICAL (exit 2)
    rep_pr_fail = eod.reconcile_export_bundle(
        bt_id=9003,
        exp=exp_ok,
        pos=pos_ok,
        logs_text=logs_ok,
        pr254_audit=_make_pr254_audit(resid_bps=0.12),
    )
    assert rep_pr_fail["pr254_closure"]["status"] == eod.PR254_FAIL
    assert rep_pr_fail["overall_status"] == eod.STATUS_CRITICAL
    assert rep_pr_fail["exit_code"] == eod.EXIT_CRITICAL


def test_reconcile_detects_suspension_and_consec_limit_down() -> None:
    dates = [
        "2024-06-03",
        "2024-06-04",
        "2024-06-05",
        "2024-06-06",
        "2024-06-07",
        "2024-06-11",
        "2024-06-12",
    ]
    # 600575.SH suspended 5 consecutive identical closes; 600277.SH 2 consecutive -10% limit-downs
    exp, pos, logs = _make_synthetic_bundle(
        dates=dates,
        stock_prices={
            "600575.SH": [3.00, 3.00, 3.00, 3.00, 3.00, 3.00, 3.10],
            "600277.SH": [5.00, 5.00, 5.00, 5.00, 4.50, 4.05, 4.10],
        },
    )
    rep = eod.reconcile_export_bundle(
        bt_id=9004, exp=exp, pos=pos, logs_text=logs, pr254_audit=_make_pr254_audit()
    )
    assert rep["overall_status"] == eod.STATUS_WARNING
    assert rep["exit_code"] == eod.EXIT_WARNING
    rl6 = rep["redlines"][5]
    assert rl6["susp_ge5d_count"] == 1
    assert rl6["susp_alerts"][0]["security_id"] == "600575.SH"
    assert rl6["susp_alerts"][0]["susp_days"] >= 5
    assert rl6["consec_limit_down_ge2d_count"] == 1
    assert rl6["limit_down_alerts"][0]["security_id"] == "600277.SH"
    assert rl6["limit_down_alerts"][0]["consec_limit_down_days"] == 2


def test_render_markdown_and_cli_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exp, pos, logs = _make_synthetic_bundle()
    bt_dir = tmp_path / "bt_9100"
    bt_dir.mkdir(parents=True, exist_ok=True)
    (bt_dir / "logs.txt").write_text(logs, encoding="utf-8")

    monkeypatch.setattr(
        eod,
        "fetch_study_json",
        lambda _s: {
            "study": {
                "id": 24,
                "name": "ridgeford_abs_v2",
                "fee_bps": 15.0,
                "current_segment_seq": 1,
                "segments": [
                    {"seq": 1, "start_date": "2018-01-02", "end_date": "2024-12-31", "unlocked_at": "2026-12-26"},
                    {"seq": 2, "start_date": "2025-01-02", "end_date": None, "unlocked_at": None},
                ],
            }
        },
    )
    monkeypatch.setattr(eod, "_hydrate_cached_exports", lambda _ids, _base: None)
    monkeypatch.setattr(eod, "run_pr254_with_delist", lambda ids, _s, _b: {i: _make_pr254_audit() for i in ids})
    monkeypatch.setattr(eod, "load_export_bundle", lambda _id, _s, _b: (exp, pos))

    out_json = tmp_path / "eod.json"
    out_md = tmp_path / "eod.md"
    code = eod.main(
        [
            "--bt-id",
            "9100",
            "--export-base",
            str(tmp_path),
            "--out-json",
            str(out_json),
            "--out-md",
            str(out_md),
            "--format",
            "json",
        ]
    )
    assert code == eod.EXIT_OK
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["exit_code"] == 0
    assert payload["overall_status"] == eod.STATUS_OK
    md_text = out_md.read_text(encoding="utf-8")
    assert "PR #254" in md_text
    assert "`9100`" in md_text
    assert "`RL1`" in md_text and "`RL6`" in md_text


def test_eod_preset_definitions_match_latest_champions() -> None:
    assert [t["bt"] for t in eod.PRESET_DEFINITIONS["champions"]] == [2255, 2332, 2331]
    assert [t["split"] for t in eod.PRESET_DEFINITIONS["champions"]] == ["80/20", "85/15", "85/15"]
    assert [t["bt"] for t in eod.PRESET_DEFINITIONS["legacy-p1ss"]] == [2255, 2282, 2287]
    assert [t["split"] for t in eod.PRESET_DEFINITIONS["legacy-p1ss"]] == ["80/20", "85/15", "85/15"]
    assert [t["bt"] for t in eod.PRESET_DEFINITIONS["legacy-p1star"]] == [2255, 2242, 2244]
    assert [t["bt"] for t in eod.PRESET_DEFINITIONS["legacy-p2"]] == [2221, 2167, 2193]


def test_reconcile_export_bundle_dual_prefix_logs_exact_parity() -> None:
    exp, pos, old_logs = _make_synthetic_bundle(
        roll_policy="STAGGERED",
        ic_vol_share_pct=0.268,
    )
    old_full_logs = (
        "v2_pre_buckets: days=7, w_300=22.10%, w_500=34.20%, w_other=43.70%\n"
        + old_logs
        + "v2_pre_pnl_exact: stock_net_wan=120.50, fut_net_wan=-25.10, "
        "exact_spot_if_wan=-4.20, exact_spot_ic_wan=-15.80, exact_spot_tot_wan=-20.00, "
        "exact_basis_drag_wan=-5.10, ann_drag_on_eq_pct=-1.850%, fut_comm_wan=0.42, "
        "stock_ann_to=4.35x, fut_ann_to=5.80x\n"
    )
    new_full_logs = (
        old_full_logs.replace("v2_pre_buckets:", "v2_buckets:")
        .replace("v2_pre_hedge:", "v2_hedge:")
        .replace("v2_pre_rolls:", "v2_rolls:")
        .replace("v2_pre_pnl_exact:", "v2_pnl_exact:")
    )

    rep_old = eod.reconcile_export_bundle(
        bt_id=9201,
        exp=exp,
        pos=pos,
        logs_text=old_full_logs,
        pr254_audit=_make_pr254_audit(),
    )
    rep_new = eod.reconcile_export_bundle(
        bt_id=9201,
        exp=exp,
        pos=pos,
        logs_text=new_full_logs,
        pr254_audit=_make_pr254_audit(),
    )
    assert rep_new == rep_old
    assert rep_new["roll_policy"] == "STAGGERED"
    assert rep_new["redlines"][2]["ic_vol_share_pct"] == pytest.approx(0.268)
    assert rep_new["overall_status"] == eod.STATUS_OK
    assert rep_new["exit_code"] == eod.EXIT_OK


@pytest.mark.skipif(
    not (ROOT / "strategies/ridgeford_abs_v2").exists(),
    reason="rename dry-run strategy only on portfolio/v2-rename-dryrun",
)
def test_cross_language_rust_telemetry_dual_prefix_full_field_parity() -> None:
    """Verify Rust ridgeford_abs_v2 telemetry.rs emission parses identically to v2_pre across all fields."""
    v2_tel_src = (ROOT / "strategies" / "ridgeford_abs_v2" / "src" / "telemetry.rs").read_text(
        encoding="utf-8"
    )
    pre_tel_src = (
        ROOT / "strategies" / "ridgeford_abs_v2_pre" / "src" / "telemetry.rs"
    ).read_text(encoding="utf-8")

    # 1. Source-level contract: v2 telemetry.rs emits only v2_* prefixes and matches v2_pre_* body identically
    assert "v2_pre_" not in v2_tel_src
    for tag in ("buckets", "hedge", "rolls", "pnl_exact"):
        m_v2 = re.search(rf'"(v2_{tag}:[^"]+)"', v2_tel_src)
        m_pre = re.search(rf'"(v2_pre_{tag}:[^"]+)"', pre_tel_src)
        assert m_v2 is not None, f"Missing v2_{tag}: format string in ridgeford_abs_v2/src/telemetry.rs"
        assert m_pre is not None, f"Missing v2_pre_{tag}: format string in ridgeford_abs_v2_pre/src/telemetry.rs"
        assert m_v2.group(1).replace(f"v2_{tag}:", "", 1) == m_pre.group(1).replace(
            f"v2_pre_{tag}:", "", 1
        )

    # 2. Capture real Rust-emitted telemetry lines via offline cargo test
    manifest = ROOT / "strategies" / "ridgeford_abs_v2" / "Cargo.toml"
    sdk_manifest = ROOT / ".qsuite" / "sdk" / "qsuite-strategy-sdk" / "Cargo.toml"
    if shutil.which("cargo") is None or not sdk_manifest.is_file():
        pytest.skip("cargo or local .qsuite/sdk/qsuite-strategy-sdk not available")

    proc = subprocess.run(
        [
            "cargo",
            "test",
            "--offline",
            "--manifest-path",
            str(manifest),
            "test_v2_production_telemetry_prefixes_and_metadata",
            "--",
            "--nocapture",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    emitted_v2_lines = [
        line.split("V2_TELEMETRY_LINE|", 1)[1].strip()
        for line in proc.stdout.splitlines()
        if line.startswith("V2_TELEMETRY_LINE|")
    ]
    assert len(emitted_v2_lines) == 4
    assert all("v2_pre_" not in ln for ln in emitted_v2_lines)
    assert any(ln.startswith("v2_buckets:") for ln in emitted_v2_lines)
    assert any(ln.startswith("v2_hedge:") for ln in emitted_v2_lines)
    assert any(ln.startswith("v2_rolls:") for ln in emitted_v2_lines)
    assert any(ln.startswith("v2_pnl_exact:") for ln in emitted_v2_lines)

    v2_logs_text = "\n".join(emitted_v2_lines) + "\n"
    pre_logs_text = (
        v2_logs_text.replace("v2_buckets:", "v2_pre_buckets:")
        .replace("v2_hedge:", "v2_pre_hedge:")
        .replace("v2_rolls:", "v2_pre_rolls:")
        .replace("v2_pnl_exact:", "v2_pre_pnl_exact:")
    )

    # 3. Full field-by-field parity in analyze_v2_stage1bc.parse_v2_logs (all 40 V2Telemetry fields)
    tel_v2 = s1bc.parse_v2_logs(v2_logs_text)
    tel_pre = s1bc.parse_v2_logs(pre_logs_text)
    dict_v2 = dataclasses.asdict(tel_v2)
    dict_pre = dataclasses.asdict(tel_pre)

    assert len(dict_v2) >= 37
    missing_fields = [k for k, v in dict_v2.items() if v is None]
    assert not missing_fields, f"Unparsed telemetry fields: {missing_fields}"
    assert dict_v2 == dict_pre
    assert tel_v2.bucket_days == 1455
    assert tel_v2.hedge_mode == "SHRUNK_MINVAR"
    assert tel_v2.roll_policy == "STAGGERED"
    assert tel_v2.peak_mu_pct == pytest.approx(45.73)
    assert tel_v2.ic_vol_share_pct == pytest.approx(0.268)
    assert tel_v2.stock_ann_to == pytest.approx(4.36)
    assert tel_v2.fut_ann_to == pytest.approx(5.79)

    # 4. End-to-end EOD reconciliation parity in v2_eod_reconcile.reconcile_export_bundle
    exp, pos, _ = _make_synthetic_bundle(roll_policy="STAGGERED", ic_vol_share_pct=0.268)
    rep_v2 = eod.reconcile_export_bundle(
        bt_id=9301,
        exp=exp,
        pos=pos,
        logs_text=v2_logs_text,
        pr254_audit=_make_pr254_audit(),
    )
    rep_pre = eod.reconcile_export_bundle(
        bt_id=9301,
        exp=exp,
        pos=pos,
        logs_text=pre_logs_text,
        pr254_audit=_make_pr254_audit(),
    )
    assert rep_v2 == rep_pre
    assert rep_v2["roll_policy"] == "STAGGERED"
    assert rep_v2["redlines"][2]["ic_vol_share_pct"] == pytest.approx(0.268)
    assert rep_v2["overall_status"] == eod.STATUS_OK
    assert rep_v2["exit_code"] == eod.EXIT_OK


# ---------------------------------------------------------------------------
# 10. Lot- & Dividend-Aware Delisting Reconciliation Regression Tests (BL#17)
# ---------------------------------------------------------------------------
def test_reconcile_delist_multi_round_trip_prior_exdiv_closes_to_zero(tmp_path: Path) -> None:
    """Multi-round-trip delisting with prior-lot cash dividend closes ΔNAV to exact 0.000000 CNY.

    Reproduces the H24-P1 (`BT#2349-2353`) `000413.SZ` accounting topology:
      - Round 1: buy 154,800 @ 4.50 -> cash ex-div 0.063/share (+9,752.40 CNY, avg_cost drops
        by 0.063) -> full close @ 3.13 (booked realized_pnl reflects lowered avg_cost).
      - Round 2: re-enter 100,000 @ 1.80 -> partial sell 20,000 @ 2.00 -> hold 80,000 until
        delisting at last_mv = 80,000 * 0.37 = 29,600.00 CNY (no sell fill on delist day).
    Legacy all-time summation double-counts the prior-lot dividend (-9,752.40 CNY spurious
    residual / -0.975240 bps on 100M NAV); upgraded lot-aware reconciliation closes to 0.000000.
    """
    init_cap = 100_000_000.0
    sym = "000413.SZ"
    anchor = "600000.SH"

    # Round 1: 154,800 shares @ 4.50 (zero fees for exact closed-form arithmetic)
    r1_qty = 154_800
    r1_buy_px = 4.50
    r1_dps = 0.063
    r1_div = r1_qty * r1_dps  # 9,752.40 CNY
    r1_adj_cost = round(r1_buy_px - r1_dps, 4)  # 4.4370
    r1_sell_px = 3.13
    r1_rp = r1_qty * (r1_sell_px - r1_adj_cost)  # includes +9,752.40 ex-div credit

    # Round 2: buy 100,000 @ 1.80, partial sell 20,000 @ 2.00, delist 80,000 @ 0.37
    r2_buy_qty = 100_000
    r2_buy_px = 1.80
    r2_sell_qty = 20_000
    r2_sell_px = 2.00
    r2_rp = r2_sell_qty * (r2_sell_px - r2_buy_px)  # +4,000.00
    r2_rem_qty = 80_000
    r2_delist_px = 0.37
    r2_delist_mv = r2_rem_qty * r2_delist_px  # 29,600.00
    true_unbooked_r2 = r2_delist_mv - r2_rem_qty * r2_buy_px  # -114,400.00

    # Exact total realized + delisting NAV change of the portfolio (anchor stays flat at 10.0)
    actual_delta_nav = (
        (r1_qty * r1_sell_px + r1_div - r1_qty * r1_buy_px)
        + (r2_sell_qty * r2_sell_px + r2_delist_mv - r2_buy_qty * r2_buy_px)
    )
    booked_realized_total = r1_rp + r2_rp
    # Without delisting adjustment, reconstructed_dnav - actual_dnav = -true_unbooked_r2
    raw_nav_residual_before_delist = booked_realized_total - actual_delta_nav
    assert raw_nav_residual_before_delist == pytest.approx(-true_unbooked_r2, abs=1e-9)

    trades = [
        {
            "trade_date": "2019-01-03",
            "security_id": sym,
            "side": "Buy",
            "qty": r1_qty,
            "price": r1_buy_px,
            "amount": r1_qty * r1_buy_px,
            "commission": 0.0,
            "stamp_duty": 0.0,
            "transfer_fee": 0.0,
            "realized_pnl": None,
        },
        {
            "trade_date": "2019-12-16",
            "security_id": sym,
            "side": "Sell",
            "qty": r1_qty,
            "price": r1_sell_px,
            "amount": r1_qty * r1_sell_px,
            "commission": 0.0,
            "stamp_duty": 0.0,
            "transfer_fee": 0.0,
            "realized_pnl": r1_rp,
        },
        {
            "trade_date": "2022-12-27",
            "security_id": sym,
            "side": "Buy",
            "qty": r2_buy_qty,
            "price": r2_buy_px,
            "amount": r2_buy_qty * r2_buy_px,
            "commission": 0.0,
            "stamp_duty": 0.0,
            "transfer_fee": 0.0,
            "realized_pnl": None,
        },
        {
            "trade_date": "2023-01-19",
            "security_id": sym,
            "side": "Sell",
            "qty": r2_sell_qty,
            "price": r2_sell_px,
            "amount": r2_sell_qty * r2_sell_px,
            "commission": 0.0,
            "stamp_duty": 0.0,
            "transfer_fee": 0.0,
            "realized_pnl": r2_rp,
        },
    ]

    calendar = [
        "2019-01-03",
        "2019-07-17",  # ex-div in Round 1
        "2019-12-13",  # last held day of Round 1
        "2019-12-16",  # sold to 0 (absent from positions)
        "2022-12-26",  # flat before Round 2
        "2022-12-27",  # Round 2 re-entry
        "2023-01-19",  # partial sell in Round 2
        "2024-10-10",  # last held day before delisting
        "2024-10-11",  # delisting settlement (no trade)
    ]
    pos_rows: list[dict[str, Any]] = []
    for d in calendar:
        pos_rows.append(
            {
                "trade_date": d,
                "security_id": anchor,
                "qty": 1000,
                "avg_cost": 10.0,
                "close_price": 10.0,
                "market_value": 10_000.0,
            }
        )
    # Round 1 held positions for sym
    pos_rows.extend(
        [
            {
                "trade_date": "2019-01-03",
                "security_id": sym,
                "qty": r1_qty,
                "avg_cost": r1_buy_px,
                "close_price": 4.50,
                "market_value": r1_qty * 4.50,
            },
            {
                "trade_date": "2019-07-17",
                "security_id": sym,
                "qty": r1_qty,
                "avg_cost": r1_adj_cost,
                "close_price": 5.06,
                "market_value": r1_qty * 5.06,
            },
            {
                "trade_date": "2019-12-13",
                "security_id": sym,
                "qty": r1_qty,
                "avg_cost": r1_adj_cost,
                "close_price": 3.26,
                "market_value": r1_qty * 3.26,
            },
            # Round 2 held positions for sym
            {
                "trade_date": "2022-12-27",
                "security_id": sym,
                "qty": r2_buy_qty,
                "avg_cost": r2_buy_px,
                "close_price": 1.80,
                "market_value": r2_buy_qty * 1.80,
            },
            {
                "trade_date": "2023-01-19",
                "security_id": sym,
                "qty": r2_rem_qty,
                "avg_cost": r2_buy_px,
                "close_price": 2.00,
                "market_value": r2_rem_qty * 2.00,
            },
            {
                "trade_date": "2024-10-10",
                "security_id": sym,
                "qty": r2_rem_qty,
                "avg_cost": r2_buy_px,
                "close_price": r2_delist_px,
                "market_value": r2_delist_mv,
            },
        ]
    )

    bt_dir = tmp_path / "bt_9413"
    bt_dir.mkdir(parents=True, exist_ok=True)
    (bt_dir / "export.json").write_text(
        json.dumps({"trades": trades}), encoding="utf-8"
    )
    pd.DataFrame(pos_rows).to_csv(bt_dir / "positions.csv", index=False)

    dl = bl1.reconcile_delist_settlements(9413, tmp_path)
    assert dl["reconciliation_mode"] == "lot_and_dividend_aware"
    assert len(dl["delist_events"]) == 1
    ev = dl["delist_events"][0]
    assert ev["security_id"] == sym
    assert ev["lot_start_date"] == "2022-12-27"
    assert ev["last_pos_date"] == "2024-10-10"
    assert ev["delist_date"] == "2024-10-11"
    assert ev["prior_round_trip_trades"] == 2
    assert ev["lot_exdiv_adj_yuan"] == pytest.approx(0.0, abs=1e-9)
    assert ev["prior_closed_exdiv_adj_yuan"] == pytest.approx(r1_div, abs=1e-6)
    assert len(ev["prior_closed_exdiv_events"]) == 1
    assert ev["prior_closed_exdiv_events"][0]["ex_date"] == "2019-07-17"

    # Legacy all-time approach would misreport a -9,752.40 CNY (-0.975240 bps) spurious residual
    legacy_residual_yuan = raw_nav_residual_before_delist + ev["legacy_all_time_unbooked_pnl_yuan"]
    legacy_residual_bps = legacy_residual_yuan / init_cap * 10_000.0
    assert legacy_residual_yuan == pytest.approx(-r1_div, abs=1e-6)
    assert abs(legacy_residual_bps) > 0.90

    # Upgraded lot-aware reconciler closes ΔNAV to exact 0.000000 CNY and PASSes PR #254 gate
    fixed_residual_yuan = raw_nav_residual_before_delist + dl["total_unbooked_delist_pnl_yuan"]
    fixed_residual_bps = fixed_residual_yuan / init_cap * 10_000.0
    assert fixed_residual_yuan == pytest.approx(0.0, abs=1e-6)
    assert fixed_residual_bps == pytest.approx(0.0, abs=1e-9)

    pr_check = eod.evaluate_pr254_closure_pure(
        _make_pr254_audit(
            unbooked_delist_yuan=dl["total_unbooked_delist_pnl_yuan"],
            delist_events=dl["delist_events"],
            resid_yuan=fixed_residual_yuan,
            resid_bps=fixed_residual_bps,
        )
    )
    assert pr_check["status"] == eod.PR254_PASS


def test_reconcile_delist_single_round_trip_zero_regression_and_in_lot_exdiv(
    tmp_path: Path,
) -> None:
    """Verify zero regression on single-round-trip delistings and exact closure on in-lot ex-div."""
    anchor = "600000.SH"

    # Case 1: Single round-trip without dividends (mirrors BT#2332 000413.SZ) -> identical to legacy
    trades_single = [
        {
            "trade_date": "2022-10-31",
            "security_id": "000413.SZ",
            "side": "Buy",
            "qty": 200_000,
            "price": 1.85,
            "commission": 92.5,
            "stamp_duty": 0.0,
            "transfer_fee": 3.7,
            "realized_pnl": None,
        },
        {
            "trade_date": "2023-01-19",
            "security_id": "000413.SZ",
            "side": "Sell",
            "qty": 50_000,
            "price": 1.82,
            "commission": 22.75,
            "stamp_duty": 91.0,
            "transfer_fee": 0.91,
            "realized_pnl": -1638.71,
        },
    ]
    pos_single = pd.DataFrame(
        [
            {"trade_date": "2022-10-31", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10000.0},
            {"trade_date": "2023-01-19", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10000.0},
            {"trade_date": "2024-10-10", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10000.0},
            {"trade_date": "2024-10-11", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10000.0},
            {"trade_date": "2022-10-31", "security_id": "000413.SZ", "qty": 200_000, "avg_cost": 1.8505, "market_value": 370_000.0},
            {"trade_date": "2023-01-19", "security_id": "000413.SZ", "qty": 150_000, "avg_cost": 1.8505, "market_value": 273_000.0},
            {"trade_date": "2024-10-10", "security_id": "000413.SZ", "qty": 150_000, "avg_cost": 1.8505, "market_value": 55_500.0},
        ]
    )
    d1 = tmp_path / "bt_9414"
    d1.mkdir(parents=True, exist_ok=True)
    (d1 / "export.json").write_text(json.dumps({"trades": trades_single}), encoding="utf-8")
    pos_single.to_csv(d1 / "positions.csv", index=False)

    dl1 = bl1.reconcile_delist_settlements(9414, tmp_path)
    assert len(dl1["delist_events"]) == 1
    ev1 = dl1["delist_events"][0]
    assert ev1["lot_start_date"] == "2022-10-31"
    assert ev1["prior_round_trip_trades"] == 0
    assert ev1["lot_exdiv_adj_yuan"] == 0.0
    assert ev1["prior_closed_exdiv_adj_yuan"] == 0.0
    assert ev1["unbooked_delist_pnl_yuan"] == ev1["legacy_all_time_unbooked_pnl_yuan"]

    # Case 2: Cash dividend INSIDE the final delisted lot + same-qty episode re-entry guard
    # Round 1: buy 10,000 @ 10.0, sell 10,000 @ 11.0 (no ex-div)
    # Round 2: buy same qty 10,000 @ 5.0 (must NOT be misread as ex-div across gap!),
    #          in-lot ex-div 0.50/share (+5,000), partial sell 4,000 @ 6.0 (rp = 4000*(6.0-4.5)=+6,000),
    #          delist remaining 6,000 @ 1.0 (mv = 6,000; remaining book cost = 6000*4.5 = 27,000 -> unbooked = -21,000)
    trades_inlot = [
        {"trade_date": "2022-01-04", "security_id": "000999.SZ", "side": "Buy", "qty": 10_000, "price": 10.0, "commission": 0.0, "stamp_duty": 0.0, "transfer_fee": 0.0, "realized_pnl": None},
        {"trade_date": "2022-01-05", "security_id": "000999.SZ", "side": "Sell", "qty": 10_000, "price": 11.0, "commission": 0.0, "stamp_duty": 0.0, "transfer_fee": 0.0, "realized_pnl": 10_000.0},
        {"trade_date": "2023-01-03", "security_id": "000999.SZ", "side": "Buy", "qty": 10_000, "price": 5.0, "commission": 0.0, "stamp_duty": 0.0, "transfer_fee": 0.0, "realized_pnl": None},
        {"trade_date": "2023-06-05", "security_id": "000999.SZ", "side": "Sell", "qty": 4_000, "price": 6.0, "commission": 0.0, "stamp_duty": 0.0, "transfer_fee": 0.0, "realized_pnl": 6_000.0},
    ]
    pos_inlot = pd.DataFrame(
        [
            {"trade_date": "2022-01-04", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10000.0},
            {"trade_date": "2022-01-05", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10000.0},
            {"trade_date": "2023-01-03", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10000.0},
            {"trade_date": "2023-06-01", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10000.0},
            {"trade_date": "2023-06-05", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10000.0},
            {"trade_date": "2023-06-06", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10000.0},
            {"trade_date": "2022-01-04", "security_id": "000999.SZ", "qty": 10_000, "avg_cost": 10.0, "market_value": 100_000.0},
            {"trade_date": "2023-01-03", "security_id": "000999.SZ", "qty": 10_000, "avg_cost": 5.0, "market_value": 50_000.0},
            {"trade_date": "2023-06-01", "security_id": "000999.SZ", "qty": 10_000, "avg_cost": 4.5, "market_value": 55_000.0},
            {"trade_date": "2023-06-05", "security_id": "000999.SZ", "qty": 6_000, "avg_cost": 4.5, "market_value": 6_000.0},
        ]
    )
    dl2 = bl1.reconcile_delist_settlements_from_frames({"trades": trades_inlot}, pos_inlot)
    assert len(dl2["delist_events"]) == 1
    ev2 = dl2["delist_events"][0]
    assert ev2["lot_start_date"] == "2023-01-03"
    assert ev2["prior_closed_exdiv_adj_yuan"] == pytest.approx(0.0, abs=1e-9)
    assert ev2["lot_exdiv_adj_yuan"] == pytest.approx(5_000.0, abs=1e-6)
    assert ev2["unbooked_delist_pnl_yuan"] == pytest.approx(-21_000.0, abs=1e-6)
    # Verify exact ΔNAV closure: actual_dnav = (+10,000) + (-50,000 + 5,000 + 24,000 + 6,000) = -5,000
    # booked_rp = +10,000 + 6,000 = +16,000 -> residual_before = +21,000 -> + unbooked (-21,000) == 0.000000
    assert (16_000.0 - (-5_000.0)) + dl2["total_unbooked_delist_pnl_yuan"] == pytest.approx(0.0, abs=1e-6)


# ---------------------------------------------------------------------------
# 11. Forward-Idempotent Dual-Format Delisting Settlement Tests (BL#21 Module A)
# ---------------------------------------------------------------------------
def test_delist_dual_format_a_implicit_vanish_zero_regression() -> None:
    """(a) Legacy implicit vanish (no close fill) computes exact unbooked PnL & closes ΔNAV to 0."""
    init_cap = 100_000_000.0
    sym = "000413.SZ"
    anchor = "600000.SH"
    buy_qty = 100_000
    buy_px = 1.80
    delist_px = 0.37
    delist_mv = buy_qty * delist_px  # 37,000.0
    expected_unbooked = delist_mv - buy_qty * buy_px  # -143,000.0

    trades = [
        {
            "trade_date": "2024-01-03",
            "order_id": 101,
            "security_id": sym,
            "side": "Buy",
            "qty": buy_qty,
            "price": buy_px,
            "amount": buy_qty * buy_px,
            "commission": 0.0,
            "stamp_duty": 0.0,
            "transfer_fee": 0.0,
            "realized_pnl": None,
        }
    ]
    pos = pd.DataFrame(
        [
            {"trade_date": "2024-01-03", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10_000.0},
            {"trade_date": "2024-10-10", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10_000.0},
            {"trade_date": "2024-10-11", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10_000.0},
            {"trade_date": "2024-01-03", "security_id": sym, "qty": buy_qty, "avg_cost": buy_px, "market_value": buy_qty * buy_px},
            {"trade_date": "2024-10-10", "security_id": sym, "qty": buy_qty, "avg_cost": buy_px, "market_value": delist_mv},
        ]
    )

    dl = bl1.reconcile_delist_settlements_from_frames({"trades": trades}, pos)
    assert dl["implicit_vanish_count"] == 1
    assert dl["explicit_trade_count"] == 0
    assert len(dl["delist_events"]) == 1
    ev = dl["delist_events"][0]
    assert ev["settlement_mode"] == "implicit_vanish"
    assert ev["explicit_close_date"] is None
    assert ev["explicit_realized_pnl_yuan"] is None
    assert ev["unbooked_delist_pnl_yuan"] == pytest.approx(expected_unbooked, abs=1e-6)

    actual_dnav = delist_mv - buy_qty * buy_px
    raw_residual = 0.0 - actual_dnav
    final_residual = raw_residual + dl["total_unbooked_delist_pnl_yuan"]
    assert final_residual == pytest.approx(0.0, abs=1e-6)

    pr = eod.evaluate_pr254_closure_pure(
        _make_pr254_audit(
            unbooked_delist_yuan=dl["total_unbooked_delist_pnl_yuan"],
            delist_events=dl["delist_events"],
            resid_yuan=final_residual,
            resid_bps=final_residual / init_cap * 10_000.0,
        )
    )
    assert pr["status"] == eod.PR254_PASS
    assert pr["implicit_delist_event_count"] == 1
    assert pr["explicit_delist_event_count"] == 0


@pytest.mark.parametrize("close_on", ["disappear_date", "last_pos_date"])
def test_delist_dual_format_b_explicit_trade_disappear_and_last_pos_date(close_on: str) -> None:
    """(b) Explicit delist settlement on disappear_date or last_pos_date: zero double-counting & PASS."""
    init_cap = 100_000_000.0
    sym = "000413.SZ"
    anchor = "600000.SH"
    buy_qty = 100_000
    buy_px = 1.80
    buy_comm = 45.0
    settle_px = 0.37
    settle_mv = buy_qty * settle_px  # 37,000.0
    explicit_rp = settle_mv - (buy_qty * buy_px + buy_comm)  # -143,045.0
    close_date = "2024-10-11" if close_on == "disappear_date" else "2024-10-10"

    trades = [
        {
            "trade_date": "2024-01-03",
            "order_id": 101,
            "security_id": sym,
            "side": "Buy",
            "qty": buy_qty,
            "price": buy_px,
            "amount": buy_qty * buy_px,
            "commission": buy_comm,
            "stamp_duty": 0.0,
            "transfer_fee": 0.0,
            "realized_pnl": None,
        },
        {
            "trade_date": close_date,
            "order_id": 0,
            "security_id": sym,
            "side": "Sell",
            "qty": buy_qty,
            "price": settle_px,
            "amount": settle_mv,
            "commission": 0.0,
            "stamp_duty": 0.0,
            "transfer_fee": 0.0,
            "realized_pnl": explicit_rp,
        },
    ]
    pos = pd.DataFrame(
        [
            {"trade_date": "2024-01-03", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10_000.0},
            {"trade_date": "2024-10-10", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10_000.0},
            {"trade_date": "2024-10-11", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10_000.0},
            {"trade_date": "2024-01-03", "security_id": sym, "qty": buy_qty, "avg_cost": 1.80045, "market_value": buy_qty * buy_px},
            {"trade_date": "2024-10-10", "security_id": sym, "qty": buy_qty, "avg_cost": 1.80045, "market_value": settle_mv},
        ]
    )

    dl = bl1.reconcile_delist_settlements_from_frames({"trades": trades}, pos)
    assert dl["implicit_vanish_count"] == 0
    assert dl["explicit_trade_count"] == 1
    assert dl["total_unbooked_delist_pnl_yuan"] == 0.0
    assert dl["total_explicit_delist_realized_pnl_yuan"] == pytest.approx(explicit_rp, abs=1e-6)
    assert len(dl["delist_events"]) == 1
    ev = dl["delist_events"][0]
    assert ev["settlement_mode"] == "explicit_trade"
    assert ev["unbooked_delist_pnl_yuan"] == 0.0
    assert ev["legacy_all_time_unbooked_pnl_yuan"] == 0.0
    assert ev["explicit_close_date"] == close_date
    assert ev["explicit_close_price"] == pytest.approx(settle_px, abs=1e-6)
    assert ev["explicit_realized_pnl_yuan"] == pytest.approx(explicit_rp, abs=1e-6)

    # Booked realized_pnl ALREADY equals actual_dnav -> raw residual is 0.0, and adding
    # total_unbooked_delist_pnl_yuan (0.0) keeps ΔNAV residual at exact 0.000000 (zero double-count).
    actual_dnav = explicit_rp
    raw_residual = explicit_rp - actual_dnav
    final_residual = raw_residual + dl["total_unbooked_delist_pnl_yuan"]
    assert final_residual == pytest.approx(0.0, abs=1e-9)

    pr = eod.evaluate_pr254_closure_pure(
        _make_pr254_audit(
            unbooked_delist_yuan=dl["total_unbooked_delist_pnl_yuan"],
            delist_events=dl["delist_events"],
            resid_yuan=final_residual,
            resid_bps=final_residual / init_cap * 10_000.0,
        )
    )
    assert pr["status"] == eod.PR254_PASS
    assert pr["unbooked_delist_pnl_yuan"] == 0.0
    assert pr["implicit_delist_event_count"] == 0
    assert pr["explicit_delist_event_count"] == 1
    assert pr["total_explicit_delist_realized_pnl_yuan"] == pytest.approx(explicit_rp, abs=1e-6)

    # RL6 distinguishes explicit booked delist from unbooked vanish wording
    rl6 = eod.evaluate_rl6_lockin_and_delisting(
        lt120_alerts=[],
        lt150_alerts=[],
        susp_alerts=[],
        limit_down_alerts=[],
        delist_events=pr["delist_events"],
    )
    assert rl6["explicit_delist_event_count"] == 1
    assert rl6["implicit_delist_event_count"] == 0
    assert all("无成交清仓" not in r for r in rl6["reasons"])
    assert any("退市显式核销事件" in r for r in rl6["reasons"])


def test_delist_dual_format_c_explicit_zero_price_full_writeoff() -> None:
    """(c) Explicit full write-off at price == 0.0 yields unbooked == 0.0 & ΔNAV == 0.000000."""
    sym = "000413.SZ"
    anchor = "600000.SH"
    buy_qty = 50_000
    buy_px = 2.00
    explicit_rp = -(buy_qty * buy_px)  # -100,000.0 full write-off at price=0.0

    trades = [
        {
            "trade_date": "2024-02-01",
            "security_id": sym,
            "side": "Buy",
            "qty": buy_qty,
            "price": buy_px,
            "amount": buy_qty * buy_px,
            "commission": 0.0,
            "stamp_duty": 0.0,
            "transfer_fee": 0.0,
            "realized_pnl": None,
        },
        {
            "trade_date": "2024-10-11",
            "security_id": sym,
            "side": "Sell",
            "qty": buy_qty,
            "price": 0.0,
            "amount": 0.0,
            "commission": 0.0,
            "stamp_duty": 0.0,
            "transfer_fee": 0.0,
            "realized_pnl": explicit_rp,
        },
    ]
    pos = pd.DataFrame(
        [
            {"trade_date": "2024-02-01", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10_000.0},
            {"trade_date": "2024-10-10", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10_000.0},
            {"trade_date": "2024-10-11", "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10_000.0},
            {"trade_date": "2024-02-01", "security_id": sym, "qty": buy_qty, "avg_cost": buy_px, "market_value": 100_000.0},
            {"trade_date": "2024-10-10", "security_id": sym, "qty": buy_qty, "avg_cost": buy_px, "market_value": 18_500.0},
        ]
    )

    dl = bl1.reconcile_delist_settlements_from_frames({"trades": trades}, pos)
    assert dl["explicit_trade_count"] == 1
    assert dl["implicit_vanish_count"] == 0
    assert dl["total_unbooked_delist_pnl_yuan"] == 0.0
    ev = dl["delist_events"][0]
    assert ev["settlement_mode"] == "explicit_trade"
    assert ev["explicit_close_price"] == 0.0
    assert ev["explicit_close_date"] == "2024-10-11"
    assert ev["explicit_realized_pnl_yuan"] == pytest.approx(explicit_rp, abs=1e-6)
    assert ev["unbooked_delist_pnl_yuan"] == 0.0

    # Exact ΔNAV closure
    actual_dnav = explicit_rp
    final_residual = (explicit_rp - actual_dnav) + dl["total_unbooked_delist_pnl_yuan"]
    assert final_residual == pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize("close_on", ["disappear_date", "last_pos_date"])
def test_delist_dual_format_d_multi_round_trip_prior_exdiv_plus_explicit_close(
    close_on: str,
) -> None:
    """(d) Multi-round-trip + prior closed round-trip cash dividend + final explicit delist close."""
    sym = "000413.SZ"
    anchor = "600000.SH"

    # Round 1: buy 154,800 @ 4.50 -> cash ex-div 0.063 (+9,752.40) -> full sell @ 3.13
    r1_qty = 154_800
    r1_buy_px = 4.50
    r1_dps = 0.063
    r1_div = r1_qty * r1_dps
    r1_adj_cost = round(r1_buy_px - r1_dps, 4)
    r1_sell_px = 3.13
    r1_rp = r1_qty * (r1_sell_px - r1_adj_cost)

    # Round 2: buy 100,000 @ 1.80 -> partial sell 20,000 @ 2.00 -> explicit delist 80,000 @ 0.37
    r2_buy_qty = 100_000
    r2_buy_px = 1.80
    r2_sell_qty = 20_000
    r2_sell_px = 2.00
    r2_rp = r2_sell_qty * (r2_sell_px - r2_buy_px)
    r2_rem_qty = 80_000
    r2_delist_px = 0.37
    r2_delist_mv = r2_rem_qty * r2_delist_px
    r2_delist_rp = r2_delist_mv - r2_rem_qty * r2_buy_px  # -114,400.0
    close_date = "2024-10-11" if close_on == "disappear_date" else "2024-10-10"

    trades = [
        {"trade_date": "2019-01-03", "order_id": 1, "security_id": sym, "side": "Buy", "qty": r1_qty, "price": r1_buy_px, "commission": 0.0, "stamp_duty": 0.0, "transfer_fee": 0.0, "realized_pnl": None},
        {"trade_date": "2019-12-16", "order_id": 2, "security_id": sym, "side": "Sell", "qty": r1_qty, "price": r1_sell_px, "commission": 0.0, "stamp_duty": 0.0, "transfer_fee": 0.0, "realized_pnl": r1_rp},
        {"trade_date": "2022-12-27", "order_id": 3, "security_id": sym, "side": "Buy", "qty": r2_buy_qty, "price": r2_buy_px, "commission": 0.0, "stamp_duty": 0.0, "transfer_fee": 0.0, "realized_pnl": None},
        {"trade_date": "2023-01-19", "order_id": 4, "security_id": sym, "side": "Sell", "qty": r2_sell_qty, "price": r2_sell_px, "commission": 0.0, "stamp_duty": 0.0, "transfer_fee": 0.0, "realized_pnl": r2_rp},
        {
            "trade_date": close_date,
            "order_id": 0,
            "security_id": sym,
            "side": "Sell",
            "qty": r2_rem_qty,
            "price": r2_delist_px,
            "commission": 0.0,
            "stamp_duty": 0.0,
            "transfer_fee": 0.0,
            "reason": "delist_settlement",
            "realized_pnl": r2_delist_rp,
        },
    ]
    calendar = [
        "2019-01-03",
        "2019-07-17",
        "2019-12-13",
        "2019-12-16",
        "2022-12-26",
        "2022-12-27",
        "2023-01-19",
        "2024-10-10",
        "2024-10-11",
    ]
    pos_rows = [
        {"trade_date": d, "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10_000.0}
        for d in calendar
    ] + [
        {"trade_date": "2019-01-03", "security_id": sym, "qty": r1_qty, "avg_cost": r1_buy_px, "market_value": r1_qty * 4.50},
        {"trade_date": "2019-07-17", "security_id": sym, "qty": r1_qty, "avg_cost": r1_adj_cost, "market_value": r1_qty * 5.06},
        {"trade_date": "2019-12-13", "security_id": sym, "qty": r1_qty, "avg_cost": r1_adj_cost, "market_value": r1_qty * 3.26},
        {"trade_date": "2022-12-27", "security_id": sym, "qty": r2_buy_qty, "avg_cost": r2_buy_px, "market_value": r2_buy_qty * 1.80},
        {"trade_date": "2023-01-19", "security_id": sym, "qty": r2_rem_qty, "avg_cost": r2_buy_px, "market_value": r2_rem_qty * 2.00},
        {"trade_date": "2024-10-10", "security_id": sym, "qty": r2_rem_qty, "avg_cost": r2_buy_px, "market_value": r2_delist_mv},
    ]

    dl = bl1.reconcile_delist_settlements_from_frames({"trades": trades}, pd.DataFrame(pos_rows))
    assert dl["explicit_trade_count"] == 1
    assert dl["implicit_vanish_count"] == 0
    assert dl["total_unbooked_delist_pnl_yuan"] == 0.0
    assert len(dl["delist_events"]) == 1
    ev = dl["delist_events"][0]
    assert ev["settlement_mode"] == "explicit_trade"
    assert ev["unbooked_delist_pnl_yuan"] == 0.0
    assert ev["explicit_close_date"] == close_date
    assert ev["explicit_realized_pnl_yuan"] == pytest.approx(r2_delist_rp, abs=1e-6)
    assert ev["prior_round_trip_trades"] == 2
    assert ev["prior_closed_exdiv_adj_yuan"] == pytest.approx(r1_div, abs=1e-6)

    actual_dnav = (
        (r1_qty * r1_sell_px + r1_div - r1_qty * r1_buy_px)
        + (r2_sell_qty * r2_sell_px + r2_delist_mv - r2_buy_qty * r2_buy_px)
    )
    booked_total = r1_rp + r2_rp + r2_delist_rp
    final_residual = (booked_total - actual_dnav) + dl["total_unbooked_delist_pnl_yuan"]
    assert final_residual == pytest.approx(0.0, abs=1e-6)


def test_delist_dual_format_e_mixed_implicit_and_explicit_plus_normal_sell() -> None:
    """(e) Mixed portfolio: 1 implicit vanish + 1 explicit delist + 1 normal sell closes to 0.000000."""
    anchor = "600000.SH"
    sym_imp = "600317.SH"
    sym_exp = "000413.SZ"
    sym_norm = "600001.SH"

    # Implicit vanish: buy 50,000 @ 2.60 (comm 32.50), vanish @ 2.58 (mv=129,000) -> unbooked = -1,032.50
    imp_buy_cost = 50_000 * 2.60 + 32.50
    imp_mv = 50_000 * 2.58
    imp_unbooked = imp_mv - imp_buy_cost

    # Explicit delist (zero fees, price 0.37 on disappear_date): buy 100,000 @ 1.50 (comm 37.50)
    exp_buy_cost = 100_000 * 1.50 + 37.50
    exp_mv = 100_000 * 0.37
    exp_rp = exp_mv - exp_buy_cost

    # Normal market sell (with positive fees): buy 10,000 @ 10.00 (comm 25.00), sell @ 11.00 (comm 27.50, sd 55.00)
    norm_buy_cost = 10_000 * 10.00 + 25.00
    norm_sell_net = 10_000 * 11.00 - 27.50 - 55.00
    norm_rp = norm_sell_net - norm_buy_cost

    trades = [
        {"trade_date": "2024-01-03", "order_id": 1, "security_id": sym_imp, "side": "Buy", "qty": 50_000, "price": 2.60, "commission": 32.50, "stamp_duty": 0.0, "transfer_fee": 0.0, "realized_pnl": None},
        {"trade_date": "2024-01-03", "order_id": 2, "security_id": sym_exp, "side": "Buy", "qty": 100_000, "price": 1.50, "commission": 37.50, "stamp_duty": 0.0, "transfer_fee": 0.0, "realized_pnl": None},
        {"trade_date": "2024-01-03", "order_id": 3, "security_id": sym_norm, "side": "Buy", "qty": 10_000, "price": 10.00, "commission": 25.00, "stamp_duty": 0.0, "transfer_fee": 0.0, "realized_pnl": None},
        # Normal sell on 2024-06-05 (must NOT appear in delist_events)
        {"trade_date": "2024-06-05", "order_id": 4, "security_id": sym_norm, "side": "Sell", "qty": 10_000, "price": 11.00, "commission": 27.50, "stamp_duty": 55.00, "transfer_fee": 1.10, "realized_pnl": norm_rp - 1.10},
        # Explicit delist fill on 2024-10-11 (zero exchange fees, even with positive order_id)
        {"trade_date": "2024-10-11", "order_id": 500, "security_id": sym_exp, "side": "Sell", "qty": 100_000, "price": 0.37, "commission": 0.0, "stamp_duty": 0.0, "transfer_fee": 0.0, "realized_pnl": exp_rp},
    ]
    calendar = ["2024-01-03", "2024-06-04", "2024-06-05", "2024-10-10", "2024-10-11"]
    pos_rows = [
        {"trade_date": d, "security_id": anchor, "qty": 1000, "avg_cost": 10.0, "market_value": 10_000.0}
        for d in calendar
    ] + [
        {"trade_date": "2024-01-03", "security_id": sym_norm, "qty": 10_000, "avg_cost": 10.0025, "market_value": 100_000.0},
        {"trade_date": "2024-06-04", "security_id": sym_norm, "qty": 10_000, "avg_cost": 10.0025, "market_value": 108_000.0},
        {"trade_date": "2024-01-03", "security_id": sym_imp, "qty": 50_000, "avg_cost": 2.60065, "market_value": 130_000.0},
        {"trade_date": "2024-06-04", "security_id": sym_imp, "qty": 50_000, "avg_cost": 2.60065, "market_value": 129_000.0},
        {"trade_date": "2024-06-05", "security_id": sym_imp, "qty": 50_000, "avg_cost": 2.60065, "market_value": 129_000.0},
        {"trade_date": "2024-10-10", "security_id": sym_imp, "qty": 50_000, "avg_cost": 2.60065, "market_value": imp_mv},
        {"trade_date": "2024-01-03", "security_id": sym_exp, "qty": 100_000, "avg_cost": 1.500375, "market_value": 150_000.0},
        {"trade_date": "2024-06-04", "security_id": sym_exp, "qty": 100_000, "avg_cost": 1.500375, "market_value": 140_000.0},
        {"trade_date": "2024-06-05", "security_id": sym_exp, "qty": 100_000, "avg_cost": 1.500375, "market_value": 140_000.0},
        {"trade_date": "2024-10-10", "security_id": sym_exp, "qty": 100_000, "avg_cost": 1.500375, "market_value": exp_mv},
    ]

    dl = bl1.reconcile_delist_settlements_from_frames({"trades": trades}, pd.DataFrame(pos_rows))
    assert dl["implicit_vanish_count"] == 1
    assert dl["explicit_trade_count"] == 1
    assert len(dl["delist_events"]) == 2
    by_sym = {ev["security_id"]: ev for ev in dl["delist_events"]}
    assert set(by_sym.keys()) == {sym_imp, sym_exp}
    assert sym_norm not in by_sym

    assert by_sym[sym_imp]["settlement_mode"] == "implicit_vanish"
    assert by_sym[sym_imp]["unbooked_delist_pnl_yuan"] == pytest.approx(imp_unbooked, abs=1e-6)
    assert by_sym[sym_exp]["settlement_mode"] == "explicit_trade"
    assert by_sym[sym_exp]["unbooked_delist_pnl_yuan"] == 0.0
    assert by_sym[sym_exp]["explicit_realized_pnl_yuan"] == pytest.approx(exp_rp, abs=1e-6)

    assert dl["total_unbooked_delist_pnl_yuan"] == pytest.approx(imp_unbooked, abs=1e-6)
    actual_dnav = imp_unbooked + exp_rp + (norm_rp - 1.10)
    booked_total = exp_rp + (norm_rp - 1.10)
    final_residual = (booked_total - actual_dnav) + dl["total_unbooked_delist_pnl_yuan"]
    assert final_residual == pytest.approx(0.0, abs=1e-6)


# ---------------------------------------------------------------------------
# 12. Optional positions.csv Sector Exposure Hook Tests (BL#21 Module B)
# ---------------------------------------------------------------------------
def _make_sector_bundle(
    day_sw01_pcts: list[float],
    *,
    unmapped_stocks_per_day: dict[int, int] | None = None,
    include_sector_cols: bool = True,
) -> tuple[dict[str, Any], pd.DataFrame, str]:
    """Build synthetic 120-stock bundle with controlled daily SW01 sector weights."""
    dates = [f"2024-06-{3 + i:02d}" for i in range(len(day_sw01_pcts))]
    exp, _, logs = _make_synthetic_bundle(dates=dates, peak_sector_weight=0.175)
    tot_stk_mv = 80_000_000.0
    tot_nav = 100_000_000.0
    unmapped_map = unmapped_stocks_per_day or {}

    pos_rows: list[dict[str, Any]] = []
    for d_idx, (dt_str, sw01_pct) in enumerate(zip(dates, day_sw01_pcts, strict=True)):
        n_unmapped = unmapped_map.get(d_idx, 0)
        sw01_mv_each = (tot_stk_mv * (sw01_pct / 100.0)) / 24.0
        other_mv_each = (tot_stk_mv * ((100.0 - sw01_pct) / 100.0)) / 96.0
        for i in range(24):
            row: dict[str, Any] = {
                "trade_date": dt_str,
                "security_id": f"60{i:04d}.SH",
                "qty": int(sw01_mv_each / 10.0),
                "sellable_qty": int(sw01_mv_each / 10.0),
                "avg_cost": 10.0,
                "close_price": 10.0,
                "market_value": sw01_mv_each,
                "weight": sw01_mv_each / tot_nav,
            }
            if include_sector_cols:
                row["sector_code"] = "SW01"
                row["sector_name"] = "电子"
            pos_rows.append(row)
        for j in range(96):
            sec_i = 2 + (j % 24)
            row = {
                "trade_date": dt_str,
                "security_id": f"60{200 + j:04d}.SH",
                "qty": int(other_mv_each / 10.0),
                "sellable_qty": int(other_mv_each / 10.0),
                "avg_cost": 10.0,
                "close_price": 10.0,
                "market_value": other_mv_each,
                "weight": other_mv_each / tot_nav,
            }
            if include_sector_cols:
                if j < n_unmapped:
                    row["sector_code"] = ""
                    row["sector_name"] = None
                else:
                    row["sector_code"] = f"SW{sec_i:02d}"
                    row["sector_name"] = f"申万行业{sec_i:02d}"
            pos_rows.append(row)

    return exp, pd.DataFrame(pos_rows), logs


def test_sector_exposure_hook_missing_columns_silent_skip_zero_regression() -> None:
    """Missing sector_code / sector_name silently skips with available=False & exit code unchanged."""
    exp, pos, logs = _make_sector_bundle([16.0, 17.0, 16.5], include_sector_cols=False)
    hook = eod.evaluate_positions_sector_exposure(pos)
    assert hook["available"] is False
    assert hook["status"] == eod.STATUS_SKIPPED
    assert hook["missing_columns"] == ["sector_code", "sector_name"]
    assert hook["reasons"] == []

    # Partial column presence (only sector_code) also cleanly skips
    pos_partial = pos.copy()
    pos_partial["sector_code"] = "SW01"
    hook_partial = eod.evaluate_positions_sector_exposure(pos_partial)
    assert hook_partial["available"] is False
    assert hook_partial["status"] == eod.STATUS_SKIPPED
    assert hook_partial["missing_columns"] == ["sector_name"]

    rep = eod.reconcile_export_bundle(
        bt_id=9501, exp=exp, pos=pos, logs_text=logs, pr254_audit=_make_pr254_audit()
    )
    assert rep["sector_exposure"]["available"] is False
    assert rep["sector_exposure"]["status"] == eod.STATUS_SKIPPED
    assert rep["redlines"][4]["status"] == eod.STATUS_OK
    assert rep["overall_status"] == eod.STATUS_OK
    assert rep["exit_code"] == eod.EXIT_OK


def test_sector_exposure_hook_active_ok_le_20pct() -> None:
    """Present columns with all daily sector weights safely <= 20% -> OK & exit code 0."""
    exp, pos, logs = _make_sector_bundle([15.0, 17.5, 18.0, 16.5])
    rep = eod.reconcile_export_bundle(
        bt_id=9502, exp=exp, pos=pos, logs_text=logs, pr254_audit=_make_pr254_audit()
    )
    sec = rep["sector_exposure"]
    assert sec["available"] is True
    assert sec["status"] == eod.STATUS_OK
    assert sec["peak_sector_weight_pct"] == pytest.approx(18.0, abs=1e-4)
    assert sec["peak_sector_code"] == "SW01"
    assert sec["peak_sector_name"] == "电子"
    assert sec["peak_sector_date"] == "2024-06-05"
    assert sec["max_consec_days_over_20"] == 0
    assert sec["unmapped_weight_pct"] == 0.0

    rl5 = rep["redlines"][4]
    assert rl5["status"] == eod.STATUS_OK
    assert rl5["sector_exposure_available"] is True
    assert rl5["peak_sector_code"] == "SW01"
    assert rl5["peak_sector_name"] == "电子"
    assert rep["overall_status"] == eod.STATUS_OK
    assert rep["exit_code"] == eod.EXIT_OK

    md = eod.render_eod_markdown(
        {
            "oos_firewall": {
                "cutoff": "2025-01-01",
                "study_guard": {"study_id": 24, "seg2_status": "LOCKED", "seg2_unlocked_at": None},
                "as_of": None,
                "passed": True,
            },
            "overall_status": rep["overall_status"],
            "exit_code": rep["exit_code"],
            "reports": [rep],
        }
    )
    assert "SW01" in md and "电子" in md and "2024-06-05" in md and "18.00%" in md


@pytest.mark.parametrize(
    ("day_pcts", "expected_consec"),
    [
        ([16.0, 20.4, 17.5, 16.5], 1),
        ([16.0, 20.4, 20.2, 17.5], 2),
    ],
)
def test_sector_exposure_hook_soft_breach_1_to_2_days_warn(
    day_pcts: list[float], expected_consec: int
) -> None:
    """Soft breach: 1-2 consecutive days > 20.0% -> WARNING & exit code 1."""
    exp, pos, logs = _make_sector_bundle(day_pcts)
    rep = eod.reconcile_export_bundle(
        bt_id=9503, exp=exp, pos=pos, logs_text=logs, pr254_audit=_make_pr254_audit()
    )
    sec = rep["sector_exposure"]
    assert sec["available"] is True
    assert sec["status"] == eod.STATUS_WARNING
    assert sec["max_consec_days_over_20"] == expected_consec
    assert sec["peak_sector_weight_pct"] == pytest.approx(20.4, abs=1e-4)
    assert rep["redlines"][4]["status"] == eod.STATUS_WARNING
    assert rep["overall_status"] == eod.STATUS_WARNING
    assert rep["exit_code"] == eod.EXIT_WARNING


def test_sector_exposure_hook_hard_breach_ge_3_days_critical_and_as_of() -> None:
    """Hard breach: >= 3 consecutive days > 20.0% -> CRITICAL & CLI exit code 2."""
    exp, pos, logs = _make_sector_bundle([16.0, 20.4, 20.8, 20.3, 17.0])
    rep = eod.reconcile_export_bundle(
        bt_id=9504, exp=exp, pos=pos, logs_text=logs, pr254_audit=_make_pr254_audit()
    )
    sec = rep["sector_exposure"]
    assert sec["available"] is True
    assert sec["status"] == eod.STATUS_CRITICAL
    assert sec["max_consec_days_over_20"] == 3
    assert sec["peak_sector_weight_pct"] == pytest.approx(20.8, abs=1e-4)
    assert sec["peak_sector_code"] == "SW01"
    assert sec["peak_sector_date"] == "2024-06-05"
    assert rep["redlines"][4]["status"] == eod.STATUS_CRITICAL
    assert rep["overall_status"] == eod.STATUS_CRITICAL
    assert rep["exit_code"] == eod.EXIT_CRITICAL

    # Single-day --as-of on day 2 of breach (2024-06-05) -> WARNING (2 consecutive days)
    rep_day2 = eod.reconcile_export_bundle(
        bt_id=9504, exp=exp, pos=pos, logs_text=logs, pr254_audit=_make_pr254_audit(), as_of="2024-06-05"
    )
    assert rep_day2["sector_exposure"]["max_consec_days_over_20"] == 2
    assert rep_day2["overall_status"] == eod.STATUS_WARNING
    assert rep_day2["exit_code"] == eod.EXIT_WARNING

    # Single-day --as-of on day 3 of breach (2024-06-06) -> CRITICAL (3 consecutive days)
    rep_day3 = eod.reconcile_export_bundle(
        bt_id=9504, exp=exp, pos=pos, logs_text=logs, pr254_audit=_make_pr254_audit(), as_of="2024-06-06"
    )
    assert rep_day3["sector_exposure"]["max_consec_days_over_20"] == 3
    assert rep_day3["overall_status"] == eod.STATUS_CRITICAL
    assert rep_day3["exit_code"] == eod.EXIT_CRITICAL


def test_sector_exposure_hook_unmapped_null_sector_warning() -> None:
    """Null/empty sector_code or sector_name triggers unmapped_weight_pct WARNING & exit code 1."""
    # Day 1 has 2 unmapped stocks out of 96 other stocks (each ~0.875% -> ~1.75% unmapped weight)
    exp, pos, logs = _make_sector_bundle(
        [16.0, 16.0, 16.0],
        unmapped_stocks_per_day={1: 2},
    )
    rep = eod.reconcile_export_bundle(
        bt_id=9505, exp=exp, pos=pos, logs_text=logs, pr254_audit=_make_pr254_audit()
    )
    sec = rep["sector_exposure"]
    assert sec["available"] is True
    assert sec["status"] == eod.STATUS_WARNING
    assert sec["unmapped_stock_rows"] == 2
    assert sec["max_daily_unmapped_weight_pct"] == pytest.approx(2.0 * 84.0 / 96.0, abs=1e-4)
    assert sec["unmapped_weight_pct"] > 0.5
    assert sec["max_unmapped_date"] == "2024-06-04"
    assert any("未映射行业权重" in r for r in sec["reasons"])

    rl5 = rep["redlines"][4]
    assert rl5["status"] == eod.STATUS_WARNING
    assert any("未映射行业持仓" in r for r in rl5["reasons"])
    assert rep["overall_status"] == eod.STATUS_WARNING
    assert rep["exit_code"] == eod.EXIT_WARNING
