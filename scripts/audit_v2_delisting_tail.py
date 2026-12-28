"""Offline Forensic Audit of 6-Year Single-Stock Tail Losses & Face-Value Delisting Guard.

Zero new backtests (`0` qsuite backtest run). Strictly read-only on cached Study 24
backtest exports with hard OOS firewall enforcement (`Study 24 Seg2 == LOCKED` and
`max(trade_date) < 2025-01-01` across every equity curve, position, and trade record).

Audited Track 1 Champions (2019-01-02 ~ 2024-12-31, 1,456 trading days):
  - BT#2242: New Balanced All-Round Champion (P1* 66283+66308, wb=60%, h=50%, 85/15)
  - BT#2167: Legacy P2 Calmar Anchor         (P2  66259+66283, wb=40%, h=50%, 85/15)
  - BT#2221: Conservative Tier Champion      (P2  66259+66283, wb=40%, h=60%, 80/20)

Outputs:
  1. Top-15 single-stock loss episodes & Top-15 full-period stock losses per champion.
  2. Complete forensic reconstruction of 000413.SZ (Dongxu Optoelectronics, -107.1w
     unbooked delisting write-off in BT#2242) vs BT#2167 / BT#2221 / BT#2163 / BT#2240.
  3. Three-granularity offline counterfactual evaluation of nominal raw price guards
     T in {1.2, 1.5, 2.0, 2.5} CNY:
       - Mode A: Episode entry-price guard (`entry_raw_price < T`, primary spec)
       - Mode B: Tranche buy-fill guard (`buy_fill_price < T`)
       - Mode C: Execution-realistic continuous `PoolFilter::with_min_price(T)`
                 (entry block + forced exit on first non-suspended/non-limit-down day)

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/audit_v2_delisting_tail.py --study 24 \\
        --out-json scratch/delisting_tail_audit.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_pr250_e2e import check_study_guard
from v2_redteam_stress_suite import assert_oos_clean

OOS_CUTOFF = "2025-01-01"
THRESHOLDS: tuple[float, ...] = (1.2, 1.5, 2.0, 2.5)
YEARS = 6.0

# Portable default read-only export cache roots (override via --export-root or env vars)
DEFAULT_EXPORT_ROOTS: tuple[Path, ...] = tuple(
    Path(p).expanduser()
    for p in os.environ.get(
        "RIDGEFORD_EXPORT_ROOTS",
        os.environ.get("RIDGEFORD_EXPORT_BASE", "scratch/exports"),
    ).split(os.pathsep)
    if p.strip()
)

CHAMPIONS: list[dict[str, Any]] = [
    {"bt": 2242, "label": "新均衡全能总冠 (P1* 66283+66308 h=50% 85/15)"},
    {"bt": 2167, "label": "旧 P2 Calmar 锚 (P2 66259+66283 h=50% 85/15)"},
    {"bt": 2221, "label": "稳健档总冠 (P2 66259+66283 h=60% 80/20)"},
]

# Context-only comparison BTs for 000413.SZ forensic cross-check
FORENSIC_EXTRA_BTS: tuple[int, ...] = (2163, 2240)

# Curated A-share security short names for readability in forensic reports
STOCK_NAMES: dict[str, str] = {
    "000413.SZ": "东旭光电(退市)",
    "600317.SH": "营口港(吸收合并)",
    "600277.SH": "亿利洁能(ST后退市)",
    "600811.SH": "东方集团",
    "600467.SH": "好当家",
    "002132.SZ": "恒星科技",
    "002081.SZ": "金螳螂",
    "002773.SZ": "康弘药业",
    "002027.SZ": "分众传媒",
    "002563.SZ": "森马服饰",
    "300413.SZ": "芒果超媒",
    "600885.SH": "宏发股份",
    "603708.SH": "家家悦",
    "603877.SH": "太平鸟",
    "600500.SH": "中化国际",
    "603377.SH": "东方时尚",
    "600271.SH": "航天信息",
    "600567.SH": "山鹰国际",
    "600162.SH": "香江控股",
    "600157.SH": "永泰能源",
    "000882.SZ": "华联股份",
    "600881.SH": "亚泰集团",
    "600545.SH": "卓郎智能",
    "600606.SH": "绿地控股",
    "601992.SH": "金隅集团",
    "000592.SZ": "平潭发展",
    "002131.SZ": "利欧股份",
    "300185.SZ": "通裕重工",
    "600219.SH": "南山铝业",
    "002523.SZ": "天桥起重",
    "600795.SH": "国电电力",
    "601618.SH": "中国中冶",
    "601388.SH": "怡球资源",
    "600067.SH": "冠城大通",
    "000727.SZ": "冠捷科技",
    "600575.SH": "淮河能源",
    "600565.SH": "迪马股份",
    "600170.SH": "上海建工",
    "000709.SZ": "河钢股份",
    "300145.SZ": "中金环境",
    "000785.SZ": "居然之家",
    "600968.SH": "海油发展",
    "600252.SH": "中恒集团",
    "000100.SZ": "TCL科技",
    "300682.SZ": "朗新集团",
    "000026.SZ": "飞亚达",
    "600066.SH": "宇通客车",
    "002158.SZ": "汉钟精机",
    "002241.SZ": "歌尔股份",
    "603681.SH": "永冠新材",
    "002449.SZ": "国星光电",
    "603225.SH": "新凤鸣",
    "002373.SZ": "千方科技",
    "300463.SZ": "迈克生物",
    "300433.SZ": "蓝思科技",
    "002299.SZ": "圣农发展",
    "300230.SZ": "永利股份",
    "000656.SZ": "金科股份",
    "002322.SZ": "理工能科",
    "600496.SH": "精工钢构",
    "300498.SZ": "温氏股份",
    "603113.SH": "金能科技",
    "600488.SH": "津药药业",
    "002376.SZ": "新北洋",
    "000560.SZ": "我爱我家",
    "300253.SZ": "卫宁健康",
}


def is_stock_symbol(sec: str) -> bool:
    return sec.endswith((".SZ", ".SH", ".BJ"))


def resolve_export_dir(
    bt: int,
    study: int,
    export_roots: list[Path],
    fallback_dir: Path,
) -> Path:
    """Locate cached read-only export bundle for `bt`, or export read-only if missing."""
    for root in export_roots:
        cand = root / f"bt_{bt}"
        if (cand / "export.json").exists() and (cand / "positions.csv").exists():
            return cand
    out_dir = fallback_dir / f"bt_{bt}"
    out_dir.mkdir(parents=True, exist_ok=True)
    if not (out_dir / "export.json").exists() or not (out_dir / "positions.csv").exists():
        subprocess.check_call(
            [
                "qsuite",
                "backtest",
                "export",
                str(bt),
                "--study",
                str(study),
                "--out-dir",
                str(out_dir),
            ]
        )
    return out_dir


def load_backtest_tables(
    bt: int,
    study: int,
    export_roots: list[Path],
    fallback_dir: Path,
) -> tuple[dict[str, Any], pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Load export.json and positions.csv with strict OOS firewall enforcement."""
    bt_dir = resolve_export_dir(bt, study, export_roots, fallback_dir)
    data = json.loads((bt_dir / "export.json").read_text(encoding="utf-8"))
    pos = pd.read_csv(bt_dir / "positions.csv")
    ec = pd.DataFrame(data["equity_curve"])
    trades = pd.DataFrame(data["trades"])

    assert_oos_clean(ec["trade_date"], f"bt_{bt}:equity_curve")
    assert_oos_clean(pos["trade_date"], f"bt_{bt}:positions")
    assert_oos_clean(trades["trade_date"], f"bt_{bt}:trades")

    for col in ("total_equity", "cash", "market_value"):
        if col in ec.columns:
            ec[col] = pd.to_numeric(ec[col], errors="coerce")
    for col in (
        "qty",
        "price",
        "amount",
        "commission",
        "stamp_duty",
        "transfer_fee",
        "slippage_cost",
        "realized_pnl",
    ):
        if col in trades.columns:
            trades[col] = pd.to_numeric(trades[col], errors="coerce")
    for col in ("qty", "sellable_qty", "avg_cost", "close_price", "market_value", "weight"):
        if col in pos.columns:
            pos[col] = pd.to_numeric(pos[col], errors="coerce")

    return data, ec, pos, trades


