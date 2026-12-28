"""Offline-9 read-only audit: 5-wave Arena 5 (5d) OOS validation (F-8) & FIFO dedup loss (F-9).

100% zero `qworker`, zero write operations, zero Wave 6 CLI drafting.
In live mode, invokes ONLY read-only `qsuite factor list --arena 4` queries.
In `--input-json` / `--dry-run-fixture` mode, makes ZERO CLI or network calls.
Enforces strict `source == "llm"`, `discovery_end_date <= "2024-12-31"`, complete
15-metric checks, and a recursive zero-`"eval"`-key hard assertion BEFORE writing
any JSON output to disk.

Usage:
    # Live read-only audit against Arena 4 (strictly <= 2024-12-31):
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/audit_5wave_arena5_and_dedup.py \\
        --out scratch/v2_m2_5wave_arena5_and_dedup_audit.json

    # Offline dry-run fixture mode (zero CLI / network calls):
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/audit_5wave_arena5_and_dedup.py \\
        --dry-run-fixture /path/to/fixture.json \\
        --out /tmp/offline9_out.json
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import mean, median
from typing import Any

OFFICIAL_ARENA_ID = 4
IN_SAMPLE_CUTOFF = "2024-12-31"
RANK_ICIR_5D_ANN_FACTOR = math.sqrt(242.0 / 5.0)

# Locked Arena 4 wave ID boundaries (consistent with audit_v2_m2_wave5r2.py)
PILOT_MAX_ID = 66305
WAVE1_MAX_ID = 66873
WAVE2_MAX_ID = 67745
WAVE3_MAX_ID = 68484
WAVE4_MAX_ID = 69623
WAVE5R2_MAX_ID = 70795

WAVE_ORDER: tuple[str, ...] = ("pilot", "wave1", "wave2", "wave3", "wave4", "wave5r2")
CALIBRATION_WAVES: frozenset[str] = frozenset({"pilot", "wave1", "wave2", "wave3"})
VALIDATION_WAVES: frozenset[str] = frozenset({"wave4", "wave5r2"})
FIVE_WAVE_NON_PILOT: frozenset[str] = frozenset({"wave1", "wave2", "wave3", "wave4", "wave5r2"})

REQUIRED_METRICS: tuple[str, ...] = (
    "rank_ic_1d",
    "rank_ic_5d",
    "rank_ic_ir_5d",
    "rank_ic_ir_ann_5d",
    "rank_ic_20d",
    "margin_bps",
    "two_sided_turnover",
    "rank_autocorr_1d",
    "ir",
    "fitness",
    "coverage",
    "corr_vol",
    "corr_size",
    "corr_liq",
    "top5_ann_excess_5d",
)

# Arena 4 legacy 5-gate numeric thresholds (for dedup reconciliation)
GATE_IR = 0.80
GATE_FITNESS = 0.30
GATE_RANK_IC_1D = 0.015
GATE_MARGIN_BPS = 10.0
GATE_COVERAGE = 0.50

# Named targets for explicit diagnostic inspection
NAMED_W5R2_STARS: tuple[int, ...] = (70051, 70501, 70657, 70500)
NAMED_BLACK_HOLE_ANCHORS: tuple[int, ...] = (
    69687,
    70132,
    69912,
    67341,
    66905,
    66459,
    67518,
    68719,
    68884,
    69087,
)

# F-8 OOS acceptance criteria
F8_TARGET_3D_RECALL_MIN = 0.85
F8_TARGET_NEG_IR_BLOCK_MIN = 0.99

# F-9 default IR-dominant replacement delta threshold
DEFAULT_DELTA_IR_THRESHOLD = 0.15
THRESHOLD_SWEEP_GRID: tuple[float, ...] = (0.0, 0.05, 0.10, 0.15, 0.20, 0.30)

# F-8 sensitivity grids
SENSITIVITY_MBPS_GRID: tuple[float, ...] = (12.0, 15.0, 18.0)
SENSITIVITY_ICIR5_GRID: tuple[float, ...] = (0.20, 0.22, 0.25)

_AUTO_NEG_RE = re.compile(r'output\s*=\s*["\']-\(')
_DUP_NOTE_RE = re.compile(r"dup of #(\d+)\s*\(corr=([+-]?\d+(?:\.\d+)?)\)")


@dataclass(frozen=True)
class Arena5GateConfig:
    """Frozen Arena 5 (5d) primary admission gate configuration."""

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


# Frozen recommendation from commit b9279fc (NEVER retune before OOS evaluation)
FROZEN_B9279FC_GATES = Arena5GateConfig(
    min_rank_ic_5d=0.009,
    min_rank_ic_ir_5d=0.22,
    min_margin_bps=15.0,
    max_two_sided_turnover=0.25,
    min_rank_autocorr_1d=0.80,
)

FROZEN_B9279FC_GATES_WITH_BASE_IR = Arena5GateConfig(
    min_rank_ic_5d=0.009,
    min_rank_ic_ir_5d=0.22,
    min_margin_bps=15.0,
    max_two_sided_turnover=0.25,
    min_rank_autocorr_1d=0.80,
    min_ir=GATE_IR,
    min_fitness=GATE_FITNESS,
    min_coverage=GATE_COVERAGE,
)


# ---------------------------------------------------------------------------
# Safety & Recursive Zero-"eval"-Key Hard Guards
# ---------------------------------------------------------------------------


def find_eval_keys_recursive(obj: Any, path: str = "$") -> list[str]:
    """Recursively locate any dictionary key equal to `"eval"` at any nesting depth."""
    hits: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            child_path = f"{path}.{key}"
            if str(key) == "eval":
                hits.append(child_path)
            hits.extend(find_eval_keys_recursive(value, child_path))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hits.extend(find_eval_keys_recursive(item, f"{path}[{idx}]"))
    return hits


def assert_zero_eval_keys(obj: Any) -> None:
    """Raise RuntimeError if any nested dictionary contains the key `"eval"`."""
    hits = find_eval_keys_recursive(obj)
    if hits:
        sample = ", ".join(hits[:10])
        raise RuntimeError(
            f"Blind-state guard violation: found {len(hits)} forbidden 'eval' key(s): {sample}"
        )


def write_json_checked(payload: Any, path: Path) -> None:
    """Fail-closed JSON writer: asserts strictly zero `"eval"` keys before disk write."""
    assert_zero_eval_keys(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Read-Only Arena 4 Fetching & Factor Normalization
# ---------------------------------------------------------------------------


def fetch_arena4_factors_readonly(limit: int = 200) -> list[dict[str, Any]]:
    """Fetch Arena 4 factors strictly via read-only `qsuite factor list --arena 4`."""
    items: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    offset = 0
    while True:
        cmd = [
            "qsuite",
            "factor",
            "list",
            "--arena",
            str(OFFICIAL_ARENA_ID),
            "--sort",
            "id",
            "--order",
            "asc",
            "--limit",
            str(limit),
            "--offset",
            str(offset),
            "--json",
        ]
        proc = subprocess.run(cmd, check=True, capture_output=True, text=True)
        page = json.loads(proc.stdout)
        batch = page.get("items") or []
        for it in batch:
            factor_obj = it.get("factor") if isinstance(it, dict) else None
            fid = factor_obj.get("id") if isinstance(factor_obj, dict) else None
            if isinstance(fid, int) and fid not in seen_ids:
                seen_ids.add(fid)
                items.append(it)
        total = int(page.get("total") or len(items))
        if not batch or offset + len(batch) >= total:
            break
        offset += len(batch)
    return items


def is_auto_negated(expr_toml: str | None) -> bool:
    """Return True if factor output expression was auto-negated (`output = '-(...)'`)."""
    return bool(_AUTO_NEG_RE.search(expr_toml or ""))


def classify_wave(factor_id: int) -> str:
    """Assign locked Arena 4 wave label strictly by factor ID range."""
    if factor_id <= PILOT_MAX_ID:
        return "pilot"
    if factor_id <= WAVE1_MAX_ID:
        return "wave1"
    if factor_id <= WAVE2_MAX_ID:
        return "wave2"
    if factor_id <= WAVE3_MAX_ID:
        return "wave3"
    if factor_id <= WAVE4_MAX_ID:
        return "wave4"
    if factor_id <= WAVE5R2_MAX_ID:
        return "wave5r2"
    return "later"


def classify_leg(field_groups: list[str] | None) -> str:
    """Classify factor into orthogonal v2-M2 leg A / B / C by field groups."""
    gs = set(field_groups or [])
    if "intraday" in gs:
        return "Leg_C_intraday"
    if "fundamental" in gs:
        return "Leg_A_fundamental"
    return "Leg_B_zero_overlap_alpha_c"


def parse_dup_status_note(status_note: str | None) -> tuple[int, float] | None:
    """Parse `dup of #<anchor_id> (corr=<val>)` from Arena 4 factor `status_note`."""
    if not status_note:
        return None
    m = _DUP_NOTE_RE.search(status_note)
    if not m:
        return None
    return int(m.group(1)), float(m.group(2))


def _rate(num: int, den: int) -> float:
    return round(num / den, 6) if den > 0 else 0.0


def _to_finite_float(val: Any, *, factor_id: int, metric: str) -> float:
    if val is None or isinstance(val, bool):
        raise ValueError(f"Missing required metric {metric!r} on factor id={factor_id}")
    fval = float(val)
    if not math.isfinite(fval):
        raise ValueError(f"Non-finite metric {metric!r}={val!r} on factor id={factor_id}")
    return fval


def normalize_and_filter_llm_factors(
    raw_items: list[dict[str, Any]],
    *,
    max_factor_id: int | None = WAVE5R2_MAX_ID,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Normalize raw CLI items or flat records into sanitized LLM-only in-sample rows.

    Enforces:
    - Strict `source == "llm"` filter (records counts of excluded non-LLM sources).
    - Optional upper ID cutoff (`id <= max_factor_id`) to isolate later Wave 6+ inserts.
    - Hard blindness assertion: `discovery_end_date` non-empty and `<= "2024-12-31"`
      (and raw `metrics["end_date"] <= "2024-12-31"` if present).
    - Hard completeness assertion for all 15 finite float `REQUIRED_METRICS`.
    - Returned rows contain NO `"eval"` key anywhere.
    """
    seen_ids: set[int] = set()
    rows: list[dict[str, Any]] = []
    excluded_non_llm: Counter[str] = Counter()
    stripped_after_cutoff = 0
    wave_counts: Counter[tuple[str, str]] = Counter()
    wave_nat_pos_acc: Counter[str] = Counter()
    dates_observed: Counter[str] = Counter()

    for raw in raw_items:
        if "factor" in raw and isinstance(raw["factor"], dict):
            f_meta = raw["factor"]
            m_src = raw.get("eval")
            if m_src is None:
                m_src = {}
            is_flat = False
        else:
            f_meta = raw
            m_src = raw
            is_flat = True

        fid = int(f_meta["id"])
        if fid in seen_ids:
            continue
        seen_ids.add(fid)

        if max_factor_id is not None and fid > max_factor_id:
            stripped_after_cutoff += 1
            continue

        source = str(f_meta.get("source") or "")
        if source != "llm":
            excluded_non_llm[source or "<empty>"] += 1
            continue

        disc_end = f_meta.get("discovery_end_date")
        if not isinstance(disc_end, str) or not disc_end or disc_end > IN_SAMPLE_CUTOFF:
            raise ValueError(
                f"Blind-state guard violation on factor id={fid}: "
                f"discovery_end_date={disc_end!r} (must be non-empty and <= {IN_SAMPLE_CUTOFF!r})"
            )

        if not is_flat:
            raw_end_date = m_src.get("end_date")
            if isinstance(raw_end_date, str) and raw_end_date > IN_SAMPLE_CUTOFF:
                raise ValueError(
                    f"Blind-state guard violation on factor id={fid}: "
                    f"metrics end_date={raw_end_date!r} > {IN_SAMPLE_CUTOFF!r}"
                )

        dates_observed[disc_end] += 1
        metrics = {
            metric: _to_finite_float(m_src.get(metric), factor_id=fid, metric=metric)
            for metric in REQUIRED_METRICS
        }

        wave = classify_wave(fid)
        status = str(f_meta.get("status") or "")
        groups = sorted(f_meta.get("field_groups") or [])
        expr_toml = str(f_meta.get("expr_toml") or "")
        auto_neg = (
            bool(f_meta["auto_negated"])
            if is_flat and "auto_negated" in f_meta
            else is_auto_negated(expr_toml)
        )
        status_note = str(f_meta.get("status_note") or "")

        wave_counts[(wave, status)] += 1
        if status == "accepted" and not auto_neg:
            wave_nat_pos_acc[wave] += 1

        row: dict[str, Any] = {
            "id": fid,
            "name": str(f_meta.get("name") or ""),
            "source": "llm",
            "wave": wave,
            "status": status,
            "status_note": status_note,
            "discovery_end_date": disc_end,
            "field_groups": groups,
            "leg": classify_leg(groups),
            "auto_negated": auto_neg,
            **metrics,
        }
        rows.append(row)

    rows.sort(key=lambda r: r["id"])
    assert_zero_eval_keys(rows)

    wave_breakdown: dict[str, dict[str, int]] = {}
    for w in WAVE_ORDER:
        acc = wave_counts[(w, "accepted")]
        rej = wave_counts[(w, "rejected")]
        if acc or rej:
            wave_breakdown[w] = {
                "total": acc + rej,
                "accepted": acc,
                "accepted_native_pos": wave_nat_pos_acc[w],
                "accepted_auto_flip": acc - wave_nat_pos_acc[w],
                "rejected": rej,
            }

    cal_total = sum(1 for r in rows if r["wave"] in CALIBRATION_WAVES)
    val_total = sum(1 for r in rows if r["wave"] in VALIDATION_WAVES)
    corpus_meta: dict[str, Any] = {
        "total_llm_factors": len(rows),
        "total_excl_pilot": sum(1 for r in rows if r["wave"] in FIVE_WAVE_NON_PILOT),
        "calibration_total": cal_total,
        "validation_total": val_total,
        "accepted_total": sum(1 for r in rows if r["status"] == "accepted"),
        "accepted_native_pos_total": sum(
            1 for r in rows if r["status"] == "accepted" and not r["auto_negated"]
        ),
        "accepted_native_pos_excl_pilot": sum(
            1
            for r in rows
            if r["wave"] in FIVE_WAVE_NON_PILOT
            and r["status"] == "accepted"
            and not r["auto_negated"]
        ),
        "rejected_total": sum(1 for r in rows if r["status"] == "rejected"),
        "max_factor_id_cutoff": max_factor_id,
        "stripped_after_cutoff_count": stripped_after_cutoff,
        "excluded_non_llm_counts": dict(sorted(excluded_non_llm.items())),
        "discovery_end_dates": dict(sorted(dates_observed.items())),
        "all_in_sample_le_2024_12_31": all(d <= IN_SAMPLE_CUTOFF for d in dates_observed),
        "all_required_metrics_complete": True,
        "required_metrics_count": len(REQUIRED_METRICS),
        "wave_breakdown": wave_breakdown,
    }
    return rows, corpus_meta


