"""End-to-end analysis for Study 24 Backlog #1: stock weighting, turnover frontier, and concentration.

Covers:
  0. Step 0 zero-regression proof: v2.1.0-pre (build_id=57, BT#2042) vs v2.0.0-pre (build_id=56, BT#2024).
  1. Axis 1 (Score Tilting vs Equal): RANK_POWER (gamma=0.5, 1.0) & SOFTMAX (tau=2.0, 1.0) on
     F#66253 80/20 (vol50) and F#66259 80/20 & 85/15 (vol0).
  2. Axis 2 (top_k x hold_buffer_k Frontier): k in {50, 80, 120} across buffers on F#66253 80/20
     and F#66259 85/15.
  3. Axis 3 (Industry Cap 15% / 20% / 25% & Joint Assembly): max_sector_pct in {15, 20, 25} on both
     winning bases plus orthogonal joint check.
  4. Exact Top10 concentration and effective stock count (N_eff = 1 / sum(w_i^2)) from exported
     daily stock positions (strictly trade_date < 2025-01-01).
  5. Step 4: 50M / 100M / 200M scale audit on Axis 2 Calmar breakthrough (BT#2067 / 2060 / 2066)
     and PR #254 realized_pnl Delta-NAV closure & IF/IC telemetry audit.
  6. Quantitative verdict on Hypothesis H1 and v2.2 hard-gate comparison.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
        python scripts/analyze_v2_backlog1.py --study 24 --check-pr254
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_m15_hotswap import (
    V22_GATES,
    compute_exact_pnl_identity,
    evaluate_v22_gates,
)
from analyze_v2_pr250_e2e import check_study_guard, run_pr254_closure_for_run
from analyze_v2_stage1bc import extract_run_record, fetch_show
from verify_wave1_pr254_pr242 import ensure_export

BASELINE_RUN_IDS: list[int] = [
    2024,  # F#66253 80/20 vol50 EQUAL k80 b250 sec20 (build_id=56 champion)
    2037,  # F#66259 80/20 vol0  EQUAL k80 b250 sec20 (build_id=56)
    2036,  # F#66259 85/15 vol0  EQUAL k80 b250 sec20 (build_id=56 best PR#250)
]

STEP0_RUN_IDS: list[int] = [
    2042,  # v2.1.0-pre (build_id=57) zero-regression check vs BT#2024
]

AXIS1_RUN_IDS: list[int] = [
    2044,  # F#66253 80/20 vol50 RP 0.5
    2051,  # F#66253 80/20 vol50 RP 1.0
    2043,  # F#66253 80/20 vol50 SM 2.0
    2052,  # F#66253 80/20 vol50 SM 1.0
    2046,  # F#66259 80/20 vol0  RP 0.5
    2045,  # F#66259 80/20 vol0  RP 1.0
    2048,  # F#66259 80/20 vol0  SM 2.0
    2047,  # F#66259 85/15 vol0  RP 0.5
    2049,  # F#66259 85/15 vol0  RP 1.0
    2050,  # F#66259 85/15 vol0  SM 2.0
]

AXIS2_RUN_IDS: list[int] = [
    2055,  # F#66253 80/20 vol50 k50  b150
    2053,  # F#66253 80/20 vol50 k50  b250
    2056,  # F#66253 80/20 vol50 k80  b160
    2054,  # F#66253 80/20 vol50 k80  b350
    2057,  # F#66253 80/20 vol50 k120 b250
    2059,  # F#66253 80/20 vol50 k120 b350
    2058,  # F#66259 85/15 vol0  k50  b150
    2060,  # F#66259 85/15 vol0  k120 b350 (Calmar breakthrough!)
]

AXIS3_RUN_IDS: list[int] = [
    2064,  # F#66253 80/20 vol50 k80  b250 sec15
    2065,  # F#66253 80/20 vol50 k80  b250 sec25
    2061,  # F#66259 85/15 vol0  k120 b350 sec15
    2062,  # F#66259 85/15 vol0  k120 b350 sec25
    2063,  # F#66259 85/15 vol0  k120 b350 RP 0.5 (joint)
]

SCALE_RUN_IDS: list[int] = [
    2067,  # F#66259 85/15 vol0 k120 b350 50M
    2066,  # F#66259 85/15 vol0 k120 b350 200M
]

ALL_RUN_IDS: list[int] = (
    BASELINE_RUN_IDS
    + STEP0_RUN_IDS
    + AXIS1_RUN_IDS
    + AXIS2_RUN_IDS
    + AXIS3_RUN_IDS
    + SCALE_RUN_IDS
)

# Runs exported for exact daily Top10 concentration and effective stock count (N_eff)
CONCENTRATION_RUN_IDS: list[int] = [
    2024,
    2044,
    2051,
    2043,
    2052,
    2037,
    2046,
    2045,
    2048,
    2036,
    2047,
    2049,
    2050,
    2055,
    2053,
    2056,
    2054,
    2057,
    2059,
    2058,
    2060,
    2064,
    2065,
    2061,
    2062,
    2063,
]

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXPORT_BASE = Path(
    os.environ.get("RIDGEFORD_EXPORT_BASE", str(REPO_ROOT / "scratch" / "exports"))
).expanduser()

CANONICAL_STRESS_KEYS: list[str] = [
    "2019.04-08",
    "2020.09-2021.02",
    "2022.01-04",
    "2023.11-2024.02",
    "2024.09-12",
]


def verify_zero_regression(ref_id: int, new_id: int, study: int) -> dict[str, Any]:
    ref = fetch_show(ref_id, study)
    new = fetch_show(new_id, study)
    metric_diffs: dict[str, float] = {}
    for k in ("cagr", "total_return", "max_drawdown", "sharpe", "calmar", "turnover"):
        metric_diffs[k] = float(new["summary"]["metrics"][k]) - float(ref["summary"]["metrics"][k])
    eq_ref = [x["total_equity"] for x in ref["equity_curve"]]
    eq_new = [x["total_equity"] for x in new["equity_curve"]]
    exact_curve = eq_ref == eq_new
    exact_trades = ref["trade_count"] == new["trade_count"]
    exact_final = ref["summary"]["final_equity"] == new["summary"]["final_equity"]
    passed = (
        exact_curve
        and exact_trades
        and exact_final
        and all(abs(v) == 0.0 for v in metric_diffs.values())
    )
    return {
        "ref_id": ref_id,
        "ref_build_id": ref["summary"]["strategy_build_id"],
        "ref_version": ref["summary"]["strategy_version"],
        "new_id": new_id,
        "new_build_id": new["summary"]["strategy_build_id"],
        "new_version": new["summary"]["strategy_version"],
        "equity_curve_days": len(eq_new),
        "exact_equity_curve": exact_curve,
        "trade_count_ref": ref["trade_count"],
        "trade_count_new": new["trade_count"],
        "final_equity_ref": ref["summary"]["final_equity"],
        "final_equity_new": new["summary"]["final_equity"],
        "metric_diffs": metric_diffs,
        "passed": passed,
    }


def compute_concentration_from_positions(
    run_id: int, study: int, export_base: Path
) -> dict[str, float]:
    """Compute exact daily mean stock count, effective N (1/sum w^2), Top10 & max single weight."""
    out_dir = ensure_export(run_id, study, export_base / f"bt_{run_id}")
    pos = pd.read_csv(out_dir / "positions.csv")
    if pos["trade_date"].astype(str).max() >= "2025-01-01":
        raise AssertionError(f"BT#{run_id} positions leaked into OOS (>= 2025-01-01)!")
    # Filter to stock positions (exclude CCFX index futures)
    is_fut = pos["security_id"].astype(str).str.endswith(".CCFX")
    stk = pos.loc[~is_fut].copy()
    stk["mv"] = pd.to_numeric(stk["market_value"], errors="coerce").fillna(0.0)
    stk = stk.loc[stk["mv"] > 0.0]

    day_tot = stk.groupby("trade_date")["mv"].transform("sum")
    stk["w"] = stk["mv"] / day_tot

    grp = stk.groupby("trade_date")
    n_pos = grp["w"].size()
    eff_n = 1.0 / grp["w"].apply(lambda s: float(np.sum(np.square(s.to_numpy()))))
    top10 = grp["w"].apply(lambda s: float(np.sort(s.to_numpy())[-10:].sum()))
    max_w = grp["w"].max()

    return {
        "mean_stock_count": round(float(n_pos.mean()), 2),
        "mean_effective_n": round(float(eff_n.mean()), 2),
        "mean_top10_weight_pct": round(float(top10.mean() * 100.0), 2),
        "mean_max_single_weight_pct": round(float(max_w.mean() * 100.0), 2),
        "peak_single_weight_pct": round(float(max_w.max() * 100.0), 2),
    }


DELIST_SETTLEMENT_MODE_IMPLICIT = "implicit_vanish"
DELIST_SETTLEMENT_MODE_EXPLICIT = "explicit_trade"

_DELIST_TRADE_MARKER_KEYS: tuple[str, ...] = (
    "trade_type",
    "event_type",
    "fill_type",
    "action",
    "reason",
    "source",
    "settlement_type",
    "note",
    "liquidity_role",
)

_DELIST_TRADE_MARKER_TOKENS: tuple[str, ...] = (
    "delist",
    "writeoff",
    "write_off",
    "forced_close",
    "force_close",
    "settlement",
    "absorption",
    "merger",
    "liquidation",
    "system_close",
)


def _dec(val: Any) -> Decimal:
    return Decimal(str(val))


def _is_finite_realized_pnl(trade: dict[str, Any]) -> bool:
    rp = trade.get("realized_pnl")
    if rp is None or str(rp).strip() == "":
        return False
    try:
        return _dec(rp).is_finite()
    except (InvalidOperation, ValueError, TypeError):
        return False


def _has_delist_trade_marker(trade: dict[str, Any]) -> bool:
    if any(
        bool(trade.get(flag))
        for flag in ("is_delist", "is_delisting", "is_delist_settlement")
    ):
        return True
    side_l = str(trade.get("side") or "").strip().lower()
    if (
        side_l
        and side_l not in ("buy", "sell")
        and any(tok in side_l for tok in _DELIST_TRADE_MARKER_TOKENS)
    ):
        return True
    for key in _DELIST_TRADE_MARKER_KEYS:
        raw = trade.get(key)
        if raw is None:
            continue
        val_l = str(raw).strip().lower()
        if any(tok in val_l for tok in _DELIST_TRADE_MARKER_TOKENS):
            return True
    return False


def _is_closing_trade(trade: dict[str, Any]) -> bool:
    side_l = str(trade.get("side") or "").strip().lower()
    if side_l == "sell":
        return True
    if side_l == "buy":
        return False
    return _has_delist_trade_marker(trade)


def _has_synthetic_delist_order_id(trade: dict[str, Any]) -> bool:
    if "order_id" not in trade:
        return False
    oid = trade["order_id"]
    if oid is None:
        return True
    if isinstance(oid, bool):
        return False
    if isinstance(oid, int):
        return oid <= 0
    oid_s = str(oid).strip().lower()
    if not oid_s:
        return True
    try:
        return int(oid_s) <= 0
    except ValueError:
        return any(tok in oid_s for tok in (*_DELIST_TRADE_MARKER_TOKENS, "sys"))


def _is_zero_exchange_fee_trade(trade: dict[str, Any]) -> bool:
    return (
        _dec(trade.get("commission", 0.0)) == 0
        and _dec(trade.get("stamp_duty", 0.0)) == 0
        and _dec(trade.get("transfer_fee", 0.0)) == 0
    )


def _is_explicit_delist_close_on_disappear_date(
    close_trades: list[dict[str, Any]],
    *,
    is_final_exit: bool,
    has_any_positive_fee_in_run: bool,
) -> bool:
    """Distinguish an explicit delisting settlement fill on `disappear_date` from a normal sell."""
    if not close_trades:
        return False
    if any(_has_delist_trade_marker(t) for t in close_trades):
        return True
    if any(_dec(t.get("price", 0.0)) <= 0 for t in close_trades):
        return True
    if any(_has_synthetic_delist_order_id(t) for t in close_trades):
        return True
    return (
        is_final_exit
        and has_any_positive_fee_in_run
        and all(_is_zero_exchange_fee_trade(t) for t in close_trades)
    )


def _summarize_explicit_close_trades(
    close_trades: list[dict[str, Any]],
) -> tuple[str, Decimal, Decimal]:
    """Return `(explicit_close_date, weighted_avg_price, total_realized_pnl)` for closing fills."""
    close_date = max(str(t["trade_date"]) for t in close_trades)
    tot_qty = sum((_dec(t["qty"]) for t in close_trades), Decimal(0))
    tot_notional = sum(
        (_dec(t["qty"]) * _dec(t.get("price", 0.0)) for t in close_trades), Decimal(0)
    )
    avg_price = (tot_notional / tot_qty) if tot_qty > 0 else Decimal(0)
    tot_rp = sum((_dec(t["realized_pnl"]) for t in close_trades), Decimal(0))
    return close_date, avg_price, tot_rp


def _sum_trade_cashflows(
    trs: list[dict[str, Any]],
) -> tuple[Decimal, Decimal, Decimal]:
    """Return exact (buy_cash, sell_cash, booked_realized_pnl) over a trade slice."""
    buy_cash = sum(
        (
            _dec(t["qty"]) * _dec(t["price"])
            + _dec(t.get("commission", 0.0))
            + _dec(t.get("transfer_fee", 0.0))
            for t in trs
            if str(t.get("side") or "").strip().lower() == "buy"
        ),
        Decimal(0),
    )
    sell_cash = sum(
        (
            _dec(t["qty"]) * _dec(t["price"])
            - _dec(t.get("commission", 0.0))
            - _dec(t.get("stamp_duty", 0.0))
            - _dec(t.get("transfer_fee", 0.0))
            for t in trs
            if _is_closing_trade(t)
        ),
        Decimal(0),
    )
    booked = sum(
        (_dec(t["realized_pnl"]) for t in trs if _is_finite_realized_pnl(t)),
        Decimal(0),
    )
    return buy_cash, sell_cash, booked


def _detect_exdiv_cost_drops(
    sym: str,
    sym_pos_rows: list[tuple[int, str, Decimal, Decimal, Decimal]],
    trades_by_ds: dict[tuple[str, str], list[dict[str, Any]]],
    start_idx: int,
    end_idx: int,
) -> tuple[Decimal, list[dict[str, Any]]]:
    """Detect cash-dividend avg_cost reductions across contiguous held days in [start_idx, end_idx].

    Strictly requires `cur_idx == prev_idx + 1` so episode gaps (sell-to-zero followed by a
    later re-entry) are never misclassified as ex-dividend cost drops.
    """
    total_exdiv = Decimal(0)
    events: list[dict[str, Any]] = []
    if start_idx > end_idx or len(sym_pos_rows) < 2:
        return total_exdiv, events

    for pos_i in range(1, len(sym_pos_rows)):
        prev_idx, _, prev_q, prev_avg, _ = sym_pos_rows[pos_i - 1]
        cur_idx, cur_dt, cur_q, cur_avg, _ = sym_pos_rows[pos_i]
        if prev_idx < start_idx or cur_idx > end_idx:
            continue
        if cur_idx != prev_idx + 1 or prev_q <= 0:
            continue

        day_trs = trades_by_ds.get((cur_dt, sym), [])
        dps = Decimal(0)
        exdiv = Decimal(0)
        if not day_trs:
            if cur_q == prev_q:
                cost_drop = prev_avg - cur_avg
                if cost_drop > Decimal("0.000001"):
                    dps = cost_drop
                    exdiv = cur_q * cost_drop
            else:
                book_drop = prev_q * prev_avg - cur_q * cur_avg
                implied_dps = book_drop / prev_q
                if implied_dps > Decimal("0.0005"):
                    dps = implied_dps
                    exdiv = book_drop
        else:
            buy_q = sum(
                (_dec(t["qty"]) for t in day_trs if t["side"] == "Buy"), Decimal(0)
            )
            sell_q = sum(
                (_dec(t["qty"]) for t in day_trs if t["side"] == "Sell"), Decimal(0)
            )
            if buy_q == 0 and sell_q > 0 and cur_q == prev_q - sell_q:
                cost_drop = prev_avg - cur_avg
                if cost_drop > Decimal("0.0002"):
                    dps = cost_drop
                    exdiv = prev_q * cost_drop
            elif buy_q > 0 and cur_q == prev_q + buy_q - sell_q:
                buy_cost = sum(
                    (
                        _dec(t["qty"]) * _dec(t["price"])
                        + _dec(t.get("commission", 0.0))
                        + _dec(t.get("transfer_fee", 0.0))
                        for t in day_trs
                        if t["side"] == "Buy"
                    ),
                    Decimal(0),
                )
                expected_avg = (prev_q * prev_avg + buy_cost) / (prev_q + buy_q)
                implied_dps = (expected_avg - cur_avg) * (prev_q + buy_q) / prev_q
                if implied_dps > Decimal("0.0005"):
                    dps = implied_dps
                    exdiv = prev_q * implied_dps

        if exdiv > 0:
            total_exdiv += exdiv
            events.append(
                {
                    "symbol": sym,
                    "ex_date": cur_dt,
                    "qty": int(prev_q),
                    "dps_yuan": round(float(dps), 4),
                    "cash_div_yuan": round(float(exdiv), 4),
                }
            )

    return total_exdiv, events


def reconcile_delist_settlements_from_frames(
    exp: dict[str, Any], pos: pd.DataFrame
) -> dict[str, Any]:
    """Lot- and dividend-aware reconciliation of stock delisting settlements.

    Supports forward-idempotent dual-format delisting reconciliation:
      1. `settlement_mode == "explicit_trade"`: the platform emitted an explicit
         closing/write-off trade row (on `last_pos_date`, `disappear_date`, or a
         post-disappearance settlement date prior to any re-entry, at either `0.0`
         full write-off or liquidation price) with finite non-null `realized_pnl`
         that brings the final holding lot's net shares to `0`. Forces
         `unbooked_delist_pnl_yuan = 0.0` (zero double-counting!) and records
         `explicit_close_date`, `explicit_close_price`, and `explicit_realized_pnl_yuan`.
      2. `settlement_mode == "implicit_vanish"`: legacy format where a stock position
         disappears without a closing fill in `trades`. Computes each delisted lot's
         exact unbooked realized PnL scoped strictly to `[lot_start_date, last_pos_date]`
         plus any in-lot ex-dividend cash cost-basis reductions, excluding prior closed
         round-trips and their cash dividends.
    """
    empty_result: dict[str, Any] = {
        "reconciliation_mode": "lot_and_dividend_aware",
        "delist_events": [],
        "implicit_vanish_count": 0,
        "explicit_trade_count": 0,
        "total_unbooked_delist_pnl_yuan": 0.0,
        "total_explicit_delist_realized_pnl_yuan": 0.0,
        "total_lot_exdiv_adj_yuan": 0.0,
        "total_prior_closed_exdiv_adj_yuan": 0.0,
    }
    if pos.empty:
        return empty_result

    stk = pos.loc[~pos["security_id"].astype(str).str.endswith(".CCFX")].copy()
    if stk.empty:
        return empty_result

    dates = sorted(stk["trade_date"].astype(str).unique())
    date_idx = {dt: i for i, dt in enumerate(dates)}

    pos_by_date: dict[str, dict[str, tuple[Decimal, Decimal, Decimal]]] = defaultdict(dict)
    pos_by_sym: dict[str, list[tuple[int, str, Decimal, Decimal, Decimal]]] = defaultdict(list)
    for row in stk.itertuples(index=False):
        td = str(row.trade_date)
        sym = str(row.security_id)
        q = _dec(row.qty)
        avg = _dec(row.avg_cost)
        mv = _dec(row.market_value)
        pos_by_date[td][sym] = (q, avg, mv)
        pos_by_sym[sym].append((date_idx[td], td, q, avg, mv))
    for sym_rows in pos_by_sym.values():
        sym_rows.sort(key=lambda item: item[0])

    trades = exp.get("trades") or []
    trades_by_sym: dict[str, list[dict[str, Any]]] = defaultdict(list)
    trades_by_ds: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    has_any_positive_fee_in_run = False
    for t in trades:
        td = str(t["trade_date"])
        sym = str(t["security_id"])
        trades_by_sym[sym].append(t)
        trades_by_ds[(td, sym)].append(t)
        if not sym.endswith(".CCFX") and not _is_zero_exchange_fee_trade(t):
            has_any_positive_fee_in_run = True

    events: list[dict[str, Any]] = []
    prev_syms: set[str] = set()
    prev_map: dict[str, tuple[Decimal, Decimal, Decimal]] = {}
    for idx, dt in enumerate(dates):
        cur_map = pos_by_date[dt]
        cur_syms = set(cur_map.keys())
        gone = prev_syms - cur_syms
        if gone:
            last_idx = idx - 1
            last_dt = dates[last_idx]
            for sym in sorted(gone):
                last_q, _, delist_mv = prev_map[sym]
                lot_start_idx = last_idx
                while lot_start_idx > 0 and sym in pos_by_date[dates[lot_start_idx - 1]]:
                    lot_start_idx -= 1
                lot_start_date = dates[lot_start_idx]

                sym_rows = pos_by_sym[sym]
                next_pos_date = next(
                    (row_dt for row_i, row_dt, _, _, _ in sym_rows if row_i > last_idx),
                    None,
                )
                is_final_exit = next_pos_date is None

                tr_sym = trades_by_sym.get(sym, [])
                tr_lot = [
                    t
                    for t in tr_sym
                    if lot_start_date <= str(t["trade_date"]) <= last_dt
                ]
                tr_prior = [t for t in tr_sym if str(t["trade_date"]) < lot_start_date]
                tr_on_dt = trades_by_ds.get((dt, sym), [])

                lot_buy_q = sum(
                    (
                        _dec(t["qty"])
                        for t in tr_lot
                        if str(t.get("side") or "").strip().lower() == "buy"
                    ),
                    Decimal(0),
                )
                lot_close_q = sum(
                    (_dec(t["qty"]) for t in tr_lot if _is_closing_trade(t)),
                    Decimal(0),
                )

                explicit_closes: list[dict[str, Any]] | None = None
                if tr_on_dt:
                    dt_closes = [t for t in tr_on_dt if _is_closing_trade(t)]
                    dt_buy_q = sum(
                        (
                            _dec(t["qty"])
                            for t in tr_on_dt
                            if str(t.get("side") or "").strip().lower() == "buy"
                        ),
                        Decimal(0),
                    )
                    dt_close_q = sum((_dec(t["qty"]) for t in dt_closes), Decimal(0))
                    closes_lot_to_zero = dt_close_q > 0 and (
                        dt_close_q == last_q + dt_buy_q
                        or (lot_buy_q + dt_buy_q > 0 and lot_buy_q + dt_buy_q == lot_close_q + dt_close_q)
                    )
                    if (
                        closes_lot_to_zero
                        and all(_is_finite_realized_pnl(t) for t in dt_closes)
                        and _is_explicit_delist_close_on_disappear_date(
                            dt_closes,
                            is_final_exit=is_final_exit,
                            has_any_positive_fee_in_run=has_any_positive_fee_in_run,
                        )
                    ):
                        explicit_closes = dt_closes
                    else:
                        # Normal full-close market sell on `disappear_date`: not a delisting event.
                        continue
                else:
                    # No trade on `disappear_date`. Check whether an explicit closing/write-off
                    # trade already closed this lot to 0 on `last_pos_date` or after `disappear_date`.
                    last_day_trs = trades_by_ds.get((last_dt, sym), [])
                    last_day_closes = [t for t in last_day_trs if _is_closing_trade(t)]
                    last_day_buy_q = sum(
                        (
                            _dec(t["qty"])
                            for t in last_day_trs
                            if str(t.get("side") or "").strip().lower() == "buy"
                        ),
                        Decimal(0),
                    )
                    last_day_close_q = sum(
                        (_dec(t["qty"]) for t in last_day_closes), Decimal(0)
                    )
                    prev_day_q = (
                        pos_by_date[dates[last_idx - 1]][sym][0]
                        if last_idx > lot_start_idx
                        and sym in pos_by_date[dates[last_idx - 1]]
                        else Decimal(0)
                    )
                    last_day_closes_to_zero = last_day_close_q > 0 and (
                        (lot_buy_q > 0 and lot_buy_q == lot_close_q)
                        or (prev_day_q + last_day_buy_q == last_day_close_q)
                    )
                    if last_day_closes_to_zero and all(
                        _is_finite_realized_pnl(t) for t in last_day_closes
                    ):
                        explicit_closes = last_day_closes
                    else:
                        tr_after_dt = sorted(
                            (
                                t
                                for t in tr_sym
                                if str(t["trade_date"]) > dt
                                and (
                                    next_pos_date is None
                                    or str(t["trade_date"]) < next_pos_date
                                )
                            ),
                            key=lambda item: str(item["trade_date"]),
                        )
                        post_closes: list[dict[str, Any]] = []
                        for t in tr_after_dt:
                            if str(t.get("side") or "").strip().lower() == "buy":
                                break
                            if _is_closing_trade(t):
                                post_closes.append(t)
                        post_close_q = sum(
                            (_dec(t["qty"]) for t in post_closes), Decimal(0)
                        )
                        if (
                            post_close_q > 0
                            and (
                                post_close_q == last_q
                                or (
                                    lot_buy_q > 0
                                    and lot_buy_q == lot_close_q + post_close_q
                                )
                            )
                            and all(_is_finite_realized_pnl(t) for t in post_closes)
                        ):
                            explicit_closes = post_closes

                lot_exdiv, lot_exdiv_events = _detect_exdiv_cost_drops(
                    sym, sym_rows, trades_by_ds, lot_start_idx, last_idx
                )
                prior_exdiv, prior_exdiv_events = (
                    _detect_exdiv_cost_drops(
                        sym, sym_rows, trades_by_ds, 0, lot_start_idx - 1
                    )
                    if lot_start_idx > 0
                    else (Decimal(0), [])
                )

                if explicit_closes is not None:
                    exp_close_date, exp_close_px, exp_rp = _summarize_explicit_close_trades(
                        explicit_closes
                    )
                    events.append(
                        {
                            "settlement_mode": DELIST_SETTLEMENT_MODE_EXPLICIT,
                            "delist_date": dt,
                            "last_pos_date": last_dt,
                            "lot_start_date": lot_start_date,
                            "security_id": sym,
                            "qty": int(last_q),
                            "last_mv_yuan": round(float(delist_mv), 4),
                            "unbooked_delist_pnl_yuan": 0.0,
                            "legacy_all_time_unbooked_pnl_yuan": 0.0,
                            "explicit_close_date": exp_close_date,
                            "explicit_close_price": round(float(exp_close_px), 4),
                            "explicit_realized_pnl_yuan": round(float(exp_rp), 4),
                            "prior_round_trip_trades": len(tr_prior),
                            "lot_exdiv_adj_yuan": round(float(lot_exdiv), 4),
                            "lot_exdiv_events": lot_exdiv_events,
                            "prior_closed_exdiv_adj_yuan": round(float(prior_exdiv), 4),
                            "prior_closed_exdiv_events": prior_exdiv_events,
                        }
                    )
                    continue

                lot_buy, lot_sell, lot_booked = _sum_trade_cashflows(tr_lot)
                all_buy, all_sell, all_booked = _sum_trade_cashflows(tr_sym)

                unbooked = (delist_mv + lot_sell + lot_exdiv - lot_buy) - lot_booked
                legacy_unbooked = (delist_mv + all_sell - all_buy) - all_booked

                events.append(
                    {
                        "settlement_mode": DELIST_SETTLEMENT_MODE_IMPLICIT,
                        "delist_date": dt,
                        "last_pos_date": last_dt,
                        "lot_start_date": lot_start_date,
                        "security_id": sym,
                        "qty": int(last_q),
                        "last_mv_yuan": round(float(delist_mv), 4),
                        "unbooked_delist_pnl_yuan": round(float(unbooked), 4),
                        "legacy_all_time_unbooked_pnl_yuan": round(
                            float(legacy_unbooked), 4
                        ),
                        "explicit_close_date": None,
                        "explicit_close_price": None,
                        "explicit_realized_pnl_yuan": None,
                        "prior_round_trip_trades": len(tr_prior),
                        "lot_exdiv_adj_yuan": round(float(lot_exdiv), 4),
                        "lot_exdiv_events": lot_exdiv_events,
                        "prior_closed_exdiv_adj_yuan": round(float(prior_exdiv), 4),
                        "prior_closed_exdiv_events": prior_exdiv_events,
                    }
                )
        prev_syms = cur_syms
        prev_map = cur_map

    implicit_cnt = sum(
        1 for e in events if e["settlement_mode"] == DELIST_SETTLEMENT_MODE_IMPLICIT
    )
    explicit_cnt = sum(
        1 for e in events if e["settlement_mode"] == DELIST_SETTLEMENT_MODE_EXPLICIT
    )
    total_explicit_rp = sum(
        float(e["explicit_realized_pnl_yuan"])
        for e in events
        if e["settlement_mode"] == DELIST_SETTLEMENT_MODE_EXPLICIT
        and e.get("explicit_realized_pnl_yuan") is not None
    )

    return {
        "reconciliation_mode": "lot_and_dividend_aware",
        "delist_events": events,
        "implicit_vanish_count": implicit_cnt,
        "explicit_trade_count": explicit_cnt,
        "total_unbooked_delist_pnl_yuan": round(
            sum(e["unbooked_delist_pnl_yuan"] for e in events), 4
        ),
        "total_explicit_delist_realized_pnl_yuan": round(total_explicit_rp, 4),
        "total_lot_exdiv_adj_yuan": round(
            sum(e["lot_exdiv_adj_yuan"] for e in events), 4
        ),
        "total_prior_closed_exdiv_adj_yuan": round(
            sum(e["prior_closed_exdiv_adj_yuan"] for e in events), 4
        ),
    }


def reconcile_delist_settlements(
    run_id: int, export_base: Path
) -> dict[str, Any]:
    """Identify stock positions that disappear via delisting settlement (no sell fill in trades)."""
    d = export_base / f"bt_{run_id}"
    exp = json.loads((d / "export.json").read_text(encoding="utf-8"))
    pos = pd.read_csv(d / "positions.csv")
    return reconcile_delist_settlements_from_frames(exp, pos)


def compute_scale_audit(
    records: dict[int, dict[str, Any]], r50: int, r100: int, r200: int
) -> dict[str, Any]:
    rows = []
    cagrs = []
    for label, rid in (("50M", r50), ("100M", r100), ("200M", r200)):
        r = records[rid]
        cagrs.append(r["cagr"] * 100.0)
        rows.append(
            {
                "tier": label,
                "run_id": rid,
                "cagr_pct": round(r["cagr"] * 100.0, 4),
                "max_dd_pct": round(r["max_dd"] * 100.0, 4),
                "sharpe": round(r["sharpe"], 4),
                "calmar": round(r["calmar"], 4),
                "pos_years": r["pos_years"],
                "rejected": r["rejected"],
                "liquidations": r["liquidations"],
                "partial_fills": r["partial_fills"],
                "stock_ann_to": r["telemetry"]["stock_ann_to"],
                "peak_mu_pct": r["telemetry"]["peak_mu_pct"],
            }
        )
    spread = max(cagrs) - min(cagrs)
    return {
        "tiers": rows,
        "cagr_spread_pct": round(spread, 4),
        "spread_pass": spread <= 0.30,
        "zero_rejected_zero_liq": all(
            x["rejected"] == 0 and x["liquidations"] == 0 for x in rows
        ),
    }


def evaluate_h1(records: dict[int, dict[str, Any]]) -> dict[str, Any]:
    ref = records[2024]
    exp_ids = AXIS1_RUN_IDS + AXIS2_RUN_IDS + AXIS3_RUN_IDS
    min_w_other_id = min(exp_ids, key=lambda i: records[i]["telemetry"]["w_other_pct"])
    best_calmar_id = max(
        (
            i
            for i in exp_ids
            if records[i]["max_dd"] <= V22_GATES["mdd_max"]
            and records[i]["pos_years"] >= V22_GATES["pos_years_min"]
        ),
        key=lambda i: records[i]["calmar"],
    )
    best_cagr_compliant_id = max(
        (
            i
            for i in exp_ids
            if records[i]["max_dd"] <= V22_GATES["mdd_max"]
            and records[i]["pos_years"] >= V22_GATES["pos_years_min"]
        ),
        key=lambda i: records[i]["cagr"],
    )
    best_sharpe_compliant_id = max(
        (
            i
            for i in exp_ids
            if records[i]["max_dd"] <= V22_GATES["mdd_max"]
            and records[i]["pos_years"] >= V22_GATES["pos_years_min"]
        ),
        key=lambda i: records[i]["sharpe"],
    )

    bc = records[best_calmar_id]
    bg = records[best_cagr_compliant_id]
    bs = records[best_sharpe_compliant_id]
    mw = records[min_w_other_id]

    w_other_target_met = mw["telemetry"]["w_other_pct"] <= 45.0
    cagr_gain_met = (bg["cagr"] - ref["cagr"]) * 100.0 >= 0.50
    calmar_gain_met = (bc["calmar"] - ref["calmar"]) >= 0.06

    return {
        "ref_id": 2024,
        "ref_cagr_pct": round(ref["cagr"] * 100.0, 2),
        "ref_mdd_pct": round(ref["max_dd"] * 100.0, 2),
        "ref_sharpe": round(ref["sharpe"], 3),
        "ref_calmar": round(ref["calmar"], 3),
        "ref_w_other_pct": ref["telemetry"]["w_other_pct"],
        "min_w_other_run": {
            "run_id": min_w_other_id,
            "name": mw["name"],
            "w_other_pct": mw["telemetry"]["w_other_pct"],
            "cagr_pct": round(mw["cagr"] * 100.0, 2),
            "target_le_45_met": w_other_target_met,
        },
        "best_compliant_cagr": {
            "run_id": best_cagr_compliant_id,
            "name": bg["name"],
            "cagr_pct": round(bg["cagr"] * 100.0, 2),
            "delta_cagr_pct": round((bg["cagr"] - ref["cagr"]) * 100.0, 2),
            "delta_cagr_ge_050_met": cagr_gain_met,
        },
        "best_compliant_sharpe": {
            "run_id": best_sharpe_compliant_id,
            "name": bs["name"],
            "sharpe": round(bs["sharpe"], 3),
            "delta_sharpe": round(bs["sharpe"] - ref["sharpe"], 3),
        },
        "best_compliant_calmar": {
            "run_id": best_calmar_id,
            "name": bc["name"],
            "cagr_pct": round(bc["cagr"] * 100.0, 2),
            "mdd_pct": round(bc["max_dd"] * 100.0, 2),
            "sharpe": round(bc["sharpe"], 3),
            "calmar": round(bc["calmar"], 3),
            "delta_calmar": round(bc["calmar"] - ref["calmar"], 3),
            "delta_calmar_ge_006_met": calmar_gain_met,
        },
        "verdict": (
            "PARTIALLY_CONFIRMED_CALMAR_ONLY"
            if calmar_gain_met and not (w_other_target_met or cagr_gain_met)
            else ("CONFIRMED" if (w_other_target_met and (cagr_gain_met or calmar_gain_met)) else "FALSIFIED")
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze Study 24 Backlog #1 experiments")
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    parser.add_argument("--check-pr254", action="store_true")
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args()

    study_guard = check_study_guard(args.study)
    zero_reg = verify_zero_regression(2024, 2042, args.study)
    if not zero_reg["passed"]:
        raise AssertionError(f"Step 0 zero-regression check FAILED: {zero_reg}")

    records: dict[int, dict[str, Any]] = {}
    for rid in ALL_RUN_IDS:
        rec = extract_run_record(rid, args.study)
        rec["pnl_identity"] = compute_exact_pnl_identity(rec, None, args.study)
        rec["v22_gates"] = evaluate_v22_gates(rec)
        records[rid] = rec

    conc: dict[int, dict[str, float]] = {}
    for rid in CONCENTRATION_RUN_IDS:
        conc[rid] = compute_concentration_from_positions(rid, args.study, args.export_base)
        records[rid]["concentration"] = conc[rid]

    scale_2060 = compute_scale_audit(records, 2067, 2060, 2066)
    h1_verdict = evaluate_h1(records)

    pr254_audits: dict[int, dict[str, Any]] = {}
    if args.check_pr254:
        for rid in (2060, 2067, 2066):
            au = run_pr254_closure_for_run(rid, args.study, args.export_base)
            dl = reconcile_delist_settlements(rid, args.export_base)
            nc = au["nav_closure"]
            init_cap = float(nc["initial_capital"])
            adj_csv = float(nc["residual_csv_yuan"]) + dl["total_unbooked_delist_pnl_yuan"]
            adj_unr = (
                float(nc["residual_after_clean_unround_yuan"])
                + dl["total_unbooked_delist_pnl_yuan"]
            )
            dl["residual_after_delist_csv_yuan"] = round(adj_csv, 4)
            dl["residual_after_delist_csv_bps"] = round(adj_csv / init_cap * 10_000.0, 6)
            dl["residual_after_delist_unround_yuan"] = round(adj_unr, 4)
            dl["residual_after_delist_unround_bps"] = round(adj_unr / init_cap * 10_000.0, 6)
            au["delist_reconciliation"] = dl
            pr254_audits[rid] = au

    # Also record git SHA for provenance
    git_head = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()

    summary = {
        "study_guard": study_guard,
        "git_head": git_head,
        "zero_regression": zero_reg,
        "h1_verdict": h1_verdict,
        "scale_audit_bt2060": scale_2060,
        "pr254_audits": pr254_audits,
        "records": records,
    }

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    # Print compact console summary
    print("=== Study Guard ===", json.dumps(study_guard, ensure_ascii=False))
    print("=== Step 0 Zero Regression ===", json.dumps(zero_reg, ensure_ascii=False))
    print("\n=== Full Comparison Table ===")
    hdr = (
        f"{'BT#':>5} {'name':<38} {'CAGR':>7} {'MDD':>7} {'Sh':>6} {'Cal':>6} "
        f"{'PosY':>4} {'Y2022':>7} {'wOth':>6} {'StkTO':>6} {'Top10':>6} {'EffN':>6} {'Drag%':>7}"
    )
    print(hdr)
    for rid in ALL_RUN_IDS:
        r = records[rid]
        t = r["telemetry"]
        y22 = next(y["ret"] for y in r["yearly"] if str(y["year"]) == "2022") * 100.0
        c = r.get("concentration") or {}
        top10_s = f"{c['mean_top10_weight_pct']:>5.1f}%" if "mean_top10_weight_pct" in c else "    - "
        effn_s = f"{c['mean_effective_n']:>6.1f}" if "mean_effective_n" in c else "     -"
        print(
            f"{rid:>5} {r['name']:<38} {r['cagr']*100:>6.2f}% {r['max_dd']*100:>6.2f}% "
            f"{r['sharpe']:>6.3f} {r['calmar']:>6.3f} {r['pos_years']:>2}/6 "
            f"{y22:>+6.2f}% {t['w_other_pct']:>5.1f}% {t['stock_ann_to']:>5.2f}x "
            f"{top10_s} {effn_s} {t['ann_drag_on_eq_pct']:>6.2f}%"
        )

    print("\n=== Scale Audit BT#2060 (50M/100M/200M) ===")
    print(json.dumps(scale_2060, indent=2, ensure_ascii=False))
    print("\n=== Hypothesis H1 Verdict ===")
    print(json.dumps(h1_verdict, indent=2, ensure_ascii=False))
    if pr254_audits:
        print("\n=== PR #254 Closure Audits ===")
        for rid, au in pr254_audits.items():
            nc = au["nav_closure"]
            fl = au["futures_leg_audit"]
            pf = nc["csv_4dp_rounding_proof"]
            dl = au["delist_reconciliation"]
            print(
                f"BT#{rid}: fills={au['total_fills']}, close={au['close_non_null']}/{au['close_count']} "
                f"({au['close_coverage_pct']}%), open_null={au['open_null']}/{au['open_count']} "
                f"({au['open_null_pct']}%), dNAV={nc['actual_delta_nav_yuan']}, "
                f"res={nc['residual_csv_yuan']}y ({nc['residual_csv_bps']}bps), "
                f"delist_pnl={dl['total_unbooked_delist_pnl_yuan']:+.2f}y, "
                f"adj_unround={dl['residual_after_delist_unround_yuan']:+.2f}y "
                f"({dl['residual_after_delist_unround_bps']:+.6f}bps), "
                f"clean_ep={pf['clean_closed_stock_episodes']}(max={pf['clean_closed_stock_max_abs_diff_yuan']}), "
                f"IF={fl['legs']['IF']['leg_total_net_wan']}w(diff={fl['legs']['IF']['total_diff']}), "
                f"IC={fl['legs']['IC']['leg_total_net_wan']}w(diff={fl['legs']['IC']['total_diff']}), "
                f"fut_tot={fl['combined_fut_net_wan']}w vs log={fl['logs_fut_net_wan']}w"
            )


if __name__ == "__main__":
    main()
