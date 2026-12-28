"""End-to-end runner and reproducible analyzer for Study 24 H32 (IH+IF+IC+IM 4-futures hedge).

Features:
  - Strict Study 24 OOS guard (`current_segment_seq == 1`, `Seg2 == LOCKED`),
    backtests strictly `2019-01-02..2024-12-31`, local PIT `index_weight` strictly `2018..2024`.
  - Uses independent strategy `ridgeford_abs_v2_4fut` (`strategy_id = 25, build_id = 59`),
    leaving `ridgeford_abs_v2_pre` (`strategy_id = 24, build_id = 58`) untouched.
  - G0 hard regression gate vs `BT#2365` (`<= 0.01 bps` CAGR / MaxDD / final equity delta).
  - Exact 4-product futures multipliers (`IH/IF = 300`, `IC/IM = 200`), exact per-product
    daily MTM, unbiased open-exec theoretical spot short PnL, basis+roll drag (`%/yr` on
    total equity and `%/yr per 100% short`), and 4-product `924` EOD peak margin audit.
  - Dual-window reporting (`2019-01-02..2024-12-31` and IM era `2022-07-22..2024-12-31`).
  - PIT 5-bucket (`B_50 / B_300_ex50 / B_500 / B_1000 / B_other`) pure-stock vs hedged
    net contribution ledger closed strictly (`<= 0.05w`) to telemetry `stock_net_wan`.
  - Conditional 8-cell Red-Team stress suite + PR #254 trade-level Delta-NAV closure.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_h32_4fut_im_ih_hedge.py --study 24 --submit-g0

    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_h32_4fut_im_ih_hedge.py --study 24 --submit-matrix

    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_h32_4fut_im_ih_hedge.py --study 24 --analyze \\
        --out-json docs/experiments/v2-h32-4fut-im-ih-hedging-results.json
"""

from __future__ import annotations

import argparse
import bisect
import concurrent.futures
import json
import math
import os
import re
import subprocess
import sys
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_m15_hotswap import compute_exact_pnl_identity
from analyze_v2_stage1bc import (
    extract_run_record,
    fetch_logs,
    fetch_show,
    parse_v2_logs,
)
from v2_m2_intake_pipeline import (
    assert_pnl_identity_closed,
    fetch_study_json,
    validate_study_guard_payload,
)
from v2_redteam_stress_suite import (
    DEFAULT_EXPORT_BASE,
    IN_SAMPLE_MAX_DATE,
    OOS_CUTOFF,
    assert_oos_clean,
    default_cache_root,
    ensure_export,
    load_export_bundle,
)

# ---------------------------------------------------------------------------
# Constants & Experiment Matrix
# ---------------------------------------------------------------------------
DEFAULT_STUDY = 24
DEFAULT_MAX_WORKERS = 5
STRATEGY_4FUT = "ridgeford_abs_v2_4fut"
BUILD_ID_4FUT = 59
IN_SAMPLE_START_DATE = "2019-01-02"
IM_ERA_START_DATE = "2022-07-22"
MICROCAP_2M_START = "2024-01-02"
MICROCAP_2M_END = "2024-02-29"
MICROCAP_PEAK_END = "2024-02-08"
WINDOW_924_START = "2024-09-18"
WINDOW_924_END = "2024-10-08"
INITIAL_MARGIN_RATE = 0.12
MAINT_MARGIN_RATE = 0.08
TRADING_DAYS_PER_YEAR = 252.0
RISK_FREE_RATE = 0.02

REGISTRY_FILENAME = "h32_run_registry.json"
IDX_4_CACHE_FILENAME = "idx_4_50_300_500_1000_2018_2024.csv"
PIT_5_CACHE_FILENAME = "pit_constituents_50_300_500_1000_2018_2024.csv"
DEFAULT_TUSHARE_INDEX_WEIGHT_ROOT = Path(
    os.environ.get("RIDGEFORD_TUSHARE_INDEX_WEIGHT_ROOT", "data/raw/tushare/index_weight")
)

PRODUCTS: tuple[str, ...] = ("IH", "IF", "IC", "IM")
PROD_TO_INDEX: dict[str, str] = {
    "IH": "000016.SH",
    "IF": "000300.SH",
    "IC": "000905.SH",
    "IM": "000852.SH",
}
PROD_TO_MULT: dict[str, float] = {
    "IH": 300.0,
    "IF": 300.0,
    "IC": 200.0,
    "IM": 200.0,
}
BUCKETS_5: tuple[str, ...] = ("50", "300_ex50", "500", "1000", "other")
BUCKET_LABELS_5: dict[str, str] = {
    "50": "上证50",
    "300_ex50": "沪深300非50",
    "500": "中证500",
    "1000": "中证1000",
    "other": "非1800小票",
}
BUCKET_TO_PROD: dict[str, str | None] = {
    "50": "IH",
    "300_ex50": "IF",
    "500": "IC",
    "1000": "IM",
    "other": None,
}
SPLIT_CASH_BANDS: dict[str, tuple[float, int, int, int]] = {
    "85/15": (0.85, 1250, 1500, 1900),
    "80/20": (0.80, 1600, 2000, 2500),
}
REDTEAM_CELL_ORDER: tuple[str, ...] = (
    "50m_r1",
    "100m_r1",
    "200m_r1",
    "200m_r3a",
    "300m_r3a",
    "100m_25bps_r1",
    "100m_3t_r1",
    "worst_200m_25bps_3t_r3a",
)

BASELINE_SPECS: list[dict[str, Any]] = [
    {
        "key": "baseline__bt2365",
        "bt": 2365,
        "group": "baseline",
        "signals": "68490/66308",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": None,
        "wb": 60,
        "wc": 0,
        "enable_ih": 0,
        "enable_im": 0,
        "pre_im_cap_mode": 0,
        "u_sat": 35,
        "h": 80,
        "split": "85/15",
        "is_baseline": True,
        "label": "基线 BT#2365 (CM IF+IC U35 h80 85/15)",
    },
    {
        "key": "baseline__bt2332",
        "bt": 2332,
        "group": "baseline",
        "signals": "68490/66308",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": None,
        "wb": 60,
        "wc": 0,
        "enable_ih": 0,
        "enable_im": 0,
        "pre_im_cap_mode": 0,
        "u_sat": -1,
        "h": 50,
        "split": "85/15",
        "is_baseline": True,
        "label": "基线 BT#2332 (SHRUNK_MINVAR h50 85/15)",
    },
]


def _make_spec(
    key: str,
    group: str,
    enable_ih: int,
    enable_im: int,
    pre_im_cap_mode: int,
    u_sat: int,
    h: int,
    split: str,
    *,
    alpha: int = 68490,
    alpha_b: int = 66308,
    alpha_c: int | None = None,
    wb: int = 60,
    wc: int = 0,
    label: str | None = None,
) -> dict[str, Any]:
    sig_str = f"{alpha}/{alpha_b}/{alpha_c}" if alpha_c is not None else f"{alpha}/{alpha_b}"
    return {
        "key": key,
        "group": group,
        "signals": sig_str,
        "alpha": alpha,
        "alpha_b": alpha_b,
        "alpha_c": alpha_c,
        "wb": wb,
        "wc": wc,
        "enable_ih": enable_ih,
        "enable_im": enable_im,
        "pre_im_cap_mode": pre_im_cap_mode,
        "u_sat": u_sat,
        "h": h,
        "split": split,
        "is_baseline": False,
        "label": label or key,
    }


G0_SPEC: dict[str, Any] = _make_spec(
    "g0_align_bt2365",
    "G0",
    0,
    0,
    0,
    35,
    80,
    "85/15",
    label="G0 零回归对齐 BT#2365",
)