# ---------------------------------------------------------------------------
# Module A — Hypothesis F-8: Frozen b9279fc Arena 5 (5d) OOS Validation
# ---------------------------------------------------------------------------


def is_3d_w5_native_pos(row: dict[str, Any]) -> bool:
    """Strict Wave 5r2 3D paradigm: native positive, cvol in [-0.15, 0.10], csz>=0.25, cliq>=0.08."""
    return (
        not row["auto_negated"]
        and -0.15 <= row["corr_vol"] <= 0.10
        and row["corr_size"] >= 0.25
        and row["corr_liq"] >= 0.08
    )


def is_3d_w4_native_pos(row: dict[str, Any]) -> bool:
    """Wave 4 3D paradigm: native positive, cvol in [-0.15, 0.10], csz>=0.25, cliq>=0.05."""
    return (
        not row["auto_negated"]
        and -0.15 <= row["corr_vol"] <= 0.10
        and row["corr_size"] >= 0.25
        and row["corr_liq"] >= 0.05
    )


def is_b9279fc_gem(row: dict[str, Any]) -> bool:
    """Historical b9279fc gem definition (IR >= 0.90, cvol>=-0.15, csz>=0.20, cliq>=0.05)."""
    return (
        row["status"] == "rejected"
        and row["corr_vol"] >= -0.15
        and row["corr_size"] >= 0.20
        and row["corr_liq"] >= 0.05
        and row["ir"] >= 0.90
    )


