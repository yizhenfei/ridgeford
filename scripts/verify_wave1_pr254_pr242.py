#!/usr/bin/env python3
"""Independent acceptance verifier for QSuite Wave 1 (PR #254 & PR #242).

Strictly enforces in-sample blind isolation (all trade_date < 2025-01-01).
Audits:
  1. PR #254 SDK documentation (FuturePositionView::pre_settle).
  2. Performance & export parity between legacy BT#2024 and new BT#<new>.
  3. Trade-level realized_pnl coverage by asset & action.
  4. Exact Delta-NAV accounting closure (yuan & bps of initial capital),
     decomposing gross unrealized PnL, unclosed open explicit fees, net
     unrealized PnL, dividend cost-basis adjustment, and positions.csv
     4-decimal avg_cost truncation proof.
  5. Independent trade-by-trade futures calculator for IF & IC legs
     (net-both-sides-fee, roll coverage, short sign, close-today/yesterday
     commission rates, and cross-check against strategy telemetry logs).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

OOS_CUTOFF = "2025-01-01"
BPS_SCALE = Decimal(10000)
FUT_OPEN_RATE = Decimal("0.000023")
FUT_CLOSE_YD_RATE = Decimal("0.000023")
FUT_CLOSE_TD_RATE = Decimal("0.00023")
DEFAULT_SDK_TYPES = Path(".qsuite/sdk/qsuite-strategy-sdk/src/types.rs")
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SCRATCH_BASE = Path(
    os.environ.get(
        "RIDGEFORD_WAVE1_SCRATCH_BASE",
        os.environ.get("RIDGEFORD_EXPORT_BASE", str(REPO_ROOT / "scratch" / "wave1_exports")),
    )
).expanduser()


def dec(val: Any) -> Decimal:
    return Decimal(str(val))


def is_future(sec_id: str) -> bool:
    return sec_id.endswith(".CCFX")


def fut_product(sec_id: str) -> str:
    return sec_id[:2]


def fut_multiplier(sec_id: str) -> Decimal:
    prod = fut_product(sec_id)
    if prod in ("IF", "IH"):
        return Decimal(300)
    if prod in ("IC", "IM"):
        return Decimal(200)
    raise ValueError(f"Unsupported future contract: {sec_id}")


def assert_in_sample(export_data: dict[str, Any], pos_df: pd.DataFrame, label: str) -> None:
    ec_dates = [row["trade_date"] for row in export_data["equity_curve"]]
    tr_dates = [row["trade_date"] for row in export_data["trades"]]
    pos_dates = pos_df["trade_date"].astype(str).tolist()
    for name, dates in (("equity_curve", ec_dates), ("trades", tr_dates), ("positions", pos_dates)):
        if not dates:
            continue
        max_d = max(dates)
        if max_d >= OOS_CUTOFF:
            raise AssertionError(f"[{label}] OOS firewall violation in {name}: max_date={max_d} >= {OOS_CUTOFF}")


def check_sdk_doc(sdk_types_path: Path) -> dict[str, Any]:
    if not sdk_types_path.exists():
        return {"pass": False, "error": f"SDK file not found: {sdk_types_path}"}
    lines = sdk_types_path.read_text(encoding="utf-8").splitlines()
    struct_line = None
    field_line = None
    for idx, line in enumerate(lines, start=1):
        if "struct FuturePositionView" in line:
            struct_line = idx
        if struct_line is not None and field_line is None and re.search(r"\bpre_settle:\s*Price\b", line):
            field_line = idx
            break
    if struct_line is None or field_line is None:
        return {"pass": False, "error": "FuturePositionView or pre_settle field not found"}

    # Capture struct doc block (up to 30 lines above struct) and field doc block
    doc_start = struct_line - 1
    while doc_start > 1 and lines[doc_start - 1].lstrip().startswith("///"):
        doc_start -= 1
    doc_end = field_line
    excerpt = "\n".join(f"{i}: {lines[i - 1]}" for i in range(doc_start, doc_end + 1))

    required_markers = [
        "on_bar_open",
        "on_after_trading",
        "settle_eod",
        "FutureBarView::pre_settle",
        "昨日结算价",
        "当日结算价",
        "close",
    ]
    missing = [m for m in required_markers if m not in excerpt]
    return {
        "pass": len(missing) == 0,
        "path": str(sdk_types_path),
        "doc_start_line": doc_start,
        "struct_line": struct_line,
        "pre_settle_line": field_line,
        "missing_markers": missing,
    }


def check_parity(old_data: dict[str, Any], new_data: dict[str, Any]) -> dict[str, Any]:
    fields = [
        "final_equity",
        "cagr",
        "max_drawdown",
        "sharpe",
        "calmar",
        "sortino",
        "total_fills",
        "closed_trades",
        "total_commission",
        "total_stamp_duty",
        "total_transfer_fee",
        "total_dividend_tax",
        "total_slippage_cost",
    ]
    m_old = old_data["summary"]["metrics"]
    m_new = new_data["summary"]["metrics"]
    diffs: dict[str, dict[str, Any]] = {}
    for key in fields:
        if m_old.get(key) != m_new.get(key):
            diffs[key] = {"old": m_old.get(key), "new": m_new.get(key)}

    eq_curve_identical = old_data["equity_curve"] == new_data["equity_curve"]
    old_non_null = sum(1 for t in old_data["trades"] if t.get("realized_pnl") is not None)
    new_non_null = sum(1 for t in new_data["trades"] if t.get("realized_pnl") is not None)

    # Also verify trade-level fee totals match summary metrics
    fee_diffs: dict[str, str] = {}
    for mk, tk in (
        ("total_commission", "commission"),
        ("total_stamp_duty", "stamp_duty"),
        ("total_transfer_fee", "transfer_fee"),
        ("total_slippage_cost", "slippage_cost"),
    ):
        mv = dec(m_new[mk])
        tv = sum((dec(t[tk]) for t in new_data["trades"]), Decimal(0))
        if mv != tv:
            fee_diffs[mk] = str(mv - tv)

    return {
        "pass": len(diffs) == 0 and eq_curve_identical and old_non_null == 0 and new_non_null > 0 and len(fee_diffs) == 0,
        "old_run_id": old_data["summary"]["id"],
        "new_run_id": new_data["summary"]["id"],
        "metric_diffs": diffs,
        "equity_curve_identical": eq_curve_identical,
        "equity_curve_days": len(new_data["equity_curve"]),
        "old_non_null_realized_pnl": old_non_null,
        "new_non_null_realized_pnl": new_non_null,
        "total_fills": len(new_data["trades"]),
        "closed_trades_metric": m_new["closed_trades"],
        "fee_sum_diffs": fee_diffs,
        "summary_snapshot": {k: m_new[k] for k in fields},
    }


@dataclass
class ActionBucket:
    count: int = 0
    non_null: int = 0
    null: int = 0
    zero: int = 0
    nan_inf: int = 0
    sum_export: Decimal = Decimal(0)
    sum_calc: Decimal = Decimal(0)

    def record(self, rp_raw: Any, calc_val: Decimal = Decimal(0)) -> None:
        self.count += 1
        self.sum_calc += calc_val
        if rp_raw is None:
            self.null += 1
            return
        self.non_null += 1
        val = dec(rp_raw)
        if not val.is_finite():
            self.nan_inf += 1
            return
        if val == 0:
            self.zero += 1
        self.sum_export += val

    def to_dict(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "non_null": self.non_null,
            "null": self.null,
            "zero": self.zero,
            "nan_inf": self.nan_inf,
            "coverage_pct": round(100.0 * self.non_null / self.count, 4) if self.count else 0.0,
            "sum_export": str(self.sum_export),
            "sum_calc": str(self.sum_calc),
            "diff": str(self.sum_export - self.sum_calc),
        }


@dataclass
class FutureLegAudit:
    opens: int = 0
    closes: int = 0
    roll_closes: int = 0
    partial_reduces: int = 0
    close_todays: int = 0
    comm_open: Decimal = Decimal(0)
    comm_close: Decimal = Decimal(0)
    max_comm_rate_err: Decimal = Decimal(0)
    realized_export: Decimal = Decimal(0)
    realized_calc: Decimal = Decimal(0)
    max_abs_diff: Decimal = Decimal(0)
    max_diff_sample: dict[str, Any] | None = None
    diffs_gt_1cent: int = 0
    sign_flips: int = 0
    end_gross_unr: Decimal = Decimal(0)
    end_open_comm: Decimal = Decimal(0)
    end_net_unr: Decimal = Decimal(0)
    open_contracts: list[dict[str, Any]] = field(default_factory=list)


def audit_futures_legs(
    export_data: dict[str, Any],
    pos_df: pd.DataFrame,
    logs_text: str,
) -> tuple[dict[str, Any], dict[str, ActionBucket], Decimal, Decimal, Decimal]:
    fut_trades = [t for t in export_data["trades"] if is_future(t["security_id"])]
    by_date_prod: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for t in fut_trades:
        by_date_prod[(t["trade_date"], fut_product(t["security_id"]))].append(t)

    state: dict[str, dict[str, Any]] = {}
    actions: dict[str, ActionBucket] = defaultdict(ActionBucket)
    legs: dict[str, FutureLegAudit] = {"IF": FutureLegAudit(), "IC": FutureLegAudit()}

    for t in fut_trades:
        sym = t["security_id"]
        prod = fut_product(sym)
        mult = fut_multiplier(sym)
        dt = t["trade_date"]
        side = t["side"]
        qty = dec(t["qty"])
        px = dec(t["price"])
        amt = dec(t["amount"])
        comm = dec(t["commission"])
        rp_raw = t.get("realized_pnl")

        if amt != qty * mult * px:
            raise AssertionError(f"Future notional mismatch on {t}")

        st = state.setdefault(
            sym,
            {
                "qty": Decimal(0),
                "avg_open": Decimal(0),
                "open_comm_pool": Decimal(0),
                "today_opened": Decimal(0),
                "last_date": None,
            },
        )
        if st["last_date"] != dt:
            st["today_opened"] = Decimal(0)
            st["last_date"] = dt

        leg = legs[prod]
        if side == "Sell":
            act = "fut_open_short" if st["qty"] == 0 else "fut_add_short"
            new_qty = st["qty"] + qty
            st["avg_open"] = (st["avg_open"] * st["qty"] + px * qty) / new_qty
            st["qty"] = new_qty
            st["open_comm_pool"] += comm
            st["today_opened"] += qty
            leg.opens += 1
            leg.comm_open += comm
            comm_err = abs(comm - amt * FUT_OPEN_RATE)
            leg.max_comm_rate_err = max(leg.max_comm_rate_err, comm_err)
            actions[act].record(rp_raw)
        elif side == "Buy":
            is_full_close = qty == st["qty"]
            has_same_day_sell_other = any(
                x["side"] == "Sell" and x["security_id"] != sym for x in by_date_prod[(dt, prod)]
            )
            close_td_qty = min(qty, st["today_opened"])
            close_yd_qty = qty - close_td_qty

            if close_td_qty > 0:
                act = "fut_close_today"
                leg.close_todays += 1
            elif is_full_close and has_same_day_sell_other:
                act = "fut_roll_close"
                leg.roll_closes += 1
            elif is_full_close:
                act = "fut_full_close_yd"
            else:
                act = "fut_partial_reduce_yd"
                leg.partial_reduces += 1

            exp_comm = (
                close_td_qty * mult * px * FUT_CLOSE_TD_RATE + close_yd_qty * mult * px * FUT_CLOSE_YD_RATE
            )
            comm_err = abs(comm - exp_comm)
            leg.max_comm_rate_err = max(leg.max_comm_rate_err, comm_err)

            gross_pnl = (st["avg_open"] - px) * qty * mult
            alloc_open_comm = st["open_comm_pool"] * (qty / st["qty"])
            net_pnl = gross_pnl - alloc_open_comm - comm

            st["open_comm_pool"] -= alloc_open_comm
            st["qty"] -= qty
            st["today_opened"] = max(Decimal(0), st["today_opened"] - close_td_qty)
            if st["qty"] == 0:
                st["avg_open"] = Decimal(0)
                st["open_comm_pool"] = Decimal(0)

            leg.closes += 1
            leg.comm_close += comm
            leg.realized_calc += net_pnl
            actions[act].record(rp_raw, net_pnl)

            if rp_raw is not None:
                rp_dec = dec(rp_raw)
                leg.realized_export += rp_dec
                if (rp_dec > 0 > net_pnl) or (rp_dec < 0 < net_pnl):
                    leg.sign_flips += 1
                diff = rp_dec - net_pnl
                if abs(diff) > leg.max_abs_diff:
                    leg.max_abs_diff = abs(diff)
                    leg.max_diff_sample = {
                        "trade_date": dt,
                        "order_id": t["order_id"],
                        "security_id": sym,
                        "qty": str(qty),
                        "price": str(px),
                        "export_realized_pnl": str(rp_dec),
                        "calc_net_both_fees": f"{net_pnl:.6f}",
                        "alloc_open_comm": f"{alloc_open_comm:.6f}",
                        "close_comm": str(comm),
                        "diff": f"{diff:+.6f}",
                    }
                if abs(diff) > Decimal("0.01"):
                    leg.diffs_gt_1cent += 1
        else:
            raise AssertionError(f"Unexpected future side: {side}")

    last_date = str(pos_df["trade_date"].max())
    fut_lp = pos_df[(pos_df["trade_date"] == last_date) & (pos_df["security_id"].str.endswith(".CCFX"))]
    tot_gross_unr = Decimal(0)
    tot_open_comm = Decimal(0)
    tot_net_unr = Decimal(0)

    for prod in ("IF", "IC"):
        leg = legs[prod]
        for sym, st in sorted(state.items()):
            if fut_product(sym) != prod or st["qty"] == 0:
                continue
            mult = fut_multiplier(sym)
            rows = fut_lp[fut_lp["security_id"] == sym]
            if len(rows) != 1:
                raise AssertionError(f"Ending position missing/duplicate for {sym}")
            row = rows.iloc[0]
            end_px = dec(row["close_price"])
            pos_qty = dec(row["qty"])
            pos_avg = dec(row["avg_cost"])
            if pos_qty != -st["qty"]:
                raise AssertionError(f"Ending qty mismatch for {sym}: calc={-st['qty']} vs pos={pos_qty}")
            gross_u = (st["avg_open"] - end_px) * st["qty"] * mult
            open_c = st["open_comm_pool"]
            net_u = gross_u - open_c
            leg.end_gross_unr += gross_u
            leg.end_open_comm += open_c
            leg.end_net_unr += net_u
            leg.open_contracts.append(
                {
                    "security_id": sym,
                    "qty": str(pos_qty),
                    "avg_open_calc": f"{st['avg_open']:.4f}",
                    "avg_cost_pos": str(pos_avg),
                    "end_settle_close": str(end_px),
                    "gross_unrealized_pnl": f"{gross_u:.4f}",
                    "open_commission": f"{open_c:.4f}",
                    "net_unrealized_pnl": f"{net_u:.4f}",
                }
            )
        tot_gross_unr += leg.end_gross_unr
        tot_open_comm += leg.end_open_comm
        tot_net_unr += leg.end_net_unr

    # Parse telemetry fut_net_wan from logs.txt
    m_log = re.search(r"fut_net_wan=([-0-9.]+)", logs_text)
    log_fut_net_wan = Decimal(m_log.group(1)) if m_log else None
    combined_net = (
        legs["IF"].realized_calc + legs["IF"].end_net_unr + legs["IC"].realized_calc + legs["IC"].end_net_unr
    )
    combined_net_wan = combined_net / Decimal(10000)

    leg_summary = {}
    all_pass = True
    for prod in ("IF", "IC"):
        leg = legs[prod]
        total_diff = leg.realized_export - leg.realized_calc
        leg_total = leg.realized_calc + leg.end_net_unr
        leg_pass = (
            abs(total_diff) < Decimal("0.01")
            and leg.max_abs_diff < Decimal("0.01")
            and leg.diffs_gt_1cent == 0
            and leg.sign_flips == 0
            and leg.max_comm_rate_err < Decimal("0.01")
        )
        all_pass = all_pass and leg_pass
        leg_summary[prod] = {
            "pass": leg_pass,
            "opens": leg.opens,
            "closes": leg.closes,
            "roll_closes": leg.roll_closes,
            "partial_reduces": leg.partial_reduces,
            "close_todays": leg.close_todays,
            "comm_open": f"{leg.comm_open:.4f}",
            "comm_close": f"{leg.comm_close:.4f}",
            "max_comm_rate_err": f"{leg.max_comm_rate_err:.6f}",
            "realized_export": f"{leg.realized_export:.4f}",
            "realized_calc": f"{leg.realized_calc:.4f}",
            "total_diff": f"{total_diff:+.6f}",
            "max_single_abs_diff": f"{leg.max_abs_diff:.6f}",
            "diffs_gt_1cent": leg.diffs_gt_1cent,
            "sign_flips": leg.sign_flips,
            "end_gross_unrealized": f"{leg.end_gross_unr:.4f}",
            "end_open_comm": f"{leg.end_open_comm:.4f}",
            "end_net_unrealized": f"{leg.end_net_unr:.4f}",
            "leg_total_net_yuan": f"{leg_total:.4f}",
            "leg_total_net_wan": f"{leg_total / Decimal(10000):.4f}",
            "open_contracts": leg.open_contracts,
            "max_diff_sample": leg.max_diff_sample,
        }

    telemetry_diff_wan = (
        abs(combined_net_wan - log_fut_net_wan) if log_fut_net_wan is not None else None
    )
    if telemetry_diff_wan is not None and telemetry_diff_wan > Decimal("0.01"):
        all_pass = False

    result = {
        "pass": all_pass,
        "legs": leg_summary,
        "combined_fut_net_yuan": f"{combined_net:.4f}",
        "combined_fut_net_wan": f"{combined_net_wan:.4f}",
        "logs_fut_net_wan": str(log_fut_net_wan) if log_fut_net_wan is not None else None,
        "telemetry_diff_wan": f"{telemetry_diff_wan:.6f}" if telemetry_diff_wan is not None else None,
    }
    return result, actions, tot_gross_unr, tot_open_comm, tot_net_unr


def audit_stock_and_nav_closure(
    export_data: dict[str, Any],
    pos_df: pd.DataFrame,
    fut_end_gross_unr: Decimal,
    fut_end_open_comm: Decimal,
    fut_end_net_unr: Decimal,
) -> tuple[dict[str, Any], dict[str, ActionBucket]]:
    ec = export_data["equity_curve"]
    dates = [row["trade_date"] for row in ec]
    stk_trades = [t for t in export_data["trades"] if not is_future(t["security_id"])]
    fut_trades = [t for t in export_data["trades"] if is_future(t["security_id"])]

    pos_by_ds: dict[tuple[str, str], Any] = {}
    pos_syms_by_date: dict[str, set[str]] = defaultdict(set)
    fut_pos_by_date: dict[str, dict[str, tuple[Decimal, Decimal]]] = defaultdict(dict)
    pos_dates_by_sym: dict[str, list[Any]] = defaultdict(list)

    for row in pos_df.itertuples(index=False):
        td = str(row.trade_date)
        sid = str(row.security_id)
        if is_future(sid):
            fut_pos_by_date[td][sid] = (dec(row.qty), dec(row.close_price))
        else:
            pos_by_ds[(td, sid)] = row
            pos_syms_by_date[td].add(sid)
            pos_dates_by_sym[sid].append(row)

    stk_trades_by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    stk_trades_by_ds: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    stk_trades_by_sym: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in stk_trades:
        stk_trades_by_date[t["trade_date"]].append(t)
        stk_trades_by_ds[(t["trade_date"], t["security_id"])].append(t)
        stk_trades_by_sym[t["security_id"]].append(t)

    fut_trades_by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in fut_trades:
        fut_trades_by_date[t["trade_date"]].append(t)

    # 1. Stock action breakdown
    stk_actions: dict[str, ActionBucket] = defaultdict(ActionBucket)
    for i, dt in enumerate(dates):
        pdt = dates[i - 1] if i > 0 else None
        for t in stk_trades_by_date[dt]:
            sid = t["security_id"]
            pr = pos_by_ds.get((pdt, sid)) if pdt else None
            cr = pos_by_ds.get((dt, sid))
            pq = dec(pr.qty) if pr is not None else Decimal(0)
            cq = dec(cr.qty) if cr is not None else Decimal(0)
            if t["side"] == "Buy":
                act = "stock_open_buy" if pq == 0 else "stock_add_buy"
            else:
                act = "stock_full_close" if cq == 0 else "stock_partial_sell"
            stk_actions[act].record(t.get("realized_pnl"))

    # 2. Exact daily cashflow / MTM decomposition & 4dp rounding bound check across all 1455 days
    cum_fut_mtm = Decimal(0)
    cum_stk_trade_mv = Decimal(0)
    cum_non_trade_cf = Decimal(0)
    ntcf_by_date: dict[str, Decimal] = {}
    ntcf_days = 0
    prev_lhs = dec(ec[0]["total_equity"])
    exceed_2sided_days = 0
    day1_csv_rounding = Decimal(0)

    for i in range(1, len(ec)):
        dt = ec[i]["trade_date"]
        pdt = ec[i - 1]["trade_date"]
        deq = dec(ec[i]["total_equity"]) - dec(ec[i - 1]["total_equity"])
        dsmv = dec(ec[i]["market_value"]) - dec(ec[i - 1]["market_value"])

        stk_cf = Decimal(0)
        for t in stk_trades_by_date[dt]:
            amt = dec(t["amount"])
            fees = dec(t["commission"]) + dec(t["stamp_duty"]) + dec(t["transfer_fee"])
            stk_cf += (-amt - fees) if t["side"] == "Buy" else (amt - fees)

        fut_syms = (
            set(fut_pos_by_date[pdt].keys())
            | set(fut_pos_by_date[dt].keys())
            | {t["security_id"] for t in fut_trades_by_date[dt]}
        )
        fut_pnl = Decimal(0)
        for sym in fut_syms:
            mult = fut_multiplier(sym)
            pq, pcp = fut_pos_by_date[pdt].get(sym, (Decimal(0), Decimal(0)))
            _, ccp = fut_pos_by_date[dt].get(sym, (Decimal(0), Decimal(0)))
            for t in fut_trades_by_date[dt]:
                if t["security_id"] == sym:
                    q = dec(t["qty"])
                    px = dec(t["price"])
                    comm = dec(t["commission"])
                    dq = q if t["side"] == "Buy" else -q
                    fut_pnl += dq * (ccp - px) * mult - comm
            fut_pnl += pq * (ccp - pcp) * mult

        cum_fut_mtm += fut_pnl
        cum_stk_trade_mv += dsmv + stk_cf
        ntcf = deq - (dsmv + stk_cf) - fut_pnl
        ntcf_by_date[dt] = ntcf
        if abs(ntcf) > Decimal("0.0001"):
            ntcf_days += 1
        cum_non_trade_cf += ntcf

        cur_book = sum(
            (dec(pos_by_ds[(dt, s)].qty) * dec(pos_by_ds[(dt, s)].avg_cost) for s in pos_syms_by_date[dt]),
            Decimal(0),
        )
        cur_lhs = dec(ec[i]["total_equity"]) - dec(ec[i]["market_value"]) - cum_fut_mtm + cur_book
        delta_lhs = cur_lhs - prev_lhs
        day_stk_rp = sum(
            (dec(t["realized_pnl"]) for t in stk_trades_by_date[dt] if t.get("realized_pnl") is not None),
            Decimal(0),
        )
        leak = delta_lhs - day_stk_rp
        if i == 1:
            day1_csv_rounding = leak
        prev_lhs = cur_lhs

        bound = Decimal("0.05")
        for s in pos_syms_by_date[pdt] | pos_syms_by_date[dt]:
            pr = pos_by_ds.get((pdt, s))
            cr = pos_by_ds.get((dt, s))
            pq = dec(pr.qty) if pr is not None else Decimal(0)
            cq = dec(cr.qty) if cr is not None else Decimal(0)
            pa = dec(pr.avg_cost) if pr is not None else Decimal(0)
            ca = dec(cr.avg_cost) if cr is not None else Decimal(0)
            if pq != cq or pa != ca:
                bound += (pq + cq) * Decimal("0.00005")
        if abs(leak) > bound:
            exceed_2sided_days += 1

    # 3. Verify all clean closed stock episodes (no CA, no close-day dividend) have 0.000000 diff
    clean_ep_count = 0
    clean_ep_sum_diff = Decimal(0)
    clean_ep_max_abs = Decimal(0)
    same_day_exdiv_closes = 0
    ca_ep_count = 0

    for sym, trs in stk_trades_by_sym.items():
        tmap: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for t in trs:
            tmap[t["trade_date"]].append(t)
        pdict = {str(r.trade_date): r for r in pos_dates_by_sym[sym]}
        rel_dates = sorted(set(pdict.keys()) | set(tmap.keys()))

        ep_q = Decimal(0)
        ep_cost = Decimal(0)
        ep_rp_exp = Decimal(0)
        ep_rp_calc = Decimal(0)
        ep_has_ca = False

        for d in rel_dates:
            dtrs = tmap.get(d, [])
            p = pdict.get(d)
            if ep_q == 0 and dtrs:
                ep_has_ca = False
                ep_cost = Decimal(0)
                ep_rp_exp = Decimal(0)
                ep_rp_calc = Decimal(0)
            for t in dtrs:
                q = dec(t["qty"])
                amt = dec(t["amount"])
                comm = dec(t["commission"])
                sd = dec(t["stamp_duty"])
                tf = dec(t["transfer_fee"])
                if t["side"] == "Buy":
                    ep_q += q
                    ep_cost += amt + comm + tf
                else:
                    if ep_q < q:
                        ep_has_ca = True
                    else:
                        sold_cost = ep_cost * (q / ep_q)
                        ep_cost -= sold_cost
                        ep_q -= q
                        ep_rp_calc += (amt - comm - sd - tf) - sold_cost
                    ep_rp_exp += dec(t["realized_pnl"])
            if p is not None:
                if dec(p.qty) != ep_q or (
                    ep_q > 0 and abs(ep_cost / ep_q - dec(p.avg_cost)) > Decimal("0.00015")
                ):
                    ep_has_ca = True
            else:
                if ep_q == 0 and not ep_has_ca:
                    diff = ep_rp_exp - ep_rp_calc
                    if abs(diff) > Decimal("0.01") and ntcf_by_date.get(d, Decimal(0)) > Decimal(0):
                        same_day_exdiv_closes += 1
                    else:
                        clean_ep_count += 1
                        clean_ep_sum_diff += diff
                        clean_ep_max_abs = max(clean_ep_max_abs, abs(diff))
                else:
                    ca_ep_count += 1
                ep_q = Decimal(0)
                ep_cost = Decimal(0)
                ep_has_ca = False

    # 4. Ending 92 stock positions: net unrealized PnL, embedded open explicit fees, unrounded adjustment
    last_date = dates[-1]
    stk_lp = pos_df[(pos_df["trade_date"] == last_date) & (~pos_df["security_id"].str.endswith(".CCFX"))]
    stk_end_mv = sum((dec(r.market_value) for r in stk_lp.itertuples(index=False)), Decimal(0))
    stk_end_cost_pos = sum((dec(r.qty) * dec(r.avg_cost) for r in stk_lp.itertuples(index=False)), Decimal(0))
    stk_end_unr_pos = stk_end_mv - stk_end_cost_pos

    end_stk_open_fees = Decimal(0)
    end_stk_open_slippage = Decimal(0)
    clean_end_count = 0
    ca_end_count = 0
    clean_end_rounding_adj = Decimal(0)
    ca_end_qtys: list[int] = []

    for r_end in stk_lp.itertuples(index=False):
        sym = str(r_end.security_id)
        idx = len(dates) - 1
        while idx >= 0 and (dates[idx], sym) in pos_by_ds:
            idx -= 1
        ep_start = idx + 1

        q_fee = Decimal(0)
        fee_pool = Decimal(0)
        slip_pool = Decimal(0)
        q_exact = Decimal(0)
        cost_exact = Decimal(0)
        has_ca = False

        for j in range(ep_start, len(dates)):
            d = dates[j]
            row = pos_by_ds[(d, sym)]
            trs = stk_trades_by_ds.get((d, sym), [])
            buy_q = sum((dec(t["qty"]) for t in trs if t["side"] == "Buy"), Decimal(0))
            sell_q = sum((dec(t["qty"]) for t in trs if t["side"] == "Sell"), Decimal(0))
            eod_q = dec(row.qty)

            if q_fee + buy_q - sell_q != eod_q:
                q_fee = eod_q - buy_q + sell_q
            for t in trs:
                tq = dec(t["qty"])
                amt = dec(t["amount"])
                comm = dec(t["commission"])
                tf = dec(t["transfer_fee"])
                slip = dec(t["slippage_cost"])
                if t["side"] == "Buy":
                    q_fee += tq
                    fee_pool += comm + tf
                    slip_pool += slip
                    if not has_ca:
                        q_exact += tq
                        cost_exact += amt + comm + tf
                else:
                    fee_pool -= fee_pool * (tq / q_fee)
                    slip_pool -= slip_pool * (tq / q_fee)
                    q_fee -= tq
                    if not has_ca:
                        cost_exact -= cost_exact * (tq / q_exact)
                        q_exact -= tq

            if not has_ca and (
                q_exact != eod_q or (q_exact > 0 and abs(cost_exact / q_exact - dec(row.avg_cost)) > Decimal("0.00015"))
            ):
                has_ca = True

        end_stk_open_fees += fee_pool
        end_stk_open_slippage += slip_pool
        if not has_ca:
            clean_end_count += 1
            pos_cost = dec(r_end.qty) * dec(r_end.avg_cost)
            clean_end_rounding_adj += pos_cost - cost_exact
        else:
            ca_end_count += 1
            ca_end_qtys.append(int(r_end.qty))

    stk_end_gross_unr_pos = stk_end_unr_pos + end_stk_open_fees

    # 5. Full Delta-NAV accounting closure
    initial_capital = dec(export_data["summary"]["initial_cash"])
    ending_nav = dec(export_data["summary"]["final_equity"])
    actual_dnav = ending_nav - initial_capital
    sum_stk_realized = sum(
        (dec(t["realized_pnl"]) for t in stk_trades if t.get("realized_pnl") is not None),
        Decimal(0),
    )
    sum_fut_realized = sum(
        (dec(t["realized_pnl"]) for t in fut_trades if t.get("realized_pnl") is not None),
        Decimal(0),
    )

    reconstructed_dnav_csv = sum_stk_realized + sum_fut_realized + stk_end_unr_pos + fut_end_net_unr
    residual_csv = reconstructed_dnav_csv - actual_dnav
    residual_csv_bps = residual_csv / initial_capital * BPS_SCALE

    residual_after_clean_unround = residual_csv + clean_end_rounding_adj
    residual_after_clean_unround_bps = residual_after_clean_unround / initial_capital * BPS_SCALE

    all_end_shares = int(stk_lp["qty"].sum())
    all_end_rms = math.sqrt(sum((float(q) * 0.0001) ** 2 / 12.0 for q in stk_lp["qty"]))
    ca_end_rms = math.sqrt(sum((float(q) * 0.0001) ** 2 / 12.0 for q in ca_end_qtys))

    nav_pass = (
        exceed_2sided_days == 0
        and clean_ep_max_abs < Decimal("0.001")
        and abs(residual_csv_bps) < Decimal("0.01")
    )

    closure = {
        "pass": nav_pass,
        "initial_capital": f"{initial_capital:.4f}",
        "ending_nav": f"{ending_nav:.4f}",
        "ending_cash": ec[-1]["cash"],
        "ending_stock_mv": ec[-1]["market_value"],
        "ending_margin_used": ec[-1]["margin_used"],
        "actual_delta_nav_yuan": f"{actual_dnav:.4f}",
        "actual_delta_nav_bps": f"{actual_dnav / initial_capital * BPS_SCALE:.4f}",
        "sum_stock_realized_yuan": f"{sum_stk_realized:.4f}",
        "sum_stock_realized_bps": f"{sum_stk_realized / initial_capital * BPS_SCALE:.4f}",
        "sum_future_realized_yuan": f"{sum_fut_realized:.4f}",
        "sum_future_realized_bps": f"{sum_fut_realized / initial_capital * BPS_SCALE:.4f}",
        "ending_stock_positions": len(stk_lp),
        "ending_stock_gross_unrealized_yuan": f"{stk_end_gross_unr_pos:.4f}",
        "ending_stock_open_explicit_fees_yuan": f"{end_stk_open_fees:.4f}",
        "ending_stock_open_slippage_yuan": f"{end_stk_open_slippage:.4f}",
        "ending_stock_net_unrealized_csv_yuan": f"{stk_end_unr_pos:.4f}",
        "ending_stock_net_unrealized_csv_bps": f"{stk_end_unr_pos / initial_capital * BPS_SCALE:.4f}",
        "ending_future_gross_unrealized_yuan": f"{fut_end_gross_unr:.4f}",
        "ending_future_open_commission_yuan": f"{fut_end_open_comm:.4f}",
        "ending_future_net_unrealized_yuan": f"{fut_end_net_unr:.4f}",
        "ending_future_net_unrealized_bps": f"{fut_end_net_unr / initial_capital * BPS_SCALE:.4f}",
        "net_cash_dividends_yuan": f"{cum_non_trade_cf:.4f}",
        "net_cash_dividends_days": ntcf_days,
        "statutory_dividend_tax_yuan": export_data["summary"]["metrics"]["total_dividend_tax"],
        "other_cash_items_external_yuan": "0.0000",
        "reconstructed_delta_nav_csv_yuan": f"{reconstructed_dnav_csv:.4f}",
        "residual_csv_yuan": f"{residual_csv:+.4f}",
        "residual_csv_bps": f"{residual_csv_bps:+.6f}",
        "clean_end_stocks_count": clean_end_count,
        "ca_end_stocks_count": ca_end_count,
        "clean_end_rounding_adj_yuan": f"{clean_end_rounding_adj:+.4f}",
        "residual_after_clean_unround_yuan": f"{residual_after_clean_unround:+.4f}",
        "residual_after_clean_unround_bps": f"{residual_after_clean_unround_bps:+.6f}",
        "csv_4dp_rounding_proof": {
            "day1_buy_only_csv_rounding_yuan": f"{day1_csv_rounding:+.4f}",
            "days_exceeding_2sided_4dp_bound": exceed_2sided_days,
            "total_trading_days_checked": len(ec) - 1,
            "clean_closed_stock_episodes": clean_ep_count,
            "clean_closed_stock_sum_diff_yuan": f"{clean_ep_sum_diff:+.6f}",
            "clean_closed_stock_max_abs_diff_yuan": f"{clean_ep_max_abs:.6f}",
            "same_day_exdiv_full_closes": same_day_exdiv_closes,
            "ca_closed_stock_episodes": ca_ep_count,
            "ending_92_stocks_total_shares": all_end_shares,
            "ending_92_stocks_1sigma_rms_yuan": f"{all_end_rms:.2f}",
            "ending_35_ca_stocks_1sigma_rms_yuan": f"{ca_end_rms:.2f}",
            "cum_fut_mtm_yuan": f"{cum_fut_mtm:.4f}",
            "cum_stk_total_exact_yuan": f"{cum_stk_trade_mv + cum_non_trade_cf:.4f}",
        },
    }
    return closure, stk_actions


def check_live_readonly_guards(study_id: int, tmp_study_id: int | None) -> dict[str, Any]:
    def run_json(cmd: list[str]) -> dict[str, Any]:
        out = subprocess.check_output(cmd, text=True)
        return json.loads(out)

    version_str = subprocess.check_output(["qsuite", "--version"], text=True).strip()
    caps = run_json(["qsuite", "capabilities", "--json"])
    s24 = run_json(["qsuite", "study", "show", "--study", str(study_id), "--json"])
    res: dict[str, Any] = {
        "cli_version": version_str,
        "server_build_id": caps.get("build_id"),
        "protocol_version": caps.get("protocol_version"),
        "sdk_fingerprint": caps.get("strategy_sdk", {}).get("sdk_fingerprint"),
        "study_24": {
            "id": s24["study"]["id"],
            "status": s24["study"]["status"],
            "is_draft": s24["is_draft"],
            "fee_bps": s24["study"]["fee_bps"],
            "seg2_unlocked_at": s24["study"]["segments"][1]["unlocked_at"],
        },
    }
    if tmp_study_id is not None:
        stmp = run_json(["qsuite", "study", "show", "--study", str(tmp_study_id), "--json"])
        res["tmp_study"] = {
            "id": stmp["study"]["id"],
            "name": stmp["study"]["name"],
            "status": stmp["study"]["status"],
            "is_draft": stmp["is_draft"],
            "fee_bps": stmp["study"]["fee_bps"],
            "seg2_unlocked_at": stmp["study"]["segments"][1]["unlocked_at"],
        }
    return res


def ensure_export(run_id: int, study_id: int, out_dir: Path) -> Path:
    exp_json = out_dir / "export.json"
    pos_csv = out_dir / "positions.csv"
    logs_txt = out_dir / "logs.txt"
    if exp_json.exists() and pos_csv.exists() and logs_txt.exists():
        return out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "qsuite",
            "backtest",
            "export",
            str(run_id),
            "--study",
            str(study_id),
            "--include-positions",
            "--include-logs",
            "--out",
            str(out_dir),
            "--json",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    return out_dir


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify QSuite Wave 1 (PR #254 & PR #242)")
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--old-run-id", type=int, default=2024)
    parser.add_argument("--new-run-id", type=int, default=2035)
    parser.add_argument("--old-dir", type=Path, default=None)
    parser.add_argument("--new-dir", type=Path, default=None)
    parser.add_argument("--sdk-types", type=Path, default=DEFAULT_SDK_TYPES)
    parser.add_argument("--tmp-study-id", type=int, default=25)
    parser.add_argument("--check-live", action="store_true", help="Also run read-only live qsuite checks")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    old_dir = args.old_dir or (DEFAULT_SCRATCH_BASE / f"bt_{args.old_run_id}")
    new_dir = args.new_dir or (DEFAULT_SCRATCH_BASE / f"bt_{args.new_run_id}")
    ensure_export(args.old_run_id, args.study, old_dir)
    ensure_export(args.new_run_id, args.study, new_dir)

    old_data = json.loads((old_dir / "export.json").read_text(encoding="utf-8"))
    new_data = json.loads((new_dir / "export.json").read_text(encoding="utf-8"))
    old_pos = pd.read_csv(old_dir / "positions.csv")
    new_pos = pd.read_csv(new_dir / "positions.csv")
    new_logs = (new_dir / "logs.txt").read_text(encoding="utf-8")

    # OOS blind isolation hard assertion
    assert_in_sample(old_data, old_pos, f"BT#{args.old_run_id}")
    assert_in_sample(new_data, new_pos, f"BT#{args.new_run_id}")

    sdk_res = check_sdk_doc(args.sdk_types)
    parity_res = check_parity(old_data, new_data)
    fut_res, fut_actions, fut_gross_u, fut_open_c, fut_net_u = audit_futures_legs(new_data, new_pos, new_logs)
    nav_res, stk_actions = audit_stock_and_nav_closure(new_data, new_pos, fut_gross_u, fut_open_c, fut_net_u)

    all_actions: dict[str, dict[str, Any]] = {}
    for k, v in sorted(stk_actions.items()):
        all_actions[k] = v.to_dict()
    for k, v in sorted(fut_actions.items()):
        all_actions[k] = v.to_dict()

    close_keys = ("stock_full_close", "stock_partial_sell", "fut_close_today", "fut_roll_close", "fut_full_close_yd", "fut_partial_reduce_yd")
    open_keys = ("stock_open_buy", "stock_add_buy", "fut_open_short", "fut_add_short")
    coverage_pass = all(
        all_actions[k]["null"] == 0 and all_actions[k]["nan_inf"] == 0
        for k in close_keys
        if k in all_actions
    ) and all(
        all_actions[k]["non_null"] == 0
        for k in open_keys
        if k in all_actions
    )

    report: dict[str, Any] = {
        "oos_firewall_verified": True,
        "sdk_doc_check": sdk_res,
        "parity_check": parity_res,
        "realized_pnl_coverage": {"pass": coverage_pass, "by_action": all_actions},
        "nav_closure": nav_res,
        "futures_leg_audit": fut_res,
    }
    if args.check_live:
        report["live_readonly_guards"] = check_live_readonly_guards(args.study, args.tmp_study_id)

    overall_pass = sdk_res["pass"] and parity_res["pass"] and coverage_pass and nav_res["pass"] and fut_res["pass"]
    report["overall_pr254_pass"] = overall_pass

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Print concise human-readable audit summary
    print("=== WAVE 1 PR #254 INDEPENDENT VERIFICATION SUMMARY ===")
    print(f"OOS Firewall (< {OOS_CUTOFF}): PASS")
    print(f"1.1 SDK Doc (FuturePositionView::pre_settle): {'PASS' if sdk_res['pass'] else 'FAIL'} "
          f"({sdk_res.get('path')}#L{sdk_res.get('doc_start_line')}-L{sdk_res.get('pre_settle_line')})")
    print(f"1.2 Parity BT#{args.old_run_id} vs BT#{args.new_run_id}: {'PASS' if parity_res['pass'] else 'FAIL'} "
          f"(final_equity={parity_res['summary_snapshot']['final_equity']}, "
          f"old_nn={parity_res['old_non_null_realized_pnl']}, new_nn={parity_res['new_non_null_realized_pnl']}/{parity_res['total_fills']})")
    print(f"1.3a Coverage Convention: {'PASS' if coverage_pass else 'FAIL'}")
    for act, stats in all_actions.items():
        print(f"   - {act:22s}: count={stats['count']:5d} nn={stats['non_null']:5d} null={stats['null']:5d} "
              f"zero={stats['zero']:3d} nan_inf={stats['nan_inf']} sum={Decimal(stats['sum_export']):16,.4f}")
    print(f"1.3b Delta-NAV Closure: {'PASS' if nav_res['pass'] else 'FAIL'}")
    print(f"   actual_dnav   = {Decimal(nav_res['actual_delta_nav_yuan']):16,.4f} ({nav_res['actual_delta_nav_bps']} bps)")
    print(f"   stk_realized  = {Decimal(nav_res['sum_stock_realized_yuan']):16,.4f} ({nav_res['sum_stock_realized_bps']} bps)")
    print(f"   fut_realized  = {Decimal(nav_res['sum_future_realized_yuan']):16,.4f} ({nav_res['sum_future_realized_bps']} bps)")
    print(f"   stk_end_unr   = {Decimal(nav_res['ending_stock_net_unrealized_csv_yuan']):16,.4f} "
          f"(gross={Decimal(nav_res['ending_stock_gross_unrealized_yuan']):,.4f}, open_fees={Decimal(nav_res['ending_stock_open_explicit_fees_yuan']):,.4f})")
    print(f"   fut_end_unr   = {Decimal(nav_res['ending_future_net_unrealized_yuan']):16,.4f} "
          f"(gross={Decimal(nav_res['ending_future_gross_unrealized_yuan']):,.4f}, open_comm={Decimal(nav_res['ending_future_open_commission_yuan']):,.4f})")
    print(f"   residual_csv  = {nav_res['residual_csv_yuan']} yuan ({nav_res['residual_csv_bps']} bps) "
          f"[after 57 clean unround: {nav_res['residual_after_clean_unround_yuan']} yuan / {nav_res['residual_after_clean_unround_bps']} bps]")
    proof = nav_res["csv_4dp_rounding_proof"]
    print(f"   4dp proof     : days_exceed_bound={proof['days_exceeding_2sided_4dp_bound']}/{proof['total_trading_days_checked']}, "
          f"clean_closed_episodes={proof['clean_closed_stock_episodes']} (max_abs_diff={proof['clean_closed_stock_max_abs_diff_yuan']})")
    print(f"1.3c Futures Legs (IF/IC): {'PASS' if fut_res['pass'] else 'FAIL'} "
          f"(combined={fut_res['combined_fut_net_wan']} wan vs logs={fut_res['logs_fut_net_wan']} wan)")
    for prod in ("IF", "IC"):
        lg = fut_res["legs"][prod]
        print(f"   - {prod}: opens={lg['opens']} closes={lg['closes']} (roll={lg['roll_closes']}, partial={lg['partial_reduces']}, td={lg['close_todays']}) "
              f"diff={lg['total_diff']} max_abs={lg['max_single_abs_diff']} leg_net={lg['leg_total_net_wan']} wan")
    print(f"OVERALL PR #254 VERDICT: {'PASS' if overall_pass else 'FAIL'}")
    return 0 if overall_pass else 1


if __name__ == "__main__":
    sys.exit(main())
