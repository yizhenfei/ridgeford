"""Read-only frozen signal package scorecard generator for Ridgeford v2-M1+.

Queries `qsuite combine show` and `qsuite factor show` for a list of combine run IDs
on a target study (explicit `--study`), and produces a standardized in-sample signal
health scorecard including:
- factor_set_id, combine_run_id, composite_factor_id, model_type, folds, embargo_days
- RankIC (1d/5d/10d/20d), RankICIR (1d/5d), Top5 IR 5d, Gross & Net Top5 Ann Excess 5d
  (deducting round-trip cost bps at 242/5 rebalances/year), IR, Fitness, margin_bps
- Daily two_sided_turnover, 5d top5 one-sided turnover, rank_autocorr_1d
- Composite style exposure (corr_vol, corr_size, corr_liq), coverage, tie_ratio
- Projected residual corr_vol under PR #250 post_neutralize (lambda_v = 0.50, 0.75)

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
        python scripts/audit_combine_signals.py --study 24 --combine-ids 2788 2789 2790 2791
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path
from typing import Any


def qsuite_json(args: list[str], retries: int = 3) -> Any:
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            out = subprocess.check_output(["qsuite", *args, "--json"], text=True)
            return json.loads(out)
        except (subprocess.CalledProcessError, json.JSONDecodeError) as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(0.5 * (2**attempt))
    assert last_err is not None
    raise last_err


def infer_model_type(cfg: dict[str, Any], factor_kind: str | None) -> str:
    if factor_kind == "linear":
        lin = cfg.get("linear") or {}
        method = lin.get("method")
        if method and method != "regularized":
            return str(method)
        loss = str(lin.get("loss") or "squared")
        l1_ratio = float(lin.get("l1_ratio") or 0.0)
        alpha = float(lin.get("alpha") or 1.0)
        if loss == "huber":
            base = "huber"
        elif l1_ratio > 0.0:
            base = "elastic_net"
        else:
            base = "ridge"
        alpha_str = f"{int(alpha)}" if alpha.is_integer() else f"{alpha:g}"
        return f"{base}(a={alpha_str})"
    return str(factor_kind or "unknown")


def fetch_combine_record(study: int, combine_id: int, round_trip_cost_bps: float) -> dict[str, Any]:
    comb = qsuite_json(["combine", "show", str(combine_id), "--study", str(study)])
    fid = int(comb["result_factor_id"])
    fdet = qsuite_json(["factor", "show", str(fid), "--study", str(study)])
    ev = fdet.get("eval") or {}
    cfg = comb.get("combine_config") or {}
    pn = cfg.get("post_neutralize") or {}
    model_type = infer_model_type(cfg, (fdet.get("factor") or {}).get("kind"))

    ann_ex5_reported = float(ev.get("top5_ann_excess_5d") or 0.0)
    to5 = float(ev.get("top5_one_sided_turnover_5d") or 0.0)
    eval_fee_bps = float(ev.get("fee_bps") or 0.0)
    # PR #255: when eval.fee_bps > 0 (one-sided), reported top5_ann_excess_5d is already net of
    # 2 * eval_fee_bps round-trip cost. Reconstruct exact gross and apples-to-apples net metrics
    # without double-deducting transaction costs.
    embedded_rt_bps = 2.0 * eval_fee_bps
    ann_rebal = 242.0 / 5.0
    gross_top5_excess_5d_ann = ann_ex5_reported + ann_rebal * to5 * (embedded_rt_bps / 10_000.0)
    net_top5_excess_5d_ann = ann_ex5_reported - ann_rebal * to5 * (
        (round_trip_cost_bps - embedded_rt_bps) / 10_000.0
    )
    net_top5_excess_5d_ann_30bps = ann_ex5_reported - ann_rebal * to5 * (
        (30.0 - embedded_rt_bps) / 10_000.0
    )
    corr_vol = float(ev.get("corr_vol") or 0.0)
    evals_list = fdet.get("evals") or []
    detail = ev.get("detail") or (evals_list[0].get("detail") if evals_list else None) or {}
    yearly = detail.get("yearly_breakdown") or []
    yearly_summary = {
        int(y["year"]): {
            "ann_excess_return": y.get("ann_excess_return"),
            "ann_raw_return": y.get("ann_raw_return"),
            "ir": y.get("ir"),
            "max_drawdown": y.get("max_drawdown"),
            "two_sided_turnover": y.get("two_sided_turnover"),
            "margin_bps": y.get("margin_bps"),
        }
        for y in yearly
        if y.get("year") is not None
    }

    return {
        "study_id": study,
        "factor_set_id": int(comb["factor_set_id"]),
        "factor_set_name": str(comb.get("factor_set_name") or ""),
        "combine_run_id": combine_id,
        "composite_factor_id": fid,
        "composite_factor_name": str(comb.get("result_factor_name") or ""),
        "model_type": str(model_type or "unknown"),
        "segment_seq": int(comb.get("segment_seq") or 0),
        "done_folds": int(comb.get("done_folds") or 0),
        "total_folds": int(comb.get("total_folds") or 0),
        "embargo_days": cfg.get("embargo_days"),
        "post_neutralize": pn if pn else None,
        "post_neutralize_strength": float(pn["strength"]) if pn.get("strength") is not None else 0.0,
        "start_date": ev.get("start_date"),
        "end_date": ev.get("end_date"),
        "neutralize": ev.get("neutralize"),
        "benchmark": ev.get("benchmark"),
        "eval_fee_bps": eval_fee_bps,
        "embedded_rt_bps": embedded_rt_bps,
        "trading_days": ev.get("trading_days"),
        "rank_ic_1d": ev.get("rank_ic_1d"),
        "rank_ic_5d": ev.get("rank_ic_5d"),
        "rank_ic_10d": ev.get("rank_ic_10d"),
        "rank_ic_20d": ev.get("rank_ic_20d"),
        "rank_ic_ir_1d": ev.get("rank_ic_ir_1d"),
        "rank_ic_ir_5d": ev.get("rank_ic_ir_5d"),
        "top5_ir_5d": ev.get("top5_ir_5d"),
        "top5_ann_excess_5d_reported": ann_ex5_reported,
        "top5_ann_excess_5d": gross_top5_excess_5d_ann,
        "top5_one_sided_turnover_5d": to5,
        "top10_one_sided_turnover_5d": ev.get("top10_one_sided_turnover_5d"),
        "net_top5_excess_5d_ann": net_top5_excess_5d_ann,
        "net_top5_excess_5d_ann_30bps": net_top5_excess_5d_ann_30bps,
        "round_trip_cost_bps": round_trip_cost_bps,
        "top10_ann_excess": ev.get("top10_ann_excess"),
        "top10_ir": ev.get("top10_ir"),
        "guardrail_vol_pass": abs(corr_vol) <= 0.25,
        "guardrail_size_pass": (ev.get("corr_size") is not None and float(ev["corr_size"]) >= 0.32),
        "guardrail_to10_5d_pass": (
            ev.get("top10_one_sided_turnover_5d") is not None
            and float(ev["top10_one_sided_turnover_5d"]) <= 0.18
        ),
        "ir": ev.get("ir"),
        "fitness": ev.get("fitness"),
        "margin_bps": ev.get("margin_bps"),
        "monotonicity": ev.get("monotonicity"),
        "one_sided_turnover": ev.get("one_sided_turnover"),
        "two_sided_turnover": ev.get("two_sided_turnover"),
        "rank_autocorr_1d": ev.get("rank_autocorr_1d"),
        "corr_vol": corr_vol,
        "corr_vol_gap_to_025": max(0.0, abs(corr_vol) - 0.25),
        "projected_corr_vol_lam050": corr_vol * 0.50,
        "projected_corr_vol_lam075": corr_vol * 0.25,
        "corr_size": ev.get("corr_size"),
        "corr_liq": ev.get("corr_liq"),
        "coverage": ev.get("coverage"),
        "tie_ratio": ev.get("tie_ratio"),
        "yearly_breakdown": yearly_summary,
    }


def render_markdown(rows: list[dict[str, Any]]) -> str:
    lines = [
        "# 样本内冻结信号包体检对比单（自动生成）",
        "",
        "| FactorSet | Combine ID | 合成因子 (`ID`) | 模型 (`折/embargo`) | `eval.fee_bps` | RankIC (1d/5d/10d/20d) | RankICIR 5d | Top5 IR 5d | Gross Top5 5d | Net Top5 5d (35bps RT) | Net Top5 5d (30bps RT) | IR | Fitness | margin_bps | 2sTO | corr_vol | lam0.50 corr_vol | corr_size | corr_liq | coverage | tie_ratio |",
        "|---|---:|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        emb = r["embargo_days"] if r["embargo_days"] is not None else "0"
        ric_str = (
            f"{r['rank_ic_1d']:.4f}/{r['rank_ic_5d']:.4f}/"
            f"{r['rank_ic_10d']:.4f}/{r['rank_ic_20d']:.4f}"
        )
        fee_bps_str = f"{float(r.get('eval_fee_bps') or 0.0):.1f}"
        lines.append(
            f"| `FS#{r['factor_set_id']}` `{r['factor_set_name']}` | {r['combine_run_id']} | "
            f"`{r['composite_factor_name']}` (`{r['composite_factor_id']}`) | "
            f"`{r['model_type']}` (`{r['done_folds']}/{emb}`) | {fee_bps_str} | "
            f"{ric_str} | {r['rank_ic_ir_5d']:.3f} | {r['top5_ir_5d']:.3f} | "
            f"{r['top5_ann_excess_5d']:+.2%} | {r['net_top5_excess_5d_ann']:+.2%} | "
            f"{r['net_top5_excess_5d_ann_30bps']:+.2%} | "
            f"{r['ir']:.3f} | {r['fitness']:.3f} | {r['margin_bps']:.2f} | "
            f"{r['two_sided_turnover']:.4f} | {r['corr_vol']:+.4f} | "
            f"{r['projected_corr_vol_lam050']:+.4f} | "
            f"{r['corr_size']:+.4f} | {r['corr_liq']:+.4f} | "
            f"{r['coverage']:.4f} | {r['tie_ratio']:.5f} |"
        )
    lines.append("")
    if any(r.get("post_neutralize") for r in rows):
        lines.append("## PR #250 `post_neutralize` 实测配置与 `corr_vol` / 风格中性化核验")
        lines.append("")
        lines.append(
            "| 合成因子 (`ID`) | `post_neutralize` | `eval.fee_bps` | `corr_vol` | `corr_size` | `corr_liq` | `top10_1sTO_5d` | 三硬门禁 (`|vol|<=0.25 & size>=0.32 & to10<=0.18`) | `Top10 Excess (IR)` | `monotonicity` | `coverage` | `tie_ratio` |"
        )
        lines.append("|---|---|---:|---:|---:|---:|---:|---|---|---:|---:|---:|")
        for r in rows:
            pn = r.get("post_neutralize")
            pn_str = (
                f"`{pn.get('style')}/{pn.get('controls')}/lb={pn.get('lookback_days')}/s={pn.get('strength'):.2f}`"
                if pn
                else "`none (0.00)`"
            )
            t10_ex = r.get("top10_ann_excess")
            t10_ir = r.get("top10_ir")
            t10_str = f"{t10_ex:+.2%} ({t10_ir:.2f})" if (t10_ex is not None and t10_ir is not None) else "—"
            fee_str = f"{r['eval_fee_bps']:.1f}" if r.get("eval_fee_bps") is not None else "—"
            mono_str = f"{r['monotonicity']:.3f}" if r.get("monotonicity") is not None else "—"
            to10 = r.get("top10_one_sided_turnover_5d")
            to10_str = f"{to10:.4f}" if to10 is not None else "—"
            fails = []
            if not r.get("guardrail_vol_pass"):
                fails.append("vol")
            if not r.get("guardrail_size_pass"):
                fails.append("size")
            if not r.get("guardrail_to10_5d_pass"):
                fails.append("to10")
            guard_str = "PASS (合规主轨)" if not fails else f"FAIL({'+'.join(fails)})"
            lines.append(
                f"| `{r['composite_factor_name']}` (`{r['composite_factor_id']}`) | {pn_str} | {fee_str} | "
                f"{r['corr_vol']:+.4f} | {r['corr_size']:+.4f} | {r['corr_liq']:+.4f} | "
                f"{to10_str} | {guard_str} | {t10_str} | {mono_str} | {r['coverage']:.4f} | {r['tie_ratio']:.5f} |"
            )
        lines.append("")
    lines.append("## `corr_vol` 差距诊断与 PR #250 `post_neutralize` 线性基线预估")
    lines.append("")
    lines.append("| 合成因子 (`ID`) | 当前 `corr_vol` | 距 `|corr_vol|<=0.25` 差距 | 预估 `lambda_v=0.50` | 预估 `lambda_v=0.75` |")
    lines.append("|---|---:|---:|---:|---:|")
    for r in rows:
        lines.append(
            f"| `{r['composite_factor_name']}` (`{r['composite_factor_id']}`) | "
            f"{r['corr_vol']:+.4f} | {r['corr_vol_gap_to_025']:.4f} | "
            f"{r['projected_corr_vol_lam050']:+.4f} | {r['projected_corr_vol_lam075']:+.4f} |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit frozen composite signals (read-only).")
    parser.add_argument("--study", type=int, required=True)
    parser.add_argument("--combine-ids", type=int, nargs="+", required=True)
    parser.add_argument("--round-trip-cost-bps", type=float, default=35.0)
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--md-out", type=Path, default=None)
    args = parser.parse_args()

    rows = [
        fetch_combine_record(args.study, cid, args.round_trip_cost_bps)
        for cid in args.combine_ids
    ]
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
    md = render_markdown(rows)
    if args.md_out is not None:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(md, encoding="utf-8")
    else:
        print(md)


if __name__ == "__main__":
    main()