def is_exact_5gate_rejf(row: dict[str, Any]) -> bool:
    """Return True if rejected factor passes all 5 Arena 4 numeric gates (unrounded)."""
    return (
        row["status"] == "rejected"
        and row["ir"] >= GATE_IR
        and row["fitness"] >= GATE_FITNESS
        and row["rank_ic_1d"] >= GATE_RANK_IC_1D
        and row["margin_bps"] >= GATE_MARGIN_BPS
        and row["coverage"] >= GATE_COVERAGE
    )


def is_rounded_5gate_rejf(row: dict[str, Any]) -> bool:
    """Return True if rejected factor passes 5 gates after display rounding (diagnostics only)."""
    return (
        row["status"] == "rejected"
        and round(row["ir"], 3) >= GATE_IR
        and round(row["fitness"], 3) >= GATE_FITNESS
        and round(row["rank_ic_1d"], 4) >= GATE_RANK_IC_1D
        and round(row["margin_bps"], 2) >= GATE_MARGIN_BPS
        and round(row["coverage"], 4) >= GATE_COVERAGE
    )


def is_corr_dedup_rejf(row: dict[str, Any]) -> bool:
    """Return True if rejected factor carries a parsed `dup of #<id> (corr=...)` status_note."""
    return row["status"] == "rejected" and parse_dup_status_note(row.get("status_note")) is not None


def passes_arena5_gate(row: dict[str, Any], cfg: Arena5GateConfig) -> bool:
    """Return True iff `row` satisfies every inclusive threshold in `cfg`."""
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


def _gate_miss_reasons(row: dict[str, Any], cfg: Arena5GateConfig) -> list[str]:
    reasons: list[str] = []
    if row["rank_ic_5d"] < cfg.min_rank_ic_5d:
        reasons.append(f"rank_ic_5d={row['rank_ic_5d']:.4f}<{cfg.min_rank_ic_5d:.4f}")
    if row["rank_ic_ir_5d"] < cfg.min_rank_ic_ir_5d:
        reasons.append(f"rank_ic_ir_5d={row['rank_ic_ir_5d']:.4f}<{cfg.min_rank_ic_ir_5d:.4f}")
    if row["margin_bps"] < cfg.min_margin_bps:
        reasons.append(f"margin_bps={row['margin_bps']:.2f}<{cfg.min_margin_bps:.2f}")
    if row["two_sided_turnover"] > cfg.max_two_sided_turnover:
        reasons.append(
            f"two_sided_turnover={row['two_sided_turnover']:.4f}>{cfg.max_two_sided_turnover:.4f}"
        )
    if row["rank_autocorr_1d"] < cfg.min_rank_autocorr_1d:
        reasons.append(
            f"rank_autocorr_1d={row['rank_autocorr_1d']:.4f}<{cfg.min_rank_autocorr_1d:.4f}"
        )
    if cfg.min_ir is not None and row["ir"] < cfg.min_ir:
        reasons.append(f"ir={row['ir']:.3f}<{cfg.min_ir:.3f}")
    if cfg.min_fitness is not None and row["fitness"] < cfg.min_fitness:
        reasons.append(f"fitness={row['fitness']:.4f}<{cfg.min_fitness:.4f}")
    if cfg.min_coverage is not None and row["coverage"] < cfg.min_coverage:
        reasons.append(f"coverage={row['coverage']:.4f}<{cfg.min_coverage:.4f}")
    return reasons


def _compact_gate_diag(
    row: dict[str, Any],
    cfg_pure: Arena5GateConfig,
    cfg_with_base: Arena5GateConfig,
) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "wave": row["wave"],
        "leg": row["leg"],
        "status": row["status"],
        "ir": round(row["ir"], 3),
        "fitness": round(row["fitness"], 4),
        "coverage": round(row["coverage"], 4),
        "rank_ic_1d": round(row["rank_ic_1d"], 4),
        "rank_ic_5d": round(row["rank_ic_5d"], 4),
        "rank_ic_ir_5d": round(row["rank_ic_ir_5d"], 4),
        "margin_bps": round(row["margin_bps"], 2),
        "two_sided_turnover": round(row["two_sided_turnover"], 4),
        "rank_autocorr_1d": round(row["rank_autocorr_1d"], 4),
        "corr_vol": round(row["corr_vol"], 4),
        "corr_size": round(row["corr_size"], 4),
        "corr_liq": round(row["corr_liq"], 4),
        "top5_ann_excess_5d": round(row["top5_ann_excess_5d"], 4),
        "is_corr_dedup": is_corr_dedup_rejf(row),
        "passed_pure_5d": passes_arena5_gate(row, cfg_pure),
        "passed_with_base_ir": passes_arena5_gate(row, cfg_with_base),
        "miss_reasons_pure_5d": _gate_miss_reasons(row, cfg_pure),
        "miss_reasons_with_base_ir": _gate_miss_reasons(row, cfg_with_base),
    }


def _hit_block(
    cohort: list[dict[str, Any]],
    cfg_pure: Arena5GateConfig,
    cfg_with_base: Arena5GateConfig,
) -> dict[str, Any]:
    total = len(cohort)
    hits_pure = sum(1 for r in cohort if passes_arena5_gate(r, cfg_pure))
    hits_base = sum(1 for r in cohort if passes_arena5_gate(r, cfg_with_base))
    return {
        "total": total,
        "hits_pure_5d": hits_pure,
        "rate_pure_5d": _rate(hits_pure, total),
        "hits_with_base_ir": hits_base,
        "rate_with_base_ir": _rate(hits_base, total),
    }


