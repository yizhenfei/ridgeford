"""100% offline 3-wave (4,160 candidates) operator & turnover-window forensic analysis.

Reads local Arena 4 strictly in-sample (`2018-01-02..2024-12-31`) dumps and audit results:
- `scratch/wave2_raw_dump.json` (Pilot + Wave 1 + Wave 2 factors & arena rejections)
- `scratch/wave3_raw_dump.json` (Wave 3 factors & arena rejections)
- `scratch/v2_m2_wave{1,2,3}_audit_result.json` (route attribution & summary metadata)
- `docs/experiments/data/v2_m2_wave3_pr256_audit_snapshot.json` (PR #256 verified counts)

ZERO `qworker` calls, ZERO `qsuite` CLI invocations, ZERO access to Arena 1/3 or `> 2024-12-31`.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_m2_3wave_forensics.py \\
        --out scratch/m2_3wave_forensics_summary.json
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median
from typing import Any

WAVE1_ID_RANGE = (66306, 66873)
WAVE2_ID_RANGE = (66874, 67745)
WAVE3_ID_RANGE = (67746, 68484)

TURNOVER_BINS: list[tuple[str, float, float, bool]] = [
    ("[0.00, 0.02)", 0.00, 0.02, False),
    ("[0.02, 0.04)", 0.02, 0.04, False),
    ("[0.04, 0.06)", 0.04, 0.06, False),
    ("[0.06, 0.10)", 0.06, 0.10, False),
    ("[0.10, 0.25]", 0.10, 0.25, True),
]

# Arena 4 numeric acceptance gates (verified from Wave 1..3 audit scripts)
GATE_RANK_IC_1D = 0.015
GATE_IR = 0.80
GATE_FITNESS = 0.30
GATE_MARGIN_BPS = 10.0
GATE_COVERAGE = 0.50


def safe_mean(vals: list[float]) -> float | None:
    return round(mean(vals), 6) if vals else None


def safe_median(vals: list[float]) -> float | None:
    return round(median(vals), 6) if vals else None


def is_auto_negated(expr_toml: str) -> bool:
    return bool(re.search(r'output\s*=\s*["\']-\(', expr_toml or ""))


def has_linear_vol_bolton(expr_toml: str) -> bool:
    expr = expr_toml or ""
    has_vol_rank = bool(
        re.search(r"(?:vol|risk)\s*=\s*['\"]cs_rank\([^'\"]*ts_std\(", expr)
        or re.search(r"cs_rank\([^)]*ts_std\([^)]*(?:ret|close|id_vol)", expr)
    )
    if not has_vol_rank:
        return False
    return bool(
        re.search(r"(?:add|sub)\([^)]*mul\([^)]*\b(?:vol|risk)\b", expr)
        or re.search(r"(?:add|sub)\([^)]*cs_rank\([^)]*ts_std\(", expr)
    )


def has_mult_capacity_scale(expr_toml: str) -> bool:
    expr = expr_toml or ""
    return bool(
        re.search(r"mul\([^)]*cs_rank\(\s*(?:ts_mean\(\s*)?(?:cap|circ_cap|free_cap)\b", expr)
        or re.search(r"sqrt\(\s*cs_rank\(\s*(?:ts_mean\(\s*)?(?:cap|circ_cap|free_cap)\b", expr)
        or re.search(r"add\(\s*0\.\d+\s*,\s*mul\(\s*0\.\d+\s*,\s*cs_rank\(\s*(?:cap|circ_cap|free_cap)\b", expr)
    )


def classify_vol_mechanism(expr_toml: str) -> tuple[str, str]:
    """Classify a factor's explicit vol-control mechanism into (primary_family, sub_family).

    Primary families (mutually exclusive):
    - `industry_ols_strip`: cross-sectional within-industry OLS regression residualization
      (`sub(xy, cs_ind_neutralize_*(xy))` / `sub(xx, ...)` -> `sub(y, mul(slope, x))`)
    - `ts_regbeta_if_partial`: `ts_regbeta_if` residualization with fractional damping or clipping
    - `ts_regbeta_if_full`: `ts_regbeta_if` full 1.0x subtraction (`single` vs `double`)
    - `vov_mean_std_cancel`: `F#63398`-style mean-minus-std/disruption VoV cancellation
    - `no_explicit_vol_control`: no explicit vol residualization (sub-typed into `pure_native`,
      `linear_vol_bolton`, and `regbeta_signal_only`)
    """
    expr = expr_toml or ""

    # 1. Cross-sectional industry OLS vol stripping (e.g. Wave 3 #33)
    is_ind_ols = bool(
        re.search(r"sub\(\s*(?:xy|mul\([^)]+\))\s*,\s*cs_ind_neutralize", expr)
        or (
            "cs_ind_neutralize" in expr
            and re.search(r"safe_div\(\s*(?:cov|covariance|num)", expr)
            and re.search(r"sub\([^)]*mul\([^)]*(?:slope|beta|b)\b", expr)
        )
    )
    if is_ind_ols:
        return ("industry_ols_strip", "industry_ols_full")

    # 2. Time-series `ts_regbeta_if`
    if "ts_regbeta_if" in expr:
        lines = [ln.strip() for ln in expr.splitlines() if "=" in ln]
        beta_vars = {
            ln.split("=", 1)[0].strip()
            for ln in lines
            if "ts_regbeta_if" in ln.split("=", 1)[1]
        }
        uses_partial = False
        uses_full = False
        for ln in lines:
            _, rhs = [x.strip() for x in ln.split("=", 1)]
            if "ts_regbeta_if" in rhs:
                continue
            for bv in beta_vars:
                if not re.search(rf"\b{re.escape(bv)}\b", rhs):
                    continue
                if "sub(" in rhs:
                    if re.search(r"\b0\.\d+\b", rhs) or "clip(" in rhs:
                        uses_partial = True
                    else:
                        uses_full = True
        if uses_partial:
            return ("ts_regbeta_if_partial", "regbeta_partial_damped")
        if uses_full:
            rb_calls = expr.count("ts_regbeta_if")
            sub = "regbeta_full_double" if rb_calls >= 2 else "regbeta_full_single"
            return ("ts_regbeta_if_full", sub)
        return ("no_explicit_vol_control", "regbeta_signal_only")

    # 3. F#63398-style VoV mean-std / downside-disruption cancellation
    lines = [ln.strip() for ln in expr.splitlines() if "=" in ln]
    mean_vars: set[str] = set()
    std_vars: set[str] = set()
    for ln in lines:
        lhs, rhs = [x.strip() for x in ln.split("=", 1)]
        if re.search(r"\b(?:ts_mean|ts_decay_linear)\(", rhs) and "ts_std(" not in rhs:
            mean_vars.add(lhs)
        if re.search(r"\bts_std\(", rhs) or ("shortfall" in rhs and "ts_mean(" in rhs):
            std_vars.add(lhs)
    for ln in lines:
        _, rhs = [x.strip() for x in ln.split("=", 1)]
        if "sub(" in rhs:
            has_m = any(re.search(rf"\b{re.escape(mv)}\b", rhs) for mv in mean_vars)
            has_s = any(re.search(rf"\b{re.escape(sv)}\b", rhs) for sv in std_vars)
            if has_m and has_s:
                sub = "vov_with_mult_cap" if has_mult_capacity_scale(expr) else "vov_plain"
                return ("vov_mean_std_cancel", sub)

    # 4. No explicit vol residualization
    if has_linear_vol_bolton(expr):
        return ("no_explicit_vol_control", "linear_vol_bolton")
    return ("no_explicit_vol_control", "pure_native")


def classify_leg(field_groups: list[str]) -> str:
    gs = set(field_groups or [])
    if "intraday" in gs:
        return "Leg_C_intraday"
    if "fundamental" in gs:
        return "Leg_A_fundamental"
    return "Leg_B_zero_overlap_alpha_c"


def numeric_gate_failures(ev: dict[str, Any]) -> list[str]:
    fails: list[str] = []
    if (ev.get("rank_ic_1d") or -999.0) < GATE_RANK_IC_1D:
        fails.append("rank_ic_1d<0.015")
    if (ev.get("ir") or -999.0) < GATE_IR:
        fails.append("ir<0.80")
    if (ev.get("fitness") or -999.0) < GATE_FITNESS:
        fails.append("fitness<0.30")
    if (ev.get("margin_bps") or -999.0) < GATE_MARGIN_BPS:
        fails.append("margin_bps<10")
    if (ev.get("coverage") or 0.0) < GATE_COVERAGE:
        fails.append("coverage<0.50")
    return fails


def extract_primary_smooth_window(expr_toml: str) -> int | None:
    """Extract the largest smoothing/decay parameter from `[params]` or `ts_mean/ts_decay_linear`."""
    expr = expr_toml or ""
    param_map: dict[str, int] = {}
    in_params = False
    for ln in expr.splitlines():
        s = ln.strip()
        if s == "[params]":
            in_params = True
            continue
        if s.startswith("["):
            in_params = False
            continue
        if in_params and "=" in s:
            k, v = [x.strip() for x in s.split("=", 1)]
            if v.isdigit():
                param_map[k] = int(v)
    for key in ("smooth", "decay", "window", "hold", "horizon"):
        if key in param_map:
            return param_map[key]
    nums = [int(m) for m in re.findall(r"(?:ts_mean|ts_decay_linear)\([^,]+,\s*(\d+)\s*\)", expr)]
    if nums:
        return max(nums)
    return max(param_map.values()) if param_map else None


def detect_operator_motifs(expr_toml: str) -> list[str]:
    """Detect reusable DSL structural motifs for the Wave 4/5 operator dictionary."""
    expr = expr_toml or ""
    motifs: list[str] = []
    if re.search(r"add\(\s*0\.\d+\s*,\s*mul\(\s*0\.\d+\s*,\s*cs_rank\(\s*(?:cap|circ_cap|free_cap)", expr):
        motifs.append("mult_cap_blend_0.5_plus_0.5_rank_cap")
    if re.search(r"sqrt\(\s*cs_rank\(\s*(?:ts_mean\(\s*)?(?:cap|circ_cap|free_cap)", expr):
        motifs.append("mult_cap_sqrt_rank_cap")
    if re.search(r"safe_div\([^)]*(?:amount|mf_[^,)]+)\s*,\s*(?:circ_cap|free_cap|cap|amount)\b", expr):
        motifs.append("structural_amount_or_cap_norm")
    if "cs_ind_neutralize_industry(" in expr or "cs_ind_neutralize_subindustry(" in expr:
        motifs.append("fine_industry_neutralize")
    if "cs_ind_neutralize_sector(" in expr:
        motifs.append("sector_neutralize")
    if "clip(" in expr:
        motifs.append("bounded_clip_tail_control")
    if "min(" in expr or "sqrt(mul(" in expr:
        motifs.append("conjunctive_min_or_geom_mean")
    if "log1p(" in expr:
        motifs.append("log1p_compression")
    if "ts_decay_linear(" in expr:
        motifs.append("ts_decay_linear_smoothing")
    if "ts_corr(" in expr:
        motifs.append("ts_corr_comovement")
    if "ts_regbeta_if(" in expr:
        motifs.append("ts_regbeta_if")
    if "where(" in expr:
        motifs.append("conditional_where_mask")
    if "bench_" in expr:
        motifs.append("benchmark_relative_anchor")
    if "id_" in expr:
        motifs.append("intraday_microstructure_field")
    if re.search(r"\b(?:dv_ttm|dv_ratio|pb|ps_ttm|pe_ttm)\b", expr):
        motifs.append("valuation_yield_anchor")
    if re.search(r"\b(?:mf_buy_elg|mf_sell_elg|mf_buy_lg|mf_sell_lg|mf_main_net)", expr):
        motifs.append("elg_large_order_flow")
    return motifs


def summarize_group(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {"n": 0}
    acc = sum(1 for r in rows if r["status"] == "accepted")
    ic_ok = sum(1 for r in rows if r["rank_ic_1d"] >= GATE_RANK_IC_1D)
    ir_ok = sum(1 for r in rows if r["ir"] >= GATE_IR)
    both_ok = sum(1 for r in rows if r["rank_ic_1d"] >= GATE_RANK_IC_1D and r["ir"] >= GATE_IR)
    native_pos = sum(1 for r in rows if not r["auto_negated"])
    sweet_spot = sum(
        1
        for r in rows
        if -0.15 <= r["corr_vol"] <= 0.10 and r["corr_size"] >= 0.25 and r["corr_liq"] >= 0.05
    )
    high_liq_low_vol = sum(
        1
        for r in rows
        if r["corr_vol"] >= -0.22 and r["corr_size"] >= 0.20 and r["corr_liq"] >= 0.05
    )
    return {
        "n": n,
        "accepted": acc,
        "accepted_rate_pct": round(100.0 * acc / n, 2),
        "native_pos_rate_pct": round(100.0 * native_pos / n, 2),
        "ic1_ge_0015": ic_ok,
        "ic1_ge_0015_pct": round(100.0 * ic_ok / n, 2),
        "ir_ge_080": ir_ok,
        "ir_ge_080_pct": round(100.0 * ir_ok / n, 2),
        "both_ic1_and_ir": both_ok,
        "both_ic1_and_ir_pct": round(100.0 * both_ok / n, 2),
        "p_ic1_given_ir_pct": round(100.0 * both_ok / ir_ok, 2) if ir_ok else None,
        "sweet_spot_count": sweet_spot,
        "sweet_spot_pct": round(100.0 * sweet_spot / n, 2),
        "high_liq_low_vol_count": high_liq_low_vol,
        "high_liq_low_vol_pct": round(100.0 * high_liq_low_vol / n, 2),
        "mean_2sto": safe_mean([r["two_sided_turnover"] for r in rows]),
        "median_2sto": safe_median([r["two_sided_turnover"] for r in rows]),
        "mean_corr_vol": safe_mean([r["corr_vol"] for r in rows]),
        "median_corr_vol": safe_median([r["corr_vol"] for r in rows]),
        "mean_corr_size": safe_mean([r["corr_size"] for r in rows]),
        "median_corr_size": safe_median([r["corr_size"] for r in rows]),
        "mean_corr_liq": safe_mean([r["corr_liq"] for r in rows]),
        "median_corr_liq": safe_median([r["corr_liq"] for r in rows]),
        "mean_rank_ic_1d": safe_mean([r["rank_ic_1d"] for r in rows]),
        "median_rank_ic_1d": safe_median([r["rank_ic_1d"] for r in rows]),
        "mean_ir": safe_mean([r["ir"] for r in rows]),
        "median_ir": safe_median([r["ir"] for r in rows]),
        "mean_top5_5d": safe_mean([r["top5_ann_excess_5d"] for r in rows if r["top5_ann_excess_5d"] is not None]),
        "median_top5_5d": safe_median([r["top5_ann_excess_5d"] for r in rows if r["top5_ann_excess_5d"] is not None]),
        "mean_margin_bps": safe_mean([r["margin_bps"] for r in rows if r["margin_bps"] is not None]),
        "median_margin_bps": safe_median([r["margin_bps"] for r in rows if r["margin_bps"] is not None]),
    }


def load_three_wave_corpus(repo_root: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    w2_dump = json.loads((repo_root / "scratch" / "wave2_raw_dump.json").read_text(encoding="utf-8"))
    w3_dump = json.loads((repo_root / "scratch" / "wave3_raw_dump.json").read_text(encoding="utf-8"))

    # Build factor_id -> proposal_id attribution map from audit results where available
    fid_to_route: dict[int, int] = {}
    for w_idx, fn in (
        (1, "v2_m2_wave1_audit_result.json"),
        (2, "v2_m2_wave2_audit_result.json"),
        (3, "v2_m2_wave3_audit_result.json"),
    ):
        p = repo_root / "scratch" / fn
        if not p.exists():
            continue
        aud = json.loads(p.read_text(encoding="utf-8"))
        for r in aud.get("routes", []):
            pid = r.get("proposal_id")
            for af in r.get("accepted_factors", []):
                if isinstance(af, dict) and isinstance(af.get("id"), int):
                    fid_to_route[af["id"]] = pid

    rows: list[dict[str, Any]] = []
    seen_ids: set[int] = set()

    def _add(wave: int, item: dict[str, Any]) -> None:
        f = item["factor"]
        ev = item.get("eval") or {}
        fid = int(f["id"])
        if fid in seen_ids:
            return
        seen_ids.add(fid)
        expr = f.get("expr_toml") or ""
        vol_family, vol_subfamily = classify_vol_mechanism(expr)
        groups = sorted(f.get("field_groups") or [])
        fails = numeric_gate_failures(ev)
        rows.append(
            {
                "wave": wave,
                "id": fid,
                "name": f.get("name", ""),
                "status": f.get("status", ""),
                "proposal_id": fid_to_route.get(fid),
                "discovery_end_date": f.get("discovery_end_date"),
                "field_groups": groups,
                "leg": classify_leg(groups),
                "auto_negated": is_auto_negated(expr),
                "vol_family": vol_family,
                "vol_subfamily": vol_subfamily,
                "mult_cap": has_mult_capacity_scale(expr),
                "smooth_window": extract_primary_smooth_window(expr),
                "motifs": detect_operator_motifs(expr),
                "two_sided_turnover": float(ev["two_sided_turnover"]),
                "rank_ic_1d": float(ev["rank_ic_1d"]),
                "rank_ic_5d": float(ev.get("rank_ic_5d", 0.0)),
                "rank_ic_20d": float(ev.get("rank_ic_20d", 0.0)),
                "ir": float(ev["ir"]),
                "fitness": float(ev.get("fitness", 0.0)),
                "corr_vol": float(ev["corr_vol"]),
                "corr_size": float(ev["corr_size"]),
                "corr_liq": float(ev["corr_liq"]),
                "top5_ann_excess_5d": (
                    float(ev["top5_ann_excess_5d"]) if ev.get("top5_ann_excess_5d") is not None else None
                ),
                "margin_bps": float(ev["margin_bps"]) if ev.get("margin_bps") is not None else None,
                "coverage": float(ev.get("coverage", 0.0)),
                "numeric_gate_failures": fails,
                "passed_all_numeric_gates": len(fails) == 0,
                "expr_toml": expr,
            }
        )

    for item in w2_dump["a4_factors"]:
        fid = int(item["factor"]["id"])
        if WAVE1_ID_RANGE[0] <= fid <= WAVE1_ID_RANGE[1]:
            _add(1, item)
        elif WAVE2_ID_RANGE[0] <= fid <= WAVE2_ID_RANGE[1]:
            _add(2, item)

    for item in w3_dump["w3_factors"]:
        fid = int(item["factor"]["id"])
        if WAVE3_ID_RANGE[0] <= fid <= WAVE3_ID_RANGE[1]:
            _add(3, item)

    # Arena rejections counts across 3 waves (excluding pilot cand <= 4629)
    w1_rejs = [r for r in w2_dump["a4_rejs"] if 4630 <= int(r["candidate_id"]) <= 5007]
    w2_rejs = [r for r in w2_dump["a4_rejs"] if 5008 <= int(r["candidate_id"]) <= 5621]
    w3_rejs = [r for r in w3_dump["w3_rejs"] if 5622 <= int(r["candidate_id"]) <= 6335]

    corpus_meta = {
        "total_generated_candidates": 960 + 1600 + 1600,
        "wave_generated": {1: 960, 2: 1600, 3: 1600},
        "evaluated_total": len(rows),
        "accepted_total": sum(1 for r in rows if r["status"] == "accepted"),
        "rejf_total": sum(1 for r in rows if r["status"] == "rejected"),
        "arena_rejections_total": len(w1_rejs) + len(w2_rejs) + len(w3_rejs),
        "arena_rejections_by_wave": {1: len(w1_rejs), 2: len(w2_rejs), 3: len(w3_rejs)},
        "pre_eval_filtered_total": (960 + 1600 + 1600) - len(rows) - (len(w1_rejs) + len(w2_rejs) + len(w3_rejs)),
        "all_in_sample_2024_12_31": all(r["discovery_end_date"] == "2024-12-31" for r in rows),
    }
    return rows, corpus_meta


def run_forensics(repo_root: Path) -> dict[str, Any]:
    rows, corpus_meta = load_three_wave_corpus(repo_root)
    assert corpus_meta["evaluated_total"] == 2161, f"Expected 2161 evaluated factors, got {corpus_meta['evaluated_total']}"
    assert corpus_meta["accepted_total"] == 90
    assert corpus_meta["rejf_total"] == 2071
    assert corpus_meta["all_in_sample_2024_12_31"] is True

    # ------------------------------------------------------------------
    # 1. 2sTO Bin x Pass Rate Curve
    # ------------------------------------------------------------------
    turnover_bins_overall: list[dict[str, Any]] = []
    turnover_bins_by_wave: dict[int, list[dict[str, Any]]] = {1: [], 2: [], 3: []}
    turnover_bins_native_pos: list[dict[str, Any]] = []

    def _in_bin(val: float, lo: float, hi: float, inclusive_hi: bool) -> bool:
        return (lo <= val <= hi) if inclusive_hi else (lo <= val < hi)

    for label, lo, hi, inc in TURNOVER_BINS:
        sub = [r for r in rows if _in_bin(r["two_sided_turnover"], lo, hi, inc)]
        turnover_bins_overall.append({"bin": label, **summarize_group(sub)})
        sub_pos = [r for r in sub if not r["auto_negated"]]
        turnover_bins_native_pos.append({"bin": label, **summarize_group(sub_pos)})
        for w in (1, 2, 3):
            sub_w = [r for r in sub if r["wave"] == w]
            turnover_bins_by_wave[w].append({"bin": label, **summarize_group(sub_w)})

    over_025 = [r for r in rows if r["two_sided_turnover"] > 0.25]
    under_006 = [r for r in rows if r["two_sided_turnover"] < 0.06]
    mid_006_025 = [r for r in rows if 0.06 <= r["two_sided_turnover"] <= 0.25]

    # ------------------------------------------------------------------
    # 2. Vol-Control Operator Family Efficiency + Operator Dictionary
    # ------------------------------------------------------------------
    family_order = [
        "no_explicit_vol_control",
        "ts_regbeta_if_partial",
        "ts_regbeta_if_full",
        "industry_ols_strip",
        "vov_mean_std_cancel",
    ]
    vol_family_table = [
        {"family": fam, **summarize_group([r for r in rows if r["vol_family"] == fam])}
        for fam in family_order
    ]
    subfamilies = sorted({r["vol_subfamily"] for r in rows})
    vol_subfamily_table = [
        {"subfamily": sf, **summarize_group([r for r in rows if r["vol_subfamily"] == sf])}
        for sf in subfamilies
    ]

    # Native-positive operator motif dictionary (measuring lift on native-positive factors)
    native_rows = [r for r in rows if not r["auto_negated"]]
    motif_stats: list[dict[str, Any]] = []
    all_motifs = sorted({m for r in native_rows for m in r["motifs"]})
    for m in all_motifs:
        sub = [r for r in native_rows if m in r["motifs"]]
        if len(sub) < 10:
            continue
        motif_stats.append({"motif": m, **summarize_group(sub)})
    motif_stats.sort(key=lambda x: (-(x.get("high_liq_low_vol_pct") or 0.0), -(x.get("median_ir") or -9.0)))

    # ------------------------------------------------------------------
    # 3. High-Value RejF Hidden Gems & Saturated Slow-Turnover Clusters
    # ------------------------------------------------------------------
    rejf_rows = [r for r in rows if r["status"] == "rejected"]
    strict_gems = [
        r
        for r in rejf_rows
        if r["corr_vol"] >= -0.15 and r["corr_size"] >= 0.20 and r["corr_liq"] >= 0.05 and r["ir"] >= 0.90
    ]
    strict_gems.sort(key=lambda r: (-r["ir"], -r["corr_liq"]))

    # Also capture near-gem native-positive non-fundamental (Leg B & Leg C) with cvol >= -0.22 & csz >= 0.20 & cliq >= 0.05 & IR >= 0.85
    leg_bc_gems = [
        r
        for r in rejf_rows
        if r["leg"] != "Leg_A_fundamental"
        and r["corr_vol"] >= -0.22
        and r["corr_size"] >= 0.20
        and r["corr_liq"] >= 0.05
        and r["ir"] >= 0.85
    ]
    leg_bc_gems.sort(key=lambda r: (-r["ir"], -r["corr_liq"]))

    # RejF that passed ALL 5 numeric gates (dedup/correlation rejected!)
    dedup_rejected = [r for r in rejf_rows if r["passed_all_numeric_gates"]]
    dedup_rejected.sort(key=lambda r: (-r["ir"], -r["rank_ic_1d"]))

    # Saturated slow-turnover clusters (2sTO < 0.04) grouped by (leg, field_groups_sig)
    slow_rows = [r for r in rows if r["two_sided_turnover"] < 0.04]
    cluster_buckets: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in slow_rows:
        fg_sig = "+".join(g for g in r["field_groups"] if g != "industry") or "industry_only"
        cluster_buckets[(r["leg"], fg_sig)].append(r)
    saturated_clusters = []
    for (leg, fg_sig), sub in sorted(cluster_buckets.items(), key=lambda kv: -len(kv[1])):
        if len(sub) < 20:
            continue
        dedup_cnt = sum(1 for r in sub if r["status"] == "rejected" and r["passed_all_numeric_gates"])
        acc_cnt = sum(1 for r in sub if r["status"] == "accepted")
        saturated_clusters.append(
            {
                "leg": leg,
                "field_groups_sig": fg_sig,
                "n_slow_lt_004": len(sub),
                "accepted": acc_cnt,
                "dedup_rejected": dedup_cnt,
                "dedup_collision_rate_pct": round(100.0 * dedup_cnt / max(acc_cnt + dedup_cnt, 1), 1),
                "median_2sto": safe_median([r["two_sided_turnover"] for r in sub]),
                "median_corr_vol": safe_median([r["corr_vol"] for r in sub]),
                "median_corr_size": safe_median([r["corr_size"] for r in sub]),
                "median_corr_liq": safe_median([r["corr_liq"] for r in sub]),
                "median_ir": safe_median([r["ir"] for r in sub]),
            }
        )

    def _compact_gem(r: dict[str, Any]) -> dict[str, Any]:
        return {
            "wave": r["wave"],
            "id": r["id"],
            "name": r["name"],
            "leg": r["leg"],
            "field_groups": r["field_groups"],
            "vol_family": r["vol_family"],
            "auto_negated": r["auto_negated"],
            "smooth_window": r["smooth_window"],
            "corr_vol": round(r["corr_vol"], 4),
            "corr_size": round(r["corr_size"], 4),
            "corr_liq": round(r["corr_liq"], 4),
            "two_sided_turnover": round(r["two_sided_turnover"], 4),
            "rank_ic_1d": round(r["rank_ic_1d"], 4),
            "rank_ic_5d": round(r["rank_ic_5d"], 4),
            "rank_ic_20d": round(r["rank_ic_20d"], 4),
            "ir": round(r["ir"], 3),
            "fitness": round(r["fitness"], 3),
            "top5_ann_excess_5d": round(r["top5_ann_excess_5d"], 4) if r["top5_ann_excess_5d"] is not None else None,
            "margin_bps": round(r["margin_bps"], 1) if r["margin_bps"] is not None else None,
            "numeric_gate_failures": r["numeric_gate_failures"],
        }

    gem_failure_counts = Counter(
        "+".join(r["numeric_gate_failures"]) if r["numeric_gate_failures"] else "PASSED_ALL_NUMERIC_DEDUP"
        for r in strict_gems
    )
    gem_wave_counts = Counter(r["wave"] for r in strict_gems)
    gem_leg_counts = Counter(r["leg"] for r in strict_gems)

    return {
        "corpus": corpus_meta,
        "analysis_1_turnover_bins": {
            "overall": turnover_bins_overall,
            "native_positive_only": turnover_bins_native_pos,
            "by_wave": turnover_bins_by_wave,
            "over_025_summary": summarize_group(over_025),
            "under_006_summary": summarize_group(under_006),
            "mid_006_025_summary": summarize_group(mid_006_025),
        },
        "analysis_2_vol_control_families": {
            "primary_families": vol_family_table,
            "subfamilies": vol_subfamily_table,
            "native_positive_motif_dictionary": motif_stats,
        },
        "analysis_3_rejf_gems_and_saturation": {
            "strict_gem_criteria": "RejF & corr_vol >= -0.15 & corr_size >= +0.20 & corr_liq >= +0.05 & IR >= 0.90",
            "strict_gems_count": len(strict_gems),
            "strict_gems_by_wave": dict(sorted(gem_wave_counts.items())),
            "strict_gems_by_leg": dict(sorted(gem_leg_counts.items())),
            "strict_gems_failure_reasons": dict(gem_failure_counts.most_common()),
            "strict_gems_top30": [_compact_gem(r) for r in strict_gems[:30]],
            "strict_gems_non_fundamental_all": [
                _compact_gem(r) for r in strict_gems if r["leg"] != "Leg_A_fundamental"
            ],
            "leg_bc_extended_gems_count": len(leg_bc_gems),
            "leg_bc_extended_gems": [_compact_gem(r) for r in leg_bc_gems],
            "dedup_rejected_passed_all_numeric_count": len(dedup_rejected),
            "dedup_rejected_by_wave": dict(sorted(Counter(r["wave"] for r in dedup_rejected).items())),
            "dedup_rejected_top20": [_compact_gem(r) for r in dedup_rejected[:20]],
            "saturated_slow_turnover_clusters_lt_004": saturated_clusters,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Offline 3-wave M2 forensics analyzer (zero qworker).")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("scratch/m2_3wave_forensics_summary.json"),
        help="Path to write structured JSON summary.",
    )
    args = parser.parse_args()
    repo_root = Path(__file__).resolve().parents[1]
    summary = run_forensics(repo_root)
    out_path = args.out if args.out.is_absolute() else repo_root / args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Print compact console summary
    c = summary["corpus"]
    print(
        f"CORPUS: {c['total_generated_candidates']} generated -> "
        f"{c['accepted_total']} Acc + {c['rejf_total']} RejF ({c['evaluated_total']} eval) "
        f"+ {c['arena_rejections_total']} RejA + {c['pre_eval_filtered_total']} pre-filtered"
    )
    print("\n=== [1] 2sTO BIN x PASS RATE (ALL 2,161 EVALUATED) ===")
    for b in summary["analysis_1_turnover_bins"]["overall"]:
        print(
            f"  {b['bin']:13s} n={b['n']:4d} acc={b['accepted']:2d} ({b['accepted_rate_pct']:4.1f}%) "
            f"ic1>=.015={b['ic1_ge_0015_pct']:5.1f}% ir>=.80={b['ir_ge_080_pct']:5.1f}% "
            f"both={b['both_ic1_and_ir_pct']:5.1f}% P(ic1|ir)={b['p_ic1_given_ir_pct']!s:>5s}% "
            f"cvol={b['mean_corr_vol']:+.3f} cliq={b['mean_corr_liq']:+.3f} csz={b['mean_corr_size']:+.3f}"
        )
    print("\n=== [2] VOL-CONTROL OPERATOR FAMILIES ===")
    for f in summary["analysis_2_vol_control_families"]["primary_families"]:
        print(
            f"  {f['family']:24s} n={f['n']:4d} acc={f['accepted']:2d} ({f['accepted_rate_pct']:4.1f}%) "
            f"cvol={f['median_corr_vol']:+.3f} csz={f['median_corr_size']:+.3f} cliq={f['median_corr_liq']:+.3f} "
            f"ic1={f['median_rank_ic_1d']:+.4f} IR={f['median_ir']:+.3f} Top5={f['median_top5_5d']*100:+.2f}%"
        )
    print("\n=== [3] REJF GEMS & SATURATION ===")
    a3 = summary["analysis_3_rejf_gems_and_saturation"]
    print(
        f"  Strict RejF gems: {a3['strict_gems_count']} | by_wave={a3['strict_gems_by_wave']} "
        f"| by_leg={a3['strict_gems_by_leg']}"
    )
    print(f"  Strict gem failure reasons: {a3['strict_gems_failure_reasons']}")
    print(f"  Dedup-rejected (passed ALL 5 numeric gates): {a3['dedup_rejected_passed_all_numeric_count']} by_wave={a3['dedup_rejected_by_wave']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
