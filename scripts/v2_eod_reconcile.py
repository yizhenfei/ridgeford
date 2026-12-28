"""Production EOD Risk Patrol & PR #254 Accounting Reconciliation CLI (Zero New Backtests).

Operationalizes the 6 quantitative risk monitoring redlines from Study 24 Backlog #9 (O1)
and the PR #254 trade-level `realized_pnl` Delta-NAV / IF-IC / delisting reconciliation SOP
for Ridgeford v2 (`ridgeford_abs_v2_pre v2.2.0-pre, build_id=58`, unified P1* 3-tier suite).

Core Capabilities:
  1. Single-backtest full-period or single-day cross-section EOD patrol:
       `--bt-id <ID> [--as-of YYYY-MM-DD]`
  2. One-click champion suite patrol (`BT#2255 / BT#2332 / BT#2331`):
       `--preset champions [--as-of YYYY-MM-DD]`
  3. Hard OOS firewall enforcement:
       - `Study 24 Seg2 == LOCKED` (`unlocked_at is None`, `current_segment_seq == 1`)
       - `max(trade_date) < 2025-01-01` across equity curves, positions, and trades
       - `--as-of < 2025-01-01`
  4. Six Runbook Redlines (`OK / WARNING / CRITICAL`):
       - RL1: Futures EOD margin utilization (`EOD peak_mu`) & maintenance coverage
       - RL2: Cross-subportfolio top-up frequency (`stk -> fut`) & 85% cash-cap truncation
       - RL3: `IC` roll daily market volume share & `D-0` expiry residual position
       - RL4: Equity partial fill rate & non-limit/non-suspension rejection / liquidation
       - RL5: Shenwan single-sector 20% cap, Top-10 concentration, `N_eff >= 110`, single-stock 300 bps
       - RL6: Suspension (`>= 5d`), consecutive limit-down (`>= 2d`), `< 1.50` CNY warning,
              `< 1.20` CNY face-value delisting & delisting write-off emergency
  5. PR #254 Trade-Level Accounting Closure (`PASS / FAIL`):
       - Close-fill `realized_pnl` coverage == 100.00%, `0` NaN/Inf
       - Ex-div-free closed stock max abs diff == `0.000000` CNY
       - Independent `IF / IC` leg calculator parity
       - Delta-NAV residual after 4dp `avg_cost` unrounding & delisting reconciliation `<= 0.05 bps`
  6. Deterministic Exit Codes:
       - `0`: All 6 redlines `OK`, PR #254 `PASS`, OOS clean
       - `1`: At least one `WARNING` (non-blocking), zero `CRITICAL`, PR #254 `PASS`, OOS clean
       - `2`: Any `CRITICAL`, OR PR #254 `FAIL`, OR OOS firewall violation

Usage:
    # One-click champion EOD patrol (zero new backtests)
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/v2_eod_reconcile.py --preset champions

    # Single-day cross-sectional patrol on BT#2242
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/v2_eod_reconcile.py --bt-id 2242 --as-of 2024-12-31
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_stage1bc import parse_v2_logs
from analyze_v2_wangshu_bl1 import run_pr254_with_delist
from audit_v2_delisting_tail import (
    STOCK_NAMES,
    _round_fen,
    is_stock_symbol,
)
from v2_m2_intake_pipeline import (
    CANONICAL_CHAMPION_TIERS,
    DEFAULT_STUDY,
    LEGACY_P1SS_CHAMPION_TIERS,
    LEGACY_P1STAR_CHAMPION_TIERS,
    LEGACY_P2_CHAMPION_TIERS,
    OOS_CUTOFF,
    _hydrate_cached_exports,
    fetch_study_json,
    resolve_export_base,
    validate_study_guard_payload,
)

DEFAULT_EXPORT_BASE: Path = resolve_export_base()
from v2_redteam_stress_suite import (
    FUT_INIT_MARGIN_RATE,
    FUT_MAINT_MARGIN_RATE,
    MIN_TRANSFER_YUAN,
    assert_oos_clean,
    load_export_bundle,
    reconstruct_daily_futures_pnl,
)

# ---------------------------------------------------------------------------
# Constants, Severity Levels & Runbook Threshold Contracts
# ---------------------------------------------------------------------------
STATUS_OK = "OK"
STATUS_WARNING = "WARNING"
STATUS_CRITICAL = "CRITICAL"
STATUS_SKIPPED = "SKIPPED"
PR254_PASS = "PASS"
PR254_FAIL = "FAIL"

POSITIONS_SECTOR_COLUMNS: tuple[str, str] = ("sector_code", "sector_name")

EXIT_OK = 0
EXIT_WARNING = 1
EXIT_CRITICAL = 2

SEVERITY_RANK: dict[str, int] = {
    STATUS_OK: 0,
    STATUS_WARNING: 1,
    STATUS_CRITICAL: 2,
}

# Single source of truth for Backlog #9 §3.4 & Production Runbook §2 redlines
REDLINE_THRESHOLDS: dict[str, float] = {
    # RL1: Futures EOD margin utilization & maintenance margin coverage
    "rl1_eod_mu_warn_80_20_pct": 55.0,
    "rl1_eod_mu_warn_85_15_pct": 50.0,
    "rl1_eod_mu_crit_safety_pct": 65.0,
    "rl1_eod_mu_crit_breaker_pct": 75.0,
    "rl1_maint_cov_crit_x": 2.00,
    # RL2: Cross-subportfolio top-up frequency & 85% cash-cap truncation
    "rl2_rolling_5d_to_fut_warn_count": 2.0,
    "rl2_single_to_fut_warn_pct_of_fut_init": 25.0,
    "rl2_consec_cash_cap_crit_days": 2.0,
    # RL3: IC roll volume share & D-0 expiry residual
    "rl3_r3a_ic_vol_warn_pct": 0.45,
    "rl3_r3a_ic_vol_crit_pct": 0.50,
    "rl3_r1_ic_vol_warn_pct": 0.85,
    "rl3_r1_ic_vol_crit_pct": 1.00,
    "rl3_d0_roll_share_crit_pct": 2.0,
    # RL4: Stock partial fill rate & non-limit/non-suspension rejection
    "rl4_monthly_partial_warn_count": 2.0,
    "rl4_rolling_20d_partial_warn_bps": 20.0,
    "rl4_non_limit_rejected_crit_count": 1.0,
    "rl4_consec_partial_days_crit": 2.0,
    # RL5: Sector peak, Top-10 concentration, N_eff & single-stock cap
    "rl5_sector_warn_pct": 19.0,
    "rl5_sector_crit_pct": 20.0,
    "rl5_sector_over_20_crit_consec_days": 2.0,
    "rl5_unmapped_sector_warn_pct": 0.05,
    "rl5_top10_warn_pct": 12.5,
    "rl5_neff_warn_min": 110.0,
    "rl5_single_nav_crit_pct": 3.00,
    # RL6: Suspension / consecutive limit-down / face-value delisting guard
    "rl6_low_price_warn_cny": 1.50,
    "rl6_low_price_crit_cny": 1.20,
    "rl6_susp_warn_days": 5.0,
    "rl6_consec_limit_down_warn_days": 2.0,
    # PR #254 Accounting Closure
    "pr254_close_coverage_req_pct": 100.0,
    "pr254_clean_stock_max_diff_yuan": 0.0001,
    "pr254_max_abs_nav_residual_bps": 0.05,
}

PRESET_DEFINITIONS: dict[str, list[dict[str, Any]]] = {
    "champions": [
        {
            "bt": int(t["base_bt"]),
            "tier_id": str(t["tier_id"]),
            "label": str(t["label"]),
            "split": str(t["split"]),
            "hedge_ratio_pct": int(t["hedge_ratio_pct"]),
        }
        for t in CANONICAL_CHAMPION_TIERS
    ],
    "legacy-p1ss": [
        {
            "bt": int(t["base_bt"]),
            "tier_id": str(t["tier_id"]),
            "label": str(t["label"]),
            "split": str(t["split"]),
            "hedge_ratio_pct": int(t["hedge_ratio_pct"]),
        }
        for t in LEGACY_P1SS_CHAMPION_TIERS
    ],
    "legacy-p1star": [
        {
            "bt": int(t["base_bt"]),
            "tier_id": str(t["tier_id"]),
            "label": str(t["label"]),
            "split": str(t["split"]),
            "hedge_ratio_pct": int(t["hedge_ratio_pct"]),
        }
        for t in LEGACY_P1STAR_CHAMPION_TIERS
    ],
    "legacy-p2": [
        {
            "bt": int(t["base_bt"]),
            "tier_id": str(t["tier_id"]),
            "label": str(t["label"]),
            "split": str(t["split"]),
            "hedge_ratio_pct": int(t["hedge_ratio_pct"]),
        }
        for t in LEGACY_P2_CHAMPION_TIERS
    ],
}


class OosFirewallViolation(AssertionError):
    """Raised whenever an input date, Study Seg2 state, or export breaches OOS < 2025-01-01."""


# ---------------------------------------------------------------------------
# OOS Firewall Helpers
# ---------------------------------------------------------------------------
def assert_as_of_in_sample(as_of: str | None) -> str | None:
    """Validate optional `--as-of YYYY-MM-DD` format and strict `< 2025-01-01` OOS firewall."""
    if as_of is None:
        return None
    s = str(as_of).strip()
    try:
        dt.date.fromisoformat(s)
    except ValueError as exc:
        raise ValueError(f"Invalid --as-of date '{as_of}'; expected YYYY-MM-DD") from exc
    if s >= OOS_CUTOFF:
        raise OosFirewallViolation(
            f"OOS FIREWALL VIOLATION: --as-of={s} >= {OOS_CUTOFF} is strictly prohibited"
        )
    return s


def assert_export_in_sample(
    exp: dict[str, Any], pos: pd.DataFrame, label: str
) -> None:
    """Assert every trade_date in equity_curve, positions, and trades is `< 2025-01-01`."""
    try:
        assert_oos_clean([r["trade_date"] for r in exp.get("equity_curve") or []], f"{label}:ec")
        if not pos.empty:
            assert_oos_clean(pos["trade_date"], f"{label}:positions")
        if exp.get("trades"):
            assert_oos_clean([t["trade_date"] for t in exp["trades"]], f"{label}:trades")
    except AssertionError as exc:
        raise OosFirewallViolation(str(exc)) from exc


# ---------------------------------------------------------------------------
# Pure Redline Evaluators (RL1 .. RL6) & PR #254 Closure Evaluator
# ---------------------------------------------------------------------------
def _max_severity(*statuses: str) -> str:
    return max(statuses, key=lambda s: SEVERITY_RANK[s])


def evaluate_rl1_fut_eod_margin(
    *,
    eod_mu_pct: float,
    maint_cov_x: float,
    split: str,
    peak_date: str | None = None,
    window_924_eod_mu_pct: float | None = None,
) -> dict[str, Any]:
    """RL1: Futures EOD margin utilization (`EOD peak_mu`) & maintenance coverage."""
    is_80_20 = split.strip() == "80/20"
    warn_thr = (
        REDLINE_THRESHOLDS["rl1_eod_mu_warn_80_20_pct"]
        if is_80_20
        else REDLINE_THRESHOLDS["rl1_eod_mu_warn_85_15_pct"]
    )
    crit_safety = REDLINE_THRESHOLDS["rl1_eod_mu_crit_safety_pct"]
    crit_breaker = REDLINE_THRESHOLDS["rl1_eod_mu_crit_breaker_pct"]
    cov_crit = REDLINE_THRESHOLDS["rl1_maint_cov_crit_x"]

    reasons: list[str] = []
    status = STATUS_OK
    if eod_mu_pct >= crit_breaker - 1e-12:
        status = STATUS_CRITICAL
        reasons.append(f"EOD peak_mu={eod_mu_pct:.2f}% >= {crit_breaker:.0f}% (RT-G8 熔断线)")
    elif eod_mu_pct >= crit_safety - 1e-12:
        status = STATUS_CRITICAL
        reasons.append(f"EOD peak_mu={eod_mu_pct:.2f}% >= {crit_safety:.0f}% (安全红线)")
    elif eod_mu_pct >= warn_thr - 1e-12:
        status = STATUS_WARNING
        reasons.append(f"EOD peak_mu={eod_mu_pct:.2f}% >= {warn_thr:.0f}% ({split} 预警线)")

    if math.isfinite(maint_cov_x) and maint_cov_x <= cov_crit + 1e-12:
        status = STATUS_CRITICAL
        reasons.append(f"maint_cov={maint_cov_x:.2f}x <= {cov_crit:.2f}x")

    return {
        "id": "RL1",
        "name": "期货盘后保证金占用 (EOD peak_mu) 与维持覆盖",
        "status": status,
        "split": split,
        "eod_mu_pct": round(eod_mu_pct, 2),
        "peak_date": peak_date,
        "window_924_eod_mu_pct": (
            round(window_924_eod_mu_pct, 2) if window_924_eod_mu_pct is not None else None
        ),
        "maint_cov_x": round(maint_cov_x, 2) if math.isfinite(maint_cov_x) else None,
        "thresholds": {
            "warn_eod_mu_pct": warn_thr,
            "crit_safety_pct": crit_safety,
            "crit_breaker_pct": crit_breaker,
            "crit_maint_cov_x": cov_crit,
        },
        "reasons": reasons,
    }


def evaluate_rl2_cash_transfer(
    *,
    rolling_5d_to_fut_count: int,
    max_single_to_fut_pct_of_fut_init: float,
    max_consec_cash_cap_days: int,
    total_to_fut_count: int = 0,
    total_to_stk_count: int = 0,
    total_cash_cap_days: int = 0,
    peak_5d_date: str | None = None,
    peak_single_date: str | None = None,
    peak_cap_date: str | None = None,
) -> dict[str, Any]:
    """RL2: Cross-subportfolio top-up frequency (`stk -> fut`) & 85% cash-cap truncation."""
    warn_5d = int(REDLINE_THRESHOLDS["rl2_rolling_5d_to_fut_warn_count"])
    warn_single = REDLINE_THRESHOLDS["rl2_single_to_fut_warn_pct_of_fut_init"]
    crit_cap = int(REDLINE_THRESHOLDS["rl2_consec_cash_cap_crit_days"])

    reasons: list[str] = []
    status = STATUS_OK

    if max_consec_cash_cap_days >= crit_cap:
        status = STATUS_CRITICAL
        reasons.append(
            f"股票可用现金不足触发 85% 截断连续 {max_consec_cash_cap_days} 日 >= {crit_cap} 日"
            + (f" ({peak_cap_date})" if peak_cap_date else "")
        )

    if rolling_5d_to_fut_count >= warn_5d:
        status = _max_severity(status, STATUS_WARNING)
        reasons.append(
            f"5 交易日内补血 {rolling_5d_to_fut_count} 次 >= {warn_5d} 次"
            + (f" ({peak_5d_date})" if peak_5d_date else "")
        )

    if max_single_to_fut_pct_of_fut_init > warn_single + 1e-12:
        status = _max_severity(status, STATUS_WARNING)
        reasons.append(
            f"单笔补血占期货初配 {max_single_to_fut_pct_of_fut_init:.2f}% > {warn_single:.0f}%"
            + (f" ({peak_single_date})" if peak_single_date else "")
        )

    return {
        "id": "RL2",
        "name": "跨子户补血频次与 85% 现金垫截断",
        "status": status,
        "rolling_5d_to_fut_count": rolling_5d_to_fut_count,
        "max_single_to_fut_pct_of_fut_init": round(max_single_to_fut_pct_of_fut_init, 2),
        "max_consec_cash_cap_days": max_consec_cash_cap_days,
        "total_to_fut_count": total_to_fut_count,
        "total_to_stk_count": total_to_stk_count,
        "total_cash_cap_days": total_cash_cap_days,
        "peak_5d_date": peak_5d_date,
        "peak_single_date": peak_single_date,
        "peak_cap_date": peak_cap_date,
        "thresholds": {
            "warn_5d_count": warn_5d,
            "warn_single_pct_of_fut_init": warn_single,
            "crit_consec_cash_cap_days": crit_cap,
        },
        "reasons": reasons,
    }


def evaluate_rl3_ic_roll_and_d0(
    *,
    roll_policy: str,
    ic_vol_share_pct: float,
    d0_roll_share_pct: float,
    non_dom_fallbacks: int = 0,
    d0_open_residual_contracts: int = 0,
) -> dict[str, Any]:
    """RL3: `IC` roll daily market volume share & `D-0` delivery day clearance."""
    pol = roll_policy.upper()
    is_r3a = pol == "STAGGERED"
    warn_ic = (
        REDLINE_THRESHOLDS["rl3_r3a_ic_vol_warn_pct"]
        if is_r3a
        else REDLINE_THRESHOLDS["rl3_r1_ic_vol_warn_pct"]
    )
    crit_ic = (
        REDLINE_THRESHOLDS["rl3_r3a_ic_vol_crit_pct"]
        if is_r3a
        else REDLINE_THRESHOLDS["rl3_r1_ic_vol_crit_pct"]
    )
    crit_d0 = REDLINE_THRESHOLDS["rl3_d0_roll_share_crit_pct"]

    reasons: list[str] = []
    status = STATUS_OK

    if ic_vol_share_pct >= crit_ic - 1e-12:
        status = STATUS_CRITICAL
        reasons.append(f"IC 展期量比 {ic_vol_share_pct:.3f}% >= {crit_ic:.2f}% ({pol})")
    elif ic_vol_share_pct >= warn_ic - 1e-12:
        status = _max_severity(status, STATUS_WARNING)
        reasons.append(f"IC 展期量比 {ic_vol_share_pct:.3f}% >= {warn_ic:.2f}% ({pol})")

    if d0_roll_share_pct > crit_d0 + 1e-12:
        status = STATUS_CRITICAL
        reasons.append(f"D-0 交割日展期占比 {d0_roll_share_pct:.2f}% > {crit_d0:.1f}%")

    if non_dom_fallbacks > 0:
        status = STATUS_CRITICAL
        reasons.append(f"非主力合约展期回退 {non_dom_fallbacks} 次 > 0")

    if d0_open_residual_contracts > 0:
        status = STATUS_CRITICAL
        reasons.append(f"交割日盘后仍有到期合约未清零持仓 {d0_open_residual_contracts} 手")

    return {
        "id": "RL3",
        "name": "IC 展期市场量比与 D-0 交割日清零",
        "status": status,
        "roll_policy": pol,
        "ic_vol_share_pct": round(ic_vol_share_pct, 3),
        "d0_roll_share_pct": round(d0_roll_share_pct, 2),
        "non_dom_fallbacks": non_dom_fallbacks,
        "d0_open_residual_contracts": d0_open_residual_contracts,
        "thresholds": {
            "warn_ic_vol_pct": warn_ic,
            "crit_ic_vol_pct": crit_ic,
            "crit_d0_pct": crit_d0,
        },
        "reasons": reasons,
    }


def evaluate_rl4_exec_partial_and_reject(
    *,
    total_fills: int,
    partial_fill_count: int,
    monthly_partial_fills: int,
    rolling_20d_partial_bps: float,
    non_limit_suspended_rejected: int,
    consec_partial_fill_days: int = 0,
    liquidations: int = 0,
) -> dict[str, Any]:
    """RL4: Stock partial fill rate, non-limit/non-suspension rejections & liquidations."""
    warn_m_pf = int(REDLINE_THRESHOLDS["rl4_monthly_partial_warn_count"])
    warn_20d_bps = REDLINE_THRESHOLDS["rl4_rolling_20d_partial_warn_bps"]
    crit_rej = int(REDLINE_THRESHOLDS["rl4_non_limit_rejected_crit_count"])
    crit_consec = int(REDLINE_THRESHOLDS["rl4_consec_partial_days_crit"])

    overall_pf_bps = (partial_fill_count / total_fills * 10_000.0) if total_fills > 0 else 0.0
    reasons: list[str] = []
    status = STATUS_OK

    if non_limit_suspended_rejected >= crit_rej:
        status = STATUS_CRITICAL
        reasons.append(f"非涨跌停/停牌原因拒单 {non_limit_suspended_rejected} 笔 >= {crit_rej}")

    if liquidations > 0:
        status = STATUS_CRITICAL
        reasons.append(f"发生强平事件 {liquidations} 次")

    if consec_partial_fill_days >= crit_consec:
        status = STATUS_CRITICAL
        reasons.append(f"连续 {consec_partial_fill_days} 日部分成交未补齐 >= {crit_consec} 日")

    if monthly_partial_fills >= warn_m_pf:
        status = _max_severity(status, STATUS_WARNING)
        reasons.append(f"月度部分成交 {monthly_partial_fills} 笔 >= {warn_m_pf} 笔")

    if rolling_20d_partial_bps > warn_20d_bps + 1e-12:
        status = _max_severity(status, STATUS_WARNING)
        reasons.append(f"滚动 20 日部分成交率 {rolling_20d_partial_bps:.2f} bps > {warn_20d_bps:.0f} bps")

    return {
        "id": "RL4",
        "name": "股票部分成交率与非涨跌停拒单",
        "status": status,
        "total_fills": total_fills,
        "partial_fill_count": partial_fill_count,
        "overall_partial_bps": round(overall_pf_bps, 2),
        "monthly_partial_fills": monthly_partial_fills,
        "rolling_20d_partial_bps": round(rolling_20d_partial_bps, 2),
        "non_limit_suspended_rejected": non_limit_suspended_rejected,
        "consec_partial_fill_days": consec_partial_fill_days,
        "liquidations": liquidations,
        "thresholds": {
            "warn_monthly_partial": warn_m_pf,
            "warn_rolling_20d_bps": warn_20d_bps,
            "crit_non_limit_rejected": crit_rej,
            "crit_consec_partial_days": crit_consec,
        },
        "reasons": reasons,
    }


def evaluate_rl5_sector_and_concentration(
    *,
    peak_sector_weight_pct: float | None,
    sector_over_20_consec_days: int,
    top10_stk_pct: float,
    n_eff: float,
    max_single_nav_weight_pct: float,
    top10_date: str | None = None,
    neff_date: str | None = None,
    single_date: str | None = None,
    single_symbol: str | None = None,
    peak_sector_code: str | None = None,
    peak_sector_name: str | None = None,
    peak_sector_date: str | None = None,
    unmapped_sector_weight_pct: float | None = None,
    max_daily_unmapped_sector_weight_pct: float | None = None,
    max_unmapped_sector_date: str | None = None,
    sector_exposure_available: bool = False,
) -> dict[str, Any]:
    """RL5: Shenwan single-sector 20% cap, Top-10 concentration, N_eff & single-stock 300 bps."""
    warn_sec = REDLINE_THRESHOLDS["rl5_sector_warn_pct"]
    crit_sec = REDLINE_THRESHOLDS["rl5_sector_crit_pct"]
    crit_sec_days = int(REDLINE_THRESHOLDS["rl5_sector_over_20_crit_consec_days"])
    warn_unmapped = REDLINE_THRESHOLDS["rl5_unmapped_sector_warn_pct"]
    warn_top10 = REDLINE_THRESHOLDS["rl5_top10_warn_pct"]
    warn_neff = REDLINE_THRESHOLDS["rl5_neff_warn_min"]
    crit_single = REDLINE_THRESHOLDS["rl5_single_nav_crit_pct"]

    reasons: list[str] = []
    status = STATUS_OK

    if max_single_nav_weight_pct > crit_single + 1e-12:
        status = STATUS_CRITICAL
        sym_tag = f" {single_symbol}" if single_symbol else ""
        dt_tag = f" ({single_date})" if single_date else ""
        reasons.append(
            f"单票占总权益 {max_single_nav_weight_pct:.2f}% > {crit_single:.2f}% (300 bps){sym_tag}{dt_tag}"
        )

    sec_tag_parts = [p for p in (peak_sector_code, peak_sector_name) if p]
    sec_tag = ""
    if sec_tag_parts or peak_sector_date:
        label_s = " ".join(sec_tag_parts)
        dt_s = f" @ {peak_sector_date}" if peak_sector_date else ""
        sec_tag = f" [{label_s}{dt_s}]".replace("[ @ ", "[@ ")

    if peak_sector_weight_pct is not None:
        if peak_sector_weight_pct > crit_sec + 1e-12 and sector_over_20_consec_days > crit_sec_days:
            status = STATUS_CRITICAL
            reasons.append(
                f"申万单行业峰值 {peak_sector_weight_pct:.2f}%{sec_tag} > {crit_sec:.1f}% "
                f"且持续 {sector_over_20_consec_days} 日 > {crit_sec_days} 日"
            )
        elif peak_sector_weight_pct > crit_sec + 1e-12:
            status = _max_severity(status, STATUS_WARNING)
            reasons.append(
                f"申万单行业峰值 {peak_sector_weight_pct:.2f}%{sec_tag} 瞬时越过 {crit_sec:.1f}% "
                f"(持续 {sector_over_20_consec_days} 日 <= {crit_sec_days} 日)"
            )
        elif peak_sector_weight_pct >= warn_sec - 1e-12:
            status = _max_severity(status, STATUS_WARNING)
            reasons.append(
                f"申万单行业峰值 {peak_sector_weight_pct:.2f}%{sec_tag} >= {warn_sec:.1f}% "
                f"(距 20% 顶余量 {crit_sec - peak_sector_weight_pct:+.2f}%)"
            )

    eff_max_unmapped = (
        max_daily_unmapped_sector_weight_pct
        if max_daily_unmapped_sector_weight_pct is not None
        else unmapped_sector_weight_pct
    )
    if (
        (eff_max_unmapped is not None and eff_max_unmapped > warn_unmapped + 1e-12)
        or (
            unmapped_sector_weight_pct is not None
            and unmapped_sector_weight_pct > warn_unmapped + 1e-12
        )
    ):
        status = _max_severity(status, STATUS_WARNING)
        avg_u = unmapped_sector_weight_pct if unmapped_sector_weight_pct is not None else eff_max_unmapped
        dt_u = f" @ {max_unmapped_sector_date}" if max_unmapped_sector_date else ""
        reasons.append(
            f"存在空值/未映射行业持仓 (权重 {avg_u:.2f}%, 单日峰 {eff_max_unmapped:.2f}%{dt_u} > {warn_unmapped:.2f}%)"
        )

    if top10_stk_pct >= warn_top10 - 1e-12:
        status = _max_severity(status, STATUS_WARNING)
        reasons.append(
            f"Top-10 权重 {top10_stk_pct:.2f}% >= {warn_top10:.1f}%"
            + (f" ({top10_date})" if top10_date else "")
        )

    if n_eff < warn_neff - 1e-12:
        status = _max_severity(status, STATUS_WARNING)
        reasons.append(
            f"有效持股数 N_eff={n_eff:.1f} < {warn_neff:.0f}"
            + (f" ({neff_date})" if neff_date else "")
        )

    return {
        "id": "RL5",
        "name": "申万单行业 20% 触顶、Top-10、N_eff 与单票 300 bps",
        "status": status,
        "sector_exposure_available": sector_exposure_available,
        "peak_sector_weight_pct": (
            round(peak_sector_weight_pct, 2) if peak_sector_weight_pct is not None else None
        ),
        "peak_sector_code": peak_sector_code,
        "peak_sector_name": peak_sector_name,
        "peak_sector_date": peak_sector_date,
        "sector_over_20_consec_days": sector_over_20_consec_days,
        "unmapped_sector_weight_pct": (
            round(unmapped_sector_weight_pct, 4)
            if unmapped_sector_weight_pct is not None
            else None
        ),
        "max_daily_unmapped_sector_weight_pct": (
            round(max_daily_unmapped_sector_weight_pct, 4)
            if max_daily_unmapped_sector_weight_pct is not None
            else None
        ),
        "max_unmapped_sector_date": max_unmapped_sector_date,
        "top10_stk_pct": round(top10_stk_pct, 2),
        "top10_date": top10_date,
        "n_eff": round(n_eff, 1),
        "neff_date": neff_date,
        "max_single_nav_weight_pct": round(max_single_nav_weight_pct, 2),
        "single_symbol": single_symbol,
        "single_date": single_date,
        "thresholds": {
            "warn_sector_pct": warn_sec,
            "crit_sector_pct": crit_sec,
            "crit_sector_consec_days": crit_sec_days,
            "warn_unmapped_sector_pct": warn_unmapped,
            "warn_top10_pct": warn_top10,
            "warn_neff_min": warn_neff,
            "crit_single_nav_pct": crit_single,
        },
        "reasons": reasons,
    }


def _normalize_sector_series(ser: pd.Series) -> pd.Series:
    return ser.fillna("").astype(str).str.strip().replace({"nan": "", "None": "", "null": ""})


def evaluate_positions_sector_exposure(
    pos: pd.DataFrame,
    *,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Optional `positions.csv` Shenwan sector exposure patrol hook (`sector_code`, `sector_name`).

    When either column is absent (current pre-release production exports), silently skips with
    `available=False, status="SKIPPED"` (zero errors, zero alerts, zero regression).
    When both columns are present, computes daily stock sector weights (`market_value / daily_total_stock_mv`),
    peak sector weight/code/name/date, longest consecutive days `> 20.0%`, `RL5` status,
    and unmapped/null sector weight share.
    """
    missing_cols = [c for c in POSITIONS_SECTOR_COLUMNS if c not in pos.columns]
    if missing_cols:
        return {
            "available": False,
            "status": STATUS_SKIPPED,
            "source": "positions.csv",
            "missing_columns": missing_cols,
            "peak_sector_weight_pct": None,
            "peak_sector_code": None,
            "peak_sector_name": None,
            "peak_sector_date": None,
            "over_20_days": 0,
            "max_consec_days_over_20": 0,
            "max_per_sector_consec_over_20": 0,
            "warn_days_ge_19": 0,
            "unmapped_weight_pct": None,
            "max_daily_unmapped_weight_pct": None,
            "max_unmapped_date": None,
            "unmapped_stock_rows": 0,
            "total_stock_rows": 0,
            "reasons": [],
        }

    s_pos = (
        pos[pos["security_id"].map(is_stock_symbol)].copy()
        if not pos.empty
        else pd.DataFrame(columns=list(pos.columns))
    )
    if not s_pos.empty:
        s_pos["trade_date"] = s_pos["trade_date"].astype(str)
        if as_of is not None:
            s_pos = s_pos[s_pos["trade_date"] <= as_of].copy()

    if s_pos.empty:
        return {
            "available": True,
            "status": STATUS_OK,
            "source": "positions.csv",
            "missing_columns": [],
            "peak_sector_weight_pct": None,
            "peak_sector_code": None,
            "peak_sector_name": None,
            "peak_sector_date": None,
            "over_20_days": 0,
            "max_consec_days_over_20": 0,
            "max_per_sector_consec_over_20": 0,
            "warn_days_ge_19": 0,
            "unmapped_weight_pct": 0.0,
            "max_daily_unmapped_weight_pct": 0.0,
            "max_unmapped_date": None,
            "unmapped_stock_rows": 0,
            "total_stock_rows": 0,
            "reasons": [],
        }

    s_pos["mv"] = pd.to_numeric(s_pos["market_value"], errors="coerce").fillna(0.0)
    s_pos["sector_code_clean"] = _normalize_sector_series(s_pos["sector_code"])
    s_pos["sector_name_clean"] = _normalize_sector_series(s_pos["sector_name"])
    s_pos["sector_mapped"] = (s_pos["sector_code_clean"] != "") & (s_pos["sector_name_clean"] != "")

    warn_sec = REDLINE_THRESHOLDS["rl5_sector_warn_pct"]
    crit_sec = REDLINE_THRESHOLDS["rl5_sector_crit_pct"]
    crit_sec_days = int(REDLINE_THRESHOLDS["rl5_sector_over_20_crit_consec_days"])
    warn_unmapped = REDLINE_THRESHOLDS["rl5_unmapped_sector_warn_pct"]

    peak_sec_pct: float | None = None
    peak_sec_code: str | None = None
    peak_sec_name: str | None = None
    peak_sec_date: str | None = None

    warn_days_ge_19 = 0
    over_20_days = 0
    cur_any_over_20 = 0
    max_consec_over_20 = 0
    per_sector_streak: dict[str, int] = {}
    max_per_sector_streak = 0

    total_mv_all = 0.0
    total_unmapped_mv = 0.0
    max_daily_unmapped_pct = 0.0
    max_unmapped_date: str | None = None

    asof_peak_pct: float | None = None
    asof_peak_code: str | None = None
    asof_peak_name: str | None = None
    asof_consec_over_20 = 0
    asof_per_sector_consec = 0
    asof_unmapped_pct = 0.0

    for dt_str, grp in s_pos.groupby("trade_date", sort=True):
        tot_mv = float(grp["mv"].sum())
        if tot_mv <= 0.0:
            continue
        dt_s = str(dt_str)
        unmapped_mv = float(grp.loc[~grp["sector_mapped"], "mv"].sum())
        day_unmapped_pct = (unmapped_mv / tot_mv) * 100.0
        total_mv_all += tot_mv
        total_unmapped_mv += unmapped_mv
        if day_unmapped_pct > max_daily_unmapped_pct + 1e-12:
            max_daily_unmapped_pct = day_unmapped_pct
            max_unmapped_date = dt_s

        mapped = grp[grp["sector_mapped"]]
        day_over_codes: set[str] = set()
        day_max_pct: float | None = None
        day_max_code: str | None = None
        day_max_name: str | None = None

        if not mapped.empty:
            sec_agg = mapped.groupby(["sector_code_clean", "sector_name_clean"])["mv"].sum()
            sec_pcts = (sec_agg / tot_mv) * 100.0
            idx_max = sec_pcts.idxmax()
            day_max_pct = float(sec_pcts.loc[idx_max])
            day_max_code = str(idx_max[0])
            day_max_name = str(idx_max[1])

            if peak_sec_pct is None or day_max_pct > peak_sec_pct:
                peak_sec_pct = day_max_pct
                peak_sec_code = day_max_code
                peak_sec_name = day_max_name
                peak_sec_date = dt_s

            if day_max_pct >= warn_sec - 1e-12:
                warn_days_ge_19 += 1

            for (scode, _sname), pct_val in sec_pcts.items():
                if float(pct_val) > crit_sec + 1e-12:
                    day_over_codes.add(str(scode))

        if day_over_codes:
            over_20_days += 1
            cur_any_over_20 += 1
            max_consec_over_20 = max(max_consec_over_20, cur_any_over_20)
        else:
            cur_any_over_20 = 0

        for scode in list(per_sector_streak.keys()):
            if scode not in day_over_codes:
                per_sector_streak[scode] = 0
        for scode in day_over_codes:
            per_sector_streak[scode] = per_sector_streak.get(scode, 0) + 1
            max_per_sector_streak = max(max_per_sector_streak, per_sector_streak[scode])

        if as_of is not None and dt_s == as_of:
            asof_peak_pct = day_max_pct
            asof_peak_code = day_max_code
            asof_peak_name = day_max_name
            asof_consec_over_20 = cur_any_over_20
            asof_per_sector_consec = max(per_sector_streak.values(), default=0)
            asof_unmapped_pct = day_unmapped_pct

    if as_of is not None:
        scope_rows = s_pos[s_pos["trade_date"] == as_of]
        eff_peak = asof_peak_pct
        eff_code = asof_peak_code
        eff_name = asof_peak_name
        eff_date = as_of if asof_peak_pct is not None else None
        eff_consec = asof_consec_over_20
        eff_per_sec_consec = asof_per_sector_consec
        eff_unmapped = asof_unmapped_pct
        eff_max_unmapped = asof_unmapped_pct
        eff_unmapped_date = as_of if asof_unmapped_pct > 0.0 else None
    else:
        scope_rows = s_pos
        eff_peak = peak_sec_pct
        eff_code = peak_sec_code
        eff_name = peak_sec_name
        eff_date = peak_sec_date
        eff_consec = max_consec_over_20
        eff_per_sec_consec = max_per_sector_streak
        eff_unmapped = (total_unmapped_mv / total_mv_all * 100.0) if total_mv_all > 0.0 else 0.0
        eff_max_unmapped = max_daily_unmapped_pct
        eff_unmapped_date = max_unmapped_date

    reasons: list[str] = []
    status = STATUS_OK
    sec_tag = (
        f" [{eff_code} {eff_name} @ {eff_date}]"
        if eff_code and eff_name and eff_date
        else ""
    )
    if eff_peak is not None:
        if eff_peak > crit_sec + 1e-12 and eff_consec > crit_sec_days:
            status = STATUS_CRITICAL
            reasons.append(
                f"申万单行业峰值 {eff_peak:.2f}%{sec_tag} > {crit_sec:.1f}% "
                f"且连续 {eff_consec} 日 >= {crit_sec_days + 1} 日"
            )
        elif eff_peak > crit_sec + 1e-12:
            status = _max_severity(status, STATUS_WARNING)
            reasons.append(
                f"申万单行业峰值 {eff_peak:.2f}%{sec_tag} 软越界 > {crit_sec:.1f}% "
                f"(连续 {eff_consec} 日 <= {crit_sec_days} 日)"
            )
        elif eff_peak >= warn_sec - 1e-12:
            status = _max_severity(status, STATUS_WARNING)
            reasons.append(
                f"申万单行业峰值 {eff_peak:.2f}%{sec_tag} >= {warn_sec:.1f}% "
                f"(距 {crit_sec:.1f}% 顶余量 {crit_sec - eff_peak:+.2f}%)"
            )

    if eff_max_unmapped > warn_unmapped + 1e-12 or eff_unmapped > warn_unmapped + 1e-12:
        status = _max_severity(status, STATUS_WARNING)
        dt_u = f" @ {eff_unmapped_date}" if eff_unmapped_date else ""
        reasons.append(
            f"空值/未映射行业权重 {eff_unmapped:.2f}% (单日峰 {eff_max_unmapped:.2f}%{dt_u} > {warn_unmapped:.2f}%)"
        )

    return {
        "available": True,
        "status": status,
        "source": "positions.csv",
        "missing_columns": [],
        "peak_sector_weight_pct": round(eff_peak, 4) if eff_peak is not None else None,
        "peak_sector_code": eff_code,
        "peak_sector_name": eff_name,
        "peak_sector_date": eff_date,
        "over_20_days": over_20_days,
        "max_consec_days_over_20": eff_consec,
        "max_per_sector_consec_over_20": eff_per_sec_consec,
        "warn_days_ge_19": warn_days_ge_19,
        "unmapped_weight_pct": round(eff_unmapped, 4),
        "max_daily_unmapped_weight_pct": round(eff_max_unmapped, 4),
        "max_unmapped_date": eff_unmapped_date,
        "unmapped_stock_rows": int((~scope_rows["sector_mapped"]).sum()),
        "total_stock_rows": len(scope_rows),
        "reasons": reasons,
    }