MATRIX_SPECS: list[dict[str, Any]] = [
    # +IH ablation (IH + IF + IC)
    _make_spec("ih_only_u35_h80_8515", "IH", 1, 0, 0, 35, 80, "85/15", label="+IH 单变量消融 U35 h80 85/15"),
    # +IM ablation (IF + IC + IM), pre_im_cap_mode=0, U_sat=20
    _make_spec("im_only_m0_u20_h70_8515", "IM_M0_U20", 0, 1, 0, 20, 70, "85/15", label="+IM m0 U20 h70 85/15"),
    _make_spec("im_only_m0_u20_h70_8020", "IM_M0_U20", 0, 1, 0, 20, 70, "80/20", label="+IM m0 U20 h70 80/20"),
    _make_spec("im_only_m0_u20_h80_8515", "IM_M0_U20", 0, 1, 0, 20, 80, "85/15", label="+IM m0 U20 h80 85/15"),
    _make_spec("im_only_m0_u20_h80_8020", "IM_M0_U20", 0, 1, 0, 20, 80, "80/20", label="+IM m0 U20 h80 80/20"),
    # +IM ablation (IF + IC + IM), pre_im_cap_mode=0, U_sat=35
    _make_spec("im_only_m0_u35_h70_8515", "IM_M0_U35", 0, 1, 0, 35, 70, "85/15", label="+IM m0 U35 h70 85/15"),
    _make_spec("im_only_m0_u35_h70_8020", "IM_M0_U35", 0, 1, 0, 35, 70, "80/20", label="+IM m0 U35 h70 80/20"),
    _make_spec("im_only_m0_u35_h80_8515", "IM_M0_U35", 0, 1, 0, 35, 80, "85/15", label="+IM m0 U35 h80 85/15"),
    _make_spec("im_only_m0_u35_h80_8020", "IM_M0_U35", 0, 1, 0, 35, 80, "80/20", label="+IM m0 U35 h80 80/20"),
    # +IM ablation (IF + IC + IM), pre_im_cap_mode=1 (uniform non-1800 cap)
    _make_spec("im_only_m1_u20_h80_8020", "IM_M1_U20", 0, 1, 1, 20, 80, "80/20", label="+IM m1 U20 h80 80/20"),
    # Full 4-futures (IH + IF + IC + IM)
    _make_spec("f4_m0_u20_h70_8515", "F4_M0_U20", 1, 1, 0, 20, 70, "85/15", label="4品种 m0 U20 h70 85/15"),
    _make_spec("f4_m0_u20_h70_8020", "F4_M0_U20", 1, 1, 0, 20, 70, "80/20", label="4品种 m0 U20 h70 80/20"),
    _make_spec("f4_m0_u20_h80_8515", "F4_M0_U20", 1, 1, 0, 20, 80, "85/15", label="4品种 m0 U20 h80 85/15"),
    _make_spec("f4_m0_u20_h80_8020", "F4_M0_U20", 1, 1, 0, 20, 80, "80/20", label="4品种 m0 U20 h80 80/20"),
    _make_spec("f4_m0_u0_h80_8020", "F4_M0_U0", 1, 1, 0, 0, 80, "80/20", label="4品种 纯1800 m0 U0 h80 80/20"),
    # 3-leg probe
    _make_spec(
        "f4_3leg_m0_u20_h80_8020",
        "F4_3LEG",
        1,
        1,
        0,
        20,
        80,
        "80/20",
        alpha=68490,
        alpha_b=66308,
        alpha_c=70808,
        wb=45,
        wc=25,
        label="4品种 3腿(30/45/25) m0 U20 h80 80/20",
    ),
]

ALL_H32_SPECS: dict[str, dict[str, Any]] = {s["key"]: s for s in [G0_SPEC, *MATRIX_SPECS]}

# Backfilled after execution so `--analyze` reproduces offline with zero reruns.
FROZEN_BT_IDS: dict[str, int] = {
    "g0_align_bt2365": 2412,
    "im_only_m0_u20_h70_8515": 2413,
    "im_only_m0_u20_h80_8020": 2414,
    "im_only_m0_u20_h80_8515": 2415,
    "ih_only_u35_h80_8515": 2416,
    "im_only_m0_u20_h70_8020": 2417,
    "im_only_m0_u35_h70_8020": 2418,
    "im_only_m0_u35_h80_8515": 2419,
    "im_only_m0_u35_h80_8020": 2420,
    "im_only_m0_u35_h70_8515": 2421,
    "f4_m0_u20_h70_8515": 2422,
    "im_only_m1_u20_h80_8020": 2423,
    "f4_m0_u20_h70_8020": 2424,
    "f4_m0_u20_h80_8515": 2425,
    "f4_3leg_m0_u20_h80_8020": 2426,
    "f4_m0_u0_h80_8020": 2427,
    "f4_m0_u20_h80_8020": 2428,
}
FROZEN_PR254_AUDIT_BTS: tuple[int, ...] = (2412, 2416, 2420, 2421, 2425, 2427, 2428)
FROZEN_REDTEAM_GRIDS: dict[str, dict[str, int]] = {}


# ---------------------------------------------------------------------------
# Pure Helpers: Multipliers, CLI Builders, Telemetry & Gate Checks
# ---------------------------------------------------------------------------
def fut_prod_from_symbol(sec_id: str) -> str:
    prefix = str(sec_id)[:2].upper()
    if prefix not in PROD_TO_MULT:
        raise ValueError(f"Unsupported futures symbol prefix for 4-fut accounting: {sec_id}")
    return prefix


def fut_mult_4prod(sec_id: str) -> float:
    return PROD_TO_MULT[fut_prod_from_symbol(sec_id)]


def build_h32_backtest_command(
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
    build_id: int = BUILD_ID_4FUT,
    tags: list[str] | None = None,
    wait_timeout_secs: int = 1800,
) -> list[str]:
    """Construct exact `qsuite backtest run` command for `ridgeford_abs_v2_4fut`."""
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
        STRATEGY_4FUT,
        "--build-id",
        str(build_id),
        "--name",
        run_name or f"h32_{spec['key']}",
        "--factor",
        f"alpha={spec['alpha']}",
        "--factor",
        f"alpha_b={spec['alpha_b']}",
    ]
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
    for tag in tags or ["v2_h32_4fut", spec["group"].lower()]:
        cmd.extend(["--tag", tag])

    params: dict[str, str] = {
        "alpha_b_weight_pct": str(spec["wb"]),
        "alpha_c_weight_pct": str(spec["wc"]),
        "beta_prior_shrink_pct": "25",
        "beta_window_days": "120",
        "cap_balance_mode": "NONE",
        "dd_guard_enabled": "false",
        "enable_ih": str(spec["enable_ih"]),
        "enable_im": str(spec["enable_im"]),
        "fut_max_share_bps": str(fmax_bps),
        "fut_min_share_bps": str(fmin_bps),
        "fut_target_share_bps": str(ftgt_bps),
        "hedge_mode": "CONSTITUENT_MATCHED",
        "hedge_ratio_pct": str(spec["h"]),
        "hold_buffer_k": "350",
        "max_sector_pct": "20",
        "max_single_weight_bps": "300",
        "min_avg_amount_wan": "3000",
        "min_circ_cap_yi": "20",
        "pre_im_cap_mode": str(spec["pre_im_cap_mode"]),
        "rebalance_days": "5",
        "risk_tier": "CUSTOM",
        "roll_lead_days": str(roll_lead_days),
        "roll_policy": str(roll_policy),
        "roll_split_days": str(roll_split_days),
        "satellite_max_pct": str(spec["u_sat"]),
        "top_k": "120",
        "vol_ortho_lambda_pct": "0",
        "vol_ortho_window": "20",
        "weight_mode": "EQUAL",
    }
    for k, v in sorted(params.items()):
        cmd.extend(["--param", f"{k}={v}"])
    return cmd


def _parse_float(pattern: str, text: str) -> float | None:
    m = re.search(pattern, text)
    return float(m.group(1)) if m else None


def _parse_int(pattern: str, text: str) -> int | None:
    m = re.search(pattern, text)
    return int(m.group(1)) if m else None


def parse_4fut_logs(log_text: str) -> dict[str, Any]:
    """Parse both legacy `v2_pre_*` and new `v2_4fut_*` telemetry lines."""
    legacy = parse_v2_logs(log_text)
    lines = {
        tag: ""
        for tag in ("buckets_eod", "hedge", "rolls", "pnl_exact")
    }
    for line in log_text.splitlines():
        for tag in lines:
            if f"v2_4fut_{tag}:" in line:
                lines[tag] = line
                break

    b_line = lines["buckets_eod"]
    h_line = lines["hedge"]
    r_line = lines["rolls"]
    p_line = lines["pnl_exact"]

    rolls_4: dict[str, dict[str, Any]] = {}
    for p in PRODUCTS:
        pl = p.lower()
        m = re.search(
            rf"{pl}_rolls=(\d+)/d0=(\d+)/td=([+-]?\d+(?:\.\d+)?)/vs=([+-]?\d+(?:\.\d+)?)%",
            r_line,
        )
        if m:
            rolls_4[p] = {
                "rolls": int(m.group(1)),
                "d0": int(m.group(2)),
                "mean_td": float(m.group(3)),
                "vol_share_pct": float(m.group(4)),
            }

    return {
        "legacy": {k: v for k, v in legacy.__dict__.items()},
        "buckets_eod": {
            "days": _parse_int(r"days=(\d+)", b_line),
            "w_50_pct": _parse_float(r"w_50=([+-]?\d+(?:\.\d+)?)%", b_line),
            "w_300_ex50_pct": _parse_float(r"w_300_ex50=([+-]?\d+(?:\.\d+)?)%", b_line),
            "w_500_pct": _parse_float(r"w_500=([+-]?\d+(?:\.\d+)?)%", b_line),
            "w_1000_pct": _parse_float(r"w_1000=([+-]?\d+(?:\.\d+)?)%", b_line),
            "w_other_pct": _parse_float(r"w_other=([+-]?\d+(?:\.\d+)?)%", b_line),
        }
        if b_line
        else None,
        "hedge_4fut": {
            "im_tradable_days": _parse_int(r"im_tradable_days=(\d+)", h_line),
            "mean_pct": {p: _parse_float(rf"mean_{p.lower()}=([+-]?\d+(?:\.\d+)?)%", h_line) for p in PRODUCTS},
            "mean_lots": {p: _parse_float(rf"lots_{p.lower()}=([+-]?\d+(?:\.\d+)?)", h_line) for p in PRODUCTS},
            "share_pct": {p: _parse_float(rf"share_{p.lower()}=([+-]?\d+(?:\.\d+)?)%", h_line) for p in PRODUCTS},
            "mean_beta": {p: _parse_float(rf"b_{p.lower()}=([+-]?\d+(?:\.\d+)?)", h_line) for p in PRODUCTS},
        }
        if h_line
        else None,
        "rolls_4fut": rolls_4 or None,
        "pnl_4fut": {
            "fut_wan": {p: _parse_float(rf"fut_{p.lower()}_wan=([+-]?\d+(?:\.\d+)?)", p_line) for p in PRODUCTS},
            "spot_wan": {p: _parse_float(rf"spot_{p.lower()}_wan=([+-]?\d+(?:\.\d+)?)", p_line) for p in PRODUCTS},
            "drag_wan": {p: _parse_float(rf"drag_{p.lower()}_wan=([+-]?\d+(?:\.\d+)?)", p_line) for p in PRODUCTS},
            "ann_drag_eq_pct": {
                p: _parse_float(rf"ann_drag_{p.lower()}_pct=([+-]?\d+(?:\.\d+)?)%", p_line)
                for p in PRODUCTS
            },
            "short_drag_pct": {
                p: _parse_float(rf"short_drag_{p.lower()}_pct=([+-]?\d+(?:\.\d+)?)%", p_line)
                for p in PRODUCTS
            },
        }
        if p_line
        else None,
    }


