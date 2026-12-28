#!/usr/bin/env python3
"""One-Click Ridgeford v2.2 Freeze Hard-Gate Evaluator & Seg2 Unlock Approval Package CLI.

Consolidates all 13 frozen `v2.2` governance, performance, Red-Team, PR #254 accounting,
parameter flatness plateau, blind-state firewall, and repository hygiene hard gates into
a single deterministic `GO / NO-GO` approval generator (zero new backtests, zero remote
compiles, zero strategy edits).

13 Hard Gates (`PASS / FAIL / MISSING`):
  1.  Track 1 Factor Compliance: `max(|corr_vol|) <= 0.25`, `min(corr_size) >= +0.32`,
      `max(to10_5d) <= 0.18`
  2.  Annualized Return: `CAGR >= 15.0%` (exact `Δ vs 15.0%`)
  3.  Maximum Drawdown: `MaxDD <= 12.0%` (exact headroom)
  4.  Sharpe Ratio: `Sharpe >= 1.20` (exact `Δ vs 1.20`)
  5.  Calmar Ratio: `Calmar >= 1.30` (exact `Δ vs 1.30`)
  6.  Calendar-Year Consistency: `6/6` positive years (including `2022 > 0`)
  7.  Scale Robustness: `50M-200M CAGR spread <= 0.30%` and `100M->300M R3a drop <= 0.40%`
  8.  Execution Cleanliness: `rejected == 0` and `liquidations == 0`
  9.  Full Red-Team Certification: `RT-G1..RT-G8` `8/8` ALL-GREEN
  10. PR #254 Accounting Closure: post-4dp/delist `|ΔNAV residual| <= 0.05 bps`,
      close coverage `100%`, ex-div-free closed stock max diff `0.000000 CNY`, IF/IC pass
  11. Parameter Flatness Plateau: neighbor runs all `6/6`, `0 IF flips`,
      `max |ΔCalmar| <= 0.03` (honestly marks `MISSING/NEEDS_FLATNESS` when absent)
  12. Blind-State Firewall: `Study 24 Seg2 == LOCKED` and `max(trade_date) < 2025-01-01`
  13. Branch Hygiene Gate: `check_portfolio_branch_hygiene.py` `G1-G7` ALL PASS,
      `0 FAIL / 0 WARNING`

Exit Codes:
  - `0`: `GO` (all 13 gates PASS on at least one freeze-eligible candidate; ready for
         PM Linxi & owner `Needs you` Seg2 unlock approval)
  - `2`: `NO-GO` (one or more hard gates FAIL or MISSING)

Usage:
    # Read-only verification on Study 24 official 3-tier champions (zero new backtests)
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/v2_release_gate.py --preset champions \\
        --check-pr254 --check-hygiene --check-study24 --markdown

    # Single future candidate (e.g., H24) approval package
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/v2_release_gate.py --bt-id 2332 \\
        --rt-map 50m_r1=2337,100m_r1=2332,200m_r1=2338,200m_r3a=2335,300m_r3a=2339,100m_25bps_r1=2343,100m_3t_r1=2340,worst_200m_25bps_3t_r3a=2333 \\
        --flatness-bts 2342 2341 --factor-ids 68490 66308 \\
        --check-pr254 --check-hygiene --check-study24 --markdown
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_stage1bc import extract_run_record, fetch_show
from check_portfolio_branch_hygiene import (
    DEFAULT_BASE_REF,
    evaluate_study24_blind_state,
    run_hygiene_audit,
)
from v2_eod_reconcile import PR254_PASS, evaluate_pr254_closure_pure
from v2_m2_intake_pipeline import (
    CANONICAL_CHAMPION_TIERS,
    DEFAULT_STUDY,
    IDX_CACHE_FILENAME,
    LIQ_CACHE_FILENAME,
    OOS_CUTOFF,
    REDTEAM_SUITE_CELLS,
    evaluate_factor_preflight,
    fetch_combines_by_factor_id,
    fetch_factor_json,
    fetch_study_json,
    resolve_default_cache_file,
    resolve_export_base,
    run_audit,
)

DEFAULT_EXPORT_BASE: Path = resolve_export_base()
DEFAULT_IDX_CSV: Path = resolve_default_cache_file("RIDGEFORD_IDX_CSV", IDX_CACHE_FILENAME)
DEFAULT_LIQ_CSV: Path = resolve_default_cache_file("RIDGEFORD_LIQ_CSV", LIQ_CACHE_FILENAME)

# ---------------------------------------------------------------------------
# Constants & Frozen v2.2 Gate Threshold Contracts
# ---------------------------------------------------------------------------
GATE_PASS = "PASS"
GATE_FAIL = "FAIL"
GATE_MISSING = "MISSING"

VERDICT_GO = "GO"
VERDICT_NO_GO = "NO-GO"

EXIT_GO = 0
EXIT_NO_GO = 2

RELEASE_GATE_THRESHOLDS: dict[str, Any] = {
    # Gate 1: Track 1 factor compliance
    "max_abs_corr_vol": 0.25,
    "min_corr_size": 0.32,
    "max_to10_5d": 0.18,
    # Gates 2-6: Core performance & consistency
    "cagr_min_pct": 15.0,
    "mdd_max_pct": 12.0,
    "sharpe_min": 1.20,
    "calmar_min": 1.30,
    "pos_years_required": 6,
    "total_years_required": 6,
    # Gate 7: Scale robustness
    "scale_50_200_max_spread_pct": 0.30,
    "scale_100_300_r3a_max_drop_pct": 0.40,
    # Gate 8: Execution cleanliness
    "max_rejected": 0,
    "max_liquidations": 0,
    # Gate 9: Red-Team certification
    "rt_required_passed": 8,
    # Gate 10: PR #254 accounting closure
    "pr254_max_abs_nav_residual_bps": 0.05,
    "pr254_close_coverage_req_pct": 100.0,
    "pr254_clean_stock_max_diff_yuan": 1e-6,
    # Gate 11: Parameter flatness plateau
    "flatness_min_neighbors": 1,
    "flatness_pos_years_required": 6,
    "flatness_max_if_flips": 0,
    "flatness_max_abs_delta_calmar": 0.03,
    # Gate 12: Blind-state OOS firewall
    "oos_cutoff": OOS_CUTOFF,
    # Gate 13: Branch hygiene
    "hygiene_max_fail": 0,
    "hygiene_max_warning": 0,
}

# Authoritative flatness & slot metadata augmenting CANONICAL_CHAMPION_TIERS.
# All 3 official champions carry verified non-tuning FG-11 flatness neighbors:
#   - BT#2255 (h=60% 80/20): BT#2355 (180,25), BT#2357 (120,40) [H27a]
#   - BT#2332 (h=50% 85/15): BT#2342 (180,25), BT#2341 (180,40) [H22]
#   - BT#2331 (h=40% 85/15): BT#2356 (180,25), BT#2358 (120,40), BT#2354 (180,40) [H27b]
CHAMPION_EXTRAS: dict[int, dict[str, Any]] = {
    2255: {
        "role": "稳健档总冠 (<=8% 回撤约束，非 15% CAGR 冲线档)",
        "factor_ids": [66283, 66308],
        "flatness_bts": [2355, 2357],
    },
    2332: {
        "role": "均衡/Sharpe总冠 (<=10%)",
        "factor_ids": [68490, 66308],
        "flatness_bts": [2342, 2341],
    },
    2331: {
        "role": "合规CAGR总冠 (<=12%)",
        "factor_ids": [68490, 66308],
        "flatness_bts": [2356, 2358, 2354],
    },
}

EXPECTED_RT_CELL_KEYS: tuple[str, ...] = tuple(c[0] for c in REDTEAM_SUITE_CELLS)


# ---------------------------------------------------------------------------
# Pure Gate Evaluators (Gates 1..13)
# ---------------------------------------------------------------------------
def _gate_record(
    num: int,
    key: str,
    name: str,
    status: str,
    *,
    threshold: str,
    actual: str,
    delta: float | None = None,
    detail: str = "",
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": f"FG-{num:02d}",
        "num": num,
        "key": key,
        "name": name,
        "status": status,
        "threshold": threshold,
        "actual": actual,
        "delta": delta,
        "detail": detail,
        "metrics": metrics or {},
    }


def _evaluate_gate_01_track1(factors: list[dict[str, Any]] | None) -> dict[str, Any]:
    t = RELEASE_GATE_THRESHOLDS
    thr = f"max(|corr_vol|)<={t['max_abs_corr_vol']:.2f}, min(corr_size)>={t['min_corr_size']:+.2f}, max(to10_5d)<={t['max_to10_5d']:.2f}"
    if not factors:
        return _gate_record(
            1,
            "track1_compliance",
            "轨道 1 因子准入合规",
            GATE_MISSING,
            threshold=thr,
            actual="MISSING (未提供挂载因子信息)",
            detail="缺少因子评估数据，无法核验 Track 1 三项准入门槛",
        )

    max_abs_cv = max(abs(float(f["corr_vol"])) for f in factors)
    min_cs = min(float(f["corr_size"]) for f in factors)
    max_to = max(float(f["to10_5d"]) for f in factors)
    oos_viol = [
        f["factor_id"]
        for f in factors
        if str(f.get("eval_end_date") or "")[:10] >= OOS_CUTOFF
    ]

    failures: list[str] = []
    if max_abs_cv > t["max_abs_corr_vol"] + 1e-12:
        failures.append(
            f"max(|corr_vol|)={max_abs_cv:.4f} > {t['max_abs_corr_vol']:.2f} "
            f"(超限 {max_abs_cv - t['max_abs_corr_vol']:+.4f})"
        )
    if min_cs < t["min_corr_size"] - 1e-12:
        failures.append(
            f"min(corr_size)={min_cs:+.4f} < {t['min_corr_size']:+.2f} "
            f"(差额 {min_cs - t['min_corr_size']:+.4f})"
        )
    if max_to > t["max_to10_5d"] + 1e-12:
        failures.append(
            f"max(to10_5d)={max_to:.4f} > {t['max_to10_5d']:.2f} "
            f"(超限 {max_to - t['max_to10_5d']:+.4f})"
        )
    if oos_viol:
        failures.append(f"因子评估区间违反 OOS 防火墙 (< {OOS_CUTOFF}): {oos_viol}")

    status = GATE_PASS if not failures else GATE_FAIL
    fids = [int(f["factor_id"]) for f in factors]
    actual = f"max|cv|={max_abs_cv:.4f}, min(cs)={min_cs:+.4f}, max(to)={max_to:.4f} (F#{','.join(map(str, fids))})"
    headroom_cv = round(t["max_abs_corr_vol"] - max_abs_cv, 4)
    return _gate_record(
        1,
        "track1_compliance",
        "轨道 1 因子准入合规",
        status,
        threshold=thr,
        actual=actual,
        delta=headroom_cv,
        detail="；".join(failures) if failures else f"全部 {len(factors)} 个槽位因子严格通过 Track 1 准入",
        metrics={
            "factor_ids": fids,
            "max_abs_corr_vol": round(max_abs_cv, 6),
            "min_corr_size": round(min_cs, 6),
            "max_to10_5d": round(max_to, 6),
            "corr_vol_headroom": headroom_cv,
            "factors": factors,
        },
    )


def _evaluate_gate_02_cagr(base: dict[str, Any]) -> dict[str, Any]:
    thr = float(RELEASE_GATE_THRESHOLDS["cagr_min_pct"])
    cagr_pct = float(base["cagr_pct"])
    delta = round(cagr_pct - thr, 2)
    passed = cagr_pct >= thr - 1e-12
    return _gate_record(
        2,
        "cagr",
        "年化收益率 CAGR",
        GATE_PASS if passed else GATE_FAIL,
        threshold=f">= {thr:.1f}%",
        actual=f"{cagr_pct:.2f}%",
        delta=delta,
        detail=(
            f"超额 {delta:+.2f}%"
            if passed
            else f"距 {thr:.1f}% 冻结线差额 {delta:+.2f}%"
        ),
        metrics={"cagr_pct": round(cagr_pct, 4), "delta_pct": delta},
    )


def _evaluate_gate_03_maxdd(base: dict[str, Any]) -> dict[str, Any]:
    thr = float(RELEASE_GATE_THRESHOLDS["mdd_max_pct"])
    mdd_pct = float(base["mdd_pct"])
    margin = round(thr - mdd_pct, 2)
    passed = mdd_pct <= thr + 1e-12
    return _gate_record(
        3,
        "max_dd",
        "最大回撤 MaxDD",
        GATE_PASS if passed else GATE_FAIL,
        threshold=f"<= {thr:.1f}%",
        actual=f"{mdd_pct:.2f}%",
        delta=margin,
        detail=(
            f"距 {thr:.1f}% 红线余量 {margin:+.2f}%"
            if passed
            else f"突破 {thr:.1f}% 红线 {abs(margin):.2f}%"
        ),
        metrics={"mdd_pct": round(mdd_pct, 4), "margin_pct": margin},
    )


def _evaluate_gate_04_sharpe(base: dict[str, Any]) -> dict[str, Any]:
    thr = float(RELEASE_GATE_THRESHOLDS["sharpe_min"])
    sharpe = float(base["sharpe"])
    delta = round(sharpe - thr, 3)
    passed = sharpe >= thr - 1e-12
    return _gate_record(
        4,
        "sharpe",
        "夏普比率 Sharpe",
        GATE_PASS if passed else GATE_FAIL,
        threshold=f">= {thr:.2f}",
        actual=f"{sharpe:.3f}",
        delta=delta,
        detail=(
            f"超额 {delta:+.3f}"
            if passed
            else f"距 {thr:.2f} 冻结线差额 {delta:+.3f}"
        ),
        metrics={"sharpe": round(sharpe, 4), "delta": delta},
    )


def _evaluate_gate_05_calmar(base: dict[str, Any]) -> dict[str, Any]:
    thr = float(RELEASE_GATE_THRESHOLDS["calmar_min"])
    calmar = float(base["calmar"])
    delta = round(calmar - thr, 3)
    passed = calmar >= thr - 1e-12
    return _gate_record(
        5,
        "calmar",
        "卡玛比率 Calmar",
        GATE_PASS if passed else GATE_FAIL,
        threshold=f">= {thr:.2f}",
        actual=f"{calmar:.3f}",
        delta=delta,
        detail=(
            f"超额 {delta:+.3f}"
            if passed
            else f"距 {thr:.2f} 冻结线差额 {delta:+.3f}"
        ),
        metrics={"calmar": round(calmar, 4), "delta": delta},
    )


def _evaluate_gate_06_yearly(base: dict[str, Any]) -> dict[str, Any]:
    req_pos = int(RELEASE_GATE_THRESHOLDS["pos_years_required"])
    req_tot = int(RELEASE_GATE_THRESHOLDS["total_years_required"])
    yearly_raw = base.get("yearly_pct") or {}
    yearly = {int(k): float(v) for k, v in yearly_raw.items()}
    pos_years = int(base.get("pos_years_count", sum(1 for v in yearly.values() if v > 0.0)))
    total_years = int(base.get("total_years_count", len(yearly)))
    ret_2022 = yearly.get(2022)
    min_yr_ret = min(yearly.values()) if yearly else None

    failures: list[str] = []
    if total_years < req_tot or pos_years < req_pos:
        failures.append(f"正收益自然年 {pos_years}/{total_years} < {req_pos}/{req_tot}")
    if ret_2022 is None:
        failures.append("缺少 2022 熊市自然年收益记录")
    elif ret_2022 <= 0.0:
        failures.append(f"2022 熊市年收益 {ret_2022:+.2f}% <= 0%")

    status = GATE_PASS if not failures else GATE_FAIL
    y22_str = f"{ret_2022:+.2f}%" if ret_2022 is not None else "N/A"
    return _gate_record(
        6,
        "positive_calendar_years",
        "6/6 自然年全正（含 2022 熊市）",
        status,
        threshold=f"{req_pos}/{req_tot} 且 2022 > 0%",
        actual=f"{pos_years}/{total_years} (2022: {y22_str})",
        delta=round(ret_2022, 2) if ret_2022 is not None else None,
        detail="；".join(failures) if failures else f"6/6 自然年全正，2022 录得 {y22_str}",
        metrics={
            "pos_years": pos_years,
            "total_years": total_years,
            "ret_2022_pct": round(ret_2022, 2) if ret_2022 is not None else None,
            "min_year_ret_pct": round(min_yr_ret, 2) if min_yr_ret is not None else None,
            "yearly_pct": {str(k): round(v, 2) for k, v in sorted(yearly.items())},
        },
    )


def _evaluate_gate_07_scale(redteam: dict[str, Any] | None) -> dict[str, Any]:
    max_sp = float(RELEASE_GATE_THRESHOLDS["scale_50_200_max_spread_pct"])
    max_drop = float(RELEASE_GATE_THRESHOLDS["scale_100_300_r3a_max_drop_pct"])
    thr = f"50M-200M 极差<={max_sp:.2f}% 且 100M→300M R3a 衰减<={max_drop:.2f}%"
    if not redteam or "gates" not in redteam or "RT-G4" not in redteam["gates"]:
        return _gate_record(
            7,
            "scale_robustness",
            "规模稳健性（50M–200M / 300M R3a）",
            GATE_MISSING,
            threshold=thr,
            actual="MISSING (缺少 50M/200M/300M 红队规模矩阵)",
            detail="未提供完整 8 档规模红队矩阵，无法核验 RT-G4 规模衰减",
        )

    g4 = redteam["gates"]["RT-G4"]
    spread = float(g4["spread_50_200_pct"])
    drop = float(g4["drop_100_to_300_r3a_pct"])
    failures: list[str] = []
    if spread > max_sp + 1e-12:
        failures.append(f"50M-200M CAGR 极差 {spread:.3f}% > {max_sp:.2f}%")
    if drop > max_drop + 1e-12:
        failures.append(f"100M→300M R3a 衰减 {drop:.3f}% > {max_drop:.2f}%")

    status = GATE_PASS if not failures else GATE_FAIL
    worst_margin = round(min(max_sp - spread, max_drop - drop), 3)
    return _gate_record(
        7,
        "scale_robustness",
        "规模稳健性（50M–200M / 300M R3a）",
        status,
        threshold=thr,
        actual=f"极差 {spread:.3f}% / 300M R3a 衰减 {drop:.3f}%",
        delta=worst_margin,
        detail="；".join(failures) if failures else f"50M-200M 与 300M R3a 规模衰减均在安全包络内（最小余量 {worst_margin:+.3f}%）",
        metrics={
            "spread_50_200_pct": round(spread, 4),
            "drop_100_to_300_r3a_pct": round(drop, 4),
            "min_margin_pct": worst_margin,
        },
    )


def _evaluate_gate_08_execution(
    base: dict[str, Any], redteam: dict[str, Any] | None
) -> dict[str, Any]:
    base_rej = int(base.get("rejected", 0))
    base_liq = int(base.get("liquidations", 0))
    rt_rej = (
        int(redteam["gates"]["RT-G1"]["max_rejected"])
        if redteam and "gates" in redteam and "RT-G1" in redteam["gates"]
        else 0
    )
    rt_liq = (
        int(redteam["gates"]["RT-G1"]["max_liquidations"])
        if redteam and "gates" in redteam and "RT-G1" in redteam["gates"]
        else 0
    )
    max_rej = max(base_rej, rt_rej)
    max_liq = max(base_liq, rt_liq)
    passed = max_rej == 0 and max_liq == 0
    failures: list[str] = []
    if max_rej > 0:
        failures.append(f"存在拒单 {max_rej} 笔 > 0")
    if max_liq > 0:
        failures.append(f"存在强平 {max_liq} 次 > 0")
    return _gate_record(
        8,
        "execution_cleanliness",
        "执行洁净度（0 拒单 / 0 强平）",
        GATE_PASS if passed else GATE_FAIL,
        threshold="rejected=0 且 liquidations=0",
        actual=f"rejected={max_rej}, liquidations={max_liq}",
        delta=float(-(max_rej + max_liq)),
        detail="；".join(failures) if failures else "主回测及全部红队档位 0 拒单、0 强平",
        metrics={"max_rejected": max_rej, "max_liquidations": max_liq},
    )


def _evaluate_gate_09_redteam(
    redteam: dict[str, Any] | None,
    *,
    present_cells: list[str] | None = None,
) -> dict[str, Any]:
    thr = "RT-G1..RT-G8 8/8 ALL-GREEN"
    if not redteam or "gates" not in redteam:
        missing = (
            [c for c in EXPECTED_RT_CELL_KEYS if c not in set(present_cells or [])]
            if present_cells is not None
            else list(EXPECTED_RT_CELL_KEYS)
        )
        return _gate_record(
            9,
            "redteam_certification",
            "完整红队认证（RT-G1..RT-G8）",
            GATE_MISSING,
            threshold=thr,
            actual=f"MISSING ({8 - len(missing)}/8 档)",
            detail=f"缺少完整 8 档红队矩阵，待补跑档位：{', '.join(missing)}",
            metrics={"missing_cells": missing},
        )

    gates_map = redteam["gates"]
    expected_keys = [f"RT-G{i}" for i in range(1, 9)]
    missing_gates = [k for k in expected_keys if k not in gates_map]
    if missing_gates:
        return _gate_record(
            9,
            "redteam_certification",
            "完整红队认证（RT-G1..RT-G8）",
            GATE_MISSING,
            threshold=thr,
            actual=f"MISSING ({8 - len(missing_gates)}/8)",
            detail=f"红队门禁不全，缺失：{', '.join(missing_gates)}",
            metrics={"missing_gates": missing_gates},
        )

    failed_rt = [k for k in expected_keys if not bool(gates_map[k].get("pass"))]
    passed_cnt = 8 - len(failed_rt)
    status = GATE_PASS if not failed_rt else GATE_FAIL
    return _gate_record(
        9,
        "redteam_certification",
        "完整红队认证（RT-G1..RT-G8）",
        status,
        threshold=thr,
        actual=f"{passed_cnt}/8",
        delta=float(passed_cnt - 8),
        detail=(
            f"未通过红队项：{', '.join(failed_rt)}"
            if failed_rt
            else "RT-G1..RT-G8 全部 8/8 ALL-GREEN"
        ),
        metrics={
            "passed_count": passed_cnt,
            "failed_rt_gates": failed_rt,
            "gates": {k: bool(gates_map[k].get("pass")) for k in expected_keys},
        },
    )


def _evaluate_gate_10_pr254(
    pr254_evals: dict[int, dict[str, Any]] | None,
) -> dict[str, Any]:
    max_resid_tol = float(RELEASE_GATE_THRESHOLDS["pr254_max_abs_nav_residual_bps"])
    clean_tol = float(RELEASE_GATE_THRESHOLDS["pr254_clean_stock_max_diff_yuan"])
    thr = f"|ΔNAV残差|<={max_resid_tol:.2f} bps, 平仓覆盖=100%, 无除权最大差=0.000000元"

    if not pr254_evals:
        return _gate_record(
            10,
            "pr254_accounting_closure",
            "PR #254 会计闭合",
            GATE_MISSING,
            threshold=thr,
            actual="MISSING (未启用 --check-pr254)",
            detail="未提供 PR #254 逐笔会计对账结果（请传入 --check-pr254）",
        )

    failures: list[str] = []
    max_abs_resid_bps = 0.0
    min_close_cov = 100.0
    max_clean_diff = 0.0
    all_fut_pass = True

    for rid, item in sorted(pr254_evals.items(), key=lambda kv: int(kv[0])):
        # Accept either pre-evaluated dict (from evaluate_pr254_closure_pure) or raw audit
        ev = (
            item
            if "residual_after_delist_unround_bps" in item and "status" in item
            else evaluate_pr254_closure_pure(item)
        )
        resid_bps = abs(float(ev["residual_after_delist_unround_bps"]))
        cov = float(ev["close_coverage_pct"])
        clean_diff = float(ev["clean_closed_stock_max_abs_diff_yuan"])
        fut_ok = bool(ev.get("futures_leg_pass", True))
        nan_cnt = int(ev.get("nan_inf_count", 0))

        max_abs_resid_bps = max(max_abs_resid_bps, resid_bps)
        min_close_cov = min(min_close_cov, cov)
        max_clean_diff = max(max_clean_diff, clean_diff)
        all_fut_pass = all_fut_pass and fut_ok

        if ev.get("status") != PR254_PASS:
            failures.append(f"BT#{rid}: " + "; ".join(ev.get("failures") or ["PR #254 FAIL"]))
        elif clean_diff > clean_tol:
            failures.append(
                f"BT#{rid}: 无除权股票最大差 {clean_diff:.6f} 元 > 0.000000 元"
            )
        elif resid_bps > max_resid_tol + 1e-12:
            failures.append(
                f"BT#{rid}: |ΔNAV残差| {resid_bps:.6f} bps > {max_resid_tol:.2f} bps"
            )
        elif abs(cov - 100.0) > 1e-6 or nan_cnt > 0:
            failures.append(f"BT#{rid}: 平仓覆盖 {cov:.4f}% (NaN={nan_cnt})")

    status = GATE_PASS if not failures else GATE_FAIL
    margin_bps = round(max_resid_tol - max_abs_resid_bps, 6)
    actual = (
        f"max|残差|={max_abs_resid_bps:.6f} bps, 覆盖={min_close_cov:.2f}%, "
        f"无除权差={max_clean_diff:.6f}元 ({len(pr254_evals)} 档)"
    )
    return _gate_record(
        10,
        "pr254_accounting_closure",
        "PR #254 会计闭合",
        status,
        threshold=thr,
        actual=actual,
        delta=margin_bps,
        detail="；".join(failures) if failures else f"全部 {len(pr254_evals)} 档 PR #254 逐笔会计与 IF/IC 核算闭合 PASS",
        metrics={
            "checked_bt_ids": sorted(int(k) for k in pr254_evals),
            "max_abs_residual_bps": round(max_abs_resid_bps, 6),
            "min_close_coverage_pct": round(min_close_cov, 4),
            "max_clean_stock_diff_yuan": round(max_clean_diff, 6),
            "all_futures_leg_pass": all_fut_pass,
        },
    )


def _evaluate_gate_11_flatness(
    base: dict[str, Any],
    flatness_neighbors: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    max_dcal = float(RELEASE_GATE_THRESHOLDS["flatness_max_abs_delta_calmar"])
    req_pos = int(RELEASE_GATE_THRESHOLDS["flatness_pos_years_required"])
    thr = f"邻域全 {req_pos}/{req_pos}、0 IF flips、max|ΔCalmar|<={max_dcal:.2f}"

    if not flatness_neighbors:
        return _gate_record(
            11,
            "flatness_plateau",
            "参数平坦高原认证",
            GATE_MISSING,
            threshold=thr,
            actual="MISSING/NEEDS_FLATNESS (未实测邻域点)",
            detail="尚未针对本档位实跑 (beta_window, shrink_pct) 邻域点，诚实标记 MISSING/NEEDS_FLATNESS",
            metrics={"needs_flatness": True, "neighbor_count": 0},
        )

    center_cal = float(base["calmar"])
    center_flips = int(base.get("if_flips", 0))
    failures: list[str] = []
    if center_flips > 0:
        failures.append(f"中心点 BT#{base.get('bt')} 出现 IF flips={center_flips} > 0")

    neighbor_details: list[dict[str, Any]] = []
    max_abs_delta_cal = 0.0
    max_flips = center_flips

    for nb in flatness_neighbors:
        nb_bt = nb.get("bt")
        nb_cal = float(nb["calmar"])
        nb_dcal = abs(nb_cal - center_cal)
        nb_pos = int(nb.get("pos_years_count", 0))
        nb_tot = int(nb.get("total_years_count", 6))
        nb_flips = int(nb.get("if_flips", 0))
        max_abs_delta_cal = max(max_abs_delta_cal, nb_dcal)
        max_flips = max(max_flips, nb_flips)

        if nb_pos < req_pos or nb_tot < req_pos:
            failures.append(f"邻域 BT#{nb_bt}: 正收益年 {nb_pos}/{nb_tot} < {req_pos}/{req_pos}")
        if nb_flips > 0:
            failures.append(f"邻域 BT#{nb_bt}: IF flips={nb_flips} > 0")
        if nb_dcal > max_dcal + 1e-12:
            failures.append(
                f"邻域 BT#{nb_bt}: |ΔCalmar|={nb_dcal:.3f} > {max_dcal:.2f} "
                f"({nb_cal:.3f} vs {center_cal:.3f})"
            )

        neighbor_details.append(
            {
                "bt": nb_bt,
                "calmar": round(nb_cal, 3),
                "abs_delta_calmar": round(nb_dcal, 3),
                "pos_years": f"{nb_pos}/{nb_tot}",
                "if_flips": nb_flips,
            }
        )

    status = GATE_PASS if not failures else GATE_FAIL
    nb_ids = ",".join(f"BT#{n['bt']}" for n in neighbor_details)
    margin = round(max_dcal - max_abs_delta_cal, 3)
    return _gate_record(
        11,
        "flatness_plateau",
        "参数平坦高原认证",
        status,
        threshold=thr,
        actual=f"{len(neighbor_details)} 邻域 ({nb_ids}): max|ΔCalmar|={max_abs_delta_cal:.3f}, flips={max_flips}",
        delta=margin,
        detail="；".join(failures) if failures else f"宽邻域 ({nb_ids}) 全 6/6、0 IF flips、max|ΔCalmar|={max_abs_delta_cal:.3f} <= {max_dcal:.2f}",
        metrics={
            "needs_flatness": False,
            "neighbor_count": len(neighbor_details),
            "max_abs_delta_calmar": round(max_abs_delta_cal, 4),
            "max_if_flips": max_flips,
            "neighbors": neighbor_details,
        },
    )


def _evaluate_gate_12_blind_state(
    *,
    study24_check: dict[str, Any] | None,
    max_trade_date: str | None,
) -> dict[str, Any]:
    thr = f"Study 24 Seg2 == LOCKED 且 max(trade_date) < {OOS_CUTOFF}"
    if study24_check is None:
        return _gate_record(
            12,
            "blind_state_firewall",
            "盲态防火墙（Seg2 LOCKED & OOS 隔离）",
            GATE_MISSING,
            threshold=thr,
            actual="MISSING (未核验 Study 24 Seg2)",
            detail="未启用 --check-study24，缺少实时 Study 24 Seg2 状态核验",
        )

    failures: list[str] = []
    seg2_locked = bool(study24_check.get("seg2_locked"))
    if study24_check.get("status") != "PASS" or not seg2_locked:
        failures.append(
            f"Study 24 Seg2 未锁定 (seg2_locked={seg2_locked}, "
            f"unlocked_at={study24_check.get('seg2_unlocked_at')!r}, "
            f"current_seq={study24_check.get('current_segment_seq')!r})"
        )

    if not max_trade_date:
        failures.append("缺少回测 max(trade_date) 边界日期")
    elif str(max_trade_date)[:10] >= OOS_CUTOFF:
        failures.append(
            f"OOS 防火墙击穿：max(trade_date)={max_trade_date} >= {OOS_CUTOFF}"
        )

    status = GATE_PASS if not failures else GATE_FAIL
    seg_lbl = "LOCKED" if seg2_locked else "UNLOCKED"
    actual = f"Seg2={seg_lbl}, max_trade_date={max_trade_date or 'N/A'}"
    return _gate_record(
        12,
        "blind_state_firewall",
        "盲态防火墙（Seg2 LOCKED & OOS 隔离）",
        status,
        threshold=thr,
        actual=actual,
        delta=0.0 if status == GATE_PASS else -1.0,
        detail="；".join(failures) if failures else f"Study 24 Seg2=LOCKED 且全部曲线/交易日期 <= {max_trade_date} < {OOS_CUTOFF}",
        metrics={
            "seg2_locked": seg2_locked,
            "seg2_unlocked_at": study24_check.get("seg2_unlocked_at"),
            "current_segment_seq": study24_check.get("current_segment_seq"),
            "max_trade_date": max_trade_date,
        },
    )


def _evaluate_gate_13_hygiene(hygiene_report: dict[str, Any] | None) -> dict[str, Any]:
    thr = "G1–G7 全 PASS 且 0 FAIL / 0 WARNING"
    if hygiene_report is None:
        return _gate_record(
            13,
            "branch_hygiene",
            "分支卫生门禁（G1–G7）",
            GATE_MISSING,
            threshold=thr,
            actual="MISSING (未启用 --check-hygiene)",
            detail="未运行 check_portfolio_branch_hygiene.py（请传入 --check-hygiene）",
        )

    failed_gates = list(hygiene_report.get("failed_gates") or [])
    g4 = (hygiene_report.get("gates") or {}).get("G4") or {}
    fail_cnt = int(g4.get("failure_count", 0)) + len(failed_gates)
    warn_legacy = int(g4.get("legacy_script_warning_count", 0))
    warn_docs = int(g4.get("doc_personal_link_warning_total", 0))
    total_warn = warn_legacy + warn_docs

    failures: list[str] = []
    if hygiene_report.get("overall_status") != "PASS" or failed_gates:
        failures.append(f"卫生门禁存在 FAIL 项：{failed_gates or hygiene_report.get('overall_status')}")
    if total_warn > int(RELEASE_GATE_THRESHOLDS["hygiene_max_warning"]):
        failures.append(
            f"存在非零 WARNING（总数 {total_warn}：legacy_scripts={warn_legacy}, doc_links={warn_docs}）"
        )

    status = GATE_PASS if not failures else GATE_FAIL
    passed_g = 7 - len(failed_gates)
    actual = f"G1–G7 {passed_g}/7 PASS, FAIL={len(failed_gates)}, WARNING={total_warn}"
    return _gate_record(
        13,
        "branch_hygiene",
        "分支卫生门禁（G1–G7）",
        status,
        threshold=thr,
        actual=actual,
        delta=float(-(fail_cnt + total_warn)),
        detail="；".join(failures) if failures else "G1–G7 全部 PASS，0 FAIL / 0 WARNING",
        metrics={
            "overall_status": hygiene_report.get("overall_status"),
            "failed_gates": failed_gates,
            "legacy_script_warning_count": warn_legacy,
            "doc_personal_link_warning_total": warn_docs,
            "total_warning_count": total_warn,
        },
    )


def evaluate_candidate_release_gates(
    *,
    tier_id: str,
    label: str,
    base: dict[str, Any],
    factors: list[dict[str, Any]] | None = None,
    redteam: dict[str, Any] | None = None,
    present_rt_cells: list[str] | None = None,
    pr254_evals: dict[int, dict[str, Any]] | None = None,
    flatness_neighbors: list[dict[str, Any]] | None = None,
    study24_check: dict[str, Any] | None = None,
    max_trade_date: str | None = None,
    hygiene_report: dict[str, Any] | None = None,
    role: str | None = None,
) -> dict[str, Any]:
    """Evaluate all 13 `v2.2` freeze hard gates for a single candidate (pure & deterministic)."""
    gates = [
        _evaluate_gate_01_track1(factors),
        _evaluate_gate_02_cagr(base),
        _evaluate_gate_03_maxdd(base),
        _evaluate_gate_04_sharpe(base),
        _evaluate_gate_05_calmar(base),
        _evaluate_gate_06_yearly(base),
        _evaluate_gate_07_scale(redteam),
        _evaluate_gate_08_execution(base, redteam),
        _evaluate_gate_09_redteam(redteam, present_cells=present_rt_cells),
        _evaluate_gate_10_pr254(pr254_evals),
        _evaluate_gate_11_flatness(base, flatness_neighbors),
        _evaluate_gate_12_blind_state(
            study24_check=study24_check, max_trade_date=max_trade_date
        ),
        _evaluate_gate_13_hygiene(hygiene_report),
    ]

    pass_cnt = sum(1 for g in gates if g["status"] == GATE_PASS)
    fail_gates = [g for g in gates if g["status"] == GATE_FAIL]
    missing_gates = [g for g in gates if g["status"] == GATE_MISSING]
    verdict = VERDICT_GO if (pass_cnt == 13 and not fail_gates and not missing_gates) else VERDICT_NO_GO

    return {
        "tier_id": tier_id,
        "bt": int(base["bt"]),
        "label": label,
        "role": role or label,
        "verdict": verdict,
        "exit_code": EXIT_GO if verdict == VERDICT_GO else EXIT_NO_GO,
        "summary_counts": {
            "total": 13,
            "pass": pass_cnt,
            "fail": len(fail_gates),
            "missing": len(missing_gates),
        },
        "failed_gate_ids": [g["id"] for g in fail_gates],
        "missing_gate_ids": [g["id"] for g in missing_gates],
        "blocking_reasons": [
            f"{g['id']} {g['name']} [{g['status']}]: {g['detail']}"
            for g in gates
            if g["status"] != GATE_PASS
        ],
        "base_metrics": {
            "bt": int(base["bt"]),
            "cagr_pct": round(float(base["cagr_pct"]), 2),
            "mdd_pct": round(float(base["mdd_pct"]), 2),
            "sharpe": round(float(base["sharpe"]), 3),
            "calmar": round(float(base["calmar"]), 3),
            "pos_years": f"{base.get('pos_years_count', 0)}/{base.get('total_years_count', 6)}",
            "ret_2022_pct": (base.get("yearly_pct") or {}).get(2022),
            "rejected": int(base.get("rejected", 0)),
            "liquidations": int(base.get("liquidations", 0)),
        },
        "gates": gates,
    }


def summarize_release_package(
    candidates: list[dict[str, Any]],
    *,
    study_id: int = DEFAULT_STUDY,
    preset: str | None = None,
    hygiene_checked: bool = False,
    pr254_checked: bool = False,
    study24_checked: bool = False,
) -> dict[str, Any]:
    """Assemble final multi-candidate GO / NO-GO approval package payload."""
    go_list = [c for c in candidates if c["verdict"] == VERDICT_GO]
    overall_verdict = VERDICT_GO if go_list else VERDICT_NO_GO
    return {
        "schema_version": "v2.2-release-gate/1.0",
        "study_id": study_id,
        "preset": preset,
        "overall_verdict": overall_verdict,
        "exit_code": EXIT_GO if overall_verdict == VERDICT_GO else EXIT_NO_GO,
        "go_candidates": [c["bt"] for c in go_list],
        "no_go_candidates": [c["bt"] for c in candidates if c["verdict"] != VERDICT_GO],
        "checks_enabled": {
            "pr254": pr254_checked,
            "hygiene": hygiene_checked,
            "study24": study24_checked,
        },
        "candidates": candidates,
    }


# ---------------------------------------------------------------------------
# Live Read-Only Data Collection (0 New Backtests, 0 Remote Compiles)
# ---------------------------------------------------------------------------
def _parse_rt_map(raw: str | None) -> dict[str, int]:
    """Parse `--rt-map` from JSON string, `@file.json`, or `cell=bt,cell2=bt2` pairs."""
    if not raw:
        return {}
    s = raw.strip()
    if s.startswith("@"):
        obj = json.loads(Path(s[1:]).read_text(encoding="utf-8"))
        return {str(k): int(v) for k, v in obj.items()}
    if s.startswith("{"):
        obj = json.loads(s)
        return {str(k): int(v) for k, v in obj.items()}
    out: dict[str, int] = {}
    for pair in s.split(","):
        pair = pair.strip()
        if not pair:
            continue
        if "=" not in pair:
            raise ValueError(f"Invalid --rt-map entry '{pair}'; expected cell=bt_id")
        k, v = pair.split("=", 1)
        out[k.strip()] = int(v.strip())
    return out


def _normalize_candidate_spec(raw: dict[str, Any]) -> dict[str, Any]:
    base_bt = int(raw["base_bt"])
    grid_raw = raw.get("grid") or raw.get("rt_map") or {}
    grid = {str(k): int(v) for k, v in grid_raw.items()}
    pr254_ids = [int(x) for x in (raw.get("pr254_bt_ids") or [])]
    if not pr254_ids:
        if len(grid) == 8:
            pr254_ids = [
                base_bt,
                grid["200m_r1"],
                grid["200m_r3a"],
                grid["worst_200m_25bps_3t_r3a"],
            ]
        else:
            pr254_ids = [base_bt]
    return {
        "tier_id": str(raw.get("tier_id") or f"bt_{base_bt}"),
        "label": str(raw.get("label") or f"BT#{base_bt}"),
        "role": str(raw.get("role") or raw.get("label") or f"BT#{base_bt}"),
        "track": str(raw.get("track") or "track1"),
        "base_bt": base_bt,
        "hedge_ratio_pct": raw.get("hedge_ratio_pct"),
        "split": raw.get("split"),
        "grid": grid,
        "pr254_bt_ids": pr254_ids,
        "factor_ids": [int(x) for x in (raw.get("factor_ids") or [])],
        "flatness_bts": [int(x) for x in (raw.get("flatness_bts") or [])],
    }


def build_champions_candidate_specs() -> list[dict[str, Any]]:
    """Build read-only candidate specs for Study 24 official 3-tier champions."""
    specs: list[dict[str, Any]] = []
    for tier in CANONICAL_CHAMPION_TIERS:
        bt = int(tier["base_bt"])
        extras = CHAMPION_EXTRAS.get(bt, {})
        specs.append(
            _normalize_candidate_spec(
                {
                    **tier,
                    "role": extras.get("role", tier["label"]),
                    "factor_ids": extras.get("factor_ids", []),
                    "flatness_bts": extras.get("flatness_bts", []),
                }
            )
        )
    return specs


def _extract_factor_ids_from_backtest(bt_id: int, study: int) -> list[int]:
    payload = fetch_show(bt_id, study)
    bindings = (payload.get("summary") or {}).get("factor_bindings") or []
    return [int(b["factor_id"]) for b in bindings if b.get("factor_id") is not None]


def _extract_max_trade_date(bt_id: int, study: int) -> str | None:
    payload = fetch_show(bt_id, study)
    ec = payload.get("equity_curve") or []
    if not ec:
        return None
    return max(str(row["trade_date"])[:10] for row in ec if row.get("trade_date"))


def _record_to_base_dict(rec: dict[str, Any]) -> dict[str, Any]:
    yearly = {int(y["year"]): round(float(y["ret"]) * 100.0, 2) for y in rec["yearly"]}
    t = rec.get("telemetry") or {}
    return {
        "bt": int(rec["id"]),
        "cagr_pct": float(rec["cagr"]) * 100.0,
        "mdd_pct": float(rec["max_dd"]) * 100.0,
        "sharpe": float(rec["sharpe"]),
        "calmar": float(rec["calmar"]),
        "pos_years_count": int(rec["pos_years"]),
        "total_years_count": int(rec["total_years"]),
        "yearly_pct": yearly,
        "rejected": int(rec["rejected"]),
        "liquidations": int(rec["liquidations"]),
        "if_flips": int(t.get("if_flips") or 0),
    }


def run_live_release_gate(
    *,
    candidates_spec: list[dict[str, Any]],
    study: int,
    export_base: Path | None = None,
    idx_csv: Path | None = None,
    liq_csv: Path | None = None,
    repo_root: Path,
    base_ref: str = DEFAULT_BASE_REF,
    hygiene_committed_only: bool = False,
    check_pr254: bool = False,
    check_hygiene: bool = False,
    check_study24: bool = False,
    preset: str | None = None,
) -> dict[str, Any]:
    """Run live read-only 13-gate freeze evaluation (0 backtests, 0 remote compiles)."""
    eff_export_base = resolve_export_base(export_base)
    study24_payload: dict[str, Any] | None = None
    study24_check: dict[str, Any] | None = None
    if check_study24:
        study24_payload = fetch_study_json(study)
        study24_check = evaluate_study24_blind_state(study24_payload, expected_study_id=study)

    hygiene_report: dict[str, Any] | None = None
    if check_hygiene:
        hygiene_report = run_hygiene_audit(
            repo_root,
            base_ref=base_ref,
            include_worktree=not hygiene_committed_only,
            check_study24=False,
            study24_payload=study24_payload,
        )

    # Reuse v2_m2_intake_pipeline.run_audit for exact Red-Team & PR #254 audits
    audit_res = run_audit(
        study=study,
        tiers=candidates_spec,
        export_base=eff_export_base,
        idx_csv=idx_csv,
        liq_csv=liq_csv,
        check_pr254=check_pr254,
    )

    combines_map = fetch_combines_by_factor_id(study)
    factor_cache: dict[int, dict[str, Any]] = {}
    flatness_cache: dict[int, dict[str, Any]] = {}
    pr254_all = audit_res.get("pr254_audits") or {}

    evaluated_candidates: list[dict[str, Any]] = []
    for spec, tier_audit in zip(candidates_spec, audit_res["tiers"], strict=True):
        base_bt = int(spec["base_bt"])
        base_rec = extract_run_record(base_bt, study)
        base_dict = _record_to_base_dict(base_rec)

        # Resolve mounted factors (explicit or auto-extracted from backtest bindings)
        fids = list(spec.get("factor_ids") or [])
        if not fids:
            fids = _extract_factor_ids_from_backtest(base_bt, study)
        factors_list: list[dict[str, Any]] = []
        for fid in fids:
            if fid not in factor_cache:
                payload = fetch_factor_json(fid, study)
                factor_cache[fid] = evaluate_factor_preflight(
                    payload,
                    combines_map.get(fid),
                    allow_track2_reference=True,
                    legacy_exempt_ids=set(),
                )
            factors_list.append(factor_cache[fid])

        # Flatness neighbors (honestly empty if none provided)
        flatness_neighbors: list[dict[str, Any]] = []
        for nbt in spec.get("flatness_bts") or []:
            if nbt not in flatness_cache:
                nrec = extract_run_record(nbt, study)
                flatness_cache[nbt] = _record_to_base_dict(nrec)
            flatness_neighbors.append(flatness_cache[nbt])

        # Candidate-scoped PR #254 evaluations
        cand_pr254: dict[int, dict[str, Any]] | None = None
        if check_pr254:
            cand_pr254 = {}
            for pbt in spec.get("pr254_bt_ids") or [base_bt]:
                if pbt in pr254_all:
                    cand_pr254[pbt] = evaluate_pr254_closure_pure(pr254_all[pbt])

        # Max trade_date across base + RT + flatness runs
        checked_bts = [base_bt, *spec["grid"].values(), *(spec.get("flatness_bts") or [])]
        max_dt_list = [
            dt_s
            for dt_s in (_extract_max_trade_date(rid, study) for rid in sorted(set(checked_bts)))
            if dt_s
        ]
        max_trade_date = max(max_dt_list) if max_dt_list else None

        cand_eval = evaluate_candidate_release_gates(
            tier_id=spec["tier_id"],
            label=spec["label"],
            role=spec["role"],
            base=base_dict,
            factors=factors_list,
            redteam=tier_audit.get("redteam"),
            present_rt_cells=list(spec["grid"].keys()),
            pr254_evals=cand_pr254,
            flatness_neighbors=flatness_neighbors,
            study24_check=study24_check,
            max_trade_date=max_trade_date,
            hygiene_report=hygiene_report,
        )
        evaluated_candidates.append(cand_eval)

    return summarize_release_package(
        evaluated_candidates,
        study_id=study,
        preset=preset,
        hygiene_checked=check_hygiene,
        pr254_checked=check_pr254,
        study24_checked=check_study24,
    )


# ---------------------------------------------------------------------------
# Structured Approval Package Markdown Renderer
# ---------------------------------------------------------------------------
def render_release_markdown(pkg: dict[str, Any]) -> str:
    """Render PM/Owner-ready `v2.2` GO / NO-GO freeze & Seg2 unlock approval package."""
    overall = pkg["overall_verdict"]
    chk = pkg["checks_enabled"]
    lines: list[str] = [
        f"# Ridgeford v2.2 冻结合格总门禁与 Seg2 解锁审批包（总判定：**`{overall}`**｜退出码 `{pkg['exit_code']}`）",
        "",
        (
            f"- **课题**：Study `{pkg['study_id']}`｜**预设/模式**：`{pkg.get('preset') or 'custom'}`｜"
            f"**附加核验**：`PR#254={chk['pr254']}`, `Hygiene={chk['hygiene']}`, `Study24={chk['study24']}`"
        ),
        (
            "- **可解锁 `Seg2` 候选 (`GO`)**："
            + (
                ", ".join(f"`BT#{x}`" for x in pkg["go_candidates"])
                if pkg["go_candidates"]
                else "**无（全部候选未齐 13/13，维持 `Seg2 = LOCKED`）**"
            )
        ),
        "",
        "## 一、候选总览矩阵（13 项硬门禁）",
        "",
        "| `BT#` | 定位 / 名称 | CAGR | MaxDD | Sharpe | Calmar | `6/6` | 通过 / 未过 / 缺失 | 裁决 | 核心缺口摘要 |",
        "|---:|---|---:|---:|---:|---:|:---:|:---:|:---:|---|",
    ]

    for c in pkg["candidates"]:
        m = c["base_metrics"]
        sc = c["summary_counts"]
        gap_brief = (
            "13/13 全绿，准予呈报解锁 Seg2"
            if c["verdict"] == VERDICT_GO
            else "；".join(
                f"{g['id']}({g['key']}): {g['actual']}"
                for g in c["gates"]
                if g["status"] != GATE_PASS
            )
        )
        lines.append(
            f"| `{c['bt']}` | {c['role']} | `{m['cagr_pct']:.2f}%` | `{m['mdd_pct']:.2f}%` | "
            f"`{m['sharpe']:.3f}` | `{m['calmar']:.3f}` | `{m['pos_years']}` | "
            f"`{sc['pass']} / {sc['fail']} / {sc['missing']}` | **`{c['verdict']}`** | {gap_brief} |"
        )

    for c in pkg["candidates"]:
        sc = c["summary_counts"]
        lines.extend(
            [
                "",
                f"## 二、逐项 13 门禁计分单｜`BT#{c['bt']}` — {c['label']}（**`{c['verdict']}`**, `{sc['pass']}/13 PASS`）",
                "",
                "| 编号 | 门禁项 | 冻结硬门槛 | 实测值 | 差额 / 余量 | 状态 | 说明 |",
                "|---|---|---|---|---:|:---:|---|",
            ]
        )
        for g in c["gates"]:
            d_str = f"`{g['delta']:+.3f}`" if isinstance(g["delta"], (int, float)) else "—"
            lines.append(
                f"| `{g['id']}` | {g['name']} | `{g['threshold']}` | {g['actual']} | "
                f"{d_str} | **`{g['status']}`** | {g['detail']} |"
            )

        if c["blocking_reasons"]:
            lines.extend(["", "### 未通过 / 待补齐项明细", ""])
            for r in c["blocking_reasons"]:
                lines.append(f"- {r}")

    if overall == VERDICT_GO:
        go_bts = ", ".join(f"`BT#{x}`" for x in pkg["go_candidates"])
        lines.extend(
            [
                "",
                "## 三、PM 林溪 / 主人 `Needs you` 解锁 `Seg2` 审批摘要",
                "",
                f"- **建议冻结候选**：{go_bts}（已严格通过全部 **13/13** 项 `v2.2` 冻结硬门禁）。",
                "- **审批动作**：请 PM 林溪与主人确认后，执行 `Study 24 Segment 2` 单向解锁与样本外一次性验收。",
            ]
        )
    else:
        lines.extend(
            [
                "",
                "## 三、审批阻断结论（`NO-GO`）",
                "",
                "- 当前无候选满足 13/13 全部硬门禁，**严禁解锁 `Study 24 Seg2`**；请补齐上述精确缺口或完成邻域平坦高原认证后重跑本门禁脚本。",
            ]
        )

    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# CLI Argument Parsing & Entrypoint
# ---------------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "One-Click Ridgeford v2.2 13-Gate Freeze Evaluator & Seg2 Unlock Approval "
            "Package CLI (zero new backtests)."
        )
    )
    parser.add_argument(
        "--preset",
        choices=["champions"],
        default=None,
        help="Built-in read-only preset (`champions`: BT#2255 / BT#2332 / BT#2331).",
    )
    parser.add_argument(
        "--candidate-json",
        type=Path,
        default=None,
        help="Path to JSON file defining one or more candidate specs.",
    )
    parser.add_argument("--bt-id", type=int, default=None, help="Base backtest ID for single candidate.")
    parser.add_argument("--label", type=str, default=None, help="Display label for --bt-id candidate.")
    parser.add_argument(
        "--rt-map",
        type=str,
        default=None,
        help="Red-Team 8-cell mapping as JSON, @path.json, or comma-separated cell=bt_id pairs.",
    )
    parser.add_argument(
        "--flatness-bts",
        type=int,
        nargs="*",
        default=None,
        help="Optional neighbor backtest IDs for Gate 11 flatness plateau verification.",
    )
    parser.add_argument(
        "--factor-ids",
        type=int,
        nargs="*",
        default=None,
        help="Optional mounted slot factor IDs (auto-detected from backtest bindings if omitted).",
    )
    parser.add_argument("--study", type=int, default=DEFAULT_STUDY)
    parser.add_argument("--check-pr254", action="store_true", help="Enable Gate 10 PR #254 closure check.")
    parser.add_argument("--check-hygiene", action="store_true", help="Enable Gate 13 G1-G7 hygiene check.")
    parser.add_argument("--check-study24", action="store_true", help="Enable Gate 12 live Study 24 Seg2 lock check.")
    parser.add_argument(
        "--hygiene-committed-only",
        action="store_true",
        help="Run Gate 13 hygiene check on committed diff (`base...HEAD`) only.",
    )
    parser.add_argument("--base", default=DEFAULT_BASE_REF, help="Git base ref for Gate 13 hygiene check.")
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root directory.",
    )
    parser.add_argument(
        "--export-base",
        type=Path,
        default=None,
        help="Out-of-repo export cache dir (default: RIDGEFORD_EXPORT_BASE or <tempdir>/ridgeford_v2_cache/exports).",
    )
    parser.add_argument(
        "--idx-csv",
        type=Path,
        default=None,
        help="Index bars CSV (<= 2024-12-31; default: RIDGEFORD_IDX_CSV, out-of-repo cache, repo scratch read-only, or auto-bootstrap).",
    )
    parser.add_argument(
        "--liq-csv",
        type=Path,
        default=None,
        help="Micro-cap liquidity CSV (<= 2024-12-31; default: RIDGEFORD_LIQ_CSV, out-of-repo cache, repo scratch read-only, or auto-bootstrap).",
    )
    parser.add_argument("--json", action="store_true", dest="emit_json", help="Print JSON to stdout.")
    parser.add_argument("--markdown", action="store_true", dest="emit_markdown", help="Print Markdown to stdout.")
    parser.add_argument("--out-json", type=Path, default=None, help="Optional path to write JSON output.")
    parser.add_argument("--out-md", type=Path, default=None, help="Optional path to write Markdown output.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    specs: list[dict[str, Any]] = []
    preset_used = args.preset
    if args.candidate_json is not None:
        raw = json.loads(args.candidate_json.read_text(encoding="utf-8"))
        items = raw if isinstance(raw, list) else raw.get("candidates") or [raw]
        specs = [_normalize_candidate_spec(x) for x in items]
    elif args.bt_id is not None:
        specs = [
            _normalize_candidate_spec(
                {
                    "tier_id": f"bt_{args.bt_id}",
                    "label": args.label or f"BT#{args.bt_id}",
                    "base_bt": args.bt_id,
                    "grid": _parse_rt_map(args.rt_map),
                    "flatness_bts": list(args.flatness_bts or []),
                    "factor_ids": list(args.factor_ids or []),
                }
            )
        ]
    else:
        preset_used = args.preset or "champions"
        specs = build_champions_candidate_specs()

    pkg = run_live_release_gate(
        candidates_spec=specs,
        study=args.study,
        export_base=args.export_base,
        idx_csv=args.idx_csv,
        liq_csv=args.liq_csv,
        repo_root=args.repo.resolve(),
        base_ref=args.base,
        hygiene_committed_only=args.hygiene_committed_only,
        check_pr254=args.check_pr254,
        check_hygiene=args.check_hygiene,
        check_study24=args.check_study24,
        preset=preset_used,
    )
    md_text = render_release_markdown(pkg)

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(pkg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(md_text, encoding="utf-8")

    if args.emit_json:
        print(json.dumps(pkg, ensure_ascii=False, indent=2))
    elif args.emit_markdown or (args.out_json is None and args.out_md is None):
        print(md_text, end="")

    return int(pkg["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
