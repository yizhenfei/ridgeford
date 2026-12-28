"""100% offline empirical ROC calibration for Arena 5 (`cn_a_sector_size_5d_2018_2024`).

Reads local strictly in-sample (`discovery_end_date == "2024-12-31"`) Arena 4 dumps:
- `scratch/wave2_raw_dump.json` (Pilot `7` + Wave 1 `563` + Wave 2 `864`)
- `scratch/wave3_raw_dump.json` (Wave 3 `734`)
Total corpus: `2,168` evaluated factors (`92` Accepted + `2,076` RejF, including `96`
high-liquidity near-zero-vol RejF hidden gems and `929` 7-year negative-IR noise factors).

Performs:
1. Exact sample-size, wave breakdown, in-sample cutoff (`<= 2024-12-31`), and 11-metric
   field-completeness verification.
2. Single-dimension quantile profiling (`min / P10 / P25 / P50 / P75 / P90 / max`) across
   positive groups (`96` gems, `92` Accepted, `32` native-positive Accepted, and 3 clean
   legs A/B/C) and negative noise groups (`929` 7-year `IR <= 0` noise, `1,839` low-quality
   `RejF` with `IR < 0.80` or `margin_bps < 10`).
3. Joint 5-dimensional ROC grid scan over
   `min_rank_ic_5d x min_rank_ic_ir_5d x min_margin_bps x max_two_sided_turnover x min_rank_autocorr_1d`
   both WITHOUT and WITH the baseline `IR >= 0.80` portfolio gate (plus a pure IC/ICIR
   ablation without `min_margin_bps` quantifying the FS#84 negative-IR flood mechanism).
4. Verification of the unique empirical recommended Arena 5 gate package and ±1-step
   plateau sensitivity check across all 5 dimensions.

ZERO `qworker` calls, ZERO `qsuite` CLI invocations, ZERO writes to `.qsuite.toml`,
ZERO access to Arena 1/3 or `> 2024-12-31` data.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/calibrate_arena5_5d_gates.py \\
        --out scratch/arena5_5d_gate_calibration.json
"""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

IN_SAMPLE_CUTOFF = "2024-12-31"
PILOT_MAX_ID = 66305
WAVE1_MAX_ID = 66873
WAVE2_MAX_ID = 67745
WAVE3_MAX_ID = 68484

# Annualization multiplier for 5d non-overlapping Rank ICIR (242 trading days / 5)
RANK_ICIR_5D_ANN_FACTOR = math.sqrt(242.0 / 5.0)

REQUIRED_EVAL_METRICS: tuple[str, ...] = (
    "rank_ic_5d",
    "rank_ic_ir_5d",
    "margin_bps",
    "two_sided_turnover",
    "rank_autocorr_1d",
    "ir",
    "fitness",
    "corr_vol",
    "corr_size",
    "corr_liq",
    "top5_ann_excess_5d",
)

QUANTILE_PROBS: tuple[int, ...] = (0, 10, 25, 50, 75, 90, 100)
QUANTILE_LABELS: tuple[str, ...] = ("min", "P10", "P25", "P50", "P75", "P90", "max")

# Hard acceptance targets from PM calibration brief
TARGET_GEM_RECALL_MIN = 0.85
TARGET_NEG_IR_BLOCK_MIN = 0.95

# Baseline Arena portfolio quality gates (existing QSuite defaults)
BASE_GATE_IR = 0.80
BASE_GATE_FITNESS = 0.30
BASE_GATE_COVERAGE = 0.50


@dataclass(frozen=True)
class Arena5GateConfig:
    """Candidate 5d primary admission gate package for `cn_a_sector_size_5d_2018_2024`."""

    min_rank_ic_5d: float
    min_rank_ic_ir_5d: float
    min_margin_bps: float
    max_two_sided_turnover: float
    min_rank_autocorr_1d: float
    min_ir: float | None = None
    min_fitness: float | None = None
    min_coverage: float | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["equiv_min_rank_ic_ir_ann_5d"] = round(
            self.min_rank_ic_ir_5d * RANK_ICIR_5D_ANN_FACTOR, 3
        )
        return d


# Unique empirical recommended 5d gate package (flat-plateau center)
RECOMMENDED_ARENA5_GATES = Arena5GateConfig(
    min_rank_ic_5d=0.009,
    min_rank_ic_ir_5d=0.22,
    min_margin_bps=15.0,
    max_two_sided_turnover=0.25,
    min_rank_autocorr_1d=0.80,
)

# Same recommended 5d gate package stacked with QSuite's baseline portfolio gates
RECOMMENDED_ARENA5_GATES_WITH_BASE_IR = Arena5GateConfig(
    min_rank_ic_5d=0.009,
    min_rank_ic_ir_5d=0.22,
    min_margin_bps=15.0,
    max_two_sided_turnover=0.25,
    min_rank_autocorr_1d=0.80,
    min_ir=BASE_GATE_IR,
    min_fitness=BASE_GATE_FITNESS,
    min_coverage=BASE_GATE_COVERAGE,
)

# ±1-step drift increments for flat-plateau robustness verification
PLATEAU_DRIFT_STEPS: dict[str, float] = {
    "min_rank_ic_5d": 0.001,
    "min_rank_ic_ir_5d": 0.02,
    "min_margin_bps": 5.0,
    "max_two_sided_turnover": 0.05,
    "min_rank_autocorr_1d": 0.05,
}

