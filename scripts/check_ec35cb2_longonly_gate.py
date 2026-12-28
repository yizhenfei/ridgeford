"""Standalone Track A + F11 / ec35cb2 pure long-only four-hard-line gate CLI.

Evaluates composite alpha signal candidates against:
1. Track A three hard gates (all roles):
   - `|corr_vol| <= 0.25`
   - `corr_size >= +0.32`
   - `top10_one_sided_turnover_5d <= 0.18`
2. Role-specific F11 / ec35cb2 pure long-only hard lines:
   - `slow_leg`: `Top5_5d >= 9.0%`, `Top10_5d >= 8.0%`, `Top10_20d >= 7.0%`,
     `y2022_excess >= 5.8%`, `corr_size >= +0.435` (upgrade target; baseline anchor
     mode distinguishes `F#68490` baseline pass vs pending `+0.435` upgrade),
     `top200_overlap_vs_fast <= 0.17` OR `corr_vs_fast <= 0.28`.
   - `fast_leg`: `Top5_5d >= 9.5%`, `Top10_5d >= 8.8%`, `Top10_5d_IR >= 1.50`,
     `Top10_20d >= 8.0%`, `Top10_20d_IR >= 1.35`, `corr_vs_slow <= 0.28`,
     `to10_5d in [0.13, 0.18]`, `corr_size in [+0.36, +0.43]`.
   - `third_leg`: `cross_leg_overlap == 0`, `IR >= 2.20`, `Top10_5d >= 9.0%`,
     `y2022_excess >= 4.5%` (with `3.0%` advisory minimum buffer tier).
   - `track_a_only`: evaluates Track A three hard gates only.

HARD ISOLATION & BLIND-STATE GUARANTEES:
  - 100% offline stdlib-only: ZERO `qworker`, ZERO `qsuite`, ZERO network calls.
  - Rejects any input record carrying `end_date > "2024-12-31"` (blind-state guard).
  - Strictly emits zero `"eval"` dictionary keys in JSON outputs.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/check_ec35cb2_longonly_gate.py \\
        --input path/to/candidates.json \\
        --format markdown
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "ec35cb2-longonly-gate-v1"
IN_SAMPLE_CUTOFF = "2024-12-31"

VALID_ROLES: frozenset[str] = frozenset(
    {"slow_leg", "fast_leg", "third_leg", "track_a_only"}
)
VALID_SLOW_LEG_MODES: frozenset[str] = frozenset({"upgrade", "baseline"})

# Track A three hard gates
TRACK_A_MAX_ABS_CORR_VOL = 0.25
TRACK_A_MIN_CORR_SIZE = 0.32
TRACK_A_MAX_TO10_5D = 0.18

# Role: slow_leg
SLOW_MIN_TOP5_5D = 0.090
SLOW_MIN_TOP10_5D = 0.080
SLOW_MIN_TOP10_20D = 0.070
SLOW_MIN_Y2022_EXCESS = 0.058
SLOW_UPGRADE_MIN_CORR_SIZE = 0.435
SLOW_MAX_TOP200_OVERLAP_VS_FAST = 0.17
SLOW_MAX_CORR_VS_FAST = 0.28

# Role: fast_leg
FAST_MIN_TOP5_5D = 0.095
FAST_MIN_TOP10_5D = 0.088
FAST_MIN_TOP10_5D_IR = 1.50
FAST_MIN_TOP10_20D = 0.080
FAST_MIN_TOP10_20D_IR = 1.35
FAST_MAX_CORR_VS_SLOW = 0.28
FAST_MIN_TO10_5D = 0.13
FAST_MAX_TO10_5D = 0.18
FAST_MIN_CORR_SIZE = 0.36
FAST_MAX_CORR_SIZE = 0.43

# Role: third_leg
THIRD_REQUIRED_CROSS_LEG_OVERLAP = 0
THIRD_MIN_IR = 2.20
THIRD_MIN_TOP10_5D = 0.090
THIRD_MIN_Y2022_EXCESS = 0.045
THIRD_MIN_Y2022_BUFFER = 0.030


def _to_finite_float(value: Any) -> float | None:
    """Convert numeric input to finite float; reject bool, None, strings, and NaN/Inf."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        return None
    num = float(value)
    if not math.isfinite(num):
        return None
    return num


