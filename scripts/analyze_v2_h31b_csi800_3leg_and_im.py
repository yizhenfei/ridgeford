"""End-to-end runner and reproducible analyzer for Study 24 H31b.

Tests Arena 5 pure CSI800 (`000906.SH`) zero-overlap 3-leg (`F#72089/72079/72090`),
unified dynamic pool (`F#72091`, Hypothesis `A5-H2`), and cross-pool hybrids
(`H3_flow`, `H3_all`, `H3_fund`) plus `CUR_k80` (`F#68490/66308` with `top_k=80`)
across three portfolio/hedging regimes:
  - `CM2`: `IF+IC` constituent-matched (`ridgeford_abs_v2_pre`, `build_id=58`)
  - `CM3`: `IF+IC+IM` 3-index constituent-matched (`ridgeford_abs_v2_4fut`, `build_id=59`)
  - `MV` : `SHRUNK_MINVAR` (`ridgeford_abs_v2_pre`, `build_id=58`)

Strict guardrails:
  - Study 24 OOS firewall: `current_segment_seq == 1`, `Seg2 == LOCKED`, backtests
    strictly `2019-01-02..2024-12-31`, local PIT `index_weight` strictly `2018..2024`.
  - Exact 4-product futures multipliers (`IH/IF = 300`, `IC/IM = 200`) across all ledgers,
    924 margin audits, 3/5-bucket attributions, and PR #254 trade-level closures.
  - Zero edits to `.qsuite.toml`, `strategies/`, `scripts/v2_release_gate.py`, or `main`.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_h31b_csi800_3leg_and_im.py --study 24 --submit-primary

    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_h31b_csi800_3leg_and_im.py --study 24 --submit-mv-h50

    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_h31b_csi800_3leg_and_im.py --study 24 --analyze \\
        --out-json docs/experiments/v2-h31b-csi800-3leg-and-im-results.json
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_h32_4fut_im_ih_hedge import (
    BUCKET_LABELS_5,
    BUCKET_TO_PROD,
    BUCKETS_5,
    BUILD_ID_4FUT,
    IM_ERA_START_DATE,
    IN_SAMPLE_START_DATE,
    MICROCAP_2M_END,
    MICROCAP_2M_START,
    MICROCAP_PEAK_END,
    PROD_TO_INDEX,
    REDTEAM_CELL_ORDER,
    RISK_FREE_RATE,
    SPLIT_CASH_BANDS,
    STRATEGY_4FUT,
    TRADING_DAYS_PER_YEAR,
    audit_4fut_pr254_closure,
    compute_4fut_924_squeeze_diagnostics,
    compute_window_metrics_from_curve,
    compute_window_ret_mdd,
    load_or_build_pit_5bucket_constituents,
    load_or_fetch_4_index_bars,
    load_registry,
    parse_4fut_logs,
    reconstruct_4fut_daily_ledger,
    submit_jobs_parallel,
    summarize_4fut_drag_window,
)
from analyze_v2_m15_hotswap import compute_exact_pnl_identity
from analyze_v2_stage1bc import extract_run_record, fetch_logs, fetch_show
from v2_m2_intake_pipeline import (
    FROZEN_BUILD_ID,
    FROZEN_STRATEGY,
    assert_pnl_identity_closed,
    fetch_study_json,
    validate_study_guard_payload,
)
from v2_redteam_stress_suite import (
    DEFAULT_EXPORT_BASE,
    IN_SAMPLE_MAX_DATE,
    REDTEAM_GATES,
    assert_oos_clean,
    compute_microcap_window_diagnostics,
    default_cache_root,
    ensure_export,
    ensure_microcap_liq_csv,
    load_export_bundle,
)

# ---------------------------------------------------------------------------
# Constants, Signals, Baselines & 24-Run Matrix
# ---------------------------------------------------------------------------
DEFAULT_STUDY = 24
DEFAULT_MAX_WORKERS = 6
REGISTRY_FILENAME = "h31b_run_registry.json"

BUCKETS_3: tuple[str, ...] = ("300", "500", "csi800_core", "non_800")
BUCKET_LABELS_3: dict[str, str] = {
    "300": "沪深300",
    "500": "中证500",
    "csi800_core": "300+500核心",
    "non_800": "非成分股(1000+小票)",
}

SIGNAL_SPECS: dict[str, dict[str, Any]] = {
    "P3_std": {
        "signal": "P3_std",
        "alpha": 72089,
        "alpha_b": 72079,
        "alpha_c": 72090,
        "wb": 51,
        "wc": 15,
        "weights_label": "34/51/15",
        "desc": "纯中证800三腿(fund/id/flow)",
    },
    "P3_eq": {
        "signal": "P3_eq",
        "alpha": 72089,
        "alpha_b": 72079,
        "alpha_c": 72090,
        "wb": 33,
        "wc": 33,
        "weights_label": "34/33/33",
        "desc": "纯中证800等权最大分散三腿",
    },
    "P2_fund_id": {
        "signal": "P2_fund_id",
        "alpha": 72089,
        "alpha_b": 72079,
        "alpha_c": None,
        "wb": 50,
        "wc": 0,
        "weights_label": "50/50/0",
        "desc": "备查纯中证800双腿(fund/id)",
    },
    "P1_all": {
        "signal": "P1_all",
        "alpha": 72091,
        "alpha_b": None,
        "alpha_c": None,
        "wb": 0,
        "wc": 0,
        "weights_label": "100/0/0",
        "desc": "统一动态池Parent All(A5-H2)",
    },
    "H3_flow": {
        "signal": "H3_flow",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": 72090,
        "wb": 51,
        "wc": 15,
        "weights_label": "34/51/15",
        "desc": "跨池混编(现役双腿+800flow)",
    },
    "H3_all": {
        "signal": "H3_all",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": 72091,
        "wb": 45,
        "wc": 25,
        "weights_label": "30/45/25",
        "desc": "跨池混编(现役双腿+800all)",
    },
    "H3_fund": {
        "signal": "H3_fund",
        "alpha": 72089,
        "alpha_b": 66308,
        "alpha_c": 70808,
        "wb": 51,
        "wc": 15,
        "weights_label": "34/51/15",
        "desc": "跨池混编(800fund+66308+70808)",
    },
    "CUR_k80": {
        "signal": "CUR_k80",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": None,
        "wb": 60,
        "wc": 0,
        "weights_label": "40/60/0",
        "desc": "现役主力双腿",
    },
}


def _sig_str(sig: dict[str, Any]) -> str:
    parts = [str(sig["alpha"])]
    if sig.get("alpha_b") is not None:
        parts.append(str(sig["alpha_b"]))
    if sig.get("alpha_c") is not None:
        parts.append(str(sig["alpha_c"]))
    return "/".join(parts)


def _make_spec(
    *,
    key: str,
    block: str,
    regime_family: str,
    signal: str,
    hedge_mode: str,
    u_sat: int,
    h: int,
    top_k: int,
    hold_buffer_k: int,
    split: str,
    enable_ih: int = 0,
    enable_im: int = 0,
    pre_im_cap_mode: int = 0,
    label: str | None = None,
    bt: int | None = None,
    is_baseline: bool = False,
) -> dict[str, Any]:
    sig = SIGNAL_SPECS[signal]
    strategy = STRATEGY_4FUT if regime_family == "CM3" else FROZEN_STRATEGY
    build_id = BUILD_ID_4FUT if regime_family == "CM3" else FROZEN_BUILD_ID
    out: dict[str, Any] = {
        "key": key,
        "block": block,
        "regime_family": regime_family,
        "strategy": strategy,
        "build_id": build_id,
        "signal": signal,
        "signals": _sig_str(sig),
        "weights_label": sig["weights_label"],
        "alpha": sig["alpha"],
        "alpha_b": sig["alpha_b"],
        "alpha_c": sig["alpha_c"],
        "wb": sig["wb"],
        "wc": sig["wc"],
        "hedge_mode": hedge_mode,
        "u_sat": u_sat,
        "h": h,
        "top_k": top_k,
        "hold_buffer_k": hold_buffer_k,
        "split": split,
        "enable_ih": enable_ih,
        "enable_im": enable_im,
        "pre_im_cap_mode": pre_im_cap_mode,
        "is_baseline": is_baseline,
        "label": label or f"{block} {signal}",
    }
    if bt is not None:
        out["bt"] = bt
    return out


BASELINE_SPECS: list[dict[str, Any]] = [
    _make_spec(
        key="baseline__bt2332",
        bt=2332,
        block="BASE_MV",
        regime_family="MV",
        signal="CUR_k80",
        hedge_mode="SHRUNK_MINVAR",
        u_sat=-1,
        h=50,
        top_k=120,
        hold_buffer_k=350,
        split="85/15",
        is_baseline=True,
        label="基线 BT#2332 (MV h50 k120 85/15)",
    ),
    _make_spec(
        key="baseline__bt2331",
        bt=2331,
        block="BASE_MV",
        regime_family="MV",
        signal="CUR_k80",
        hedge_mode="SHRUNK_MINVAR",
        u_sat=-1,
        h=40,
        top_k=120,
        hold_buffer_k=350,
        split="85/15",
        is_baseline=True,
        label="基线 BT#2331 (MV h40 k120 85/15)",
    ),
    _make_spec(
        key="baseline__bt2405",
        bt=2405,
        block="BASE_MV",
        regime_family="MV",
        signal="CUR_k80",
        hedge_mode="SHRUNK_MINVAR",
        u_sat=-1,
        h=40,
        top_k=80,
        hold_buffer_k=250,
        split="85/15",
        is_baseline=True,
        label="基线 BT#2405 (MV h40 k80 85/15)",
    ),
    _make_spec(
        key="baseline__bt2365",
        bt=2365,
        block="BASE_CM2",
        regime_family="CM2",
        signal="CUR_k80",
        hedge_mode="CONSTITUENT_MATCHED",
        u_sat=35,
        h=80,
        top_k=120,
        hold_buffer_k=350,
        split="85/15",
        is_baseline=True,
        label="基线 BT#2365 (CM2 U35 h80 k120 85/15)",
    ),
    _make_spec(
        key="baseline__bt2406",
        bt=2406,
        block="BASE_CM2",
        regime_family="CM2",
        signal="CUR_k80",
        hedge_mode="CONSTITUENT_MATCHED",
        u_sat=0,
        h=80,
        top_k=80,
        hold_buffer_k=250,
        split="85/15",
        is_baseline=True,
        label="基线 BT#2406 (CM2 U0 h80 k80 85/15)",
    ),
    _make_spec(
        key="baseline__bt2421",
        bt=2421,
        block="BASE_CM3",
        regime_family="CM3",
        signal="CUR_k80",
        hedge_mode="CONSTITUENT_MATCHED",
        u_sat=35,
        h=70,
        top_k=120,
        hold_buffer_k=350,
        split="85/15",
        enable_ih=0,
        enable_im=1,
        pre_im_cap_mode=0,
        is_baseline=True,
        label="基线 BT#2421 (CM3 U35 h70 k120 85/15)",
    ),
    _make_spec(
        key="baseline__bt2420",
        bt=2420,
        block="BASE_CM3",
        regime_family="CM3",
        signal="CUR_k80",
        hedge_mode="CONSTITUENT_MATCHED",
        u_sat=35,
        h=80,
        top_k=120,
        hold_buffer_k=350,
        split="80/20",
        enable_ih=0,
        enable_im=1,
        pre_im_cap_mode=0,
        is_baseline=True,
        label="基线 BT#2420 (CM3 U35 h80 k120 80/20)",
    ),
]

PRIMARY_SPECS: list[dict[str, Any]] = [
    # 1. CM2 (IF+IC, build_id=58): U35 h80 k80 (6)
    *[
        _make_spec(
            key=f"cm2_u35_k80__{sig.lower()}",
            block="CM2_U35_K80",
            regime_family="CM2",
            signal=sig,
            hedge_mode="CONSTITUENT_MATCHED",
            u_sat=35,
            h=80,
            top_k=80,
            hold_buffer_k=250,
            split="85/15",
            label=f"CM2 U35 h80 k80 {sig}",
        )
        for sig in ("P3_std", "P3_eq", "P1_all", "H3_flow", "H3_all", "H3_fund")
    ],
    # CM2: U35 h80 k120 (2)
    *[
        _make_spec(
            key=f"cm2_u35_k120__{sig.lower()}",
            block="CM2_U35_K120",
            regime_family="CM2",
            signal=sig,
            hedge_mode="CONSTITUENT_MATCHED",
            u_sat=35,
            h=80,
            top_k=120,
            hold_buffer_k=350,
            split="85/15",
            label=f"CM2 U35 h80 k120 {sig}",
        )
        for sig in ("P3_eq", "P1_all")
    ],
    # CM2: pure 300+500 U0 h80 k80 80/20 (2)
    *[
        _make_spec(
            key=f"cm2_u0_k80__{sig.lower()}",
            block="CM2_U0_K80",
            regime_family="CM2",
            signal=sig,
            hedge_mode="CONSTITUENT_MATCHED",
            u_sat=0,
            h=80,
            top_k=80,
            hold_buffer_k=250,
            split="80/20",
            label=f"CM2 U0 h80 k80 80/20 {sig}",
        )
        for sig in ("P3_eq", "P1_all")
    ],
    # 2. CM3 (IF+IC+IM, build_id=59, enable_ih=0, enable_im=1, pre_im_cap_mode=0):
    # U35 h70 k80 85/15 (5)
    *[
        _make_spec(
            key=f"cm3_u35_h70_k80__{sig.lower()}",
            block="CM3_U35_H70_K80",
            regime_family="CM3",
            signal=sig,
            hedge_mode="CONSTITUENT_MATCHED",
            u_sat=35,
            h=70,
            top_k=80,
            hold_buffer_k=250,
            split="85/15",
            enable_ih=0,
            enable_im=1,
            pre_im_cap_mode=0,
            label=f"CM3 U35 h70 k80 85/15 {sig}",
        )
        for sig in ("CUR_k80", "P3_eq", "P1_all", "H3_flow", "H3_all")
    ],
    # U35 h80 k80 80/20 (3)
    *[
        _make_spec(
            key=f"cm3_u35_h80_k80__{sig.lower()}",
            block="CM3_U35_H80_K80",
            regime_family="CM3",
            signal=sig,
            hedge_mode="CONSTITUENT_MATCHED",
            u_sat=35,
            h=80,
            top_k=80,
            hold_buffer_k=250,
            split="80/20",
            enable_ih=0,
            enable_im=1,
            pre_im_cap_mode=0,
            label=f"CM3 U35 h80 k80 80/20 {sig}",
        )
        for sig in ("CUR_k80", "P3_eq", "P1_all")
    ],
    # 3. MV (SHRUNK_MINVAR, build_id=58): h=40 k80 85/15 (4)
    *[
        _make_spec(
            key=f"mv_h40_k80__{sig.lower()}",
            block="MV_H40_K80",
            regime_family="MV",
            signal=sig,
            hedge_mode="SHRUNK_MINVAR",
            u_sat=-1,
            h=40,
            top_k=80,
            hold_buffer_k=250,
            split="85/15",
            label=f"MV h40 k80 85/15 {sig}",
        )
        for sig in ("P3_eq", "P1_all", "H3_flow", "H3_all")
    ],
]

MV_H50_CANDIDATE_SPECS: dict[str, dict[str, Any]] = {
    sig: _make_spec(
        key=f"mv_h50_k80__{sig.lower()}",
        block="MV_H50_K80",
        regime_family="MV",
        signal=sig,
        hedge_mode="SHRUNK_MINVAR",
        u_sat=-1,
        h=50,
        top_k=80,
        hold_buffer_k=250,
        split="85/15",
        label=f"MV h50 k80 85/15 {sig}",
    )
    for sig in ("P3_eq", "P1_all", "H3_flow", "H3_all")
}

ALL_H31B_SPECS: dict[str, dict[str, Any]] = {
    s["key"]: s for s in [*PRIMARY_SPECS, *MV_H50_CANDIDATE_SPECS.values()]
}

# Backfilled after execution so `--analyze` reproduces offline with zero reruns.
FROZEN_MV_H50_SIGNALS: tuple[str, ...] = ("H3_flow", "P3_eq")
FROZEN_BT_IDS: dict[str, int] = {
    "cm2_u35_k80__h3_fund": 2429,
    "cm2_u35_k80__p1_all": 2430,
    "cm2_u35_k80__h3_flow": 2431,
    "cm2_u35_k80__p3_std": 2432,
    "cm2_u35_k80__h3_all": 2433,
    "cm2_u35_k80__p3_eq": 2434,
    "cm2_u35_k120__p3_eq": 2435,
    "cm2_u35_k120__p1_all": 2436,
    "cm2_u0_k80__p1_all": 2437,
    "cm2_u0_k80__p3_eq": 2438,
    "cm3_u35_h70_k80__cur_k80": 2439,
    "cm3_u35_h70_k80__p3_eq": 2440,
    "cm3_u35_h70_k80__p1_all": 2441,
    "cm3_u35_h70_k80__h3_flow": 2442,
    "cm3_u35_h70_k80__h3_all": 2443,
    "cm3_u35_h80_k80__cur_k80": 2444,
    "cm3_u35_h80_k80__p3_eq": 2445,
    "cm3_u35_h80_k80__p1_all": 2446,
    "mv_h40_k80__p1_all": 2447,
    "mv_h40_k80__p3_eq": 2448,
    "mv_h40_k80__h3_flow": 2449,
    "mv_h40_k80__h3_all": 2450,
    "mv_h50_k80__p3_eq": 2451,
    "mv_h50_k80__h3_flow": 2452,
}
FROZEN_PR254_AUDIT_BTS: tuple[int, ...] = (
    2430,
    2433,
    2434,
    2439,
    2440,
    2441,
    2443,
    2444,
    2447,
    2448,
    2450,
    2451,
)
FROZEN_REDTEAM_GRIDS: dict[str, dict[str, int]] = {
    "mv_h50_k80__p3_eq": {
        "50m_r1": 2453,
        "100m_r1": 2451,
        "200m_r1": 2455,
        "200m_r3a": 2458,
        "300m_r3a": 2457,
        "100m_25bps_r1": 2454,
        "100m_3t_r1": 2456,
        "worst_200m_25bps_3t_r3a": 2459,
    },
    "cm3_u35_h70_k80__cur_k80": {
        "50m_r1": 2460,
        "100m_r1": 2439,
        "200m_r1": 2461,
        "200m_r3a": 2464,
        "300m_r3a": 2462,
        "100m_25bps_r1": 2463,
        "100m_3t_r1": 2465,
        "worst_200m_25bps_3t_r3a": 2466,
    },
}


# ---------------------------------------------------------------------------
# Pure Helpers: CLI Builder, Selection, Red-Team Trigger & RT-G5
# ---------------------------------------------------------------------------
def build_h31b_backtest_command(
    *,
    study: int,
    spec: dict[str, Any],
    run_name: str | None = None,
    capital_m: int = 100,
    slippage_bps: int = 15,
    future_slippage_ticks: int = 1,
    roll_policy: str = "FIXED_D_MINUS",
    roll_lead_days: int = 5,
    roll_split_days: int = 3,
    tags: list[str] | None = None,
    wait_timeout_secs: int = 1800,
) -> list[str]:
    """Construct exact `qsuite backtest run` command for CM2/MV (id=58) or CM3 (id=59)."""
    if spec["split"] not in SPLIT_CASH_BANDS:
        raise ValueError(f"Unsupported split: {spec['split']}")
    stk_ratio, fmin_bps, ftgt_bps, fmax_bps = SPLIT_CASH_BANDS[spec["split"]]
    total_cash = capital_m * 1_000_000
    stock_cash = round(total_cash * stk_ratio)
    fut_cash = total_cash - stock_cash

    cmd: list[str] = [
        "qsuite",
        "backtest",
        "run",
        "--study",
        str(study),
        "--strategy",
        str(spec["strategy"]),
        "--build-id",
        str(spec["build_id"]),
        "--name",
        run_name or f"h31b_{spec['key']}",
        "--factor",
        f"alpha={spec['alpha']}",
    ]
    if spec.get("alpha_b") is not None:
        cmd.extend(["--factor", f"alpha_b={spec['alpha_b']}"])
    if spec.get("alpha_c") is not None:
        cmd.extend(["--factor", f"alpha_c={spec['alpha_c']}"])

    cmd.extend(
        [
            "--start",
            IN_SAMPLE_START_DATE,
            "--end",
            IN_SAMPLE_MAX_DATE,
            "--cash",
            str(total_cash),
            "--subportfolio",
            f"stock:{stock_cash}",
            "--subportfolio",
            f"index_futures:{fut_cash}",
            "--slippage-bps",
            str(slippage_bps),
            "--future-slippage-ticks",
            str(future_slippage_ticks),
            "--risk-free-rate",
            f"{RISK_FREE_RATE:.2f}",
            "--holdings-attribution",
            "--wait",
            "--wait-timeout-secs",
            str(wait_timeout_secs),
            "--json",
        ]
    )
    for tag in tags or ["v2_h31b", spec["block"].lower(), spec["signal"].lower()]:
        cmd.extend(["--tag", tag])

    params: dict[str, str] = {
        "alpha_b_weight_pct": str(spec["wb"]),
        "alpha_c_weight_pct": str(spec["wc"]),
        "beta_prior_shrink_pct": "25",
        "beta_window_days": "120",
        "cap_balance_mode": "NONE",
        "dd_guard_enabled": "false",
        "fut_max_share_bps": str(fmax_bps),
        "fut_min_share_bps": str(fmin_bps),
        "fut_target_share_bps": str(ftgt_bps),
        "hedge_mode": str(spec["hedge_mode"]),
        "hedge_ratio_pct": str(spec["h"]),
        "hold_buffer_k": str(spec["hold_buffer_k"]),
        "max_sector_pct": "20",
        "max_single_weight_bps": "300",
        "min_avg_amount_wan": "3000",
        "min_circ_cap_yi": "20",
        "rebalance_days": "5",
        "risk_tier": "CUSTOM",
        "roll_lead_days": str(roll_lead_days),
        "roll_policy": str(roll_policy),
        "roll_split_days": str(roll_split_days),
        "satellite_max_pct": str(spec["u_sat"]),
        "top_k": str(spec["top_k"]),
        "vol_ortho_lambda_pct": "0",
        "vol_ortho_window": "20",
        "weight_mode": "EQUAL",
    }
    if spec["regime_family"] == "CM3":
        params["enable_ih"] = str(spec["enable_ih"])
        params["enable_im"] = str(spec["enable_im"])
        params["pre_im_cap_mode"] = str(spec["pre_im_cap_mode"])

    for k, v in sorted(params.items()):
        cmd.extend(["--param", f"{k}={v}"])
    return cmd


def select_top2_mv_h40_signals(mv_h40_rows: list[dict[str, Any]]) -> list[str]:
    """Pick top 2 signals from MV h=40: best Sharpe and best CAGR (tie-break by rank)."""
    if len(mv_h40_rows) < 2:
        raise ValueError(f"Need at least 2 MV h=40 rows to select top 2, got {len(mv_h40_rows)}")

    def key_sharpe(r: dict[str, Any]) -> tuple[int, float, float, float]:
        return (
            1 if r["pos_years"] == "6/6" else 0,
            float(r["sharpe"]),
            float(r["cagr_pct"]),
            float(r["calmar"]),
        )

    def key_cagr(r: dict[str, Any]) -> tuple[int, float, float, float]:
        return (
            1 if r["pos_years"] == "6/6" else 0,
            float(r["cagr_pct"]),
            float(r["sharpe"]),
            float(r["calmar"]),
        )

    ranked_sharpe = sorted(mv_h40_rows, key=key_sharpe, reverse=True)
    best_sharpe = str(ranked_sharpe[0]["signal"])
    best_cagr = str(max(mv_h40_rows, key=key_cagr)["signal"])
    if best_cagr != best_sharpe:
        return [best_sharpe, best_cagr]
    return [best_sharpe, str(ranked_sharpe[1]["signal"])]


def evaluate_h31b_redteam_trigger(row: dict[str, Any]) -> dict[str, Any]:
    """Evaluate H31b conditional Red-Team trigger rules."""
    if row.get("is_baseline"):
        return {
            "breakthrough_15_12": False,
            "cm2_record": False,
            "cm3_record": False,
            "sharpe_record": False,
            "triggered": False,
            "reasons": [],
        }
    fm = row["full"]
    cagr = float(fm["cagr_pct"])
    mdd = float(fm["mdd_pct"])
    sharpe = float(fm["sharpe"])
    pos_ok = fm["pos_years"] == "6/6"
    fam = str(row["regime_family"])

    b_15_12 = cagr >= 15.0 and mdd <= 12.0 and pos_ok
    cm2_rec = fam == "CM2" and cagr > 12.5
    cm3_rec = fam == "CM3" and cagr > 13.3
    shp_rec = sharpe > 1.14
    reasons: list[str] = []
    if b_15_12:
        reasons.append("breakthrough_15_12 (CAGR>=15.0, MDD<=12.0, 6/6)")
    if cm2_rec:
        reasons.append("cm2_record (CM2 CAGR>12.5)")
    if cm3_rec:
        reasons.append("cm3_record (CM3 CAGR>13.3)")
    if shp_rec:
        reasons.append("sharpe_record (Sharpe>1.14)")
    return {
        "breakthrough_15_12": b_15_12,
        "cm2_record": cm2_rec,
        "cm3_record": cm3_rec,
        "sharpe_record": shp_rec,
        "triggered": bool(reasons),
        "reasons": reasons,
    }


def extract_roll_metrics_for_rt_g5(parsed_4fut: dict[str, Any] | None) -> dict[str, Any]:
    """Extract max IC/IM roll vol share, D-0 share (pct), and non_dom_fallbacks.

    Handles both `ridgeford_abs_v2_4fut` (`rolls_4fut`) and `ridgeford_abs_v2_pre`
    (`legacy.ic_vol_share_pct` / `ic_d0` / `ic_rolls`) without dropping legacy telemetry.
    """
    p = parsed_4fut or {}
    r4 = p.get("rolls_4fut") or {}
    leg = p.get("legacy") or {}
    max_vs = 0.0
    max_d0_pct = 0.0
    vs_by_prod: dict[str, float] = {}

    if r4:
        for prod in ("IC", "IM"):
            info = r4.get(prod)
            if not info:
                continue
            vs = float(info.get("vol_share_pct") or 0.0)
            rolls = int(info.get("rolls") or 0)
            d0 = int(info.get("d0") or 0)
            vs_by_prod[prod] = vs
            max_vs = max(max_vs, vs)
            if rolls > 0:
                max_d0_pct = max(max_d0_pct, d0 / rolls * 100.0)
    else:
        vs = float(leg.get("ic_vol_share_pct") or 0.0)
        rolls = int(leg.get("ic_rolls") or 0)
        d0 = int(leg.get("ic_d0") or 0)
        vs_by_prod["IC"] = vs
        max_vs = vs
        if rolls > 0:
            max_d0_pct = d0 / rolls * 100.0

    fb = int(leg.get("non_dom_fallbacks") or 0)
    return {
        "source": "rolls_4fut" if r4 else "legacy_v2_pre",
        "vs_by_prod_pct": vs_by_prod,
        "max_ic_im_vol_share_pct": round(max_vs, 3),
        "max_d0_pct": round(max_d0_pct, 2),
        "non_dom_fallbacks": fb,
    }


# ---------------------------------------------------------------------------
# Unified PIT 3-Bucket + 5-Bucket Attribution (Exact 4-Prod Ledger & <=0.05w)
# ---------------------------------------------------------------------------
def compute_dual_3_5_bucket_attribution(
    bt_id: int,
    exp: dict[str, Any],
    pos: pd.DataFrame,
    rec: dict[str, Any],
    pit_df: pd.DataFrame,
    pit_source: str,
    ledger_df: pd.DataFrame,
    parsed_4fut: dict[str, Any],
) -> dict[str, Any]:
    """Decompose pure-stock leg into mutually exclusive PIT 5-bucket AND 3-bucket views.

    Exact daily stock PnL is closed (`<= 0.05w`) to Rust telemetry `stock_net_wan`.
    3-bucket view aggregates the exact same daily PnL & capital denominators into:
      `300` (`50 U 300_ex50`), `500`, `csi800_core` (`300 U 500`), `non_800` (`1000 U other`).
    """
    assert_oos_clean(pit_df["update_date"], "pit5:update_date")
    snaps: dict[str, dict[str, frozenset[str]]] = {}
    d_lists: dict[str, list[str]] = {}
    for idx_code in PROD_TO_INDEX.values():
        g_map = {
            str(d): frozenset(g["security_id"])
            for d, g in pit_df[pit_df["index_code"] == idx_code].groupby("update_date")
        }
        snaps[idx_code] = g_map
        d_lists[idx_code] = sorted(g_map.keys())

    def get_5_sets(
        td: str,
    ) -> tuple[frozenset[str], frozenset[str], frozenset[str], frozenset[str]]:
        raw: dict[str, frozenset[str]] = {}
        for idx_code in PROD_TO_INDEX.values():
            ds = d_lists[idx_code]
            pos_i = bisect.bisect_left(ds, td) - 1
            raw[idx_code] = snaps[idx_code][ds[pos_i]] if pos_i >= 0 else frozenset()
        s50 = raw["000016.SH"]
        s300_ex = raw["000300.SH"] - s50
        s500 = raw["000905.SH"] - s50 - s300_ex
        s1000 = raw["000852.SH"] - s50 - s300_ex - s500
        return s50, s300_ex, s500, s1000

    ec = exp["equity_curve"]
    tr = exp["trades"]
    assert_oos_clean([r["trade_date"] for r in ec], f"BT#{bt_id}:ec")
    assert_oos_clean([t["trade_date"] for t in tr], f"BT#{bt_id}:tr")
    tel = rec["telemetry"]
    tel_stock_net_yuan = float(tel["stock_net_wan"]) * 1e4

    stk_pos_by_d: dict[str, dict[str, tuple[float, float, float, float]]] = defaultdict(dict)
    for row in pos.itertuples(index=False):
        sid = str(row.security_id)
        if not sid.endswith(".CCFX"):
            stk_pos_by_d[str(row.trade_date)[:10]][sid] = (
                float(row.qty),
                float(row.avg_cost),
                float(row.close_price),
                float(row.market_value),
            )
    stk_tr_by_d: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in tr:
        if not str(t["security_id"]).endswith(".CCFX"):
            stk_tr_by_d[str(t["trade_date"])[:10]].append(t)

    dates = [str(r["trade_date"])[:10] for r in ec]
    fut_pnl_map = dict(zip(ledger_df["trade_date"], ledger_df["fut_pnl_total"], strict=True))
    daily_rows: list[dict[str, Any]] = []
    tot_stock_pnl_yuan = 0.0

    for i in range(1, len(dates)):
        dt, pdt = dates[i], dates[i - 1]
        deq = float(ec[i]["total_equity"]) - float(ec[i - 1]["total_equity"])
        dsmv = float(ec[i]["market_value"]) - float(ec[i - 1]["market_value"])
        s50, s300_ex, s500, s1000 = get_5_sets(dt)

        def classify(
            sym: str,
            _s50: frozenset[str] = s50,
            _s300: frozenset[str] = s300_ex,
            _s500: frozenset[str] = s500,
            _s1000: frozenset[str] = s1000,
        ) -> str:
            if sym in _s50:
                return "50"
            if sym in _s300:
                return "300_ex50"
            if sym in _s500:
                return "500"
            if sym in _s1000:
                return "1000"
            return "other"

        cur_mv_b = {b: 0.0 for b in BUCKETS_5}
        for sym, (_, _, _, cmv) in stk_pos_by_d[dt].items():
            if cmv > 0.0:
                cur_mv_b[classify(sym)] += cmv
        cur_mv_tot = sum(cur_mv_b.values())

        day_tr_by_sym: dict[str, list[dict[str, Any]]] = defaultdict(list)
        tot_stk_cf = 0.0
        for t in stk_tr_by_d[dt]:
            day_tr_by_sym[str(t["security_id"])].append(t)
            amt = float(t["amount"])
            fees = float(t["commission"]) + float(t["stamp_duty"]) + float(t["transfer_fee"])
            tot_stk_cf += (-amt - fees) if t["side"] == "Buy" else (amt - fees)

        ntcf = deq - (dsmv + tot_stk_cf) - float(fut_pnl_map[dt])
        all_syms = set(stk_pos_by_d[pdt]) | set(stk_pos_by_d[dt]) | set(day_tr_by_sym)

        pnl_sym: dict[str, float] = {}
        ca_est: dict[str, float] = {}
        prev_mv_sym: dict[str, float] = {}
        buy_amt_b = {b: 0.0 for b in BUCKETS_5}
        sell_amt_b = {b: 0.0 for b in BUCKETS_5}
        prev_mv_b = {b: 0.0 for b in BUCKETS_5}

        for sym in all_syms:
            b = classify(sym)
            pq, pa, _, pmv = stk_pos_by_d[pdt].get(sym, (0.0, 0.0, 0.0, 0.0))
            cq, ca, _, cmv = stk_pos_by_d[dt].get(sym, (0.0, 0.0, 0.0, 0.0))
            prev_mv_sym[sym] = pmv
            prev_mv_b[b] += pmv
            cf = 0.0
            exp_q = pq
            exp_book = pq * pa
            has_sell = False
            sell_rp_diff = 0.0
            for t in day_tr_by_sym.get(sym, []):
                q = float(t["qty"])
                amt = float(t["amount"])
                comm = float(t["commission"])
                sd = float(t["stamp_duty"])
                tf = float(t["transfer_fee"])
                if t["side"] == "Buy":
                    cf += -amt - comm - tf
                    buy_amt_b[b] += amt + comm + tf
                    exp_q += q
                    exp_book += amt + comm + tf
                else:
                    has_sell = True
                    cf += amt - comm - sd - tf
                    sell_amt_b[b] += amt - comm - sd - tf
                    if exp_q > 0.0:
                        sold_cost = exp_book * (q / exp_q)
                        exp_book -= sold_cost
                        exp_q -= q
                        if t.get("realized_pnl") is not None:
                            sell_rp_diff += float(t["realized_pnl"]) - (
                                (amt - comm - sd - tf) - sold_cost
                            )
            pnl_sym[sym] = (cmv - pmv) + cf
            if pq > 0.0 and cq == 0.0 and not has_sell:
                ca_est[sym] = max(pmv, 1.0)
            else:
                drop = (exp_book - cq * ca) if (cq > 0.0 and abs(cq - exp_q) < 1e-6) else 0.0
                est = max(0.0, drop) + max(0.0, sell_rp_diff)
                if est > max(1.0, pq * 0.0005):
                    ca_est[sym] = est

        if abs(ntcf) > 1e-6:
            sum_ca = sum(ca_est.values())
            if sum_ca > 0.0:
                for sym, w_val in ca_est.items():
                    pnl_sym[sym] += ntcf * (w_val / sum_ca)
            else:
                sum_pmv = sum(prev_mv_sym.values())
                if sum_pmv > 0.0:
                    for sym, pmv in prev_mv_sym.items():
                        if pmv > 0.0:
                            pnl_sym[sym] += ntcf * (pmv / sum_pmv)

        row_d: dict[str, Any] = {
            "trade_date": dt,
            "total_equity": float(ec[i]["total_equity"]),
        }
        pnl_b = {b: 0.0 for b in BUCKETS_5}
        for sym, v in pnl_sym.items():
            pnl_b[classify(sym)] += v

        day_tot_pnl = 0.0
        for b in BUCKETS_5:
            bpnl = pnl_b[b]
            day_tot_pnl += bpnl
            net_in = buy_amt_b[b] - sell_amt_b[b]
            denom = prev_mv_b[b] + net_in if prev_mv_b[b] == 0.0 else prev_mv_b[b] + 0.5 * net_in
            row_d[f"w_{b}"] = (cur_mv_b[b] / cur_mv_tot * 100.0) if cur_mv_tot > 0 else 0.0
            row_d[f"pnl_{b}"] = bpnl
            row_d[f"ret_{b}"] = (bpnl / denom) if denom > 1.0 else 0.0

        # Exact 3-bucket + combined CSI800 core aggregates from the same closed daily ledger
        grp_map: dict[str, tuple[str, ...]] = {
            "300": ("50", "300_ex50"),
            "500": ("500",),
            "csi800_core": ("50", "300_ex50", "500"),
            "non_800": ("1000", "other"),
        }
        for g_name, parts in grp_map.items():
            g_pnl = sum(pnl_b[x] for x in parts)
            g_cmv = sum(cur_mv_b[x] for x in parts)
            g_pmv = sum(prev_mv_b[x] for x in parts)
            g_net_in = sum(buy_amt_b[x] - sell_amt_b[x] for x in parts)
            g_denom = g_pmv + g_net_in if g_pmv == 0.0 else g_pmv + 0.5 * g_net_in
            row_d[f"w3_{g_name}"] = (g_cmv / cur_mv_tot * 100.0) if cur_mv_tot > 0 else 0.0
            row_d[f"pnl3_{g_name}"] = g_pnl
            row_d[f"ret3_{g_name}"] = (g_pnl / g_denom) if g_denom > 1.0 else 0.0

        row_d["pnl_total"] = day_tot_pnl
        tot_prev_mv = sum(prev_mv_b.values())
        tot_net_in = sum(buy_amt_b[b] - sell_amt_b[b] for b in BUCKETS_5)
        tot_denom = tot_net_in if tot_prev_mv == 0.0 else tot_prev_mv + 0.5 * tot_net_in
        row_d["ret_total"] = day_tot_pnl / max(tot_denom, 1.0)
        tot_stock_pnl_yuan += day_tot_pnl
        daily_rows.append(row_d)

    df_b = pd.DataFrame(daily_rows)
    closure_err_wan = (tot_stock_pnl_yuan - tel_stock_net_yuan) / 1e4
    if abs(closure_err_wan) > 0.05:
        raise AssertionError(
            f"BT#{bt_id} dual 3/5-bucket stock PnL closure error {closure_err_wan:+.4f}w > 0.05w"
        )

    def summarize_window_5(start: str, end: str) -> dict[str, Any]:
        sub_b = df_b[(df_b["trade_date"] >= start) & (df_b["trade_date"] <= end)]
        sub_l = ledger_df[(ledger_df["trade_date"] >= start) & (ledger_df["trade_date"] <= end)]
        if sub_b.empty:
            return {"start": start, "end": end, "days": 0, "buckets": []}
        yrs = len(sub_b) / TRADING_DAYS_PER_YEAR
        mean_eq = float(sub_b["total_equity"].mean())
        tot_stk_wan = float(sub_b["pnl_total"].sum()) / 1e4
        tot_nav = (1.0 + sub_b["ret_total"]).cumprod()
        tot_cagr = (
            (math.pow(float(tot_nav.iloc[-1]), 1.0 / yrs) - 1.0) * 100.0
            if float(tot_nav.iloc[-1]) > 0
            else -100.0
        )
        ih_active = float(sub_l["lots_IH"].sum()) > 0.0
        rows_out: list[dict[str, Any]] = []
        for b in (*BUCKETS_5, "total"):
            if b == "total":
                pnl_w = tot_stk_wan
                cagr_pct = tot_cagr
                w_pct = 100.0
                fut_w = float(sub_l["fut_pnl_total"].sum()) / 1e4
                spot_w = float(sub_l["spot_pnl_total"].sum()) / 1e4
                drag_w = float(sub_l["drag_total"].sum()) / 1e4
                paired_label = "IH+IF+IC+IM"
            else:
                pnl_w = float(sub_b[f"pnl_{b}"].sum()) / 1e4
                w_pct = float(sub_b[f"w_{b}"].mean())
                nav = (1.0 + sub_b[f"ret_{b}"]).cumprod()
                cagr_pct = (
                    (math.pow(float(nav.iloc[-1]), 1.0 / yrs) - 1.0) * 100.0
                    if float(nav.iloc[-1]) > 0 and w_pct > 0.01
                    else 0.0
                )
                prod = BUCKET_TO_PROD[b]
                if prod == "IH" and not ih_active:
                    paired_label = "merged_into_IF"
                    fut_w = spot_w = drag_w = 0.0
                elif prod is None:
                    paired_label = "none"
                    fut_w = spot_w = drag_w = 0.0
                else:
                    paired_label = prod
                    fut_w = float(sub_l[f"fut_pnl_{prod}"].sum()) / 1e4
                    spot_w = float(sub_l[f"spot_pnl_{prod}"].sum()) / 1e4
                    drag_w = float(sub_l[f"drag_{prod}"].sum()) / 1e4
            rows_out.append(
                {
                    "bucket": b,
                    "label": "纯股合计" if b == "total" else BUCKET_LABELS_5[b],
                    "paired_prod": paired_label,
                    "mean_weight_pct": round(w_pct, 2),
                    "stock_pnl_wan": round(pnl_w, 2),
                    "pnl_share_pct": round(
                        (pnl_w / tot_stk_wan * 100.0) if abs(tot_stk_wan) > 1e-6 else 0.0, 2
                    ),
                    "standalone_cagr_pct": round(cagr_pct, 2),
                    "stock_ann_on_eq_pct": round(
                        (pnl_w * 1e4 / (mean_eq * yrs) * 100.0) if mean_eq > 0 else 0.0, 2
                    ),
                    "paired_fut_wan": round(fut_w, 2),
                    "paired_spot_wan": round(spot_w, 2),
                    "paired_drag_wan": round(drag_w, 2),
                    "paired_drag_eq_ann_pct": round(
                        (drag_w * 1e4 / (mean_eq * yrs) * 100.0) if mean_eq > 0 else 0.0, 3
                    ),
                    "net_hedged_wan": round(pnl_w + fut_w, 2),
                    "net_hedged_eq_ann_pct": round(
                        ((pnl_w + fut_w) * 1e4 / (mean_eq * yrs) * 100.0) if mean_eq > 0 else 0.0,
                        2,
                    ),
                }
            )
        return {
            "start": str(sub_b["trade_date"].iloc[0]),
            "end": str(sub_b["trade_date"].iloc[-1]),
            "days": len(sub_b),
            "years_252": round(yrs, 4),
            "mean_eq_wan": round(mean_eq / 1e4, 2),
            "ih_active": ih_active,
            "buckets": rows_out,
        }

    def summarize_window_3(start: str, end: str) -> dict[str, Any]:
        sub_b = df_b[(df_b["trade_date"] >= start) & (df_b["trade_date"] <= end)]
        sub_l = ledger_df[(ledger_df["trade_date"] >= start) & (ledger_df["trade_date"] <= end)]
        if sub_b.empty:
            return {"start": start, "end": end, "days": 0, "buckets": []}
        yrs = len(sub_b) / TRADING_DAYS_PER_YEAR
        mean_eq = float(sub_b["total_equity"].mean())
        tot_stk_wan = float(sub_b["pnl_total"].sum()) / 1e4
        tot_nav = (1.0 + sub_b["ret_total"]).cumprod()
        tot_cagr = (
            (math.pow(float(tot_nav.iloc[-1]), 1.0 / yrs) - 1.0) * 100.0
            if float(tot_nav.iloc[-1]) > 0
            else -100.0
        )
        im_active = float(sub_l["lots_IM"].sum()) > 0.0
        ih_active = float(sub_l["lots_IH"].sum()) > 0.0
        rows_out: list[dict[str, Any]] = []
        for g in (*BUCKETS_3, "total"):
            if g == "total":
                pnl_w = tot_stk_wan
                cagr_pct = tot_cagr
                cum_ret_pct = (float(tot_nav.iloc[-1]) - 1.0) * 100.0
                w_pct = 100.0
                fut_w = float(sub_l["fut_pnl_total"].sum()) / 1e4
                drag_w = float(sub_l["drag_total"].sum()) / 1e4
                paired_label = "IF+IC+IM" if im_active else "IF+IC"
            else:
                pnl_w = float(sub_b[f"pnl3_{g}"].sum()) / 1e4
                w_pct = float(sub_b[f"w3_{g}"].mean())
                nav = (1.0 + sub_b[f"ret3_{g}"]).cumprod()
                cum_ret_pct = (float(nav.iloc[-1]) - 1.0) * 100.0
                cagr_pct = (
                    (math.pow(float(nav.iloc[-1]), 1.0 / yrs) - 1.0) * 100.0
                    if float(nav.iloc[-1]) > 0 and w_pct > 0.01
                    else 0.0
                )
                if g == "300":
                    fut_w = float(sub_l["fut_pnl_IF"].sum() + sub_l["fut_pnl_IH"].sum()) / 1e4
                    drag_w = float(sub_l["drag_IF"].sum() + sub_l["drag_IH"].sum()) / 1e4
                    paired_label = "IH+IF" if ih_active else "IF"
                elif g == "500":
                    fut_w = float(sub_l["fut_pnl_IC"].sum()) / 1e4
                    drag_w = float(sub_l["drag_IC"].sum()) / 1e4
                    paired_label = "IC"
                elif g == "csi800_core":
                    fut_w = (
                        float(
                            sub_l["fut_pnl_IH"].sum()
                            + sub_l["fut_pnl_IF"].sum()
                            + sub_l["fut_pnl_IC"].sum()
                        )
                        / 1e4
                    )
                    drag_w = (
                        float(
                            sub_l["drag_IH"].sum()
                            + sub_l["drag_IF"].sum()
                            + sub_l["drag_IC"].sum()
                        )
                        / 1e4
                    )
                    paired_label = "IH+IF+IC" if ih_active else "IF+IC"
                else:
                    fut_w = float(sub_l["fut_pnl_IM"].sum()) / 1e4
                    drag_w = float(sub_l["drag_IM"].sum()) / 1e4
                    paired_label = "IM" if im_active else "none"
            rows_out.append(
                {
                    "bucket": g,
                    "label": "纯股合计" if g == "total" else BUCKET_LABELS_3[g],
                    "paired_prod": paired_label,
                    "mean_weight_pct": round(w_pct, 2),
                    "stock_pnl_wan": round(pnl_w, 2),
                    "pnl_share_pct": round(
                        (pnl_w / tot_stk_wan * 100.0) if abs(tot_stk_wan) > 1e-6 else 0.0, 2
                    ),
                    "standalone_cum_ret_pct": round(cum_ret_pct, 2),
                    "standalone_cagr_pct": round(cagr_pct, 2),
                    "stock_ann_on_eq_pct": round(
                        (pnl_w * 1e4 / (mean_eq * yrs) * 100.0) if mean_eq > 0 else 0.0, 2
                    ),
                    "paired_fut_wan": round(fut_w, 2),
                    "paired_drag_wan": round(drag_w, 2),
                    "net_hedged_wan": round(pnl_w + fut_w, 2),
                    "net_hedged_eq_ann_pct": round(
                        ((pnl_w + fut_w) * 1e4 / (mean_eq * yrs) * 100.0) if mean_eq > 0 else 0.0,
                        2,
                    ),
                }
            )
        return {
            "start": str(sub_b["trade_date"].iloc[0]),
            "end": str(sub_b["trade_date"].iloc[-1]),
            "days": len(sub_b),
            "years_252": round(yrs, 4),
            "mean_eq_wan": round(mean_eq / 1e4, 2),
            "buckets": rows_out,
        }

    return {
        "bt": int(bt_id),
        "pit_source": pit_source,
        "closure_err_wan": round(closure_err_wan, 4),
        "rust_eod_weights_pct": parsed_4fut.get("buckets_eod"),
        "recon_eod_weights_5_full_pct": {b: round(float(df_b[f"w_{b}"].mean()), 2) for b in BUCKETS_5},
        "recon_eod_weights_3_full_pct": {g: round(float(df_b[f"w3_{g}"].mean()), 2) for g in BUCKETS_3},
        "three_bucket": {
            "full": summarize_window_3(IN_SAMPLE_START_DATE, IN_SAMPLE_MAX_DATE),
            "im_era": summarize_window_3(IM_ERA_START_DATE, IN_SAMPLE_MAX_DATE),
            "microcap_2401_02": summarize_window_3(MICROCAP_2M_START, MICROCAP_2M_END),
        },
        "five_bucket": {
            "full": summarize_window_5(IN_SAMPLE_START_DATE, IN_SAMPLE_MAX_DATE),
            "im_era": summarize_window_5(IM_ERA_START_DATE, IN_SAMPLE_MAX_DATE),
            "microcap_2401_02": summarize_window_5(MICROCAP_2M_START, MICROCAP_2M_END),
        },
    }


# ---------------------------------------------------------------------------
# Full 8-Gate Red-Team Evaluator (v2_pre & v2_4fut Compatible)
# ---------------------------------------------------------------------------
def evaluate_h31b_redteam_gates(
    rt_rows: dict[str, dict[str, Any]],
    *,
    liq_df: pd.DataFrame | None,
    study: int,
    export_base: Path,
) -> dict[str, Any]:
    """Evaluate all RT-G1..RT-G8 gates seamlessly for CM2/MV (v2_pre) and CM3 (v2_4fut)."""
    g = REDTEAM_GATES
    c_50 = rt_rows["50m_r1"]
    c_100 = rt_rows["100m_r1"]
    c_200 = rt_rows["200m_r1"]
    c_200r3 = rt_rows["200m_r3a"]
    c_300r3 = rt_rows["300m_r3a"]
    c_25 = rt_rows["100m_25bps_r1"]
    c_3t = rt_rows["100m_3t_r1"]
    c_w = rt_rows["worst_200m_25bps_3t_r3a"]

    max_rej = max(r["rejected"] for r in rt_rows.values())
    max_liq = max(r["liquidations"] for r in rt_rows.values())
    g1 = max_rej == 0 and max_liq == 0

    slip_slope = (c_25["full"]["cagr_pct"] - c_100["full"]["cagr_pct"]) / 2.0
    g2 = (
        abs(slip_slope) <= g["rt_g2_max_stock_slip_slope_per_5bps_pct"]
        and c_25["full"]["mdd_pct"] <= g["rt_g2_stress25_max_dd_pct"]
        and c_25["full"]["pos_years"] == "6/6"
    )

    drag_1t = float(c_100["drag_full"]["total_ann_drag_eq_pct"])
    drag_3t = float(c_3t["drag_full"]["total_ann_drag_eq_pct"])
    tick_slope = (drag_3t - drag_1t) / 2.0
    g3 = abs(tick_slope) <= g["rt_g3_max_fut_drag_slope_per_tick_pct"]

    spread_50_200 = max(
        c_50["full"]["cagr_pct"], c_100["full"]["cagr_pct"], c_200["full"]["cagr_pct"]
    ) - min(c_50["full"]["cagr_pct"], c_100["full"]["cagr_pct"], c_200["full"]["cagr_pct"])
    drop_100_300_r3a = c_100["full"]["cagr_pct"] - c_300r3["full"]["cagr_pct"]
    g4 = (
        spread_50_200 <= g["rt_g4_scale_50_200_max_cagr_spread_pct"]
        and drop_100_300_r3a <= g["rt_g4_scale_100_300_r3a_max_cagr_drop_pct"]
    )

    r_200_r1 = extract_roll_metrics_for_rt_g5(c_200.get("parsed_4fut"))
    r_200_r3 = extract_roll_metrics_for_rt_g5(c_200r3.get("parsed_4fut"))
    r_300_r3 = extract_roll_metrics_for_rt_g5(c_300r3.get("parsed_4fut"))
    all_rolls = [extract_roll_metrics_for_rt_g5(r.get("parsed_4fut")) for r in rt_rows.values()]
    max_d0_pct = max(x["max_d0_pct"] for x in all_rolls)
    max_fb = max(x["non_dom_fallbacks"] for x in all_rolls)
    g5 = (
        r_200_r1["max_ic_im_vol_share_pct"] <= g["rt_g5_max_ic_roll_vol_share_pct"]
        and r_300_r3["max_ic_im_vol_share_pct"] <= g["rt_g5_warn_ic_roll_vol_share_pct"]
        and max_d0_pct <= g["rt_g5_max_d0_roll_share_pct"]
        and max_fb == 0
    )

    worst_loss = c_100["full"]["cagr_pct"] - c_w["full"]["cagr_pct"]
    g6 = (
        worst_loss <= g["rt_g6_worst_case_max_cagr_loss_vs_base_pct"]
        and c_w["full"]["mdd_pct"] <= g["rt_g6_worst_case_max_dd_pct"]
        and c_w["full"]["pos_years"] == "6/6"
    )

    mc_100 = compute_microcap_window_diagnostics(c_100["bt"], study, export_base, liq_df, None)
    mc_200 = compute_microcap_window_diagnostics(c_200["bt"], study, export_base, liq_df, None)
    mc_w = compute_microcap_window_diagnostics(c_w["bt"], study, export_base, liq_df, None)
    liq_200 = mc_200["liquidity"]
    g7 = (
        float(liq_200.get("daily_p10_amt_wan_mean", 0.0)) >= g["rt_g7_microcap_min_p10_amt_wan"]
        and float(liq_200.get("daily_p5_amt_wan_mean", 0.0)) >= g["rt_g7_microcap_min_p5_amt_wan"]
        and float(liq_200.get("trade_vol_ratio_p95_pct", 99.0))
        <= g["rt_g7_microcap_200m_max_p95_vol_ratio_pct"]
        and mc_200["recovery_tdays"] is not None
        and int(mc_200["recovery_tdays"]) <= g["rt_g7_microcap_max_recovery_tdays"]
    )

    max_open_mu = max(r["squeeze_924"]["full_max_open_mu_pct"] for r in rt_rows.values())
    max_924_eod = max(r["squeeze_924"]["window_924"]["peak_eod_mu_pct"] for r in rt_rows.values())
    min_cov = min(r["squeeze_924"]["window_924"]["min_maint_cov_x"] for r in rt_rows.values())
    g8 = (
        max_open_mu <= g["rt_g8_max_bar_open_peak_mu_pct"]
        and max_924_eod <= g["rt_g8_max_eod_peak_mu_pct"]
        and min_cov >= g["rt_g8_min_maint_coverage_ratio"]
    )

    gates = {
        "RT-G1": {"pass": g1, "max_rejected": max_rej, "max_liquidations": max_liq},
        "RT-G2": {
            "pass": g2,
            "slip_slope_5bps": round(slip_slope, 3),
            "cagr_25bps": c_25["full"]["cagr_pct"],
            "mdd_25bps": c_25["full"]["mdd_pct"],
            "pos_25bps": c_25["full"]["pos_years"],
        },
        "RT-G3": {
            "pass": g3,
            "drag_1t": drag_1t,
            "drag_3t": drag_3t,
            "tick_slope": round(tick_slope, 4),
        },
        "RT-G4": {
            "pass": g4,
            "spread_50_200": round(spread_50_200, 3),
            "drop_100_300_r3a": round(drop_100_300_r3a, 3),
        },
        "RT-G5": {
            "pass": g5,
            "source": r_200_r1["source"],
            "vs_200m_r1": r_200_r1["max_ic_im_vol_share_pct"],
            "vs_200m_r3a": r_200_r3["max_ic_im_vol_share_pct"],
            "vs_300m_r3a": r_300_r3["max_ic_im_vol_share_pct"],
            "max_d0_pct": max_d0_pct,
            "max_fb": max_fb,
        },
        "RT-G6": {
            "pass": g6,
            "worst_cagr_pct": c_w["full"]["cagr_pct"],
            "worst_loss_pct": round(worst_loss, 3),
            "worst_mdd_pct": c_w["full"]["mdd_pct"],
            "worst_pos": c_w["full"]["pos_years"],
        },
        "RT-G7": {
            "pass": g7,
            "p10_amt_wan": liq_200.get("daily_p10_amt_wan_mean"),
            "p5_amt_wan": liq_200.get("daily_p5_amt_wan_mean"),
            "vr_p95_200m_pct": liq_200.get("trade_vol_ratio_p95_pct"),
            "recovery_tdays_200m": mc_200["recovery_tdays"],
        },
        "RT-G8": {
            "pass": g8,
            "max_open_mu_pct": max_open_mu,
            "max_924_eod_pct": max_924_eod,
            "min_maint_cov_x": min_cov,
        },
    }
    passed = sum(1 for v in gates.values() if v["pass"])
    return {
        "passed_gates": f"{passed}/8",
        "gates": gates,
        "microcap_diag": {"base_100m": mc_100, "scale_200m": mc_200, "worst_200m": mc_w},
    }


# ---------------------------------------------------------------------------
# Registry & Red-Team Job Builder
# ---------------------------------------------------------------------------
def default_registry_path() -> Path:
    return default_cache_root() / REGISTRY_FILENAME


def _resolve_maps(registry_path: Path) -> tuple[dict[str, int], dict[str, dict[str, int]]]:
    reg = load_registry(registry_path)
    runs: dict[str, int] = dict(FROZEN_BT_IDS)
    runs.update({k: int(v) for k, v in (reg.get("runs") or {}).items()})
    rt_grids: dict[str, dict[str, int]] = {
        rk: dict(gv) for rk, gv in FROZEN_REDTEAM_GRIDS.items()
    }
    for flat_k, rid in (reg.get("redteam") or {}).items():
        rt_key, cell = flat_k.split("__", 1)
        rt_grids.setdefault(rt_key, {})[cell] = int(rid)
    for rt_key, grid in rt_grids.items():
        if "100m_r1" not in grid and rt_key in runs:
            grid["100m_r1"] = runs[rt_key]
    return runs, rt_grids


def build_redteam_jobs(
    study: int, rt_key: str, center_bt: int
) -> tuple[list[tuple[str, list[str]]], dict[str, int]]:
    """Build the 7 non-center Red-Team cells using canonical R3a (STAGGERED D-4, split=3)."""
    spec = ALL_H31B_SPECS[rt_key]
    cell_defs = [
        ("50m_r1", 50, 15, 1, "FIXED_D_MINUS", 5, 3),
        ("200m_r1", 200, 15, 1, "FIXED_D_MINUS", 5, 3),
        ("200m_r3a", 200, 15, 1, "STAGGERED", 4, 3),
        ("300m_r3a", 300, 15, 1, "STAGGERED", 4, 3),
        ("100m_25bps_r1", 100, 25, 1, "FIXED_D_MINUS", 5, 3),
        ("100m_3t_r1", 100, 15, 3, "FIXED_D_MINUS", 5, 3),
        ("worst_200m_25bps_3t_r3a", 200, 25, 3, "STAGGERED", 4, 3),
    ]
    jobs: list[tuple[str, list[str]]] = []
    for cell_name, cap_m, sbps, fticks, rpol, rlead, rsplit in cell_defs:
        cmd = build_h31b_backtest_command(
            study=study,
            spec=spec,
            run_name=f"h31b_rt_{rt_key}_{cell_name}",
            capital_m=cap_m,
            slippage_bps=sbps,
            future_slippage_ticks=fticks,
            roll_policy=rpol,
            roll_lead_days=rlead,
            roll_split_days=rsplit,
            tags=["v2_h31b_rt", rt_key, cell_name],
        )
        jobs.append((f"{rt_key}__{cell_name}", cmd))
    return jobs, {"100m_r1": center_bt}


# ---------------------------------------------------------------------------
# Single-Run Summarizer & Full Analysis
# ---------------------------------------------------------------------------
def _summarize_single_run(
    bt_id: int,
    spec: dict[str, Any],
    study: int,
    export_base: Path,
    idx_df: pd.DataFrame,
) -> tuple[dict[str, Any], dict[str, Any], pd.DataFrame, dict[str, Any], pd.DataFrame]:
    rec = extract_run_record(bt_id, study)
    rec["pnl_identity"] = compute_exact_pnl_identity(rec, None, study)
    assert_pnl_identity_closed(rec["pnl_identity"], bt_id)

    show_payload = fetch_show(bt_id, study)
    log_text = fetch_logs(bt_id, study)
    parsed_4fut = parse_4fut_logs(log_text)
    ensure_export(bt_id, study, export_base / f"bt_{bt_id}")
    exp, pos = load_export_bundle(bt_id, study, export_base)
    assert_oos_clean(pos["trade_date"], f"BT#{bt_id}:pos")
    ledger_df = reconstruct_4fut_daily_ledger(exp, pos, idx_df)
    sq_924 = compute_4fut_924_squeeze_diagnostics(exp, pos, ledger_df)
    drag_full = summarize_4fut_drag_window(
        ledger_df, start=IN_SAMPLE_START_DATE, end=IN_SAMPLE_MAX_DATE
    )
    drag_im = summarize_4fut_drag_window(
        ledger_df, start=IM_ERA_START_DATE, end=IN_SAMPLE_MAX_DATE
    )

    ec = exp["equity_curve"]
    m_full = show_payload["summary"]["metrics"]
    full_calc = compute_window_metrics_from_curve(
        ec, start=IN_SAMPLE_START_DATE, end=IN_SAMPLE_MAX_DATE
    )
    yearly_full = {
        str(yr["year"]): round(float(yr["total_return"]) * 100.0, 2)
        for yr in m_full.get("yearly", [])
    }
    pos_y = sum(1 for v in yearly_full.values() if v > 0.0)
    full_summary = {
        "cagr_pct": round(float(m_full["cagr"]) * 100.0, 2),
        "mdd_pct": round(float(m_full["max_drawdown"]) * 100.0, 2),
        "peak_date": full_calc["peak_date"],
        "trough_date": full_calc["trough_date"],
        "recovery_date": full_calc["recovery_date"],
        "recovery_tdays": full_calc["recovery_tdays"],
        "sharpe": round(float(m_full["sharpe"]), 3),
        "calmar": round(float(m_full["calmar"]), 3),
        "vol_pct": round(float(m_full["volatility"]) * 100.0, 2),
        "yearly_pct": yearly_full,
        "pos_years": f"{pos_y}/{len(yearly_full)}",
    }
    im_summary = compute_window_metrics_from_curve(
        ec, start=IM_ERA_START_DATE, end=IN_SAMPLE_MAX_DATE
    )
    mc_2m = compute_window_ret_mdd(ec, MICROCAP_2M_START, MICROCAP_2M_END)
    mc_peak = compute_window_ret_mdd(ec, MICROCAP_2M_START, MICROCAP_PEAK_END)
    rs = m_full.get("reject_stats") or {}

    tel_fut_wan = float(rec["telemetry"]["fut_net_wan"] or 0.0)
    recon_fut_wan = float(ledger_df["fut_pnl_total"].sum()) / 1e4
    fut_err_wan = recon_fut_wan - tel_fut_wan
    if abs(fut_err_wan) > 0.10:
        raise AssertionError(
            f"BT#{bt_id} 4-fut ledger mismatch: recon={recon_fut_wan:.2f}w vs tel={tel_fut_wan:.2f}w"
        )

    row: dict[str, Any] = {
        "key": spec["key"],
        "bt": int(bt_id),
        "block": spec["block"],
        "regime_family": spec["regime_family"],
        "strategy": spec["strategy"],
        "build_id": spec["build_id"],
        "signal": spec["signal"],
        "signals": spec["signals"],
        "weights_label": spec["weights_label"],
        "hedge_mode": spec["hedge_mode"],
        "u_sat": spec["u_sat"],
        "h": spec["h"],
        "top_k": spec["top_k"],
        "hold_buffer_k": spec["hold_buffer_k"],
        "split": spec["split"],
        "label": spec["label"],
        "is_baseline": bool(spec.get("is_baseline")),
        "full": full_summary,
        "im_era": im_summary,
        "microcap_2401_02": mc_2m,
        "microcap_240102_240208": mc_peak,
        "squeeze_924": sq_924,
        "partial_fills": int(rs.get("partial_fill_count", 0)),
        "rejected": int(rs.get("total_rejected", 0)),
        "liquidations": int(show_payload["summary"].get("liquidation_count", 0)),
        "stock_ann_to": rec["telemetry"].get("stock_ann_to"),
        "fut_ann_to": rec["telemetry"].get("fut_ann_to"),
        "pnl_identity_err_wan": round(float(rec["pnl_identity"]["identity_err_wan"]), 4),
        "fut_ledger_err_wan": round(fut_err_wan, 4),
        "drag_full": drag_full,
        "drag_im_era": drag_im,
        "parsed_4fut": parsed_4fut,
    }
    row["redteam_trigger"] = evaluate_h31b_redteam_trigger(row)
    return row, rec, ledger_df, exp, pos


def _compute_a5_h2_pairs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pairwise P3_eq vs P1_all (and P3_std vs P1_all) comparisons within identical blocks."""
    by_block_sig = {(r["block"], r["signal"]): r for r in rows if not r["is_baseline"]}
    pairs: list[dict[str, Any]] = []
    blocks = [
        "CM2_U35_K80",
        "CM2_U35_K120",
        "CM2_U0_K80",
        "CM3_U35_H70_K80",
        "CM3_U35_H80_K80",
        "MV_H40_K80",
        "MV_H50_K80",
    ]
    for blk in blocks:
        p1 = by_block_sig.get((blk, "P1_all"))
        if not p1:
            continue
        for p3_sig in ("P3_eq", "P3_std"):
            p3 = by_block_sig.get((blk, p3_sig))
            if not p3:
                continue
            pairs.append(
                {
                    "block": blk,
                    "p3_signal": p3_sig,
                    "p3_bt": p3["bt"],
                    "p1_bt": p1["bt"],
                    "p3_cagr_pct": p3["full"]["cagr_pct"],
                    "p1_cagr_pct": p1["full"]["cagr_pct"],
                    "d_cagr_pct": round(p3["full"]["cagr_pct"] - p1["full"]["cagr_pct"], 2),
                    "p3_mdd_pct": p3["full"]["mdd_pct"],
                    "p1_mdd_pct": p1["full"]["mdd_pct"],
                    "d_mdd_pct": round(p3["full"]["mdd_pct"] - p1["full"]["mdd_pct"], 2),
                    "p3_sharpe": p3["full"]["sharpe"],
                    "p1_sharpe": p1["full"]["sharpe"],
                    "d_sharpe": round(p3["full"]["sharpe"] - p1["full"]["sharpe"], 3),
                    "p3_calmar": p3["full"]["calmar"],
                    "p1_calmar": p1["full"]["calmar"],
                    "d_calmar": round(p3["full"]["calmar"] - p1["full"]["calmar"], 3),
                    "p3_2022_pct": p3["full"]["yearly_pct"].get("2022"),
                    "p1_2022_pct": p1["full"]["yearly_pct"].get("2022"),
                    "p3_2401_02_mdd_pct": p3["microcap_2401_02"]["mdd_pct"],
                    "p1_2401_02_mdd_pct": p1["microcap_2401_02"]["mdd_pct"],
                }
            )
    return pairs