# Joint ROC scan grid
GRID_MIN_RANK_IC_5D: tuple[float, ...] = (0.006, 0.008, 0.009, 0.010, 0.011, 0.012, 0.015)
GRID_MIN_RANK_IC_IR_5D: tuple[float, ...] = (0.18, 0.20, 0.22, 0.25, 0.28, 0.30, 0.35)
GRID_MIN_MARGIN_BPS: tuple[float, ...] = (0.0, 10.0, 15.0, 20.0, 25.0, 30.0)
GRID_MAX_2STO: tuple[float, ...] = (0.15, 0.20, 0.25, 0.30, 0.35)
GRID_MIN_AUTOCORR_1D: tuple[float, ...] = (0.75, 0.80, 0.85, 0.90)


def is_auto_negated(expr_toml: str) -> bool:
    """Return True if factor expression output was auto-negated (`output = '-(...)'`)."""
    return bool(re.search(r'output\s*=\s*["\']-\(', expr_toml or ""))


def classify_leg(field_groups: list[str]) -> str:
    """Classify factor into one of the three orthogonal v2-M2 legs."""
    gs = set(field_groups or [])
    if "intraday" in gs:
        return "Leg_C_intraday"
    if "fundamental" in gs:
        return "Leg_A_fundamental"
    return "Leg_B_zero_overlap_alpha_c"


def classify_wave(factor_id: int) -> str:
    if factor_id <= PILOT_MAX_ID:
        return "pilot"
    if factor_id <= WAVE1_MAX_ID:
        return "wave1"
    if factor_id <= WAVE2_MAX_ID:
        return "wave2"
    return "wave3"