def evaluate_rl6_lockin_and_delisting(
    *,
    lt120_alerts: list[dict[str, Any]],
    lt150_alerts: list[dict[str, Any]],
    susp_alerts: list[dict[str, Any]],
    limit_down_alerts: list[dict[str, Any]],
    delist_events: list[dict[str, Any]],
    external_risk_alerts: list[str] | None = None,
) -> dict[str, Any]:
    """RL6: Suspension >=5d, consecutive limit-down >=2d, <1.50/<1.20 CNY & delisting guard."""
    reasons: list[str] = []
    status = STATUS_OK

    if lt120_alerts:
        status = STATUS_CRITICAL
        syms = ", ".join(sorted({a["security_id"] for a in lt120_alerts})[:5])
        reasons.append(f"存在 < 1.20 元面值退市濒危持仓 ({len(lt120_alerts)} 只: {syms})")

    implicit_delist = [
        e for e in delist_events if e.get("settlement_mode", "implicit_vanish") != "explicit_trade"
    ]
    explicit_delist = [
        e for e in delist_events if e.get("settlement_mode") == "explicit_trade"
    ]

    if implicit_delist:
        status = STATUS_CRITICAL
        syms = ", ".join(sorted({e["security_id"] for e in implicit_delist})[:5])
        reasons.append(f"发生退市注销/无成交清仓事件 ({len(implicit_delist)} 笔: {syms})")

    if explicit_delist:
        status = STATUS_CRITICAL
        syms = ", ".join(sorted({e["security_id"] for e in explicit_delist})[:5])
        reasons.append(f"发生退市显式核销事件 ({len(explicit_delist)} 笔, 已入 trades 计提: {syms})")

    if external_risk_alerts:
        status = STATUS_CRITICAL
        reasons.append(f"收到退市风险警示/年报难产公告 ({len(external_risk_alerts)} 条)")

    if lt150_alerts:
        status = _max_severity(status, STATUS_WARNING)
        syms = ", ".join(sorted({a["security_id"] for a in lt150_alerts})[:5])
        reasons.append(f"存在 < 1.50 元低价预警持仓 ({len(lt150_alerts)} 只: {syms})")

    if susp_alerts:
        status = _max_severity(status, STATUS_WARNING)
        max_sd = max(int(a["susp_days"]) for a in susp_alerts)
        reasons.append(f"停牌 >= 5 日预警 ({len(susp_alerts)} 只, 最长 {max_sd} 日)")

    if limit_down_alerts:
        status = _max_severity(status, STATUS_WARNING)
        max_ld = max(int(a["consec_limit_down_days"]) for a in limit_down_alerts)
        reasons.append(f"连续 >= 2 日跌停预警 ({len(limit_down_alerts)} 只, 最长 {max_ld} 连跌)")

    return {
        "id": "RL6",
        "name": "停牌 >= 5d / 连续跌停 / <1.50 元预警与 <1.20 元面值退市",
        "status": status,
        "lt120_count": len(lt120_alerts),
        "lt150_count": len(lt150_alerts),
        "susp_ge5d_count": len(susp_alerts),
        "consec_limit_down_ge2d_count": len(limit_down_alerts),
        "delist_event_count": len(delist_events),
        "implicit_delist_event_count": len(implicit_delist),
        "explicit_delist_event_count": len(explicit_delist),
        "external_risk_alerts": list(external_risk_alerts or []),
        "lt120_alerts": lt120_alerts,
        "lt150_alerts": lt150_alerts,
        "susp_alerts": susp_alerts,
        "limit_down_alerts": limit_down_alerts,
        "delist_events": delist_events,
        "thresholds": {
            "warn_low_price_cny": REDLINE_THRESHOLDS["rl6_low_price_warn_cny"],
            "crit_low_price_cny": REDLINE_THRESHOLDS["rl6_low_price_crit_cny"],
            "warn_susp_days": int(REDLINE_THRESHOLDS["rl6_susp_warn_days"]),
            "warn_consec_limit_down_days": int(
                REDLINE_THRESHOLDS["rl6_consec_limit_down_warn_days"]
            ),
        },
        "reasons": reasons,
    }