def check_g0_parity(
    g0_summary: dict[str, Any],
    base_summary: dict[str, Any],
    *,
    tol_bps: float = 0.01,
) -> dict[str, Any]:
    """Verify G0 parity against `BT#2365` within `tol_bps` (default 0.01 bps = 1e-6)."""
    tol = tol_bps * 1e-4
    g0_m = g0_summary["metrics"]
    b_m = base_summary["metrics"]
    g0_cagr = float(g0_m["cagr"])
    b_cagr = float(b_m["cagr"])
    g0_mdd = float(g0_m["max_drawdown"])
    b_mdd = float(b_m["max_drawdown"])
    g0_eq = float(g0_summary["final_equity"])
    b_eq = float(base_summary["final_equity"])
    init_cash = float(base_summary["config"]["initial_cash"])

    cagr_diff_bps = abs(g0_cagr - b_cagr) * 1e4
    mdd_diff_bps = abs(g0_mdd - b_mdd) * 1e4
    eq_diff_bps = abs(g0_eq - b_eq) / init_cash * 1e4
    passed = (
        abs(g0_cagr - b_cagr) <= tol
        and abs(g0_mdd - b_mdd) <= tol
        and abs(g0_eq - b_eq) / init_cash <= tol
    )
    return {
        "passed": passed,
        "tol_bps": tol_bps,
        "g0_cagr_pct": round(g0_cagr * 100.0, 6),
        "base_cagr_pct": round(b_cagr * 100.0, 6),
        "cagr_diff_bps": round(cagr_diff_bps, 6),
        "g0_mdd_pct": round(g0_mdd * 100.0, 6),
        "base_mdd_pct": round(b_mdd * 100.0, 6),
        "mdd_diff_bps": round(mdd_diff_bps, 6),
        "g0_final_equity": round(g0_eq, 4),
        "base_final_equity": round(b_eq, 4),
        "eq_diff_yuan": round(g0_eq - b_eq, 4),
        "eq_diff_bps": round(eq_diff_bps, 6),
    }


def evaluate_h32_redteam_trigger(row: dict[str, Any]) -> dict[str, Any]:
    """Conditional Red-Team trigger from H32 specification."""
    if row.get("is_baseline"):
        return {"beats_bt2365": False, "near_target": False, "triggered": False, "reasons": []}
    fm = row["full"]
    cagr = float(fm["cagr_pct"])
    mdd = float(fm["mdd_pct"])
    sharpe = float(fm["sharpe"])
    pos_ok = fm["pos_years"] == "6/6"
    beats_2365 = cagr > 12.5 and mdd <= 9.5 and pos_ok
    near_target = cagr >= 13.8 or sharpe >= 1.12
    reasons: list[str] = []
    if beats_2365:
        reasons.append("beats_bt2365 (CAGR>12.5, MDD<=9.5, 6/6)")
    if near_target:
        reasons.append("near_14pct_or_sharpe_1.15 (CAGR>=13.8 or Sharpe>=1.12)")
    return {
        "beats_bt2365": beats_2365,
        "near_target": near_target,
        "triggered": bool(reasons),
        "reasons": reasons,
    }


def compute_window_metrics_from_curve(
    equity_curve: list[dict[str, Any]],
    *,
    start: str,
    end: str,
    rf: float = RISK_FREE_RATE,
) -> dict[str, Any]:
    """Compute CAGR / MaxDD / Sharpe / Sortino / Calmar / yearly returns on [start, end]."""
    if start >= OOS_CUTOFF or end >= OOS_CUTOFF:
        raise AssertionError(f"OOS FIREWALL VIOLATION: window {start}..{end}")
    sub = [r for r in equity_curve if start <= str(r["trade_date"])[:10] <= end]
    if not sub:
        raise ValueError(f"Empty equity_curve slice for {start}..{end}")
    assert_oos_clean([r["trade_date"] for r in sub], f"curve_slice:{start}..{end}")

    dates = [str(r["trade_date"])[:10] for r in sub]
    rets = np.array([float(r["daily_return"]) for r in sub], dtype=float)
    nav = np.cumprod(1.0 + rets)
    n_days = len(sub)
    years = n_days / TRADING_DAYS_PER_YEAR
    tot_ret = float(nav[-1] - 1.0)
    cagr = float(math.pow(float(nav[-1]), 1.0 / years) - 1.0) if nav[-1] > 0 else -1.0

    # Peak-to-trough including initial anchor 1.0 before first day of window
    nav_with_anchor = np.concatenate(([1.0], nav))
    peak = np.maximum.accumulate(nav_with_anchor)
    dd_arr = 1.0 - nav_with_anchor / peak
    trough_i = int(np.argmax(dd_arr))
    mdd = float(dd_arr[trough_i])
    peak_i = int(np.argmax(nav_with_anchor[: trough_i + 1])) if trough_i > 0 else 0
    peak_val = nav_with_anchor[peak_i]
    rec_date: str | None = None
    rec_tdays: int | None = None
    for j in range(trough_i + 1, len(nav_with_anchor)):
        if nav_with_anchor[j] >= peak_val:
            rec_date = dates[j - 1]
            rec_tdays = j - trough_i
            break
    peak_date = dates[max(0, peak_i - 1)] if peak_i > 0 else dates[0]
    trough_date = dates[max(0, trough_i - 1)]

    rf_d = rf / TRADING_DAYS_PER_YEAR
    excess = rets - rf_d
    std = float(np.std(excess, ddof=1)) if n_days > 1 else 0.0
    sharpe = float(np.mean(excess) / std * math.sqrt(TRADING_DAYS_PER_YEAR)) if std > 1e-12 else 0.0
    vol = float(np.std(rets, ddof=1) * math.sqrt(TRADING_DAYS_PER_YEAR)) if n_days > 1 else 0.0
    calmar = float(cagr / mdd) if mdd > 1e-12 else 0.0

    yearly: dict[str, float] = {}
    years_seen = sorted({d[:4] for d in dates})
    for yr in years_seen:
        yr_rets = [float(r["daily_return"]) for r in sub if str(r["trade_date"]).startswith(yr)]
        if yr_rets:
            y_val = float(np.prod(1.0 + np.array(yr_rets, dtype=float)) - 1.0) * 100.0
            key = f"{yr}H2" if (yr == "2022" and start > "2022-01-10") else yr
            yearly[key] = round(y_val, 2)

    return {
        "start": dates[0],
        "end": dates[-1],
        "days": n_days,
        "total_return_pct": round(tot_ret * 100.0, 2),
        "cagr_pct": round(cagr * 100.0, 2),
        "mdd_pct": round(mdd * 100.0, 2),
        "peak_date": peak_date,
        "trough_date": trough_date,
        "recovery_date": rec_date,
        "recovery_tdays": rec_tdays,
        "vol_pct": round(vol * 100.0, 2),
        "sharpe": round(sharpe, 3),
        "calmar": round(calmar, 3),
        "yearly_pct": yearly,
    }


def compute_window_ret_mdd(
    equity_curve: list[dict[str, Any]],
    start: str,
    end: str,
) -> dict[str, Any]:
    if start >= OOS_CUTOFF or end >= OOS_CUTOFF:
        raise AssertionError(f"OOS FIREWALL VIOLATION: {start}..{end}")
    sub = [r for r in equity_curve if start <= str(r["trade_date"])[:10] <= end]
    if not sub:
        return {"start": start, "end": end, "days": 0, "ret_pct": 0.0, "mdd_pct": 0.0}
    nav = 1.0
    peak = 1.0
    mdd = 0.0
    for r in sub:
        nav *= 1.0 + float(r["daily_return"])
        peak = max(peak, nav)
        dd = 1.0 - nav / peak if peak > 0.0 else 0.0
        mdd = max(mdd, dd)
    return {
        "start": str(sub[0]["trade_date"])[:10],
        "end": str(sub[-1]["trade_date"])[:10],
        "days": len(sub),
        "ret_pct": round((nav - 1.0) * 100.0, 2),
        "mdd_pct": round(mdd * 100.0, 2),
    }


