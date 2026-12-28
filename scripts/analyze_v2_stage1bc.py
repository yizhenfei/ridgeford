"""Read-only backtest attribution, telemetry parser, and v2.2 gate checker for Study 24 Stage 1B-1C.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
        python scripts/analyze_v2_stage1bc.py --study 24 --run-ids <id1> <id2> ...
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import pandas as pd

TRADING_DAYS_PER_YEAR = 252.0

# Five canonical stress windows required by Stage 1B-1C + focused sub-windows for attribution
STRESS_WINDOWS: list[tuple[str, str, str]] = [
    ("2019.04-08", "2019-04-01", "2019-08-31"),
    ("2020.09-2021.02", "2020-09-01", "2021-02-28"),
    ("2022.01-04", "2022-01-04", "2022-04-30"),
    ("2022_full", "2022-01-04", "2022-12-30"),
    ("2023.11-2024.02", "2023-11-01", "2024-02-29"),
    ("2024.01-02", "2024-01-02", "2024-02-29"),
    ("2024.09-12", "2024-09-02", "2024-12-31"),
]


@dataclass(frozen=True)
class V2Telemetry:
    # v2_pre_buckets / v2_buckets
    bucket_days: int | None = None
    w_300_pct: float | None = None
    w_500_pct: float | None = None
    w_other_pct: float | None = None
    # v2_pre_hedge / v2_hedge
    hedge_mode: str | None = None
    roll_policy: str | None = None
    hedge_days: int | None = None
    mean_if_pct: float | None = None
    mean_ic_pct: float | None = None
    if_share_of_short_pct: float | None = None
    if_days_pct: float | None = None
    if_flips: int | None = None
    mean_b_if: float | None = None
    mean_b_ic: float | None = None
    mean_net_exp_pct: float | None = None
    mean_mu_pct: float | None = None
    peak_mu_pct: float | None = None
    dd_act: int | None = None
    dd_days: int | None = None
    xfer_fut: int | None = None
    xfer_stk: int | None = None
    # v2_pre_rolls / v2_rolls
    if_rolls: int | None = None
    if_d0: int | None = None
    if_mean_td: float | None = None
    if_vol_share_pct: float | None = None
    ic_rolls: int | None = None
    ic_d0: int | None = None
    ic_mean_td: float | None = None
    ic_vol_share_pct: float | None = None
    non_dom_fallbacks: int | None = None
    # v2_pre_pnl_exact / v2_pnl_exact
    stock_net_wan: float | None = None
    fut_net_wan: float | None = None
    exact_spot_if_wan: float | None = None
    exact_spot_ic_wan: float | None = None
    exact_spot_tot_wan: float | None = None
    exact_basis_drag_wan: float | None = None
    ann_drag_on_eq_pct: float | None = None
    fut_comm_wan: float | None = None
    stock_ann_to: float | None = None
    fut_ann_to: float | None = None


def v2_telemetry_prefix_pattern(tag: str) -> re.Pattern[str]:
    """Compile a dual-prefix regex matching both `v2_pre_<tag>:` and `v2_<tag>:`."""
    return re.compile(rf"\bv2(?:_pre)?_{re.escape(tag)}:")


V2_TELEMETRY_LINE_PATTERNS: dict[str, re.Pattern[str]] = {
    "buckets": v2_telemetry_prefix_pattern("buckets"),
    "hedge": v2_telemetry_prefix_pattern("hedge"),
    "rolls": v2_telemetry_prefix_pattern("rolls"),
    "pnl_exact": v2_telemetry_prefix_pattern("pnl_exact"),
}


def _f(pattern: str, text: str) -> float | None:
    m = re.search(pattern, text)
    return float(m.group(1)) if m else None


def _i(pattern: str, text: str) -> int | None:
    m = re.search(pattern, text)
    return int(m.group(1)) if m else None


def _s(pattern: str, text: str) -> str | None:
    m = re.search(pattern, text)
    return m.group(1) if m else None


def parse_v2_logs(log_text: str) -> V2Telemetry:
    matched: dict[str, str] = {tag: "" for tag in V2_TELEMETRY_LINE_PATTERNS}
    for line in log_text.splitlines():
        for tag, pattern in V2_TELEMETRY_LINE_PATTERNS.items():
            if pattern.search(line):
                matched[tag] = line
                break
    b_line = matched["buckets"]
    h_line = matched["hedge"]
    r_line = matched["rolls"]
    p_line = matched["pnl_exact"]

    return V2Telemetry(
        bucket_days=_i(r"days=(\d+)", b_line),
        w_300_pct=_f(r"w_300=([+-]?\d+(?:\.\d+)?)%", b_line),
        w_500_pct=_f(r"w_500=([+-]?\d+(?:\.\d+)?)%", b_line),
        w_other_pct=_f(r"w_other=([+-]?\d+(?:\.\d+)?)%", b_line),
        hedge_mode=_s(r"mode=([A-Z0-9_]+)", h_line),
        roll_policy=_s(r"roll=([A-Z0-9_]+)", h_line),
        hedge_days=_i(r"days=(\d+)", h_line),
        mean_if_pct=_f(r"mean_if=([+-]?\d+(?:\.\d+)?)%", h_line),
        mean_ic_pct=_f(r"mean_ic=([+-]?\d+(?:\.\d+)?)%", h_line),
        if_share_of_short_pct=_f(r"if_share_of_short=([+-]?\d+(?:\.\d+)?)%", h_line),
        if_days_pct=_f(r"if_days=([+-]?\d+(?:\.\d+)?)%", h_line),
        if_flips=_i(r"if_flips=(\d+)", h_line),
        mean_b_if=_f(r"mean_b_if=([+-]?\d+(?:\.\d+)?)", h_line),
        mean_b_ic=_f(r"mean_b_ic=([+-]?\d+(?:\.\d+)?)", h_line),
        mean_net_exp_pct=_f(r"mean_net_exp=([+-]?\d+(?:\.\d+)?)%", h_line),
        mean_mu_pct=_f(r"mean_mu=([+-]?\d+(?:\.\d+)?)%", h_line),
        peak_mu_pct=_f(r"peak_mu=([+-]?\d+(?:\.\d+)?)%", h_line),
        dd_act=_i(r"dd_act=(\d+)", h_line),
        dd_days=_i(r"dd_days=(\d+)", h_line),
        xfer_fut=_i(r"xfer_fut=(\d+)", h_line),
        xfer_stk=_i(r"xfer_stk=(\d+)", h_line),
        if_rolls=_i(r"if_rolls=(\d+)", r_line),
        if_d0=_i(r"if_d0=(\d+)", r_line),
        if_mean_td=_f(r"if_mean_td=([+-]?\d+(?:\.\d+)?)", r_line),
        if_vol_share_pct=_f(r"if_vol_share=([+-]?\d+(?:\.\d+)?)%", r_line),
        ic_rolls=_i(r"ic_rolls=(\d+)", r_line),
        ic_d0=_i(r"ic_d0=(\d+)", r_line),
        ic_mean_td=_f(r"ic_mean_td=([+-]?\d+(?:\.\d+)?)", r_line),
        ic_vol_share_pct=_f(r"ic_vol_share=([+-]?\d+(?:\.\d+)?)%", r_line),
        non_dom_fallbacks=_i(r"non_dom_fallbacks=(\d+)", r_line),
        stock_net_wan=_f(r"stock_net_wan=([+-]?\d+(?:\.\d+)?)", p_line),
        fut_net_wan=_f(r"fut_net_wan=([+-]?\d+(?:\.\d+)?)", p_line),
        exact_spot_if_wan=_f(r"exact_spot_if_wan=([+-]?\d+(?:\.\d+)?)", p_line),
        exact_spot_ic_wan=_f(r"exact_spot_ic_wan=([+-]?\d+(?:\.\d+)?)", p_line),
        exact_spot_tot_wan=_f(r"exact_spot_tot_wan=([+-]?\d+(?:\.\d+)?)", p_line),
        exact_basis_drag_wan=_f(r"exact_basis_drag_wan=([+-]?\d+(?:\.\d+)?)", p_line),
        ann_drag_on_eq_pct=_f(r"ann_drag_on_eq_pct=([+-]?\d+(?:\.\d+)?)%", p_line),
        fut_comm_wan=_f(r"fut_comm_wan=([+-]?\d+(?:\.\d+)?)", p_line),
        stock_ann_to=_f(r"stock_ann_to=([+-]?\d+(?:\.\d+)?)x", p_line),
        fut_ann_to=_f(r"fut_ann_to=([+-]?\d+(?:\.\d+)?)x", p_line),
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
            "65536",
            "--json",
        ],
        text=True,
    )
    return str(json.loads(out).get("content", ""))


def build_curve_df(payload: dict[str, Any]) -> pd.DataFrame:
    df = pd.DataFrame(payload["equity_curve"])
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    # Strict OOS firewall guard inside analysis script
    if not df.empty and df["trade_date"].max() >= pd.Timestamp("2025-01-01"):
        raise ValueError("OOS firewall violation: equity_curve contains dates >= 2025-01-01")
    df["year"] = df["trade_date"].dt.year
    df["equity"] = df["total_equity"].astype(float)
    df["bench_nav"] = df["benchmark_nav"].astype(float)
    df["port_ret"] = df["daily_return"].astype(float)
    df["bench_ret"] = df["bench_nav"].pct_change().fillna(df["bench_nav"] - 1.0)
    df["margin_used"] = df["margin_used"].astype(float)
    df["margin_pct_total"] = df["margin_used"] / df["equity"].clip(lower=1.0)
    return df


def compute_mdd_detail(df: pd.DataFrame) -> dict[str, Any]:
    if df.empty:
        return {
            "mdd": 0.0,
            "peak_date": None,
            "trough_date": None,
            "recovery_date": None,
            "recovery_tdays": None,
            "recovery_cdays": None,
        }
    eq = df["equity"].to_numpy()
    dates = df["trade_date"].to_list()
    peak_val = eq[0]
    peak_idx = 0
    best_dd = 0.0
    best_peak_idx = 0
    best_trough_idx = 0
    for i, val in enumerate(eq):
        if val > peak_val:
            peak_val = val
            peak_idx = i
        dd = 1.0 - val / peak_val if peak_val > 0 else 0.0
        if dd > best_dd:
            best_dd = dd
            best_peak_idx = peak_idx
            best_trough_idx = i
    peak_target = eq[best_peak_idx]
    rec_idx: int | None = None
    for i in range(best_trough_idx + 1, len(eq)):
        if eq[i] >= peak_target:
            rec_idx = i
            break
    peak_dt = dates[best_peak_idx]
    trough_dt = dates[best_trough_idx]
    rec_dt = dates[rec_idx] if rec_idx is not None else None
    return {
        "mdd": float(best_dd),
        "peak_date": peak_dt.strftime("%Y-%m-%d"),
        "trough_date": trough_dt.strftime("%Y-%m-%d"),
        "recovery_date": rec_dt.strftime("%Y-%m-%d") if rec_dt is not None else None,
        "recovery_tdays": (rec_idx - best_trough_idx) if rec_idx is not None else None,
        "recovery_cdays": int((rec_dt - trough_dt).days) if rec_dt is not None else None,
        "peak_to_rec_tdays": (rec_idx - best_peak_idx) if rec_idx is not None else None,
    }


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
    tel = parse_v2_logs(log_text)
    s = payload["summary"]
    m = s["metrics"]
    ha = s.get("holdings_attribution") or {}
    idx = ha.get("index_exposures") or {}
    e300 = idx.get("000300.SH") or {}
    e852 = idx.get("000852.SH") or {}
    df = build_curve_df(payload)
    mdd_detail = compute_mdd_detail(df)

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
    cfg = s.get("config") or {}
    cap_weights = ha.get("cap_weights") or []
    return {
        "id": s["id"],
        "name": s["name"],
        "strategy": s["strategy_name"],
        "version": s["strategy_version"],
        "build_id": s.get("build_id"),
        "initial_cash": float(s["initial_cash"]),
        "final_equity": float(s["final_equity"]),
        "subportfolios": cfg.get("subportfolios") or [],
        "future_slippage_ticks": cfg.get("future_slippage_ticks"),
        "slippage_bps": cfg.get("slippage_bps"),
        "params": s.get("params") or {},
        "factors": s.get("factors") or {},
        "cagr": float(m["cagr"]),
        "total_return": float(m["total_return"]),
        "max_dd": float(m["max_drawdown"]),
        "mdd_detail": mdd_detail,
        "ann_vol": ann_vol,
        "sharpe": float(m["sharpe"]),
        "sortino": float(m.get("sortino", 0.0)),
        "calmar": float(m["calmar"]),
        "turnover": float(m["turnover"]),
        "cost_ratio": float(m.get("cost_ratio", 0.0)),
        "total_commission": float(m.get("total_commission", 0.0)),
        "total_stamp_duty": float(m.get("total_stamp_duty", 0.0)),
        "total_transfer_fee": float(m.get("total_transfer_fee", 0.0)),
        "total_dividend_tax": float(m.get("total_dividend_tax", 0.0)),
        "total_slippage_cost": float(m.get("total_slippage_cost", 0.0)),
        "capacity_wan": float(m.get("capacity_wan") or ha.get("capacity_wan") or 0.0),
        "cap_weights": [float(x) for x in cap_weights],
        "mean_circ_cap_yi": float(ha["mean_circ_cap_yi"]) if ha.get("mean_circ_cap_yi") else None,
        "median_circ_cap_yi": float(ha["median_circ_cap_yi"]) if ha.get("median_circ_cap_yi") else None,
        "mean_sector_count": ha.get("mean_sector_count"),
        "mean_top3_sector_weight": ha.get("mean_top3_sector_weight"),
        "peak_sector_weight": ha.get("peak_sector_weight"),
        "beta_300": e300.get("beta"),
        "corr_300": e300.get("correlation"),
        "beta_852": e852.get("beta"),
        "corr_852": e852.get("correlation"),
        "peak_margin_tot_pct": float(df["margin_pct_total"].max() * 100.0),
        "rejected": int(rej.get("total_rejected", 0)),
        "partial_fills": int(rej.get("partial_fill_count", 0)),
        "liquidations": int(s.get("liquidation_count", 0)),
        "pos_years": sum(1 for y in yearly_rows if y["ret"] > 0),
        "total_years": len(yearly_rows),
        "max_year_mdd": max((y["mdd"] for y in yearly_rows), default=0.0),
        "telemetry": asdict(tel),
        "yearly": yearly_rows,
        "stress": stress,
    }


def fmt_record_line(r: dict[str, Any]) -> str:
    t = r["telemetry"]
    md = r["mdd_detail"]
    rec_str = f"{md['recovery_tdays']}td" if md["recovery_tdays"] is not None else "unrec"
    st = f"{t['stock_ann_to']:.2f}x" if t["stock_ann_to"] is not None else f"{r['turnover']:.2f}x"
    ft = f"{t['fut_ann_to']:.2f}x" if t["fut_ann_to"] is not None else "—"
    bkt = (
        f"[{t['w_300_pct']:.1f},{t['w_500_pct']:.1f},{t['w_other_pct']:.1f}]"
        if t["w_300_pct"] is not None
        else "—"
    )
    cw = "[" + ",".join(f"{x*100:.1f}" for x in r["cap_weights"]) + "]" if r["cap_weights"] else "—"
    if_sh = f"{t['if_share_of_short_pct']:.1f}%" if t["if_share_of_short_pct"] is not None else "—"
    drag = (
        f"{t['exact_basis_drag_wan']:+.1f}w({t['ann_drag_on_eq_pct']:+.2f}%/y)"
        if t["exact_basis_drag_wan"] is not None
        else "—"
    )
    yrs = " ".join(f"{y['year']}:{y['ret']*100:+.1f}%/{y['mdd']*100:.1f}%" for y in r["yearly"])
    return (
        f"BT#{r['id']} {r['name']} | Cash={r['initial_cash']/1e6:.0f}M | "
        f"CAGR={r['cagr']*100:.2f}% MDD={r['max_dd']*100:.2f}%({md['peak_date']}..{md['trough_date']},rec={rec_str}) "
        f"Vol={r['ann_vol']*100:.2f}% Shp={r['sharpe']:.2f} Srt={r['sortino']:.2f} Cal={r['calmar']:.2f} | "
        f"TO={st}/{ft} Cap={r['capacity_wan']:.0f}w | CapW={cw} Bkt={bkt} | "
        f"IFsh={if_sh} IFdays={t['if_days_pct']} flips={t['if_flips']} Drag={drag} | "
        f"Rej={r['rejected']} Liq={r['liquidations']} | {yrs}"
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Analyze Study 24 Stage 1B-1C backtests.")
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--run-ids", type=int, nargs="+", required=True)
    parser.add_argument("--out-json", type=Path, default=None)
    parser.add_argument("--show-stress", action="store_true")
    parser.add_argument("--show-rolls", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    records = [extract_run_record(rid, args.study) for rid in args.run_ids]
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    for r in records:
        print(fmt_record_line(r))
        if args.show_stress:
            st_s = " | ".join(
                f"{k}: {v['ret']*100:+.2f}% (MDD {v['mdd']*100:.2f}%)"
                for k, v in r["stress"].items()
            )
            print(f"   STRESS: {st_s}")
        if args.show_rolls:
            t = r["telemetry"]
            print(
                f"   ROLLS: policy={t['roll_policy']} IF(n={t['if_rolls']}, d0={t['if_d0']}, "
                f"td={t['if_mean_td']}, vs={t['if_vol_share_pct']}%) "
                f"IC(n={t['ic_rolls']}, d0={t['ic_d0']}, td={t['ic_mean_td']}, vs={t['ic_vol_share_pct']}%) "
                f"fb={t['non_dom_fallbacks']} peak_mu={t['peak_mu_pct']}% dd_act={t['dd_act']} dd_days={t['dd_days']}"
            )


if __name__ == "__main__":
    main()