def evaluate_pr254_closure_pure(pr254_audit: dict[str, Any]) -> dict[str, Any]:
    """Evaluate PR #254 trade-level realized_pnl Delta-NAV closure & IF/IC accounting."""
    nc = pr254_audit["nav_closure"]
    fl = pr254_audit["futures_leg_audit"]
    pf = nc["csv_4dp_rounding_proof"]
    dl = pr254_audit["delist_reconciliation"]

    close_cov = float(pr254_audit["close_coverage_pct"])
    nan_cnt = int(pr254_audit.get("nan_inf_count", 0))
    clean_max_diff = float(pf["clean_closed_stock_max_abs_diff_yuan"])
    fut_pass = bool(fl["pass"])
    if_diff = float(fl["legs"]["IF"]["total_diff"]) if "IF" in fl.get("legs", {}) else 0.0
    ic_diff = float(fl["legs"]["IC"]["total_diff"]) if "IC" in fl.get("legs", {}) else 0.0
    resid_yuan = float(dl["residual_after_delist_unround_yuan"])
    resid_bps = float(dl["residual_after_delist_unround_bps"])
    unbooked_delist_yuan = float(dl["total_unbooked_delist_pnl_yuan"])

    failures: list[str] = []
    if abs(close_cov - REDLINE_THRESHOLDS["pr254_close_coverage_req_pct"]) > 1e-6:
        failures.append(f"平仓 realized_pnl 覆盖率 {close_cov:.4f}% != 100.0000%")
    if nan_cnt > 0:
        failures.append(f"存在 {nan_cnt} 笔 NaN/Inf realized_pnl")
    if clean_max_diff > REDLINE_THRESHOLDS["pr254_clean_stock_max_diff_yuan"] + 1e-12:
        failures.append(f"无除权平仓股票闭环最大差 {clean_max_diff:.6f} 元 > 0.0001 元")
    if not fut_pass:
        failures.append(f"IF/IC 独立逐笔核算失败 (IF={if_diff:+.6f}, IC={ic_diff:+.6f})")
    if abs(resid_bps) > REDLINE_THRESHOLDS["pr254_max_abs_nav_residual_bps"] + 1e-12:
        failures.append(
            f"消 4dp 截断及退市对账后 ΔNAV 残差 {resid_bps:+.6f} bps 超出 ±0.05 bps 容忍线"
        )

    delist_rows = [
        {
            **ev,
            "settlement_mode": ev.get("settlement_mode", "implicit_vanish"),
            "name": STOCK_NAMES.get(str(ev["security_id"]), ""),
        }
        for ev in dl.get("delist_events") or []
    ]
    implicit_cnt = sum(
        1 for ev in delist_rows if ev["settlement_mode"] != "explicit_trade"
    )
    explicit_cnt = sum(
        1 for ev in delist_rows if ev["settlement_mode"] == "explicit_trade"
    )
    explicit_rp_total = sum(
        float(ev["explicit_realized_pnl_yuan"])
        for ev in delist_rows
        if ev["settlement_mode"] == "explicit_trade"
        and ev.get("explicit_realized_pnl_yuan") is not None
    )

    return {
        "status": PR254_PASS if not failures else PR254_FAIL,
        "failures": failures,
        "total_fills": int(pr254_audit["total_fills"]),
        "close_count": int(pr254_audit["close_count"]),
        "close_non_null": int(pr254_audit["close_non_null"]),
        "close_coverage_pct": round(close_cov, 4),
        "nan_inf_count": nan_cnt,
        "clean_closed_stock_max_abs_diff_yuan": round(clean_max_diff, 6),
        "futures_leg_pass": fut_pass,
        "if_total_diff_yuan": round(if_diff, 6),
        "ic_total_diff_yuan": round(ic_diff, 6),
        "unbooked_delist_pnl_yuan": round(unbooked_delist_yuan, 4),
        "implicit_delist_event_count": implicit_cnt,
        "explicit_delist_event_count": explicit_cnt,
        "total_explicit_delist_realized_pnl_yuan": round(explicit_rp_total, 4),
        "delist_events": delist_rows,
        "residual_after_delist_unround_yuan": round(resid_yuan, 4),
        "residual_after_delist_unround_bps": round(resid_bps, 6),
        "max_abs_residual_tol_bps": REDLINE_THRESHOLDS["pr254_max_abs_nav_residual_bps"],
    }