# ---------------------------------------------------------------------------
# Local Data Loaders: 4-Index OHLC (qsuite data index) & TI600 PIT 5-Bucket
# ---------------------------------------------------------------------------
def load_or_fetch_4_index_bars(study: int, cli_idx_csv: Path | None = None) -> pd.DataFrame:
    path = cli_idx_csv or (default_cache_root() / IDX_4_CACHE_FILENAME)
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "qsuite",
                "data",
                "index",
                "--study",
                str(study),
                "--symbols",
                ",".join(PROD_TO_INDEX.values()),
                "--start",
                "2018-12-01",
                "--end",
                IN_SAMPLE_MAX_DATE,
                "--format",
                "csv",
                "--out",
                str(path),
                "--force",
                "--json",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    df = pd.read_csv(path)
    df["trade_date"] = df["trade_date"].astype(str).str[:10]
    assert_oos_clean(df["trade_date"], f"idx_4:{path.name}")
    got = set(df["index_id"].astype(str).unique())
    missing = set(PROD_TO_INDEX.values()) - got
    if missing:
        raise RuntimeError(f"4-index OHLC missing indices: {sorted(missing)}")
    return df


def load_or_build_pit_5bucket_constituents(
    cli_pit_csv: Path | None = None,
) -> tuple[pd.DataFrame, str]:
    """Load strictly in-sample (2018..2024) PIT constituent snapshots for 50/300/500/1000."""
    cache_path = default_cache_root() / PIT_5_CACHE_FILENAME
    explicit = cli_pit_csv
    if explicit is not None and explicit.is_file():
        df = pd.read_csv(explicit)
        assert_oos_clean(df["update_date"], f"pit5:{explicit.name}")
        return df, f"explicit_csv:{explicit.name}"
    if cache_path.is_file():
        df = pd.read_csv(cache_path)
        assert_oos_clean(df["update_date"], f"pit5_cache:{cache_path.name}")
        return df, f"out_of_repo_cache:{cache_path.name}"

    if not DEFAULT_TUSHARE_INDEX_WEIGHT_ROOT.is_dir():
        raise FileNotFoundError(
            f"Tushare index_weight root not found (set RIDGEFORD_TUSHARE_INDEX_WEIGHT_ROOT): {DEFAULT_TUSHARE_INDEX_WEIGHT_ROOT}"
        )

    rows: list[tuple[str, str, str]] = []
    for idx_code in PROD_TO_INDEX.values():
        idx_dir = DEFAULT_TUSHARE_INDEX_WEIGHT_ROOT / idx_code.replace(".", "_")
        for yr in range(2018, 2025):  # strictly 2018..2024 ONLY
            for p in sorted(idx_dir.glob(f"{yr}_p*.json")):
                if p.name.endswith(".meta.json"):
                    continue
                data = json.loads(p.read_text(encoding="utf-8"))
                fields = data["data"]["fields"]
                td_i = fields.index("trade_date")
                cc_i = fields.index("con_code")
                for r in data["data"]["items"]:
                    td = str(r[td_i])
                    td_iso = f"{td[:4]}-{td[4:6]}-{td[6:8]}" if len(td) == 8 else td[:10]
                    if td_iso <= IN_SAMPLE_MAX_DATE:
                        rows.append((td_iso, idx_code, str(r[cc_i])))

    df = (
        pd.DataFrame(rows, columns=["update_date", "index_code", "security_id"])
        .drop_duplicates()
        .sort_values(["index_code", "update_date", "security_id"])
        .reset_index(drop=True)
    )
    assert_oos_clean(df["update_date"], "tushare_index_weight_5bucket_2018_2024")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(cache_path, index=False)
    return df, "tushare_local_monthly_2018_2024"


# ---------------------------------------------------------------------------
# Exact 4-Product Futures Ledger, Basis+Roll Drag & 924 Margin Audit
# ---------------------------------------------------------------------------
def reconstruct_4fut_daily_ledger(
    exp: dict[str, Any],
    pos: pd.DataFrame,
    idx_df: pd.DataFrame,
) -> pd.DataFrame:
    """Reconstruct exact daily per-product futures PnL, spot short PnL, drag & margin.

    Uses true multipliers (`IH/IF = 300`, `IC/IM = 200`) and handles both `realized_pnl`
    and average-entry fallback seamlessly.
    """
    curve = exp["equity_curve"]
    dates = [str(r["trade_date"])[:10] for r in curve]
    assert_oos_clean(dates, "ledger:equity_curve")
    eq_map = {str(r["trade_date"])[:10]: float(r["total_equity"]) for r in curve}
    mu_map = {str(r["trade_date"])[:10]: float(r["margin_used"]) for r in curve}

    fut_pos_by_d: dict[str, dict[str, tuple[float, float, float]]] = defaultdict(dict)
    for row in pos.itertuples(index=False):
        sid = str(row.security_id)
        if not sid.endswith(".CCFX"):
            continue
        td = str(row.trade_date)[:10]
        fut_pos_by_d[td][sid] = (float(row.qty), float(row.close_price), float(row.avg_cost))

    fut_tr_by_d: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in exp.get("trades") or []:
        sid = str(t["security_id"])
        if sid.endswith(".CCFX"):
            fut_tr_by_d[str(t["trade_date"])[:10]].append(t)

    idx_by_p: dict[str, pd.DataFrame] = {}
    for p, idx_code in PROD_TO_INDEX.items():
        sub = idx_df[idx_df["index_id"] == idx_code].set_index("trade_date").reindex(dates)
        idx_by_p[p] = sub

    rows: list[dict[str, Any]] = []
    prev_lots_p = {p: 0.0 for p in PRODUCTS}

    for i, dt in enumerate(dates):
        pdt = dates[i - 1] if i > 0 else None
        prev_pos_d = fut_pos_by_d[pdt] if pdt is not None else {}
        cur_pos_d = fut_pos_by_d[dt]
        day_tr = fut_tr_by_d[dt]
        tr_by_sym: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for t in day_tr:
            tr_by_sym[str(t["security_id"])].append(t)

        all_syms = set(prev_pos_d) | set(cur_pos_d) | set(tr_by_sym)
        fut_pnl_p = {p: 0.0 for p in PRODUCTS}
        comm_p = {p: 0.0 for p in PRODUCTS}
        eod_lots_p = {p: 0.0 for p in PRODUCTS}
        eod_notional_p = {p: 0.0 for p in PRODUCTS}
        margin_used_4fut = 0.0

        for sym in all_syms:
            p = fut_prod_from_symbol(sym)
            mult = PROD_TO_MULT[p]
            pq, _, _ = prev_pos_d.get(sym, (0.0, 0.0, 0.0))
            pcp = prev_pos_d[sym][1] if sym in prev_pos_d else 0.0
            cq, ccp, _ = cur_pos_d.get(sym, (0.0, 0.0, 0.0))
            if cq < 0.0:
                short_l = -cq
                eod_lots_p[p] += short_l
                n_val = short_l * ccp * mult
                eod_notional_p[p] += n_val
                margin_used_4fut += n_val * INITIAL_MARGIN_RATE

            pnl_sym = pq * (ccp - pcp) * mult
            for t in tr_by_sym.get(sym, []):
                q = float(t["qty"])
                px = float(t["price"])
                c_val = float(t.get("commission", 0.0) or 0.0)
                dq = q if t["side"] == "Buy" else -q
                pnl_sym += dq * (ccp - px) * mult - c_val
                comm_p[p] += c_val
            fut_pnl_p[p] += pnl_sym

        row_out: dict[str, Any] = {
            "trade_date": dt,
            "total_equity": eq_map[dt],
            "curve_margin_used": mu_map[dt],
            "recon_margin_used": margin_used_4fut,
        }
        tot_fut = 0.0
        tot_spot = 0.0
        tot_drag = 0.0
        for p in PRODUCTS:
            idx_row = idx_by_p[p].iloc[i]
            pc = float(idx_row["pre_close"])
            op = float(idx_row["open"])
            cl = float(idx_row["close"])
            if pd.isna(pc) or pd.isna(op) or pd.isna(cl) or pc <= 0.0 or op <= 0.0:
                spot = 0.0
            else:
                mult = PROD_TO_MULT[p]
                spot = -(
                    prev_lots_p[p] * mult * (op - pc)
                    + eod_lots_p[p] * mult * (cl - op)
                )
            drag = fut_pnl_p[p] - spot
            row_out[f"lots_{p}"] = eod_lots_p[p]
            row_out[f"notional_{p}"] = eod_notional_p[p]
            row_out[f"fut_pnl_{p}"] = fut_pnl_p[p]
            row_out[f"spot_pnl_{p}"] = spot
            row_out[f"drag_{p}"] = drag
            row_out[f"comm_{p}"] = comm_p[p]
            tot_fut += fut_pnl_p[p]
            tot_spot += spot
            tot_drag += drag
            prev_lots_p[p] = eod_lots_p[p]

        row_out["fut_pnl_total"] = tot_fut
        row_out["spot_pnl_total"] = tot_spot
        row_out["drag_total"] = tot_drag
        rows.append(row_out)

    return pd.DataFrame(rows)


