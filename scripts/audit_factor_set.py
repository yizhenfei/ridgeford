"""Read-only causal rolling factor-set audit script for Ridgeford CSI300 Air v1.

Audits:
1. Rolling slice counts, per-slice factor counts, replacements, and Jaccard stability.
2. Source distribution (llm / gp / manual check) & discovery watermark compliance (<= 2024-12-31).
3. Underlying field-family distribution (parsed from expr_toml + platform curation.field_groups),
   explicitly verifying zero references to the 5 empty security_ownership fields.
4. Turnover distribution and style exposure (corr_size, corr_liq, corr_vol).

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
        python scripts/audit_factor_set.py --study 22 --set-ids 67 68
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

EMPTY_OWNERSHIP_FIELDS = {
    "is_soe",
    "is_central_soe",
    "is_local_soe",
    "is_private",
    "own_change_days",
}

PRICE_VOL_FIELDS = {
    "open",
    "high",
    "low",
    "close",
    "vwap",
    "volume",
    "amount",
    "raw_close",
    "pre_close",
    "limit_up",
    "limit_down",
    "has_price_limit",
    "is_st",
    "list_days",
    "bench_close",
    "bench_amount",
    "bench_open",
    "turnover_rate",
    "turnover_rate_f",
}

INTRADAY_PREFIX = "id_"

FUNDAMENTAL_VALUATION_FIELDS = {
    "cap",
    "circ_cap",
    "free_cap",
    "pe",
    "pe_ttm",
    "pb",
    "ps",
    "ps_ttm",
    "dv_ratio",
    "dv_ttm",
    "fin_total_assets",
    "fin_total_liab",
    "fin_equity",
    "fin_cur_assets",
    "fin_cur_liab",
    "fin_money_cap",
    "fin_revenue_ttm",
    "fin_net_profit_ttm",
    "fin_profit_dedt_ttm",
    "fin_ocf_ttm",
    "fin_rd_exp_ttm",
    "fin_capex_ttm",
    "fin_revenue_sq",
    "fin_net_profit_sq",
    "fin_ocf_sq",
    "fin_revenue_yoy",
    "fin_net_profit_yoy",
    "fin_roe",
    "fin_roe_dt",
    "fin_roa",
    "fin_gross_margin",
    "evt_forecast_pchg",
    "evt_forecast_net_profit",
    "evt_forecast_is_loss",
    "evt_express_revenue",
    "evt_express_net_profit",
    "evt_express_roe",
}

PURE_FINANCIAL_FIELDS = {
    f
    for f in FUNDAMENTAL_VALUATION_FIELDS
    if f.startswith(("fin_", "evt_forecast_", "evt_express_"))
    or f in {"pe", "pe_ttm", "pb", "ps", "ps_ttm", "dv_ratio", "dv_ttm"}
}

FLOW_MARGIN_CHIP_FIELDS = {
    "margin_balance",
    "margin_buy",
    "margin_repay",
    "short_balance",
    "short_volume",
    "short_sell_volume",
    "short_repay_volume",
    "mf_buy_elg_amount",
    "mf_sell_elg_amount",
    "mf_buy_lg_amount",
    "mf_sell_lg_amount",
    "mf_net_amount",
    "mf_main_net_amount",
    "mf_net_vol",
    "mf_main_net_vol",
    "evt_float_ratio_30d",
    "evt_float_ratio_90d",
    "evt_holder_net_ratio_60d",
    "evt_repurchase_amount_90d",
    "evt_pledge_ratio",
    "evt_holder_num",
    "evt_holder_num_chg",
}

TOKEN_RE = re.compile(r"\b[a-zA-Z_][a-zA-Z0-9_]*\b")


def qsuite_json(args: list[str]) -> dict[str, Any]:
    out = subprocess.check_output(["qsuite", *args, "--json"], text=True)
    return json.loads(out)


def fetch_factor(factor_id: int, study: int) -> dict[str, Any]:
    return qsuite_json(["factor", "show", str(factor_id), "--study", str(study)])


def classify_fields(expr_toml: str) -> dict[str, Any]:
    tokens = set(TOKEN_RE.findall(expr_toml or ""))
    pv = sorted(tokens & PRICE_VOL_FIELDS)
    intraday = sorted(t for t in tokens if t.startswith(INTRADAY_PREFIX))
    fund_all = sorted(tokens & FUNDAMENTAL_VALUATION_FIELDS)
    fund_pure = sorted(tokens & PURE_FINANCIAL_FIELDS)
    flow_chip = sorted(tokens & FLOW_MARGIN_CHIP_FIELDS)
    ownership = sorted(tokens & EMPTY_OWNERSHIP_FIELDS)

    # Primary family priority (non-PV signal driver if present, else pure PV)
    families_used: list[str] = []
    if pv:
        families_used.append("price_volume")
    if intraday:
        families_used.append("intraday_id")
    if fund_pure:
        families_used.append("fundamental_fin_val")
    if flow_chip:
        families_used.append("flow_margin_chip")

    if intraday and not fund_pure and not flow_chip:
        primary = "intraday_id"
    elif fund_pure and not intraday and not flow_chip:
        primary = "fundamental_fin_val"
    elif flow_chip and not intraday and not fund_pure:
        primary = "flow_margin_chip"
    elif (intraday or fund_pure or flow_chip) and (
        sum(bool(x) for x in (intraday, fund_pure, flow_chip)) >= 2
    ):
        primary = "hybrid_multi_family"
    elif pv or fund_all:
        primary = "price_volume_only"
    else:
        primary = "other"

    return {
        "pv": pv,
        "intraday": intraday,
        "fund_all": fund_all,
        "fund_pure": fund_pure,
        "flow_chip": flow_chip,
        "ownership_violation": ownership,
        "families_used": families_used,
        "primary_family": primary,
    }


def summarize_quantiles(vals: list[float]) -> str:
    if not vals:
        return "—"
    arr = np.array(vals, dtype=float)
    return (
        f"mean={arr.mean():.3f} | p25={np.percentile(arr, 25):.3f} | "
        f"med={np.median(arr):.3f} | p75={np.percentile(arr, 75):.3f} | "
        f"min={arr.min():.3f} | max={arr.max():.3f}"
    )


def audit_factor_set(set_id: int, study: int, max_workers: int = 8) -> dict[str, Any]:
    fs = qsuite_json(["factor-set", "show", str(set_id), "--study", str(study)])
    items = fs.get("items", [])
    slices = fs.get("slices", [])
    factor_ids = sorted({int(it["factor_id"]) for it in items})

    details: dict[int, dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {pool.submit(fetch_factor, fid, study): fid for fid in factor_ids}
        for fut in concurrent.futures.as_completed(futs):
            fid = futs[fut]
            details[fid] = fut.result()

    source_counts: Counter[str] = Counter()
    primary_family_counts: Counter[str] = Counter()
    family_touch_counts: Counter[str] = Counter()
    curation_group_counts: Counter[str] = Counter()
    watermark_violations: list[tuple[int, str]] = []
    manual_violations: list[int] = []
    ownership_violations: list[tuple[int, list[str]]] = []
    max_watermark = ""

    # Also compute slice-weighted (effective exposure) family proportions
    slice_family_counts: Counter[str] = Counter()
    slice_touch_counts: Counter[str] = Counter()
    slice_source_counts: Counter[str] = Counter()
    total_slice_slots = 0

    classified: dict[int, dict[str, Any]] = {}
    for fid in factor_ids:
        det = details[fid]
        f = det.get("factor") or {}
        cur = det.get("curation") or {}
        src = str(f.get("source") or "unknown")
        wm = str(f.get("discovery_end_date") or "")
        expr = str(f.get("expr_toml") or "")

        source_counts[src] += 1
        if src == "manual":
            manual_violations.append(fid)
        if wm:
            max_watermark = max(max_watermark, wm)
            if wm > "2024-12-31":
                watermark_violations.append((fid, wm))

        cls = classify_fields(expr)
        classified[fid] = cls
        primary_family_counts[cls["primary_family"]] += 1
        for fam in cls["families_used"]:
            family_touch_counts[fam] += 1
        if cls["ownership_violation"]:
            ownership_violations.append((fid, cls["ownership_violation"]))

        fg_raw = str(cur.get("field_groups") or "")
        for g in [x.strip() for x in fg_raw.split(",") if x.strip()]:
            curation_group_counts[g] += 1

    for sl in slices:
        for fid in sl.get("factor_ids", []):
            fid_int = int(fid)
            total_slice_slots += 1
            f = (details.get(fid_int) or {}).get("factor") or {}
            slice_source_counts[str(f.get("source") or "unknown")] += 1
            cls = classified.get(fid_int)
            if cls:
                slice_family_counts[cls["primary_family"]] += 1
                for fam in cls["families_used"]:
                    slice_touch_counts[fam] += 1

    def col_vals(key: str) -> list[float]:
        return [float(it[key]) for it in items if it.get(key) is not None]

    slice_summary = [
        {
            "slice_seq": sl["slice_seq"],
            "effective_date": sl["effective_date"],
            "window_start": sl["window_start"],
            "window_end": sl["window_end"],
            "count": len(sl.get("factor_ids", [])),
            "replaced_count": sl.get("replaced_count"),
            "jaccard_prev": sl.get("jaccard_prev"),
        }
        for sl in slices
    ]

    return {
        "id": fs["id"],
        "name": fs["name"],
        "status": fs["status"],
        "study_id": fs["study_id"],
        "unique_factor_count": len(factor_ids),
        "slice_count": len(slices),
        "total_slice_slots": total_slice_slots,
        "slice_summary": slice_summary,
        "source_counts_unique": dict(source_counts),
        "source_counts_slice_slots": dict(slice_source_counts),
        "primary_family_unique": dict(primary_family_counts),
        "primary_family_slice_slots": dict(slice_family_counts),
        "family_touch_unique": dict(family_touch_counts),
        "family_touch_slice_slots": dict(slice_touch_counts),
        "curation_field_groups_unique": dict(curation_group_counts),
        "max_discovery_end_date_observed": max_watermark,
        "watermark_violations": watermark_violations,
        "manual_violations": manual_violations,
        "ownership_violations": ownership_violations,
        "metrics": {
            "two_sided_turnover": summarize_quantiles(col_vals("two_sided_turnover")),
            "top5_one_sided_turnover_5d": summarize_quantiles(col_vals("top5_one_sided_turnover_5d")),
            "corr_size": summarize_quantiles(col_vals("corr_size")),
            "corr_liq": summarize_quantiles(col_vals("corr_liq")),
            "corr_vol": summarize_quantiles(col_vals("corr_vol")),
            "rank_ic_5d": summarize_quantiles(col_vals("rank_ic_5d")),
            "top5_ir_5d": summarize_quantiles(col_vals("top5_ir_5d")),
            "ir": summarize_quantiles(col_vals("ir")),
            "fitness": summarize_quantiles(col_vals("fitness")),
        },
    }


def render_markdown(results: list[dict[str, Any]]) -> str:
    lines: list[str] = ["# 因果滚动因子集族系与风格审计报告（自动生成）", ""]
    for res in results:
        n_uniq = res["unique_factor_count"] or 1
        n_slots = res["total_slice_slots"] or 1
        lines.append(f"## FS#{res['id']} `{res['name']}`（status={res['status']}, unique={res['unique_factor_count']}, slices={res['slice_count']}）")
        lines.append("")
        lines.append(
            f"- 合规核验：`manual` 违规 `{len(res['manual_violations'])}`｜"
            f"水印超 2024-12-31 违规 `{len(res['watermark_violations'])}`（观测最大水印 `{res['max_discovery_end_date_observed']}`）｜"
            f"空表 ownership 字段违规 `{len(res['ownership_violations'])}`"
        )
        lines.append("")
        lines.append("### 切片明细")
        lines.append("| Slice | Effective Date | Window | 因子数 | 替换数 | Jaccard(prev) |")
        lines.append("|---:|---|---|---:|---:|---:|")
        for sl in res["slice_summary"]:
            jac = f"{sl['jaccard_prev']:.3f}" if sl["jaccard_prev"] is not None else "—"
            lines.append(
                f"| {sl['slice_seq']} | {sl['effective_date']} | {sl['window_start']}..{sl['window_end']} | "
                f"{sl['count']} | {sl['replaced_count']} | {jac} |"
            )
        lines.append("")
        lines.append("### 来源分布")
        lines.append("| 来源 | 去重因子数 (占比) | 切片总席位 (占比) |")
        lines.append("|---|---:|---:|")
        for k, v in sorted(res["source_counts_unique"].items(), key=lambda kv: -kv[1]):
            sv = res["source_counts_slice_slots"].get(k, 0)
            lines.append(f"| `{k}` | {v} ({v / n_uniq:.1%}) | {sv} ({sv / n_slots:.1%}) |")
        lines.append("")
        lines.append("### 底层字段主族系分布（基于 `expr_toml` 严格解析）")
        lines.append("| 主族系 | 去重因子数 (占比) | 切片总席位 (占比) |")
        lines.append("|---|---:|---:|")
        for k, v in sorted(res["primary_family_unique"].items(), key=lambda kv: -kv[1]):
            sv = res["primary_family_slice_slots"].get(k, 0)
            lines.append(f"| `{k}` | {v} ({v / n_uniq:.1%}) | {sv} ({sv / n_slots:.1%}) |")
        lines.append("")
        lines.append("### 字段族系触达率（含复合因子，可重叠）")
        lines.append("| 字段族系 | 触达去重因子数 (占比) | 触达切片席位 (占比) |")
        lines.append("|---|---:|---:|")
        for k, v in sorted(res["family_touch_unique"].items(), key=lambda kv: -kv[1]):
            sv = res["family_touch_slice_slots"].get(k, 0)
            lines.append(f"| `{k}` | {v} ({v / n_uniq:.1%}) | {sv} ({sv / n_slots:.1%}) |")
        lines.append("")
        lines.append("### 平台 `curation.field_groups` 标签频次（去重因子）")
        lines.append("| field_group | 频次 (占去重因子比) |")
        lines.append("|---|---:|")
        for k, v in sorted(res["curation_field_groups_unique"].items(), key=lambda kv: -kv[1]):
            lines.append(f"| `{k}` | {v} ({v / n_uniq:.1%}) |")
        lines.append("")
        lines.append("### 换手与风格暴露分布（跨去重因子汇总）")
        lines.append("| 指标 | 分布统计 |")
        lines.append("|---|---|")
        for k, v in res["metrics"].items():
            lines.append(f"| `{k}` | {v} |")
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit causal rolling factor sets (read-only).")
    parser.add_argument("--study", type=int, default=22)
    parser.add_argument("--set-ids", type=int, nargs="+", required=True)
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--md-out", type=Path, default=None)
    args = parser.parse_args()

    results = [audit_factor_set(sid, args.study) for sid in args.set_ids]
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    md = render_markdown(results)
    if args.md_out is not None:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(md, encoding="utf-8")
    else:
        print(md)


if __name__ == "__main__":
    main()