def _round_fen(val: float) -> float:
    """Half-up rounding to 0.01 CNY matching SSE/SZSE price limit ticks."""
    return int(val * 100.0 + 0.5 + 1e-9) / 100.0


def _detect_limit_or_suspended_mask(closes: list[float]) -> list[bool]:
    """Infer tradability lock on each held day from daily close trajectory.

    Returns a list of booleans where True means day `i` is likely un-sellable
    (either inside a multi-day suspension freeze or locked in a one-word
    ST -5% / mainboard -10% limit-down cascade using exact 0.01 CNY tick rounding).
    """
    n = len(closes)
    locked = [False] * n
    # 1. Mark runs of >= 5 identical consecutive close prices as suspension freezes
    i = 0
    while i < n:
        j = i + 1
        while j < n and closes[j] == closes[i]:
            j += 1
        if j - i >= 5:
            for k in range(i + 1, j):
                locked[k] = True
        i = j

    # 2. Mark exact 1-fen rounded ST -5% (consecutive >= 2 days) & Mainboard -10% limit-downs
    st_streak = 0
    for k in range(1, n):
        prev_c = closes[k - 1]
        cur_c = closes[k]
        if prev_c <= 0:
            st_streak = 0
            continue
        lim10 = _round_fen(prev_c * 0.90)
        lim5 = _round_fen(prev_c * 0.95)
        if cur_c <= lim10 + 1e-9:
            locked[k] = True
            st_streak = 0
        elif cur_c <= lim5 + 1e-9:
            st_streak += 1
            if st_streak >= 2:
                locked[k] = True
                locked[k - 1] = True
        else:
            st_streak = 0
    return locked


