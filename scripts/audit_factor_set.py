"""Read-only causal rolling factor-set audit script for Ridgeford (v1 & v2).

Audits:
1. Rolling slice counts, per-slice fill rate (selected / max_factors), replacements, Jaccard,
   and PR #248 quota_shortfalls / per-slice field_group_counts.
2. Compliance assertions: zero manual factors, zero discovery_end_date > 2024-12-31,
   zero references to empty security_ownership or etf fields (both expr_toml and native field_groups).
3. Underlying mutually exclusive primary family distribution (unique, slice-slots, and per-slice
   mean/min/max ratios, highlighting price_volume_only <= 25% gate) alongside PR #248 native
   field_groups and legacy curation.field_groups.
4. Arena 2 Era 1 (id <= 58468) vs Era 2 (id >= 58477) import/selection coverage and non-null
   recomputed style/IC verification under the target study.
5. Turnover, hygiene, IC, and style exposure distributions (corr_size, corr_liq, corr_vol).

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
        python scripts/audit_factor_set.py --study 24 --set-ids 69 70
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

ERA1_MAX_ID = 58_468
ERA2_MIN_ID = 58_477

EMPTY_OWNERSHIP_FIELDS = {
    "is_soe",
    "is_central_soe",
    "is_local_soe",
    "is_private",
    "own_change_days",
}

ETF_FIELDS = {
    "etf_share",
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

PRIMARY_FAMILIES = [
    "fundamental_fin_val",
    "flow_margin_chip",
    "intraday_id",
    "hybrid_multi_family",
    "price_volume_only",
    "other",
]

TOKEN_RE = re.compile(r"\b[a-zA-Z_][a-zA-Z0-9_]*\b")


def qsuite_json(args: list[str], retries: int = 3) -> dict[str, Any]:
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


def load_study_factors(
    study: int,
    kind: str | None = "expr",
    page_size: int = 200,
) -> dict[int, dict[str, Any]]:
    """Load Study factor metadata via paginated `factor list` (never calls `factor show`).

    Using `factor list --study <study>` avoids reading Arena 1 `evals[]` history for
    `(1, 2)` factors and respects the API limit cap (`<= 200` items per page).
    """
    result: dict[int, dict[str, Any]] = {}
    offset = 0
    while True:
        args = ["factor", "list", "--study", str(study)]
        if kind is not None:
            args.extend(["--kind", kind])
        args.extend(["--limit", str(page_size), "--offset", str(offset)])
        payload = qsuite_json(args)
        if isinstance(payload, dict) and payload.get("error"):
            raise RuntimeError(f"qsuite factor list failed: {payload['error']}")
        items = payload.get("items") or []
        total = int(payload.get("total") or 0)
        for item in items:
            fobj = item.get("factor") or {}
            fid_raw = fobj.get("id")
            if fid_raw is not None:
                result[int(fid_raw)] = item
        if len(items) < page_size or (total > 0 and len(result) >= total):
            break
        offset += len(items)
    return result


def fetch_factor(factor_id: int, study: int) -> dict[str, Any]:
    """Single-factor lookup helper kept for compatibility; blind-safe audit uses `load_study_factors`."""
    return qsuite_json(["factor", "show", str(factor_id), "--study", str(study)])


def classify_era(factor_id: int) -> str:
    if factor_id <= ERA1_MAX_ID:
        return "era1"
    if factor_id >= ERA2_MIN_ID:
        return "era2"
    return "era_gap"


def classify_fields(expr_toml: str) -> dict[str, Any]:
    tokens = set(TOKEN_RE.findall(expr_toml or ""))
    pv = sorted(tokens & PRICE_VOL_FIELDS)
    intraday = sorted(t for t in tokens if t.startswith(INTRADAY_PREFIX))
    fund_all = sorted(tokens & FUNDAMENTAL_VALUATION_FIELDS)
    fund_pure = sorted(tokens & PURE_FINANCIAL_FIELDS)
    flow_chip = sorted(tokens & FLOW_MARGIN_CHIP_FIELDS)
    ownership = sorted(tokens & EMPTY_OWNERSHIP_FIELDS)
    etf = sorted(tokens & ETF_FIELDS)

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
        "etf_violation": etf,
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


def audit_factor_set(
    set_id: int,
    study: int,
    max_workers: int = 4,
    factor_cache: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    fs = qsuite_json(["factor-set", "show", str(set_id), "--study", str(study)])
    spec = fs.get("spec") or {}
    max_factors = int(spec.get("max_factors") or 0)
    items = fs.get("items", [])
    slices = fs.get("slices", [])
    factor_ids = sorted({int(it["factor_id"]) for it in items})

    cache = factor_cache if factor_cache is not None else {}
    missing_ids = [fid for fid in factor_ids if fid not in cache]
    if missing_ids:
        expr_items = load_study_factors(study, kind="expr")
        cache.update(expr_items)
        missing_ids = [fid for fid in factor_ids if fid not in cache]
    if missing_ids:
        all_items = load_study_factors(study, kind=None)
        cache.update(all_items)
        missing_ids = [fid for fid in factor_ids if fid not in cache]
    if missing_ids:
        raise RuntimeError(
            f"FS#{set_id} contains {len(missing_ids)} factor(s) missing from "
            f"`qsuite factor list --study {study}` (refusing blind-unsafe `factor show`): "
            f"{missing_ids[:20]}"
        )
    details: dict[int, dict[str, Any]] = {fid: cache[fid] for fid in factor_ids}

    source_counts: Counter[str] = Counter()
    primary_family_counts: Counter[str] = Counter()
    family_touch_counts: Counter[str] = Counter()
    native_group_counts: Counter[str] = Counter()
    curation_group_counts: Counter[str] = Counter()
    era_counts_unique: Counter[str] = Counter()

    watermark_violations: list[tuple[int, str]] = []
    manual_violations: list[int] = []
    ownership_violations: list[tuple[int, list[str]]] = []
    etf_violations: list[tuple[int, list[str]]] = []
    max_watermark = ""

    slice_family_counts: Counter[str] = Counter()
    slice_touch_counts: Counter[str] = Counter()
    slice_native_group_counts: Counter[str] = Counter()
    slice_source_counts: Counter[str] = Counter()
    slice_era_counts: Counter[str] = Counter()
    total_slice_slots = 0

    classified: dict[int, dict[str, Any]] = {}
    native_groups_by_fid: dict[int, list[str]] = {}

    for fid in factor_ids:
        det = details[fid]
        f = det.get("factor") or {}
        cur = det.get("curation") or {}
        src = str(f.get("source") or "unknown")
        wm = str(f.get("discovery_end_date") or "")
        expr = str(f.get("expr_toml") or "")
        native_fgs = [str(g) for g in (f.get("field_groups") or []) if g]
        native_groups_by_fid[fid] = native_fgs

        source_counts[src] += 1
        era_counts_unique[classify_era(fid)] += 1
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
        for g in native_fgs:
            native_group_counts[g] += 1

        own_v = list(cls["ownership_violation"])
        if "ownership" in native_fgs and "native:ownership" not in own_v:
            own_v.append("native:ownership")
        if own_v:
            ownership_violations.append((fid, own_v))

        etf_v = list(cls["etf_violation"])
        if "etf" in native_fgs and "native:etf" not in etf_v:
            etf_v.append("native:etf")
        if etf_v:
            etf_violations.append((fid, etf_v))

        fg_raw = str(cur.get("field_groups") or "")
        for g in [x.strip() for x in fg_raw.split(",") if x.strip()]:
            curation_group_counts[g] += 1

    # Era 1 recomputed non-null check on study items
    era1_items = [it for it in items if classify_era(int(it["factor_id"])) == "era1"]
    era2_items = [it for it in items if classify_era(int(it["factor_id"])) == "era2"]
    recomputed_keys = ("corr_vol", "corr_size", "corr_liq", "rank_ic_5d", "top5_ir_5d", "coverage")
    era1_non_null = {
        k: sum(1 for it in era1_items if it.get(k) is not None) for k in recomputed_keys
    }
    era1_all_non_null = sum(
        1 for it in era1_items if all(it.get(k) is not None for k in recomputed_keys)
    )

    slice_summary: list[dict[str, Any]] = []
    per_slice_family_ratios: dict[str, list[float]] = {fam: [] for fam in PRIMARY_FAMILIES}
    causal_violations: list[dict[str, Any]] = []

    for sl in slices:
        w_end = str(sl.get("window_end") or "")
        eff_date = str(sl.get("effective_date") or "")
        if not w_end or not eff_date or w_end >= eff_date:
            causal_violations.append(
                {
                    "slice_seq": sl.get("slice_seq"),
                    "window_end": w_end,
                    "effective_date": eff_date,
                }
            )
        sl_fids = [int(fid) for fid in sl.get("factor_ids", [])]
        sl_n = len(sl_fids)
        sl_fam: Counter[str] = Counter()
        sl_era: Counter[str] = Counter()
        for fid_int in sl_fids:
            total_slice_slots += 1
            f = (details.get(fid_int) or {}).get("factor") or {}
            slice_source_counts[str(f.get("source") or "unknown")] += 1
            era = classify_era(fid_int)
            sl_era[era] += 1
            slice_era_counts[era] += 1
            for g in native_groups_by_fid.get(fid_int, []):
                slice_native_group_counts[g] += 1
            cls = classified.get(fid_int)
            if cls:
                pf = cls["primary_family"]
                sl_fam[pf] += 1
                slice_family_counts[pf] += 1
                for fam in cls["families_used"]:
                    slice_touch_counts[fam] += 1

        denom = sl_n or 1
        sl_fam_ratios = {fam: sl_fam.get(fam, 0) / denom for fam in PRIMARY_FAMILIES}
        for fam in PRIMARY_FAMILIES:
            per_slice_family_ratios[fam].append(sl_fam_ratios[fam])

        slice_summary.append(
            {
                "slice_seq": sl["slice_seq"],
                "effective_date": sl["effective_date"],
                "window_start": sl["window_start"],
                "window_end": sl["window_end"],
                "count": sl_n,
                "max_factors": max_factors,
                "fill_rate": (sl_n / max_factors) if max_factors else None,
                "replaced_count": sl.get("replaced_count"),
                "jaccard_prev": sl.get("jaccard_prev"),
                "quota_shortfalls": sl.get("quota_shortfalls") or [],
                "field_group_counts": sl.get("field_group_counts") or {},
                "primary_family_counts": dict(sl_fam),
                "primary_family_ratios": sl_fam_ratios,
                "era_counts": dict(sl_era),
            }
        )

    primary_family_slice_stats: dict[str, dict[str, float]] = {}
    for fam in PRIMARY_FAMILIES:
        vals = per_slice_family_ratios[fam]
        if vals:
            primary_family_slice_stats[fam] = {
                "mean": float(np.mean(vals)),
                "min": float(np.min(vals)),
                "max": float(np.max(vals)),
            }

    def col_vals(key: str) -> list[float]:
        return [float(it[key]) for it in items if it.get(key) is not None]

    return {
        "id": fs["id"],
        "name": fs["name"],
        "status": fs["status"],
        "study_id": fs["study_id"],
        "accepted_only": spec.get("accepted_only"),
        "round_trip_cost_bps": spec.get("round_trip_cost_bps"),
        "neutralize": spec.get("neutralize"),
        "max_factors": max_factors,
        "unique_factor_count": len(factor_ids),
        "unique_factor_ids": factor_ids,
        "slice_count": len(slices),
        "total_slice_slots": total_slice_slots,
        "fill_rate_overall": (
            total_slice_slots / (len(slices) * max_factors)
            if slices and max_factors
            else None
        ),
        "quota_shortfalls_top": fs.get("quota_shortfalls") or [],
        "field_group_counts_top": fs.get("field_group_counts") or {},
        "slice_summary": slice_summary,
        "source_counts_unique": dict(source_counts),
        "source_counts_slice_slots": dict(slice_source_counts),
        "era_counts_unique": dict(era_counts_unique),
        "era_counts_slice_slots": dict(slice_era_counts),
        "era1_recomputed_check": {
            "era1_unique_count": len(era1_items),
            "era2_unique_count": len(era2_items),
            "era1_all_6_fields_non_null": era1_all_non_null,
            "era1_per_field_non_null": era1_non_null,
        },
        "primary_family_unique": dict(primary_family_counts),
        "primary_family_slice_slots": dict(slice_family_counts),
        "primary_family_slice_stats": primary_family_slice_stats,
        "family_touch_unique": dict(family_touch_counts),
        "family_touch_slice_slots": dict(slice_touch_counts),
        "native_field_groups_unique": dict(native_group_counts),
        "native_field_groups_slice_slots": dict(slice_native_group_counts),
        "curation_field_groups_unique": dict(curation_group_counts),
        "max_discovery_end_date_observed": max_watermark,
        "watermark_violations": watermark_violations,
        "manual_violations": manual_violations,
        "ownership_violations": ownership_violations,
        "etf_violations": etf_violations,
        "causal_violations": causal_violations,
        "metrics": {
            "two_sided_turnover": summarize_quantiles(col_vals("two_sided_turnover")),
            "top5_one_sided_turnover_5d": summarize_quantiles(col_vals("top5_one_sided_turnover_5d")),
            "coverage": summarize_quantiles(col_vals("coverage")),
            "tie_ratio": summarize_quantiles(col_vals("tie_ratio")),
            "corr_size": summarize_quantiles(col_vals("corr_size")),
            "corr_liq": summarize_quantiles(col_vals("corr_liq")),
            "corr_vol": summarize_quantiles(col_vals("corr_vol")),
            "rank_ic_5d": summarize_quantiles(col_vals("rank_ic_5d")),
            "top5_ir_5d": summarize_quantiles(col_vals("top5_ir_5d")),
            "ir": summarize_quantiles(col_vals("ir")),
            "fitness": summarize_quantiles(col_vals("fitness")),
            "margin_bps": summarize_quantiles(col_vals("margin_bps")),
        },
    }


def render_markdown(results: list[dict[str, Any]]) -> str:
    lines: list[str] = ["# 因果滚动因子集族系与风格审计报告（自动生成）", ""]
    for res in results:
        n_uniq = res["unique_factor_count"] or 1
        n_slots = res["total_slice_slots"] or 1
        max_f = res["max_factors"]
        fill_str = f"{res['fill_rate_overall']:.1%}" if res["fill_rate_overall"] is not None else "—"
        lines.append(
            f"## FS#{res['id']} `{res['name']}`"
            f"（study={res['study_id']}, status={res['status']}, unique={res['unique_factor_count']}, "
            f"slices={res['slice_count']}, fill={res['total_slice_slots']}/{res['slice_count'] * max_f} [{fill_str}]）"
        )
        lines.append("")
        lines.append(
            f"- 合规核验：`manual` 违规 `{len(res['manual_violations'])}`｜"
            f"水印超 2024-12-31 违规 `{len(res['watermark_violations'])}`（观测最大水印 `{res['max_discovery_end_date_observed']}`）｜"
            f"空表 `ownership` 违规 `{len(res['ownership_violations'])}`｜"
            f"`etf` 违规 `{len(res['etf_violations'])}`｜"
            f"因果违例 (`window_end >= effective_date`) `{len(res.get('causal_violations') or [])}`"
        )
        e1_chk = res["era1_recomputed_check"]
        e1_u = res["era_counts_unique"].get("era1", 0)
        e2_u = res["era_counts_unique"].get("era2", 0)
        e1_s = res["era_counts_slice_slots"].get("era1", 0)
        e2_s = res["era_counts_slice_slots"].get("era2", 0)
        lines.append(
            f"- Era 1 (`id <= {ERA1_MAX_ID}`) vs Era 2 (`id >= {ERA2_MIN_ID}`)："
            f"去重 `Era1={e1_u} ({e1_u / n_uniq:.1%})` / `Era2={e2_u} ({e2_u / n_uniq:.1%})`；"
            f"切片席位 `Era1={e1_s} ({e1_s / n_slots:.1%})` / `Era2={e2_s} ({e2_s / n_slots:.1%})`；"
            f"Era 1 六项核心风格/IC全非空 `{e1_chk['era1_all_6_fields_non_null']}/{e1_chk['era1_unique_count']}`"
        )
        pv_stats = res["primary_family_slice_stats"].get("price_volume_only", {})
        if pv_stats:
            gate = "PASS (<=25%)" if pv_stats["max"] <= 0.25 else "EXCEEDS 25%"
            lines.append(
                f"- 纯日频量价互斥门禁 (`price_volume_only`)："
                f"mean `{pv_stats['mean']:.1%}` | range `[{pv_stats['min']:.1%}, {pv_stats['max']:.1%}]` → **{gate}**"
            )
        lines.append("")
        lines.append("### 切片明细（含填满率、Era 1 占比、纯量价占比与配额缺口）")
        lines.append(
            "| Slice | Effective Date | Window | 填满 | 替换 | Jaccard | Era1 | Fund(互斥) | Flow(互斥) | ID(互斥) | Hybrid(互斥) | PV-only(互斥) | PR#248 `fg_counts` (fun/flw/evt/id/ohlcv) | Shortfalls |"
        )
        lines.append("|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|")
        for sl in res["slice_summary"]:
            jac = f"{sl['jaccard_prev']:.3f}" if sl["jaccard_prev"] is not None else "—"
            cnt = sl["count"] or 1
            pf = sl["primary_family_counts"]
            e1 = sl["era_counts"].get("era1", 0)
            fgc = sl["field_group_counts"]
            fg_str = (
                f"{fgc.get('fundamental', 0)}/{fgc.get('flow_margin', 0)}/"
                f"{fgc.get('event', 0)}/{fgc.get('intraday', 0)}/{fgc.get('ohlcv', 0)}"
            )
            sf_str = (
                "0"
                if not sl["quota_shortfalls"]
                else "; ".join(str(x) for x in sl["quota_shortfalls"])
            )
            lines.append(
                f"| {sl['slice_seq']} | {sl['effective_date']} | {sl['window_start']}..{sl['window_end']} | "
                f"{sl['count']}/{sl['max_factors']} | {sl['replaced_count']} | {jac} | "
                f"{e1} ({e1 / cnt:.0%}) | "
                f"{pf.get('fundamental_fin_val', 0)} ({pf.get('fundamental_fin_val', 0) / cnt:.0%}) | "
                f"{pf.get('flow_margin_chip', 0)} ({pf.get('flow_margin_chip', 0) / cnt:.0%}) | "
                f"{pf.get('intraday_id', 0)} ({pf.get('intraday_id', 0) / cnt:.0%}) | "
                f"{pf.get('hybrid_multi_family', 0)} ({pf.get('hybrid_multi_family', 0) / cnt:.0%}) | "
                f"{pf.get('price_volume_only', 0)} ({pf.get('price_volume_only', 0) / cnt:.1%}) | "
                f"{fg_str} | {sf_str} |"
            )
        lines.append("")
        lines.append("### 底层字段主族系分布（互斥，含 8 切片均值与区间）")
        lines.append("| 主族系 | 去重因子数 (占比) | 切片总席位 (占比) | 单切片占比 [min, max] |")
        lines.append("|---|---:|---:|---:|")
        for k in PRIMARY_FAMILIES:
            v = res["primary_family_unique"].get(k, 0)
            sv = res["primary_family_slice_slots"].get(k, 0)
            if v == 0 and sv == 0:
                continue
            st = res["primary_family_slice_stats"].get(k, {})
            rng = f"[{st.get('min', 0.0):.1%}, {st.get('max', 0.0):.1%}]" if st else "—"
            lines.append(f"| `{k}` | {v} ({v / n_uniq:.1%}) | {sv} ({sv / n_slots:.1%}) | {rng} |")
        lines.append("")
        lines.append("### PR #248 平台原生 `field_groups` 频次（可重叠）")
        lines.append("| field_group | 去重因子触达 (占比) | 切片席位触达 (占比) |")
        lines.append("|---|---:|---:|")
        for k, v in sorted(res["native_field_groups_unique"].items(), key=lambda kv: -kv[1]):
            sv = res["native_field_groups_slice_slots"].get(k, 0)
            lines.append(f"| `{k}` | {v} ({v / n_uniq:.1%}) | {sv} ({sv / n_slots:.1%}) |")
        lines.append("")
        lines.append("### 换手、卫生度与风格暴露分布（跨去重因子汇总）")
        lines.append("| 指标 | 分布统计 |")
        lines.append("|---|---|")
        for k, v in res["metrics"].items():
            lines.append(f"| `{k}` | {v} |")
        lines.append("")

    if len(results) >= 2:
        lines.append("## 跨因子集重合度对比")
        lines.append("")
        for i in range(len(results)):
            for j in range(i + 1, len(results)):
                a, b = results[i], results[j]
                sa = set(a["unique_factor_ids"])
                sb = set(b["unique_factor_ids"])
                inter = len(sa & sb)
                union = len(sa | sb) or 1
                lines.append(
                    f"- `FS#{a['id']}` (`{a['name']}`, {len(sa)}) vs `FS#{b['id']}` (`{b['name']}`, {len(sb)}): "
                    f"去重交集 `{inter}`，全集 Jaccard = `{inter / union:.3f}`"
                )
        lines.append("")

    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit causal rolling factor sets (read-only).")
    parser.add_argument("--study", type=int, default=22)
    parser.add_argument("--set-ids", type=int, nargs="+", required=True)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--md-out", type=Path, default=None)
    args = parser.parse_args()

    factor_cache: dict[int, dict[str, Any]] = {}
    results = [
        audit_factor_set(sid, args.study, max_workers=args.workers, factor_cache=factor_cache)
        for sid in args.set_ids
    ]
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