def _to_exact_int(value: Any) -> int | None:
    """Accept exact non-bool integers only (rejects bool, float, None, strings)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _extract_float(record: dict[str, Any], *keys: str) -> float | None:
    """Return the first present finite float matching any alias key."""
    for key in keys:
        if key in record:
            return _to_finite_float(record.get(key))
    return None


def _extract_y2022_excess(record: dict[str, Any]) -> float | None:
    """Extract 2022 annual excess return from direct key or yearly_breakdown fallback."""
    if "y2022_excess" in record:
        return _to_finite_float(record.get("y2022_excess"))
    yearly = record.get("yearly_breakdown")
    if isinstance(yearly, dict):
        entry = yearly.get("2022")
        if entry is None:
            entry = yearly.get(2022)
        if isinstance(entry, dict):
            return _to_finite_float(entry.get("ann_excess_return"))
        return _to_finite_float(entry)
    return None


def _validate_blind_cutoff(record: dict[str, Any]) -> None:
    """Fail closed if a candidate record exposes dates strictly past 2024-12-31."""
    end_date = record.get("end_date")
    if end_date is not None:
        end_str = str(end_date).strip()
        if end_str and end_str > IN_SAMPLE_CUTOFF:
            fid = record.get("factor_id", "unknown")
            raise ValueError(
                f"Blind-state guard triggered for factor {fid}: "
                f"end_date={end_str!r} exceeds in-sample cutoff {IN_SAMPLE_CUTOFF!r}"
            )


def _record_check(
    checks: dict[str, dict[str, Any]],
    gate_name: str,
    *,
    passed: bool | None,
    actual: Any,
    threshold: str,
    status: str | None = None,
) -> None:
    if status is None:
        status = "PASS" if passed else "FAIL"
    checks[gate_name] = {
        "status": status,
        "actual": actual,
        "threshold": threshold,
    }


def _eval_track_a(
    record: dict[str, Any],
    checks: dict[str, dict[str, Any]],
) -> list[str]:
    failed: list[str] = []

    corr_vol = _extract_float(record, "corr_vol")
    ok_vol = corr_vol is not None and abs(corr_vol) <= TRACK_A_MAX_ABS_CORR_VOL
    _record_check(
        checks,
        "track_a_corr_vol",
        passed=ok_vol,
        actual=corr_vol,
        threshold=f"|corr_vol| <= {TRACK_A_MAX_ABS_CORR_VOL:.2f}",
    )
    if not ok_vol:
        failed.append("track_a_corr_vol")

    corr_size = _extract_float(record, "corr_size")
    ok_size = corr_size is not None and corr_size >= TRACK_A_MIN_CORR_SIZE
    _record_check(
        checks,
        "track_a_corr_size",
        passed=ok_size,
        actual=corr_size,
        threshold=f"corr_size >= +{TRACK_A_MIN_CORR_SIZE:.2f}",
    )
    if not ok_size:
        failed.append("track_a_corr_size")

    to10_5d = _extract_float(record, "top10_one_sided_turnover_5d", "to10_5d")
    ok_to10 = to10_5d is not None and to10_5d <= TRACK_A_MAX_TO10_5D
    _record_check(
        checks,
        "track_a_to10_5d",
        passed=ok_to10,
        actual=to10_5d,
        threshold=f"to10_5d <= {TRACK_A_MAX_TO10_5D:.2f}",
    )
    if not ok_to10:
        failed.append("track_a_to10_5d")

    return failed


def evaluate_signal(
    record: dict[str, Any],
    role: str | None = None,
    *,
    slow_leg_mode: str | None = None,
    require_cross_leg: bool = False,
) -> dict[str, Any]:
    """Evaluate one signal candidate against Track A and role-specific F11 / ec35cb2 gates."""
    _validate_blind_cutoff(record)

    resolved_role = role if role is not None else record.get("role")
    if resolved_role not in VALID_ROLES:
        raise ValueError(
            f"Unsupported role {resolved_role!r}; expected one of {sorted(VALID_ROLES)}"
        )

    if slow_leg_mode is not None:
        resolved_slow_mode = slow_leg_mode
    elif record.get("slow_leg_mode") is not None:
        resolved_slow_mode = str(record["slow_leg_mode"])
    elif record.get("is_baseline_anchor") is True:
        resolved_slow_mode = "baseline"
    else:
        resolved_slow_mode = "upgrade"

    if resolved_slow_mode not in VALID_SLOW_LEG_MODES:
        raise ValueError(
            f"Unsupported slow_leg_mode {resolved_slow_mode!r}; "
            f"expected one of {sorted(VALID_SLOW_LEG_MODES)}"
        )

    checks: dict[str, dict[str, Any]] = {}
    pending_checks: list[str] = []
    notes: list[str] = []

    track_a_failed = _eval_track_a(record, checks)
    track_a_pass = len(track_a_failed) == 0

    top5_5d = _extract_float(record, "top5_ann_excess_5d", "top5_5d")
    top10_5d = _extract_float(record, "top10_ann_excess_5d", "top10_5d")
    top10_5d_ir = _extract_float(record, "top10_ir_5d", "top10_5d_ir")
    top10_20d = _extract_float(record, "top10_ann_excess_20d", "top10_20d")
    top10_20d_ir = _extract_float(record, "top10_ir_20d", "top10_20d_ir")
    to10_5d = _extract_float(record, "top10_one_sided_turnover_5d", "to10_5d")
    corr_size = _extract_float(record, "corr_size")
    ir_val = _extract_float(record, "ir")
    y2022 = _extract_y2022_excess(record)

    extra_fields: dict[str, Any] = {}

    if resolved_role == "track_a_only":
        failed_gates = list(track_a_failed)

    elif resolved_role == "slow_leg":
        base_role_failed: list[str] = []

        ok_t5 = top5_5d is not None and top5_5d >= SLOW_MIN_TOP5_5D
        _record_check(
            checks,
            "slow_top5_5d",
            passed=ok_t5,
            actual=top5_5d,
            threshold=f"Top5_5d >= {SLOW_MIN_TOP5_5D:.1%}",
        )
        if not ok_t5:
            base_role_failed.append("slow_top5_5d")

        ok_t10_5d = top10_5d is not None and top10_5d >= SLOW_MIN_TOP10_5D
        _record_check(
            checks,
            "slow_top10_5d",
            passed=ok_t10_5d,
            actual=top10_5d,
            threshold=f"Top10_5d >= {SLOW_MIN_TOP10_5D:.1%}",
        )
        if not ok_t10_5d:
            base_role_failed.append("slow_top10_5d")

        ok_t10_20d = top10_20d is not None and top10_20d >= SLOW_MIN_TOP10_20D
        _record_check(
            checks,
            "slow_top10_20d",
            passed=ok_t10_20d,
            actual=top10_20d,
            threshold=f"Top10_20d >= {SLOW_MIN_TOP10_20D:.1%}",
        )
        if not ok_t10_20d:
            base_role_failed.append("slow_top10_20d")

        ok_y22 = y2022 is not None and y2022 >= SLOW_MIN_Y2022_EXCESS
        _record_check(
            checks,
            "slow_y2022_excess",
            passed=ok_y22,
            actual=y2022,
            threshold=f"y2022_excess >= {SLOW_MIN_Y2022_EXCESS:.1%}",
        )
        if not ok_y22:
            base_role_failed.append("slow_y2022_excess")

        ok_sz_up = corr_size is not None and corr_size >= SLOW_UPGRADE_MIN_CORR_SIZE
        _record_check(
            checks,
            "slow_corr_size_upgrade",
            passed=ok_sz_up,
            actual=corr_size,
            threshold=f"corr_size >= +{SLOW_UPGRADE_MIN_CORR_SIZE:.3f}",
        )

        ov_fast = _extract_float(record, "top200_overlap_vs_fast")
        corr_fast = _extract_float(record, "corr_vs_fast")
        has_ov = "top200_overlap_vs_fast" in record and record.get("top200_overlap_vs_fast") is not None
        has_cf = "corr_vs_fast" in record and record.get("corr_vs_fast") is not None
        cross_threshold = (
            f"top200_overlap_vs_fast <= {SLOW_MAX_TOP200_OVERLAP_VS_FAST:.2f} "
            f"OR corr_vs_fast <= {SLOW_MAX_CORR_VS_FAST:.2f}"
        )
        if has_ov or has_cf:
            ok_ov = ov_fast is not None and ov_fast <= SLOW_MAX_TOP200_OVERLAP_VS_FAST
            ok_cf = corr_fast is not None and corr_fast <= SLOW_MAX_CORR_VS_FAST
            if has_ov and has_cf:
                ok_cross = ok_ov or ok_cf
            elif has_ov:
                ok_cross = ok_ov
            else:
                ok_cross = ok_cf
            _record_check(
                checks,
                "slow_cross_leg_vs_fast",
                passed=ok_cross,
                actual={
                    "top200_overlap_vs_fast": ov_fast,
                    "corr_vs_fast": corr_fast,
                },
                threshold=cross_threshold,
            )
            if not ok_cross:
                base_role_failed.append("slow_cross_leg_vs_fast")
        elif require_cross_leg:
            _record_check(
                checks,
                "slow_cross_leg_vs_fast",
                passed=False,
                actual=None,
                threshold=cross_threshold,
            )
            base_role_failed.append("slow_cross_leg_vs_fast")
        else:
            _record_check(
                checks,
                "slow_cross_leg_vs_fast",
                passed=None,
                actual=None,
                threshold=cross_threshold,
                status="SKIPPED_NOT_PROVIDED",
            )
            pending_checks.append("slow_cross_leg_vs_fast")

        baseline_failed_gates = list(track_a_failed) + base_role_failed
        upgrade_failed_gates = list(baseline_failed_gates)
        if not ok_sz_up:
            upgrade_failed_gates.append("slow_corr_size_upgrade")

        baseline_longonly_pass = len(baseline_failed_gates) == 0
        upgrade_pass = len(upgrade_failed_gates) == 0
        corr_size_gap = (
            round(SLOW_UPGRADE_MIN_CORR_SIZE - corr_size, 6)
            if corr_size is not None and corr_size < SLOW_UPGRADE_MIN_CORR_SIZE
            else 0.0
        )

        upgrade_gap_notes: list[str] = []
        if not ok_sz_up:
            if corr_size is not None:
                upgrade_gap_notes.append(
                    f"corr_size {corr_size:+.4f} < +{SLOW_UPGRADE_MIN_CORR_SIZE:.3f} "
                    f"(gap {corr_size_gap:.4f} to upgrade gate)"
                )
            else:
                upgrade_gap_notes.append(
                    f"corr_size missing or invalid for upgrade gate >= +{SLOW_UPGRADE_MIN_CORR_SIZE:.3f}"
                )

        if resolved_slow_mode == "baseline":
            failed_gates = baseline_failed_gates
            if baseline_longonly_pass and not upgrade_pass:
                notes.append(
                    "baseline anchor PASS; pending upgrade: " + "; ".join(upgrade_gap_notes)
                )
        else:
            failed_gates = upgrade_failed_gates
            if baseline_longonly_pass and not upgrade_pass:
                notes.append(
                    "meets baseline long-only gates; intercepted on upgrade gate: "
                    + "; ".join(upgrade_gap_notes)
                )

        extra_fields = {
            "slow_leg_mode": resolved_slow_mode,
            "baseline_longonly_pass": baseline_longonly_pass,
            "baseline_failed_gates": baseline_failed_gates,
            "upgrade_pass": upgrade_pass,
            "upgrade_failed_gates": upgrade_failed_gates,
            "corr_size_gap_to_upgrade": corr_size_gap,
            "upgrade_gap_notes": upgrade_gap_notes,
        }

    elif resolved_role == "fast_leg":
        failed_gates = list(track_a_failed)

        ok_t5 = top5_5d is not None and top5_5d >= FAST_MIN_TOP5_5D
        _record_check(
            checks,
            "fast_top5_5d",
            passed=ok_t5,
            actual=top5_5d,
            threshold=f"Top5_5d >= {FAST_MIN_TOP5_5D:.1%}",
        )
        if not ok_t5:
            failed_gates.append("fast_top5_5d")

        ok_t10_5d = top10_5d is not None and top10_5d >= FAST_MIN_TOP10_5D
        _record_check(
            checks,
            "fast_top10_5d",
            passed=ok_t10_5d,
            actual=top10_5d,
            threshold=f"Top10_5d >= {FAST_MIN_TOP10_5D:.1%}",
        )
        if not ok_t10_5d:
            failed_gates.append("fast_top10_5d")

        ok_t10_5d_ir = top10_5d_ir is not None and top10_5d_ir >= FAST_MIN_TOP10_5D_IR
        _record_check(
            checks,
            "fast_top10_5d_ir",
            passed=ok_t10_5d_ir,
            actual=top10_5d_ir,
            threshold=f"Top10_5d_IR >= {FAST_MIN_TOP10_5D_IR:.2f}",
        )
        if not ok_t10_5d_ir:
            failed_gates.append("fast_top10_5d_ir")

        ok_t10_20d = top10_20d is not None and top10_20d >= FAST_MIN_TOP10_20D
        _record_check(
            checks,
            "fast_top10_20d",
            passed=ok_t10_20d,
            actual=top10_20d,
            threshold=f"Top10_20d >= {FAST_MIN_TOP10_20D:.1%}",
        )
        if not ok_t10_20d:
            failed_gates.append("fast_top10_20d")

        ok_t10_20d_ir = top10_20d_ir is not None and top10_20d_ir >= FAST_MIN_TOP10_20D_IR
        _record_check(
            checks,
            "fast_top10_20d_ir",
            passed=ok_t10_20d_ir,
            actual=top10_20d_ir,
            threshold=f"Top10_20d_IR >= {FAST_MIN_TOP10_20D_IR:.2f}",
        )
        if not ok_t10_20d_ir:
            failed_gates.append("fast_top10_20d_ir")

        has_cs = "corr_vs_slow" in record and record.get("corr_vs_slow") is not None
        corr_slow = _extract_float(record, "corr_vs_slow")
        cs_threshold = f"corr_vs_slow <= {FAST_MAX_CORR_VS_SLOW:.2f}"
        if has_cs:
            ok_cs = corr_slow is not None and corr_slow <= FAST_MAX_CORR_VS_SLOW
            _record_check(
                checks,
                "fast_corr_vs_slow",
                passed=ok_cs,
                actual=corr_slow,
                threshold=cs_threshold,
            )
            if not ok_cs:
                failed_gates.append("fast_corr_vs_slow")
        elif require_cross_leg:
            _record_check(
                checks,
                "fast_corr_vs_slow",
                passed=False,
                actual=None,
                threshold=cs_threshold,
            )
            failed_gates.append("fast_corr_vs_slow")
        else:
            _record_check(
                checks,
                "fast_corr_vs_slow",
                passed=None,
                actual=None,
                threshold=cs_threshold,
                status="SKIPPED_NOT_PROVIDED",
            )
            pending_checks.append("fast_corr_vs_slow")

        ok_to_rng = to10_5d is not None and FAST_MIN_TO10_5D <= to10_5d <= FAST_MAX_TO10_5D
        _record_check(
            checks,
            "fast_to10_5d_range",
            passed=ok_to_rng,
            actual=to10_5d,
            threshold=f"to10_5d in [{FAST_MIN_TO10_5D:.2f}, {FAST_MAX_TO10_5D:.2f}]",
        )
        if not ok_to_rng:
            failed_gates.append("fast_to10_5d_range")

        ok_sz_rng = (
            corr_size is not None and FAST_MIN_CORR_SIZE <= corr_size <= FAST_MAX_CORR_SIZE
        )
        _record_check(
            checks,
            "fast_corr_size_range",
            passed=ok_sz_rng,
            actual=corr_size,
            threshold=f"corr_size in [+{FAST_MIN_CORR_SIZE:.2f}, +{FAST_MAX_CORR_SIZE:.2f}]",
        )
        if not ok_sz_rng:
            failed_gates.append("fast_corr_size_range")

    else:  # third_leg
        failed_gates = list(track_a_failed)

        has_ov3 = "cross_leg_overlap" in record and record.get("cross_leg_overlap") is not None
        ov3 = _to_exact_int(record.get("cross_leg_overlap")) if has_ov3 else None
        ov3_threshold = f"cross_leg_overlap == {THIRD_REQUIRED_CROSS_LEG_OVERLAP}"
        if has_ov3:
            ok_ov3 = ov3 is not None and ov3 == THIRD_REQUIRED_CROSS_LEG_OVERLAP
            _record_check(
                checks,
                "third_cross_leg_overlap",
                passed=ok_ov3,
                actual=record.get("cross_leg_overlap"),
                threshold=ov3_threshold,
            )
            if not ok_ov3:
                failed_gates.append("third_cross_leg_overlap")
        elif require_cross_leg:
            _record_check(
                checks,
                "third_cross_leg_overlap",
                passed=False,
                actual=None,
                threshold=ov3_threshold,
            )
            failed_gates.append("third_cross_leg_overlap")
        else:
            _record_check(
                checks,
                "third_cross_leg_overlap",
                passed=None,
                actual=None,
                threshold=ov3_threshold,
                status="SKIPPED_NOT_PROVIDED",
            )
            pending_checks.append("third_cross_leg_overlap")

        ok_ir = ir_val is not None and ir_val >= THIRD_MIN_IR
        _record_check(
            checks,
            "third_ir",
            passed=ok_ir,
            actual=ir_val,
            threshold=f"IR >= {THIRD_MIN_IR:.2f}",
        )
        if not ok_ir:
            failed_gates.append("third_ir")

        ok_t10_5d = top10_5d is not None and top10_5d >= THIRD_MIN_TOP10_5D
        _record_check(
            checks,
            "third_top10_5d",
            passed=ok_t10_5d,
            actual=top10_5d,
            threshold=f"Top10_5d >= {THIRD_MIN_TOP10_5D:.1%}",
        )
        if not ok_t10_5d:
            failed_gates.append("third_top10_5d")

        ok_y22 = y2022 is not None and y2022 >= THIRD_MIN_Y2022_EXCESS
        y22_buf_pass = y2022 is not None and y2022 >= THIRD_MIN_Y2022_BUFFER
        if ok_y22:
            y22_tier = "PASS_PRIMARY"
        elif y22_buf_pass:
            y22_tier = "BUFFER_ONLY_BELOW_PRIMARY"
            notes.append(
                f"y2022_excess {y2022:+.2%} below primary 4.5% but >= 3.0% min buffer"
            )
        else:
            y22_tier = "BELOW_MIN_BUFFER"
        _record_check(
            checks,
            "third_y2022_excess",
            passed=ok_y22,
            actual=y2022,
            threshold=(
                f"y2022_excess >= {THIRD_MIN_Y2022_EXCESS:.1%} "
                f"(min buffer ref {THIRD_MIN_Y2022_BUFFER:.1%})"
            ),
        )
        if not ok_y22:
            failed_gates.append("third_y2022_excess")

        extra_fields = {
            "y2022_min_buffer_pass": y22_buf_pass,
            "y2022_buffer_tier": y22_tier,
        }

    verdict = "PASS" if not failed_gates else "INTERCEPT"

    result: dict[str, Any] = {
        "factor_id": record.get("factor_id"),
        "factor_set_id": record.get("factor_set_id"),
        "combine_id": record.get("combine_id"),
        "name": record.get("name"),
        "role": resolved_role,
        "verdict": verdict,
        "track_a_pass": track_a_pass,
        "track_a_failed_gates": track_a_failed,
        "failed_gates": failed_gates,
        "pending_checks": pending_checks,
        "notes": notes,
        "checks": checks,
    }
    result.update(extra_fields)
    return result


def evaluate_batch(
    records: list[dict[str, Any]],
    *,
    default_role: str | None = None,
    slow_leg_mode: str | None = None,
    require_cross_leg: bool = False,
) -> dict[str, Any]:
    """Evaluate a batch of signal candidates and produce a structured report."""
    results = [
        evaluate_signal(
            rec,
            role=default_role if rec.get("role") is None else None,
            slow_leg_mode=slow_leg_mode,
            require_cross_leg=require_cross_leg,
        )
        for rec in records
    ]
    pass_count = sum(1 for r in results if r["verdict"] == "PASS")
    intercept_count = len(results) - pass_count
    track_a_pass_count = sum(1 for r in results if r["track_a_pass"])
    pending_count = sum(1 for r in results if r["pending_checks"])

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "in_sample_cutoff": IN_SAMPLE_CUTOFF,
        "require_cross_leg": require_cross_leg,
        "summary": {
            "total": len(results),
            "pass_count": pass_count,
            "intercept_count": intercept_count,
            "track_a_pass_count": track_a_pass_count,
            "pending_cross_leg_count": pending_count,
        },
        "results": results,
    }


def render_markdown(report: dict[str, Any]) -> str:
    """Render a clean Markdown adjudication table for batch gate outputs."""
    summary = report["summary"]
    lines = [
        "# Track A + F11 / ec35cb2 纯多头四硬线门禁裁决表",
        "",
        f"- **Schema**：`{report['schema_version']}`",
        f"- **样本内截止日**：`{report['in_sample_cutoff']}`",
        (
            f"- **汇总**：共 `{summary['total']}` 条 | `PASS = {summary['pass_count']}` | "
            f"`INTERCEPT = {summary['intercept_count']}` | "
            f"轨道 A 通过 `{summary['track_a_pass_count']}/{summary['total']}` | "
            f"待补跨腿指标 `{summary['pending_cross_leg_count']}`"
        ),
        "",
        "| Factor ID | Name | Role | Track A | Verdict | Failed Gates | Notes |",
        "|---:|---|---|:---:|:---:|---|---|",
    ]
    for r in report["results"]:
        fid = f"F#{r['factor_id']}" if r.get("factor_id") is not None else "—"
        name = f"`{r['name']}`" if r.get("name") else "—"
        track_a = "PASS" if r["track_a_pass"] else "FAIL"
        verdict = f"**{r['verdict']}**"
        failed = ", ".join(f"`{g}`" for g in r["failed_gates"]) if r["failed_gates"] else "—"
        note_parts = list(r.get("notes") or [])
        if r.get("pending_checks"):
            note_parts.append("pending: " + ", ".join(r["pending_checks"]))
        notes_str = "; ".join(note_parts) if note_parts else "—"
        lines.append(
            f"| {fid} | {name} | `{r['role']}` | {track_a} | {verdict} | {failed} | {notes_str} |"
        )
    lines.append("")
    return "\n".join(lines)


def load_input_records(path: Path) -> list[dict[str, Any]]:
    """Load candidates from a JSON list, {'candidates': [...]}, {'signals': [...]}, or single dict."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, list):
        if not all(isinstance(item, dict) for item in payload):
            raise ValueError("Input JSON list must contain only objects")
        return payload
    if isinstance(payload, dict):
        for wrapper_key in ("candidates", "signals"):
            if wrapper_key in payload:
                items = payload[wrapper_key]
                if not isinstance(items, list) or not all(
                    isinstance(item, dict) for item in items
                ):
                    raise ValueError(
                        f"Input JSON {wrapper_key!r} must be a list of objects"
                    )
                return items
        return [payload]
    raise ValueError("Input JSON must be an object or a list of objects")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate signals against Track A and F11 / ec35cb2 long-only hard gates."
    )
    parser.add_argument("--input", type=Path, required=True, help="Input JSON path.")
    parser.add_argument(
        "--role",
        choices=sorted(VALID_ROLES),
        default=None,
        help="Default role for records that omit 'role'.",
    )
    parser.add_argument(
        "--slow-leg-mode",
        choices=sorted(VALID_SLOW_LEG_MODES),
        default=None,
        help="Override slow_leg mode ('upgrade' enforces corr_size >= +0.435; 'baseline' keeps anchor check separate).",
    )
    parser.add_argument(
        "--require-cross-leg",
        action="store_true",
        help="Fail closed when cross-leg overlap/correlation metrics are omitted.",
    )
    parser.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        help="Stdout format when neither --json-out nor --md-out suppresses output.",
    )
    parser.add_argument("--json-out", type=Path, default=None, help="Optional JSON output path.")
    parser.add_argument("--md-out", type=Path, default=None, help="Optional Markdown output path.")
    parser.add_argument(
        "--fail-on-intercept",
        action="store_true",
        help="Exit with status 1 if any candidate verdict is INTERCEPT.",
    )
    args = parser.parse_args(argv)

    records = load_input_records(args.input)
    report = evaluate_batch(
        records,
        default_role=args.role,
        slow_leg_mode=args.slow_leg_mode,
        require_cross_leg=args.require_cross_leg,
    )
    json_text = json.dumps(report, indent=2, ensure_ascii=False)
    md_text = render_markdown(report)

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json_text + "\n", encoding="utf-8")
    if args.md_out is not None:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(md_text, encoding="utf-8")

    if args.json_out is None and args.md_out is None:
        sys.stdout.write(json_text + "\n" if args.format == "json" else md_text)

    if args.fail_on_intercept and report["summary"]["intercept_count"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