def summarize_4fut_drag_window(
    ledger_df: pd.DataFrame,
    *,
    start: str,
    end: str,
) -> dict[str, Any]:
    """Summarize exact per-product basis+roll drag over [start, end]."""
    sub = ledger_df[
        (ledger_df["trade_date"] >= start) & (ledger_df["trade_date"] <= end)
    ].copy()
    if sub.empty:
        return {"days": 0, "products": {}}
    days = len(sub)
    yrs = days / TRADING_DAYS_PER_YEAR
    mean_eq = float(sub["total_equity"].mean())
    out_p: dict[str, Any] = {}
    for p in PRODUCTS:
        fut_y = float(sub[f"fut_pnl_{p}"].sum())
        spot_y = float(sub[f"spot_pnl_{p}"].sum())
        drag_y = float(sub[f"drag_{p}"].sum())
        comm_y = float(sub[f"comm_{p}"].sum())
        mean_n = float(sub[f"notional_{p}"].mean())
        mean_l = float(sub[f"lots_{p}"].mean())
        active_days = int((sub[f"lots_{p}"] > 0.0).sum())
        short_ny = float(sub[f"notional_{p}"].sum()) / TRADING_DAYS_PER_YEAR
        out_p[p] = {
            "active_days": active_days,
            "mean_lots": round(mean_l, 2),
            "mean_notional_pct_eq": round((mean_n / mean_eq * 100.0) if mean_eq > 0 else 0.0, 2),
            "fut_wan": round(fut_y / 1e4, 2),
            "spot_wan": round(spot_y / 1e4, 2),
            "drag_wan": round(drag_y / 1e4, 2),
            "comm_wan": round(comm_y / 1e4, 2),
            "ann_drag_eq_pct": round((drag_y / (mean_eq * yrs) * 100.0) if mean_eq > 0 else 0.0, 3),
            "ann_drag_per_100pct_short_pct": (
                round((drag_y / short_ny * 100.0), 3) if short_ny > 1.0 else None
            ),
        }
    tot_drag_y = float(sub["drag_total"].sum())
    tot_short_ny = sum(float(sub[f"notional_{p}"].sum()) for p in PRODUCTS) / TRADING_DAYS_PER_YEAR
    tot_short_pct_eq = (
        sum(float(sub[f"notional_{p}"].mean()) for p in PRODUCTS) / mean_eq * 100.0
        if mean_eq > 0
        else 0.0
    )
    return {
        "start": str(sub["trade_date"].iloc[0]),
        "end": str(sub["trade_date"].iloc[-1]),
        "days": days,
        "years_252": round(yrs, 4),
        "mean_eq_wan": round(mean_eq / 1e4, 2),
        "total_short_pct_eq": round(tot_short_pct_eq, 2),
        "total_fut_wan": round(float(sub["fut_pnl_total"].sum()) / 1e4, 2),
        "total_spot_wan": round(float(sub["spot_pnl_total"].sum()) / 1e4, 2),
        "total_drag_wan": round(tot_drag_y / 1e4, 2),
        "total_ann_drag_eq_pct": round(
            (tot_drag_y / (mean_eq * yrs) * 100.0) if mean_eq > 0 else 0.0, 3
        ),
        "total_ann_drag_per_100pct_short_pct": (
            round(tot_drag_y / tot_short_ny * 100.0, 3) if tot_short_ny > 1.0 else None
        ),
        "products": out_p,
    }


def compute_4fut_924_squeeze_diagnostics(
    exp: dict[str, Any],
    pos: pd.DataFrame,
    ledger_df: pd.DataFrame,
) -> dict[str, Any]:
    """Exact 4-product 924 short-squeeze EOD peak margin & maintenance coverage audit."""
    s = exp["summary"]
    cfg = s.get("config") or {}
    subs = cfg.get("subportfolios") or []
    init_cash = float(s["initial_cash"])
    fut_init = float(subs[1]["initial_cash"]) if len(subs) >= 2 else init_cash * 0.20
    params = s.get("params") or {}
    tgt_bps = int(params.get("fut_target_share_bps", "-1"))
    min_bps = int(params.get("fut_min_share_bps", "-1"))
    max_bps = int(params.get("fut_max_share_bps", "-1"))
    if tgt_bps <= 0:
        tgt_bps = round((fut_init / init_cash) * 10_000)
    if min_bps <= 0:
        min_bps = max(500, tgt_bps - 500)
    if max_bps <= 0:
        max_bps = min(5000, tgt_bps + 500)

    dates = ledger_df["trade_date"].astype(str).tolist()
    stk_mv_s = (
        pos[~pos["security_id"].astype(str).str.endswith(".CCFX")]
        .groupby("trade_date")["market_value"]
        .sum()
        .reindex(dates, fill_value=0.0)
    )
    fut_pnl_cum = ledger_df["fut_pnl_total"].cumsum().to_numpy()
    tot_eq_arr = ledger_df["total_equity"].to_numpy()
    margin_arr = ledger_df["curve_margin_used"].to_numpy()
    stk_mv_arr = stk_mv_s.to_numpy()

    fut_eq = fut_init
    prev_cum = 0.0
    prev_tot_eq = init_cash
    prev_margin = 0.0
    prev_stk_mv = 0.0
    rows: list[dict[str, Any]] = []

    for i, dt in enumerate(dates):
        xf = 0.0
        open_mu = 0.0
        if i > 0:
            min_f = prev_tot_eq * (min_bps / 10_000.0)
            tgt_f = prev_tot_eq * (tgt_bps / 10_000.0)
            max_f = prev_tot_eq * (max_bps / 10_000.0)
            stk_avail = max(0.0, (prev_tot_eq - fut_eq) - prev_stk_mv)
            if fut_eq < min_f:
                need = tgt_f - fut_eq
                amt = min(need, stk_avail * 0.85)
                if amt >= 500_000.0:
                    xf = amt
            elif fut_eq > max_f:
                excess = fut_eq - tgt_f
                fut_avail = max(0.0, fut_eq - prev_margin)
                amt = min(excess, max(0.0, fut_avail - prev_margin))
                if amt >= 500_000.0:
                    xf = -amt
            fut_eq += xf
            open_mu = (prev_margin / fut_eq * 100.0) if fut_eq > 0 else 999.0

        day_pnl = float(fut_pnl_cum[i]) - prev_cum
        fut_eq += day_pnl
        prev_cum = float(fut_pnl_cum[i])

        cur_margin = float(margin_arr[i])
        eod_mu = (cur_margin / fut_eq * 100.0) if fut_eq > 0 else 999.0
        maint = cur_margin * (MAINT_MARGIN_RATE / INITIAL_MARGIN_RATE)
        maint_cov = (fut_eq / maint) if maint > 0 else 99.0
        free_cash_wan = (fut_eq - cur_margin) / 1e4
        rows.append(
            {
                "trade_date": dt,
                "fut_eq_wan": fut_eq / 1e4,
                "margin_used_wan": cur_margin / 1e4,
                "open_mu_pct": open_mu,
                "eod_mu_pct": eod_mu,
                "maint_cov_x": maint_cov,
                "free_cash_wan": free_cash_wan,
            }
        )
        prev_tot_eq = float(tot_eq_arr[i])
        prev_margin = cur_margin
        prev_stk_mv = float(stk_mv_arr[i])

    df_m = pd.DataFrame(rows)
    w924 = df_m[(df_m["trade_date"] >= WINDOW_924_START) & (df_m["trade_date"] <= WINDOW_924_END)]
    if w924.empty:
        w924 = df_m
    idx_peak = w924["eod_mu_pct"].idxmax()
    idx_cov = w924["maint_cov_x"].idxmin()
    return {
        "full_max_open_mu_pct": round(float(df_m["open_mu_pct"].max()), 2),
        "full_max_eod_mu_pct": round(float(df_m["eod_mu_pct"].max()), 2),
        "window_924": {
            "peak_eod_mu_pct": round(float(w924.loc[idx_peak, "eod_mu_pct"]), 2),
            "peak_eod_mu_date": str(w924.loc[idx_peak, "trade_date"]),
            "peak_open_mu_pct": round(float(w924["open_mu_pct"].max()), 2),
            "min_maint_cov_x": round(float(w924.loc[idx_cov, "maint_cov_x"]), 2),
            "min_maint_cov_date": str(w924.loc[idx_cov, "trade_date"]),
            "min_free_cash_wan": round(float(w924["free_cash_wan"].min()), 1),
        },
        "reconcile_margin_max_diff_yuan": round(
            float((ledger_df["curve_margin_used"] - ledger_df["recon_margin_used"]).abs().max()),
            2,
        ),
    }


