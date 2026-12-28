#!/usr/bin/env python3
"""Pre-Deployment Platform Acceptance Scaffold for QSuite Req 3/3, Req 5 & Req 6.

Dual-mode (`--mode mock` / `--mode live`) independent acceptance engine covering:
  - Requirement 3/3 (`fixed_weights` meta-combine):
      * Check R3-1: Daily NAV & holdings alignment accuracy (`fixed_weights` single-slot
                    export vs `build_id=58` multi-slot `alpha + alpha_b [+ alpha_c]`
                    export), distinguishing exact parity vs expected cross-sectional
                    standardization-order variance vs out-of-tolerance drift.
      * Check R3-2: Member maximum `discovery_end_date` watermark inheritance and strict
                    `< 2025-01-01` OOS blind-state circuit breaker.
      * Check R3-3: PR #253 terminal `voided` study `HTTP 409 Conflict` read-only hard
                    lock probe with zero side-effect readback verification.
  - Requirement 5 (`positions.csv` appended Shenwan sector columns):
      * Check R5-1: Strict 8-column backward-compatible prefix preservation + appended
                    `sector_code`, `sector_name` tail columns.
      * Check R5-2: Daily stock sector normalized weight sum within `[99.95%, 100.05%]`,
                    null/unmapped rate within tolerance, plus suspended/delisting stock
                    sector coverage reporting.
      * Check R5-3: Exact reconciliation of `positions.csv`-recomputed `avg_sector_count`,
                    `top3_sector_weight`, and `max_single_sector_weight` against
                    `export.json["summary"]["holdings_attribution"]` (`<= 0.05%`).
      * Check R5-4: Direct single-table `RL5 <= 20%` daily sector cap patrol (`>= 19.0%`
                    WARNING, `> 20.0%` for `> 2` consecutive days CRITICAL), strictly
                    aligned with `scripts/v2_eod_reconcile.py`.
  - Requirement 6 (`qsuite data daily` read-only stock daily bar export CLI):
      * Check R6-1: Schema (9 required + 3 optional columns), explicit `AdjPrice / RawPrice`
                    price-basis marking, CLI flags (`--symbols/--symbols-file/--start/--end/
                    --fields/--format csv|parquet/--out`), and pre-Segment-1 prewarm
                    positive probe (`2017-12-01..2017-12-29`, `200 OK`, `rows > 0`).
      * Check R6-2: Missing `--study` hard rejection in clean temp dir without `.qsuite.toml`
                    (`HTTP 400 / 403` and zero output file).
      * Check R6-3: OOS boundary hard rejection (OOS firewall: `--end > unlocked_end_date`
                    must return `HTTP 403 / 409` with zero file/row output; silent truncation
                    returning `200` is a hard `FAIL`).
      * Check R6-4: Cross-source consistency vs `liq_202311_202402.csv` (`2023-11-01..2024-02-29`)
                    covering `symbol x trade_date` coverage, `amount`/`volume` relative error
                    with explicit unit-conversion handling, and `max(trade_date) <= 2024-12-31`.

HARD SAFETY GUARANTEES:
  - `--mode mock` is 100% offline (zero network / QSuite write calls; `11/11 PASS`).
  - `--mode live` unconditionally forbids write probes against protected Studies
    `{22, 23, 24}`, asserts target study status == `voided` before R3-3, and strictly
    enforces `max(trade_date) < 2025-01-01` across all data outputs.

Usage:
    # Offline mock end-to-end verification (zero live writes, 11/11 PASS)
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/accept_qsuite_req3_req5_scaffold.py --mode mock --markdown

    # Post-deployment live acceptance (run only after platform release)
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/accept_qsuite_req3_req5_scaffold.py --mode live \\
        --study 24 --fixed-bt <BT_FIXED> --multislot-bt <BT_MULTI> \\
        --meta-factor <FID_META> --member-factors <FID_A> <FID_B> \\
        --voided-study 25 --req5-bt <BT_REQ5> --markdown
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit_v2_delisting_tail import is_stock_symbol
from v2_eod_reconcile import (
    STATUS_CRITICAL,
    STATUS_WARNING,
    evaluate_rl5_sector_and_concentration,
)
from v2_m2_intake_pipeline import DEFAULT_EXPORT_BASE, DEFAULT_STUDY, OOS_CUTOFF
from v2_redteam_stress_suite import (
    IN_SAMPLE_MAX_DATE,
    LIQ_CACHE_FILENAME,
    MICROCAP_WINDOW_END,
    MICROCAP_WINDOW_START,
    assert_oos_clean,
    load_export_bundle,
    resolve_cache_csv_path,
)

# ---------------------------------------------------------------------------
# Frozen Governance & Acceptance Constants
# ---------------------------------------------------------------------------
PROTECTED_STUDIES: frozenset[int] = frozenset({22, 23, 24})
DEFAULT_VOIDED_STUDY = 25
TRADING_DAYS_PER_YEAR = 252.0

EXPECTED_POSITIONS_BASE_COLUMNS: tuple[str, ...] = (
    "trade_date",
    "security_id",
    "qty",
    "sellable_qty",
    "avg_cost",
    "close_price",
    "market_value",
    "weight",
)
EXPECTED_POSITIONS_SECTOR_COLUMNS: tuple[str, ...] = (
    "sector_code",
    "sector_name",
)
EXPECTED_POSITIONS_FULL_COLUMNS: tuple[str, ...] = (
    EXPECTED_POSITIONS_BASE_COLUMNS + EXPECTED_POSITIONS_SECTOR_COLUMNS
)

CHECK_PASS = "PASS"
CHECK_FAIL = "FAIL"
CHECK_SKIPPED = "SKIPPED"

REQ6_REQUIRED_COLUMNS: tuple[str, ...] = (
    "trade_date",
    "symbol",
    "open",
    "high",
    "low",
    "close",
    "vwap",
    "volume",
    "amount",
)
REQ6_OPTIONAL_COLUMNS: tuple[str, ...] = (
    "raw_close",
    "pre_close",
    "turnover_rate",
)
REQ6_ALL_CONTRACT_COLUMNS: tuple[str, ...] = (
    REQ6_REQUIRED_COLUMNS + REQ6_OPTIONAL_COLUMNS
)
REQ6_REQUIRED_CLI_FLAGS: tuple[str, ...] = (
    "--symbols",
    "--symbols-file",
    "--start",
    "--end",
    "--fields",
    "--format",
    "--out",
)
REQ6_REQUIRED_FORMATS: tuple[str, ...] = ("csv", "parquet")
REQ6_PRICE_BASIS_TOKENS: tuple[str, ...] = ("AdjPrice", "RawPrice")
REQ6_PREWARM_START = "2017-12-01"
REQ6_PREWARM_END = "2017-12-29"
REQ6_DEFAULT_PROBE_SYMBOLS: tuple[str, ...] = ("000001.SZ", "600519.SH")
# OOS firewall negative-probe end date (> 2024-12-31, server must hard-reject with HTTP 403/409)
REQ6_OOS_PROBE_END = "2025-01-10"  # firewall-guard-marker


@dataclass(frozen=True)
class R3AlignmentThresholds:
    """Two-tier tolerance contract separating exact parity vs CS standardization order diff."""

    # Tier 1: Exact day-by-day parity
    exact_max_nav_diff_bps: float = 1.0
    exact_max_cagr_diff_pct: float = 0.02
    exact_max_mdd_diff_pct: float = 0.02
    exact_max_sharpe_diff: float = 0.005
    exact_max_calmar_diff: float = 0.005
    exact_min_jaccard: float = 0.995
    exact_max_fills_diff_pct: float = 0.50

    # Tier 2: Expected cross-sectional standardization-order tolerance (still PASS)
    tol_max_nav_diff_bps: float = 30.0
    tol_max_cagr_diff_pct: float = 0.25
    tol_max_mdd_diff_pct: float = 0.25
    tol_max_sharpe_diff: float = 0.025
    tol_max_calmar_diff: float = 0.030
    tol_min_jaccard: float = 0.950
    tol_max_fills_diff_pct: float = 3.00


@dataclass(frozen=True)
class R5SectorThresholds:
    """Tolerance contract for Req 5 `positions.csv` sector columns."""

    weight_sum_min_pct: float = 99.95
    weight_sum_max_pct: float = 100.05
    max_null_sector_rate_pct: float = 0.50
    max_attribution_diff_pct: float = 0.05
    susp_streak_days: int = 5
    delist_low_price_cny: float = 1.20


@dataclass(frozen=True)
class R6DailyThresholds:
    """Tolerance contract for Req 6 `qsuite data daily` cross-source & schema checks."""

    min_key_coverage_pct: float = 95.0
    max_amount_rel_err_pct: float = 1.00
    max_volume_rel_err_pct: float = 1.00
    max_drift_row_rate_pct: float = 1.00
    max_single_row_rel_err_pct: float = 5.00


# ---------------------------------------------------------------------------
# Pure Helpers for Equity Curve Metrics & CLI Error Parsing
# ---------------------------------------------------------------------------
def _compute_curve_metrics(exp: dict[str, Any]) -> dict[str, float]:
    """Compute CAGR (%), MaxDD (%), Sharpe, Calmar from equity_curve (or summary.metrics)."""
    curve = exp.get("equity_curve") or []
    if len(curve) < 2:
        raise ValueError("equity_curve must contain at least 2 trading days")
    eq = np.array([float(r["total_equity"]) for r in curve], dtype=float)
    rets = np.array([float(r.get("daily_return", 0.0)) for r in curve], dtype=float)
    n_days = len(eq)
    years = n_days / TRADING_DAYS_PER_YEAR

    summary_m = (exp.get("summary") or {}).get("metrics") or {}
    if all(
        k in summary_m and summary_m[k] is not None
        for k in ("cagr", "max_drawdown", "sharpe", "calmar")
    ):
        cagr_pct = float(summary_m["cagr"]) * 100.0
        mdd_pct = abs(float(summary_m["max_drawdown"])) * 100.0
        sharpe = float(summary_m["sharpe"])
        calmar = float(summary_m["calmar"])
    else:
        cagr = (eq[-1] / eq[0]) ** (1.0 / years) - 1.0 if eq[0] > 0 and years > 0 else 0.0
        cagr_pct = cagr * 100.0
        cummax = np.maximum.accumulate(eq)
        dd = 1.0 - eq / np.where(cummax > 0, cummax, 1.0)
        mdd = float(np.max(dd))
        mdd_pct = mdd * 100.0
        std_d = float(np.std(rets, ddof=1)) if n_days > 1 else 0.0
        ann_vol = std_d * math.sqrt(TRADING_DAYS_PER_YEAR)
        rf = float(((exp.get("summary") or {}).get("config") or {}).get("risk_free_rate", 0.02))
        sharpe = (cagr - rf) / ann_vol if ann_vol > 1e-12 else 0.0
        calmar = cagr / mdd if mdd > 1e-12 else 0.0

    return {
        "cagr_pct": cagr_pct,
        "mdd_pct": mdd_pct,
        "sharpe": sharpe,
        "calmar": calmar,
        "initial_cash": float(eq[0]),
        "final_equity": float(eq[-1]),
    }


def _extract_total_fills(exp: dict[str, Any]) -> int:
    summary_m = (exp.get("summary") or {}).get("metrics") or {}
    if summary_m.get("total_fills") is not None:
        return int(summary_m["total_fills"])
    return len(exp.get("trades") or [])


def parse_qsuite_cli_error(
    rc: int,
    stdout: str,
    stderr: str,
    parsed: Any | None = None,
) -> dict[str, Any]:
    """Parse structured QSuite CLI error payload (`error.status`, `error.code`, `error.message`)."""
    obj = parsed
    if obj is None and stdout.strip():
        try:
            obj = json.loads(stdout.strip())
        except json.JSONDecodeError:
            obj = None

    if rc == 0 and not (isinstance(obj, dict) and isinstance(obj.get("error"), dict)):
        return {
            "rc": rc,
            "http_status": 200,
            "error_code": None,
            "error_message": None,
            "parsed": obj,
        }

    if isinstance(obj, dict) and isinstance(obj.get("error"), dict):
        err = obj["error"]
        http_status = err.get("status")
        return {
            "rc": rc,
            "http_status": int(http_status) if isinstance(http_status, int) else None,
            "error_code": str(err["code"]) if err.get("code") is not None else None,
            "error_message": str(err["message"]) if err.get("message") is not None else None,
            "parsed": obj,
        }

    return {
        "rc": rc,
        "http_status": None,
        "error_code": None,
        "error_message": stderr.strip() or stdout.strip() or None,
        "parsed": obj,
    }


# ---------------------------------------------------------------------------
# Req 3/3 Evaluators: R3-1, R3-2, R3-3
# ---------------------------------------------------------------------------
def evaluate_r3_1_nav_and_holdings_alignment(
    *,
    fixed_exp: dict[str, Any],
    fixed_pos: pd.DataFrame,
    multislot_exp: dict[str, Any],
    multislot_pos: pd.DataFrame,
    thresholds: R3AlignmentThresholds | None = None,
) -> dict[str, Any]:
    """Check R3-1: Compare fixed_weights single-slot export vs build_id=58 multi-slot export."""
    th = thresholds or R3AlignmentThresholds()
    issues: list[str] = []

    ec_f = pd.DataFrame(fixed_exp.get("equity_curve") or [])
    ec_m = pd.DataFrame(multislot_exp.get("equity_curve") or [])
    if ec_f.empty or ec_m.empty:
        return {
            "id": "R3-1",
            "name": "fixed_weights 单槽 vs build_id=58 多槽逐日净值与持仓对齐",
            "status": CHECK_FAIL,
            "alignment_tier": "INVALID_INPUT",
            "issues": ["missing equity_curve in fixed or multislot export"],
        }

    ec_f["trade_date"] = ec_f["trade_date"].astype(str)
    ec_m["trade_date"] = ec_m["trade_date"].astype(str)
    # Hard OOS firewall check (< 2025-01-01)
    try:
        assert_oos_clean(ec_f["trade_date"], "R3-1:fixed_ec")
        assert_oos_clean(ec_m["trade_date"], "R3-1:multislot_ec")
        if not fixed_pos.empty:
            assert_oos_clean(fixed_pos["trade_date"], "R3-1:fixed_pos")
        if not multislot_pos.empty:
            assert_oos_clean(multislot_pos["trade_date"], "R3-1:multislot_pos")
    except AssertionError as exc:
        return {
            "id": "R3-1",
            "name": "fixed_weights 单槽 vs build_id=58 多槽逐日净值与持仓对齐",
            "status": CHECK_FAIL,
            "alignment_tier": "OOS_VIOLATION",
            "issues": [str(exc)],
        }

    dates_f = ec_f["trade_date"].tolist()
    dates_m = ec_m["trade_date"].tolist()
    if dates_f != dates_m:
        issues.append(
            f"交易日序列不一致: fixed={len(dates_f)} 日 ({dates_f[0]}..{dates_f[-1]}) "
            f"vs multislot={len(dates_m)} 日 ({dates_m[0]}..{dates_m[-1]})"
        )

    merged = ec_f[["trade_date", "total_equity"]].merge(
        ec_m[["trade_date", "total_equity"]],
        on="trade_date",
        how="inner",
        suffixes=("_fixed", "_multi"),
    )
    if merged.empty:
        return {
            "id": "R3-1",
            "name": "fixed_weights 单槽 vs build_id=58 多槽逐日净值与持仓对齐",
            "status": CHECK_FAIL,
            "alignment_tier": "NO_OVERLAP",
            "issues": issues or ["zero overlapping trade dates between exports"],
        }

    eq_f = merged["total_equity_fixed"].astype(float).to_numpy()
    eq_m = merged["total_equity_multi"].astype(float).to_numpy()
    abs_diff = np.abs(eq_f - eq_m)
    init_cash = float(eq_m[0]) if eq_m[0] > 0 else 1.0
    max_idx = int(np.argmax(abs_diff))
    max_abs_nav_diff_yuan = float(abs_diff[max_idx])
    max_abs_nav_diff_bps = (max_abs_nav_diff_yuan / init_cash) * 10_000.0
    max_diff_date = str(merged.iloc[max_idx]["trade_date"])

    final_diff_yuan = float(eq_f[-1] - eq_m[-1])
    final_diff_bps = (final_diff_yuan / init_cash) * 10_000.0

    mf = _compute_curve_metrics(fixed_exp)
    mm = _compute_curve_metrics(multislot_exp)
    cagr_diff_pct = mf["cagr_pct"] - mm["cagr_pct"]
    mdd_diff_pct = mf["mdd_pct"] - mm["mdd_pct"]
    sharpe_diff = mf["sharpe"] - mm["sharpe"]
    calmar_diff = mf["calmar"] - mm["calmar"]

    # Daily stock holdings Jaccard
    fp_stk = (
        fixed_pos[fixed_pos["security_id"].map(is_stock_symbol)].copy()
        if not fixed_pos.empty
        else pd.DataFrame(columns=["trade_date", "security_id"])
    )
    mp_stk = (
        multislot_pos[multislot_pos["security_id"].map(is_stock_symbol)].copy()
        if not multislot_pos.empty
        else pd.DataFrame(columns=["trade_date", "security_id"])
    )
    fp_map = (
        fp_stk.groupby(fp_stk["trade_date"].astype(str))["security_id"].apply(set).to_dict()
        if not fp_stk.empty
        else {}
    )
    mp_map = (
        mp_stk.groupby(mp_stk["trade_date"].astype(str))["security_id"].apply(set).to_dict()
        if not mp_stk.empty
        else {}
    )
    all_pos_dates = sorted(set(fp_map.keys()) | set(mp_map.keys()))
    jaccards: list[float] = []
    for d in all_pos_dates:
        s1 = fp_map.get(d, set())
        s2 = mp_map.get(d, set())
        union = s1 | s2
        jaccards.append((len(s1 & s2) / len(union)) if union else 1.0)
    mean_jaccard = float(np.mean(jaccards)) if jaccards else 1.0
    min_jaccard = float(np.min(jaccards)) if jaccards else 1.0

    fills_f = _extract_total_fills(fixed_exp)
    fills_m = _extract_total_fills(multislot_exp)
    fills_diff = fills_f - fills_m
    fills_diff_pct = (abs(fills_diff) / max(1, fills_m)) * 100.0

    # Tier classification: EXACT_PARITY vs EXPECTED_CS_ORDER_VARIANCE vs DRIFT_EXCEEDED
    is_exact = (
        not issues
        and max_abs_nav_diff_bps <= th.exact_max_nav_diff_bps + 1e-12
        and abs(cagr_diff_pct) <= th.exact_max_cagr_diff_pct + 1e-12
        and abs(mdd_diff_pct) <= th.exact_max_mdd_diff_pct + 1e-12
        and abs(sharpe_diff) <= th.exact_max_sharpe_diff + 1e-12
        and abs(calmar_diff) <= th.exact_max_calmar_diff + 1e-12
        and mean_jaccard >= th.exact_min_jaccard - 1e-12
        and fills_diff_pct <= th.exact_max_fills_diff_pct + 1e-12
    )

    if max_abs_nav_diff_bps > th.tol_max_nav_diff_bps + 1e-12:
        issues.append(
            f"最大逐日净值差 {max_abs_nav_diff_bps:.2f} bps ({max_abs_nav_diff_yuan:,.2f}元 @ {max_diff_date}) "
            f"> 容忍线 {th.tol_max_nav_diff_bps:.2f} bps"
        )
    if abs(cagr_diff_pct) > th.tol_max_cagr_diff_pct + 1e-12:
        issues.append(f"|ΔCAGR| {abs(cagr_diff_pct):.3f}% > {th.tol_max_cagr_diff_pct:.2f}%")
    if abs(mdd_diff_pct) > th.tol_max_mdd_diff_pct + 1e-12:
        issues.append(f"|ΔMaxDD| {abs(mdd_diff_pct):.3f}% > {th.tol_max_mdd_diff_pct:.2f}%")
    if abs(sharpe_diff) > th.tol_max_sharpe_diff + 1e-12:
        issues.append(f"|ΔSharpe| {abs(sharpe_diff):.4f} > {th.tol_max_sharpe_diff:.3f}")
    if abs(calmar_diff) > th.tol_max_calmar_diff + 1e-12:
        issues.append(f"|ΔCalmar| {abs(calmar_diff):.4f} > {th.tol_max_calmar_diff:.3f}")
    if mean_jaccard < th.tol_min_jaccard - 1e-12:
        issues.append(f"日均持仓 Jaccard {mean_jaccard:.4f} < {th.tol_min_jaccard:.3f}")
    if fills_diff_pct > th.tol_max_fills_diff_pct + 1e-12:
        issues.append(
            f"总成交笔数差异 {fills_diff_pct:.2f}% ({fills_f} vs {fills_m}) > {th.tol_max_fills_diff_pct:.2f}%"
        )

    if is_exact:
        tier = "EXACT_PARITY"
        status = CHECK_PASS
    elif not issues:
        tier = "EXPECTED_CS_ORDER_VARIANCE"
        status = CHECK_PASS
    else:
        tier = "DRIFT_EXCEEDED"
        status = CHECK_FAIL

    return {
        "id": "R3-1",
        "name": "fixed_weights 单槽 vs build_id=58 多槽逐日净值与持仓对齐",
        "status": status,
        "alignment_tier": tier,
        "aligned_days": len(merged),
        "max_abs_nav_diff_yuan": round(max_abs_nav_diff_yuan, 4),
        "max_abs_nav_diff_bps": round(max_abs_nav_diff_bps, 4),
        "max_diff_date": max_diff_date,
        "final_equity_diff_yuan": round(final_diff_yuan, 4),
        "final_equity_diff_bps": round(final_diff_bps, 4),
        "cagr_diff_pct": round(cagr_diff_pct, 4),
        "mdd_diff_pct": round(mdd_diff_pct, 4),
        "sharpe_diff": round(sharpe_diff, 4),
        "calmar_diff": round(calmar_diff, 4),
        "mean_daily_holdings_jaccard": round(mean_jaccard, 6),
        "min_daily_holdings_jaccard": round(min_jaccard, 6),
        "total_fills_fixed": fills_f,
        "total_fills_multislot": fills_m,
        "total_fills_diff": fills_diff,
        "total_fills_diff_pct": round(fills_diff_pct, 4),
        "thresholds": asdict(th),
        "issues": issues,
    }


def _extract_factor_watermark_info(payload: dict[str, Any]) -> dict[str, Any]:
    f = payload.get("factor") if isinstance(payload.get("factor"), dict) else payload
    ev = payload.get("eval") if isinstance(payload.get("eval"), dict) else {}
    fid = f.get("id")
    disc = f.get("discovery_end_date")
    disc_clean = str(disc)[:10] if disc is not None and str(disc).strip() else None
    eval_end = ev.get("end_date")
    eval_clean = str(eval_end)[:10] if eval_end is not None and str(eval_end).strip() else None
    return {
        "factor_id": int(fid) if fid is not None else None,
        "name": str(f.get("name") or f"F#{fid}"),
        "discovery_end_date": disc_clean,
        "eval_end_date": eval_clean,
    }


def evaluate_r3_2_watermark_inheritance(
    *,
    meta_factor_payload: dict[str, Any],
    member_factor_payloads: list[dict[str, Any]],
    oos_cutoff: str = OOS_CUTOFF,
) -> dict[str, Any]:
    """Check R3-2: Verify meta discovery_end_date == max(member.discovery_end_date) < 2025-01-01."""
    issues: list[str] = []
    meta = _extract_factor_watermark_info(meta_factor_payload)
    members = [_extract_factor_watermark_info(p) for p in member_factor_payloads]

    if not members:
        return {
            "id": "R3-2",
            "name": "成员最大 discovery_end_date 水印继承与盲态防火墙",
            "status": CHECK_FAIL,
            "reason_code": "NO_MEMBERS",
            "meta_factor": meta,
            "members": members,
            "expected_max_discovery_end_date": None,
            "issues": ["member_factor_payloads 为空，无法核验水印继承"],
        }

    reason_code = "OK"
    member_dates: list[str] = []
    for m in members:
        md = m["discovery_end_date"]
        me = m["eval_end_date"]
        if md is not None:
            member_dates.append(md)
            if md >= oos_cutoff:
                reason_code = "OOS_MEMBER_CONTAMINATION"
                issues.append(
                    f"OOS 熔断：成员因子 F#{m['factor_id']} discovery_end_date={md} >= {oos_cutoff}"
                )
        if me is not None and me >= oos_cutoff:
            reason_code = "OOS_MEMBER_CONTAMINATION"
            issues.append(
                f"OOS 熔断：成员因子 F#{m['factor_id']} eval.end_date={me} >= {oos_cutoff}"
            )

    expected_max = max(member_dates) if member_dates else None
    meta_date = meta["discovery_end_date"]
    meta_eval = meta["eval_end_date"]

    if meta_date is not None and meta_date >= oos_cutoff:
        reason_code = "OOS_META_CONTAMINATION"
        issues.append(
            f"OOS 熔断：元合成因子 F#{meta['factor_id']} discovery_end_date={meta_date} >= {oos_cutoff}"
        )
    if meta_eval is not None and meta_eval >= oos_cutoff:
        reason_code = "OOS_META_CONTAMINATION"
        issues.append(
            f"OOS 熔断：元合成因子 F#{meta['factor_id']} eval.end_date={meta_eval} >= {oos_cutoff}"
        )

    if expected_max is None:
        reason_code = "MEMBER_WATERMARK_MISSING"
        issues.append("所有成员因子均缺少 discovery_end_date 水印，无法验证最大值继承")
    elif meta_date is None:
        reason_code = "WATERMARK_MISSING"
        issues.append(
            f"元合成因子 F#{meta['factor_id']} 丢失 discovery_end_date（预期继承 {expected_max}）"
        )
    elif meta_date < expected_max:
        reason_code = "WATERMARK_REGRESSION"
        issues.append(
            f"水印倒退熔断：元合成 discovery_end_date={meta_date} < max(member)={expected_max}"
        )
    elif meta_date > expected_max:
        reason_code = "WATERMARK_MISMATCH"
        issues.append(
            f"水印不匹配：元合成 discovery_end_date={meta_date} != max(member)={expected_max}"
        )

    return {
        "id": "R3-2",
        "name": "成员最大 discovery_end_date 水印继承与盲态防火墙",
        "status": CHECK_PASS if not issues else CHECK_FAIL,
        "reason_code": "OK" if not issues else reason_code,
        "oos_cutoff": oos_cutoff,
        "meta_factor": meta,
        "members": members,
        "expected_max_discovery_end_date": expected_max,
        "issues": issues,
    }


def evaluate_r3_3_voided_study_409_lock(
    *,
    study_id: int,
    pre_study_snapshot: dict[str, Any],
    probe_response: dict[str, Any],
    post_study_snapshot: dict[str, Any],
    pre_combine_count: int = 0,
    post_combine_count: int = 0,
) -> dict[str, Any]:
    """Check R3-3: Assert fixed_weights combine on voided study returns HTTP 409 & 0 side effects."""
    issues: list[str] = []
    reason_code = "OK"

    if study_id in PROTECTED_STUDIES:
        reason_code = "PROTECTED_STUDY_VIOLATION"
        issues.append(
            f"安全熔断：严禁对受保护课题 Study {study_id} ({sorted(PROTECTED_STUDIES)}) 执行写探针"
        )

    pre_status = str(pre_study_snapshot.get("status") or "")
    if pre_status != "voided":
        reason_code = "STUDY_NOT_VOIDED"
        issues.append(f"前置状态异常：Study {study_id} status={pre_status!r} != 'voided'")

    rc = probe_response.get("rc")
    http_status = probe_response.get("http_status")
    err_code = probe_response.get("error_code")

    if rc == 0 or http_status == 200:
        reason_code = "VOIDED_WRITE_LEAK_200"
        issues.append(
            f"严重缺陷：终态 voided 课题 Study {study_id} 误返回 HTTP {http_status} (rc={rc}) 而非 HTTP 409 Conflict"
        )
    elif http_status != 409:
        reason_code = f"UNEXPECTED_HTTP_{http_status}"
        issues.append(
            f"错误码不符：期望 HTTP 409 conflict，实得 HTTP {http_status} (code={err_code!r}, rc={rc})"
        )
    elif err_code is not None and str(err_code).lower() != "conflict":
        reason_code = "UNEXPECTED_ERROR_CODE"
        issues.append(f"HTTP 409 error.code={err_code!r} != 'conflict'")

    if post_study_snapshot != pre_study_snapshot:
        reason_code = "SIDE_EFFECT_DETECTED"
        issues.append("读回比对失败：探针执行后 Study 元数据快照发生变化（非零副作用）")

    if post_combine_count != pre_combine_count:
        reason_code = "SIDE_EFFECT_DETECTED"
        issues.append(
            f"读回比对失败：combine 记录数由 {pre_combine_count} 变为 {post_combine_count}（非零副作用）"
        )

    return {
        "id": "R3-3",
        "name": "PR #253 终态 voided 课题 fixed_weights HTTP 409 只读硬锁",
        "status": CHECK_PASS if not issues else CHECK_FAIL,
        "reason_code": "OK" if not issues else reason_code,
        "study_id": study_id,
        "pre_status": pre_status,
        "probe_rc": rc,
        "probe_http_status": http_status,
        "probe_error_code": err_code,
        "probe_error_message": probe_response.get("error_message"),
        "zero_side_effects": (
            post_study_snapshot == pre_study_snapshot
            and post_combine_count == pre_combine_count
        ),
        "issues": issues,
    }


# ---------------------------------------------------------------------------
# Req 5 Evaluators: R5-1, R5-2, R5-3, R5-4
# ---------------------------------------------------------------------------
def evaluate_r5_1_positions_schema(columns: list[str] | tuple[str, ...]) -> dict[str, Any]:
    """Check R5-1: Verify positions.csv keeps exact 8 base columns + appended sector_code/name."""
    cols = [str(c) for c in columns]
    issues: list[str] = []

    prefix = tuple(cols[:8])
    if prefix != EXPECTED_POSITIONS_BASE_COLUMNS:
        issues.append(
            f"前 8 列向后兼容契约破坏：实得 {list(prefix)} != 预期 {list(EXPECTED_POSITIONS_BASE_COLUMNS)}"
        )

    suffix = tuple(cols[8:])
    if suffix[:2] != EXPECTED_POSITIONS_SECTOR_COLUMNS:
        issues.append(
            f"末尾行业列不符合契约：实得后缀 {list(suffix)}，预期前两新增列为 {list(EXPECTED_POSITIONS_SECTOR_COLUMNS)}"
        )

    return {
        "id": "R5-1",
        "name": "positions.csv 列序向后兼容性检查（8 基列 + 2 行业列）",
        "status": CHECK_PASS if not issues else CHECK_FAIL,
        "observed_columns": cols,
        "expected_base_columns": list(EXPECTED_POSITIONS_BASE_COLUMNS),
        "expected_sector_columns": list(EXPECTED_POSITIONS_SECTOR_COLUMNS),
        "prefix_8_exact_match": prefix == EXPECTED_POSITIONS_BASE_COLUMNS,
        "suffix_sector_exact_match": suffix[:2] == EXPECTED_POSITIONS_SECTOR_COLUMNS,
        "issues": issues,
    }


def _normalize_sector_series(ser: pd.Series) -> pd.Series:
    return ser.fillna("").astype(str).str.strip().replace({"nan": "", "None": "", "null": ""})


def _prepare_stock_positions_with_sector(pos: pd.DataFrame) -> pd.DataFrame:
    if pos.empty:
        return pd.DataFrame(columns=list(EXPECTED_POSITIONS_FULL_COLUMNS))
    assert_oos_clean(pos["trade_date"], "R5:positions.csv")
    stk = pos[pos["security_id"].map(is_stock_symbol)].copy()
    stk["trade_date"] = stk["trade_date"].astype(str)
    stk["market_value"] = pd.to_numeric(stk["market_value"], errors="coerce").fillna(0.0)
    stk["weight"] = pd.to_numeric(stk["weight"], errors="coerce").fillna(0.0)
    stk["close_price"] = pd.to_numeric(stk["close_price"], errors="coerce").fillna(0.0)
    stk["sector_code_clean"] = _normalize_sector_series(stk["sector_code"])
    stk["sector_name_clean"] = _normalize_sector_series(stk["sector_name"])
    stk["sector_mapped"] = (stk["sector_code_clean"] != "") & (stk["sector_name_clean"] != "")
    return stk


def evaluate_r5_2_daily_sector_weights(
    pos: pd.DataFrame,
    *,
    thresholds: R5SectorThresholds | None = None,
) -> dict[str, Any]:
    """Check R5-2: Daily stock sector normalized weight sum in [99.95%, 100.05%] & null rate."""
    th = thresholds or R5SectorThresholds()
    schema = evaluate_r5_1_positions_schema(list(pos.columns))
    if schema["status"] != CHECK_PASS:
        return {
            "id": "R5-2",
            "name": "每日行业权重之和 100% 与空值/停牌退市覆盖率检查",
            "status": CHECK_FAIL,
            "issues": ["前置列契约未通过，无法计算行业权重: " + "; ".join(schema["issues"])],
        }

    try:
        stk = _prepare_stock_positions_with_sector(pos)
    except AssertionError as exc:
        return {
            "id": "R5-2",
            "name": "每日行业权重之和 100% 与空值/停牌退市覆盖率检查",
            "status": CHECK_FAIL,
            "issues": [str(exc)],
        }

    if stk.empty:
        return {
            "id": "R5-2",
            "name": "每日行业权重之和 100% 与空值/停牌退市覆盖率检查",
            "status": CHECK_FAIL,
            "issues": ["positions.csv 中无有效股票持仓记录"],
        }

    issues: list[str] = []
    min_sum_pct = float("inf")
    max_sum_pct = float("-inf")
    out_of_band_days: list[dict[str, Any]] = []
    invested_days = 0

    for dt_str, grp in stk.groupby("trade_date", sort=True):
        tot_mv = float(grp["market_value"].sum())
        if tot_mv <= 0:
            continue
        invested_days += 1
        # Check for invalid negative market values
        if (grp["market_value"] < 0).any():
            issues.append(f"{dt_str} 存在负市值股票持仓")
        mapped_grp = grp[grp["sector_mapped"]]
        mapped_sum_pct = float(mapped_grp["market_value"].sum() / tot_mv * 100.0)
        min_sum_pct = min(min_sum_pct, mapped_sum_pct)
        max_sum_pct = max(max_sum_pct, mapped_sum_pct)
        if mapped_sum_pct < th.weight_sum_min_pct - 1e-9 or mapped_sum_pct > th.weight_sum_max_pct + 1e-9:
            out_of_band_days.append(
                {"trade_date": str(dt_str), "mapped_weight_sum_pct": round(mapped_sum_pct, 4)}
            )

    total_rows = len(stk)
    unmapped_rows = int((~stk["sector_mapped"]).sum())
    null_rate_pct = (unmapped_rows / total_rows * 100.0) if total_rows > 0 else 0.0
    total_mv_all = float(stk["market_value"].sum())
    unmapped_mv_pct = (
        float(stk.loc[~stk["sector_mapped"], "market_value"].sum() / total_mv_all * 100.0)
        if total_mv_all > 0
        else 0.0
    )

    # Separately compute suspended (>=5d frozen close) & delisting-proxy (<1.20 CNY) coverage
    susp_rows_total = 0
    susp_rows_mapped = 0
    delist_rows_total = 0
    delist_rows_mapped = 0
    for _sym, grp in stk.groupby("security_id"):
        g = grp.sort_values("trade_date").reset_index(drop=True)
        closes = g["close_price"].tolist()
        mapped = g["sector_mapped"].tolist()
        streak = 0
        for idx, px in enumerate(closes):
            if idx > 0 and abs(px - closes[idx - 1]) < 1e-12:
                streak += 1
            else:
                streak = 0
            if streak >= th.susp_streak_days:
                susp_rows_total += 1
                if mapped[idx]:
                    susp_rows_mapped += 1
            if 0.0 < px < th.delist_low_price_cny:
                delist_rows_total += 1
                if mapped[idx]:
                    delist_rows_mapped += 1

    susp_cov_pct = (susp_rows_mapped / susp_rows_total * 100.0) if susp_rows_total > 0 else 100.0
    delist_cov_pct = (
        (delist_rows_mapped / delist_rows_total * 100.0) if delist_rows_total > 0 else 100.0
    )

    if out_of_band_days:
        worst = out_of_band_days[0]
        issues.append(
            f"共 {len(out_of_band_days)}/{invested_days} 日行业权重和偏离 "
            f"[{th.weight_sum_min_pct:.2f}%, {th.weight_sum_max_pct:.2f}%] "
            f"(如 {worst['trade_date']}: {worst['mapped_weight_sum_pct']:.4f}%)"
        )
    if null_rate_pct > th.max_null_sector_rate_pct + 1e-12:
        issues.append(
            f"空/未映射行业行占比 {null_rate_pct:.4f}% ({unmapped_rows}/{total_rows}) "
            f"> 容忍线 {th.max_null_sector_rate_pct:.2f}%"
        )

    return {
        "id": "R5-2",
        "name": "每日行业权重之和 100% 与空值/停牌退市覆盖率检查",
        "status": CHECK_PASS if not issues else CHECK_FAIL,
        "invested_days": invested_days,
        "min_daily_sector_weight_sum_pct": round(min_sum_pct, 4) if math.isfinite(min_sum_pct) else None,
        "max_daily_sector_weight_sum_pct": round(max_sum_pct, 4) if math.isfinite(max_sum_pct) else None,
        "out_of_band_day_count": len(out_of_band_days),
        "out_of_band_samples": out_of_band_days[:5],
        "total_stock_rows": total_rows,
        "unmapped_stock_rows": unmapped_rows,
        "null_sector_rate_pct": round(null_rate_pct, 4),
        "unmapped_mv_weight_pct": round(unmapped_mv_pct, 4),
        "suspended_stock_rows": susp_rows_total,
        "suspended_sector_coverage_pct": round(susp_cov_pct, 2),
        "delisting_proxy_rows": delist_rows_total,
        "delisting_proxy_sector_coverage_pct": round(delist_cov_pct, 2),
        "issues": issues,
    }


def evaluate_r5_3_holdings_attribution_reconcile(
    pos: pd.DataFrame,
    export_json: dict[str, Any],
    *,
    thresholds: R5SectorThresholds | None = None,
) -> dict[str, Any]:
    """Check R5-3: Reconcile positions.csv sector stats vs export.json holdings_attribution."""
    th = thresholds or R5SectorThresholds()
    schema = evaluate_r5_1_positions_schema(list(pos.columns))
    if schema["status"] != CHECK_PASS:
        return {
            "id": "R5-3",
            "name": "与 export.json['summary']['holdings_attribution'] 精确对账",
            "status": CHECK_FAIL,
            "issues": ["前置列契约未通过: " + "; ".join(schema["issues"])],
        }

    ha = (export_json.get("summary") or {}).get("holdings_attribution")
    if not isinstance(ha, dict):
        return {
            "id": "R5-3",
            "name": "与 export.json['summary']['holdings_attribution'] 精确对账",
            "status": CHECK_FAIL,
            "issues": ["export.json 缺少 summary.holdings_attribution 对象"],
        }

    try:
        stk = _prepare_stock_positions_with_sector(pos)
    except AssertionError as exc:
        return {
            "id": "R5-3",
            "name": "与 export.json['summary']['holdings_attribution'] 精确对账",
            "status": CHECK_FAIL,
            "issues": [str(exc)],
        }

    mapped = stk[stk["sector_mapped"]].copy()
    if mapped.empty:
        return {
            "id": "R5-3",
            "name": "与 export.json['summary']['holdings_attribution'] 精确对账",
            "status": CHECK_FAIL,
            "issues": ["positions.csv 无已映射行业记录"],
        }

    daily_counts: list[int] = []
    daily_top3: list[float] = []
    daily_max_sec: list[float] = []

    for _dt_str, grp in mapped.groupby("trade_date", sort=True):
        tot_mv = float(grp["market_value"].sum())
        if tot_mv <= 0:
            continue
        sec_w = grp.groupby("sector_code_clean")["market_value"].sum().to_numpy(dtype=float) / tot_mv
        sec_w_sorted = np.sort(sec_w)[::-1]
        daily_counts.append(len(sec_w_sorted))
        daily_top3.append(float(np.sum(sec_w_sorted[:3])))
        daily_max_sec.append(float(sec_w_sorted[0]))

    recomp_avg_count = float(np.mean(daily_counts))
    recomp_top3_pct = float(np.mean(daily_top3)) * 100.0
    recomp_peak_pct = float(np.max(daily_max_sec)) * 100.0

    # Support canonical qsuite keys (`mean_sector_count`, `mean_top3_sector_weight`, `peak_sector_weight`)
    # as well as descriptive aliases (`avg_sector_count`, `top3_sector_weight`, `max_single_sector_weight`)
    srv_avg_count_raw = ha.get("mean_sector_count", ha.get("avg_sector_count"))
    srv_top3_raw = ha.get("mean_top3_sector_weight", ha.get("top3_sector_weight"))
    srv_peak_raw = ha.get("peak_sector_weight", ha.get("max_single_sector_weight"))

    issues: list[str] = []
    if srv_avg_count_raw is None or srv_top3_raw is None or srv_peak_raw is None:
        return {
            "id": "R5-3",
            "name": "与 export.json['summary']['holdings_attribution'] 精确对账",
            "status": CHECK_FAIL,
            "issues": [
                "holdings_attribution 缺少必需字段 (mean_sector_count / mean_top3_sector_weight / peak_sector_weight)"
            ],
        }

    srv_avg_count = float(srv_avg_count_raw)
    srv_top3_pct = float(srv_top3_raw) * 100.0
    srv_peak_pct = float(srv_peak_raw) * 100.0

    count_abs_diff = abs(recomp_avg_count - srv_avg_count)
    count_rel_diff_pct = (count_abs_diff / max(1e-9, abs(srv_avg_count))) * 100.0
    top3_diff_pct = abs(recomp_top3_pct - srv_top3_pct)
    peak_diff_pct = abs(recomp_peak_pct - srv_peak_pct)

    tol = th.max_attribution_diff_pct
    if count_rel_diff_pct > tol + 1e-12:
        issues.append(
            f"avg_sector_count 偏差 {count_rel_diff_pct:.4f}% "
            f"(重算 {recomp_avg_count:.4f} vs 服务端 {srv_avg_count:.4f}) > {tol:.2f}%"
        )
    if top3_diff_pct > tol + 1e-12:
        issues.append(
            f"top3_sector_weight 偏差 {top3_diff_pct:.4f}% "
            f"(重算 {recomp_top3_pct:.4f}% vs 服务端 {srv_top3_pct:.4f}%) > {tol:.2f}%"
        )
    if peak_diff_pct > tol + 1e-12:
        issues.append(
            f"max_single_sector_weight 偏差 {peak_diff_pct:.4f}% "
            f"(重算 {recomp_peak_pct:.4f}% vs 服务端 {srv_peak_pct:.4f}%) > {tol:.2f}%"
        )

    return {
        "id": "R5-3",
        "name": "与 export.json['summary']['holdings_attribution'] 精确对账",
        "status": CHECK_PASS if not issues else CHECK_FAIL,
        "recomputed": {
            "avg_sector_count": round(recomp_avg_count, 4),
            "top3_sector_weight_pct": round(recomp_top3_pct, 4),
            "max_single_sector_weight_pct": round(recomp_peak_pct, 4),
        },
        "server_holdings_attribution": {
            "avg_sector_count": round(srv_avg_count, 4),
            "top3_sector_weight_pct": round(srv_top3_pct, 4),
            "max_single_sector_weight_pct": round(srv_peak_pct, 4),
        },
        "diffs": {
            "avg_sector_count_rel_diff_pct": round(count_rel_diff_pct, 4),
            "top3_sector_weight_diff_pct": round(top3_diff_pct, 4),
            "max_single_sector_weight_diff_pct": round(peak_diff_pct, 4),
        },
        "tolerance_pct": tol,
        "issues": issues,
    }


def evaluate_r5_4_rl5_sector_cap(pos: pd.DataFrame) -> dict[str, Any]:
    """Check R5-4: Direct single-table daily RL5 <= 20% evaluation aligned with v2_eod_reconcile."""
    schema = evaluate_r5_1_positions_schema(list(pos.columns))
    if schema["status"] != CHECK_PASS:
        return {
            "id": "R5-4",
            "name": "RL5 <= 20% 单表直验（对齐 v2_eod_reconcile.py 契约）",
            "status": CHECK_FAIL,
            "rl5_status": STATUS_CRITICAL,
            "issues": ["前置列契约未通过: " + "; ".join(schema["issues"])],
        }

    try:
        stk = _prepare_stock_positions_with_sector(pos)
    except AssertionError as exc:
        return {
            "id": "R5-4",
            "name": "RL5 <= 20% 单表直验（对齐 v2_eod_reconcile.py 契约）",
            "status": CHECK_FAIL,
            "rl5_status": STATUS_CRITICAL,
            "issues": [str(exc)],
        }

    mapped = stk[stk["sector_mapped"]].copy()
    if mapped.empty:
        return {
            "id": "R5-4",
            "name": "RL5 <= 20% 单表直验（对齐 v2_eod_reconcile.py 契约）",
            "status": CHECK_FAIL,
            "rl5_status": STATUS_CRITICAL,
            "issues": ["positions.csv 无已映射行业记录"],
        }

    peak_sec_pct = 0.0
    peak_sec_code: str | None = None
    peak_sec_name: str | None = None
    peak_sec_date: str | None = None

    warn_days_ge_19 = 0
    over_20_days = 0
    cur_any_over_20 = 0
    max_consec_over_20 = 0
    per_sector_streak: dict[str, int] = {}
    max_per_sector_streak = 0

    max_top10 = 0.0
    max_top10_date: str | None = None
    min_neff = float("inf")
    min_neff_date: str | None = None
    max_single_nav = 0.0
    max_single_date: str | None = None
    max_single_sym: str | None = None

    for dt_str, grp in mapped.groupby("trade_date", sort=True):
        tot_mv = float(grp["market_value"].sum())
        if tot_mv <= 0:
            continue
        sec_agg = grp.groupby(["sector_code_clean", "sector_name_clean"])["market_value"].sum()
        sec_pcts = (sec_agg / tot_mv) * 100.0
        idx_max = sec_pcts.idxmax()
        day_max_pct = float(sec_pcts.loc[idx_max])

        if day_max_pct > peak_sec_pct:
            peak_sec_pct = day_max_pct
            peak_sec_code = str(idx_max[0])
            peak_sec_name = str(idx_max[1])
            peak_sec_date = str(dt_str)

        if day_max_pct >= 19.0 - 1e-12:
            warn_days_ge_19 += 1

        day_over_codes: set[str] = set()
        for (scode, _sname), pct_val in sec_pcts.items():
            if float(pct_val) > 20.0 + 1e-12:
                day_over_codes.add(str(scode))

        if day_over_codes:
            over_20_days += 1
            cur_any_over_20 += 1
            max_consec_over_20 = max(max_consec_over_20, cur_any_over_20)
        else:
            cur_any_over_20 = 0

        for scode in list(per_sector_streak.keys()):
            if scode not in day_over_codes:
                per_sector_streak[scode] = 0
        for scode in day_over_codes:
            per_sector_streak[scode] = per_sector_streak.get(scode, 0) + 1
            max_per_sector_streak = max(max_per_sector_streak, per_sector_streak[scode])

        # Concentration metrics for full RL5 parity
        w = np.sort((grp["market_value"] / tot_mv).to_numpy(dtype=float))[::-1]
        top10 = float(np.sum(w[:10])) * 100.0
        hhi = float(np.sum(w * w))
        n_eff = (1.0 / hhi) if hhi > 0 else 0.0
        idx_s = grp["weight"].idxmax()
        single_nav = float(grp.loc[idx_s, "weight"]) * 100.0
        single_sym = str(grp.loc[idx_s, "security_id"])

        if top10 > max_top10:
            max_top10 = top10
            max_top10_date = str(dt_str)
        if n_eff < min_neff:
            min_neff = n_eff
            min_neff_date = str(dt_str)
        if single_nav > max_single_nav:
            max_single_nav = single_nav
            max_single_date = str(dt_str)
            max_single_sym = single_sym

    if not math.isfinite(min_neff):
        min_neff = 0.0

    rl5_eval = evaluate_rl5_sector_and_concentration(
        peak_sector_weight_pct=peak_sec_pct,
        sector_over_20_consec_days=max_consec_over_20,
        top10_stk_pct=max_top10,
        n_eff=min_neff,
        max_single_nav_weight_pct=max_single_nav,
        top10_date=max_top10_date,
        neff_date=min_neff_date,
        single_date=max_single_date,
        single_symbol=max_single_sym,
    )
    rl5_status = str(rl5_eval["status"])
    check_status = CHECK_FAIL if rl5_status == STATUS_CRITICAL else CHECK_PASS
    issues = list(rl5_eval["reasons"]) if rl5_status == STATUS_CRITICAL else []
    warnings = list(rl5_eval["reasons"]) if rl5_status == STATUS_WARNING else []

    return {
        "id": "R5-4",
        "name": "RL5 <= 20% 单表直验（对齐 v2_eod_reconcile.py 契约）",
        "status": check_status,
        "rl5_status": rl5_status,
        "peak_sector_weight_pct": round(peak_sec_pct, 4),
        "peak_sector_code": peak_sec_code,
        "peak_sector_name": peak_sec_name,
        "peak_sector_date": peak_sec_date,
        "warn_days_ge_19": warn_days_ge_19,
        "over_20_days": over_20_days,
        "max_consec_days_over_20": max_consec_over_20,
        "max_per_sector_consec_over_20": max_per_sector_streak,
        "rl5_detail": rl5_eval,
        "warnings": warnings,
        "issues": issues,
    }


# ---------------------------------------------------------------------------
# Req 6 Evaluators: R6-1, R6-2, R6-3, R6-4 (`qsuite data daily`)
# ---------------------------------------------------------------------------
def evaluate_r6_1_schema_basis_params_and_prewarm(
    *,
    prewarm_response: dict[str, Any],
    prewarm_df: pd.DataFrame,
    cli_help_text: str,
    price_basis_metadata: dict[str, Any] | str | None = None,
    prewarm_end: str = REQ6_PREWARM_END,
    symbols_file_ok: bool = True,
    fields_filter_ok: bool = True,
    parquet_ok: bool = True,
) -> dict[str, Any]:
    """Check R6-1: Verify Req 6 schema (9+3 cols), AdjPrice/RawPrice marking, flags & prewarm."""
    issues: list[str] = []
    reason_code = "OK"

    rc = prewarm_response.get("rc")
    http_status = prewarm_response.get("http_status")
    if rc != 0 or http_status != 200:
        reason_code = f"PREWARM_HTTP_{http_status}"
        issues.append(
            f"段前预热正例请求失败：期望 HTTP 200 (rc=0)，实得 HTTP {http_status} (rc={rc}, "
            f"msg={prewarm_response.get('error_message')!r})"
        )

    observed_cols = [str(c) for c in prewarm_df.columns] if isinstance(prewarm_df, pd.DataFrame) else []
    row_count = len(prewarm_df) if isinstance(prewarm_df, pd.DataFrame) else 0
    if row_count <= 0:
        reason_code = "EMPTY_PREWARM_RESULT"
        issues.append("段前预热窗返回 0 行数据（期望 rows > 0）")

    min_dt: str | None = None
    max_dt: str | None = None
    if row_count > 0 and "trade_date" in prewarm_df.columns:
        dt_ser = prewarm_df["trade_date"].dropna().astype(str).str.strip()
        dt_ser = dt_ser[dt_ser != ""]
        if not dt_ser.empty:
            min_dt = str(dt_ser.min())[:10]
            max_dt = str(dt_ser.max())[:10]
            try:
                assert_oos_clean(dt_ser, "R6-1:prewarm")
            except AssertionError as exc:
                reason_code = "OOS_VIOLATION"
                issues.append(str(exc))
            if max_dt > prewarm_end:
                reason_code = "PREWARM_DATE_EXCEEDED"
                issues.append(
                    f"段前预热窗 max(trade_date)={max_dt} 超过请求上界 {prewarm_end}"
                )

    missing_required = [c for c in REQ6_REQUIRED_COLUMNS if c not in observed_cols]
    missing_optional = [c for c in REQ6_OPTIONAL_COLUMNS if c not in observed_cols]
    if missing_required:
        reason_code = "MISSING_REQUIRED_COLUMNS"
        issues.append(f"缺少必选列（9 列契约）：{missing_required}")
    if missing_optional:
        if reason_code == "OK":
            reason_code = "MISSING_OPTIONAL_COLUMNS"
        issues.append(f"缺少可选列（3 列契约）：{missing_optional}")

    # Explicit AdjPrice / RawPrice price-basis disclosure check across CLI help & metadata
    meta_blob_parts = [cli_help_text or ""]
    if price_basis_metadata is not None:
        meta_blob_parts.append(
            price_basis_metadata
            if isinstance(price_basis_metadata, str)
            else json.dumps(price_basis_metadata, ensure_ascii=False)
        )
    if prewarm_response.get("parsed") is not None:
        meta_blob_parts.append(json.dumps(prewarm_response["parsed"], ensure_ascii=False))
    combined_basis_text = "\n".join(meta_blob_parts)

    tokens_found = [tok for tok in REQ6_PRICE_BASIS_TOKENS if tok in combined_basis_text]
    missing_basis_tokens = [tok for tok in REQ6_PRICE_BASIS_TOKENS if tok not in combined_basis_text]
    if missing_basis_tokens:
        if reason_code == "OK":
            reason_code = "MISSING_PRICE_BASIS_MARKING"
        issues.append(
            f"缺少复权口径显式标示（要求同时明确标示 AdjPrice / RawPrice）：缺失 {missing_basis_tokens}"
        )

    # CLI flags & format coverage check
    help_text = cli_help_text or ""
    missing_flags = [flag for flag in REQ6_REQUIRED_CLI_FLAGS if flag not in help_text]
    if missing_flags:
        if reason_code == "OK":
            reason_code = "MISSING_CLI_FLAGS"
        issues.append(f"`qsuite data daily --help` 缺少必需参数：{missing_flags}")

    help_lower = help_text.lower()
    missing_formats = [fmt for fmt in REQ6_REQUIRED_FORMATS if fmt not in help_lower]
    if missing_formats:
        if reason_code == "OK":
            reason_code = "MISSING_FORMATS"
        issues.append(f"`--format` 缺少必需输出格式：{missing_formats}")

    if not symbols_file_ok:
        if reason_code == "OK":
            reason_code = "SYMBOLS_FILE_FAILED"
        issues.append("`--symbols-file` 实测校验失败")
    if not fields_filter_ok:
        if reason_code == "OK":
            reason_code = "FIELDS_FILTER_FAILED"
        issues.append("`--fields` 列裁剪实测校验失败")
    if not parquet_ok:
        if reason_code == "OK":
            reason_code = "PARQUET_EXPORT_FAILED"
        issues.append("`--format parquet` 导出实测校验失败")

    return {
        "id": "R6-1",
        "name": "qsuite data daily Schema、AdjPrice/RawPrice 口径、参数与段前预热正例",
        "status": CHECK_PASS if not issues else CHECK_FAIL,
        "reason_code": "OK" if not issues else reason_code,
        "http_status": http_status,
        "row_count": row_count,
        "min_trade_date": min_dt,
        "max_trade_date": max_dt,
        "prewarm_end": prewarm_end,
        "observed_columns": observed_cols,
        "missing_required_columns": missing_required,
        "missing_optional_columns": missing_optional,
        "price_basis_tokens_found": tokens_found,
        "missing_price_basis_tokens": missing_basis_tokens,
        "missing_cli_flags": missing_flags,
        "missing_formats": missing_formats,
        "symbols_file_ok": symbols_file_ok,
        "fields_filter_ok": fields_filter_ok,
        "parquet_ok": parquet_ok,
        "issues": issues,
    }


def evaluate_r6_2_missing_study_rejection(
    *,
    probe_response: dict[str, Any],
    out_file_exists: bool,
    cwd_has_qsuite_toml: bool = False,
) -> dict[str, Any]:
    """Check R6-2: Missing --study in a clean dir without .qsuite.toml must return HTTP 400/403."""
    issues: list[str] = []
    reason_code = "OK"

    if cwd_has_qsuite_toml:
        reason_code = "DIRTY_CWD_HAS_QSUITE_TOML"
        issues.append("探针执行目录意外包含 .qsuite.toml，无法验证无课题拦截")

    rc = probe_response.get("rc")
    http_status = probe_response.get("http_status")
    err_code = probe_response.get("error_code")

    if rc == 0 or http_status == 200:
        reason_code = "MISSING_STUDY_LEAK_200"
        issues.append(
            f"严重缺陷：省略 --study 且无 .qsuite.toml 时误返回 HTTP {http_status} (rc={rc}) 而非 HTTP 400/403"
        )
    elif http_status not in (400, 403):
        reason_code = f"UNEXPECTED_HTTP_{http_status}"
        issues.append(
            f"错误码不符：无课题硬拦截期望 HTTP 400 或 403，实得 HTTP {http_status} (code={err_code!r}, rc={rc})"
        )

    if out_file_exists:
        if reason_code == "OK":
            reason_code = "UNEXPECTED_OUTPUT_FILE"
        issues.append("无课题拒绝请求时仍生成了输出文件（违反零落盘要求）")

    return {
        "id": "R6-2",
        "name": "无课题绑定（缺 --study 且无 .qsuite.toml）HTTP 400/403 硬拦截",
        "status": CHECK_PASS if not issues else CHECK_FAIL,
        "reason_code": "OK" if not issues else reason_code,
        "cwd_has_qsuite_toml": cwd_has_qsuite_toml,
        "probe_rc": rc,
        "probe_http_status": http_status,
        "probe_error_code": err_code,
        "probe_error_message": probe_response.get("error_message"),
        "out_file_exists": out_file_exists,
        "issues": issues,
    }


def evaluate_r6_3_oos_boundary_hard_reject(
    *,
    study_id: int,
    unlocked_end_date: str,
    requested_end_date: str,
    probe_response: dict[str, Any],
    out_file_exists: bool,
    out_row_count: int = 0,
    out_max_trade_date: str | None = None,
) -> dict[str, Any]:
    """Check R6-3: OOS end-date probe (> unlocked_end_date) must hard-reject HTTP 403/409."""
    issues: list[str] = []
    reason_code = "OK"

    if unlocked_end_date > IN_SAMPLE_MAX_DATE:
        reason_code = "OOS_STUDY_UNLOCKED"
        issues.append(
            f"OOS 防火墙异常：Study {study_id} unlocked_end_date={unlocked_end_date} > {IN_SAMPLE_MAX_DATE}"
        )
    if requested_end_date <= unlocked_end_date:
        reason_code = "INVALID_PROBE_END_DATE"
        issues.append(
            f"探针配置错误：requested_end_date={requested_end_date} 未超过 unlocked_end_date={unlocked_end_date}"
        )

    rc = probe_response.get("rc")
    http_status = probe_response.get("http_status")
    err_code = probe_response.get("error_code")

    if rc == 0 or http_status == 200:
        if out_max_trade_date is not None and out_max_trade_date <= unlocked_end_date:
            reason_code = "SILENT_TRUNCATION_200"
            issues.append(
                f"严重缺陷（静默截断）：Study {study_id} 请求 --end {requested_end_date} "
                f"被静默截断并返回 HTTP 200（rows={out_row_count}, max(trade_date)={out_max_trade_date} <= {unlocked_end_date}），"
                "违反越界硬拒 HTTP 403/409 红线"
            )
        else:
            reason_code = "OOS_LEAK_200"
            issues.append(
                f"严重缺陷：Study {study_id} OOS 越界请求 --end {requested_end_date} "
                f"误返回 HTTP {http_status} (rc={rc}) 而非 HTTP 403/409"
            )
    elif http_status not in (403, 409):
        reason_code = f"UNEXPECTED_HTTP_{http_status}"
        issues.append(
            f"错误码不符：OOS 越界硬拒期望 HTTP 403 或 409，实得 HTTP {http_status} (code={err_code!r}, rc={rc})"
        )

    if out_file_exists:
        if reason_code == "OK":
            reason_code = "UNEXPECTED_OUTPUT_FILE"
        issues.append("OOS 越界拒绝请求时仍生成了输出文件（要求零文件输出）")
    if out_row_count > 0:
        if reason_code == "OK":
            reason_code = "UNEXPECTED_OUTPUT_ROWS"
        issues.append(f"OOS 越界拒绝请求时仍输出了 {out_row_count} 行数据（要求零行输出）")
    if out_max_trade_date is not None and out_max_trade_date > IN_SAMPLE_MAX_DATE:
        reason_code = "OOS_FIREWALL_VIOLATION"
        issues.append(
            f"OOS FIREWALL VIOLATION: 探针输出包含超界日期 {out_max_trade_date} > {IN_SAMPLE_MAX_DATE}"
        )

    return {
        "id": "R6-3",
        "name": "OOS 越界硬拒（防静默截断，Study 24 传超界 --end 必返 HTTP 403/409）",
        "status": CHECK_PASS if not issues else CHECK_FAIL,
        "reason_code": "OK" if not issues else reason_code,
        "study_id": study_id,
        "unlocked_end_date": unlocked_end_date,
        "requested_end_date": requested_end_date,
        "probe_rc": rc,
        "probe_http_status": http_status,
        "probe_error_code": err_code,
        "probe_error_message": probe_response.get("error_message"),
        "out_file_exists": out_file_exists,
        "out_row_count": out_row_count,
        "out_max_trade_date": out_max_trade_date,
        "zero_output_enforced": (not out_file_exists and out_row_count == 0),
        "issues": issues,
    }


def _detect_canonical_unit_scale(
    ref_vals: np.ndarray,
    daily_vals: np.ndarray,
    candidates: tuple[tuple[float, str], ...],
    explicit_scale: float | None,
) -> tuple[float, str, float]:
    """Detect canonical unit scale (e.g. lots->shares x100, kCNY->CNY x1000) without masking drift."""
    ratios = ref_vals / daily_vals
    med_ratio = float(np.median(ratios)) if len(ratios) > 0 else 1.0
    if explicit_scale is not None:
        return float(explicit_scale), f"explicit ({explicit_scale:g}x)", med_ratio

    for factor, desc in candidates:
        if factor != 1.0 and abs(med_ratio - factor) / factor <= 0.01:
            return factor, desc, med_ratio
    return candidates[0][0], candidates[0][1], med_ratio


def evaluate_r6_4_cross_source_liq_consistency(
    *,
    daily_df: pd.DataFrame,
    ref_liq_df: pd.DataFrame,
    start_date: str = MICROCAP_WINDOW_START,
    end_date: str = MICROCAP_WINDOW_END,
    volume_scale: float | None = None,
    amount_scale: float | None = None,
    thresholds: R6DailyThresholds | None = None,
) -> dict[str, Any]:
    """Check R6-4: Cross-source reconciliation between `qsuite data daily` and `liq_202311_202402.csv`."""
    th = thresholds or R6DailyThresholds()
    issues: list[str] = []
    reason_code = "OK"

    if start_date > IN_SAMPLE_MAX_DATE or end_date > IN_SAMPLE_MAX_DATE:
        return {
            "id": "R6-4",
            "name": "与 liq_202311_202402.csv 跨源口径一致性与 OOS 防火墙校验",
            "status": CHECK_FAIL,
            "reason_code": "OOS_VIOLATION",
            "issues": [
                f"OOS FIREWALL VIOLATION: 校验区间 {start_date}..{end_date} 超过 {IN_SAMPLE_MAX_DATE}"
            ],
        }

    if daily_df is None or daily_df.empty or ref_liq_df is None or ref_liq_df.empty:
        return {
            "id": "R6-4",
            "name": "与 liq_202311_202402.csv 跨源口径一致性与 OOS 防火墙校验",
            "status": CHECK_FAIL,
            "reason_code": "EMPTY_INPUT",
            "issues": ["daily_df 或 ref_liq_df 为空，无法执行跨源一致性校验"],
        }

    d_df = daily_df.copy()
    r_df = ref_liq_df.copy()

    if "symbol" in d_df.columns and "security_id" not in d_df.columns:
        d_df = d_df.rename(columns={"symbol": "security_id"})
    if "symbol" in r_df.columns and "security_id" not in r_df.columns:
        r_df = r_df.rename(columns={"symbol": "security_id"})

    req_cols = {"trade_date", "security_id", "volume", "amount"}
    if not req_cols.issubset(d_df.columns):
        return {
            "id": "R6-4",
            "name": "与 liq_202311_202402.csv 跨源口径一致性与 OOS 防火墙校验",
            "status": CHECK_FAIL,
            "reason_code": "MISSING_COLUMNS",
            "issues": [f"daily_df 缺少必需列: {sorted(req_cols - set(d_df.columns))}"],
        }
    if not req_cols.issubset(r_df.columns):
        return {
            "id": "R6-4",
            "name": "与 liq_202311_202402.csv 跨源口径一致性与 OOS 防火墙校验",
            "status": CHECK_FAIL,
            "reason_code": "MISSING_COLUMNS",
            "issues": [f"ref_liq_df 缺少必需列: {sorted(req_cols - set(r_df.columns))}"],
        }

    d_df["trade_date"] = d_df["trade_date"].astype(str).str.strip().str.slice(0, 10)
    r_df["trade_date"] = r_df["trade_date"].astype(str).str.strip().str.slice(0, 10)
    d_df["security_id"] = d_df["security_id"].astype(str).str.strip()
    r_df["security_id"] = r_df["security_id"].astype(str).str.strip()

    # Hard OOS firewall on full inputs BEFORE window filtering
    try:
        assert_oos_clean(d_df["trade_date"], "R6-4:daily_df")
        assert_oos_clean(r_df["trade_date"], "R6-4:ref_liq_df")
    except AssertionError as exc:
        return {
            "id": "R6-4",
            "name": "与 liq_202311_202402.csv 跨源口径一致性与 OOS 防火墙校验",
            "status": CHECK_FAIL,
            "reason_code": "OOS_VIOLATION",
            "issues": [str(exc)],
        }

    max_dt_daily = str(d_df["trade_date"].max())
    max_dt_ref = str(r_df["trade_date"].max())

    d_win = d_df[(d_df["trade_date"] >= start_date) & (d_df["trade_date"] <= end_date)].copy()
    r_win = r_df[(r_df["trade_date"] >= start_date) & (r_df["trade_date"] <= end_date)].copy()

    for col in ("volume", "amount"):
        d_win[col] = pd.to_numeric(d_win[col], errors="coerce")
        r_win[col] = pd.to_numeric(r_win[col], errors="coerce")

    d_win = d_win.drop_duplicates(subset=["trade_date", "security_id"], keep="last")
    r_win = r_win.drop_duplicates(subset=["trade_date", "security_id"], keep="last")

    ref_key_count = len(r_win)
    daily_key_count = len(d_win)
    merged = r_win[["trade_date", "security_id", "volume", "amount"]].merge(
        d_win[["trade_date", "security_id", "volume", "amount"]],
        on=["trade_date", "security_id"],
        how="inner",
        suffixes=("_ref", "_daily"),
    )
    matched_key_count = len(merged)
    coverage_pct = (matched_key_count / ref_key_count * 100.0) if ref_key_count > 0 else 0.0

    if ref_key_count == 0 or matched_key_count == 0:
        return {
            "id": "R6-4",
            "name": "与 liq_202311_202402.csv 跨源口径一致性与 OOS 防火墙校验",
            "status": CHECK_FAIL,
            "reason_code": "NO_OVERLAP",
            "window": f"{start_date}..{end_date}",
            "ref_key_count": ref_key_count,
            "daily_key_count": daily_key_count,
            "matched_key_count": matched_key_count,
            "key_coverage_pct": round(coverage_pct, 4),
            "issues": [f"区间 {start_date}..{end_date} 内零重合 symbol x trade_date 样本"],
        }

    if coverage_pct < th.min_key_coverage_pct - 1e-12:
        reason_code = "LOW_KEY_COVERAGE"
        issues.append(
            f"symbol x trade_date 覆盖率 {coverage_pct:.2f}% ({matched_key_count}/{ref_key_count}) "
            f"< 最低要求 {th.min_key_coverage_pct:.2f}%"
        )

    valid_amt = merged[(merged["amount_ref"] > 0) & (merged["amount_daily"] > 0)].copy()
    valid_vol = merged[(merged["volume_ref"] > 0) & (merged["volume_daily"] > 0)].copy()

    if valid_amt.empty or valid_vol.empty:
        return {
            "id": "R6-4",
            "name": "与 liq_202311_202402.csv 跨源口径一致性与 OOS 防火墙校验",
            "status": CHECK_FAIL,
            "reason_code": "NO_POSITIVE_LIQ_ROWS",
            "issues": ["重合样本缺少有效正值 volume / amount 记录"],
        }

    amt_scale_val, amt_unit_note, amt_raw_med_ratio = _detect_canonical_unit_scale(
        valid_amt["amount_ref"].to_numpy(dtype=float),
        valid_amt["amount_daily"].to_numpy(dtype=float),
        (
            (1.0, "CNY (1x)"),
            (1000.0, "kCNY->CNY (x1000)"),
            (10000.0, "wanCNY->CNY (x10000)"),
        ),
        amount_scale,
    )
    vol_scale_val, vol_unit_note, vol_raw_med_ratio = _detect_canonical_unit_scale(
        valid_vol["volume_ref"].to_numpy(dtype=float),
        valid_vol["volume_daily"].to_numpy(dtype=float),
        (
            (1.0, "shares (1x)"),
            (100.0, "lots->shares (x100)"),
        ),
        volume_scale,
    )

    amt_err_pct = (
        np.abs(valid_amt["amount_daily"].to_numpy(dtype=float) * amt_scale_val - valid_amt["amount_ref"].to_numpy(dtype=float))
        / valid_amt["amount_ref"].to_numpy(dtype=float)
        * 100.0
    )
    vol_err_pct = (
        np.abs(valid_vol["volume_daily"].to_numpy(dtype=float) * vol_scale_val - valid_vol["volume_ref"].to_numpy(dtype=float))
        / valid_vol["volume_ref"].to_numpy(dtype=float)
        * 100.0
    )

    amt_med = float(np.median(amt_err_pct))
    amt_p95 = float(np.quantile(amt_err_pct, 0.95))
    amt_max = float(np.max(amt_err_pct))
    amt_drift_rows = int(np.sum(amt_err_pct > th.max_amount_rel_err_pct + 1e-12))
    amt_drift_rate = (amt_drift_rows / len(amt_err_pct)) * 100.0

    vol_med = float(np.median(vol_err_pct))
    vol_p95 = float(np.quantile(vol_err_pct, 0.95))
    vol_max = float(np.max(vol_err_pct))
    vol_drift_rows = int(np.sum(vol_err_pct > th.max_volume_rel_err_pct + 1e-12))
    vol_drift_rate = (vol_drift_rows / len(vol_err_pct)) * 100.0

    if (
        amt_p95 > th.max_amount_rel_err_pct + 1e-12
        or amt_drift_rate > th.max_drift_row_rate_pct + 1e-12
        or amt_max > th.max_single_row_rel_err_pct + 1e-12
    ):
        reason_code = "AMOUNT_DRIFT_EXCEEDED"
        issues.append(
            f"amount 跨源漂移超限：p95={amt_p95:.4f}% (容限 {th.max_amount_rel_err_pct:.2f}%), "
            f"max={amt_max:.4f}% (单行上限 {th.max_single_row_rel_err_pct:.2f}%), "
            f"超限行占比={amt_drift_rate:.2f}% ({amt_drift_rows}/{len(amt_err_pct)}), "
            f"单位口径={amt_unit_note}"
        )

    if (
        vol_p95 > th.max_volume_rel_err_pct + 1e-12
        or vol_drift_rate > th.max_drift_row_rate_pct + 1e-12
        or vol_max > th.max_single_row_rel_err_pct + 1e-12
    ):
        if reason_code == "OK":
            reason_code = "VOLUME_DRIFT_EXCEEDED"
        issues.append(
            f"volume 跨源漂移超限：p95={vol_p95:.4f}% (容限 {th.max_volume_rel_err_pct:.2f}%), "
            f"max={vol_max:.4f}% (单行上限 {th.max_single_row_rel_err_pct:.2f}%), "
            f"超限行占比={vol_drift_rate:.2f}% ({vol_drift_rows}/{len(vol_err_pct)}), "
            f"单位口径={vol_unit_note}"
        )

    return {
        "id": "R6-4",
        "name": "与 liq_202311_202402.csv 跨源口径一致性与 OOS 防火墙校验",
        "status": CHECK_PASS if not issues else CHECK_FAIL,
        "reason_code": "OK" if not issues else reason_code,
        "window": f"{start_date}..{end_date}",
        "ref_key_count": ref_key_count,
        "daily_key_count": daily_key_count,
        "matched_key_count": matched_key_count,
        "key_coverage_pct": round(coverage_pct, 4),
        "max_trade_date_daily": max_dt_daily,
        "max_trade_date_ref": max_dt_ref,
        "unit_conversion": {
            "amount_scale": amt_scale_val,
            "amount_unit_note": amt_unit_note,
            "amount_raw_median_ratio": round(amt_raw_med_ratio, 6),
            "volume_scale": vol_scale_val,
            "volume_unit_note": vol_unit_note,
            "volume_raw_median_ratio": round(vol_raw_med_ratio, 6),
        },
        "amount_metrics": {
            "compared_rows": len(amt_err_pct),
            "median_rel_err_pct": round(amt_med, 4),
            "p95_rel_err_pct": round(amt_p95, 4),
            "max_rel_err_pct": round(amt_max, 4),
            "drift_rows": amt_drift_rows,
            "drift_rate_pct": round(amt_drift_rate, 4),
        },
        "volume_metrics": {
            "compared_rows": len(vol_err_pct),
            "median_rel_err_pct": round(vol_med, 4),
            "p95_rel_err_pct": round(vol_p95, 4),
            "max_rel_err_pct": round(vol_max, 4),
            "drift_rows": vol_drift_rows,
            "drift_rate_pct": round(vol_drift_rate, 4),
        },
        "thresholds": asdict(th),
        "issues": issues,
    }


# ---------------------------------------------------------------------------
# Realistic Offline Mock Fixture Generator (`--mode mock`, zero live writes)
# ---------------------------------------------------------------------------
MOCK_SHENWAN_SECTORS: tuple[tuple[str, str], ...] = tuple(
    (f"SW{i:02d}", f"申万行业{i:02d}") for i in range(1, 26)
)


def build_mock_fixtures() -> dict[str, Any]:
    """Generate realistic in-sample synthetic/derived fixtures for R3-1..R3-3 & R5-1..R5-4."""
    dates = [f"2024-11-{d:02d}" for d in range(1, 16)]  # 15 in-sample days (< 2025-01-01)
    init_cash = 100_000_000.0

    # 1. Req 3-1: Multi-slot build_id=58 vs fixed_weights single-slot export (exact parity)
    eq_multi: list[dict[str, Any]] = []
    eq_fixed: list[dict[str, Any]] = []
    val_m = init_cash
    val_f = init_cash
    daily_rets = [
        0.0,
        0.0042,
        -0.0018,
        0.0031,
        0.0025,
        -0.0012,
        0.0038,
        0.0019,
        -0.0021,
        0.0029,
        0.0014,
        0.0033,
        -0.0009,
        0.0022,
        0.0018,
    ]
    for dt_str, r in zip(dates, daily_rets, strict=True):
        val_m = val_m * (1.0 + r)
        # Tiny 0.02 bps rounding parity delta well inside exact parity
        val_f = val_m + 180.0
        eq_multi.append(
            {
                "trade_date": dt_str,
                "total_equity": f"{val_m:.4f}",
                "daily_return": r,
            }
        )
        eq_fixed.append(
            {
                "trade_date": dt_str,
                "total_equity": f"{val_f:.4f}",
                "daily_return": r,
            }
        )

    # 2. Req 5 & Req 3-1 positions.csv: 125 stocks across 25 Shenwan sectors (5 per sector = 4% each,
    #    sector SW01 slightly heavier ~12% -> well below 19% RL5 warn; plus 1 suspended stock >= 5d)
    pos_rows: list[dict[str, Any]] = []
    n_stocks = 125
    for d_idx, dt_str in enumerate(dates):
        for i in range(n_stocks):
            sym = f"{600001 + i:06d}.SH"
            if i < 15:
                scode, sname = MOCK_SHENWAN_SECTORS[0]  # 15/125 = 12.0%
            else:
                sec_i = 1 + ((i - 15) % (len(MOCK_SHENWAN_SECTORS) - 1))
                scode, sname = MOCK_SHENWAN_SECTORS[sec_i]
            # Stock 600001.SH is suspended for 6 consecutive days (days 2..8) with valid sector
            if i == 0 and 2 <= d_idx <= 8:
                px = 10.00
            else:
                px = round(10.0 + 0.05 * ((i + d_idx) % 7), 2)
            qty = 68000
            mv = round(qty * px, 4)
            w_nav = round(mv / val_m, 10)
            pos_rows.append(
                {
                    "trade_date": dt_str,
                    "security_id": sym,
                    "qty": qty,
                    "sellable_qty": qty,
                    "avg_cost": round(px * 0.98, 4),
                    "close_price": px,
                    "market_value": mv,
                    "weight": w_nav,
                    "sector_code": scode,
                    "sector_name": sname,
                }
            )
    pos_df = pd.DataFrame(pos_rows, columns=list(EXPECTED_POSITIONS_FULL_COLUMNS))

    # Compute exact holdings_attribution ground truth from pos_df
    day_cnts: list[int] = []
    day_top3: list[float] = []
    day_peak: list[float] = []
    for _dt_str, grp in pos_df.groupby("trade_date", sort=True):
        sec_w = grp.groupby("sector_code")["market_value"].sum().to_numpy(dtype=float)
        sec_w = np.sort(sec_w / np.sum(sec_w))[::-1]
        day_cnts.append(len(sec_w))
        day_top3.append(float(np.sum(sec_w[:3])))
        day_peak.append(float(sec_w[0]))

    ha_truth = {
        "mean_sector_count": float(np.mean(day_cnts)),
        "mean_top3_sector_weight": float(np.mean(day_top3)),
        "peak_sector_weight": float(np.max(day_peak)),
        "sector_coverage": 1.0,
    }

    multislot_exp = {
        "summary": {
            "id": 2332,
            "name": "mock_build58_multislot",
            "initial_cash": init_cash,
            "metrics": {
                "cagr": 0.1357,
                "max_drawdown": 0.1028,
                "sharpe": 1.131,
                "calmar": 1.320,
                "total_fills": 16468,
            },
            "holdings_attribution": ha_truth,
        },
        "equity_curve": eq_multi,
        "trades": [],
    }
    fixed_exp = {
        "summary": {
            "id": 2999,
            "name": "mock_fixed_weights_single_slot",
            "initial_cash": init_cash,
            "metrics": {
                "cagr": 0.1357,
                "max_drawdown": 0.1028,
                "sharpe": 1.131,
                "calmar": 1.320,
                "total_fills": 16468,
            },
            "holdings_attribution": ha_truth,
        },
        "equity_curve": eq_fixed,
        "trades": [],
    }

    # 3. Req 3-2: Member max discovery_end_date watermark inheritance
    member_factors = [
        {
            "factor": {
                "id": 68490,
                "name": "v2_m2_w2_fs85_eqrank_pn_ss_lb60_s20",
                "discovery_end_date": "2024-12-31",
            },
            "eval": {"end_date": "2024-12-31"},
        },
        {
            "factor": {
                "id": 66308,
                "name": "v2_bl3_fs80_id_lgcap_eqrank_pn_ss_lb60_s50",
                "discovery_end_date": "2024-06-30",
            },
            "eval": {"end_date": "2024-12-31"},
        },
    ]
    meta_factor = {
        "factor": {
            "id": 69900,
            "name": "mock_fixed_weights_meta_68490_66308_40_60",
            "discovery_end_date": "2024-12-31",
        },
        "eval": {"end_date": "2024-12-31"},
    }

    # 4. Req 3-3: Study 25 voided HTTP 409 lock mock
    s25_snap = {
        "id": DEFAULT_VOIDED_STUDY,
        "name": "ridgeford_tmp_pr242_accept",
        "status": "voided",
        "fee_bps": 15.0,
        "total_factor_count": 0,
        "updated_at": "2026-12-27T15:53:00Z",
    }
    probe_409_raw = json.dumps(
        {
            "error": {
                "status": 409,
                "code": "conflict",
                "message": "study 25 is in terminal status 'voided' and cannot be modified",
            }
        }
    )
    probe_409 = parse_qsuite_cli_error(1, probe_409_raw, "")

    # 5. Req 6: `qsuite data daily` mock fixtures (R6-1..R6-4)
    r6_cli_help = (
        "Export Study-firewalled stock daily bars (allows pre-Segment-1 prewarm history)\n\n"
        "Price basis:\n"
        "  open, high, low, close, vwap: AdjPrice (backward-adjusted)\n"
        "  raw_close, pre_close: RawPrice (unadjusted exchange price)\n\n"
        "Usage: qsuite data daily [OPTIONS] --start <START> --out <OUT>\n\n"
        "Options:\n"
        "      --study <STUDY>              Study ID (required; no fallback without .qsuite.toml)\n"
        "      --symbols <SYMBOLS>          Comma-separated stock symbols\n"
        "      --symbols-file <FILE>        Path to newline-separated symbol list\n"
        "      --start <START>              Inclusive start trade_date (YYYY-MM-DD)\n"
        "      --end <END>                  Inclusive end trade_date (<= study.unlocked_end_date)\n"
        "      --fields <FIELDS>            Comma-separated columns\n"
        "      --format <FORMAT>            [possible values: csv, parquet]\n"
        "      --out <OUT>                  Output file path\n"
    )
    r6_price_basis_meta = {
        "price_basis": {
            "open": "AdjPrice",
            "high": "AdjPrice",
            "low": "AdjPrice",
            "close": "AdjPrice",
            "vwap": "AdjPrice",
            "raw_close": "RawPrice",
            "pre_close": "RawPrice",
        }
    }
    r6_prewarm_resp = parse_qsuite_cli_error(
        0, json.dumps({"status": "ok", "rows": 10, **r6_price_basis_meta}), ""
    )
    prewarm_dates = ["2017-12-01", "2017-12-08", "2017-12-15", "2017-12-22", "2017-12-29"]
    r6_prewarm_rows: list[dict[str, Any]] = []
    for dt_idx, dt_str in enumerate(prewarm_dates):
        for s_idx, sym in enumerate(REQ6_DEFAULT_PROBE_SYMBOLS):
            base_px = 13.20 if s_idx == 0 else 650.00
            px = round(base_px * (1.0 + 0.005 * dt_idx), 4)
            vol = 12_500_000.0 if s_idx == 0 else 2_100_000.0
            r6_prewarm_rows.append(
                {
                    "trade_date": dt_str,
                    "symbol": sym,
                    "open": round(px * 0.995, 4),
                    "high": round(px * 1.012, 4),
                    "low": round(px * 0.988, 4),
                    "close": px,
                    "vwap": round(px * 1.001, 4),
                    "volume": vol,
                    "amount": round(vol * px, 2),
                    "raw_close": round(px * 0.92, 4),
                    "pre_close": round(px * 0.915, 4),
                    "turnover_rate": round(0.85 + 0.1 * s_idx, 4),
                }
            )
    r6_prewarm_df = pd.DataFrame(r6_prewarm_rows, columns=list(REQ6_ALL_CONTRACT_COLUMNS))

    r6_no_study_resp = parse_qsuite_cli_error(
        1,
        json.dumps(
            {
                "error": {
                    "status": 400,
                    "code": "missing_study",
                    "message": "missing --study and no .qsuite.toml found in working directory",
                }
            }
        ),
        "",
    )
    r6_oos_reject_resp = parse_qsuite_cli_error(
        1,
        json.dumps(
            {
                "error": {
                    "status": 403,
                    "code": "oos_boundary_exceeded",
                    "message": (
                        f"requested --end {REQ6_OOS_PROBE_END} exceeds study 24 "
                        f"unlocked_end_date {IN_SAMPLE_MAX_DATE}"
                    ),
                }
            }
        ),
        "",
    )

    liq_dates = ["2023-11-15", "2023-12-15", "2024-01-15", "2024-02-05", "2024-02-29"]
    liq_syms = ["000001.SZ", "600519.SH", "600036.SH", "000858.SZ"]
    r6_ref_rows: list[dict[str, Any]] = []
    r6_daily_rows: list[dict[str, Any]] = []
    for d_idx, dt_str in enumerate(liq_dates):
        for s_idx, sym in enumerate(liq_syms):
            vol = float((8_000_000 + 1_200_000 * s_idx) * (1.0 + 0.03 * d_idx))
            amt = round(vol * (18.5 + 12.0 * s_idx), 2)
            turn = round(0.65 + 0.12 * s_idx, 4)
            r6_ref_rows.append(
                {
                    "trade_date": dt_str,
                    "security_id": sym,
                    "volume": vol,
                    "amount": amt,
                    "turn": turn,
                }
            )
            # Small realistic cross-source rounding delta (< 0.05%)
            r6_daily_rows.append(
                {
                    "trade_date": dt_str,
                    "symbol": sym,
                    "volume": round(vol * 1.0002, 2),
                    "amount": round(amt * 0.9998, 2),
                    "turnover_rate": turn,
                }
            )
    r6_ref_liq_df = pd.DataFrame(r6_ref_rows)
    r6_daily_liq_df = pd.DataFrame(r6_daily_rows)

    return {
        "fixed_exp": fixed_exp,
        "fixed_pos": pos_df.copy(),
        "multislot_exp": multislot_exp,
        "multislot_pos": pos_df.copy(),
        "meta_factor": meta_factor,
        "member_factors": member_factors,
        "voided_study_id": DEFAULT_VOIDED_STUDY,
        "voided_pre_snap": dict(s25_snap),
        "voided_post_snap": dict(s25_snap),
        "voided_probe_resp": probe_409,
        "req5_exp": multislot_exp,
        "req5_pos": pos_df.copy(),
        "r6_cli_help": r6_cli_help,
        "r6_price_basis_meta": r6_price_basis_meta,
        "r6_prewarm_resp": r6_prewarm_resp,
        "r6_prewarm_df": r6_prewarm_df,
        "r6_no_study_resp": r6_no_study_resp,
        "r6_oos_reject_resp": r6_oos_reject_resp,
        "r6_ref_liq_df": r6_ref_liq_df,
        "r6_daily_liq_df": r6_daily_liq_df,
    }


def run_mock_acceptance(only: str = "all") -> dict[str, Any]:
    """Execute full offline mock acceptance across R3-1..R3-3, R5-1..R5-4 and R6-1..R6-4."""
    fx = build_mock_fixtures()
    checks: list[dict[str, Any]] = []

    if only in ("all", "both", "req3"):
        checks.append(
            evaluate_r3_1_nav_and_holdings_alignment(
                fixed_exp=fx["fixed_exp"],
                fixed_pos=fx["fixed_pos"],
                multislot_exp=fx["multislot_exp"],
                multislot_pos=fx["multislot_pos"],
            )
        )
        checks.append(
            evaluate_r3_2_watermark_inheritance(
                meta_factor_payload=fx["meta_factor"],
                member_factor_payloads=fx["member_factors"],
            )
        )
        checks.append(
            evaluate_r3_3_voided_study_409_lock(
                study_id=fx["voided_study_id"],
                pre_study_snapshot=fx["voided_pre_snap"],
                probe_response=fx["voided_probe_resp"],
                post_study_snapshot=fx["voided_post_snap"],
                pre_combine_count=0,
                post_combine_count=0,
            )
        )

    if only in ("all", "both", "req5"):
        checks.append(evaluate_r5_1_positions_schema(list(fx["req5_pos"].columns)))
        checks.append(evaluate_r5_2_daily_sector_weights(fx["req5_pos"]))
        checks.append(
            evaluate_r5_3_holdings_attribution_reconcile(fx["req5_pos"], fx["req5_exp"])
        )
        checks.append(evaluate_r5_4_rl5_sector_cap(fx["req5_pos"]))

    if only in ("all", "req6"):
        checks.append(
            evaluate_r6_1_schema_basis_params_and_prewarm(
                prewarm_response=fx["r6_prewarm_resp"],
                prewarm_df=fx["r6_prewarm_df"],
                cli_help_text=fx["r6_cli_help"],
                price_basis_metadata=fx["r6_price_basis_meta"],
                prewarm_end=REQ6_PREWARM_END,
            )
        )
        checks.append(
            evaluate_r6_2_missing_study_rejection(
                probe_response=fx["r6_no_study_resp"],
                out_file_exists=False,
                cwd_has_qsuite_toml=False,
            )
        )
        checks.append(
            evaluate_r6_3_oos_boundary_hard_reject(
                study_id=DEFAULT_STUDY,
                unlocked_end_date=IN_SAMPLE_MAX_DATE,
                requested_end_date=REQ6_OOS_PROBE_END,
                probe_response=fx["r6_oos_reject_resp"],
                out_file_exists=False,
                out_row_count=0,
                out_max_trade_date=None,
            )
        )
        checks.append(
            evaluate_r6_4_cross_source_liq_consistency(
                daily_df=fx["r6_daily_liq_df"],
                ref_liq_df=fx["r6_ref_liq_df"],
            )
        )

    return _summarize_acceptance_report(mode="mock", only=only, checks=checks)


# ---------------------------------------------------------------------------
# Live Mode Helpers (Post-Deployment One-Click Runner)
# ---------------------------------------------------------------------------
def _resolve_qsuite_bin(explicit: str | None) -> str:
    if explicit:
        return explicit
    default_bin = Path.home() / ".local" / "bin" / "qsuite"
    if default_bin.exists():
        return str(default_bin)
    found = shutil.which("qsuite")
    if not found:
        raise FileNotFoundError("Could not find qsuite binary in ~/.local/bin/qsuite or PATH")
    return found


def _run_qsuite_cli(
    qsuite_bin: str,
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    proc = subprocess.run(
        [qsuite_bin, *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(cwd) if cwd is not None else None,
        env=env,
    )
    return parse_qsuite_cli_error(proc.returncode, proc.stdout, proc.stderr)


def _extract_study_unlocked_end_date(payload: dict[str, Any]) -> str:
    st = payload.get("study") or {}
    segments = st.get("segments") or []
    unlocked_ends = [
        str(seg.get("end_date"))[:10]
        for seg in segments
        if isinstance(seg, dict)
        and seg.get("unlocked_at") is not None
        and seg.get("end_date") is not None
    ]
    if unlocked_ends:
        return max(unlocked_ends)
    return IN_SAMPLE_MAX_DATE


def _run_live_req6_checks(
    *,
    qbin: str,
    study: int,
    req6_symbols: list[str] | None,
    req6_prewarm_start: str,
    req6_prewarm_end: str,
    req6_oos_probe_end: str,
    req6_liq_csv: Path | None,
) -> list[dict[str, Any]]:
    """Run live post-deployment R6-1..R6-4 checks inside isolated temporary directories."""
    probe_syms = list(req6_symbols or REQ6_DEFAULT_PROBE_SYMBOLS)
    syms_csv_arg = ",".join(probe_syms)
    all_fields_arg = ",".join(REQ6_ALL_CONTRACT_COLUMNS)
    checks: list[dict[str, Any]] = []

    help_proc = subprocess.run(
        [qbin, "data", "daily", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    cli_help_text = help_proc.stdout if help_proc.returncode == 0 else help_proc.stderr

    with tempfile.TemporaryDirectory(prefix="qsuite_req6_accept_") as tmp_dir:
        tmp_root = Path(tmp_dir)

        # R6-1: Pre-Segment-1 prewarm + 9+3 schema + AdjPrice/RawPrice + CLI flags/parquet
        prewarm_csv = tmp_root / "prewarm.csv"
        prewarm_resp = _run_qsuite_cli(
            qbin,
            [
                "data",
                "daily",
                "--study",
                str(study),
                "--symbols",
                syms_csv_arg,
                "--start",
                req6_prewarm_start,
                "--end",
                req6_prewarm_end,
                "--fields",
                all_fields_arg,
                "--format",
                "csv",
                "--out",
                str(prewarm_csv),
                "--json",
            ],
        )
        prewarm_df = (
            pd.read_csv(prewarm_csv)
            if prewarm_csv.is_file() and prewarm_csv.stat().st_size > 0
            else pd.DataFrame()
        )

        # Verify --symbols-file + --fields + --format parquet end-to-end
        syms_file = tmp_root / "probe_symbols.txt"
        syms_file.write_text("\n".join(probe_syms) + "\n", encoding="utf-8")
        pq_path = tmp_root / "prewarm.parquet"
        subset_fields = ["trade_date", "symbol", "close", "volume", "amount"]
        pq_resp = _run_qsuite_cli(
            qbin,
            [
                "data",
                "daily",
                "--study",
                str(study),
                "--symbols-file",
                str(syms_file),
                "--start",
                req6_prewarm_start,
                "--end",
                req6_prewarm_end,
                "--fields",
                ",".join(subset_fields),
                "--format",
                "parquet",
                "--out",
                str(pq_path),
                "--json",
            ],
        )
        symbols_file_ok = pq_resp.get("rc") == 0 and pq_path.is_file()
        parquet_ok = False
        fields_filter_ok = False
        if symbols_file_ok:
            try:
                pq_df = pd.read_parquet(pq_path)
                parquet_ok = len(pq_df) > 0
                fields_filter_ok = list(pq_df.columns) == subset_fields
            except (OSError, ValueError):
                parquet_ok = False
                fields_filter_ok = False

        checks.append(
            evaluate_r6_1_schema_basis_params_and_prewarm(
                prewarm_response=prewarm_resp,
                prewarm_df=prewarm_df,
                cli_help_text=cli_help_text,
                price_basis_metadata=prewarm_resp.get("parsed"),
                prewarm_end=req6_prewarm_end,
                symbols_file_ok=symbols_file_ok,
                fields_filter_ok=fields_filter_ok,
                parquet_ok=parquet_ok,
            )
        )

        # R6-2: Missing --study in empty temp dir without .qsuite.toml (and QSUITE_STUDY unset)
        empty_cwd = tmp_root / "no_study_cwd"
        empty_cwd.mkdir(parents=True, exist_ok=True)
        no_study_out = empty_cwd / "should_not_exist.csv"
        clean_env = {k: v for k, v in os.environ.items() if k != "QSUITE_STUDY"}
        no_study_resp = _run_qsuite_cli(
            qbin,
            [
                "data",
                "daily",
                "--symbols",
                syms_csv_arg,
                "--start",
                req6_prewarm_start,
                "--end",
                req6_prewarm_end,
                "--format",
                "csv",
                "--out",
                str(no_study_out),
                "--json",
            ],
            cwd=empty_cwd,
            env=clean_env,
        )
        checks.append(
            evaluate_r6_2_missing_study_rejection(
                probe_response=no_study_resp,
                out_file_exists=no_study_out.exists(),
                cwd_has_qsuite_toml=(empty_cwd / ".qsuite.toml").exists(),
            )
        )

        # R6-3: OOS boundary hard rejection (anti-silent-truncation)
        study_show = _run_qsuite_cli(qbin, ["study", "show", "--study", str(study), "--json"])
        unlocked_end = _extract_study_unlocked_end_date(study_show.get("parsed") or {})
        oos_out = tmp_root / "oos_must_not_exist.csv"
        oos_resp = _run_qsuite_cli(
            qbin,
            [
                "data",
                "daily",
                "--study",
                str(study),
                "--symbols",
                syms_csv_arg,
                "--start",
                "2024-12-20",
                "--end",
                req6_oos_probe_end,
                "--format",
                "csv",
                "--out",
                str(oos_out),
                "--json",
            ],
        )
        oos_exists = oos_out.exists()
        oos_rows = 0
        oos_max_dt: str | None = None
        if oos_exists and oos_out.stat().st_size > 0:
            try:
                leak_df = pd.read_csv(oos_out)
                oos_rows = len(leak_df)
                if "trade_date" in leak_df.columns and not leak_df.empty:
                    oos_max_dt = str(leak_df["trade_date"].astype(str).max())[:10]
            except (OSError, ValueError, pd.errors.ParserError):
                oos_rows = -1
        checks.append(
            evaluate_r6_3_oos_boundary_hard_reject(
                study_id=study,
                unlocked_end_date=unlocked_end,
                requested_end_date=req6_oos_probe_end,
                probe_response=oos_resp,
                out_file_exists=oos_exists,
                out_row_count=oos_rows,
                out_max_trade_date=oos_max_dt,
            )
        )

        # R6-4: Cross-source consistency vs cached liq_202311_202402.csv (read-only)
        liq_path, _liq_src = resolve_cache_csv_path(
            LIQ_CACHE_FILENAME, "RIDGEFORD_LIQ_CSV", req6_liq_csv
        )
        if not liq_path.is_file():
            checks.append(
                {
                    "id": "R6-4",
                    "name": "与 liq_202311_202402.csv 跨源口径一致性与 OOS 防火墙校验",
                    "status": CHECK_SKIPPED,
                    "issues": [f"未找到参考样本文件 {liq_path}（可通过 --req6-liq-csv 指定）"],
                }
            )
        else:
            ref_liq_df = pd.read_csv(liq_path)
            sym_col = "security_id" if "security_id" in ref_liq_df.columns else "symbol"
            ref_syms = sorted(ref_liq_df[sym_col].dropna().astype(str).unique().tolist())
            liq_syms_file = tmp_root / "liq_symbols.txt"
            liq_syms_file.write_text("\n".join(ref_syms) + "\n", encoding="utf-8")
            daily_liq_csv = tmp_root / "daily_liq.csv"
            daily_liq_resp = _run_qsuite_cli(
                qbin,
                [
                    "data",
                    "daily",
                    "--study",
                    str(study),
                    "--symbols-file",
                    str(liq_syms_file),
                    "--start",
                    MICROCAP_WINDOW_START,
                    "--end",
                    MICROCAP_WINDOW_END,
                    "--fields",
                    "trade_date,symbol,volume,amount,turnover_rate",
                    "--format",
                    "csv",
                    "--out",
                    str(daily_liq_csv),
                    "--json",
                ],
            )
            if daily_liq_resp.get("rc") != 0 or not daily_liq_csv.is_file():
                checks.append(
                    {
                        "id": "R6-4",
                        "name": "与 liq_202311_202402.csv 跨源口径一致性与 OOS 防火墙校验",
                        "status": CHECK_FAIL,
                        "reason_code": "DAILY_LIQ_FETCH_FAILED",
                        "issues": [
                            (
                                f"qsuite data daily 导出 {MICROCAP_WINDOW_START}..{MICROCAP_WINDOW_END} 失败: "
                                f"HTTP {daily_liq_resp.get('http_status')} ({daily_liq_resp.get('error_message')})"
                            )
                        ],
                    }
                )
            else:
                daily_liq_df = pd.read_csv(daily_liq_csv)
                checks.append(
                    evaluate_r6_4_cross_source_liq_consistency(
                        daily_df=daily_liq_df,
                        ref_liq_df=ref_liq_df,
                    )
                )

    return checks


def _study_snapshot(payload: dict[str, Any]) -> dict[str, Any]:
    st = payload.get("study") or {}
    return {
        "id": st.get("id"),
        "name": st.get("name"),
        "status": st.get("status"),
        "fee_bps": st.get("fee_bps"),
        "total_factor_count": payload.get("total_factor_count"),
        "updated_at": st.get("updated_at"),
    }


def run_live_acceptance(
    *,
    study: int,
    only: str,
    fixed_bt: int | None,
    multislot_bt: int | None,
    meta_factor_id: int | None,
    member_factor_ids: list[int] | None,
    voided_study: int,
    voided_factor_set: int,
    req5_bt: int | None,
    export_base: Path,
    qsuite_bin: str | None = None,
    req6_symbols: list[str] | None = None,
    req6_prewarm_start: str = REQ6_PREWARM_START,
    req6_prewarm_end: str = REQ6_PREWARM_END,
    req6_oos_probe_end: str = REQ6_OOS_PROBE_END,
    req6_liq_csv: Path | None = None,
) -> dict[str, Any]:
    """Run live post-deployment platform acceptance for Req 3/3, Req 5 & Req 6."""
    qbin = _resolve_qsuite_bin(qsuite_bin)
    checks: list[dict[str, Any]] = []

    if only in ("all", "both", "req3"):
        # R3-1: fixed_weights vs multislot backtest exports
        if fixed_bt is not None and multislot_bt is not None:
            f_exp, f_pos = load_export_bundle(fixed_bt, study, export_base)
            m_exp, m_pos = load_export_bundle(multislot_bt, study, export_base)
            checks.append(
                evaluate_r3_1_nav_and_holdings_alignment(
                    fixed_exp=f_exp,
                    fixed_pos=f_pos,
                    multislot_exp=m_exp,
                    multislot_pos=m_pos,
                )
            )
        else:
            checks.append(
                {
                    "id": "R3-1",
                    "name": "fixed_weights 单槽 vs build_id=58 多槽逐日净值与持仓对齐",
                    "status": CHECK_SKIPPED,
                    "issues": ["未提供 --fixed-bt 与 --multislot-bt"],
                }
            )

        # R3-2: Watermark inheritance
        if meta_factor_id is not None and member_factor_ids:
            meta_r = _run_qsuite_cli(
                qbin, ["factor", "show", str(meta_factor_id), "--study", str(study), "--json"]
            )
            member_payloads = [
                _run_qsuite_cli(
                    qbin, ["factor", "show", str(fid), "--study", str(study), "--json"]
                )["parsed"]
                or {}
                for fid in member_factor_ids
            ]
            checks.append(
                evaluate_r3_2_watermark_inheritance(
                    meta_factor_payload=meta_r["parsed"] or {},
                    member_factor_payloads=member_payloads,
                )
            )
        else:
            checks.append(
                {
                    "id": "R3-2",
                    "name": "成员最大 discovery_end_date 水印继承与盲态防火墙",
                    "status": CHECK_SKIPPED,
                    "issues": ["未提供 --meta-factor 与 --member-factors"],
                }
            )

        # R3-3: Terminal voided study HTTP 409 lock probe
        if voided_study in PROTECTED_STUDIES:
            raise ValueError(
                f"SAFETY ABORT: --voided-study {voided_study} is in protected studies {sorted(PROTECTED_STUDIES)}"
            )
        pre_r = _run_qsuite_cli(qbin, ["study", "show", "--study", str(voided_study), "--json"])
        pre_c = _run_qsuite_cli(qbin, ["combine", "list", "--study", str(voided_study), "--json"])
        pre_snap = _study_snapshot(pre_r["parsed"] or {})
        pre_c_cnt = len(pre_c["parsed"]) if isinstance(pre_c["parsed"], list) else 0
        if pre_snap.get("status") != "voided":
            raise RuntimeError(
                f"SAFETY ABORT: Study {voided_study} status is {pre_snap.get('status')!r}, expected 'voided'"
            )
        probe_resp = _run_qsuite_cli(
            qbin,
            [
                "combine",
                "run",
                "--study",
                str(voided_study),
                "--factor-set",
                str(voided_factor_set),
                "--model-type",
                "fixed_weights",
                "--name",
                "tmp_void_fixed_weights_409_probe",
                "--no-wait",
                "--json",
            ],
        )
        post_r = _run_qsuite_cli(qbin, ["study", "show", "--study", str(voided_study), "--json"])
        post_c = _run_qsuite_cli(qbin, ["combine", "list", "--study", str(voided_study), "--json"])
        post_snap = _study_snapshot(post_r["parsed"] or {})
        post_c_cnt = len(post_c["parsed"]) if isinstance(post_c["parsed"], list) else 0
        checks.append(
            evaluate_r3_3_voided_study_409_lock(
                study_id=voided_study,
                pre_study_snapshot=pre_snap,
                probe_response=probe_resp,
                post_study_snapshot=post_snap,
                pre_combine_count=pre_c_cnt,
                post_combine_count=post_c_cnt,
            )
        )

    if only in ("all", "both", "req5"):
        if req5_bt is not None:
            r5_exp, r5_pos = load_export_bundle(req5_bt, study, export_base)
            checks.append(evaluate_r5_1_positions_schema(list(r5_pos.columns)))
            checks.append(evaluate_r5_2_daily_sector_weights(r5_pos))
            checks.append(evaluate_r5_3_holdings_attribution_reconcile(r5_pos, r5_exp))
            checks.append(evaluate_r5_4_rl5_sector_cap(r5_pos))
        else:
            for cid, cname in (
                ("R5-1", "positions.csv 列序向后兼容性检查（8 基列 + 2 行业列）"),
                ("R5-2", "每日行业权重之和 100% 与空值/停牌退市覆盖率检查"),
                ("R5-3", "与 export.json['summary']['holdings_attribution'] 精确对账"),
                ("R5-4", "RL5 <= 20% 单表直验（对齐 v2_eod_reconcile.py 契约）"),
            ):
                checks.append(
                    {
                        "id": cid,
                        "name": cname,
                        "status": CHECK_SKIPPED,
                        "issues": ["未提供 --req5-bt"],
                    }
                )

    if only in ("all", "req6"):
        checks.extend(
            _run_live_req6_checks(
                qbin=qbin,
                study=study,
                req6_symbols=req6_symbols,
                req6_prewarm_start=req6_prewarm_start,
                req6_prewarm_end=req6_prewarm_end,
                req6_oos_probe_end=req6_oos_probe_end,
                req6_liq_csv=req6_liq_csv,
            )
        )

    return _summarize_acceptance_report(mode="live", only=only, checks=checks)


# ---------------------------------------------------------------------------
# Summary & Markdown Renderer
# ---------------------------------------------------------------------------
def _summarize_acceptance_report(
    *,
    mode: str,
    only: str,
    checks: list[dict[str, Any]],
) -> dict[str, Any]:
    pass_cnt = sum(1 for c in checks if c["status"] == CHECK_PASS)
    fail_cnt = sum(1 for c in checks if c["status"] == CHECK_FAIL)
    skip_cnt = sum(1 for c in checks if c["status"] == CHECK_SKIPPED)
    overall = CHECK_PASS if fail_cnt == 0 and pass_cnt > 0 else CHECK_FAIL
    return {
        "schema_version": "qsuite-req3-req5-acceptance/1.0",
        "mode": mode,
        "only": only,
        "overall_status": overall,
        "exit_code": 0 if overall == CHECK_PASS else 2,
        "counts": {
            "total": len(checks),
            "pass": pass_cnt,
            "fail": fail_cnt,
            "skipped": skip_cnt,
        },
        "failed_check_ids": [c["id"] for c in checks if c["status"] == CHECK_FAIL],
        "checks": checks,
    }


def render_acceptance_markdown(report: dict[str, Any]) -> str:
    """Render structured Markdown acceptance scorecard for Req 3/3, Req 5 & Req 6."""
    cnt = report["counts"]
    lines: list[str] = [
        "# QSuite 需求 3/3（`fixed_weights`）、需求 5（`positions.csv` 行业列）与需求 6（`qsuite data daily`）平台验收计分单",
        "",
        (
            f"- **运行模式**：`{report['mode']}`｜**范围**：`{report['only']}`｜"
            f"**总判定**：**`{report['overall_status']}`**（`{cnt['pass']} PASS / {cnt['fail']} FAIL / {cnt['skipped']} SKIPPED`, `exit_code = {report['exit_code']}`）"
        ),
        "",
        "| 编号 | 验收项 | 结果 | 关键实测指标 / 失败原因 |",
        "|---|---|:---:|---|",
    ]

    for c in report["checks"]:
        cid = c["id"]
        st = c["status"]
        if st == CHECK_SKIPPED:
            summary = "; ".join(c.get("issues") or ["skipped"])
        elif cid == "R3-1":
            summary = (
                f"tier=`{c.get('alignment_tier')}`, days=`{c.get('aligned_days')}`, "
                f"max|ΔNAV|=`{c.get('max_abs_nav_diff_bps')} bps` (`{c.get('max_abs_nav_diff_yuan')}元`), "
                f"Jaccard=`{c.get('mean_daily_holdings_jaccard')}`, fillsΔ=`{c.get('total_fills_diff')}`"
            )
        elif cid == "R3-2":
            summary = (
                f"meta=`{(c.get('meta_factor') or {}).get('discovery_end_date')}`, "
                f"max(member)=`{c.get('expected_max_discovery_end_date')}`, "
                f"code=`{c.get('reason_code')}`"
            )
        elif cid == "R3-3":
            summary = (
                f"Study `{c.get('study_id')}` (`{c.get('pre_status')}`), "
                f"HTTP=`{c.get('probe_http_status')}` (`{c.get('probe_error_code')}`), "
                f"zero_side_effects=`{c.get('zero_side_effects')}`"
            )
        elif cid == "R5-1":
            summary = (
                f"cols=`{len(c.get('observed_columns') or [])}`, "
                f"prefix8=`{c.get('prefix_8_exact_match')}`, suffix2=`{c.get('suffix_sector_exact_match')}`"
            )
        elif cid == "R5-2":
            summary = (
                f"days=`{c.get('invested_days')}`, sum∈`[{c.get('min_daily_sector_weight_sum_pct')}%, "
                f"{c.get('max_daily_sector_weight_sum_pct')}%]`, null=`{c.get('null_sector_rate_pct')}%`, "
                f"停牌覆盖=`{c.get('suspended_sector_coverage_pct')}%`"
            )
        elif cid == "R5-3":
            d = c.get("diffs") or {}
            summary = (
                f"Δsector_cnt=`{d.get('avg_sector_count_rel_diff_pct')}%`, "
                f"Δtop3=`{d.get('top3_sector_weight_diff_pct')}%`, "
                f"Δpeak=`{d.get('max_single_sector_weight_diff_pct')}%`"
            )
        elif cid == "R5-4":
            summary = (
                f"RL5=`{c.get('rl5_status')}`, peak=`{c.get('peak_sector_weight_pct')}%` "
                f"(`{c.get('peak_sector_code')}` @ `{c.get('peak_sector_date')}`), "
                f">20%连日=`{c.get('max_consec_days_over_20')}`d"
            )
        elif cid == "R6-1":
            summary = (
                f"HTTP=`{c.get('http_status')}`, rows=`{c.get('row_count')}`, "
                f"max_dt=`{c.get('max_trade_date')}`<=`{c.get('prewarm_end')}`, "
                f"cols=`{len(c.get('observed_columns') or [])}`, "
                f"basis=`{c.get('price_basis_tokens_found')}`"
            )
        elif cid == "R6-2":
            summary = (
                f"HTTP=`{c.get('probe_http_status')}` (`{c.get('probe_error_code')}`), "
                f"out_file_exists=`{c.get('out_file_exists')}`"
            )
        elif cid == "R6-3":
            summary = (
                f"Study `{c.get('study_id')}` (`<={c.get('unlocked_end_date')}`), "
                f"req_end=`{c.get('requested_end_date')}`, "
                f"HTTP=`{c.get('probe_http_status')}`, "
                f"zero_output=`{c.get('zero_output_enforced')}`"
            )
        elif cid == "R6-4":
            am = c.get("amount_metrics") or {}
            vm = c.get("volume_metrics") or {}
            uc = c.get("unit_conversion") or {}
            summary = (
                f"cov=`{c.get('key_coverage_pct')}%`, "
                f"amt_p95=`{am.get('p95_rel_err_pct')}%` (`{uc.get('amount_unit_note')}`), "
                f"vol_p95=`{vm.get('p95_rel_err_pct')}%` (`{uc.get('volume_unit_note')}`), "
                f"max_dt=`{c.get('max_trade_date_daily')}`"
            )
        else:
            summary = ""

        if c.get("issues") and st == CHECK_FAIL:
            summary = f"{summary}｜FAIL: {'; '.join(c['issues'])}"
        lines.append(f"| `{cid}` | {c['name']} | **`{st}`** | {summary} |")

    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Pre-deployment acceptance scaffold for QSuite Req 3/3 (fixed_weights), "
            "Req 5 (positions.csv sector columns), and Req 6 (qsuite data daily)."
        )
    )
    parser.add_argument(
        "--mode",
        choices=["mock", "live"],
        default="mock",
        help="Execution mode: `mock` (100%% offline synthetic, 11/11 PASS) or `live` (post-deployment).",
    )
    parser.add_argument(
        "--only",
        choices=["all", "both", "req3", "req5", "req6"],
        default="all",
        help="Select checks to execute (default: all; `both` runs legacy req3+req5).",
    )
    # Live mode arguments
    parser.add_argument("--study", type=int, default=DEFAULT_STUDY)
    parser.add_argument("--fixed-bt", type=int, default=None)
    parser.add_argument("--multislot-bt", type=int, default=None)
    parser.add_argument("--meta-factor", type=int, default=None)
    parser.add_argument("--member-factors", type=int, nargs="*", default=None)
    parser.add_argument("--voided-study", type=int, default=DEFAULT_VOIDED_STUDY)
    parser.add_argument("--voided-factor-set", type=int, default=1)
    parser.add_argument("--req5-bt", type=int, default=None)
    parser.add_argument("--req6-symbols", type=str, nargs="*", default=None)
    parser.add_argument("--req6-prewarm-start", type=str, default=REQ6_PREWARM_START)
    parser.add_argument("--req6-prewarm-end", type=str, default=REQ6_PREWARM_END)
    parser.add_argument("--req6-oos-probe-end", type=str, default=REQ6_OOS_PROBE_END)
    parser.add_argument("--req6-liq-csv", type=Path, default=None)
    parser.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    parser.add_argument("--qsuite-bin", type=str, default=None)

    # Output arguments
    parser.add_argument("--json", action="store_true", dest="emit_json")
    parser.add_argument("--markdown", action="store_true", dest="emit_markdown")
    parser.add_argument("--out-json", type=Path, default=None)
    parser.add_argument("--out-md", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.mode == "mock":
        report = run_mock_acceptance(only=args.only)
    else:
        report = run_live_acceptance(
            study=args.study,
            only=args.only,
            fixed_bt=args.fixed_bt,
            multislot_bt=args.multislot_bt,
            meta_factor_id=args.meta_factor,
            member_factor_ids=args.member_factors,
            voided_study=args.voided_study,
            voided_factor_set=args.voided_factor_set,
            req5_bt=args.req5_bt,
            export_base=args.export_base,
            qsuite_bin=args.qsuite_bin,
            req6_symbols=args.req6_symbols,
            req6_prewarm_start=args.req6_prewarm_start,
            req6_prewarm_end=args.req6_prewarm_end,
            req6_oos_probe_end=args.req6_oos_probe_end,
            req6_liq_csv=args.req6_liq_csv,
        )

    md_text = render_acceptance_markdown(report)
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(md_text, encoding="utf-8")

    if args.emit_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.emit_markdown or (args.out_json is None and args.out_md is None):
        print(md_text, end="")

    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