def evaluate_arena5_split(
    rows: list[dict[str, Any]],
    cfg_pure: Arena5GateConfig = FROZEN_B9279FC_GATES,
    cfg_with_base: Arena5GateConfig = FROZEN_B9279FC_GATES_WITH_BASE_IR,
) -> dict[str, Any]:
    """Evaluate frozen Arena 5 (5d) gate thresholds on a single factor cohort split."""
    high_ir_3d_w5 = [
        r for r in rows if r["status"] == "rejected" and r["ir"] >= 1.0 and is_3d_w5_native_pos(r)
    ]
    high_ir_3d_w4 = [
        r for r in rows if r["status"] == "rejected" and r["ir"] >= 1.0 and is_3d_w4_native_pos(r)
    ]
    legacy_gems = [r for r in rows if is_b9279fc_gem(r)]
    neg_ir = [r for r in rows if r["ir"] <= 0.0]
    acc_all = [r for r in rows if r["status"] == "accepted"]
    acc_nat = [r for r in acc_all if not r["auto_negated"]]
    dedup_rejf = [r for r in rows if is_corr_dedup_rejf(r)]
    exact_5g_rejf = [r for r in rows if is_exact_5gate_rejf(r)]
    low_ir_050 = [r for r in rows if r["status"] == "rejected" and r["ir"] < 0.50]
    pos_low_ir_050 = [r for r in low_ir_050 if r["ir"] > 0.0]
    low_b927 = [
        r for r in rows if r["status"] == "rejected" and (r["ir"] < 0.80 or r["margin_bps"] < 10.0)
    ]

    neg_leaks_pure = sum(1 for r in neg_ir if passes_arena5_gate(r, cfg_pure))
    neg_leaks_base = sum(1 for r in neg_ir if passes_arena5_gate(r, cfg_with_base))
    neg_max_mbps = max((r["margin_bps"] for r in neg_ir), default=None)
    safety_gap = (
        round(cfg_pure.min_margin_bps - neg_max_mbps, 4) if neg_max_mbps is not None else None
    )

    low05_pass_pure = sum(1 for r in low_ir_050 if passes_arena5_gate(r, cfg_pure))
    low05_pass_base = sum(1 for r in low_ir_050 if passes_arena5_gate(r, cfg_with_base))
    lowb_pass_pure = sum(1 for r in low_b927 if passes_arena5_gate(r, cfg_pure))
    lowb_pass_base = sum(1 for r in low_b927 if passes_arena5_gate(r, cfg_with_base))

    adm_pure = sum(1 for r in rows if passes_arena5_gate(r, cfg_pure))
    adm_base = sum(1 for r in rows if passes_arena5_gate(r, cfg_with_base))

    missed_acc_nat = [
        _compact_gate_diag(r, cfg_pure, cfg_with_base)
        for r in acc_nat
        if not passes_arena5_gate(r, cfg_with_base)
    ]

    return {
        "total_factors": len(rows),
        "total_admitted_pure_5d": adm_pure,
        "total_admitted_rate_pure_5d": _rate(adm_pure, len(rows)),
        "total_admitted_with_base_ir": adm_base,
        "total_admitted_rate_with_base_ir": _rate(adm_base, len(rows)),
        "high_ir_3d_w5_native_rejf": {
            **_hit_block(high_ir_3d_w5, cfg_pure, cfg_with_base),
            "details": [
                _compact_gate_diag(r, cfg_pure, cfg_with_base) for r in high_ir_3d_w5
            ],
        },
        "high_ir_3d_w4_native_rejf": _hit_block(high_ir_3d_w4, cfg_pure, cfg_with_base),
        "b9279fc_legacy_gems_ir09": _hit_block(legacy_gems, cfg_pure, cfg_with_base),
        "neg_ir_noise": {
            "total": len(neg_ir),
            "leaks_pure_5d": neg_leaks_pure,
            "interception_pure_5d": _rate(len(neg_ir) - neg_leaks_pure, len(neg_ir)),
            "leaks_with_base_ir": neg_leaks_base,
            "interception_with_base_ir": _rate(len(neg_ir) - neg_leaks_base, len(neg_ir)),
            "max_margin_bps": round(neg_max_mbps, 4) if neg_max_mbps is not None else None,
            "safety_gap_to_min_margin_bps": safety_gap,
        },
        "accepted_all": _hit_block(acc_all, cfg_pure, cfg_with_base),
        "accepted_native_pos": {
            **_hit_block(acc_nat, cfg_pure, cfg_with_base),
            "missed_details": missed_acc_nat,
        },
        "corr_dedup_rejf": _hit_block(dedup_rejf, cfg_pure, cfg_with_base),
        "exact_5gate_rejf": _hit_block(exact_5g_rejf, cfg_pure, cfg_with_base),
        "low_qual_rejf_ir_lt_050": {
            "total": len(low_ir_050),
            "pass_pure_5d": low05_pass_pure,
            "pass_rate_pure_5d": _rate(low05_pass_pure, len(low_ir_050)),
            "pass_with_base_ir": low05_pass_base,
            "pass_rate_with_base_ir": _rate(low05_pass_base, len(low_ir_050)),
            "max_margin_bps_all": round(max((r["margin_bps"] for r in low_ir_050), default=0.0), 2)
            if low_ir_050
            else None,
            "max_margin_bps_neg_ir": round(neg_max_mbps, 4) if neg_max_mbps is not None else None,
            "max_margin_bps_pos_low_ir": round(
                max((r["margin_bps"] for r in pos_low_ir_050), default=0.0), 2
            )
            if pos_low_ir_050
            else None,
            "pos_low_ir_count": len(pos_low_ir_050),
        },
        "low_qual_rejf_b9279fc": {
            "total": len(low_b927),
            "pass_pure_5d": lowb_pass_pure,
            "interception_pure_5d": _rate(len(low_b927) - lowb_pass_pure, len(low_b927)),
            "pass_with_base_ir": lowb_pass_base,
            "interception_with_base_ir": _rate(len(low_b927) - lowb_pass_base, len(low_b927)),
        },
    }


def _eval_compact_point(rows: list[dict[str, Any]], cfg: Arena5GateConfig) -> dict[str, Any]:
    cfg_base = Arena5GateConfig(
        min_rank_ic_5d=cfg.min_rank_ic_5d,
        min_rank_ic_ir_5d=cfg.min_rank_ic_ir_5d,
        min_margin_bps=cfg.min_margin_bps,
        max_two_sided_turnover=cfg.max_two_sided_turnover,
        min_rank_autocorr_1d=cfg.min_rank_autocorr_1d,
        min_ir=GATE_IR,
        min_fitness=GATE_FITNESS,
        min_coverage=GATE_COVERAGE,
    )
    g3d = [
        r for r in rows if r["status"] == "rejected" and r["ir"] >= 1.0 and is_3d_w5_native_pos(r)
    ]
    g3d_w4 = [
        r for r in rows if r["status"] == "rejected" and r["ir"] >= 1.0 and is_3d_w4_native_pos(r)
    ]
    gb = [r for r in rows if is_b9279fc_gem(r)]
    neg = [r for r in rows if r["ir"] <= 0.0]
    acc_nat = [r for r in rows if r["status"] == "accepted" and not r["auto_negated"]]
    dedup = [r for r in rows if is_corr_dedup_rejf(r)]
    low05 = [r for r in rows if r["status"] == "rejected" and r["ir"] < 0.50]

    g3d_hits = sum(1 for r in g3d if passes_arena5_gate(r, cfg))
    g3d_w4_hits = sum(1 for r in g3d_w4 if passes_arena5_gate(r, cfg))
    gb_hits = sum(1 for r in gb if passes_arena5_gate(r, cfg))
    neg_leaks = sum(1 for r in neg if passes_arena5_gate(r, cfg))
    acc_hits = sum(1 for r in acc_nat if passes_arena5_gate(r, cfg))
    dedup_hits = sum(1 for r in dedup if passes_arena5_gate(r, cfg))
    low05_pure = sum(1 for r in low05 if passes_arena5_gate(r, cfg))
    low05_base = sum(1 for r in low05 if passes_arena5_gate(r, cfg_base))
    tot_base = sum(1 for r in rows if passes_arena5_gate(r, cfg_base))
    neg_max = max((r["margin_bps"] for r in neg), default=None)

    return {
        "config": cfg.to_dict(),
        "gems_3d_w5_ir10_hits": g3d_hits,
        "gems_3d_w5_ir10_total": len(g3d),
        "gems_3d_w5_ir10_recall": _rate(g3d_hits, len(g3d)),
        "gems_3d_w4_ir10_hits": g3d_w4_hits,
        "gems_3d_w4_ir10_total": len(g3d_w4),
        "gems_3d_w4_ir10_recall": _rate(g3d_w4_hits, len(g3d_w4)),
        "gems_b9279fc_ir09_hits": gb_hits,
        "gems_b9279fc_ir09_total": len(gb),
        "gems_b9279fc_ir09_recall": _rate(gb_hits, len(gb)),
        "neg_ir_leaks": neg_leaks,
        "neg_ir_total": len(neg),
        "neg_ir_interception": _rate(len(neg) - neg_leaks, len(neg)),
        "safety_gap_to_min_margin_bps": round(cfg.min_margin_bps - neg_max, 4)
        if neg_max is not None
        else None,
        "accepted_native_pos_hits": acc_hits,
        "accepted_native_pos_total": len(acc_nat),
        "accepted_native_pos_retention": _rate(acc_hits, len(acc_nat)),
        "corr_dedup_hits": dedup_hits,
        "corr_dedup_total": len(dedup),
        "corr_dedup_retention": _rate(dedup_hits, len(dedup)),
        "low_qual_ir050_pass_pure_5d": low05_pure,
        "low_qual_ir050_total": len(low05),
        "low_qual_ir050_pass_rate_pure_5d": _rate(low05_pure, len(low05)),
        "low_qual_ir050_pass_with_base_ir": low05_base,
        "total_admitted_with_base_ir": tot_base,
    }


