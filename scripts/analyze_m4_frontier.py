"""Read-only M4 absolute-return frontier, PnL decomposition, and stress-window attribution.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
        python scripts/analyze_m4_frontier.py --study 22 --run-ids 1905 1927 ...
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

TRADING_DAYS_PER_YEAR = 252.0
CSI300_DIV_YIELD_MID = 0.025

STRESS_WINDOWS: list[tuple[str, str, str]] = [
    ("2019Q2 贸易摩擦回调", "2019-04-01", "2019-06-30"),
    ("2020Q1 疫情冲击", "2020-01-02", "2020-03-31"),
    ("2022 全年熊市", "2022-01-04", "2022-12-30"),
    ("2024.01–02 流动性冲击", "2024-01-02", "2024-02-29"),
    ("2024.09–12 924 急涨", "2024-09-02", "2024-12-31"),
]


@dataclass(frozen=True)
class LogTelemetry:
    mode: str | None = None
    mean_if_pct: float | None = None
    mean_ic_pct: float | None = None
    mean_total_hedge_pct: float | None = None
    mean_margin_util_pct: float | None = None
    peak_margin_util_pct: float | None = None
    rolls: int | None = None
    xfer_to_fut: int | None = None
    xfer_to_stock: int | None = None
    mean_beta_if: float | None = None
    mean_beta_ic: float | None = None
    mean_beta_sum: float | None = None
    stock_net_pnl_wan: float | None = None
    fut_net_pnl_wan: float | None = None
    spot_hedge_theo_wan: float | None = None
    basis_roll_friction_wan: float | None = None
    fut_comm_wan: float | None = None
    stock_ann_to: float | None = None
    fut_ann_to: float | None = None
    mean_exposure_pct: float | None = None
    min_exposure_pct: float | None = None


def _extract_float(pattern: str, text: str) -> float | None:
    m = re.search(pattern, text)
    return float(m.group(1)) if m else None


def _extract_int(pattern: str, text: str) -> int | None:
    m = re.search(pattern, text)
    return int(m.group(1)) if m else None


def parse_logs(log_text: str) -> LogTelemetry:
    m_mode = re.search(r"ridgeford_abs_hedged summary: mode=([A-Z0-9_]+)", log_text)
    return LogTelemetry(
        mode=m_mode.group(1) if m_mode else None,
        mean_if_pct=_extract_float(r"mean_if_notional=([+-]?\d+(?:\.\d+)?)%", log_text),
        mean_ic_pct=_extract_float(r"mean_ic_notional=([+-]?\d+(?:\.\d+)?)%", log_text),
        mean_total_hedge_pct=_extract_float(r"mean_total_hedge=([+-]?\d+(?:\.\d+)?)%", log_text),
        mean_margin_util_pct=_extract_float(r"mean_margin_util=([+-]?\d+(?:\.\d+)?)%", log_text),
        peak_margin_util_pct=_extract_float(r"peak_margin_util=([+-]?\d+(?:\.\d+)?)%", log_text),
        rolls=_extract_int(r"rolls=(\d+)", log_text),
        xfer_to_fut=_extract_int(r"xfer_to_fut=(\d+)", log_text),
        xfer_to_stock=_extract_int(r"xfer_to_stock=(\d+)", log_text),
        mean_beta_if=_extract_float(r"mean_beta_if=([+-]?\d+(?:\.\d+)?)", log_text),
        mean_beta_ic=_extract_float(r"mean_beta_ic=([+-]?\d+(?:\.\d+)?)", log_text),
        mean_beta_sum=_extract_float(r"mean_beta_sum=([+-]?\d+(?:\.\d+)?)", log_text),
        stock_net_pnl_wan=_extract_float(r"stock_net_pnl_wan=([+-]?\d+(?:\.\d+)?)", log_text),
        fut_net_pnl_wan=_extract_float(r"fut_net_pnl_wan=([+-]?\d+(?:\.\d+)?)", log_text),
        spot_hedge_theo_wan=_extract_float(r"spot_hedge_theo_wan=([+-]?\d+(?:\.\d+)?)", log_text),
        basis_roll_friction_wan=_extract_float(
            r"basis_roll_friction_wan=([+-]?\d+(?:\.\d+)?)", log_text
        ),
        fut_comm_wan=_extract_float(r"fut_comm_wan=([+-]?\d+(?:\.\d+)?)", log_text),
        stock_ann_to=_extract_float(r"stock_ann_to=([+-]?\d+(?:\.\d+)?)x", log_text),
        fut_ann_to=_extract_float(r"fut_ann_to=([+-]?\d+(?:\.\d+)?)x", log_text),
        mean_exposure_pct=_extract_float(r"mean_exposure=([+-]?\d+(?:\.\d+)?)%", log_text),
        min_exposure_pct=_extract_float(r"min_exposure=([+-]?\d+(?:\.\d+)?)%", log_text),
    )


def fetch_show(run_id: int, study: int) -> dict[str, Any]:
    out = subprocess.check_output(
        ["qsuite", "backtest", "show", str(run_id), "--study", str(study), "--json"],
        text=True,
    )
    return json.loads(out)


def fetch_logs(run_id: int, study: int) -> str:
    out = subprocess.check_output(
        [
            "qsuite",
            "backtest",
            "logs",
            str(run_id),
            "--study",
            str(study),
            "--limit",
            "16384",
            "--json",
        ],
        text=True,
    )
    return str(json.loads(out).get("content", ""))


def curve_df(payload: dict[str, Any]) -> pd.DataFrame:
    df = pd.DataFrame(payload["equity_curve"])
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df["year"] = df["trade_date"].dt.year
    df["equity"] = df["total_equity"].astype(float)
    df["bench_nav"] = df["benchmark_nav"].astype(float)
    df["port_ret"] = df["daily_return"].astype(float)
    df["bench_ret"] = df["bench_nav"].pct_change().fillna(df["bench_nav"] - 1.0)
    df["margin_used"] = df["margin_used"].astype(float)
    df["margin_pct_total"] = df["margin_used"] / df["equity"].clip(lower=1.0)
    return df


def window_metrics(sub: pd.DataFrame) -> dict[str, float]:
    if sub.empty:
        return {"ret": 0.0, "bench_ret": 0.0, "mdd": 0.0, "bench_mdd": 0.0, "peak_margin_tot": 0.0}
    nav = (1.0 + sub["port_ret"]).cumprod()
    bnav = (1.0 + sub["bench_ret"]).cumprod()
    mdd = float((1.0 - nav / nav.cummax()).max())
    bmdd = float((1.0 - bnav / bnav.cummax()).max())
    return {
        "ret": float(nav.iloc[-1] - 1.0),
        "bench_ret": float(bnav.iloc[-1] - 1.0),
        "mdd": mdd,
        "bench_mdd": bmdd,
        "peak_margin_tot": float(sub["margin_pct_total"].max()),
    }


def extract_run_record(run_id: int, study: int) -> dict[str, Any]:
    payload = fetch_show(run_id, study)
    log_text = fetch_logs(run_id, study)
    tel = parse_logs(log_text)
    s = payload["summary"]
    m = s["metrics"]
    ha = s.get("holdings_attribution") or {}
    idx = ha.get("index_exposures") or {}
    e300 = idx.get("000300.SH") or {}
    e852 = idx.get("000852.SH") or {}
    df = curve_df(payload)

    ann_vol = float(m.get("volatility", 0.0))
    if ann_vol <= 0.0 and len(df) > 1:
        ann_vol = float(df["port_ret"].std(ddof=1) * math.sqrt(TRADING_DAYS_PER_YEAR))

    stress: dict[str, dict[str, float]] = {}
    for label, start, end in STRESS_WINDOWS:
        sub = df[(df["trade_date"] >= start) & (df["trade_date"] <= end)]
        stress[label] = window_metrics(sub)

    yearly_map = {int(y["year"]): y for y in m.get("yearly", [])}
    yearly_rows: list[dict[str, Any]] = []
    for year, grp in df.groupby("year", sort=True):
        ym = yearly_map.get(int(year), {})
        wm = window_metrics(grp)
        yearly_rows.append(
            {
                "year": int(year),
                "days": len(grp),
                "ret": float(ym.get("total_return", wm["ret"])),
                "bench_ret": float(ym.get("benchmark_total_return", wm["bench_ret"])),
                "mdd": float(ym.get("max_drawdown", wm["mdd"])),
                "sharpe": ym.get("sharpe"),
                "turnover": ym.get("turnover"),
            }
        )

    rej = m.get("reject_stats") or {}
    subp = s.get("config", {}).get("subportfolios") or []
    return {
        "id": s["id"],
        "name": s["name"],
        "strategy": s["strategy_name"],
        "version": s["strategy_version"],
        "initial_cash": float(s["initial_cash"]),
        "final_equity": float(s["final_equity"]),
        "subportfolios": subp,
        "cagr": float(m["cagr"]),
        "total_return": float(m["total_return"]),
        "max_dd": float(m["max_drawdown"]),
        "mdd_peak": m.get("max_drawdown_peak_date"),
        "mdd_trough": m.get("max_drawdown_trough_date"),
        "mdd_recovery": m.get("max_drawdown_recovery_date"),
        "sharpe": float(m["sharpe"]),
        "sortino": float(m.get("sortino", 0.0)),
        "calmar": float(m["calmar"]),
        "volatility": ann_vol,
        "turnover": float(m["turnover"]),
        "cost_ratio": float(m.get("cost_ratio", 0.0)),
        "total_commission": float(m.get("total_commission", 0.0)),
        "total_stamp_duty": float(m.get("total_stamp_duty", 0.0)),
        "total_transfer_fee": float(m.get("total_transfer_fee", 0.0)),
        "total_dividend_tax": float(m.get("total_dividend_tax", 0.0)),
        "total_slippage_cost": float(m.get("total_slippage_cost", 0.0)),
        "capacity_wan": float(m.get("capacity_wan") or ha.get("capacity_wan") or 0.0),
        "bench_cagr": float(m.get("benchmark_annualized_return", 0.0)),
        "excess_cagr": float(m.get("annualized_excess_return", 0.0)),
        "excess_h00300_mid": float(m.get("annualized_excess_return", 0.0)) - CSI300_DIV_YIELD_MID,
        "beta_300": e300.get("beta"),
        "corr_300": e300.get("correlation"),
        "beta_852": e852.get("beta"),
        "corr_852": e852.get("correlation"),
        "peak_margin_tot_pct": float(df["margin_pct_total"].max() * 100.0),
        "rejected": int(rej.get("total_rejected", 0)),
        "partial_fills": int(rej.get("partial_fill_count", 0)),
        "liquidations": int(s.get("liquidation_count", 0)),
        "telemetry": tel.__dict__,
        "yearly": yearly_rows,
        "stress": stress,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Analyze M4 absolute-return frontier.")
    parser.add_argument("--study", type=int, default=22)
    parser.add_argument("--run-ids", type=int, nargs="+", required=True)
    parser.add_argument("--out-json", type=Path, default=None)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    records = [extract_run_record(rid, args.study) for rid in args.run_ids]
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    for r in records:
        tel = r["telemetry"]
        st = f"{tel['stock_ann_to']:.1f}x" if tel["stock_ann_to"] is not None else f"{r['turnover']:.1f}x"
        ft = f"{tel['fut_ann_to']:.1f}x" if tel["fut_ann_to"] is not None else "—"
        pm = (
            f"{tel['peak_margin_util_pct']:.1f}% ({r['peak_margin_tot_pct']:.1f}% tot)"
            if tel["peak_margin_util_pct"] is not None
            else "—"
        )
        print(
            f"BT#{r['id']} {r['name']}: CAGR={r['cagr']*100:.2f}%, MDD={r['max_dd']*100:.2f}% "
            f"({r['mdd_peak']}..{r['mdd_trough']}), Sharpe={r['sharpe']:.2f}, Calmar={r['calmar']:.2f}, "
            f"Vol={r['volatility']*100:.2f}%, StockTO={st}, FutTO={ft}, Cap={r['capacity_wan']:.0f}w, "
            f"PeakMargin={pm}, b300={r['beta_300']:.2f}/{r['corr_300']:.2f}, "
            f"b852={r['beta_852']:.2f}/{r['corr_852']:.2f}, Rej={r['rejected']}, Liq={r['liquidations']}"
        )


if __name__ == "__main__":
    main()