def load_arena4_full_corpus(repo_root: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Load all 2,168 strictly in-sample Arena 4 evaluated factors (Pilot + Wave 1..3)."""
    w2_path = repo_root / "scratch" / "wave2_raw_dump.json"
    w3_path = repo_root / "scratch" / "wave3_raw_dump.json"
    if not w2_path.exists() or not w3_path.exists():
        raise FileNotFoundError(
            f"Missing local Arena 4 dumps: expected {w2_path} and {w3_path}"
        )

    w2_dump = json.loads(w2_path.read_text(encoding="utf-8"))
    w3_dump = json.loads(w3_path.read_text(encoding="utf-8"))

    seen: dict[int, dict[str, Any]] = {}
    for item in w2_dump["a4_factors"] + w3_dump["w3_factors"]:
        fid = int(item["factor"]["id"])
        if fid not in seen:
            seen[fid] = item

    rows: list[dict[str, Any]] = []
    missing_counts: Counter[str] = Counter()
    dates_observed: Counter[str] = Counter()
    wave_status_counts: Counter[tuple[str, str]] = Counter()

    for fid in sorted(seen):
        item = seen[fid]
        f = item["factor"]
        ev = item.get("eval") or {}

        disc_end = f.get("discovery_end_date")
        if disc_end != IN_SAMPLE_CUTOFF:
            raise ValueError(
                f"In-sample guard violation on factor id={fid}: "
                f"discovery_end_date={disc_end!r} != {IN_SAMPLE_CUTOFF!r}"
            )
        eval_end = ev.get("end_date")
        if isinstance(eval_end, str) and eval_end > IN_SAMPLE_CUTOFF:
            raise ValueError(
                f"In-sample guard violation on factor id={fid}: "
                f"eval.end_date={eval_end!r} > {IN_SAMPLE_CUTOFF!r}"
            )
        dates_observed[disc_end] += 1

        for metric in REQUIRED_EVAL_METRICS:
            val = ev.get(metric)
            if val is None or (isinstance(val, float) and math.isnan(val)):
                missing_counts[metric] += 1

        wave = classify_wave(fid)
        status = str(f.get("status", ""))
        wave_status_counts[(wave, status)] += 1
        expr = str(f.get("expr_toml") or "")
        groups = sorted(f.get("field_groups") or [])

        rows.append(
            {
                "id": fid,
                "name": str(f.get("name", "")),
                "wave": wave,
                "status": status,
                "discovery_end_date": disc_end,
                "field_groups": groups,
                "leg": classify_leg(groups),
                "auto_negated": is_auto_negated(expr),
                "rank_ic_1d": float(ev["rank_ic_1d"]),
                "rank_ic_5d": float(ev["rank_ic_5d"]),
                "rank_ic_ir_5d": float(ev["rank_ic_ir_5d"]),
                "rank_ic_ir_ann_5d": float(ev["rank_ic_ir_ann_5d"]),
                "rank_ic_20d": float(ev["rank_ic_20d"]),
                "margin_bps": float(ev["margin_bps"]),
                "two_sided_turnover": float(ev["two_sided_turnover"]),
                "rank_autocorr_1d": float(ev["rank_autocorr_1d"]),
                "ir": float(ev["ir"]),
                "fitness": float(ev["fitness"]),
                "corr_vol": float(ev["corr_vol"]),
                "corr_size": float(ev["corr_size"]),
                "corr_liq": float(ev["corr_liq"]),
                "top5_ann_excess_5d": float(ev["top5_ann_excess_5d"]),
                "coverage": float(ev["coverage"]),
            }
        )

    wave_breakdown: dict[str, dict[str, int]] = {}
    for w in ("pilot", "wave1", "wave2", "wave3"):
        acc = wave_status_counts[(w, "accepted")]
        rej = wave_status_counts[(w, "rejected")]
        wave_breakdown[w] = {"total": acc + rej, "accepted": acc, "rejected": rej}

    meta = {
        "total_factors": len(rows),
        "accepted_total": sum(1 for r in rows if r["status"] == "accepted"),
        "rejected_total": sum(1 for r in rows if r["status"] == "rejected"),
        "wave_breakdown": wave_breakdown,
        "discovery_end_dates": dict(dates_observed),
        "all_in_sample_2024_12_31": (
            len(dates_observed) == 1 and IN_SAMPLE_CUTOFF in dates_observed
        ),
        "required_metrics_checked": list(REQUIRED_EVAL_METRICS),
        "missing_metric_counts": {m: missing_counts[m] for m in REQUIRED_EVAL_METRICS},
        "all_required_metrics_complete": all(
            missing_counts[m] == 0 for m in REQUIRED_EVAL_METRICS
        ),
    }
    return rows, meta


def partition_cohorts(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Partition Arena 4 factors into exact positive and negative calibration cohorts."""
    gems_96 = [
        r
        for r in rows
        if r["status"] == "rejected"
        and r["corr_vol"] >= -0.15
        and r["corr_size"] >= 0.20
        and r["corr_liq"] >= 0.05
        and r["ir"] >= 0.90
    ]
    accepted_all = [r for r in rows if r["status"] == "accepted"]
    accepted_native_pos = [r for r in accepted_all if not r["auto_negated"]]
    neg_ir_noise = [r for r in rows if r["ir"] <= 0.0]
    low_qual_rejf = [
        r
        for r in rows
        if r["status"] == "rejected" and (r["ir"] < 0.80 or r["margin_bps"] < 10.0)
    ]
    high_ir_other_rejf = [
        r
        for r in rows
        if r["status"] == "rejected"
        and r["ir"] >= 0.80
        and r["margin_bps"] >= 10.0
        and r not in gems_96
    ]
    return {
        "gems_96": gems_96,
        "gems_leg_a": [r for r in gems_96 if r["leg"] == "Leg_A_fundamental"],
        "gems_leg_b": [r for r in gems_96 if r["leg"] == "Leg_B_zero_overlap_alpha_c"],
        "gems_leg_c": [r for r in gems_96 if r["leg"] == "Leg_C_intraday"],
        "accepted_all": accepted_all,
        "accepted_native_pos": accepted_native_pos,
        "neg_ir_noise": neg_ir_noise,
        "low_qual_rejf": low_qual_rejf,
        "high_ir_other_rejf": high_ir_other_rejf,
    }


def passes_gate(row: dict[str, Any], cfg: Arena5GateConfig) -> bool:
    """Return True if a single evaluated factor passes all thresholds in `cfg`."""
    if row["rank_ic_5d"] < cfg.min_rank_ic_5d:
        return False
    if row["rank_ic_ir_5d"] < cfg.min_rank_ic_ir_5d:
        return False
    if row["margin_bps"] < cfg.min_margin_bps:
        return False
    if row["two_sided_turnover"] > cfg.max_two_sided_turnover:
        return False
    if row["rank_autocorr_1d"] < cfg.min_rank_autocorr_1d:
        return False
    if cfg.min_ir is not None and row["ir"] < cfg.min_ir:
        return False
    if cfg.min_fitness is not None and row["fitness"] < cfg.min_fitness:
        return False
    return not (cfg.min_coverage is not None and row["coverage"] < cfg.min_coverage)


def _rate(hits: int, total: int) -> float:
    return round(hits / total, 6) if total > 0 else 0.0


def evaluate_gate_config(
    rows: list[dict[str, Any]],
    cohorts: dict[str, list[dict[str, Any]]],
    cfg: Arena5GateConfig,
) -> dict[str, Any]:
    """Evaluate a candidate Arena 5 gate package across all positive and negative cohorts."""
    gems = cohorts["gems_96"]
    leg_a = cohorts["gems_leg_a"]
    leg_b = cohorts["gems_leg_b"]
    leg_c = cohorts["gems_leg_c"]
    acc_all = cohorts["accepted_all"]
    acc_pos = cohorts["accepted_native_pos"]
    neg_ir = cohorts["neg_ir_noise"]
    low_q = cohorts["low_qual_rejf"]

    gem_hits = sum(1 for r in gems if passes_gate(r, cfg))
    leg_a_hits = sum(1 for r in leg_a if passes_gate(r, cfg))
    leg_b_hits = sum(1 for r in leg_b if passes_gate(r, cfg))
    leg_c_hits = sum(1 for r in leg_c if passes_gate(r, cfg))
    acc_all_hits = sum(1 for r in acc_all if passes_gate(r, cfg))
    acc_pos_hits = sum(1 for r in acc_pos if passes_gate(r, cfg))
    neg_ir_leaks = sum(1 for r in neg_ir if passes_gate(r, cfg))
    low_q_leaks = sum(1 for r in low_q if passes_gate(r, cfg))
    total_admitted = sum(1 for r in rows if passes_gate(r, cfg))

    gem_recall = _rate(gem_hits, len(gems))
    neg_ir_block = _rate(len(neg_ir) - neg_ir_leaks, len(neg_ir))
    low_q_block = _rate(len(low_q) - low_q_leaks, len(low_q))
    acc_all_retention = _rate(acc_all_hits, len(acc_all))
    acc_pos_retention = _rate(acc_pos_hits, len(acc_pos))

    # Positive union: 96 gems + 92 Accepted (188 target positives)
    pos_union_hits = gem_hits + acc_all_hits
    pos_union_total = len(gems) + len(acc_all)
    pos_union_recall = _rate(pos_union_hits, pos_union_total)
    pos_union_precision = _rate(pos_union_hits, total_admitted)
    f1_union = (
        round(
            2.0 * pos_union_precision * pos_union_recall / (pos_union_precision + pos_union_recall),
            6,
        )
        if (pos_union_precision + pos_union_recall) > 0
        else 0.0
    )

    return {
        "config": cfg.to_dict(),
        "total_admitted": total_admitted,
        "total_admitted_rate": _rate(total_admitted, len(rows)),
        "gems_96_hits": gem_hits,
        "gems_96_total": len(gems),
        "gems_96_recall": gem_recall,
        "gems_leg_a_hits": leg_a_hits,
        "gems_leg_a_recall": _rate(leg_a_hits, len(leg_a)),
        "gems_leg_b_hits": leg_b_hits,
        "gems_leg_b_recall": _rate(leg_b_hits, len(leg_b)),
        "gems_leg_c_hits": leg_c_hits,
        "gems_leg_c_recall": _rate(leg_c_hits, len(leg_c)),
        "accepted_all_hits": acc_all_hits,
        "accepted_all_total": len(acc_all),
        "accepted_all_retention": acc_all_retention,
        "accepted_native_pos_hits": acc_pos_hits,
        "accepted_native_pos_total": len(acc_pos),
        "accepted_native_pos_retention": acc_pos_retention,
        "neg_ir_leaks": neg_ir_leaks,
        "neg_ir_total": len(neg_ir),
        "neg_ir_interception": neg_ir_block,
        "low_qual_rejf_leaks": low_q_leaks,
        "low_qual_rejf_total": len(low_q),
        "low_qual_rejf_interception": low_q_block,
        "pos_union_hits": pos_union_hits,
        "pos_union_total": pos_union_total,
        "pos_union_recall": pos_union_recall,
        "pos_union_precision": pos_union_precision,
        "pos_union_f1": f1_union,
        "meets_hard_targets": (
            gem_recall >= TARGET_GEM_RECALL_MIN and neg_ir_block >= TARGET_NEG_IR_BLOCK_MIN
        ),
    }


def compute_quantile_profiles(
    cohorts: dict[str, list[dict[str, Any]]],
) -> dict[str, dict[str, dict[str, float]]]:
    """Compute single-dimension quantile distributions (`min/P10/P25/P50/P75/P90/max`)."""
    profile_cohorts = (
        "gems_96",
        "gems_leg_a",
        "gems_leg_b",
        "gems_leg_c",
        "accepted_all",
        "accepted_native_pos",
        "neg_ir_noise",
        "low_qual_rejf",
    )
    metrics = (
        "rank_ic_5d",
        "rank_ic_ir_5d",
        "rank_ic_ir_ann_5d",
        "margin_bps",
        "two_sided_turnover",
        "rank_autocorr_1d",
        "ir",
        "fitness",
        "top5_ann_excess_5d",
    )
    out: dict[str, dict[str, dict[str, float]]] = {}
    for cname in profile_cohorts:
        grp = cohorts[cname]
        out[cname] = {}
        for m in metrics:
            arr = np.array([r[m] for r in grp], dtype=float)
            qs = np.percentile(arr, QUANTILE_PROBS)
            out[cname][m] = {
                lbl: round(float(val), 6) for lbl, val in zip(QUANTILE_LABELS, qs, strict=True)
            }
    return out


def compute_single_dim_sensitivity(
    rows: list[dict[str, Any]],
    cohorts: dict[str, list[dict[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    """Single-dimension threshold sweep (isolating each gate's marginal screening power)."""
    sweeps: dict[str, list[tuple[str, float]]] = {
        "min_rank_ic_5d": [
            ("rank_ic_5d", v) for v in (0.005, 0.008, 0.009, 0.010, 0.011, 0.012, 0.015, 0.020)
        ],
        "min_rank_ic_ir_5d": [
            ("rank_ic_ir_5d", v) for v in (0.15, 0.18, 0.20, 0.22, 0.25, 0.28, 0.30, 0.35)
        ],
        "min_margin_bps": [
            ("margin_bps", v) for v in (-5.0, 0.0, 0.5, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0)
        ],
        "max_two_sided_turnover": [
            ("two_sided_turnover", v) for v in (0.10, 0.15, 0.20, 0.25, 0.30, 0.35)
        ],
        "min_rank_autocorr_1d": [
            ("rank_autocorr_1d", v) for v in (0.75, 0.80, 0.85, 0.90, 0.95, 0.98)
        ],
    }

    result: dict[str, list[dict[str, Any]]] = {}
    for gate_name, pairs in sweeps.items():
        entries: list[dict[str, Any]] = []
        is_upper = gate_name.startswith("max_")
        for field, thr in pairs:
            def _pass(r: dict[str, Any], f: str = field, t: float = thr, up: bool = is_upper) -> bool:
                return r[f] <= t if up else r[f] >= t

            g_hit = sum(1 for r in cohorts["gems_96"] if _pass(r))
            a_hit = sum(1 for r in cohorts["accepted_all"] if _pass(r))
            ap_hit = sum(1 for r in cohorts["accepted_native_pos"] if _pass(r))
            n_leak = sum(1 for r in cohorts["neg_ir_noise"] if _pass(r))
            lq_leak = sum(1 for r in cohorts["low_qual_rejf"] if _pass(r))
            entries.append(
                {
                    "threshold": thr,
                    "gems_96_recall": _rate(g_hit, len(cohorts["gems_96"])),
                    "gems_96_hits": g_hit,
                    "accepted_all_retention": _rate(a_hit, len(cohorts["accepted_all"])),
                    "accepted_native_pos_retention": _rate(
                        ap_hit, len(cohorts["accepted_native_pos"])
                    ),
                    "neg_ir_interception": _rate(
                        len(cohorts["neg_ir_noise"]) - n_leak, len(cohorts["neg_ir_noise"])
                    ),
                    "neg_ir_leaks": n_leak,
                    "low_qual_rejf_interception": _rate(
                        len(cohorts["low_qual_rejf"]) - lq_leak, len(cohorts["low_qual_rejf"])
                    ),
                }
            )
        result[gate_name] = entries
    return result


def run_ic_only_ablation(
    rows: list[dict[str, Any]],
    cohorts: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Quantify FS#84 negative-IR noise leakage if gating ONLY on `(rank_ic_5d, rank_ic_ir_5d)`."""
    out: list[dict[str, Any]] = []
    for ic5 in (0.008, 0.009, 0.010, 0.012, 0.015):
        for icir5 in (0.20, 0.22, 0.25, 0.28, 0.30):
            cfg = Arena5GateConfig(
                min_rank_ic_5d=ic5,
                min_rank_ic_ir_5d=icir5,
                min_margin_bps=-9999.0,
                max_two_sided_turnover=1.0,
                min_rank_autocorr_1d=-1.0,
            )
            ev = evaluate_gate_config(rows, cohorts, cfg)
            out.append(
                {
                    "min_rank_ic_5d": ic5,
                    "min_rank_ic_ir_5d": icir5,
                    "gems_96_recall": ev["gems_96_recall"],
                    "gems_96_hits": ev["gems_96_hits"],
                    "accepted_all_retention": ev["accepted_all_retention"],
                    "neg_ir_interception": ev["neg_ir_interception"],
                    "neg_ir_leaks": ev["neg_ir_leaks"],
                    "low_qual_rejf_interception": ev["low_qual_rejf_interception"],
                    "meets_hard_targets": ev["meets_hard_targets"],
                }
            )
    return out


def run_roc_grid_scan(
    rows: list[dict[str, Any]],
    cohorts: dict[str, list[dict[str, Any]]],
    *,
    require_base_ir: bool,
) -> dict[str, Any]:
    """Scan the full 5D gate grid and extract Pareto ROC frontier points."""
    # Pre-extract numpy arrays for fast vectorized grid evaluation
    n = len(rows)
    ic5_arr = np.array([r["rank_ic_5d"] for r in rows], dtype=float)
    icir5_arr = np.array([r["rank_ic_ir_5d"] for r in rows], dtype=float)
    mbps_arr = np.array([r["margin_bps"] for r in rows], dtype=float)
    to_arr = np.array([r["two_sided_turnover"] for r in rows], dtype=float)
    ac1_arr = np.array([r["rank_autocorr_1d"] for r in rows], dtype=float)
    ir_arr = np.array([r["ir"] for r in rows], dtype=float)

    gem_ids = {r["id"] for r in cohorts["gems_96"]}
    acc_ids = {r["id"] for r in cohorts["accepted_all"]}
    acc_pos_ids = {r["id"] for r in cohorts["accepted_native_pos"]}
    neg_ids = {r["id"] for r in cohorts["neg_ir_noise"]}
    lq_ids = {r["id"] for r in cohorts["low_qual_rejf"]}
    leg_c_ids = {r["id"] for r in cohorts["gems_leg_c"]}

    is_gem = np.array([r["id"] in gem_ids for r in rows], dtype=bool)
    is_acc = np.array([r["id"] in acc_ids for r in rows], dtype=bool)
    is_acc_pos = np.array([r["id"] in acc_pos_ids for r in rows], dtype=bool)
    is_neg = np.array([r["id"] in neg_ids for r in rows], dtype=bool)
    is_lq = np.array([r["id"] in lq_ids for r in rows], dtype=bool)
    is_leg_c = np.array([r["id"] in leg_c_ids for r in rows], dtype=bool)

    base_mask = (ir_arr >= BASE_GATE_IR) if require_base_ir else np.ones(n, dtype=bool)

    n_gems = int(is_gem.sum())
    n_acc = int(is_acc.sum())
    n_acc_pos = int(is_acc_pos.sum())
    n_neg = int(is_neg.sum())
    n_lq = int(is_lq.sum())
    n_leg_c = int(is_leg_c.sum())

    total_grid = 0
    feasible: list[dict[str, Any]] = []

    for ic5 in GRID_MIN_RANK_IC_5D:
        m_ic5 = base_mask & (ic5_arr >= ic5)
        for icir5 in GRID_MIN_RANK_IC_IR_5D:
            m_ic = m_ic5 & (icir5_arr >= icir5)
            for mbps in GRID_MIN_MARGIN_BPS:
                m_mb = m_ic & (mbps_arr >= mbps)
                for max_to in GRID_MAX_2STO:
                    m_to = m_mb & (to_arr <= max_to)
                    for min_ac1 in GRID_MIN_AUTOCORR_1D:
                        total_grid += 1
                        m = m_to & (ac1_arr >= min_ac1)
                        g_hits = int((m & is_gem).sum())
                        g_rec = g_hits / n_gems
                        neg_leaks = int((m & is_neg).sum())
                        neg_blk = (n_neg - neg_leaks) / n_neg
                        if g_rec < TARGET_GEM_RECALL_MIN or neg_blk < TARGET_NEG_IR_BLOCK_MIN:
                            continue
                        a_hits = int((m & is_acc).sum())
                        ap_hits = int((m & is_acc_pos).sum())
                        lq_leaks = int((m & is_lq).sum())
                        lc_hits = int((m & is_leg_c).sum())
                        tot_adm = int(m.sum())
                        pos_hits = g_hits + a_hits
                        prec = pos_hits / tot_adm if tot_adm > 0 else 0.0
                        rec_u = pos_hits / (n_gems + n_acc)
                        f1 = (2.0 * prec * rec_u / (prec + rec_u)) if (prec + rec_u) > 0 else 0.0
                        feasible.append(
                            {
                                "min_rank_ic_5d": ic5,
                                "min_rank_ic_ir_5d": icir5,
                                "min_margin_bps": mbps,
                                "max_two_sided_turnover": max_to,
                                "min_rank_autocorr_1d": min_ac1,
                                "min_ir": BASE_GATE_IR if require_base_ir else None,
                                "gems_96_hits": g_hits,
                                "gems_96_recall": round(g_rec, 6),
                                "gems_leg_c_hits": lc_hits,
                                "gems_leg_c_recall": round(lc_hits / n_leg_c, 6),
                                "accepted_all_hits": a_hits,
                                "accepted_all_retention": round(a_hits / n_acc, 6),
                                "accepted_native_pos_hits": ap_hits,
                                "accepted_native_pos_retention": round(ap_hits / n_acc_pos, 6),
                                "neg_ir_interception": round(neg_blk, 6),
                                "low_qual_rejf_interception": round((n_lq - lq_leaks) / n_lq, 6),
                                "total_admitted": tot_adm,
                                "pos_union_precision": round(prec, 6),
                                "pos_union_f1": round(f1, 6),
                            }
                        )

    # Extract Pareto frontier on (gems_96_recall, pos_union_precision, low_qual_rejf_interception)
    # Deduplicate by (gems_96_hits, accepted_all_hits) keeping highest low_qual_rejf_interception & F1
    frontier_by_recall: dict[int, dict[str, Any]] = {}
    for pt in feasible:
        key = pt["gems_96_hits"]
        cur = frontier_by_recall.get(key)
        score = (
            pt["pos_union_f1"],
            pt["low_qual_rejf_interception"],
            pt["gems_leg_c_hits"],
            pt["accepted_native_pos_hits"],
            -abs(pt["max_two_sided_turnover"] - 0.25),
            -abs(pt["min_rank_autocorr_1d"] - 0.80),
        )
        if cur is None:
            frontier_by_recall[key] = pt
        else:
            cur_score = (
                cur["pos_union_f1"],
                cur["low_qual_rejf_interception"],
                cur["gems_leg_c_hits"],
                cur["accepted_native_pos_hits"],
                -abs(cur["max_two_sided_turnover"] - 0.25),
                -abs(cur["min_rank_autocorr_1d"] - 0.80),
            )
            if score > cur_score:
                frontier_by_recall[key] = pt

    pareto_frontier = sorted(
        frontier_by_recall.values(),
        key=lambda x: (-x["gems_96_hits"], -x["pos_union_precision"]),
    )

    return {
        "require_base_ir": require_base_ir,
        "total_grid_points": total_grid,
        "feasible_count": len(feasible),
        "pareto_frontier_by_gem_recall": pareto_frontier,
    }


def run_plateau_sensitivity(
    rows: list[dict[str, Any]],
    cohorts: dict[str, list[dict[str, Any]]],
    center: Arena5GateConfig = RECOMMENDED_ARENA5_GATES,
) -> dict[str, Any]:
    """Verify ±1-step single-parameter drift stability around the recommended gate center."""
    perturbations: list[dict[str, Any]] = []

    def _record(label: str, dim: str, direction: str, cfg: Arena5GateConfig) -> None:
        ev_no_ir = evaluate_gate_config(rows, cohorts, cfg)
        cfg_ir = Arena5GateConfig(
            min_rank_ic_5d=cfg.min_rank_ic_5d,
            min_rank_ic_ir_5d=cfg.min_rank_ic_ir_5d,
            min_margin_bps=cfg.min_margin_bps,
            max_two_sided_turnover=cfg.max_two_sided_turnover,
            min_rank_autocorr_1d=cfg.min_rank_autocorr_1d,
            min_ir=BASE_GATE_IR,
            min_fitness=BASE_GATE_FITNESS,
            min_coverage=BASE_GATE_COVERAGE,
        )
        ev_ir = evaluate_gate_config(rows, cohorts, cfg_ir)
        perturbations.append(
            {
                "label": label,
                "dimension": dim,
                "direction": direction,
                "config": cfg.to_dict(),
                "without_base_ir": {
                    "gems_96_hits": ev_no_ir["gems_96_hits"],
                    "gems_96_recall": ev_no_ir["gems_96_recall"],
                    "gems_leg_c_hits": ev_no_ir["gems_leg_c_hits"],
                    "accepted_all_retention": ev_no_ir["accepted_all_retention"],
                    "accepted_native_pos_retention": ev_no_ir["accepted_native_pos_retention"],
                    "neg_ir_interception": ev_no_ir["neg_ir_interception"],
                    "low_qual_rejf_interception": ev_no_ir["low_qual_rejf_interception"],
                    "meets_hard_targets": ev_no_ir["meets_hard_targets"],
                },
                "with_base_ir": {
                    "gems_96_hits": ev_ir["gems_96_hits"],
                    "gems_96_recall": ev_ir["gems_96_recall"],
                    "gems_leg_c_hits": ev_ir["gems_leg_c_hits"],
                    "accepted_all_retention": ev_ir["accepted_all_retention"],
                    "neg_ir_interception": ev_ir["neg_ir_interception"],
                    "low_qual_rejf_interception": ev_ir["low_qual_rejf_interception"],
                    "total_admitted": ev_ir["total_admitted"],
                    "pos_union_precision": ev_ir["pos_union_precision"],
                    "meets_hard_targets": ev_ir["meets_hard_targets"],
                },
            }
        )

    _record("center_recommended", "center", "0", center)

    for dim, step in PLATEAU_DRIFT_STEPS.items():
        base_val = getattr(center, dim)
        for direction, mult in (("-1_step", -1.0), ("+1_step", 1.0)):
            new_val = round(base_val + mult * step, 6)
            kwargs = asdict(center)
            kwargs[dim] = new_val
            _record(f"{dim}_{direction}", dim, direction, Arena5GateConfig(**kwargs))

    # Also test simultaneous joint -1 (looser) and +1 (tighter) corners across all 5 dimensions
    joint_looser = Arena5GateConfig(
        min_rank_ic_5d=round(center.min_rank_ic_5d - PLATEAU_DRIFT_STEPS["min_rank_ic_5d"], 6),
        min_rank_ic_ir_5d=round(
            center.min_rank_ic_ir_5d - PLATEAU_DRIFT_STEPS["min_rank_ic_ir_5d"], 6
        ),
        min_margin_bps=round(center.min_margin_bps - PLATEAU_DRIFT_STEPS["min_margin_bps"], 6),
        max_two_sided_turnover=round(
            center.max_two_sided_turnover + PLATEAU_DRIFT_STEPS["max_two_sided_turnover"], 6
        ),
        min_rank_autocorr_1d=round(
            center.min_rank_autocorr_1d - PLATEAU_DRIFT_STEPS["min_rank_autocorr_1d"], 6
        ),
    )
    joint_tighter = Arena5GateConfig(
        min_rank_ic_5d=round(center.min_rank_ic_5d + PLATEAU_DRIFT_STEPS["min_rank_ic_5d"], 6),
        min_rank_ic_ir_5d=round(
            center.min_rank_ic_ir_5d + PLATEAU_DRIFT_STEPS["min_rank_ic_ir_5d"], 6
        ),
        min_margin_bps=round(center.min_margin_bps + PLATEAU_DRIFT_STEPS["min_margin_bps"], 6),
        max_two_sided_turnover=round(
            center.max_two_sided_turnover - PLATEAU_DRIFT_STEPS["max_two_sided_turnover"], 6
        ),
        min_rank_autocorr_1d=round(
            center.min_rank_autocorr_1d + PLATEAU_DRIFT_STEPS["min_rank_autocorr_1d"], 6
        ),
    )
    _record("joint_all_5_looser", "joint_5d", "looser", joint_looser)
    _record("joint_all_5_tighter", "joint_5d", "tighter", joint_tighter)

    single_dim_only = [p for p in perturbations if p["dimension"] not in ("center", "joint_5d")]
    all_single_dim_pass = all(
        p["without_base_ir"]["meets_hard_targets"] and p["with_base_ir"]["meets_hard_targets"]
        for p in single_dim_only
    )
    all_including_joint_pass = all(
        p["without_base_ir"]["meets_hard_targets"] and p["with_base_ir"]["meets_hard_targets"]
        for p in perturbations
    )

    return {
        "center_config": center.to_dict(),
        "drift_steps": PLATEAU_DRIFT_STEPS,
        "all_10_single_dim_perturbations_pass": all_single_dim_pass,
        "all_including_joint_corners_pass": all_including_joint_pass,
        "perturbations": perturbations,
    }


def list_missed_gems(
    cohorts: dict[str, list[dict[str, Any]]],
    cfg: Arena5GateConfig,
) -> list[dict[str, Any]]:
    """Return compact diagnostic rows for the minority of 96 gems rejected by `cfg`."""
    missed: list[dict[str, Any]] = []
    for r in cohorts["gems_96"]:
        if passes_gate(r, cfg):
            continue
        reasons: list[str] = []
        if r["rank_ic_5d"] < cfg.min_rank_ic_5d:
            reasons.append(f"rank_ic_5d={r['rank_ic_5d']:.4f}<{cfg.min_rank_ic_5d:.4f}")
        if r["rank_ic_ir_5d"] < cfg.min_rank_ic_ir_5d:
            reasons.append(f"rank_ic_ir_5d={r['rank_ic_ir_5d']:.4f}<{cfg.min_rank_ic_ir_5d:.4f}")
        if r["margin_bps"] < cfg.min_margin_bps:
            reasons.append(f"margin_bps={r['margin_bps']:.1f}<{cfg.min_margin_bps:.1f}")
        if r["two_sided_turnover"] > cfg.max_two_sided_turnover:
            reasons.append(
                f"2sTO={r['two_sided_turnover']:.4f}>{cfg.max_two_sided_turnover:.4f}"
            )
        if r["rank_autocorr_1d"] < cfg.min_rank_autocorr_1d:
            reasons.append(
                f"ac1={r['rank_autocorr_1d']:.4f}<{cfg.min_rank_autocorr_1d:.4f}"
            )
        missed.append(
            {
                "id": r["id"],
                "name": r["name"],
                "wave": r["wave"],
                "leg": r["leg"],
                "rank_ic_5d": round(r["rank_ic_5d"], 4),
                "rank_ic_ir_5d": round(r["rank_ic_ir_5d"], 4),
                "margin_bps": round(r["margin_bps"], 2),
                "ir": round(r["ir"], 3),
                "top5_ann_excess_5d": round(r["top5_ann_excess_5d"], 4),
                "reasons": reasons,
            }
        )
    missed.sort(key=lambda x: (-x["ir"], x["id"]))
    return missed


def run_calibration(repo_root: Path) -> dict[str, Any]:
    """Run the complete offline Arena 5 5d admission gate ROC calibration pipeline."""
    rows, meta = load_arena4_full_corpus(repo_root)
    cohorts = partition_cohorts(rows)

    rec_no_ir = evaluate_gate_config(rows, cohorts, RECOMMENDED_ARENA5_GATES)
    rec_with_ir = evaluate_gate_config(rows, cohorts, RECOMMENDED_ARENA5_GATES_WITH_BASE_IR)

    # Also evaluate Arena 4's legacy 1d gate (`rank_ic_1d >= 0.015`, `ir >= 0.80`, `fitness >= 0.30`,
    # `2sTO <= 0.35`, `ac1 >= 0.75`, `coverage >= 0.50`) as the before-vs-after baseline.
    def _passes_arena4_1d(r: dict[str, Any]) -> bool:
        return (
            r["rank_ic_1d"] >= 0.015
            and r["ir"] >= 0.80
            and r["fitness"] >= 0.30
            and r["two_sided_turnover"] <= 0.35
            and r["rank_autocorr_1d"] >= 0.75
            and r["coverage"] >= 0.50
        )

    arena4_baseline = {
        "gems_96_hits": sum(1 for r in cohorts["gems_96"] if _passes_arena4_1d(r)),
        "gems_96_recall": _rate(
            sum(1 for r in cohorts["gems_96"] if _passes_arena4_1d(r)),
            len(cohorts["gems_96"]),
        ),
        "accepted_all_hits": sum(1 for r in cohorts["accepted_all"] if _passes_arena4_1d(r)),
        "accepted_all_retention": _rate(
            sum(1 for r in cohorts["accepted_all"] if _passes_arena4_1d(r)),
            len(cohorts["accepted_all"]),
        ),
        "neg_ir_interception": _rate(
            len(cohorts["neg_ir_noise"])
            - sum(1 for r in cohorts["neg_ir_noise"] if _passes_arena4_1d(r)),
            len(cohorts["neg_ir_noise"]),
        ),
        "low_qual_rejf_interception": _rate(
            len(cohorts["low_qual_rejf"])
            - sum(1 for r in cohorts["low_qual_rejf"] if _passes_arena4_1d(r)),
            len(cohorts["low_qual_rejf"]),
        ),
    }

    return {
        "corpus_meta": meta,
        "cohort_counts": {k: len(v) for k, v in cohorts.items()},
        "arena4_1d_baseline": arena4_baseline,
        "quantile_profiles": compute_quantile_profiles(cohorts),
        "single_dim_sensitivity": compute_single_dim_sensitivity(rows, cohorts),
        "ic_only_ablation_without_margin_bps": run_ic_only_ablation(rows, cohorts),
        "roc_grid_without_base_ir": run_roc_grid_scan(rows, cohorts, require_base_ir=False),
        "roc_grid_with_base_ir": run_roc_grid_scan(rows, cohorts, require_base_ir=True),
        "recommended_arena5_package": {
            "arena_name": "cn_a_sector_size_5d_2018_2024",
            "primary_ic_horizon": "5d",
            "parameters": RECOMMENDED_ARENA5_GATES.to_dict(),
            "stacked_base_portfolio_gates": {
                "min_ir": BASE_GATE_IR,
                "min_fitness": BASE_GATE_FITNESS,
                "min_coverage": BASE_GATE_COVERAGE,
            },
            "evaluation_without_base_ir": rec_no_ir,
            "evaluation_with_base_ir": rec_with_ir,
            "missed_gems_diagnostic": list_missed_gems(cohorts, RECOMMENDED_ARENA5_GATES),
        },
        "plateau_sensitivity": run_plateau_sensitivity(rows, cohorts, RECOMMENDED_ARENA5_GATES),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="100% offline empirical ROC calibration for Arena 5 5d admission gates."
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("scratch/arena5_5d_gate_calibration.json"),
        help="Path to write calibration JSON output.",
    )
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[1]
    result = run_calibration(repo_root)

    out_path = args.out if args.out.is_absolute() else repo_root / args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    meta = result["corpus_meta"]
    rec = result["recommended_arena5_package"]
    ev_no = rec["evaluation_without_base_ir"]
    ev_ir = rec["evaluation_with_base_ir"]
    plat = result["plateau_sensitivity"]

    print(
        f"CORPUS: total={meta['total_factors']} (Acc={meta['accepted_total']}, RejF={meta['rejected_total']}) "
        f"| all_in_sample={meta['all_in_sample_2024_12_31']} | all_metrics_complete={meta['all_required_metrics_complete']}"
    )
    print(f"COHORTS: {result['cohort_counts']}")
    print(f"RECOMMENDED ARENA 5 GATES: {rec['parameters']}")
    print(
        f"  [Pure 5d Gate] gems_96={ev_no['gems_96_hits']}/96 ({ev_no['gems_96_recall']*100:.2f}% | "
        f"A={ev_no['gems_leg_a_hits']}/77 B={ev_no['gems_leg_b_hits']}/14 C={ev_no['gems_leg_c_hits']}/5) | "
        f"acc_92={ev_no['accepted_all_hits']}/92 ({ev_no['accepted_all_retention']*100:.2f}%, "
        f"native_pos={ev_no['accepted_native_pos_hits']}/{ev_no['accepted_native_pos_total']}) | "
        f"negIR_block={ev_no['neg_ir_interception']*100:.2f}% | lowQ_block={ev_no['low_qual_rejf_interception']*100:.2f}%"
    )
    print(
        f"  [+Base IR>=0.80] gems_96={ev_ir['gems_96_hits']}/96 ({ev_ir['gems_96_recall']*100:.2f}%) | "
        f"acc_92={ev_ir['accepted_all_hits']}/92 ({ev_ir['accepted_all_retention']*100:.2f}%) | "
        f"negIR_block={ev_ir['neg_ir_interception']*100:.2f}% | lowQ_block={ev_ir['low_qual_rejf_interception']*100:.2f}% | "
        f"admitted={ev_ir['total_admitted']} (pos_union_prec={ev_ir['pos_union_precision']*100:.2f}%)"
    )
    print(
        f"PLATEAU STABILITY: all_10_single_dim_pass={plat['all_10_single_dim_perturbations_pass']} | "
        f"all_including_joint_corners_pass={plat['all_including_joint_corners_pass']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
