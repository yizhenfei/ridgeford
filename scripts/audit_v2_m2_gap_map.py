"""Read-only v2-M2 (Arena #4 cn_a_sector_size_2018_2024) 3D gap mapper.

Maps structural cavities across the 8 legal CN-A field_groups (excluding empty
`ownership` and `etf`) along three dimensions:
  1. Large/Mid-cap tilt: corr_size >= +0.15 (proxy for w_other <= 44%)
  2. Non-low-vol crowding: corr_vol >= -0.15
  3. Cross-regime robustness: 2019-2020 (core-asset boom) & 2023-2024 (quant/microcap stress)

Combines two strictly in-sample (<= 2024-12-31, source != manual) read-only layers:
  - Macro Layer: Arena 2 full compliant pool (scratch/arena2_expr.jsonl, 20,545 factors)
  - Micro Layer: Study 24 evaluated expr pool (`sector_size`, `H00300.CSI`, rolling slices
    covering 2016-2024 with exact yearly_breakdown for 2018-2024)

HARD FIREWALL:
  - Strictly ignores source == "manual" or discovery_end_date > "2024-12-31"
  - Strictly ignores any eval with end_date > "2024-12-31"
  - Never queries Segment 2 or any >= 2025-01-01 data

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
        python scripts/audit_v2_m2_gap_map.py --study 24 \
        --arena2-jsonl scratch/arena2_expr.jsonl \
        --json-out scratch/v2_m2_gap_map.json \
        --md-out scratch/v2_m2_gap_map.md
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import subprocess
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

WATERMARK_CUTOFF = "2024-12-31"

LEGAL_FIELD_GROUPS = [
    "fundamental",
    "cap_valuation",
    "flow_margin",
    "event",
    "intraday",
    "ohlcv",
    "benchmark",
    "industry",
]
FORBIDDEN_GROUPS = {"ownership", "etf"}

PEAD_TOKENS = (
    "evt_forecast_pchg",
    "evt_forecast_net_profit",
    "evt_forecast_is_loss",
    "evt_express_revenue",
    "evt_express_net_profit",
    "evt_express_roe",
)
QUALITY_CF_RD_TOKENS = (
    "fin_ocf_ttm",
    "fin_ocf_sq",
    "fin_rd_exp_ttm",
    "fin_roe",
    "fin_roe_dt",
    "fin_roa",
    "fin_gross_margin",
    "fin_profit_dedt_ttm",
)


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


def net_top5_5d_30bps(ev: dict[str, Any]) -> float | None:
    ex5 = ev.get("top5_ann_excess_5d")
    to5 = ev.get("top5_one_sided_turnover_5d")
    if ex5 is None or to5 is None:
        return None
    fee_bps = float(ev.get("fee_bps") or 0.0)
    embedded_rt = 2.0 * fee_bps
    ann_rebal = 242.0 / 5.0
    return float(ex5) - ann_rebal * float(to5) * ((30.0 - embedded_rt) / 10_000.0)


def analyze_arena2_macro(arena2_path: Path) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    skipped = {"manual": 0, "watermark": 0, "forbidden_group": 0, "no_eval": 0, "eval_gt_cutoff": 0}

    with arena2_path.open(encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("source") == "manual":
                skipped["manual"] += 1
                continue
            wm = str(r.get("discovery_end_date") or "")
            if not wm or wm > WATERMARK_CUTOFF:
                skipped["watermark"] += 1
                continue
            fgs = set(r.get("field_groups") or [])
            if fgs & FORBIDDEN_GROUPS:
                skipped["forbidden_group"] += 1
                continue
            ev = r.get("eval")
            if not ev:
                skipped["no_eval"] += 1
                continue
            if str(ev.get("end_date") or "") > WATERMARK_CUTOFF:
                skipped["eval_gt_cutoff"] += 1
                continue
            records.append(r)

    def summarize_subset(sub: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(sub)
        if n == 0:
            return {"count": 0}
        cs_list: list[float] = []
        cv_list: list[float] = []
        to_list: list[float] = []
        net5_list: list[float] = []

        n_style_non_null = 0
        n_size = 0
        n_vol15 = 0
        n_vol25 = 0
        n_joint15 = 0
        n_joint25 = 0
        n_lowto = 0
        n_qual = 0
        n_joint15_lowto_qual = 0
        n_joint25_lowto_qual = 0

        for r in sub:
            ev = r["eval"]
            cs = ev.get("corr_size")
            cv = ev.get("corr_vol")
            to2 = ev.get("two_sided_turnover")
            cov = ev.get("coverage")
            tie = ev.get("tie_ratio")
            ir5 = ev.get("top5_ir_5d")
            n5 = net_top5_5d_30bps(ev)

            if cs is not None and cv is not None:
                n_style_non_null += 1
            if cs is not None:
                cs_list.append(float(cs))
            if cv is not None:
                cv_list.append(float(cv))
            if to2 is not None:
                to_list.append(float(to2))
            if n5 is not None:
                net5_list.append(float(n5))

            p_size = cs is not None and float(cs) >= 0.15
            p_vol15 = cv is not None and float(cv) >= -0.15
            p_vol25 = cv is not None and float(cv) >= -0.25
            p_lowto = to2 is not None and float(to2) <= 0.18
            p_qual = (
                cov is not None
                and float(cov) >= 0.75
                and tie is not None
                and float(tie) <= 0.20
                and n5 is not None
                and float(n5) >= 0.02
                and ir5 is not None
                and float(ir5) >= 0.50
            )
            if p_size:
                n_size += 1
            if p_vol15:
                n_vol15 += 1
            if p_vol25:
                n_vol25 += 1
            if p_size and p_vol15:
                n_joint15 += 1
            if p_size and p_vol25:
                n_joint25 += 1
            if p_lowto:
                n_lowto += 1
            if p_lowto and p_qual:
                n_qual += 1
            if p_size and p_vol15 and p_lowto and p_qual:
                n_joint15_lowto_qual += 1
            if p_size and p_vol25 and p_lowto and p_qual:
                n_joint25_lowto_qual += 1

        sn = n_style_non_null or 1
        return {
            "count": n,
            "style_non_null": n_style_non_null,
            "style_non_null_pct": n_style_non_null / n,
            "size_ge_015": n_size,
            "size_ge_015_pct": n_size / sn if n_style_non_null else 0.0,
            "vol_ge_m015": n_vol15,
            "vol_ge_m015_pct": n_vol15 / sn if n_style_non_null else 0.0,
            "vol_ge_m025": n_vol25,
            "joint_size_vol15": n_joint15,
            "joint_size_vol15_pct": n_joint15 / sn if n_style_non_null else 0.0,
            "joint_size_vol25": n_joint25,
            "lowto_le_018": n_lowto,
            "lowto_and_qual": n_qual,
            "lowto_and_qual_pct": n_qual / n,
            "full_pass_vol15": n_joint15_lowto_qual,
            "full_pass_vol15_pct": n_joint15_lowto_qual / sn if n_style_non_null else 0.0,
            "full_pass_vol25": n_joint25_lowto_qual,
            "full_pass_vol25_pct": n_joint25_lowto_qual / sn if n_style_non_null else 0.0,
            "mean_corr_size": float(np.mean(cs_list)) if cs_list else None,
            "med_corr_size": float(np.median(cs_list)) if cs_list else None,
            "mean_corr_vol": float(np.mean(cv_list)) if cv_list else None,
            "med_corr_vol": float(np.median(cv_list)) if cv_list else None,
            "mean_2sTO": float(np.mean(to_list)) if to_list else None,
            "med_net5_30bps": float(np.median(net5_list)) if net5_list else None,
        }

    by_group: dict[str, Any] = {}
    for g in LEGAL_FIELD_GROUPS:
        sub = [r for r in records if g in (r.get("field_groups") or [])]
        by_group[g] = summarize_subset(sub)

    # Targeted cavity probes (N4a, N4b, PEAD, Quality CF/R&D)
    n4a_all = [
        r
        for r in records
        if ({"flow_margin", "event"} & set(r.get("field_groups") or []))
        and "fundamental" not in (r.get("field_groups") or [])
    ]
    n4a_flow = [
        r
        for r in records
        if "flow_margin" in (r.get("field_groups") or [])
        and "fundamental" not in (r.get("field_groups") or [])
    ]
    n4a_event = [
        r
        for r in records
        if "event" in (r.get("field_groups") or [])
        and "fundamental" not in (r.get("field_groups") or [])
    ]
    n4b_pure_intraday = [
        r
        for r in records
        if "intraday" in (r.get("field_groups") or [])
        and not ({"fundamental", "flow_margin", "event"} & set(r.get("field_groups") or []))
    ]
    pead_sub = [
        r
        for r in records
        if any(tok in (r.get("expr_toml") or "") for tok in PEAD_TOKENS)
    ]
    qual_cf_rd_sub = [
        r
        for r in records
        if "fundamental" in (r.get("field_groups") or [])
        and any(tok in (r.get("expr_toml") or "") for tok in QUALITY_CF_RD_TOKENS)
    ]

    return {
        "total_compliant_legal": len(records),
        "skipped": skipped,
        "overall": summarize_subset(records),
        "by_field_group": by_group,
        "targeted_cavities": {
            "n4a_flow_or_event_excl_fund": summarize_subset(n4a_all),
            "n4a_flow_margin_excl_fund": summarize_subset(n4a_flow),
            "n4a_event_excl_fund": summarize_subset(n4a_event),
            "n4b_pure_intraday": summarize_subset(n4b_pure_intraday),
            "theme1_pead_forecast_express": summarize_subset(pead_sub),
            "theme3_quality_ocf_rd_roe": summarize_subset(qual_cf_rd_sub),
        },
    }


def fetch_study_expr_ids(study: int) -> list[int]:
    ids: list[int] = []
    offset = 0
    limit = 200
    while True:
        page = qsuite_json(
            [
                "factor",
                "list",
                "--study",
                str(study),
                "--kind",
                "expr",
                "--limit",
                str(limit),
                "--offset",
                str(offset),
            ]
        )
        items = page.get("items") or []
        for it in items:
            f = it.get("factor") or {}
            if f.get("id") is not None:
                ids.append(int(f["id"]))
        if len(items) < limit:
            break
        offset += limit
    return sorted(set(ids))


def fetch_and_aggregate_s24_factor(fid: int, study: int) -> dict[str, Any] | None:
    det = qsuite_json(["factor", "show", str(fid), "--study", str(study)])
    f = det.get("factor") or {}
    if f.get("source") == "manual":
        return None
    wm = str(f.get("discovery_end_date") or "")
    if not wm or wm > WATERMARK_CUTOFF:
        return None
    fgs = list(f.get("field_groups") or [])
    if set(fgs) & FORBIDDEN_GROUPS:
        return None

    evals = det.get("evals") or []
    # Keep strictly in-sample sector_size all-stock evals (end_date <= 2024-12-31)
    # Deduplicate by (start_date, end_date), preferring fee_bps == 15.0
    by_window: dict[tuple[str, str], dict[str, Any]] = {}
    for ev in evals:
        sd = str(ev.get("start_date") or "")
        ed = str(ev.get("end_date") or "")
        if not sd or not ed or ed > WATERMARK_CUTOFF:
            continue
        if ev.get("neutralize") != "sector_size":
            continue
        if ev.get("universe") != "all-stock":
            continue
        if ev.get("benchmark") != "H00300.CSI":
            continue
        key = (sd, ed)
        prev = by_window.get(key)
        if prev is None or (float(ev.get("fee_bps") or 0.0) == 15.0 and float(prev.get("fee_bps") or 0.0) != 15.0):
            by_window[key] = ev

    if not by_window:
        return None

    # Aggregate window-level metrics (exclude overlapping 7-year full-segment duplicate if rolling slices exist)
    rolling_evs = [
        ev
        for (sd, ed), ev in sorted(by_window.items())
        if int(ev.get("trading_days") or 0) <= 550 and ed >= "2018-06-01"
    ]
    use_evs = rolling_evs if rolling_evs else list(by_window.values())

    cs_vals = [float(e["corr_size"]) for e in use_evs if e.get("corr_size") is not None]
    cv_vals = [float(e["corr_vol"]) for e in use_evs if e.get("corr_vol") is not None]
    to_vals = [float(e["two_sided_turnover"]) for e in use_evs if e.get("two_sided_turnover") is not None]
    n5_vals = [v for v in (net_top5_5d_30bps(e) for e in use_evs) if v is not None]
    ir5_vals = [float(e["top5_ir_5d"]) for e in use_evs if e.get("top5_ir_5d") is not None]

    # Collect per-year net ann_excess_return (exact fee_bps=15.0 or linear 15bps one-sided deduction)
    yr_vals: dict[int, list[float]] = defaultdict(list)
    for e in use_evs:
        fee_bps = float(e.get("fee_bps") or 0.0)
        yb = ((e.get("detail") or {}).get("yearly_breakdown")) or []
        for y in yb:
            yr = y.get("year")
            ax = y.get("ann_excess_return")
            yto = y.get("two_sided_turnover")
            if yr is None or ax is None:
                continue
            yr_int = int(yr)
            if yr_int < 2018 or yr_int > 2024:
                continue
            net_ax = float(ax)
            if abs(fee_bps - 15.0) > 1e-6 and yto is not None:
                # PR #255 exact 1d LS fee conversion: 242 * 2sTO * (15 - fee_bps) / 10_000
                net_ax = float(ax) - 242.0 * float(yto) * ((15.0 - fee_bps) / 10_000.0)
            yr_vals[yr_int].append(net_ax)

    yr_mean = {yr: float(np.mean(vs)) for yr, vs in yr_vals.items() if vs}
    return {
        "id": fid,
        "name": f.get("name"),
        "field_groups": fgs,
        "expr_toml": f.get("expr_toml") or "",
        "n_windows": len(use_evs),
        "corr_size": float(np.mean(cs_vals)) if cs_vals else None,
        "corr_vol": float(np.mean(cv_vals)) if cv_vals else None,
        "two_sided_turnover": float(np.mean(to_vals)) if to_vals else None,
        "net_top5_5d_30bps": float(np.mean(n5_vals)) if n5_vals else None,
        "top5_ir_5d": float(np.mean(ir5_vals)) if ir5_vals else None,
        "yearly_net_excess": yr_mean,
    }


def analyze_study24_micro(study: int, max_workers: int = 6) -> dict[str, Any]:
    fids = fetch_study_expr_ids(study)
    rows: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {pool.submit(fetch_and_aggregate_s24_factor, fid, study): fid for fid in fids}
        for fut in concurrent.futures.as_completed(futs):
            res = fut.result()
            if res is not None:
                rows.append(res)

    def summarize_3d(sub: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(sub)
        if n == 0:
            return {"count": 0}
        n_size = 0
        n_vol15 = 0
        n_vol25 = 0
        n_r1920 = 0
        n_r2324 = 0
        n_r_both = 0
        n_joint_sv = 0
        n_3d_all = 0
        n_3d_vol25 = 0
        pass_ids: list[int] = []
        y1920_list: list[float] = []
        y2324_list: list[float] = []
        cs_list: list[float] = []
        cv_list: list[float] = []

        for r in sub:
            cs = r["corr_size"]
            cv = r["corr_vol"]
            ym = r["yearly_net_excess"]
            if cs is not None:
                cs_list.append(cs)
            if cv is not None:
                cv_list.append(cv)
            y19 = ym.get(2019)
            y20 = ym.get(2020)
            y23 = ym.get(2023)
            y24 = ym.get(2024)

            p_size = cs is not None and cs >= 0.15
            p_vol15 = cv is not None and cv >= -0.15
            p_vol25 = cv is not None and cv >= -0.25

            p_1920 = (
                y19 is not None
                and y20 is not None
                and ((y19 + y20) / 2.0 > 0.0)
                and (y20 > 0.0)
            )
            p_2324 = (
                y23 is not None
                and y24 is not None
                and ((y23 + y24) / 2.0 > 0.0)
                and (y23 > 0.0)
                and (y24 > 0.0)
            )
            if y19 is not None and y20 is not None:
                y1920_list.append((y19 + y20) / 2.0)
            if y23 is not None and y24 is not None:
                y2324_list.append((y23 + y24) / 2.0)

            if p_size:
                n_size += 1
            if p_vol15:
                n_vol15 += 1
            if p_vol25:
                n_vol25 += 1
            if p_1920:
                n_r1920 += 1
            if p_2324:
                n_r2324 += 1
            if p_1920 and p_2324:
                n_r_both += 1
            if p_size and p_vol15:
                n_joint_sv += 1
            if p_size and p_vol15 and p_1920 and p_2324:
                n_3d_all += 1
                pass_ids.append(int(r["id"]))
            if p_size and p_vol25 and p_1920 and p_2324:
                n_3d_vol25 += 1

        return {
            "count": n,
            "size_ge_015": n_size,
            "vol_ge_m015": n_vol15,
            "vol_ge_m025": n_vol25,
            "robust_19_20": n_r1920,
            "robust_23_24": n_r2324,
            "robust_both": n_r_both,
            "joint_size_vol15": n_joint_sv,
            "pass_3d_vol15": n_3d_all,
            "pass_3d_vol15_pct": n_3d_all / n,
            "pass_3d_vol25": n_3d_vol25,
            "pass_3d_vol15_ids": sorted(pass_ids),
            "mean_corr_size": float(np.mean(cs_list)) if cs_list else None,
            "mean_corr_vol": float(np.mean(cv_list)) if cv_list else None,
            "mean_19_20_net": float(np.mean(y1920_list)) if y1920_list else None,
            "mean_23_24_net": float(np.mean(y2324_list)) if y2324_list else None,
        }

    by_group = {
        g: summarize_3d([r for r in rows if g in r["field_groups"]]) for g in LEGAL_FIELD_GROUPS
    }
    n4a_all = [
        r
        for r in rows
        if ({"flow_margin", "event"} & set(r["field_groups"]))
        and "fundamental" not in r["field_groups"]
    ]
    n4b_id = [
        r
        for r in rows
        if "intraday" in r["field_groups"]
        and not ({"fundamental", "flow_margin", "event"} & set(r["field_groups"]))
    ]
    pead_sub = [r for r in rows if any(tok in r["expr_toml"] for tok in PEAD_TOKENS)]
    qual_sub = [
        r
        for r in rows
        if "fundamental" in r["field_groups"]
        and any(tok in r["expr_toml"] for tok in QUALITY_CF_RD_TOKENS)
    ]

    return {
        "study_id": study,
        "total_expr_evaluated": len(rows),
        "overall": summarize_3d(rows),
        "by_field_group": by_group,
        "targeted_cavities": {
            "n4a_flow_or_event_excl_fund": summarize_3d(n4a_all),
            "n4b_pure_intraday": summarize_3d(n4b_id),
            "theme1_pead_forecast_express": summarize_3d(pead_sub),
            "theme3_quality_ocf_rd_roe": summarize_3d(qual_sub),
        },
    }


def compute_corr_vol_blend_table(
    rho_vol_base: float = -0.4124,
    rho_base_new_grid: tuple[float, ...] = (0.20, 0.35),
    rho_vol_new_grid: tuple[float, ...] = (-0.15, -0.10, -0.05, 0.00, 0.05, 0.10),
    weights_new: tuple[float, ...] = (0.20, 0.25, 0.30, 0.35, 0.40, 0.50),
) -> list[dict[str, Any]]:
    """Exact standardized linear-blend corr_vol projection.

    For unit-variance base signal B and new M2 sleeve N with cross-sectional
    correlation rho_bn, S = (1-w)*B + w*N has variance:
        Var(S) = (1-w)^2 + w^2 + 2*(1-w)*w*rho_bn
    and exact volatility correlation:
        corr(S, V) = ((1-w)*rho_vol_base + w*rho_vol_new) / sqrt(Var(S))
    """
    out: list[dict[str, Any]] = []
    for rho_bn in rho_base_new_grid:
        for rho_vn in rho_vol_new_grid:
            row: dict[str, Any] = {"rho_base_new": rho_bn, "rho_vol_new": rho_vn, "weights": {}}
            for w in weights_new:
                wb = 1.0 - w
                denom = math.sqrt(wb * wb + w * w + 2.0 * wb * w * rho_bn)
                proj = (wb * rho_vol_base + w * rho_vn) / denom
                row["weights"][f"{round(w * 100)}%"] = round(proj, 4)
            out.append(row)
    return out


def render_markdown(macro: dict[str, Any], micro: dict[str, Any], blend: list[dict[str, Any]]) -> str:
    lines: list[str] = [
        "# v2-M2（Arena #4 `cn_a_sector_size_2018_2024`）大中盘非低波三维缺口测绘报告（自动生成）",
        "",
        f"- **Macro Layer（Arena 2 全量合规库，零 `manual` / 零超 2024-12-31 / 零 `ownership`/`etf`）**：`{macro['total_compliant_legal']:,}` 条",
        f"- **Micro Layer（Study `{micro['study_id']}` `sector_size` 实评精英池，含 `2019–2020` & `2023–2024` 逐年净超额）**：`{micro['total_expr_evaluated']}` 条",
        "",
        "## 1. Macro Layer：Arena 2 全量 8 合法 `field_groups` 二维缺口矩阵（百分比以 `Style非空` 为分母，防 Era 1 历史空值偏差）",
        "",
        "| `field_group` | 总数 | `Style非空` | `size>=+0.15` | `vol>=-0.15` | `size & vol>=-0.15` | `2sTO<=0.18 & Net5d>=2% & IR5d>=0.5` | **全项通过 (`vol>=-0.15`)** | 全项通过 (`vol>=-0.25`) | 均值 `size` | 均值 `vol` | 均值 `2sTO` |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for g in LEGAL_FIELD_GROUPS:
        s = macro["by_field_group"][g]
        if s["count"] == 0:
            continue
        lines.append(
            f"| `{g}` | {s['count']:,} | {s['style_non_null']:,} ({s['style_non_null_pct']:.0%}) | "
            f"{s['size_ge_015']:,} ({s['size_ge_015_pct']:.1%}) | "
            f"{s['vol_ge_m015']:,} ({s['vol_ge_m015_pct']:.1%}) | "
            f"{s['joint_size_vol15']:,} ({s['joint_size_vol15_pct']:.1%}) | "
            f"{s['lowto_and_qual']:,} ({s['lowto_and_qual_pct']:.1%}) | "
            f"**{s['full_pass_vol15']:,} ({s['full_pass_vol15_pct']:.2%})** | "
            f"{s['full_pass_vol25']:,} ({s['full_pass_vol25_pct']:.2%}) | "
            f"{s['mean_corr_size']:+.3f} | {s['mean_corr_vol']:+.3f} | {s['mean_2sTO']:.3f} |"
        )
    lines.extend(
        [
            "",
            "### 1.1 定向空洞探针（假设 N4a / N4b / PEAD / 质量现金流研发；风格通过率分母为 `Style非空`）",
            "",
            "| 靶点子池 | 总数 | `Style非空` | `size>=+0.15` | `vol>=-0.15` | `size & vol>=-0.15` | **全项通过 (`vol>=-0.15`)** | 全项通过 (`vol>=-0.25`) | 均值 `size` | 均值 `vol` |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for k, s in macro["targeted_cavities"].items():
        if s["count"] == 0:
            continue
        lines.append(
            f"| `{k}` | {s['count']:,} | {s['style_non_null']:,} ({s['style_non_null_pct']:.0%}) | "
            f"{s['size_ge_015']:,} ({s['size_ge_015_pct']:.1%}) | "
            f"{s['vol_ge_m015']:,} ({s['vol_ge_m015_pct']:.1%}) | "
            f"{s['joint_size_vol15']:,} ({s['joint_size_vol15_pct']:.1%}) | "
            f"**{s['full_pass_vol15']:,} ({s['full_pass_vol15_pct']:.2%})** | "
            f"{s['full_pass_vol25']:,} ({s['full_pass_vol25_pct']:.2%}) | "
            f"{s['mean_corr_size']:+.3f} | {s['mean_corr_vol']:+.3f} |"
        )

    lines.extend(
        [
            "",
            "## 2. Micro Layer：Study 24 `sector_size` 实评精英池三维缺口矩阵（含 `2019–2020` & `2023–2024` 稳健性）",
            "",
            "| `field_group` / 靶点 | `n_s24` | `size>=+0.15` | `vol>=-0.15` | `19-20 稳健` | `23-24 稳健` | `size & vol>=-0.15` | **三维全过 (`vol>=-0.15`)** | 三维全过 (`vol>=-0.25`) | 均值 `size` / `vol` | 均值 `19-20` / `23-24` 净超额 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|",
        ]
    )

    def fmt_micro_row(label: str, s: dict[str, Any]) -> str:
        if s["count"] == 0:
            return f"| `{label}` | 0 | 0 | 0 | 0 | 0 | 0 | **0** | 0 | — | — |"
        y1920 = f"{s['mean_19_20_net']:+.2%}" if s["mean_19_20_net"] is not None else "—"
        y2324 = f"{s['mean_23_24_net']:+.2%}" if s["mean_23_24_net"] is not None else "—"
        return (
            f"| `{label}` | {s['count']} | {s['size_ge_015']} | {s['vol_ge_m015']} | "
            f"{s['robust_19_20']} | {s['robust_23_24']} | {s['joint_size_vol15']} | "
            f"**{s['pass_3d_vol15']} ({s['pass_3d_vol15_pct']:.1%})** | {s['pass_3d_vol25']} | "
            f"{s['mean_corr_size']:+.3f} / {s['mean_corr_vol']:+.3f} | {y1920} / {y2324} |"
        )

    for g in LEGAL_FIELD_GROUPS:
        lines.append(fmt_micro_row(g, micro["by_field_group"][g]))
    for k, s in micro["targeted_cavities"].items():
        lines.append(fmt_micro_row(k, s))

    lines.extend(
        [
            "",
            "## 3. 未去波合路 `corr_vol` 抬升配比测算（基线 `FS#73` 原始 `corr_vol = -0.4124`）",
            "",
            "| `rho(base, new)` | 新腿 `corr_vol` | `w_new=20%` | `w_new=25%` | `w_new=30%` | `w_new=35%` | `w_new=40%` | `w_new=50%` |",
            "|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for row in blend:
        ws = row["weights"]
        lines.append(
            f"| `{row['rho_base_new']:.2f}` | `{row['rho_vol_new']:+.2f}` | "
            f"{ws['20%']:+.4f} | {ws['25%']:+.4f} | {ws['30%']:+.4f} | "
            f"{ws['35%']:+.4f} | {ws['40%']:+.4f} | {ws['50%']:+.4f} |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only v2-M2 Arena #4 gap map.")
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--arena2-jsonl", type=Path, default=Path("scratch/arena2_expr.jsonl"))
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--md-out", type=Path, default=None)
    args = parser.parse_args()

    macro = analyze_arena2_macro(args.arena2_jsonl)
    micro = analyze_study24_micro(args.study, max_workers=args.workers)
    blend = compute_corr_vol_blend_table()

    payload = {"macro_arena2": macro, "micro_study24": micro, "corr_vol_blend": blend}
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    md = render_markdown(macro, micro, blend)
    if args.md_out is not None:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(md, encoding="utf-8")
    else:
        print(md)


if __name__ == "__main__":
    main()