def extract_stock_episodes(
    data: dict[str, Any],
    ec: pd.DataFrame,
    pos: pd.DataFrame,
    trades: pd.DataFrame,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Reconstruct every contiguous stock holding episode with exact PnL closure."""
    initial_cash = float(data["summary"]["initial_cash"])
    all_dates = sorted(ec["trade_date"].astype(str).unique())
    last_date = all_dates[-1]
    assert last_date < OOS_CUTOFF, f"OOS violation: {last_date}"
    date_idx = {dt: i for i, dt in enumerate(all_dates)}
    next_date = {all_dates[i]: all_dates[i + 1] for i in range(len(all_dates) - 1)}
    eq_map = dict(zip(ec["trade_date"].astype(str), ec["total_equity"].astype(float)))

    s_pos = pos[pos["security_id"].map(is_stock_symbol)].copy()
    s_trades = trades[trades["security_id"].map(is_stock_symbol)].copy()

    episodes: list[dict[str, Any]] = []
    for sym, grp in s_pos.groupby("security_id"):
        grp = grp.sort_values("trade_date").reset_index(drop=True)
        idxs = [date_idx[str(dt)] for dt in grp["trade_date"]]
        cuts = [0]
        for k in range(1, len(idxs)):
            if idxs[k] != idxs[k - 1] + 1:
                cuts.append(k)
        cuts.append(len(idxs))

        t_sym = s_trades[s_trades["security_id"] == sym].sort_values(["trade_date", "order_id"])

        for ci in range(len(cuts) - 1):
            sub = grp.iloc[cuts[ci] : cuts[ci + 1]].reset_index(drop=True)
            start_dt = str(sub["trade_date"].iloc[0])
            last_pos_dt = str(sub["trade_date"].iloc[-1])
            exit_cand_dt = next_date.get(last_pos_dt, last_pos_dt)

            t_in = t_sym[
                (t_sym["trade_date"] >= start_dt) & (t_sym["trade_date"] <= last_pos_dt)
            ]
            t_exit = (
                t_sym[(t_sym["trade_date"] == exit_cand_dt) & (t_sym["side"] == "Sell")]
                if exit_cand_dt != last_pos_dt
                else pd.DataFrame(columns=t_sym.columns)
            )
            t_all = pd.concat([t_in, t_exit], ignore_index=True) if len(t_exit) else t_in

            buys = t_all[t_all["side"] == "Buy"].copy()
            sells = t_all[t_all["side"] == "Sell"].copy()
            realized = float(sells["realized_pnl"].sum()) if len(sells) else 0.0

            still_open = last_pos_dt == last_date
            last_qty = float(sub["qty"].iloc[-1])
            last_avg_cost = float(sub["avg_cost"].iloc[-1])
            last_close = float(sub["close_price"].iloc[-1])
            exit_sell_qty = float(t_exit["qty"].sum()) if len(t_exit) else 0.0

            delisted = False
            if still_open:
                status = "OPEN_END"
                exit_dt = last_date
                unbooked = last_qty * (last_close - last_avg_cost)
            elif len(t_exit) > 0 and exit_sell_qty >= last_qty * 0.99:
                status = "CLOSED"
                exit_dt = exit_cand_dt
                unbooked = 0.0
            else:
                status = "DELISTED_NO_SELL"
                exit_dt = last_pos_dt
                delisted = True
                unbooked = last_qty * (last_close - last_avg_cost)

            total_pnl = realized + unbooked
            entry_price = (
                float(buys["price"].iloc[0]) if len(buys) else float(sub["avg_cost"].iloc[0])
            )
            total_buy_qty = float(buys["qty"].sum()) if len(buys) else 0.0
            vwap_buy = (
                float((buys["price"] * buys["qty"]).sum() / total_buy_qty)
                if total_buy_qty > 0
                else entry_price
            )
            closes = [float(x) for x in sub["close_price"].tolist()]
            max_flat = 1
            cur_flat = 1
            for j in range(1, len(closes)):
                if closes[j] == closes[j - 1]:
                    cur_flat += 1
                    max_flat = max(max_flat, cur_flat)
                else:
                    cur_flat = 1

            rets = [
                (closes[j] / closes[j - 1] - 1.0) if closes[j - 1] > 0 else 0.0
                for j in range(1, len(closes))
            ]
            st_5pct_days = sum(1 for r in rets if -0.056 <= r <= -0.046)
            limit_10pct_days = sum(1 for r in rets if r <= -0.095)

            nav_at_entry = eq_map[start_dt]
            episodes.append(
                {
                    "security_id": sym,
                    "name": STOCK_NAMES.get(sym, ""),
                    "start_date": start_dt,
                    "last_pos_date": last_pos_dt,
                    "exit_date": exit_dt,
                    "hold_days": len(sub),
                    "n_buys": len(buys),
                    "n_sells": len(sells),
                    "entry_price": round(entry_price, 4),
                    "vwap_buy": round(vwap_buy, 4),
                    "min_close": round(min(closes), 4),
                    "last_close": round(last_close, 4),
                    "max_flat_days": int(max_flat),
                    "st_5pct_drop_days": int(st_5pct_days),
                    "limit_10pct_drop_days": int(limit_10pct_days),
                    "status": status,
                    "delisted": delisted,
                    "realized_pnl": round(realized, 2),
                    "unbooked_pnl": round(unbooked, 2),
                    "total_pnl": round(total_pnl, 2),
                    "total_pnl_wan": round(total_pnl / 1e4, 2),
                    "bps_init_cash": round(total_pnl / initial_cash * 10_000.0, 2),
                    "bps_entry_nav": round(total_pnl / nav_at_entry * 10_000.0, 2),
                    "_pos_df": sub,
                    "_trades_df": t_all,
                }
            )

    recon = {
        "initial_cash": initial_cash,
        "episode_count": len(episodes),
        "unique_stocks": len({e["security_id"] for e in episodes}),
        "sum_episode_pnl_wan": round(sum(e["total_pnl"] for e in episodes) / 1e4, 2),
        "delisted_episodes": [
            {k: v for k, v in e.items() if not k.startswith("_")}
            for e in episodes
            if e["delisted"]
        ],
    }
    return episodes, recon


def _public_ep(ep: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in ep.items() if not k.startswith("_")}


def build_top15_tables(
    episodes: list[dict[str, Any]], initial_cash: float
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return Top-15 worst single-stock episodes and Top-15 worst full-period stocks."""
    top15_ep = [_public_ep(e) for e in sorted(episodes, key=lambda x: x["total_pnl"])[:15]]

    by_stock: dict[str, list[dict[str, Any]]] = {}
    for ep in episodes:
        by_stock.setdefault(ep["security_id"], []).append(ep)

    stock_rows: list[dict[str, Any]] = []
    for sym, eps in by_stock.items():
        tot = sum(e["total_pnl"] for e in eps)
        stock_rows.append(
            {
                "security_id": sym,
                "name": STOCK_NAMES.get(sym, ""),
                "episodes": len(eps),
                "first_date": min(e["start_date"] for e in eps),
                "last_date": max(e["exit_date"] for e in eps),
                "min_entry_price": round(min(e["entry_price"] for e in eps), 4),
                "min_close": round(min(e["min_close"] for e in eps), 4),
                "any_delisted": any(e["delisted"] for e in eps),
                "total_pnl": round(tot, 2),
                "total_pnl_wan": round(tot / 1e4, 2),
                "bps_init_cash": round(tot / initial_cash * 10_000.0, 2),
            }
        )
    top15_stk = sorted(stock_rows, key=lambda x: x["total_pnl"])[:15]
    return top15_ep, top15_stk


def evaluate_entry_guard_counterfactual(
    episodes: list[dict[str, Any]],
    initial_cash: float,
    thresholds: tuple[float, ...] = THRESHOLDS,
) -> list[dict[str, Any]]:
    """Mode A: Episode entry-price guard (`entry_raw_price < T`, primary spec)."""
    rows: list[dict[str, Any]] = []
    for thr in thresholds:
        blocked = [e for e in episodes if e["entry_price"] < thr]
        losers = [e for e in blocked if e["total_pnl"] < 0]
        winners = [e for e in blocked if e["total_pnl"] > 0]
        delist_losers = [e for e in losers if e["delisted"]]

        avoided_loss = -sum(e["total_pnl"] for e in losers)
        delist_avoided = -sum(e["total_pnl"] for e in delist_losers)
        missed_gain = sum(e["total_pnl"] for e in winners)
        net_yuan = avoided_loss - missed_gain
        ann_bps = (net_yuan / initial_cash) * 10_000.0 / YEARS

        top_missed_winners = [
            {
                "security_id": w["security_id"],
                "name": w["name"],
                "start_date": w["start_date"],
                "exit_date": w["exit_date"],
                "entry_price": w["entry_price"],
                "pnl_wan": w["total_pnl_wan"],
            }
            for w in sorted(winners, key=lambda x: -x["total_pnl"])[:5]
        ]
        top_avoided_losers = [
            {
                "security_id": x["security_id"],
                "name": x["name"],
                "start_date": x["start_date"],
                "exit_date": x["exit_date"],
                "entry_price": x["entry_price"],
                "delisted": x["delisted"],
                "pnl_wan": x["total_pnl_wan"],
            }
            for x in sorted(losers, key=lambda x: x["total_pnl"])[:5]
        ]
        rows.append(
            {
                "threshold_yuan": thr,
                "blocked_episodes": len(blocked),
                "blocked_losers": len(losers),
                "blocked_winners": len(winners),
                "hit_rate_pct": round(100.0 * len(losers) / max(len(blocked), 1), 1),
                "avoided_loss_yuan": round(avoided_loss, 2),
                "avoided_loss_wan": round(avoided_loss / 1e4, 2),
                "delist_loss_share_pct": (
                    round(100.0 * delist_avoided / avoided_loss, 1) if avoided_loss > 0 else 0.0
                ),
                "missed_gain_yuan": round(missed_gain, 2),
                "missed_gain_wan": round(missed_gain / 1e4, 2),
                "net_pnl_yuan": round(net_yuan, 2),
                "net_pnl_wan": round(net_yuan / 1e4, 2),
                "net_ann_bps": round(ann_bps, 2),
                "top_avoided_losers": top_avoided_losers,
                "top_missed_winners": top_missed_winners,
            }
        )
    return rows


def evaluate_tranche_buy_guard_counterfactual(
    episodes: list[dict[str, Any]],
    initial_cash: float,
    thresholds: tuple[float, ...] = THRESHOLDS,
) -> list[dict[str, Any]]:
    """Mode B: Block individual buy fills with `buy_price < T` (pro-rata PnL attribution)."""
    rows: list[dict[str, Any]] = []
    for thr in thresholds:
        blocked_fills = 0
        avoided_loss = 0.0
        missed_gain = 0.0
        affected_eps = 0
        for ep in episodes:
            t_all: pd.DataFrame = ep["_trades_df"]
            buys = t_all[t_all["side"] == "Buy"]
            if len(buys) == 0:
                continue
            low_buys = buys[buys["price"] < thr]
            if len(low_buys) == 0:
                continue
            affected_eps += 1
            blocked_fills += len(low_buys)
            # Attribute episode PnL proportionally by cost basis of low-price buy fills
            # using exact realized exit VWAP / terminal close vs fill price.
            total_buy_qty = float(buys["qty"].sum())
            if total_buy_qty <= 0:
                continue
            # Effective average exit/terminal price per share across the episode
            ep_exit_px = ep["vwap_buy"] + ep["total_pnl"] / total_buy_qty
            lot_pnl = float(((ep_exit_px - low_buys["price"]) * low_buys["qty"]).sum())
            if lot_pnl < 0:
                avoided_loss += -lot_pnl
            else:
                missed_gain += lot_pnl
        net_yuan = avoided_loss - missed_gain
        rows.append(
            {
                "threshold_yuan": thr,
                "affected_episodes": affected_eps,
                "blocked_buy_fills": blocked_fills,
                "avoided_loss_wan": round(avoided_loss / 1e4, 2),
                "missed_gain_wan": round(missed_gain / 1e4, 2),
                "net_pnl_wan": round(net_yuan / 1e4, 2),
                "net_ann_bps": round((net_yuan / initial_cash) * 10_000.0 / YEARS, 2),
            }
        )
    return rows


def evaluate_continuous_poolfilter_counterfactual(
    episodes: list[dict[str, Any]],
    initial_cash: float,
    thresholds: tuple[float, ...] = THRESHOLDS,
) -> list[dict[str, Any]]:
    """Mode C: Execution-realistic continuous `PoolFilter::with_min_price(T)`.

    - If `entry_price < T`: entire episode is blocked at entry.
    - Else if held `close_price` drops `< T` on day `t`: strategy attempts to exit on the
      first subsequent **tradable** (non-suspended, non-one-word-limit-down) day `k > t`.
      If every remaining day until suspension/delisting is locked (e.g. 000413.SZ at T=1.2
      after 2024-07-09), no early exit is physically possible (`locked_unexitable += 1`).
    """
    rows: list[dict[str, Any]] = []
    for thr in thresholds:
        entry_blk_cnt = 0
        entry_blk_delta = 0.0
        exit_trig_cnt = 0
        exit_trig_delta = 0.0
        locked_unexitable = 0
        notable_exits: list[dict[str, Any]] = []

        for ep in episodes:
            if ep["entry_price"] < thr:
                entry_blk_cnt += 1
                entry_blk_delta += -ep["total_pnl"]
                continue

            sub: pd.DataFrame = ep["_pos_df"]
            closes = [float(x) for x in sub["close_price"].tolist()]
            below_idxs = [i for i, c in enumerate(closes) if c < thr]
            if not below_idxs:
                continue

            locked_mask = _detect_limit_or_suspended_mask(closes)
            first_trig = below_idxs[0]
            # Find first tradable day strictly after first_trig
            exec_idx: int | None = None
            for k in range(first_trig + 1, len(closes)):
                if not locked_mask[k]:
                    exec_idx = k
                    break

            if exec_idx is None:
                locked_unexitable += 1
                continue

            # Conservative fill proxy: prev close (open proxy) with 30 bps sell friction
            exec_dt = str(sub["trade_date"].iloc[exec_idx])
            prev_row = sub.iloc[exec_idx - 1]
            exec_px = float(prev_row["close_price"]) * (1.0 - 0.003)
            qty_held = float(prev_row["qty"])
            cost_held = float(prev_row["avg_cost"])

            t_all: pd.DataFrame = ep["_trades_df"]
            prior_sells = t_all[
                (t_all["trade_date"] <= str(prev_row["trade_date"])) & (t_all["side"] == "Sell")
            ]
            real_before = float(prior_sells["realized_pnl"].sum()) if len(prior_sells) else 0.0
            cf_pnl = real_before + qty_held * (exec_px - cost_held)
            delta = cf_pnl - ep["total_pnl"]

            exit_trig_cnt += 1
            exit_trig_delta += delta
            notable_exits.append(
                {
                    "security_id": ep["security_id"],
                    "name": ep["name"],
                    "start_date": ep["start_date"],
                    "forced_exit_date": exec_dt,
                    "trigger_close": round(closes[first_trig], 2),
                    "actual_pnl_wan": ep["total_pnl_wan"],
                    "cf_pnl_wan": round(cf_pnl / 1e4, 2),
                    "delta_wan": round(delta / 1e4, 2),
                }
            )

        total_net = entry_blk_delta + exit_trig_delta
        rows.append(
            {
                "threshold_yuan": thr,
                "entry_blocked": entry_blk_cnt,
                "entry_delta_wan": round(entry_blk_delta / 1e4, 2),
                "forced_exits": exit_trig_cnt,
                "locked_unexitable": locked_unexitable,
                "forced_exit_delta_wan": round(exit_trig_delta / 1e4, 2),
                "total_net_wan": round(total_net / 1e4, 2),
                "total_net_ann_bps": round((total_net / initial_cash) * 10_000.0 / YEARS, 2),
                "best_exits": sorted(notable_exits, key=lambda x: -x["delta_wan"])[:3],
                "worst_exits": sorted(notable_exits, key=lambda x: x["delta_wan"])[:3],
            }
        )
    return rows


def build_000413_forensic(
    study: int,
    export_roots: list[Path],
    fallback_dir: Path,
) -> dict[str, Any]:
    """Detailed forensic reconstruction of 000413.SZ across BT#2242/2167/2221/2163/2240."""
    cross_bt: dict[int, dict[str, Any]] = {}
    bt2242_milestones: dict[str, Any] = {}

    for bt in (2242, 2167, 2221, 2163, 2240):
        data, ec, pos, trades = load_backtest_tables(bt, study, export_roots, fallback_dir)
        eps, _ = extract_stock_episodes(data, ec, pos, trades)
        eps_413 = [e for e in eps if e["security_id"] == "000413.SZ"]
        t413 = trades[trades["security_id"] == "000413.SZ"].sort_values(["trade_date", "order_id"])
        cross_bt[bt] = {
            "episodes": [_public_ep(e) for e in eps_413],
            "trades": [
                {
                    "trade_date": str(r["trade_date"]),
                    "side": str(r["side"]),
                    "qty": int(r["qty"]),
                    "price": float(r["price"]),
                    "amount": float(r["amount"]),
                    "realized_pnl": (
                        None if pd.isna(r["realized_pnl"]) else round(float(r["realized_pnl"]), 2)
                    ),
                }
                for _, r in t413.iterrows()
            ],
        }
        if bt == 2242 and eps_413:
            sub: pd.DataFrame = eps_413[0]["_pos_df"]
            first_lt_2 = sub[sub["close_price"] < 2.0]["trade_date"].iloc[0]
            first_lt_1p5 = sub[sub["close_price"] < 1.5]["trade_date"].iloc[0]
            first_lt_1p2 = sub[sub["close_price"] < 1.2]["trade_date"].iloc[0]
            first_lt_1p0 = sub[sub["close_price"] < 1.0]["trade_date"].iloc[0]
            lt_1_days = sub[sub["close_price"] < 1.0]
            # 20th consecutive trading day < 1.00 (excluding final delisting suspension at 0.37)
            active_lt1 = sub[(sub["trade_date"] >= "2024-07-18") & (sub["trade_date"] <= "2024-08-14")]
            bt2242_milestones = {
                "first_buy_date": "2022-08-25",
                "first_buy_price": 2.17,
                "first_close_lt_2p0": str(first_lt_2),
                "first_close_lt_1p5": str(first_lt_1p5),
                "last_trading_day_before_annual_report_suspension": "2024-04-30",
                "pre_suspension_close": 1.43,
                "annual_report_suspension_span": "2024-05-06..2024-07-08 (43 trading days @ 1.43)",
                "st_resume_and_limit_down_span": "2024-07-09..2024-08-14 (27 consecutive -5% one-word limit-downs: 1.43 -> 0.37)",
                "first_close_lt_1p2": str(first_lt_1p2),
                "first_close_lt_1p0": str(first_lt_1p0),
                "twenty_day_below_1_yuan_trigger_date": "2024-08-14",
                "active_trading_days_below_1_yuan": len(active_lt1),
                "delist_wait_suspension_span": "2024-08-15..2024-10-10 (35 trading days @ 0.37)",
                "final_qty": int(sub["qty"].iloc[-1]),
                "final_avg_cost": float(sub["avg_cost"].iloc[-1]),
                "final_close": float(sub["close_price"].iloc[-1]),
                "unbooked_delist_writeoff_wan": round(eps_413[0]["unbooked_pnl"] / 1e4, 2),
                "prior_realized_pnl_wan": round(eps_413[0]["realized_pnl"] / 1e4, 2),
                "episode_total_pnl_wan": eps_413[0]["total_pnl_wan"],
                "total_days_close_lt_1_yuan_in_positions": len(lt_1_days),
            }

    return {"bt2242_milestones": bt2242_milestones, "cross_bt_comparison": cross_bt}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Offline forensic audit of single-stock tail losses & delisting price guards."
    )
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument(
        "--export-root",
        type=Path,
        action="append",
        default=None,
        help="Additional cached export root directory to search before falling back to qsuite export.",
    )
    parser.add_argument("--fallback-dir", type=Path, default=Path("scratch/exports_delist_audit"))
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args(argv)

    study_guard = check_study_guard(args.study)
    export_roots = list(args.export_root or []) + list(DEFAULT_EXPORT_ROOTS)

    champion_reports: dict[int, dict[str, Any]] = {}
    for ch in CHAMPIONS:
        bt = int(ch["bt"])
        data, ec, pos, trades = load_backtest_tables(bt, args.study, export_roots, args.fallback_dir)
        episodes, recon = extract_stock_episodes(data, ec, pos, trades)
        init_cash = recon["initial_cash"]
        top15_ep, top15_stk = build_top15_tables(episodes, init_cash)
        mode_a = evaluate_entry_guard_counterfactual(episodes, init_cash)
        mode_b = evaluate_tranche_buy_guard_counterfactual(episodes, init_cash)
        mode_c = evaluate_continuous_poolfilter_counterfactual(episodes, init_cash)
        champion_reports[bt] = {
            "bt": bt,
            "label": ch["label"],
            "reconciliation": recon,
            "top15_episodes": top15_ep,
            "top15_full_period_stocks": top15_stk,
            "counterfactual_mode_a_entry_only": mode_a,
            "counterfactual_mode_b_tranche_buy": mode_b,
            "counterfactual_mode_c_continuous_poolfilter": mode_c,
        }

    forensic_413 = build_000413_forensic(args.study, export_roots, args.fallback_dir)

    payload = {
        "study_guard": study_guard,
        "oos_cutoff": OOS_CUTOFF,
        "thresholds_yuan": list(THRESHOLDS),
        "champions": champion_reports,
        "forensic_000413_sz": forensic_413,
    }

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    print("=== STUDY GUARD ===", json.dumps(study_guard, ensure_ascii=False))
    for bt, rep in champion_reports.items():
        rc = rep["reconciliation"]
        print(
            f"\n=== BT#{bt} {rep['label']} | episodes={rc['episode_count']} "
            f"stocks={rc['unique_stocks']} sum_pnl={rc['sum_episode_pnl_wan']:+.2f}w ==="
        )
        print("Mode A (Entry-Only: entry_raw_price < T):")
        for r in rep["counterfactual_mode_a_entry_only"]:
            print(
                f"  T<{r['threshold_yuan']:.1f}: n={r['blocked_episodes']:2d} "
                f"(L={r['blocked_losers']:2d}/W={r['blocked_winners']:2d}, hit={r['hit_rate_pct']:5.1f}%) | "
                f"avoid={r['avoided_loss_wan']:6.2f}w (delist={r['delist_loss_share_pct']:4.1f}%) | "
                f"miss={r['missed_gain_wan']:7.2f}w | NET={r['net_pnl_wan']:+7.2f}w ({r['net_ann_bps']:+6.2f} bps/yr)"
            )
        print("Mode B (Tranche Buy-Fill Guard: buy_price < T):")
        for r in rep["counterfactual_mode_b_tranche_buy"]:
            print(
                f"  T<{r['threshold_yuan']:.1f}: eps={r['affected_episodes']:2d} fills={r['blocked_buy_fills']:3d} | "
                f"avoid={r['avoided_loss_wan']:6.2f}w | miss={r['missed_gain_wan']:7.2f}w | "
                f"NET={r['net_pnl_wan']:+7.2f}w ({r['net_ann_bps']:+6.2f} bps/yr)"
            )
        print("Mode C (Execution-Realistic Continuous PoolFilter::with_min_price(T)):")
        for r in rep["counterfactual_mode_c_continuous_poolfilter"]:
            print(
                f"  T<{r['threshold_yuan']:.1f}: entry={r['entry_blocked']:2d}({r['entry_delta_wan']:+7.2f}w) + "
                f"exit={r['forced_exits']:2d}(locked={r['locked_unexitable']}, {r['forced_exit_delta_wan']:+7.2f}w) "
                f"=> NET={r['total_net_wan']:+7.2f}w ({r['total_net_ann_bps']:+6.2f} bps/yr)"
            )

    print("\n=== 000413.SZ FORENSIC MILESTONES (BT#2242) ===")
    print(json.dumps(forensic_413["bt2242_milestones"], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