def run_analysis(
    *,
    study: int,
    export_base: Path,
    registry_path: Path,
    idx_csv: Path | None,
    pit_csv: Path | None,
    out_json: Path,
) -> dict[str, Any]:
    study_guard = validate_study_guard_payload(fetch_study_json(study), study)
    idx_df = load_or_fetch_4_index_bars(study, idx_csv)
    pit_df, pit_source = load_or_build_pit_5bucket_constituents(pit_csv)

    runs_map, rt_grids = _resolve_maps(registry_path)
    spec_list: list[tuple[int, dict[str, Any]]] = [(b["bt"], b) for b in BASELINE_SPECS]
    for s in [*PRIMARY_SPECS, *MV_H50_CANDIDATE_SPECS.values()]:
        if s["key"] in runs_map:
            spec_list.append((runs_map[s["key"]], s))

    rows: list[dict[str, Any]] = []
    cache_bundles: dict[int, tuple[dict[str, Any], pd.DataFrame, dict[str, Any], pd.DataFrame]] = {}
    parsed_by_bt: dict[int, dict[str, Any]] = {}

    for bt_id, spec in spec_list:
        row, rec, ledger_df, exp, pos = _summarize_single_run(bt_id, spec, study, export_base, idx_df)
        rows.append(row)
        cache_bundles[bt_id] = (rec, ledger_df, exp, pos)
        parsed_by_bt[bt_id] = row["parsed_4fut"]

    non_base = [r for r in rows if not r["is_baseline"]]
    row_by_key = {r["key"]: r for r in rows}

    # PIT 3/5-bucket attribution: baselines + P3_eq / P1_all / H3_all / CUR_k80 + triggered
    attr_keys: list[str] = [
        "baseline__bt2332",
        "baseline__bt2365",
        "baseline__bt2421",
        "baseline__bt2405",
        "baseline__bt2406",
        "baseline__bt2420",
    ]
    for r in non_base:
        if r["signal"] in ("P3_eq", "P1_all", "H3_all", "CUR_k80") or r["redteam_trigger"]["triggered"]:
            attr_keys.append(r["key"])
    dual_bucket_results: dict[str, Any] = {}
    seen_ak: set[str] = set()
    for ak in attr_keys:
        if ak in seen_ak or ak not in row_by_key:
            continue
        seen_ak.add(ak)
        bt_id = int(row_by_key[ak]["bt"])
        rec, ledger_df, exp, pos = cache_bundles[bt_id]
        dual_bucket_results[ak] = compute_dual_3_5_bucket_attribution(
            bt_id, exp, pos, rec, pit_df, pit_source, ledger_df, parsed_by_bt[bt_id]
        )

    # Conditional Red-Team audit
    complete_rt_keys = [
        rk for rk, grid in sorted(rt_grids.items()) if all(c in grid for c in REDTEAM_CELL_ORDER)
    ]
    liq_df: pd.DataFrame | None = None
    if complete_rt_keys:
        liq_bt_ids = sorted(
            {
                int(rt_grids[rk][cell])
                for rk in complete_rt_keys
                for cell in ("100m_r1", "200m_r1", "worst_200m_25bps_3t_r3a")
            }
        )
        liq_df = ensure_microcap_liq_csv(
            study=study, export_base=export_base, bt_ids=liq_bt_ids
        )

    redteam_results: dict[str, Any] = {}
    rt_pr254_ids: set[int] = set()
    for rt_key in complete_rt_keys:
        grid = rt_grids[rt_key]
        spec = ALL_H31B_SPECS[rt_key]
        rt_rows: dict[str, dict[str, Any]] = {}
        for cell in REDTEAM_CELL_ORDER:
            cid = int(grid[cell])
            if cid in cache_bundles:
                rt_row = next(r for r in rows if r["bt"] == cid)
            else:
                rt_spec = {**spec, "key": f"{rt_key}__{cell}", "label": f"RT {rt_key} {cell}"}
                rt_row, _, _, _, _ = _summarize_single_run(cid, rt_spec, study, export_base, idx_df)
            rt_rows[cell] = rt_row
        gate_eval = evaluate_h31b_redteam_gates(
            rt_rows, liq_df=liq_df, study=study, export_base=export_base
        )
        pr_ids = [
            int(grid["100m_r1"]),
            int(grid["200m_r1"]),
            int(grid["200m_r3a"]),
            int(grid["worst_200m_25bps_3t_r3a"]),
        ]
        pr_audits = []
        for pid in pr_ids:
            rt_pr254_ids.add(pid)
            pr_exp, pr_pos = load_export_bundle(pid, study, export_base)
            pr_ledger = reconstruct_4fut_daily_ledger(pr_exp, pr_pos, idx_df)
            pr_audits.append(audit_4fut_pr254_closure(pid, pr_exp, pr_pos, pr_ledger))
        redteam_results[rt_key] = {
            "grid": {c: int(grid[c]) for c in REDTEAM_CELL_ORDER},
            "gate_eval": gate_eval,
            "cells": {
                c: {
                    "bt": rt_rows[c]["bt"],
                    "full": rt_rows[c]["full"],
                    "im_era": rt_rows[c]["im_era"],
                    "ann_drag_eq_pct": rt_rows[c]["drag_full"]["total_ann_drag_eq_pct"],
                    "eod_924_pct": rt_rows[c]["squeeze_924"]["window_924"]["peak_eod_mu_pct"],
                    "min_cov_x": rt_rows[c]["squeeze_924"]["window_924"]["min_maint_cov_x"],
                    "rejected": rt_rows[c]["rejected"],
                    "liquidations": rt_rows[c]["liquidations"],
                }
                for c in REDTEAM_CELL_ORDER
            },
            "pr254": pr_audits,
        }

    # Key-run PR #254 trade-level closure (both explicit frozen list + representative matrix runs)
    pr_candidates: list[int] = list(FROZEN_PR254_AUDIT_BTS)
    for k in (
        "cm2_u35_k80__p3_eq",
        "cm2_u35_k80__p1_all",
        "cm2_u35_k80__h3_all",
        "cm3_u35_h70_k80__cur_k80",
        "cm3_u35_h70_k80__p3_eq",
        "cm3_u35_h70_k80__p1_all",
        "cm3_u35_h70_k80__h3_all",
        "cm3_u35_h80_k80__cur_k80",
        "mv_h40_k80__p3_eq",
        "mv_h40_k80__p1_all",
        "mv_h40_k80__h3_all",
    ):
        if k in row_by_key:
            pr_candidates.append(int(row_by_key[k]["bt"]))
    for r in non_base:
        if r["redteam_trigger"]["triggered"]:
            pr_candidates.append(int(r["bt"]))

    pr254_closure: list[dict[str, Any]] = []
    seen_pr: set[int] = set()
    for pid in pr_candidates:
        if pid in seen_pr or pid in rt_pr254_ids:
            continue
        seen_pr.add(pid)
        if pid in cache_bundles:
            _, p_ledger, p_exp, p_pos = cache_bundles[pid]
        else:
            ensure_export(pid, study, export_base / f"bt_{pid}")
            p_exp, p_pos = load_export_bundle(pid, study, export_base)
            p_ledger = reconstruct_4fut_daily_ledger(p_exp, p_pos, idx_df)
        pr254_closure.append(audit_4fut_pr254_closure(pid, p_exp, p_pos, p_ledger))

    triggered = [r for r in non_base if r["redteam_trigger"]["triggered"]]
    a5_h2_pairs = _compute_a5_h2_pairs(rows)
    mv_h40_rows = [
        {
            "signal": r["signal"],
            "pos_years": r["full"]["pos_years"],
            "sharpe": r["full"]["sharpe"],
            "cagr_pct": r["full"]["cagr_pct"],
            "calmar": r["full"]["calmar"],
        }
        for r in non_base
        if r["block"] == "MV_H40_K80"
    ]
    mv_h50_selected = (
        list(FROZEN_MV_H50_SIGNALS)
        if FROZEN_MV_H50_SIGNALS
        else (select_top2_mv_h40_signals(mv_h40_rows) if len(mv_h40_rows) >= 2 else [])
    )

    compact_guard = {
        "study_id": study_guard["study_id"],
        "name": study_guard["name"],
        "fee_bps": study_guard["fee_bps"],
        "current_segment_seq": study_guard["current_segment_seq"],
        "seg2_status": study_guard["seg2_status"],
        "seg2_unlocked_at": study_guard["seg2_unlocked_at"],
        "backtest_window": f"{IN_SAMPLE_START_DATE}..{IN_SAMPLE_MAX_DATE}",
        "im_era_window": f"{IM_ERA_START_DATE}..{IN_SAMPLE_MAX_DATE}",
    }

    payload: dict[str, Any] = {
        "hypothesis": "H31b",
        "study_guard": compact_guard,
        "mv_h50_selected_signals": mv_h50_selected,
        "runs": rows,
        "a5_h2_pairs": a5_h2_pairs,
        "dual_3_5_bucket_attribution": dual_bucket_results,
        "pr254_closure": pr254_closure,
        "redteam_summary": {
            "triggered_count": len(triggered),
            "triggered_keys": [r["key"] for r in triggered],
            "audits": redteam_results,
        },
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {out_json} (runs={len(rows)}, new={len(non_base)}, baselines={len(rows)-len(non_base)})")
    print("MV h=50 selected:", mv_h50_selected)
    print("Red-Team triggers:", json.dumps([f"{r['key']}@{r['bt']}" for r in triggered], ensure_ascii=False))
    return payload


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Study 24 H31b CSI800 3-leg & IM runner/analyzer.")
    p.add_argument("--study", type=int, default=DEFAULT_STUDY)
    p.add_argument("--max-workers", type=int, default=DEFAULT_MAX_WORKERS)
    p.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    p.add_argument("--registry", type=Path, default=default_registry_path())
    p.add_argument("--idx-csv", type=Path, default=None)
    p.add_argument("--pit-csv", type=Path, default=None)
    p.add_argument("--out-json", type=Path, default=None)
    p.add_argument("--submit-primary", action="store_true")
    p.add_argument("--submit-mv-h50", action="store_true")
    p.add_argument("--mv-h50-signals", type=str, default=None, help="Comma-separated override (2 signals).")
    p.add_argument("--submit-redteam", action="store_true")
    p.add_argument("--rt-key", action="append", default=[])
    p.add_argument("--analyze", action="store_true")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    validate_study_guard_payload(fetch_study_json(args.study), args.study)

    if args.submit_primary:
        jobs = [
            (s["key"], build_h31b_backtest_command(study=args.study, spec=s))
            for s in PRIMARY_SPECS
        ]
        submit_jobs_parallel(
            jobs,
            section="runs",
            registry_path=args.registry,
            max_workers=args.max_workers,
        )

    if args.submit_mv_h50:
        runs_map, _ = _resolve_maps(args.registry)
        if args.mv_h50_signals:
            chosen = [x.strip() for x in args.mv_h50_signals.split(",") if x.strip()]
            if len(chosen) != 2 or any(s not in MV_H50_CANDIDATE_SPECS for s in chosen):
                raise ValueError(f"Invalid --mv-h50-signals: {chosen}")
        else:
            mv40_rows: list[dict[str, Any]] = []
            for sig in ("P3_eq", "P1_all", "H3_flow", "H3_all"):
                k = f"mv_h40_k80__{sig.lower()}"
                if k not in runs_map:
                    raise RuntimeError(f"Missing MV h=40 run {k}; run --submit-primary first")
                show_p = fetch_show(runs_map[k], args.study)
                m = show_p["summary"]["metrics"]
                yearly = {str(y["year"]): float(y["total_return"]) for y in m.get("yearly", [])}
                pos_y = sum(1 for v in yearly.values() if v > 0.0)
                mv40_rows.append(
                    {
                        "signal": sig,
                        "bt": runs_map[k],
                        "cagr_pct": round(float(m["cagr"]) * 100.0, 2),
                        "mdd_pct": round(float(m["max_drawdown"]) * 100.0, 2),
                        "sharpe": round(float(m["sharpe"]), 3),
                        "calmar": round(float(m["calmar"]), 3),
                        "pos_years": f"{pos_y}/{len(yearly)}",
                    }
                )
            print("MV h=40 scores:", json.dumps(mv40_rows, ensure_ascii=False))
            chosen = select_top2_mv_h40_signals(mv40_rows)
        print("Selected MV h=50 signals:", chosen)
        jobs = [
            (
                MV_H50_CANDIDATE_SPECS[sig]["key"],
                build_h31b_backtest_command(study=args.study, spec=MV_H50_CANDIDATE_SPECS[sig]),
            )
            for sig in chosen
        ]
        submit_jobs_parallel(
            jobs,
            section="runs",
            registry_path=args.registry,
            max_workers=min(args.max_workers, 2),
        )

    if args.submit_redteam:
        if not args.rt_key:
            raise ValueError("--submit-redteam requires --rt-key <key>")
        runs_map, _ = _resolve_maps(args.registry)
        for rk in args.rt_key:
            if rk not in runs_map:
                raise RuntimeError(f"Unknown --rt-key {rk}; missing center run")
            jobs, fixed = build_redteam_jobs(args.study, rk, runs_map[rk])
            print(f"[redteam] key={rk}, center 100m_r1=BT#{fixed['100m_r1']}")
            submit_jobs_parallel(
                jobs,
                section="redteam",
                registry_path=args.registry,
                max_workers=args.max_workers,
            )

    if args.analyze or not (args.submit_primary or args.submit_mv_h50 or args.submit_redteam):
        out_path = args.out_json or (default_cache_root() / "h31b_results.json")
        run_analysis(
            study=args.study,
            export_base=args.export_base,
            registry_path=args.registry,
            idx_csv=args.idx_csv,
            pit_csv=args.pit_csv,
            out_json=out_path,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