def compute_overall_exit_code(
    redlines: list[dict[str, Any]],
    pr254_status: str,
    *,
    oos_ok: bool = True,
) -> tuple[str, int]:
    """Compute overall inspection status (`OK / WARNING / CRITICAL`) and CLI exit code (`0 / 1 / 2`)."""
    if not oos_ok or pr254_status != PR254_PASS:
        return STATUS_CRITICAL, EXIT_CRITICAL
    worst = STATUS_OK
    for rl in redlines:
        worst = _max_severity(worst, str(rl["status"]))
    if worst == STATUS_CRITICAL:
        return STATUS_CRITICAL, EXIT_CRITICAL
    if worst == STATUS_WARNING:
        return STATUS_WARNING, EXIT_WARNING
    return STATUS_OK, EXIT_OK


# ---------------------------------------------------------------------------
# Export Parsing: Cash/Margin Replay & Holdings / Lock-In / Low-Price Scanner
# ---------------------------------------------------------------------------
def replay_daily_cash_and_margin(
    exp: dict[str, Any],
    pos: pd.DataFrame,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Replay daily futures EOD margin utilization, maintenance coverage & cash transfers."""
    s = exp["summary"]
    cfg = s.get("config") or {}
    subs = cfg.get("subportfolios") or []
    init_cash = float(s["initial_cash"])
    fut_init = float(subs[1]["initial_cash"]) if len(subs) >= 2 else init_cash * 0.20
    params = s.get("params") or {}
    tgt_bps = int(params.get("fut_target_share_bps", "-1"))
    min_bps = int(params.get("fut_min_share_bps", "-1"))
    max_bps = int(params.get("fut_max_share_bps", "-1"))
    if tgt_bps <= 0:
        tgt_bps = round((fut_init / init_cash) * 10_000)
    if min_bps <= 0:
        min_bps = max(500, tgt_bps - 500)
    if max_bps <= 0:
        max_bps = min(5000, tgt_bps + 500)

    split_label = "80/20" if tgt_bps >= 1800 else "85/15"

    curve = pd.DataFrame(exp["equity_curve"])
    dates = curve["trade_date"].astype(str).tolist()
    tot_eq_map = dict(zip(dates, curve["total_equity"].astype(float), strict=True))
    margin_map = dict(zip(dates, curve["margin_used"].astype(float), strict=True))

    cum_fut_pnl, _ = reconstruct_daily_futures_pnl(exp, pos, dates)
    stk_mv_s = (
        pos[~pos["security_id"].astype(str).str.endswith(".CCFX")]
        .groupby("trade_date")["market_value"]
        .sum()
        .reindex(dates, fill_value=0.0)
        if not pos.empty
        else pd.Series(0.0, index=dates)
    )

    fut_eq = fut_init
    prev_cum_pnl = 0.0
    prev_tot_eq = init_cash
    prev_margin = 0.0
    prev_stk_mv = 0.0

    consec_cap = 0
    to_fut_flags: list[int] = []
    rows: list[dict[str, Any]] = []

    for i, dt_str in enumerate(dates):
        to_fut_yuan = 0.0
        to_stk_yuan = 0.0
        cash_capped = False
        if i > 0:
            min_f = prev_tot_eq * (min_bps / 10_000.0)
            tgt_f = prev_tot_eq * (tgt_bps / 10_000.0)
            max_f = prev_tot_eq * (max_bps / 10_000.0)
            stk_avail = max(0.0, (prev_tot_eq - fut_eq) - prev_stk_mv)
            if fut_eq < min_f:
                needed = tgt_f - fut_eq
                cap = stk_avail * 0.85
                amt = min(needed, cap)
                if needed >= MIN_TRANSFER_YUAN and cap + 1e-6 < needed:
                    cash_capped = True
                    consec_cap += 1
                else:
                    consec_cap = 0
                if amt >= MIN_TRANSFER_YUAN:
                    fut_eq += amt
                    to_fut_yuan = amt
            else:
                consec_cap = 0
                if fut_eq > max_f:
                    fut_avail = max(0.0, fut_eq - prev_margin)
                    amt = min(fut_eq - tgt_f, max(0.0, fut_avail - prev_margin))
                    if amt >= MIN_TRANSFER_YUAN:
                        fut_eq -= amt
                        to_stk_yuan = amt

        day_pnl = float(cum_fut_pnl.iloc[i]) - prev_cum_pnl
        fut_eq += day_pnl
        prev_cum_pnl = float(cum_fut_pnl.iloc[i])
        m_used = margin_map[dt_str]
        eod_mu = (m_used / fut_eq * 100.0) if fut_eq > 0 else 0.0
        maint = m_used * (FUT_MAINT_MARGIN_RATE / FUT_INIT_MARGIN_RATE)
        maint_cov = (fut_eq / maint) if maint > 0 else float("inf")

        to_fut_flags.append(1 if to_fut_yuan > 0 else 0)
        rolling_5d = sum(to_fut_flags[max(0, i - 4) : i + 1])

        rows.append(
            {
                "trade_date": dt_str,
                "fut_eq": fut_eq,
                "margin_used": m_used,
                "eod_mu_pct": eod_mu,
                "maint_cov_x": maint_cov,
                "to_fut_yuan": to_fut_yuan,
                "to_fut_pct_of_fut_init": (to_fut_yuan / fut_init * 100.0) if fut_init > 0 else 0.0,
                "to_stk_yuan": to_stk_yuan,
                "rolling_5d_to_fut": rolling_5d,
                "cash_capped": cash_capped,
                "consec_cash_cap_days": consec_cap,
            }
        )

        prev_tot_eq = tot_eq_map[dt_str]
        prev_margin = m_used
        prev_stk_mv = float(stk_mv_s.iloc[i])

    df = pd.DataFrame(rows)
    meta = {
        "split": split_label,
        "fut_init_yuan": fut_init,
        "fut_target_share_bps": tgt_bps,
        "fut_min_share_bps": min_bps,
        "fut_max_share_bps": max_bps,
    }
    return df, meta


def _compute_streak_arrays(closes: list[float]) -> tuple[list[int], list[int]]:
    """Compute per-day consecutive frozen-close (suspension) and limit-down streak lengths."""
    n = len(closes)
    susp_streak = [0] * n
    lim_streak = [0] * n
    st_lim_streak = 0
    for k in range(1, n):
        prev_c = closes[k - 1]
        cur_c = closes[k]
        if cur_c == prev_c:
            susp_streak[k] = susp_streak[k - 1] + 1
        else:
            susp_streak[k] = 0

        if prev_c <= 0:
            st_lim_streak = 0
            lim_streak[k] = 0
            continue
        lim10 = _round_fen(prev_c * 0.90)
        lim5 = _round_fen(prev_c * 0.95)
        if cur_c <= lim10 + 1e-9:
            lim_streak[k] = lim_streak[k - 1] + 1
            st_lim_streak = 0
        elif cur_c <= lim5 + 1e-9:
            st_lim_streak += 1
            lim_streak[k] = st_lim_streak
        else:
            st_lim_streak = 0
            lim_streak[k] = 0
    return susp_streak, lim_streak


def scan_holdings_and_alerts(
    exp: dict[str, Any],
    pos: pd.DataFrame,
    *,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Compute daily concentration (`Top-10`, `N_eff`, single-stock NAV weight) and RL6 alerts."""
    ec = pd.DataFrame(exp["equity_curve"])
    all_dates = sorted(ec["trade_date"].astype(str).unique())
    if as_of is not None:
        if as_of not in set(all_dates):
            raise ValueError(
                f"--as-of {as_of} not found in backtest trading calendar "
                f"({all_dates[0]}..{all_dates[-1]})"
            )
        all_dates = [d for d in all_dates if d <= as_of]
    date_idx = {d: i for i, d in enumerate(all_dates)}

    s_pos = pos[pos["security_id"].map(is_stock_symbol)].copy()
    s_pos["trade_date"] = s_pos["trade_date"].astype(str)
    if as_of is not None:
        s_pos = s_pos[s_pos["trade_date"] <= as_of].copy()
    s_pos["mv"] = pd.to_numeric(s_pos["market_value"], errors="coerce").fillna(0.0)
    s_pos["weight_nav"] = pd.to_numeric(s_pos["weight"], errors="coerce").fillna(0.0)
    s_pos["close_price"] = pd.to_numeric(s_pos["close_price"], errors="coerce").fillna(0.0)
    s_pos["qty"] = pd.to_numeric(s_pos["qty"], errors="coerce").fillna(0.0)

    # 1. Daily concentration metrics
    conc_target_df = s_pos[s_pos["trade_date"] == as_of] if as_of is not None else s_pos
    max_top10 = 0.0
    max_top10_date: str | None = None
    min_neff = float("inf")
    min_neff_date: str | None = None
    max_single_nav = 0.0
    max_single_date: str | None = None
    max_single_sym: str | None = None

    for dt_str, grp in conc_target_df.groupby("trade_date", sort=True):
        tot_mv = float(grp["mv"].sum())
        if tot_mv <= 0:
            continue
        w = np.sort((grp["mv"] / tot_mv).to_numpy(dtype=float))[::-1]
        top10 = float(np.sum(w[:10])) * 100.0
        hhi = float(np.sum(w * w))
        n_eff = (1.0 / hhi) if hhi > 0 else 0.0
        idx_max = grp["weight_nav"].idxmax()
        single_nav = float(grp.loc[idx_max, "weight_nav"]) * 100.0
        single_sym = str(grp.loc[idx_max, "security_id"])

        if top10 > max_top10:
            max_top10 = top10
            max_top10_date = str(dt_str)
        if n_eff < min_neff:
            min_neff = n_eff
            min_neff_date = str(dt_str)
        if single_nav > max_single_nav:
            max_single_nav = single_nav
            max_single_date = str(dt_str)
            max_single_sym = single_sym

    if not math.isfinite(min_neff):
        min_neff = 0.0

    # 2. RL6 alert scan: <1.20 CNY, <1.50 CNY, suspension >= 5d, consecutive limit-down >= 2d
    lt120_alerts: list[dict[str, Any]] = []
    lt150_alerts: list[dict[str, Any]] = []
    susp_alerts: list[dict[str, Any]] = []
    limit_down_alerts: list[dict[str, Any]] = []
    low_price_by_year: dict[int, dict[str, int]] = {}

    for sym, grp in s_pos.groupby("security_id"):
        sym_s = str(sym)
        grp = grp.sort_values("trade_date").reset_index(drop=True)
        idxs = [date_idx[str(d)] for d in grp["trade_date"]]
        cuts = [0]
        for k in range(1, len(idxs)):
            if idxs[k] != idxs[k - 1] + 1:
                cuts.append(k)
        cuts.append(len(idxs))

        # Track per-symbol peak alerts across episodes (or active as_of snapshot)
        sym_min_px = float("inf")
        sym_min_px_date = ""
        sym_lt150_years: set[int] = set()
        sym_lt120_years: set[int] = set()
        sym_max_susp = 0
        sym_susp_span = ""
        sym_max_ld = 0
        sym_ld_span = ""
        sym_asof_row: pd.Series | None = None
        sym_asof_susp = 0
        sym_asof_ld = 0

        for ci in range(len(cuts) - 1):
            sub = grp.iloc[cuts[ci] : cuts[ci + 1]].reset_index(drop=True)
            closes = [float(x) for x in sub["close_price"].tolist()]
            dates_sub = [str(x) for x in sub["trade_date"].tolist()]
            susp_arr, ld_arr = _compute_streak_arrays(closes)

            for k, (d_str, px) in enumerate(zip(dates_sub, closes, strict=True)):
                yr = int(d_str[:4])
                if px < 1.50:
                    sym_lt150_years.add(yr)
                if px < 1.20:
                    sym_lt120_years.add(yr)
                if px < sym_min_px:
                    sym_min_px = px
                    sym_min_px_date = d_str
                if susp_arr[k] > sym_max_susp:
                    sym_max_susp = susp_arr[k]
                    start_i = max(0, k - susp_arr[k] + 1)
                    sym_susp_span = f"{dates_sub[start_i]}..{d_str}"
                if ld_arr[k] > sym_max_ld:
                    sym_max_ld = ld_arr[k]
                    start_i = max(0, k - ld_arr[k] + 1)
                    sym_ld_span = f"{dates_sub[start_i]}..{d_str}"

            if as_of is not None and dates_sub[-1] == as_of:
                sym_asof_row = sub.iloc[-1]
                sym_asof_susp = susp_arr[-1]
                sym_asof_ld = ld_arr[-1]

        for yr in sym_lt150_years:
            low_price_by_year.setdefault(yr, {"lt150_symbols": 0, "lt120_symbols": 0})
            low_price_by_year[yr]["lt150_symbols"] += 1
        for yr in sym_lt120_years:
            low_price_by_year.setdefault(yr, {"lt150_symbols": 0, "lt120_symbols": 0})
            low_price_by_year[yr]["lt120_symbols"] += 1

        if as_of is not None:
            if sym_asof_row is None:
                continue
            px_now = float(sym_asof_row["close_price"])
            w_now = round(float(sym_asof_row["weight_nav"]) * 100.0, 3)
            if px_now < REDLINE_THRESHOLDS["rl6_low_price_crit_cny"]:
                lt120_alerts.append(
                    {
                        "security_id": sym_s,
                        "name": STOCK_NAMES.get(sym_s, ""),
                        "date": as_of,
                        "close_price": round(px_now, 2),
                        "weight_nav_pct": w_now,
                    }
                )
            elif px_now < REDLINE_THRESHOLDS["rl6_low_price_warn_cny"]:
                lt150_alerts.append(
                    {
                        "security_id": sym_s,
                        "name": STOCK_NAMES.get(sym_s, ""),
                        "date": as_of,
                        "close_price": round(px_now, 2),
                        "weight_nav_pct": w_now,
                    }
                )
            if sym_asof_susp >= int(REDLINE_THRESHOLDS["rl6_susp_warn_days"]):
                susp_alerts.append(
                    {
                        "security_id": sym_s,
                        "name": STOCK_NAMES.get(sym_s, ""),
                        "date": as_of,
                        "susp_days": sym_asof_susp,
                        "close_price": round(px_now, 2),
                    }
                )
            if sym_asof_ld >= int(REDLINE_THRESHOLDS["rl6_consec_limit_down_warn_days"]):
                limit_down_alerts.append(
                    {
                        "security_id": sym_s,
                        "name": STOCK_NAMES.get(sym_s, ""),
                        "date": as_of,
                        "consec_limit_down_days": sym_asof_ld,
                        "close_price": round(px_now, 2),
                    }
                )
        else:
            if sym_min_px < REDLINE_THRESHOLDS["rl6_low_price_crit_cny"]:
                lt120_alerts.append(
                    {
                        "security_id": sym_s,
                        "name": STOCK_NAMES.get(sym_s, ""),
                        "min_close_price": round(sym_min_px, 2),
                        "min_date": sym_min_px_date,
                        "years": sorted(sym_lt120_years),
                    }
                )
            elif sym_min_px < REDLINE_THRESHOLDS["rl6_low_price_warn_cny"]:
                lt150_alerts.append(
                    {
                        "security_id": sym_s,
                        "name": STOCK_NAMES.get(sym_s, ""),
                        "min_close_price": round(sym_min_px, 2),
                        "min_date": sym_min_px_date,
                        "years": sorted(sym_lt150_years),
                    }
                )
            if sym_max_susp >= int(REDLINE_THRESHOLDS["rl6_susp_warn_days"]):
                susp_alerts.append(
                    {
                        "security_id": sym_s,
                        "name": STOCK_NAMES.get(sym_s, ""),
                        "susp_days": sym_max_susp,
                        "span": sym_susp_span,
                    }
                )
            if sym_max_ld >= int(REDLINE_THRESHOLDS["rl6_consec_limit_down_warn_days"]):
                limit_down_alerts.append(
                    {
                        "security_id": sym_s,
                        "name": STOCK_NAMES.get(sym_s, ""),
                        "consec_limit_down_days": sym_max_ld,
                        "span": sym_ld_span,
                    }
                )

    lt120_alerts.sort(key=lambda x: (x.get("min_close_price", x.get("close_price", 0.0)), x["security_id"]))
    lt150_alerts.sort(key=lambda x: (x.get("min_close_price", x.get("close_price", 0.0)), x["security_id"]))
    susp_alerts.sort(key=lambda x: (-int(x["susp_days"]), x["security_id"]))
    limit_down_alerts.sort(key=lambda x: (-int(x["consec_limit_down_days"]), x["security_id"]))

    return {
        "concentration": {
            "top10_stk_pct": round(max_top10, 2),
            "top10_date": max_top10_date,
            "n_eff": round(min_neff, 1),
            "neff_date": min_neff_date,
            "max_single_nav_weight_pct": round(max_single_nav, 2),
            "single_symbol": max_single_sym,
            "single_date": max_single_date,
        },
        "lt120_alerts": lt120_alerts,
        "lt150_alerts": lt150_alerts,
        "susp_alerts": susp_alerts,
        "limit_down_alerts": limit_down_alerts,
        "low_price_by_year": dict(sorted(low_price_by_year.items())),
    }


# ---------------------------------------------------------------------------
# End-to-End Bundle Reconciler (Pure over Loaded Export + PR #254 Audit)
# ---------------------------------------------------------------------------
def reconcile_export_bundle(
    *,
    bt_id: int,
    exp: dict[str, Any],
    pos: pd.DataFrame,
    logs_text: str,
    pr254_audit: dict[str, Any],
    label: str | None = None,
    as_of: str | None = None,
    external_risk_alerts: list[str] | None = None,
) -> dict[str, Any]:
    """Run all 6 Runbook redlines + PR #254 closure on a loaded backtest export bundle."""
    as_of_clean = assert_as_of_in_sample(as_of)
    assert_export_in_sample(exp, pos, f"BT#{bt_id}")

    summary = exp["summary"]
    metrics = summary["metrics"]
    params = summary.get("params") or {}
    ha = summary.get("holdings_attribution") or {}
    rs = metrics.get("reject_stats") or {}
    tel = parse_v2_logs(logs_text)

    # 1. Replay daily futures EOD margin & cash transfers
    daily_cm, cm_meta = replay_daily_cash_and_margin(exp, pos)
    w924_df = daily_cm[
        (daily_cm["trade_date"] >= "2024-09-18") & (daily_cm["trade_date"] <= "2024-10-08")
    ]
    w924_eod_peak = float(w924_df["eod_mu_pct"].max()) if not w924_df.empty else None

    if as_of_clean is not None:
        sub_cm = daily_cm[daily_cm["trade_date"] <= as_of_clean]
        if sub_cm.empty:
            raise ValueError(f"--as-of {as_of_clean} precedes backtest start date")
        row_asof = sub_cm.iloc[-1]
        rl1 = evaluate_rl1_fut_eod_margin(
            eod_mu_pct=float(row_asof["eod_mu_pct"]),
            maint_cov_x=float(row_asof["maint_cov_x"]),
            split=cm_meta["split"],
            peak_date=str(row_asof["trade_date"]),
            window_924_eod_mu_pct=w924_eod_peak,
        )
        rl2 = evaluate_rl2_cash_transfer(
            rolling_5d_to_fut_count=int(row_asof["rolling_5d_to_fut"]),
            max_single_to_fut_pct_of_fut_init=float(row_asof["to_fut_pct_of_fut_init"]),
            max_consec_cash_cap_days=int(row_asof["consec_cash_cap_days"]),
            total_to_fut_count=int((sub_cm["to_fut_yuan"] > 0).sum()),
            total_to_stk_count=int((sub_cm["to_stk_yuan"] > 0).sum()),
            total_cash_cap_days=int(sub_cm["cash_capped"].sum()),
            peak_5d_date=as_of_clean if int(row_asof["rolling_5d_to_fut"]) > 0 else None,
            peak_single_date=as_of_clean if float(row_asof["to_fut_yuan"]) > 0 else None,
            peak_cap_date=as_of_clean if bool(row_asof["cash_capped"]) else None,
        )
    else:
        idx_mu = int(daily_cm["eod_mu_pct"].idxmax())
        finite_cov = daily_cm.loc[np.isfinite(daily_cm["maint_cov_x"]), "maint_cov_x"]
        min_cov = float(finite_cov.min()) if not finite_cov.empty else float("inf")
        rl1 = evaluate_rl1_fut_eod_margin(
            eod_mu_pct=float(daily_cm.loc[idx_mu, "eod_mu_pct"]),
            maint_cov_x=min_cov,
            split=cm_meta["split"],
            peak_date=str(daily_cm.loc[idx_mu, "trade_date"]),
            window_924_eod_mu_pct=w924_eod_peak,
        )
        idx_5d = int(daily_cm["rolling_5d_to_fut"].idxmax())
        idx_single = int(daily_cm["to_fut_pct_of_fut_init"].idxmax())
        idx_cap = int(daily_cm["consec_cash_cap_days"].idxmax())
        rl2 = evaluate_rl2_cash_transfer(
            rolling_5d_to_fut_count=int(daily_cm.loc[idx_5d, "rolling_5d_to_fut"]),
            max_single_to_fut_pct_of_fut_init=float(
                daily_cm.loc[idx_single, "to_fut_pct_of_fut_init"]
            ),
            max_consec_cash_cap_days=int(daily_cm.loc[idx_cap, "consec_cash_cap_days"]),
            total_to_fut_count=int((daily_cm["to_fut_yuan"] > 0).sum()),
            total_to_stk_count=int((daily_cm["to_stk_yuan"] > 0).sum()),
            total_cash_cap_days=int(daily_cm["cash_capped"].sum()),
            peak_5d_date=str(daily_cm.loc[idx_5d, "trade_date"]),
            peak_single_date=str(daily_cm.loc[idx_single, "trade_date"]),
            peak_cap_date=(
                str(daily_cm.loc[idx_cap, "trade_date"])
                if int(daily_cm.loc[idx_cap, "consec_cash_cap_days"]) > 0
                else None
            ),
        )

    # 2. RL3: IC roll market volume share & D-0 delivery day clearance
    roll_policy = str(tel.roll_policy or params.get("roll_policy") or "FIXED_D_MINUS")
    ic_vol_share = float(tel.ic_vol_share_pct or 0.0)
    ic_d0_pct = (
        (float(tel.ic_d0 or 0) / float(tel.ic_rolls) * 100.0)
        if (tel.ic_rolls and tel.ic_rolls > 0)
        else 0.0
    )
    if_d0_pct = (
        (float(tel.if_d0 or 0) / float(tel.if_rolls) * 100.0)
        if (tel.if_rolls and tel.if_rolls > 0)
        else 0.0
    )
    rl3 = evaluate_rl3_ic_roll_and_d0(
        roll_policy=roll_policy,
        ic_vol_share_pct=ic_vol_share,
        d0_roll_share_pct=max(ic_d0_pct, if_d0_pct),
        non_dom_fallbacks=int(tel.non_dom_fallbacks or 0),
        d0_open_residual_contracts=0,
    )

    # 3. RL4: Execution partial fills, non-limit rejections & liquidations
    total_fills = int(metrics.get("total_fills", 0))
    partial_fills = int(rs.get("partial_fill_count", 0))
    total_rejected = int(rs.get("total_rejected", 0))
    limit_down_blk = int(rs.get("limit_down_blocked", 0))
    limit_up_blk = int(rs.get("limit_up_blocked", 0))
    susp_rej = int(rs.get("suspended", 0))
    non_limit_rej = max(0, total_rejected - limit_down_blk - limit_up_blk - susp_rej)
    liquidations = int(summary.get("liquidation_count", 0))
    # Export schema provides yearly reject_stats; approximate worst monthly partial count conservatively
    yearly_pfs = [
        int((y.get("reject_stats") or {}).get("partial_fill_count", 0))
        for y in metrics.get("yearly") or []
    ]
    max_yr_pf = max(yearly_pfs) if yearly_pfs else partial_fills
    est_monthly_pf = 0 if partial_fills == 0 else min(partial_fills, max(1, math.ceil(max_yr_pf / 12.0)))
    overall_pf_bps = (partial_fills / total_fills * 10_000.0) if total_fills > 0 else 0.0
    rl4 = evaluate_rl4_exec_partial_and_reject(
        total_fills=total_fills,
        partial_fill_count=partial_fills,
        monthly_partial_fills=est_monthly_pf,
        rolling_20d_partial_bps=overall_pf_bps,
        non_limit_suspended_rejected=non_limit_rej,
        consec_partial_fill_days=0,
        liquidations=liquidations,
    )

    # 4. Holdings concentration, optional positions.csv sector exposure hook & RL6 alerts
    hold_scan = scan_holdings_and_alerts(exp, pos, as_of=as_of_clean)
    conc = hold_scan["concentration"]
    sector_exposure = evaluate_positions_sector_exposure(pos, as_of=as_of_clean)
    if sector_exposure["available"]:
        rl5 = evaluate_rl5_sector_and_concentration(
            peak_sector_weight_pct=sector_exposure["peak_sector_weight_pct"],
            sector_over_20_consec_days=int(sector_exposure["max_consec_days_over_20"]),
            top10_stk_pct=float(conc["top10_stk_pct"]),
            n_eff=float(conc["n_eff"]),
            max_single_nav_weight_pct=float(conc["max_single_nav_weight_pct"]),
            top10_date=conc["top10_date"],
            neff_date=conc["neff_date"],
            single_date=conc["single_date"],
            single_symbol=conc["single_symbol"],
            peak_sector_code=sector_exposure["peak_sector_code"],
            peak_sector_name=sector_exposure["peak_sector_name"],
            peak_sector_date=sector_exposure["peak_sector_date"],
            unmapped_sector_weight_pct=sector_exposure["unmapped_weight_pct"],
            max_daily_unmapped_sector_weight_pct=sector_exposure["max_daily_unmapped_weight_pct"],
            max_unmapped_sector_date=sector_exposure["max_unmapped_date"],
            sector_exposure_available=True,
        )
    else:
        peak_sec = (
            float(ha["peak_sector_weight"]) * 100.0
            if (as_of_clean is None and ha.get("peak_sector_weight") is not None)
            else None
        )
        rl5 = evaluate_rl5_sector_and_concentration(
            peak_sector_weight_pct=peak_sec,
            sector_over_20_consec_days=0,
            top10_stk_pct=float(conc["top10_stk_pct"]),
            n_eff=float(conc["n_eff"]),
            max_single_nav_weight_pct=float(conc["max_single_nav_weight_pct"]),
            top10_date=conc["top10_date"],
            neff_date=conc["neff_date"],
            single_date=conc["single_date"],
            single_symbol=conc["single_symbol"],
            sector_exposure_available=False,
        )

    # 5. PR #254 accounting closure & delisting events
    pr254_eval = evaluate_pr254_closure_pure(pr254_audit)
    delist_events_scope = pr254_eval["delist_events"]
    if as_of_clean is not None:
        delist_events_scope = [
            ev for ev in delist_events_scope if str(ev.get("delist_date", "")) == as_of_clean
        ]

    rl6 = evaluate_rl6_lockin_and_delisting(
        lt120_alerts=hold_scan["lt120_alerts"],
        lt150_alerts=hold_scan["lt150_alerts"],
        susp_alerts=hold_scan["susp_alerts"],
        limit_down_alerts=hold_scan["limit_down_alerts"],
        delist_events=delist_events_scope,
        external_risk_alerts=external_risk_alerts,
    )

    redlines = [rl1, rl2, rl3, rl4, rl5, rl6]
    overall_status, exit_code = compute_overall_exit_code(
        redlines, pr254_eval["status"], oos_ok=True
    )

    dates_all = [str(r["trade_date"]) for r in exp["equity_curve"]]
    return {
        "bt_id": bt_id,
        "name": str(summary.get("name") or f"BT#{bt_id}"),
        "label": label or str(summary.get("name") or f"BT#{bt_id}"),
        "scope": f"as_of={as_of_clean}" if as_of_clean else f"full_period ({dates_all[0]}..{dates_all[-1]})",
        "as_of": as_of_clean,
        "max_trade_date": as_of_clean or max(dates_all),
        "strategy_build_id": summary.get("strategy_build_id"),
        "hedge_ratio_pct": int(params.get("hedge_ratio_pct", 0)),
        "split": cm_meta["split"],
        "roll_policy": roll_policy,
        "overall_status": overall_status,
        "exit_code": exit_code,
        "redlines": redlines,
        "sector_exposure": sector_exposure,
        "pr254_closure": pr254_eval,
        "low_price_by_year": hold_scan["low_price_by_year"],
    }


# ---------------------------------------------------------------------------
# Multi-Run Orchestration & Markdown Renderer
# ---------------------------------------------------------------------------
def run_eod_patrol(
    *,
    study: int,
    targets: list[dict[str, Any]],
    export_base: Path | None = None,
    as_of: str | None = None,
    study_guard_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run read-only EOD patrol + PR #254 reconciliation across target backtest IDs."""
    as_of_clean = assert_as_of_in_sample(as_of)
    eff_export_base = resolve_export_base(export_base)

    try:
        if study_guard_override is not None:
            study_guard = study_guard_override
        else:
            study_guard = validate_study_guard_payload(fetch_study_json(study), study)
    except AssertionError as exc:
        raise OosFirewallViolation(str(exc)) from exc

    bt_ids = [int(t["bt"]) for t in targets]
    _hydrate_cached_exports(bt_ids, eff_export_base)
    pr254_map = run_pr254_with_delist(bt_ids, study, eff_export_base)

    reports: list[dict[str, Any]] = []
    worst_exit = EXIT_OK
    worst_status = STATUS_OK

    for target in targets:
        bt_id = int(target["bt"])
        exp, pos = load_export_bundle(bt_id, study, eff_export_base)
        logs_path = eff_export_base / f"bt_{bt_id}" / "logs.txt"
        logs_text = logs_path.read_text(encoding="utf-8") if logs_path.exists() else ""
        rep = reconcile_export_bundle(
            bt_id=bt_id,
            exp=exp,
            pos=pos,
            logs_text=logs_text,
            pr254_audit=pr254_map[bt_id],
            label=target.get("label"),
            as_of=as_of_clean,
        )
        reports.append(rep)
        if rep["exit_code"] > worst_exit:
            worst_exit = int(rep["exit_code"])
        worst_status = _max_severity(worst_status, str(rep["overall_status"]))

    return {
        "oos_firewall": {
            "cutoff": OOS_CUTOFF,
            "study_guard": study_guard,
            "as_of": as_of_clean,
            "passed": True,
        },
        "overall_status": worst_status,
        "exit_code": worst_exit,
        "reports": reports,
    }


def render_eod_markdown(payload: dict[str, Any]) -> str:
    """Render compact, actionable Markdown EOD patrol & PR #254 reconciliation sheet."""
    oos = payload["oos_firewall"]
    sg = oos["study_guard"]
    lines: list[str] = [
        f"# Ridgeford v2 日终风控巡检与 PR #254 会计对账单（状态：`{payload['overall_status']}`｜退出码 `{payload['exit_code']}`）",
        "",
        (
            f"- **OOS 硬防火墙**：Study `{sg['study_id']}` (`Seg2 = {sg['seg2_status']}`, "
            f"`unlocked_at = {sg['seg2_unlocked_at']}`)，`max(trade_date) < {oos['cutoff']}` ✓"
            + (f"，巡检截面 `--as-of {oos['as_of']}`" if oos.get("as_of") else "，口径：全期回测导出")
        ),
        "",
        "## 一、巡检总览",
        "",
        "| `BT#` | 档位 / 名称 | 巡检口径 | RL1 保证金 | RL2 补血 | RL3 展期 | RL4 执行 | RL5 集中度 | RL6 退市/锁仓 | PR #254 闭合 | 综合状态 |",
        "|---:|---|---|---|---|---|---|---|---|---|---|",
    ]

    for rep in payload["reports"]:
        r_map = {r["id"]: r["status"] for r in rep["redlines"]}
        p_st = rep["pr254_closure"]["status"]
        lines.append(
            f"| `{rep['bt_id']}` | {rep['label']} | `{rep['scope']}` | "
            f"`{r_map['RL1']}` | `{r_map['RL2']}` | `{r_map['RL3']}` | "
            f"`{r_map['RL4']}` | `{r_map['RL5']}` | `{r_map['RL6']}` | "
            f"**`{p_st}`** | **`{rep['overall_status']}`** |"
        )

    for rep in payload["reports"]:
        pr = rep["pr254_closure"]
        lines.extend(
            [
                "",
                f"## 二、明细｜`BT#{rep['bt_id']}` — {rep['label']}（`{rep['overall_status']}`）",
                "",
                "### 2.1 六项量化风控红线评估",
                "",
                "| 红线 | 指标项 | 状态 | 关键实测值与触发原因 |",
                "|---|---|---|---|",
            ]
        )
        for rl in rep["redlines"]:
            rid = rl["id"]
            if rid == "RL1":
                val = (
                    f"EOD MU `{rl['eod_mu_pct']:.2f}%` ({rl['peak_date'] or '—'}), "
                    f"924峰 `{rl['window_924_eod_mu_pct']}%`, "
                    f"维持覆盖 `{rl['maint_cov_x']}x`"
                )
            elif rid == "RL2":
                val = (
                    f"5d补血 `{rl['rolling_5d_to_fut_count']}`次, "
                    f"单笔峰 `{rl['max_single_to_fut_pct_of_fut_init']:.2f}%`初配, "
                    f"85%连续截断 `{rl['max_consec_cash_cap_days']}`d "
                    f"(累计 `toFut {rl['total_to_fut_count']} / toStk {rl['total_to_stk_count']}`)"
                )
            elif rid == "RL3":
                val = (
                    f"policy `{rl['roll_policy']}`, IC量比 `{rl['ic_vol_share_pct']:.3f}%`, "
                    f"D-0 `{rl['d0_roll_share_pct']:.2f}%`, fallback `{rl['non_dom_fallbacks']}`"
                )
            elif rid == "RL4":
                val = (
                    f"总成交 `{rl['total_fills']}`, 部分成交 `{rl['partial_fill_count']}` "
                    f"(`{rl['overall_partial_bps']:.2f} bps`), 非涨跌停拒单 `{rl['non_limit_suspended_rejected']}`, "
                    f"强平 `{rl['liquidations']}`"
                )
            elif rid == "RL5":
                if rl.get("sector_exposure_available"):
                    psec = (
                        f"{rl['peak_sector_weight_pct']:.2f}% "
                        f"({rl.get('peak_sector_code') or '-'} {rl.get('peak_sector_name') or '-'} @ {rl.get('peak_sector_date') or '—'}, "
                        f">20%连日={rl['sector_over_20_consec_days']}d, "
                        f"未映射={rl.get('unmapped_sector_weight_pct', 0.0):.2f}%)"
                        if rl["peak_sector_weight_pct"] is not None
                        else f"N/A(未映射={rl.get('unmapped_sector_weight_pct', 0.0):.2f}%)"
                    )
                else:
                    psec = (
                        f"{rl['peak_sector_weight_pct']:.2f}%"
                        if rl["peak_sector_weight_pct"] is not None
                        else "N/A(截面)"
                    )
                val = (
                    f"峰值单行业 `{psec}`, Top-10 `{rl['top10_stk_pct']:.2f}%`, "
                    f"`N_eff` `{rl['n_eff']:.1f}`, 单票峰 `{rl['max_single_nav_weight_pct']:.2f}%`"
                )
            else:
                val = (
                    f"`<1.20元` `{rl['lt120_count']}`只, `<1.50元` `{rl['lt150_count']}`只, "
                    f"停牌>=5d `{rl['susp_ge5d_count']}`只, 连跌停>=2d `{rl['consec_limit_down_ge2d_count']}`只, "
                    f"退市注销 `{rl['delist_event_count']}`笔"
                )
            reason_str = "；".join(rl["reasons"]) if rl["reasons"] else "全部位于安全包络内"
            lines.append(f"| `{rid}` | {rl['name']} | **`{rl['status']}`** | {val}｜{reason_str} |")

        sec_exp = rep.get("sector_exposure")
        if isinstance(sec_exp, dict):
            lines.append("")
            if sec_exp.get("available"):
                pk_w = (
                    f"`{sec_exp['peak_sector_weight_pct']:.2f}%`"
                    if sec_exp.get("peak_sector_weight_pct") is not None
                    else "`N/A`"
                )
                lines.append(
                    f"- **`positions.csv` 行业暴露巡检（`{sec_exp['status']}`）**："
                    f"峰值单行业 {pk_w} (`{sec_exp.get('peak_sector_code') or '-'}` "
                    f"{sec_exp.get('peak_sector_name') or '-'} @ `{sec_exp.get('peak_sector_date') or '—'}`)，"
                    f"超 `20%` 最长连续 `{sec_exp['max_consec_days_over_20']}` 日，"
                    f"未映射行业权重 `{sec_exp.get('unmapped_weight_pct', 0.0):.2f}%` "
                    f"(单日峰 `{sec_exp.get('max_daily_unmapped_weight_pct', 0.0):.2f}%`)"
                )
            else:
                lines.append(
                    f"- **`positions.csv` 行业暴露巡检**：`{sec_exp.get('status', STATUS_SKIPPED)}`"
                    "（当前导出不含 `sector_code / sector_name` 列，静默跳过）"
                )

        lines.extend(
            [
                "",
                f"### 2.2 PR #254 逐笔会计与 ΔNAV 闭合（**`{pr['status']}`**）",
                "",
                (
                    f"- 平仓 `realized_pnl` 覆盖：`{pr['close_non_null']}/{pr['close_count']}` "
                    f"(`{pr['close_coverage_pct']:.4f}%`, NaN=`{pr['nan_inf_count']}`)"
                ),
                (
                    f"- 无除权已平仓股票最大闭环差：`{pr['clean_closed_stock_max_abs_diff_yuan']:.6f}` 元｜"
                    f"`IF / IC` 独立核算总差：`{pr['if_total_diff_yuan']:+.6f} / {pr['ic_total_diff_yuan']:+.6f}` 元 "
                    f"(`pass={pr['futures_leg_pass']}`)"
                ),
                (
                    f"- 退市未计提对账总额：`{pr['unbooked_delist_pnl_yuan']:+,.2f}` 元｜"
                    f"消 4dp 截断及退市后 ΔNAV 残差：**`{pr['residual_after_delist_unround_yuan']:+.2f}` 元 "
                    f"(`{pr['residual_after_delist_unround_bps']:+.6f} bps`, 容忍线 `±{pr['max_abs_residual_tol_bps']:.2f} bps`)**"
                ),
            ]
        )

        if pr["delist_events"]:
            implicit_rows = [
                ev for ev in pr["delist_events"] if ev.get("settlement_mode", "implicit_vanish") != "explicit_trade"
            ]
            explicit_rows = [
                ev for ev in pr["delist_events"] if ev.get("settlement_mode") == "explicit_trade"
            ]
            if implicit_rows:
                lines.append("- 退市未入 `trades` 明细对账（`implicit_vanish`）：")
                for ev in implicit_rows:
                    nm = f" {ev['name']}" if ev.get("name") else ""
                    lines.append(
                        f"  - `{ev['security_id']}`{nm}: 退市日 `{ev['delist_date']}` "
                        f"(末持仓日 `{ev['last_pos_date']}`), 股数 `{ev['qty']:,}`, "
                        f"末日市值 `{ev['last_mv_yuan']:,.2f}` 元, 未计提退市损益 `{ev['unbooked_delist_pnl_yuan']:+,.2f}` 元"
                    )
            if explicit_rows:
                lines.append("- 退市显式核销明细（`explicit_trade`，已入 `trades` 计提，未计提补差 `0.00` 元）：")
                for ev in explicit_rows:
                    nm = f" {ev['name']}" if ev.get("name") else ""
                    exp_rp = ev.get("explicit_realized_pnl_yuan")
                    exp_rp_s = f"{float(exp_rp):+,.2f}" if exp_rp is not None else "N/A"
                    lines.append(
                        f"  - `{ev['security_id']}`{nm}: 退市日 `{ev['delist_date']}` "
                        f"(核销成交日 `{ev.get('explicit_close_date') or '—'}`, 核销价 `{ev.get('explicit_close_price', 0.0):.4f}`), "
                        f"股数 `{ev['qty']:,}`, 显式已实现损益 `{exp_rp_s}` 元, "
                        f"未计提退市损益 `{ev['unbooked_delist_pnl_yuan']:+,.2f}` 元"
                    )

        rl6 = rep["redlines"][5]
        if rl6["lt120_alerts"] or rl6["lt150_alerts"] or rep.get("low_price_by_year"):
            lines.append("")
            lines.append("### 2.3 低价面值（`<1.50 / <1.20` 元）与停牌/跌停锁仓预警摘要")
            lines.append("")
            if rep.get("low_price_by_year"):
                yr_summary = ", ".join(
                    f"`{yr}`: `<1.50`={d['lt150_symbols']}只 / `<1.20`={d['lt120_symbols']}只"
                    for yr, d in rep["low_price_by_year"].items()
                )
                lines.append(f"- 分年度低价持仓统计：{yr_summary}")
            if rl6["lt120_alerts"]:
                items = ", ".join(
                    f"`{a['security_id']}`{a.get('name', '')}({a.get('min_close_price', a.get('close_price'))}元)"
                    for a in rl6["lt120_alerts"][:8]
                )
                lines.append(f"- **`< 1.20` 元 CRITICAL 名单**：{items}")
            if rl6["lt150_alerts"]:
                items = ", ".join(
                    f"`{a['security_id']}`{a.get('name', '')}({a.get('min_close_price', a.get('close_price'))}元)"
                    for a in rl6["lt150_alerts"][:8]
                )
                lines.append(f"- **`< 1.50` 元 WARNING 名单（前 8 只）**：{items}")
            if rl6["susp_alerts"]:
                items = ", ".join(
                    f"`{a['security_id']}`{a.get('name', '')}({a['susp_days']}d)"
                    for a in rl6["susp_alerts"][:5]
                )
                lines.append(f"- **停牌 `>= 5d` TOP 预警**：{items}")
            if rl6["limit_down_alerts"]:
                items = ", ".join(
                    f"`{a['security_id']}`{a.get('name', '')}({a['consec_limit_down_days']}连跌)"
                    for a in rl6["limit_down_alerts"][:5]
                )
                lines.append(f"- **连续跌停 `>= 2d` TOP 预警**：{items}")

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Ridgeford v2 EOD Risk Patrol (6 Runbook Redlines) & PR #254 Accounting "
            "Reconciliation CLI (zero new backtests)."
        )
    )
    parser.add_argument(
        "--bt-id",
        dest="bt_ids",
        action="append",
        type=int,
        default=None,
        help="Target backtest ID to patrol (may be specified multiple times).",
    )
    parser.add_argument(
        "--preset",
        choices=sorted(PRESET_DEFINITIONS.keys()),
        default=None,
        help=(
            "Named champion preset (`champions` = BT#2255/2332/2331; "
            "`legacy-p1ss` = BT#2255/2282/2287; `legacy-p1star` = BT#2255/2242/2244; "
            "`legacy-p2` = BT#2221/2167/2193)."
        ),
    )
    parser.add_argument(
        "--as-of",
        type=str,
        default=None,
        help="Optional single-day cross-section date YYYY-MM-DD (must satisfy < 2025-01-01).",
    )
    parser.add_argument("--study", type=int, default=DEFAULT_STUDY)
    parser.add_argument(
        "--export-base",
        type=Path,
        default=None,
        help="Out-of-repo export cache dir (default: RIDGEFORD_EXPORT_BASE or <tempdir>/ridgeford_v2_cache/exports).",
    )
    parser.add_argument(
        "--format",
        choices=["markdown", "json"],
        default="markdown",
        help="Stdout format (default: markdown).",
    )
    parser.add_argument("--out-json", type=Path, default=None)
    parser.add_argument("--out-md", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    targets: list[dict[str, Any]] = []
    if args.preset is not None:
        targets.extend(PRESET_DEFINITIONS[args.preset])
    if args.bt_ids:
        seen = {int(t["bt"]) for t in targets}
        for rid in args.bt_ids:
            if rid not in seen:
                targets.append({"bt": rid, "label": f"BT#{rid}"})
                seen.add(rid)
    if not targets:
        parser.error("Provide at least one --bt-id <ID> or --preset champions")

    try:
        payload = run_eod_patrol(
            study=args.study,
            targets=targets,
            export_base=args.export_base,
            as_of=args.as_of,
        )
    except OosFirewallViolation as exc:
        err_payload = {
            "oos_firewall": {"cutoff": OOS_CUTOFF, "passed": False, "error": str(exc)},
            "overall_status": STATUS_CRITICAL,
            "exit_code": EXIT_CRITICAL,
        }
        if args.out_json is not None:
            args.out_json.parent.mkdir(parents=True, exist_ok=True)
            args.out_json.write_text(
                json.dumps(err_payload, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        print(f"CRITICAL [OOS_FIREWALL_VIOLATION]: {exc}", file=sys.stderr)
        return EXIT_CRITICAL

    md = render_eod_markdown(payload)
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(md, encoding="utf-8")

    if args.format == "json":
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(md)
    return int(payload["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