# ---------------------------------------------------------------------------
# PIT 5-Bucket Pure-Stock Attribution & Net Hedged Contribution
# ---------------------------------------------------------------------------
def compute_five_bucket_attribution(
    bt_id: int,
    exp: dict[str, Any],
    pos: pd.DataFrame,
    rec: dict[str, Any],
    pit_df: pd.DataFrame,
    pit_source: str,
    ledger_df: pd.DataFrame,
    parsed_4fut: dict[str, Any],
) -> dict[str, Any]:
    """Decompose pure-stock leg into strict mutually exclusive PIT 5 buckets."""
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

    def get_5_sets(td: str) -> tuple[frozenset[str], frozenset[str], frozenset[str], frozenset[str]]:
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
        day_tot_pnl = 0.0
        for b in BUCKETS_5:
            bpnl = sum(v for s, v in pnl_sym.items() if classify(s) == b)
            day_tot_pnl += bpnl
            net_in = buy_amt_b[b] - sell_amt_b[b]
            denom = prev_mv_b[b] + net_in if prev_mv_b[b] == 0.0 else prev_mv_b[b] + 0.5 * net_in
            row_d[f"w_{b}"] = (cur_mv_b[b] / cur_mv_tot * 100.0) if cur_mv_tot > 0 else 0.0
            row_d[f"pnl_{b}"] = bpnl
            row_d[f"ret_{b}"] = (bpnl / denom) if denom > 1.0 else 0.0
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
            f"BT#{bt_id} 5-bucket stock PnL closure error {closure_err_wan:+.4f}w exceeds 0.05w"
        )

    def summarize_window(start: str, end: str) -> dict[str, Any]:
        sub_b = df_b[(df_b["trade_date"] >= start) & (df_b["trade_date"] <= end)]
        sub_l = ledger_df[(ledger_df["trade_date"] >= start) & (ledger_df["trade_date"] <= end)]
        yrs = len(sub_b) / TRADING_DAYS_PER_YEAR
        mean_eq = float(sub_b["total_equity"].mean())
        tot_stk_wan = float(sub_b["pnl_total"].sum()) / 1e4
        tot_nav = (1.0 + sub_b["ret_total"]).cumprod()
        tot_cagr = (math.pow(float(tot_nav.iloc[-1]), 1.0 / yrs) - 1.0) * 100.0 if tot_nav.iloc[-1] > 0 else -100.0

        # Check whether IH is active in this window (otherwise IF hedges 50 + 300_ex50)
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
                    if nav.iloc[-1] > 0 and w_pct > 0.01
                    else 0.0
                )
                prod = BUCKET_TO_PROD[b]
                if prod == "IH" and not ih_active:
                    paired_label = "merged_into_IF"
                    fut_w = 0.0
                    spot_w = 0.0
                    drag_w = 0.0
                elif prod is None:
                    paired_label = "none"
                    fut_w = 0.0
                    spot_w = 0.0
                    drag_w = 0.0
                else:
                    paired_label = prod
                    fut_w = float(sub_l[f"fut_pnl_{prod}"].sum()) / 1e4
                    spot_w = float(sub_l[f"spot_pnl_{prod}"].sum()) / 1e4
                    drag_w = float(sub_l[f"drag_{prod}"].sum()) / 1e4
            net_hedged_w = pnl_w + fut_w
            alpha_net_drag_w = pnl_w + drag_w
            rows_out.append(
                {
                    "bucket": b,
                    "label": "纯股合计" if b == "total" else BUCKET_LABELS_5[b],
                    "paired_prod": paired_label,
                    "mean_weight_pct": round(w_pct, 2),
                    "stock_pnl_wan": round(pnl_w, 2),
                    "pnl_share_pct": round((pnl_w / tot_stk_wan * 100.0) if abs(tot_stk_wan) > 1e-6 else 0.0, 2),
                    "standalone_cagr_pct": round(cagr_pct, 2),
                    "stock_ann_on_eq_pct": round((pnl_w * 1e4 / (mean_eq * yrs) * 100.0) if mean_eq > 0 else 0.0, 2),
                    "paired_fut_wan": round(fut_w, 2),
                    "paired_spot_wan": round(spot_w, 2),
                    "paired_drag_wan": round(drag_w, 2),
                    "paired_drag_eq_ann_pct": round((drag_w * 1e4 / (mean_eq * yrs) * 100.0) if mean_eq > 0 else 0.0, 3),
                    "net_hedged_wan": round(net_hedged_w, 2),
                    "net_hedged_eq_ann_pct": round((net_hedged_w * 1e4 / (mean_eq * yrs) * 100.0) if mean_eq > 0 else 0.0, 2),
                    "stock_plus_drag_wan": round(alpha_net_drag_w, 2),
                    "stock_plus_drag_eq_ann_pct": round((alpha_net_drag_w * 1e4 / (mean_eq * yrs) * 100.0) if mean_eq > 0 else 0.0, 2),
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

    rust_eod = parsed_4fut.get("buckets_eod")
    recon_eod_full = {b: round(float(df_b[f"w_{b}"].mean()), 2) for b in BUCKETS_5}
    return {
        "bt": int(bt_id),
        "pit_source": pit_source,
        "closure_err_wan": round(closure_err_wan, 4),
        "rust_eod_weights_pct": rust_eod,
        "recon_eod_weights_full_pct": recon_eod_full,
        "full": summarize_window(IN_SAMPLE_START_DATE, IN_SAMPLE_MAX_DATE),
        "im_era": summarize_window(IM_ERA_START_DATE, IN_SAMPLE_MAX_DATE),
    }


# ---------------------------------------------------------------------------
# Conditional 4-Product Red-Team Suite & PR #254 Closure
# ---------------------------------------------------------------------------
def audit_4fut_pr254_closure(
    bt_id: int,
    exp: dict[str, Any],
    pos: pd.DataFrame,
    ledger_df: pd.DataFrame,
) -> dict[str, Any]:
    """4-product trade-level realized_pnl & Delta-NAV closure (IH/IF=300, IC/IM=200).

    Matches QSuite PR #254 futures convention: `realized_pnl` on closing fills is net of
    allocated opening commission + closing commission, so total futures net PnL equals
    `sum(realized_pnl) + end_gross_unrealized - remaining_open_comm`.
    """
    fut_trades = [t for t in (exp.get("trades") or []) if str(t["security_id"]).endswith(".CCFX")]
    # sym -> (signed_qty, avg_px, open_comm_pool)
    pos_state: dict[str, tuple[float, float, float]] = {}
    max_diff_by_prod: dict[str, float] = {p: 0.0 for p in PRODUCTS}
    closed_cnt = 0
    sum_realized_fut = 0.0
    for t in fut_trades:
        sym = str(t["security_id"])
        prod = fut_prod_from_symbol(sym)
        mult = PROD_TO_MULT[prod]
        qty = float(t["qty"])
        px = float(t["price"])
        comm = float(t.get("commission", 0.0) or 0.0)
        rp_raw = t.get("realized_pnl")
        sq, avg_px, open_comm = pos_state.get(sym, (0.0, 0.0, 0.0))
        if t["side"] == "Sell":
            if sq > 0.0:
                closed_q = min(qty, sq)
                alloc_oc = open_comm * (closed_q / sq)
                close_comm = comm * (closed_q / qty) if qty > 0 else 0.0
                exp_rp = (px - avg_px) * closed_q * mult - alloc_oc - close_comm
                if rp_raw is not None:
                    max_diff_by_prod[prod] = max(max_diff_by_prod[prod], abs(float(rp_raw) - exp_rp))
                    closed_cnt += 1
                    sum_realized_fut += float(rp_raw)
                rem_q = sq - closed_q
                rem_oc = max(0.0, open_comm - alloc_oc)
                open_q = qty - closed_q
                if open_q > 0.0:
                    pos_state[sym] = (-open_q, px, max(0.0, comm - close_comm))
                else:
                    pos_state[sym] = (rem_q, avg_px if rem_q > 0 else 0.0, rem_oc if rem_q > 0 else 0.0)
            else:
                new_q = sq - qty
                new_avg = ((-sq) * avg_px + qty * px) / (-new_q) if new_q < 0 else 0.0
                pos_state[sym] = (new_q, new_avg, open_comm + comm)
        else:
            if sq < 0.0:
                abs_sq = -sq
                closed_q = min(qty, abs_sq)
                alloc_oc = open_comm * (closed_q / abs_sq)
                close_comm = comm * (closed_q / qty) if qty > 0 else 0.0
                exp_rp = (avg_px - px) * closed_q * mult - alloc_oc - close_comm
                if rp_raw is not None:
                    max_diff_by_prod[prod] = max(max_diff_by_prod[prod], abs(float(rp_raw) - exp_rp))
                    closed_cnt += 1
                    sum_realized_fut += float(rp_raw)
                rem_q = sq + closed_q
                rem_oc = max(0.0, open_comm - alloc_oc)
                open_q = qty - closed_q
                if open_q > 0.0:
                    pos_state[sym] = (open_q, px, max(0.0, comm - close_comm))
                else:
                    pos_state[sym] = (rem_q, avg_px if rem_q < 0 else 0.0, rem_oc if rem_q < 0 else 0.0)
            else:
                new_q = sq + qty
                new_avg = (sq * avg_px + qty * px) / new_q if new_q > 0 else 0.0
                pos_state[sym] = (new_q, new_avg, open_comm + comm)

    last_date = str(exp["equity_curve"][-1]["trade_date"])[:10]
    fut_eod = pos[(pos["trade_date"].astype(str).str[:10] == last_date) & (pos["security_id"].astype(str).str.endswith(".CCFX"))]
    upnl_end = 0.0
    for row in fut_eod.itertuples(index=False):
        sym = str(row.security_id)
        mult = fut_mult_4prod(sym)
        q = float(row.qty)
        upnl_end += (float(row.close_price) - float(row.avg_cost)) * q * mult
    end_open_comm = sum(oc for sq, _, oc in pos_state.values() if abs(sq) > 1e-9)
    tot_fut_recon = sum_realized_fut + upnl_end - end_open_comm
    ledger_fut_tot = float(ledger_df["fut_pnl_total"].sum())
    fut_residual_yuan = tot_fut_recon - ledger_fut_tot
    max_prod_diff = max(max_diff_by_prod.values()) if max_diff_by_prod else 0.0
    init_cash = float(exp["summary"]["config"]["initial_cash"])
    res_bps = fut_residual_yuan / init_cash * 1e4
    return {
        "bt": int(bt_id),
        "status": "PASS" if (max_prod_diff <= 1e-2 and abs(res_bps) <= 0.1) else "FAIL",
        "closed_fut_trades": closed_cnt,
        "max_diff_by_prod_yuan": {p: round(v, 6) for p, v in max_diff_by_prod.items()},
        "fut_recon_vs_ledger_yuan": round(fut_residual_yuan, 4),
        "delta_nav_residual_bps": round(res_bps, 6),
    }


def evaluate_4fut_redteam_gates(
    rt_rows: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Evaluate RT-G1..RT-G8 gates using 4-product-aware diagnostics."""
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
        abs(slip_slope) <= 0.40
        and c_25["full"]["mdd_pct"] <= 12.0
        and c_25["full"]["pos_years"] == "6/6"
    )

    drag_1t = float(c_100["drag_full"]["total_ann_drag_eq_pct"])
    drag_3t = float(c_3t["drag_full"]["total_ann_drag_eq_pct"])
    tick_slope = (drag_3t - drag_1t) / 2.0
    g3 = abs(tick_slope) <= 0.06

    spread_50_200 = max(
        c_50["full"]["cagr_pct"], c_100["full"]["cagr_pct"], c_200["full"]["cagr_pct"]
    ) - min(c_50["full"]["cagr_pct"], c_100["full"]["cagr_pct"], c_200["full"]["cagr_pct"])
    drop_100_300_r3a = c_100["full"]["cagr_pct"] - c_300r3["full"]["cagr_pct"]
    g4 = spread_50_200 <= 0.30 and drop_100_300_r3a <= 0.40

    max_open_mu = max(r["squeeze_924"]["full_max_open_mu_pct"] for r in rt_rows.values())
    max_924_eod = max(r["squeeze_924"]["window_924"]["peak_eod_mu_pct"] for r in rt_rows.values())
    min_cov = min(r["squeeze_924"]["window_924"]["min_maint_cov_x"] for r in rt_rows.values())
    g8 = max_open_mu <= 60.0 and max_924_eod <= 75.0 and min_cov >= 2.0

    # Check roll volume share & fallback warnings across all 4 products
    max_vs_200r3 = 0.0
    max_vs_300r3 = 0.0
    max_fb = 0
    for lbl, r in (("200r3", c_200r3), ("300r3", c_300r3)):
        r4 = (r.get("parsed_4fut") or {}).get("rolls_4fut") or {}
        for p in ("IC", "IM"):
            vs = float((r4.get(p) or {}).get("vol_share_pct") or 0.0)
            if lbl == "200r3":
                max_vs_200r3 = max(max_vs_200r3, vs)
            else:
                max_vs_300r3 = max(max_vs_300r3, vs)
    for r in rt_rows.values():
        fb = int(((r.get("parsed_4fut") or {}).get("legacy") or {}).get("non_dom_fallbacks") or 0)
        max_fb = max(max_fb, fb)
    g5 = max_vs_200r3 <= 0.50 and max_vs_300r3 <= 0.80 and max_fb == 0

    worst_loss = c_100["full"]["cagr_pct"] - c_w["full"]["cagr_pct"]
    g6 = worst_loss <= 1.00 and c_w["full"]["mdd_pct"] <= 12.0 and c_w["full"]["pos_years"] == "6/6"

    gates = {
        "RT-G1": {"pass": g1, "max_rejected": max_rej, "max_liquidations": max_liq},
        "RT-G2": {"pass": g2, "slip_slope_5bps": round(slip_slope, 3), "mdd_25bps": c_25["full"]["mdd_pct"]},
        "RT-G3": {"pass": g3, "drag_1t": drag_1t, "drag_3t": drag_3t, "tick_slope": round(tick_slope, 4)},
        "RT-G4": {"pass": g4, "spread_50_200": round(spread_50_200, 3), "drop_100_300_r3a": round(drop_100_300_r3a, 3)},
        "RT-G5": {"pass": g5, "max_ic_im_vs_200r3": round(max_vs_200r3, 3), "max_ic_im_vs_300r3": round(max_vs_300r3, 3), "max_fb": max_fb},
        "RT-G6": {"pass": g6, "worst_loss_pct": round(worst_loss, 3), "worst_mdd_pct": c_w["full"]["mdd_pct"], "worst_pos": c_w["full"]["pos_years"]},
        "RT-G8": {"pass": g8, "max_open_mu_pct": max_open_mu, "max_924_eod_pct": max_924_eod, "min_maint_cov_x": min_cov},
    }
    passed = sum(1 for v in gates.values() if v["pass"])
    return {"passed_gates": f"{passed}/{len(gates)}", "gates": gates}


# ---------------------------------------------------------------------------
# Registry Persistence & Parallel Submission
# ---------------------------------------------------------------------------
def default_registry_path() -> Path:
    return default_cache_root() / REGISTRY_FILENAME


def load_registry(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"runs": {}, "redteam": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_registry(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def extract_run_id_from_cli_payload(payload: dict[str, Any]) -> int:
    cand = payload.get("run_id")
    if cand is None:
        cand = payload.get("id")
    if cand is None and isinstance(payload.get("summary"), dict):
        cand = payload["summary"].get("id")
    if cand is None:
        raise ValueError(f"Could not locate run_id in keys={sorted(payload.keys())}")
    return int(cand)


def _submit_one(cmd: list[str], key: str) -> tuple[str, int]:
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Backtest {key} failed (rc={proc.returncode}): {proc.stderr or proc.stdout}"
        )
    payload = json.loads(proc.stdout)
    return key, extract_run_id_from_cli_payload(payload)


def submit_jobs_parallel(
    jobs: list[tuple[str, list[str]]],
    *,
    section: str,
    registry_path: Path,
    max_workers: int,
) -> dict[str, int]:
    reg = load_registry(registry_path)
    sec_map: dict[str, int] = dict(reg.get(section) or {})
    pending = [(k, cmd) for k, cmd in jobs if k not in sec_map]
    if not pending:
        print(f"[{section}] All {len(jobs)} jobs already recorded in {registry_path}")
        return sec_map

    lock = threading.Lock()
    print(f"[{section}] Submitting {len(pending)}/{len(jobs)} jobs (workers={max_workers})...")
    errors: list[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {pool.submit(_submit_one, cmd, k): k for k, cmd in pending}
        for fut in concurrent.futures.as_completed(futs):
            k = futs[fut]
            try:
                _, rid = fut.result()
            except (RuntimeError, ValueError, json.JSONDecodeError, OSError) as exc:
                errors.append(f"{k}: {exc}")
                print(f"[{section}] FAILED {k}: {exc}", file=sys.stderr)
                continue
            with lock:
                sec_map[k] = rid
                reg[section] = sec_map
                save_registry(registry_path, reg)
                print(f"[{section}] OK {k} -> BT#{rid}")
    if errors:
        raise RuntimeError(f"[{section}] {len(errors)} failures:\n" + "\n".join(errors))
    return sec_map


def build_redteam_jobs(study: int, rt_key: str, center_bt: int) -> tuple[list[tuple[str, list[str]]], dict[str, int]]:
    spec = ALL_H32_SPECS[rt_key]
    cell_defs = [
        ("50m_r1", 50, 15, 1, "FIXED_D_MINUS", 5, 3),
        ("200m_r1", 200, 15, 1, "FIXED_D_MINUS", 5, 3),
        ("200m_r3a", 200, 15, 1, "STAGGERED", 5, 3),
        ("300m_r3a", 300, 15, 1, "STAGGERED", 5, 3),
        ("100m_25bps_r1", 100, 25, 1, "FIXED_D_MINUS", 5, 3),
        ("100m_3t_r1", 100, 15, 3, "FIXED_D_MINUS", 5, 3),
        ("worst_200m_25bps_3t_r3a", 200, 25, 3, "STAGGERED", 5, 3),
    ]
    jobs: list[tuple[str, list[str]]] = []
    for cell_name, cap_m, sbps, fticks, rpol, rlead, rsplit in cell_defs:
        cmd = build_h32_backtest_command(
            study=study,
            spec=spec,
            run_name=f"h32_rt_{rt_key}_{cell_name}",
            capital_m=cap_m,
            slippage_bps=sbps,
            future_slippage_ticks=fticks,
            roll_policy=rpol,
            roll_lead_days=rlead,
            roll_split_days=rsplit,
            tags=["v2_h32_4fut_rt", rt_key, cell_name],
        )
        jobs.append((f"{rt_key}__{cell_name}", cmd))
    return jobs, {"100m_r1": center_bt}


# ---------------------------------------------------------------------------
# Full Analysis Runner
# ---------------------------------------------------------------------------
def _resolve_bt_maps(registry_path: Path) -> tuple[dict[str, int], dict[str, dict[str, int]]]:
    reg = load_registry(registry_path)
    runs: dict[str, int] = dict(FROZEN_BT_IDS)
    runs.update({k: int(v) for k, v in (reg.get("runs") or {}).items()})
    rt_flat: dict[str, int] = {k: int(v) for k, v in (reg.get("redteam") or {}).items()}
    rt_grids: dict[str, dict[str, int]] = {
        rk: dict(gv) for rk, gv in FROZEN_REDTEAM_GRIDS.items()
    }
    for flat_k, rid in rt_flat.items():
        rt_key, cell = flat_k.split("__", 1)
        rt_grids.setdefault(rt_key, {})[cell] = rid
    for rt_key, grid in rt_grids.items():
        if "100m_r1" not in grid and rt_key in runs:
            grid["100m_r1"] = runs[rt_key]
    return runs, rt_grids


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

    # Cross-check exact ledger futures PnL vs telemetry fut_net_wan
    tel_fut_wan = float(rec["telemetry"]["fut_net_wan"] or 0.0)
    recon_fut_wan = float(ledger_df["fut_pnl_total"].sum()) / 1e4
    fut_err_wan = recon_fut_wan - tel_fut_wan
    if abs(fut_err_wan) > 0.10:
        raise AssertionError(
            f"BT#{bt_id} 4-fut ledger fut_pnl mismatch: recon={recon_fut_wan:.2f}w vs tel={tel_fut_wan:.2f}w"
        )

    row: dict[str, Any] = {
        "key": spec["key"],
        "bt": int(bt_id),
        "group": spec["group"],
        "label": spec["label"],
        "signals": spec["signals"],
        "enable_ih": spec["enable_ih"],
        "enable_im": spec["enable_im"],
        "pre_im_cap_mode": spec["pre_im_cap_mode"],
        "u_sat": spec["u_sat"],
        "h": spec["h"],
        "split": spec["split"],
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
        "summary_raw_metrics": {
            "cagr": float(m_full["cagr"]),
            "max_drawdown": float(m_full["max_drawdown"]),
            "final_equity": float(show_payload["summary"]["final_equity"]),
        },
    }
    row["redteam_trigger"] = evaluate_h32_redteam_trigger(row)
    return row, rec, ledger_df, exp, pos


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

    runs_map, rt_grids = _resolve_bt_maps(registry_path)
    spec_list: list[tuple[int, dict[str, Any]]] = [(b["bt"], b) for b in BASELINE_SPECS]
    for s in [G0_SPEC, *MATRIX_SPECS]:
        if s["key"] in runs_map:
            spec_list.append((runs_map[s["key"]], s))

    rows: list[dict[str, Any]] = []
    cache_bundles: dict[int, tuple[dict[str, Any], pd.DataFrame, dict[str, Any], pd.DataFrame]] = {}
    parsed_by_bt: dict[int, dict[str, Any]] = {}
    summaries_by_key: dict[str, dict[str, Any]] = {}

    for bt_id, spec in spec_list:
        row, rec, ledger_df, exp, pos = _summarize_single_run(bt_id, spec, study, export_base, idx_df)
        rows.append(row)
        cache_bundles[bt_id] = (rec, ledger_df, exp, pos)
        parsed_by_bt[bt_id] = row["parsed_4fut"]
        summaries_by_key[spec["key"]] = {
            "metrics": {
                "cagr": row["summary_raw_metrics"]["cagr"],
                "max_drawdown": row["summary_raw_metrics"]["max_drawdown"],
            },
            "final_equity": row["summary_raw_metrics"]["final_equity"],
            "config": exp["summary"]["config"],
        }

    g0_parity: dict[str, Any] | None = None
    if "g0_align_bt2365" in summaries_by_key and "baseline__bt2365" in summaries_by_key:
        g0_parity = check_g0_parity(
            summaries_by_key["g0_align_bt2365"],
            summaries_by_key["baseline__bt2365"],
        )

    # Choose representative runs for PIT 5-bucket attribution
    non_base = [r for r in rows if not r["is_baseline"]]
    attr_keys: list[str] = ["baseline__bt2365", "baseline__bt2332"]
    for fixed_k in (
        "ih_only_u35_h80_8515",
        "im_only_m0_u35_h70_8515",
        "im_only_m0_u35_h80_8020",
        "f4_m0_u20_h80_8020",
        "f4_m0_u0_h80_8020",
        "f4_3leg_m0_u20_h80_8020",
        "im_only_m1_u20_h80_8020",
    ):
        if fixed_k in summaries_by_key:
            attr_keys.append(fixed_k)
    im_rows = [r for r in non_base if r["group"] in ("IM_M0_U20", "IM_M0_U35")]
    if im_rows:
        best_im = max(im_rows, key=lambda r: (r["full"]["calmar"], r["full"]["sharpe"], r["full"]["cagr_pct"]))
        attr_keys.append(best_im["key"])
    f4_rows = [r for r in non_base if r["group"] == "F4_M0_U20"]
    if f4_rows:
        best_f4 = max(f4_rows, key=lambda r: (r["full"]["calmar"], r["full"]["sharpe"], r["full"]["cagr_pct"]))
        attr_keys.append(best_f4["key"])
    seen_ak: set[str] = set()
    five_bucket_results: dict[str, Any] = {}
    row_by_key = {r["key"]: r for r in rows}
    for ak in attr_keys:
        if ak in seen_ak or ak not in row_by_key:
            continue
        seen_ak.add(ak)
        bt_id = int(row_by_key[ak]["bt"])
        rec, ledger_df, exp, pos = cache_bundles[bt_id]
        five_bucket_results[ak] = compute_five_bucket_attribution(
            bt_id, exp, pos, rec, pit_df, pit_source, ledger_df, parsed_by_bt[bt_id]
        )

    # Conditional Red-Team audit
    redteam_results: dict[str, Any] = {}
    for rt_key, grid in sorted(rt_grids.items()):
        if not all(c in grid for c in REDTEAM_CELL_ORDER):
            continue
        rt_rows: dict[str, dict[str, Any]] = {}
        spec = ALL_H32_SPECS[rt_key]
        for cell in REDTEAM_CELL_ORDER:
            cid = int(grid[cell])
            if cid in cache_bundles:
                rt_row = next(r for r in rows if r["bt"] == cid)
            else:
                rt_spec = {**spec, "key": f"{rt_key}__{cell}", "label": f"RT {rt_key} {cell}"}
                rt_row, _, _, _, _ = _summarize_single_run(cid, rt_spec, study, export_base, idx_df)
            rt_rows[cell] = rt_row
        gate_eval = evaluate_4fut_redteam_gates(rt_rows)
        pr_ids = [
            int(grid["100m_r1"]),
            int(grid["200m_r1"]),
            int(grid["200m_r3a"]),
            int(grid["worst_200m_25bps_3t_r3a"]),
        ]
        pr_audits = []
        for pid in pr_ids:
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

    # Compact OOS-clean study guard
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

    pr254_4fut_closure: list[dict[str, Any]] = []
    for pid in FROZEN_PR254_AUDIT_BTS:
        if pid in cache_bundles:
            _, p_ledger, p_exp, p_pos = cache_bundles[pid]
            pr254_4fut_closure.append(audit_4fut_pr254_closure(pid, p_exp, p_pos, p_ledger))

    triggered = [r for r in non_base if r["redteam_trigger"]["triggered"]]
    payload: dict[str, Any] = {
        "hypothesis": "H32",
        "strategy": STRATEGY_4FUT,
        "build_id": BUILD_ID_4FUT,
        "study_guard": compact_guard,
        "g0_parity": g0_parity,
        "runs": rows,
        "five_bucket_attribution": five_bucket_results,
        "pr254_4fut_closure": pr254_4fut_closure,
        "redteam_summary": {
            "triggered_count": len(triggered),
            "triggered_keys": [r["key"] for r in triggered],
            "audits": redteam_results,
        },
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {out_json}")
    print("G0 parity:", json.dumps(g0_parity, ensure_ascii=False))
    print("Red-Team triggers:", json.dumps(payload["redteam_summary"]["triggered_keys"], ensure_ascii=False))
    return payload


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Study 24 H32 4-futures (IH+IF+IC+IM) runner & analyzer.")
    p.add_argument("--study", type=int, default=DEFAULT_STUDY)
    p.add_argument("--max-workers", type=int, default=DEFAULT_MAX_WORKERS)
    p.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    p.add_argument("--registry", type=Path, default=default_registry_path())
    p.add_argument("--idx-csv", type=Path, default=None)
    p.add_argument("--pit-csv", type=Path, default=None)
    p.add_argument("--out-json", type=Path, default=None)
    p.add_argument("--submit-g0", action="store_true")
    p.add_argument("--submit-matrix", action="store_true")
    p.add_argument("--submit-redteam", action="store_true")
    p.add_argument("--rt-key", action="append", default=[])
    p.add_argument("--analyze", action="store_true")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    validate_study_guard_payload(fetch_study_json(args.study), args.study)

    if args.submit_g0:
        cmd = build_h32_backtest_command(study=args.study, spec=G0_SPEC)
        sec_map = submit_jobs_parallel(
            [(G0_SPEC["key"], cmd)],
            section="runs",
            registry_path=args.registry,
            max_workers=1,
        )
        g0_id = sec_map[G0_SPEC["key"]]
        g0_show = fetch_show(g0_id, args.study)
        base_show = fetch_show(2365, args.study)
        parity = check_g0_parity(g0_show["summary"], base_show["summary"])
        print("G0 PARITY CHECK:", json.dumps(parity, indent=2, ensure_ascii=False))
        if not parity["passed"]:
            raise RuntimeError(f"G0 parity gate FAILED (> 0.01 bps): {parity}")

    if args.submit_matrix:
        jobs = [
            (s["key"], build_h32_backtest_command(study=args.study, spec=s))
            for s in MATRIX_SPECS
        ]
        submit_jobs_parallel(
            jobs,
            section="runs",
            registry_path=args.registry,
            max_workers=args.max_workers,
        )

    if args.submit_redteam:
        if not args.rt_key:
            raise ValueError("--submit-redteam requires --rt-key <key>")
        runs_map, _ = _resolve_bt_maps(args.registry)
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

    if args.analyze or not (args.submit_g0 or args.submit_matrix or args.submit_redteam):
        out_path = args.out_json or (default_cache_root() / "h32_4fut_results.json")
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