def run_f8_sensitivity_analysis(
    val_rows: list[dict[str, Any]],
    full_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Run 3x3 (mbps x icir5) and 5D single-dim ±1-step sensitivity around frozen b9279fc."""
    grid_val: list[dict[str, Any]] = []
    grid_full: list[dict[str, Any]] = []
    for mbps in SENSITIVITY_MBPS_GRID:
        for icir5 in SENSITIVITY_ICIR5_GRID:
            cfg = Arena5GateConfig(
                min_rank_ic_5d=FROZEN_B9279FC_GATES.min_rank_ic_5d,
                min_rank_ic_ir_5d=icir5,
                min_margin_bps=mbps,
                max_two_sided_turnover=FROZEN_B9279FC_GATES.max_two_sided_turnover,
                min_rank_autocorr_1d=FROZEN_B9279FC_GATES.min_rank_autocorr_1d,
            )
            grid_val.append(_eval_compact_point(val_rows, cfg))
            grid_full.append(_eval_compact_point(full_rows, cfg))

    plateau_specs: list[tuple[str, Arena5GateConfig]] = [
        ("center_b9279fc", FROZEN_B9279FC_GATES),
        ("ic5_minus_0.001", Arena5GateConfig(0.008, 0.22, 15.0, 0.25, 0.80)),
        ("ic5_plus_0.001", Arena5GateConfig(0.010, 0.22, 15.0, 0.25, 0.80)),
        ("icir5_minus_0.02", Arena5GateConfig(0.009, 0.20, 15.0, 0.25, 0.80)),
        ("icir5_plus_0.03", Arena5GateConfig(0.009, 0.25, 15.0, 0.25, 0.80)),
        ("mbps_minus_3", Arena5GateConfig(0.009, 0.22, 12.0, 0.25, 0.80)),
        ("mbps_plus_3", Arena5GateConfig(0.009, 0.22, 18.0, 0.25, 0.80)),
        ("turnover_minus_0.05", Arena5GateConfig(0.009, 0.22, 15.0, 0.20, 0.80)),
        ("turnover_plus_0.05", Arena5GateConfig(0.009, 0.22, 15.0, 0.30, 0.80)),
        ("autocorr_minus_0.05", Arena5GateConfig(0.009, 0.22, 15.0, 0.25, 0.75)),
        ("autocorr_plus_0.05", Arena5GateConfig(0.009, 0.22, 15.0, 0.25, 0.85)),
    ]
    plateau_5d: list[dict[str, Any]] = [
        {
            "label": label,
            "validation_w4_w5r2": _eval_compact_point(val_rows, cfg),
            "full_5wave_incl_pilot": _eval_compact_point(full_rows, cfg),
        }
        for label, cfg in plateau_specs
    ]

    val_at_15 = [pt for pt in grid_val if pt["config"]["min_margin_bps"] == 15.0]
    val_icir5_recalls = {pt["gems_3d_w5_ir10_recall"] for pt in val_at_15}
    val_icir5_neg_blocks = {pt["neg_ir_interception"] for pt in val_at_15}
    val_icir5_plateau_flat = len(val_icir5_recalls) == 1 and val_icir5_neg_blocks == {1.0}

    return {
        "grid_3x3": {
            "validation_w4_w5r2": grid_val,
            "full_5wave_incl_pilot": grid_full,
        },
        "plateau_5d_single_dim": plateau_5d,
        "val_icir5_plateau_flat_at_mbps_15": val_icir5_plateau_flat,
    }


def evaluate_f8_verdict(
    splits: dict[str, dict[str, Any]],
    sensitivity: dict[str, Any],
) -> dict[str, Any]:
    """Compute formal Hypothesis F-8 deployment ruling for frozen b9279fc gates."""
    val = splits["validation_w4_w5r2"]
    full = splits["full_5wave_incl_pilot"]
    checks = {
        "val_3d_w5_ir10_recall_ge_85pct": (
            val["high_ir_3d_w5_native_rejf"]["rate_pure_5d"] >= F8_TARGET_3D_RECALL_MIN
        ),
        "val_neg_ir_interception_ge_99pct": (
            val["neg_ir_noise"]["interception_pure_5d"] >= F8_TARGET_NEG_IR_BLOCK_MIN
        ),
        "full_neg_ir_interception_ge_99pct": (
            full["neg_ir_noise"]["interception_pure_5d"] >= F8_TARGET_NEG_IR_BLOCK_MIN
        ),
        "val_icir5_plateau_flat": bool(sensitivity["val_icir5_plateau_flat_at_mbps_15"]),
    }
    passed = all(checks.values())
    return {
        "hypothesis": "F-8",
        "verdict": "PASS_DIRECT_DEPLOY" if passed else "FAIL_NEEDS_RETUNE",
        "can_deploy_b9279fc_without_retuning": passed,
        "checks": checks,
        "key_evidence": {
            "val_3d_w5_ir10_recall": val["high_ir_3d_w5_native_rejf"]["rate_pure_5d"],
            "val_neg_ir_interception": val["neg_ir_noise"]["interception_pure_5d"],
            "val_max_neg_ir_margin_bps": val["neg_ir_noise"]["max_margin_bps"],
            "val_safety_gap_bps": val["neg_ir_noise"]["safety_gap_to_min_margin_bps"],
            "full_3d_w5_ir10_recall": full["high_ir_3d_w5_native_rejf"]["rate_pure_5d"],
            "full_neg_ir_interception": full["neg_ir_noise"]["interception_pure_5d"],
            "full_max_neg_ir_margin_bps": full["neg_ir_noise"]["max_margin_bps"],
            "full_safety_gap_bps": full["neg_ir_noise"]["safety_gap_to_min_margin_bps"],
        },
        "regime_note": (
            "Mid-frequency Waves 4-5r2 exhibit slightly lower margin_bps (10.58-14.91 bps on "
            "10/66 missed native-positive Accepted and F#69251 at 14.10 bps). Keep "
            "min_margin_bps=15.0 for Arena 5 strict safety parity with fee_bps=15.0 (1x one-way "
            "coverage, +14.58 bps firewall above max neg-IR +0.4178 bps); note 12.0 as an optional "
            "documented sensitivity point if mid-frequency recall is later prioritized."
        ),
    }


def run_module_a_f8(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Execute complete Module A (Hypothesis F-8) multi-split OOS validation."""
    cal_rows = [r for r in rows if r["wave"] in CALIBRATION_WAVES]
    w4_rows = [r for r in rows if r["wave"] == "wave4"]
    w5_rows = [r for r in rows if r["wave"] == "wave5r2"]
    val_rows = [r for r in rows if r["wave"] in VALIDATION_WAVES]
    non_pilot_rows = [r for r in rows if r["wave"] in FIVE_WAVE_NON_PILOT]

    splits = {
        "calibration_w1_w3_incl_pilot": evaluate_arena5_split(cal_rows),
        "wave4_only": evaluate_arena5_split(w4_rows),
        "wave5r2_only": evaluate_arena5_split(w5_rows),
        "validation_w4_w5r2": evaluate_arena5_split(val_rows),
        "full_5wave_incl_pilot": evaluate_arena5_split(rows),
        "full_5wave_excl_pilot": evaluate_arena5_split(non_pilot_rows),
    }
    by_id = {r["id"]: r for r in rows}
    named_w5r2_check = [
        _compact_gate_diag(by_id[fid], FROZEN_B9279FC_GATES, FROZEN_B9279FC_GATES_WITH_BASE_IR)
        for fid in NAMED_W5R2_STARS
        if fid in by_id
    ]
    sensitivity = run_f8_sensitivity_analysis(val_rows, rows)
    verdict = evaluate_f8_verdict(splits, sensitivity)

    return {
        "frozen_gates_pure_5d": FROZEN_B9279FC_GATES.to_dict(),
        "frozen_gates_with_base_ir": FROZEN_B9279FC_GATES_WITH_BASE_IR.to_dict(),
        "splits": splits,
        "named_w5r2_stars_check": named_w5r2_check,
        "sensitivity": sensitivity,
        "f8_verdict": verdict,
    }


# ---------------------------------------------------------------------------
# Module B — Hypothesis F-9: FIFO |corr| >= 0.60 Dedup Loss Quantification
# ---------------------------------------------------------------------------


def _summarize_pair_deltas(
    pairs: list[dict[str, Any]],
    *,
    delta_ir_threshold: float,
) -> dict[str, Any]:
    n = len(pairs)
    if n == 0:
        return {
            "count": 0,
            "beats_anchor_count": 0,
            "beats_anchor_rate": 0.0,
            "beats_by_threshold_count": 0,
            "beats_by_threshold_rate": 0.0,
            "deltas": {},
        }
    beats_0 = sum(1 for p in pairs if p["delta_ir"] > 0.0)
    beats_thr = sum(1 for p in pairs if p["delta_ir"] >= delta_ir_threshold)
    delta_keys = (
        "delta_ir",
        "delta_top5_5d",
        "delta_margin_bps",
        "delta_corr_vol",
        "delta_corr_size",
        "delta_corr_liq",
        "delta_fitness",
    )
    deltas = {
        k: {
            "median": round(median(p[k] for p in pairs), 6),
            "mean": round(mean(p[k] for p in pairs), 6),
            "min": round(min(p[k] for p in pairs), 6),
            "max": round(max(p[k] for p in pairs), 6),
        }
        for k in delta_keys
    }
    return {
        "count": n,
        "beats_anchor_count": beats_0,
        "beats_anchor_rate": _rate(beats_0, n),
        "beats_by_threshold_count": beats_thr,
        "beats_by_threshold_rate": _rate(beats_thr, n),
        "deltas": deltas,
    }


def _simulate_cluster_replacement(
    by_anchor: dict[int, list[dict[str, Any]]],
    by_id: dict[int, dict[str, Any]],
    *,
    delta_ir_threshold: float,
    three_d_aware: bool = False,
) -> dict[str, Any]:
    """Simulate cluster Top-1 IR-dominant replacement (`|corr| >= 0.60`).

    When `three_d_aware=False`, replaces an anchor iff the cluster's highest-IR
    rejected candidate satisfies `delta_ir >= delta_ir_threshold` (strict > 0 when threshold==0).
    When `three_d_aware=True`, additionally allows a `delta_ir > 0` candidate that upgrades a
    non-3D anchor to full Wave-5r2 3D native-positive.
    """
    replacements: list[dict[str, Any]] = []
    new_3d_w5_ids: list[dict[str, Any]] = []
    new_3d_w4_ids: list[dict[str, Any]] = []

    for aid, plist in sorted(by_anchor.items()):
        anc = by_id[aid]
        anc_3d_w5 = is_3d_w5_native_pos(anc)
        anc_3d_w4 = is_3d_w4_native_pos(anc)

        best_ir = max(
            plist,
            key=lambda p: (p["rej_ir"], p["rej_top5_5d"], -p["rej_id"]),
        )
        chosen: dict[str, Any] | None = None
        trigger_rule = "ir_dom_threshold"
        meets_ir = (
            best_ir["delta_ir"] > 0.0
            if delta_ir_threshold == 0.0
            else best_ir["delta_ir"] >= delta_ir_threshold
        )
        if meets_ir:
            chosen = best_ir
        elif three_d_aware:
            upgraders = [
                p
                for p in plist
                if p["delta_ir"] > 0.0 and is_3d_w5_native_pos(by_id[p["rej_id"]]) and not anc_3d_w5
            ]
            if upgraders:
                chosen = max(
                    upgraders,
                    key=lambda p: (p["rej_ir"], p["rej_top5_5d"], -p["rej_id"]),
                )
                trigger_rule = "3d_upgrade_positive_dir"

        if chosen is None:
            continue

        rej = by_id[chosen["rej_id"]]
        rej_3d_w5 = is_3d_w5_native_pos(rej)
        rej_3d_w4 = is_3d_w4_native_pos(rej)
        style_warnings: list[str] = []
        if chosen["delta_corr_vol"] < -0.05:
            style_warnings.append(f"cvol_drop={chosen['delta_corr_vol']:+.4f}")
        if rej["corr_liq"] < 0.0:
            style_warnings.append(f"neg_cliq={rej['corr_liq']:+.4f}")
        if rej["leg"] != anc["leg"]:
            style_warnings.append(f"cross_leg={anc['leg']}->{rej['leg']}")

        entry = {
            "anchor_id": aid,
            "anchor_name": anc["name"],
            "anchor_wave": anc["wave"],
            "anchor_leg": anc["leg"],
            "anchor_auto_negated": anc["auto_negated"],
            "anchor_ir": round(anc["ir"], 3),
            "anchor_top5_5d": round(anc["top5_ann_excess_5d"], 4),
            "anchor_margin_bps": round(anc["margin_bps"], 2),
            "anchor_corr_vol": round(anc["corr_vol"], 4),
            "anchor_corr_size": round(anc["corr_size"], 4),
            "anchor_corr_liq": round(anc["corr_liq"], 4),
            "rej_id": rej["id"],
            "rej_name": rej["name"],
            "rej_wave": rej["wave"],
            "rej_leg": rej["leg"],
            "rej_auto_negated": rej["auto_negated"],
            "rej_ir": round(rej["ir"], 3),
            "rej_top5_5d": round(rej["top5_ann_excess_5d"], 4),
            "rej_margin_bps": round(rej["margin_bps"], 2),
            "rej_corr_vol": round(rej["corr_vol"], 4),
            "rej_corr_size": round(rej["corr_size"], 4),
            "rej_corr_liq": round(rej["corr_liq"], 4),
            "corr": round(chosen["corr"], 4),
            "collision_type": chosen["collision_type"],
            "cluster_size": len(plist),
            "trigger_rule": trigger_rule,
            "upgrades_to_3d_w5": rej_3d_w5 and not anc_3d_w5,
            "upgrades_to_3d_w4": rej_3d_w4 and not anc_3d_w4,
            "style_regression_warning": bool(style_warnings),
            "style_warning_reasons": style_warnings,
            "delta_ir": chosen["delta_ir"],
            "delta_top5_5d": chosen["delta_top5_5d"],
            "delta_margin_bps": chosen["delta_margin_bps"],
            "delta_corr_vol": chosen["delta_corr_vol"],
            "delta_corr_size": chosen["delta_corr_size"],
            "delta_corr_liq": chosen["delta_corr_liq"],
            "delta_fitness": chosen["delta_fitness"],
        }
        replacements.append(entry)
        if rej_3d_w5 and not anc_3d_w5:
            new_3d_w5_ids.append(
                {"anchor_id": aid, "rej_id": rej["id"], "delta_ir": round(chosen["delta_ir"], 4)}
            )
        if rej_3d_w4 and not anc_3d_w4:
            new_3d_w4_ids.append(
                {"anchor_id": aid, "rej_id": rej["id"], "delta_ir": round(chosen["delta_ir"], 4)}
            )

    replacements.sort(key=lambda x: (-x["delta_ir"], x["anchor_id"]))
    n_rep = len(replacements)
    n_intra = sum(1 for r in replacements if r["collision_type"] == "intra_wave")
    n_cross = n_rep - n_intra
    n_native_pos = sum(1 for r in replacements if not r["rej_auto_negated"])

    summary_deltas: dict[str, Any] = {}
    if n_rep > 0:
        for k in (
            "delta_ir",
            "delta_top5_5d",
            "delta_margin_bps",
            "delta_corr_vol",
            "delta_corr_size",
            "delta_corr_liq",
            "delta_fitness",
        ):
            summary_deltas[k] = {
                "median": round(median(r[k] for r in replacements), 6),
                "mean": round(mean(r[k] for r in replacements), 6),
            }

    return {
        "delta_ir_threshold": delta_ir_threshold,
        "three_d_aware": three_d_aware,
        "total_clusters": len(by_anchor),
        "replaceable_clusters": n_rep,
        "replaceable_intra_wave": n_intra,
        "replaceable_cross_wave": n_cross,
        "all_replacements_native_pos_count": n_native_pos,
        "style_warning_count": sum(1 for r in replacements if r["style_regression_warning"]),
        "net_new_3d_w5_accepted": len(new_3d_w5_ids),
        "net_new_3d_w5_details": new_3d_w5_ids,
        "net_new_3d_w4_accepted": len(new_3d_w4_ids),
        "net_new_3d_w4_details": new_3d_w4_ids,
        "cluster_deltas": summary_deltas,
        "replacements": replacements,
    }


def _build_reconciliation(scope_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Reconcile `status_note` corr_dedup vs exact & rounded 5-gate rejected counts."""
    dedup_ids = {r["id"] for r in scope_rows if is_corr_dedup_rejf(r)}
    exact_ids = {r["id"] for r in scope_rows if is_exact_5gate_rejf(r)}
    round_ids = {r["id"] for r in scope_rows if is_rounded_5gate_rejf(r)}
    by_id = {r["id"]: r for r in scope_rows}

    def _brief(fid: int) -> dict[str, Any]:
        r = by_id[fid]
        return {
            "id": r["id"],
            "name": r["name"],
            "wave": r["wave"],
            "ir": round(r["ir"], 6),
            "fitness": round(r["fitness"], 6),
            "rank_ic_1d": round(r["rank_ic_1d"], 6),
            "margin_bps": round(r["margin_bps"], 4),
            "coverage": round(r["coverage"], 6),
            "status_note": r["status_note"],
        }

    return {
        "corr_dedup_status_note_count": len(dedup_ids),
        "exact_5gate_rejf_count": len(exact_ids),
        "rounded_5gate_rejf_count": len(round_ids),
        "dup_not_exact_5gate": [_brief(fid) for fid in sorted(dedup_ids - exact_ids)],
        "exact_5gate_not_dup": [_brief(fid) for fid in sorted(exact_ids - dedup_ids)],
        "rounded_minus_exact_5gate": [_brief(fid) for fid in sorted(round_ids - exact_ids)],
    }


def audit_dedup_scope(
    all_rows: list[dict[str, Any]],
    target_waves: frozenset[str],
    *,
    delta_ir_threshold: float = DEFAULT_DELTA_IR_THRESHOLD,
) -> dict[str, Any]:
    """Quantify FIFO `|corr| >= 0.60` dedup loss & simulate IR-dominant replacement."""
    by_id = {r["id"]: r for r in all_rows}
    scope_rows = [r for r in all_rows if r["wave"] in target_waves]
    reconciliation = _build_reconciliation(scope_rows)

    pairs: list[dict[str, Any]] = []
    unparsed_exact_5gate: list[int] = []
    missing_anchor_pairs: list[dict[str, Any]] = []
    anchor_status_counts: Counter[str] = Counter()

    for r in scope_rows:
        if r["status"] != "rejected":
            continue
        parsed = parse_dup_status_note(r.get("status_note"))
        if parsed is None:
            if is_exact_5gate_rejf(r):
                unparsed_exact_5gate.append(r["id"])
            continue
        aid, corr = parsed
        anc = by_id.get(aid)
        if anc is None:
            missing_anchor_pairs.append({"rej_id": r["id"], "anchor_id": aid, "corr": corr})
            continue
        anchor_status_counts[anc["status"]] += 1
        collision_type = "intra_wave" if anc["wave"] == r["wave"] else "cross_wave"
        pairs.append(
            {
                "rej_id": r["id"],
                "rej_name": r["name"],
                "rej_wave": r["wave"],
                "rej_leg": r["leg"],
                "rej_auto_negated": r["auto_negated"],
                "rej_ir": r["ir"],
                "rej_top5_5d": r["top5_ann_excess_5d"],
                "rej_margin_bps": r["margin_bps"],
                "rej_corr_vol": r["corr_vol"],
                "rej_corr_size": r["corr_size"],
                "rej_corr_liq": r["corr_liq"],
                "rej_fitness": r["fitness"],
                "anchor_id": aid,
                "anchor_name": anc["name"],
                "anchor_wave": anc["wave"],
                "anchor_status": anc["status"],
                "anchor_ir": anc["ir"],
                "corr": corr,
                "collision_type": collision_type,
                "delta_ir": round(r["ir"] - anc["ir"], 6),
                "delta_top5_5d": round(r["top5_ann_excess_5d"] - anc["top5_ann_excess_5d"], 6),
                "delta_margin_bps": round(r["margin_bps"] - anc["margin_bps"], 6),
                "delta_corr_vol": round(r["corr_vol"] - anc["corr_vol"], 6),
                "delta_corr_size": round(r["corr_size"] - anc["corr_size"], 6),
                "delta_corr_liq": round(r["corr_liq"] - anc["corr_liq"], 6),
                "delta_fitness": round(r["fitness"] - anc["fitness"], 6),
            }
        )

    intra_pairs = [p for p in pairs if p["collision_type"] == "intra_wave"]
    cross_pairs = [p for p in pairs if p["collision_type"] == "cross_wave"]

    by_anchor: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for p in pairs:
        by_anchor[p["anchor_id"]].append(p)

    # Rank dedup black holes by absorbed count descending, then anchor_id
    black_holes: list[dict[str, Any]] = []
    for aid, plist in sorted(by_anchor.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        anc = by_id[aid]
        sorted_p = sorted(plist, key=lambda p: (-p["rej_ir"], p["rej_id"]))
        black_holes.append(
            {
                "anchor_id": aid,
                "anchor_name": anc["name"],
                "anchor_wave": anc["wave"],
                "anchor_leg": anc["leg"],
                "anchor_status": anc["status"],
                "anchor_auto_negated": anc["auto_negated"],
                "anchor_ir": round(anc["ir"], 3),
                "anchor_top5_5d": round(anc["top5_ann_excess_5d"], 4),
                "anchor_margin_bps": round(anc["margin_bps"], 2),
                "anchor_corr_vol": round(anc["corr_vol"], 4),
                "anchor_corr_size": round(anc["corr_size"], 4),
                "anchor_corr_liq": round(anc["corr_liq"], 4),
                "is_named_anchor": aid in NAMED_BLACK_HOLE_ANCHORS,
                "absorbed_total": len(plist),
                "absorbed_intra_wave": sum(1 for p in plist if p["collision_type"] == "intra_wave"),
                "absorbed_cross_wave": sum(1 for p in plist if p["collision_type"] == "cross_wave"),
                "beats_anchor_count": sum(1 for p in plist if p["delta_ir"] > 0.0),
                "beats_by_threshold_count": sum(
                    1 for p in plist if p["delta_ir"] >= delta_ir_threshold
                ),
                "top5_suppressed": [
                    {
                        "rej_id": p["rej_id"],
                        "rej_name": p["rej_name"],
                        "rej_wave": p["rej_wave"],
                        "rej_auto_negated": p["rej_auto_negated"],
                        "corr": round(p["corr"], 4),
                        "rej_ir": round(p["rej_ir"], 3),
                        "delta_ir": round(p["delta_ir"], 4),
                        "rej_top5_5d": round(p["rej_top5_5d"], 4),
                        "delta_top5_5d": round(p["delta_top5_5d"], 4),
                        "rej_margin_bps": round(p["rej_margin_bps"], 2),
                        "rej_corr_vol": round(p["rej_corr_vol"], 4),
                        "rej_corr_size": round(p["rej_corr_size"], 4),
                        "rej_corr_liq": round(p["rej_corr_liq"], 4),
                    }
                    for p in sorted_p[:5]
                ],
            }
        )

    strict_sim = _simulate_cluster_replacement(
        by_anchor, by_id, delta_ir_threshold=delta_ir_threshold, three_d_aware=False
    )
    three_d_aware_sim = _simulate_cluster_replacement(
        by_anchor, by_id, delta_ir_threshold=delta_ir_threshold, three_d_aware=True
    )
    threshold_sweep: list[dict[str, Any]] = []
    for thr in THRESHOLD_SWEEP_GRID:
        sim = _simulate_cluster_replacement(
            by_anchor, by_id, delta_ir_threshold=thr, three_d_aware=False
        )
        threshold_sweep.append(
            {
                "delta_ir_threshold": thr,
                "replaceable_clusters": sim["replaceable_clusters"],
                "cluster_deltas": sim["cluster_deltas"],
                "net_new_3d_w5_accepted": sim["net_new_3d_w5_accepted"],
                "net_new_3d_w4_accepted": sim["net_new_3d_w4_accepted"],
            }
        )

    return {
        "target_waves": sorted(target_waves),
        "reconciliation": reconciliation,
        "parsed_pair_count": len(pairs),
        "unparsed_exact_5gate_ids": unparsed_exact_5gate,
        "missing_anchor_pairs": missing_anchor_pairs,
        "anchor_status_counts": dict(sorted(anchor_status_counts.items())),
        "pairwise_summary": {
            "all": _summarize_pair_deltas(pairs, delta_ir_threshold=delta_ir_threshold),
            "intra_wave": _summarize_pair_deltas(
                intra_pairs, delta_ir_threshold=delta_ir_threshold
            ),
            "cross_wave": _summarize_pair_deltas(
                cross_pairs, delta_ir_threshold=delta_ir_threshold
            ),
        },
        "top_black_holes": black_holes[:12],
        "strict_ir_dom_replacement": strict_sim,
        "three_d_aware_replacement": three_d_aware_sim,
        "threshold_sweep": threshold_sweep,
    }


def evaluate_f9_verdict(pooled_audit: dict[str, Any]) -> dict[str, Any]:
    """Compute formal Hypothesis F-9 verdict on FIFO dedup Alpha loss."""
    intra = pooled_audit["pairwise_summary"]["intra_wave"]
    sim = pooled_audit["strict_ir_dom_replacement"]
    med_dir = sim["cluster_deltas"].get("delta_ir", {}).get("median", 0.0)
    checks = {
        "has_replaceable_clusters": sim["replaceable_clusters"] >= 1,
        "cluster_median_delta_ir_positive": med_dir > 0.0,
        "intra_wave_beat_rate_ge_35pct": intra["beats_anchor_rate"] >= 0.35,
    }
    passed = all(checks.values())
    return {
        "hypothesis": "F-9",
        "verdict": "PASS_SIGNIFICANT_FIFO_LOSS" if passed else "FAIL_NEGLIGIBLE_FIFO_LOSS",
        "checks": checks,
        "key_evidence": {
            "total_pairs": pooled_audit["parsed_pair_count"],
            "unique_clusters": sim["total_clusters"],
            "intra_wave_pairs": intra["count"],
            "intra_wave_beats_anchor_rate": intra["beats_anchor_rate"],
            "intra_wave_beats_by_threshold_rate": intra["beats_by_threshold_rate"],
            "replaceable_clusters": sim["replaceable_clusters"],
            "replaceable_intra_wave": sim["replaceable_intra_wave"],
            "replaceable_cross_wave": sim["replaceable_cross_wave"],
            "cluster_median_delta_ir": med_dir,
            "cluster_mean_delta_ir": sim["cluster_deltas"].get("delta_ir", {}).get("mean"),
            "cluster_median_delta_top5_5d": sim["cluster_deltas"]
            .get("delta_top5_5d", {})
            .get("median"),
            "cluster_median_delta_margin_bps": sim["cluster_deltas"]
            .get("delta_margin_bps", {})
            .get("median"),
            "net_new_3d_w5_accepted_strict": sim["net_new_3d_w5_accepted"],
            "net_new_3d_w5_accepted_3d_aware": pooled_audit["three_d_aware_replacement"][
                "net_new_3d_w5_accepted"
            ],
        },
    }


def run_module_b_f9(
    all_rows: list[dict[str, Any]],
    *,
    delta_ir_threshold: float = DEFAULT_DELTA_IR_THRESHOLD,
) -> dict[str, Any]:
    """Execute complete Module B (Hypothesis F-9) FIFO dedup audit across Wave 4 & Wave 5r2."""
    w4 = audit_dedup_scope(
        all_rows, frozenset({"wave4"}), delta_ir_threshold=delta_ir_threshold
    )
    w5 = audit_dedup_scope(
        all_rows, frozenset({"wave5r2"}), delta_ir_threshold=delta_ir_threshold
    )
    pooled = audit_dedup_scope(
        all_rows, VALIDATION_WAVES, delta_ir_threshold=delta_ir_threshold
    )
    return {
        "delta_ir_threshold": delta_ir_threshold,
        "wave4": w4,
        "wave5r2": w5,
        "pooled_wave4_wave5r2": pooled,
        "f9_verdict": evaluate_f9_verdict(pooled),
    }


# ---------------------------------------------------------------------------
# Full Pipeline & CLI Entry Point
# ---------------------------------------------------------------------------


def run_offline9_audit(
    raw_items: list[dict[str, Any]],
    *,
    max_factor_id: int | None = WAVE5R2_MAX_ID,
    delta_ir_threshold: float = DEFAULT_DELTA_IR_THRESHOLD,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Run both Module A (F-8) and Module B (F-9) on raw CLI items or flat fixtures."""
    rows, corpus_meta = normalize_and_filter_llm_factors(
        raw_items, max_factor_id=max_factor_id
    )
    mod_a = run_module_a_f8(rows)
    mod_b = run_module_b_f9(rows, delta_ir_threshold=delta_ir_threshold)
    report: dict[str, Any] = {
        "audit_id": "offline-9",
        "arena_id": OFFICIAL_ARENA_ID,
        "in_sample_cutoff": IN_SAMPLE_CUTOFF,
        "source_filter": "llm_only",
        "corpus_meta": corpus_meta,
        "module_a_f8_arena5_validation": mod_a,
        "module_b_f9_fifo_dedup_audit": mod_b,
        "summary": {
            "total_llm_factors": corpus_meta["total_llm_factors"],
            "calibration_total": corpus_meta["calibration_total"],
            "validation_total": corpus_meta["validation_total"],
            "f8_verdict": mod_a["f8_verdict"]["verdict"],
            "f9_verdict": mod_b["f9_verdict"]["verdict"],
            "zero_eval_keys_verified": True,
        },
    }
    assert_zero_eval_keys(report)
    return report, rows


def _load_items_from_file(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("items", "factors", "a4_factors"):
            if isinstance(payload.get(key), list):
                return payload[key]
    raise ValueError(f"Unsupported fixture/input JSON structure in {path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Offline-9 read-only audit: 5-wave Arena 5 (5d) OOS (F-8) & FIFO dedup (F-9)."
    )
    src_group = parser.add_mutually_exclusive_group()
    src_group.add_argument(
        "--input-json",
        type=Path,
        default=None,
        help="Read pre-fetched raw or flat sanitized JSON (zero CLI calls).",
    )
    src_group.add_argument(
        "--dry-run-fixture",
        type=Path,
        default=None,
        help="Offline mock fixture path (zero CLI/network calls).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("scratch/v2_m2_5wave_arena5_and_dedup_audit.json"),
        help="Output JSON report path (guarded by recursive zero-'eval'-key check).",
    )
    parser.add_argument(
        "--write-flat-cache",
        type=Path,
        default=None,
        help="Optional path to save sanitized flat LLM factor rows (zero 'eval' keys).",
    )
    parser.add_argument(
        "--delta-ir-threshold",
        type=float,
        default=DEFAULT_DELTA_IR_THRESHOLD,
        help="Minimum ΔIR threshold for IR-dominant replacement simulation (default: 0.15).",
    )
    parser.add_argument(
        "--no-max-id-cutoff",
        action="store_true",
        help="Disable default WAVE5R2_MAX_ID (70795) upper bound (e.g. custom fixtures).",
    )
    args = parser.parse_args(argv)

    input_path = args.input_json or args.dry_run_fixture
    if input_path is not None:
        raw_items = _load_items_from_file(input_path)
    else:
        raw_items = fetch_arena4_factors_readonly()

    max_fid = None if args.no_max_id_cutoff else WAVE5R2_MAX_ID
    report, flat_rows = run_offline9_audit(
        raw_items,
        max_factor_id=max_fid,
        delta_ir_threshold=args.delta_ir_threshold,
    )

    write_json_checked(report, args.out)
    if args.write_flat_cache is not None:
        write_json_checked({"in_sample_cutoff": IN_SAMPLE_CUTOFF, "factors": flat_rows}, args.write_flat_cache)

    cm = report["corpus_meta"]
    f8 = report["module_a_f8_arena5_validation"]["f8_verdict"]
    f9 = report["module_b_f9_fifo_dedup_audit"]["f9_verdict"]
    print(
        f"[offline-9] corpus={cm['total_llm_factors']} "
        f"(cal={cm['calibration_total']}, val={cm['validation_total']}, "
        f"excl_non_llm={cm['excluded_non_llm_counts']}, in_sample={cm['all_in_sample_le_2024_12_31']})"
    )
    print(
        f"[F-8] verdict={f8['verdict']} | "
        f"val_3d_recall={f8['key_evidence']['val_3d_w5_ir10_recall']*100:.2f}% | "
        f"val_neg_ir_block={f8['key_evidence']['val_neg_ir_interception']*100:.2f}% | "
        f"full_3d_recall={f8['key_evidence']['full_3d_w5_ir10_recall']*100:.2f}% | "
        f"full_neg_ir_block={f8['key_evidence']['full_neg_ir_interception']*100:.2f}%"
    )
    print(
        f"[F-9] verdict={f9['verdict']} | "
        f"pairs={f9['key_evidence']['total_pairs']} | "
        f"clusters={f9['key_evidence']['unique_clusters']} | "
        f"replaceable={f9['key_evidence']['replaceable_clusters']} "
        f"(intra={f9['key_evidence']['replaceable_intra_wave']}, cross={f9['key_evidence']['replaceable_cross_wave']}) | "
        f"med_dIR={f9['key_evidence']['cluster_median_delta_ir']:+.3f} | "
        f"new_3D_strict={f9['key_evidence']['net_new_3d_w5_accepted_strict']} | "
        f"new_3D_aware={f9['key_evidence']['net_new_3d_w5_accepted_3d_aware']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
