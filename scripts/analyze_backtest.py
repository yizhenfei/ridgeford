"""Read-only backtest attribution & annual excess-return analysis for Ridgeford CSI300 Air v1.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
        python scripts/analyze_backtest.py --run-ids <id_50m> <id_100m> --study 22
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

TRADING_DAYS_PER_YEAR = 252.0
CSI300_DIV_YIELD_LOW = 0.020
CSI300_DIV_YIELD_MID = 0.025
CSI300_DIV_YIELD_HIGH = 0.030


@dataclass(frozen=True)
class PeriodStats:
    label: str
    trading_days: int
    port_ret: float
    bench_ret: float
    excess_arith: float
    excess_geom: float
    tracking_error: float
    ir_engine: float | None
    ir_active: float
    excess_max_dd: float
    sharpe: float | None
    max_dd: float
    turnover: float | None


def load_backtest_payload(run_id: int | None, json_path: Path | None, study: int) -> dict[str, Any]:
    if json_path is not None:
        return json.loads(json_path.read_text(encoding="utf-8"))
    if run_id is None:
        raise ValueError("Either run_id or json_path must be provided")
    out = subprocess.check_output(
        ["qsuite", "backtest", "show", str(run_id), "--study", str(study), "--json"],
        text=True,
    )
    return json.loads(out)


def build_curve_df(payload: dict[str, Any]) -> pd.DataFrame:
    rows = payload.get("equity_curve", [])
    if not rows:
        raise ValueError("Backtest payload has empty equity_curve")
    df = pd.DataFrame(rows)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df["year"] = df["trade_date"].dt.year
    df["equity"] = df["total_equity"].astype(float)
    df["bench_nav"] = df["benchmark_nav"].astype(float)
    df["port_ret"] = df["daily_return"].astype(float)
    df["bench_ret"] = df["bench_nav"].pct_change().fillna(df["bench_nav"] - 1.0)
    df["active_ret"] = df["port_ret"] - df["bench_ret"]
    df["turnover_amount"] = df["turnover_amount"].astype(float)
    return df


def compute_max_drawdown(nav: pd.Series) -> float:
    if nav.empty:
        return 0.0
    peak = nav.cummax()
    dd = 1.0 - nav / peak
    return float(dd.max())


def compute_period_stats(
    df: pd.DataFrame,
    label: str,
    engine_metrics: dict[str, Any] | None,
    annualize: bool,
) -> PeriodStats:
    n = len(df)
    port_nav = (1.0 + df["port_ret"]).cumprod()
    bench_nav = (1.0 + df["bench_ret"]).cumprod()
    rel_nav = port_nav / bench_nav

    total_p = float(port_nav.iloc[-1] - 1.0)
    total_b = float(bench_nav.iloc[-1] - 1.0)

    if annualize and n > 0:
        years = n / TRADING_DAYS_PER_YEAR
        p_metric = float((1.0 + total_p) ** (1.0 / years) - 1.0)
        b_metric = float((1.0 + total_b) ** (1.0 / years) - 1.0)
    else:
        p_metric = total_p
        b_metric = total_b

    if engine_metrics is not None:
        if annualize:
            p_metric = float(engine_metrics.get("cagr", p_metric))
            b_metric = float(engine_metrics.get("benchmark_annualized_return", b_metric))
            excess_arith = float(engine_metrics.get("annualized_excess_return", p_metric - b_metric))
        else:
            p_metric = float(engine_metrics.get("total_return", p_metric))
            b_metric = float(engine_metrics.get("benchmark_total_return", b_metric))
            excess_arith = float(engine_metrics.get("excess_return", p_metric - b_metric))
        ir_engine = engine_metrics.get("information_ratio")
        sharpe = engine_metrics.get("sharpe")
        max_dd = float(engine_metrics.get("max_drawdown", compute_max_drawdown(port_nav)))
        turnover = engine_metrics.get("turnover")
    else:
        excess_arith = p_metric - b_metric
        ir_engine = None
        sharpe = None
        max_dd = compute_max_drawdown(port_nav)
        turnover = None

    excess_geom = float((1.0 + p_metric) / (1.0 + b_metric) - 1.0) if (1.0 + b_metric) > 0 else 0.0
    te = float(df["active_ret"].std(ddof=1) * math.sqrt(TRADING_DAYS_PER_YEAR)) if n > 1 else 0.0
    mean_active_ann = float(df["active_ret"].mean() * TRADING_DAYS_PER_YEAR) if n > 0 else 0.0
    ir_active = mean_active_ann / te if te > 1e-12 else 0.0
    excess_mdd = compute_max_drawdown(rel_nav)

    return PeriodStats(
        label=label,
        trading_days=n,
        port_ret=p_metric,
        bench_ret=b_metric,
        excess_arith=excess_arith,
        excess_geom=excess_geom,
        tracking_error=te,
        ir_engine=float(ir_engine) if ir_engine is not None else None,
        ir_active=ir_active,
        excess_max_dd=excess_mdd,
        sharpe=float(sharpe) if sharpe is not None else None,
        max_dd=max_dd,
        turnover=float(turnover) if turnover is not None else None,
    )


def fmt_pct(val: float | None, signed: bool = False) -> str:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return "—"
    return f"{val:+.2%}" if signed else f"{val:.2%}"


def fmt_num(val: float | None, digits: int = 2, suffix: str = "") -> str:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return "—"
    return f"{val:.{digits}f}{suffix}"


def render_report(payloads: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    lines.append("# Baseline v0 回测归因分析输出（自动生成）")
    lines.append("")

    # Full-period summary table
    lines.append("## 1. 全区间核心指标对比（2019-01-02 ~ 2024-12-31，基准 `000300.SH`）")
    lines.append("")
    lines.append(
        "| 回测 | ID | 初始资金 | CAGR | 基准 000300.SH | 年化超额(算术/几何) | "
        "跟踪误差 | IR(引擎/日超额) | 超额最大回撤 | Sharpe | MaxDD | Calmar | 年化换手 | 容量(万) |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")

    analyzed: list[tuple[dict[str, Any], PeriodStats, list[PeriodStats]]] = []
    for payload in payloads:
        summary = payload["summary"]
        metrics = summary["metrics"]
        df = build_curve_df(payload)
        full_stats = compute_period_stats(df, "Full", metrics, annualize=True)

        yearly_map = {int(y["year"]): y for y in metrics.get("yearly", [])}
        yearly_stats: list[PeriodStats] = []
        for year, grp in df.groupby("year", sort=True):
            ym = yearly_map.get(int(year))
            yearly_stats.append(compute_period_stats(grp, str(year), ym, annualize=False))

        analyzed.append((payload, full_stats, yearly_stats))
        cash_wan = float(summary["initial_cash"]) / 10_000.0
        calmar = metrics.get("calmar")
        cap_wan = metrics.get("capacity_wan")
        lines.append(
            f"| `{summary['name']}` | {summary['id']} | {cash_wan:,.0f} 万 | "
            f"{fmt_pct(full_stats.port_ret)} | {fmt_pct(full_stats.bench_ret)} | "
            f"{fmt_pct(full_stats.excess_arith, True)} / {fmt_pct(full_stats.excess_geom, True)} | "
            f"{fmt_pct(full_stats.tracking_error)} | "
            f"{fmt_num(full_stats.ir_engine)} / {fmt_num(full_stats.ir_active)} | "
            f"{fmt_pct(full_stats.excess_max_dd)} | "
            f"{fmt_num(full_stats.sharpe)} | {fmt_pct(full_stats.max_dd)} | "
            f"{fmt_num(calmar)} | {fmt_num(full_stats.turnover, 1, 'x')} | "
            f"{fmt_num(cap_wan, 0)} |"
        )

    lines.append("")
    lines.append("## 2. 真实成本与引擎 `config` 核验")
    lines.append("")
    for payload, _, _ in analyzed:
        s = payload["summary"]
        cfg = s["config"]
        m = s["metrics"]
        lines.append(f"### `{s['name']}` (BT#{s['id']})")
        lines.append(
            f"- 成本配置：`commission_rate={cfg.get('commission_rate')}` (min `{cfg.get('min_commission')}`), "
            f"`stamp_duty={cfg.get('stamp_duty')}`, `transfer_fee_rate={cfg.get('transfer_fee_rate')}`, "
            f"`dividend_tax={cfg.get('dividend_tax')}`, `slippage_bps={cfg.get('slippage_bps')}`, "
            f"`slippage_ticks={cfg.get('slippage_ticks')}`, `max_volume_ratio={cfg.get('max_volume_ratio')}`, "
            f"`risk_free_rate={cfg.get('risk_free_rate')}`, `holdings_attribution={cfg.get('holdings_attribution')}`"
        )
        lines.append(
            f"- 费用汇总：佣金 `{float(m['total_commission']):,.0f}` 元｜印花税 `{float(m['total_stamp_duty']):,.0f}` 元｜"
            f"过户费 `{float(m['total_transfer_fee']):,.0f}` 元｜红利税 `{float(m['total_dividend_tax']):,.0f}` 元｜"
            f"滑点成本 `{float(m['total_slippage_cost']):,.0f}` 元｜总成本占初始资金比 `{fmt_pct(m.get('cost_ratio'))}`｜"
            f"总成交笔数 `{m.get('total_fills')}`｜拒单数 `{m.get('reject_stats', {}).get('total_rejected', 0)}`｜"
            f"部分成交 `{m.get('reject_stats', {}).get('partial_fill_count', 0)}`"
        )
        lines.append("")

    lines.append("## 3. 持仓、行业、市值与流动性容量归因")
    lines.append("")
    lines.append(
        "| 回测 | 有效容量(万) | 瓶颈标的/日期 | 均流通市值(亿) | 中位流通市值(亿) | "
        "市值分层 [小,中,大,超] | 20日均额(万) | P10均额(万) | 均行业数 | Top3行业占比 | 峰值单行业 | "
        "vs 000300 β/ρ | vs 000852 β/ρ |"
    )
    lines.append("|---|---:|---|---:|---:|---|---:|---:|---:|---:|---:|---|---|")
    for payload, _, _ in analyzed:
        s = payload["summary"]
        ha = s.get("holdings_attribution") or {}
        cw = ha.get("cap_weights") or []
        cw_str = "[" + ", ".join(f"{x:.2f}" for x in cw) + "]" if cw else "—"
        idx = ha.get("index_exposures") or {}
        e300 = idx.get("000300.SH") or {}
        e852 = idx.get("000852.SH") or {}
        lines.append(
            f"| `{s['name']}` | {fmt_num(float(ha['capacity_wan']) if ha.get('capacity_wan') else None, 0)} | "
            f"`{ha.get('capacity_limit_symbol', '—')}` ({ha.get('capacity_limit_date', '—')}) | "
            f"{fmt_num(float(ha['mean_circ_cap_yi']) if ha.get('mean_circ_cap_yi') else None, 1)} | "
            f"{fmt_num(float(ha['median_circ_cap_yi']) if ha.get('median_circ_cap_yi') else None, 1)} | "
            f"{cw_str} | "
            f"{fmt_num(float(ha['mean_amount_20d_wan']) if ha.get('mean_amount_20d_wan') else None, 0)} | "
            f"{fmt_num(float(ha['p10_amount_20d_wan']) if ha.get('p10_amount_20d_wan') else None, 0)} | "
            f"{fmt_num(ha.get('mean_sector_count'), 1)} | "
            f"{fmt_pct(ha.get('mean_top3_sector_weight'))} | "
            f"{fmt_pct(ha.get('peak_sector_weight'))} | "
            f"{fmt_num(e300.get('beta'))} / {fmt_num(e300.get('correlation'))} | "
            f"{fmt_num(e852.get('beta'))} / {fmt_num(e852.get('correlation'))} |"
        )
    lines.append("")

    lines.append("## 4. 分年度表现归因（2019–2024）")
    lines.append("")
    for payload, _, yearly in analyzed:
        s = payload["summary"]
        lines.append(f"### `{s['name']}` (BT#{s['id']})")
        lines.append("")
        lines.append(
            "| 年份 | 交易日 | 组合收益 | 基准 000300.SH | 超额(算术/几何) | 跟踪误差 | "
            "IR(引擎/日超额) | 超额最大回撤 | Sharpe | MaxDD | 年化换手 |"
        )
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for ys in yearly:
            lines.append(
                f"| {ys.label} | {ys.trading_days} | {fmt_pct(ys.port_ret, True)} | "
                f"{fmt_pct(ys.bench_ret, True)} | "
                f"{fmt_pct(ys.excess_arith, True)} / {fmt_pct(ys.excess_geom, True)} | "
                f"{fmt_pct(ys.tracking_error)} | "
                f"{fmt_num(ys.ir_engine)} / {fmt_num(ys.ir_active)} | "
                f"{fmt_pct(ys.excess_max_dd)} | {fmt_num(ys.sharpe)} | "
                f"{fmt_pct(ys.max_dd)} | {fmt_num(ys.turnover, 1, 'x')} |"
            )
        lines.append("")

    lines.append("## 5. `H00300.CSI` 全收益指数分红拖累对照附注")
    lines.append("")
    lines.append(
        "主基准 `000300.SH` 为价格指数（不含成分股现金分红再投资），而纯多头股票策略的实盘与回测净值已计入税后股息收入。"
        "2019–2024 年沪深 300 成分股年化股息率约 `2.0% ~ 3.0%`（中位数约 `2.5%/年`），"
        "折算为全收益口径 `H00300.CSI` 后的保守净超额估算如下："
    )
    lines.append("")
    lines.append("| 回测 | 相对 `000300.SH` 年化超额 | 扣 2.0% 股息（下沿） | 扣 2.5% 股息（中枢） | 扣 3.0% 股息（上沿） |")
    lines.append("|---|---:|---:|---:|---:|")
    for payload, full_stats, _ in analyzed:
        s = payload["summary"]
        ex = full_stats.excess_arith
        lines.append(
            f"| `{s['name']}` | {fmt_pct(ex, True)} | "
            f"{fmt_pct(ex - CSI300_DIV_YIELD_LOW, True)} | "
            f"{fmt_pct(ex - CSI300_DIV_YIELD_MID, True)} | "
            f"{fmt_pct(ex - CSI300_DIV_YIELD_HIGH, True)} |"
        )
    lines.append("")
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Analyze QSuite backtest runs (read-only).")
    parser.add_argument("--study", type=int, default=22, help="QSuite study ID (default: 22)")
    parser.add_argument("--run-ids", type=int, nargs="*", default=[], help="Backtest run IDs to fetch via qsuite CLI")
    parser.add_argument("--json-files", type=Path, nargs="*", default=[], help="Local backtest show JSON files")
    parser.add_argument("--out", type=Path, default=None, help="Optional output markdown file path")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    payloads: list[dict[str, Any]] = []
    for path in args.json_files:
        payloads.append(load_backtest_payload(None, path, args.study))
    for run_id in args.run_ids:
        payloads.append(load_backtest_payload(run_id, None, args.study))
    if not payloads:
        raise SystemExit("Provide at least one --run-ids or --json-files")

    report = render_report(payloads)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(report, encoding="utf-8")
    else:
        print(report)


if __name__ == "__main__":
    main()
