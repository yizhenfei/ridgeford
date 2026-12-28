#!/usr/bin/env python3
"""End-to-end runner and reproducible offline analyzer for H33a.

H33a creates and evaluates the native CSI 800 (`000906.SH`) parallel study
`ridgeford_abs_v2_csi800` (`Study 26`) with zero cross-universe dilution,
compares `equal_rank`, `ic_ir_linear`, and controlled shallow/smoothed
`LightGBM` combines (plus `signal_ema_halflife=5` low-turnover smoothed linear
controls per H31b findings), and runs a focused pure CSI 300 + CSI 500
(`CONSTITUENT_MATCHED` and `SHRUNK_MINVAR`, `satellite_max_pct=0`) backtest
matrix including equal `34/33/33` three-leg, `fund+flow 55/45`, turnover
controls (`rebalance_days`, `hold_buffer_k`, `deadband_bps`), and `25bps`
slippage slope verification reusing frozen `ridgeford_abs_v2_pre`
(`strategy_id=24, build_id=58`).

Hard Compliance Guardrails:
  - Strictly read-only on `Study 24`, `Study 22`, `.qsuite.toml`, `strategies/`,
    `scripts/v2_release_gate.py`, and `main`.
  - Both `Study 26` and `Study 24` must have `current_segment_seq == 1` and
    `segments[1].unlocked_at is None` (Segment 2 strictly LOCKED).
  - Zero `manual` source factors across all parent and rolling child factor sets.
  - Zero `"eval"` / `"evals"` keys anywhere (recursive) and zero unwhitelisted
    `>= 2025-01-01` dates in the committed JSON snapshot.
  - Out-of-repo caches only (`default_cache_root()`); zero hardcoded user paths.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_h29_constituent_matched import (
    evaluate_blueprint_63,
    load_or_build_pit_constituents,
)
from analyze_v2_h30_largecap_3leg import (
    MICROCAP_2M_END,
    MICROCAP_PEAK_END,
    MICROCAP_PEAK_START,
    compute_if_notional_share_pct,
    compute_iso_notional_drag_pct,
    compute_three_bucket_attribution,
    compute_window_ret_mdd_from_curve,
)
from analyze_v2_m15_hotswap import compute_exact_pnl_identity
from analyze_v2_p2p_slow2_f68492 import summarize_pr254_rows
from analyze_v2_stage1bc import extract_run_record
from analyze_v2_wangshu_bl1 import run_pr254_with_delist
from v2_m2_intake_pipeline import (
    FROZEN_BUILD_ID,
    FROZEN_STRATEGY,
    _hydrate_cached_exports,
    assert_pnl_identity_closed,
    fetch_study_json,
    validate_study_guard_payload,
)
from v2_redteam_stress_suite import (
    IN_SAMPLE_MAX_DATE,
    OOS_CUTOFF,
    assert_oos_clean,
    compute_924_squeeze_diagnostics,
    default_cache_root,
    load_export_bundle,
)

# ---------------------------------------------------------------------------
# Frozen Experiment Identifiers & Reference Contracts
# ---------------------------------------------------------------------------
NATIVE_STUDY_ID = 26
NATIVE_STUDY_NAME = "ridgeford_abs_v2_csi800"
REF_STUDY_ID = 24
EXPECTED_UNIVERSE = "000906.SH"
EXPECTED_BENCHMARK = "H00300.CSI"
EXPECTED_NEUTRALIZE = "sector_size"
EXPECTED_FEE_BPS = 15.0
IN_SAMPLE_START_DATE = "2019-01-02"
DISCOVERY_MAX_DATE = "2024-12-31"
FORBIDDEN_SNAPSHOT_KEYS: frozenset[str] = frozenset({"eval", "evals"})
_OOS_DATE_RE = re.compile(r"\b(202[5-9]|20[3-9]\d)-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b")

# Backfilled after execution so `--analyze` reproduces 100% offline.
PARENT_SET_IDS: dict[str, int] = {
    "csi800_nat_parent_intra_326": 128,
    "csi800_nat_parent_fund_440": 129,
    "csi800_nat_parent_flow_469": 130,
    "csi800_nat_parent_all_1235": 131,
}
ROLLING_SET_IDS: dict[str, int] = {
    "csi800_nat_r5d_fund_to06": 132,
    "csi800_nat_r5d_flow_to08": 135,
    "csi800_nat_r5d_intra_to08": 134,
    "csi800_nat_r5d_intra_to10": 133,
    "csi800_nat_r5d_all_to08": 136,
}
SELECTED_INTRA_SET_NAME = "csi800_nat_r5d_intra_to08"
COMBINE_RUN_IDS: dict[str, int] = {
    "nat_fund_eq": 6092,
    "nat_flow_eq": 6091,
    "nat_intra_eq": 6095,
    "nat_all_eq": 6093,
    "nat_all_icir": 6096,
    "nat_fund_eq_ema5": 6094,
    "nat_flow_eq_ema5": 6097,
    "nat_intra_eq_ema5": 6098,
    "nat_all_eq_ema5": 6099,
    "nat_all_icir_ema5": 6100,
    "nat_all_lgbm_shallow": 6101,
    "nat_all_lgbm_med": 6102,
}
COMBINE_FACTOR_IDS: dict[str, int] = {
    "nat_fund_eq": 72093,
    "nat_flow_eq": 72095,
    "nat_intra_eq": 72097,
    "nat_all_eq": 72094,
    "nat_all_icir": 72100,
    "nat_fund_eq_ema5": 72092,
    "nat_flow_eq_ema5": 72096,
    "nat_intra_eq_ema5": 72098,
    "nat_all_eq_ema5": 72099,
    "nat_all_icir_ema5": 72103,
    "nat_all_lgbm_shallow": 72101,
    "nat_all_lgbm_med": 72102,
}
MATRIX_BT_IDS: dict[str, int] = {
    # Wave 4A: 12 runs on cm_h80_k80 (80/20 fmin=1600, U_sat=0)
    "N_2leg_ff__cm_h80_k80": 2472,
    "N_3leg_eq34__cm_h80_k80": 2468,
    "N_3leg_2045__cm_h80_k80": 2478,
    "N_all_eq__cm_h80_k80": 2467,
    "N_all_lgbm__cm_h80_k80": 2470,
    "N_ens_eq_lgbm__cm_h80_k80": 2469,
    "N_ens_3slot__cm_h80_k80": 2471,
    "N_all_eq_ema5__cm_h80_k80": 2473,
    "N_3leg_eq34_ema5__cm_h80_k80": 2474,
    "N_2leg_ff_ema5__cm_h80_k80": 2475,
    "N_ens_eq_lgbm_ema5__cm_h80_k80": 2476,
    "N_all_icir_ema5__cm_h80_k80": 2477,
    # Wave 4B: 12 multi-regime, k=60, and low-turnover buffer/rebalance runs
    "N_ens_eq_lgbm__cm_h70_k80": 2483,
    "N_ens_eq_lgbm__cm_h60_k80": 2494,
    "N_ens_eq_lgbm__mv_h50_k80": 2484,
    "N_ens_eq_lgbm__mv_h40_k80": 2480,
    "N_ens_eq_lgbm__cm_h80_k60": 2481,
    "N_all_eq__cm_h70_k80": 2479,
    "N_all_eq__mv_h50_k80": 2482,
    "N_ens_eq_lgbm__cm_h80_k80_lowto": 2485,
    "N_ens_eq_lgbm__cm_h70_k80_lowto": 2486,
    "N_ens_eq_lgbm__mv_h50_k80_lowto": 2487,
    "N_ens_eq_lgbm__mv_h40_k80_lowto": 2488,
    "N_all_eq__cm_h80_k80_lowto": 2489,
}
SLIPPAGE_25BPS_BT_IDS: dict[str, int] = {
    "N_ens_eq_lgbm__cm_h80_k80__25bps": 2490,
    "N_ens_eq_lgbm__cm_h80_k80_lowto__25bps": 2492,
    "N_ens_eq_lgbm__mv_h50_k80__25bps": 2491,
    "N_ens_eq_lgbm__mv_h50_k80_lowto__25bps": 2493,
}
SLIPPAGE_PAIRS: list[tuple[str, str, str]] = [
    ("N_ens_eq_lgbm cm_h80_k80 (default reb=5/buf=250)", "N_ens_eq_lgbm__cm_h80_k80", "N_ens_eq_lgbm__cm_h80_k80__25bps"),
    ("N_ens_eq_lgbm cm_h80_k80_lowto (reb=10/buf=350)", "N_ens_eq_lgbm__cm_h80_k80_lowto", "N_ens_eq_lgbm__cm_h80_k80_lowto__25bps"),
    ("N_ens_eq_lgbm mv_h50_k80 (default reb=5/buf=250)", "N_ens_eq_lgbm__mv_h50_k80", "N_ens_eq_lgbm__mv_h50_k80__25bps"),
    ("N_ens_eq_lgbm mv_h50_k80_lowto (reb=10/buf=350)", "N_ens_eq_lgbm__mv_h50_k80_lowto", "N_ens_eq_lgbm__mv_h50_k80_lowto__25bps"),
]
PR254_TARGET_KEYS: tuple[str, ...] = (
    "N_ens_eq_lgbm__cm_h80_k80",
    "N_all_eq__cm_h80_k80",
    "N_3leg_eq34__cm_h80_k80",
    "N_ens_eq_lgbm__cm_h70_k80",
    "N_ens_eq_lgbm__mv_h50_k80",
    "N_ens_eq_lgbm__cm_h80_k80_lowto",
)

# Study 24 read-only reference baselines (never rerun).
STUDY24_REF_V2_PRE_BTS: tuple[tuple[int, str], ...] = (
    (2406, "s24_bt2406_cm_u0_h80_k80"),
    (2408, "s24_bt2408_cm_u0_h80_k120"),
    (2365, "s24_bt2365_cm_u35_h80_k120"),
    (2332, "s24_bt2332_minvar_h50_k120"),
)
STUDY24_REF_4FUT_BT = 2421
H32_RESULTS_JSON_REL = Path("docs/experiments/v2-h32-4fut-im-ih-hedging-results.json")

ROLLING_SET_DEFS: dict[str, dict[str, Any]] = {
    "csi800_nat_r5d_fund_to06": {
        "parent_name": "csi800_nat_parent_fund_440",
        "max_two_sided_turnover": 0.06,
        "max_factors": 24,
        "leg": "fund",
    },
    "csi800_nat_r5d_flow_to08": {
        "parent_name": "csi800_nat_parent_flow_469",
        "max_two_sided_turnover": 0.08,
        "max_factors": 20,
        "leg": "flow",
    },
    "csi800_nat_r5d_intra_to08": {
        "parent_name": "csi800_nat_parent_intra_326",
        "max_two_sided_turnover": 0.08,
        "max_factors": 20,
        "leg": "intra",
    },
    "csi800_nat_r5d_intra_to10": {
        "parent_name": "csi800_nat_parent_intra_326",
        "max_two_sided_turnover": 0.10,
        "max_factors": 20,
        "leg": "intra_ctrl",
    },
    "csi800_nat_r5d_all_to08": {
        "parent_name": "csi800_nat_parent_all_1235",
        "max_two_sided_turnover": 0.08,
        "max_factors": 24,
        "leg": "all",
    },
}

COMBINE_DEFS: dict[str, dict[str, Any]] = {
    # Unsmoothed linear (5)
    "nat_fund_eq": {
        "factor_set_name": "csi800_nat_r5d_fund_to06",
        "model_type": "equal_rank",
        "strength": 0.15,
        "signal_ema_halflife": None,
        "lgbm": None,
    },
    "nat_flow_eq": {
        "factor_set_name": "csi800_nat_r5d_flow_to08",
        "model_type": "equal_rank",
        "strength": 0.50,
        "signal_ema_halflife": None,
        "lgbm": None,
    },
    "nat_intra_eq": {
        "factor_set_name": SELECTED_INTRA_SET_NAME,
        "model_type": "equal_rank",
        "strength": 0.35,
        "signal_ema_halflife": None,
        "lgbm": None,
    },
    "nat_all_eq": {
        "factor_set_name": "csi800_nat_r5d_all_to08",
        "model_type": "equal_rank",
        "strength": 0.50,
        "signal_ema_halflife": None,
        "lgbm": None,
    },
    "nat_all_icir": {
        "factor_set_name": "csi800_nat_r5d_all_to08",
        "model_type": "ic_ir_linear",
        "strength": 0.50,
        "signal_ema_halflife": None,
        "lgbm": None,
    },
    # EMA5 smoothed linear (5, H31b turnover control)
    "nat_fund_eq_ema5": {
        "factor_set_name": "csi800_nat_r5d_fund_to06",
        "model_type": "equal_rank",
        "strength": 0.15,
        "signal_ema_halflife": 5.0,
        "lgbm": None,
    },
    "nat_flow_eq_ema5": {
        "factor_set_name": "csi800_nat_r5d_flow_to08",
        "model_type": "equal_rank",
        "strength": 0.50,
        "signal_ema_halflife": 5.0,
        "lgbm": None,
    },
    "nat_intra_eq_ema5": {
        "factor_set_name": SELECTED_INTRA_SET_NAME,
        "model_type": "equal_rank",
        "strength": 0.35,
        "signal_ema_halflife": 5.0,
        "lgbm": None,
    },
    "nat_all_eq_ema5": {
        "factor_set_name": "csi800_nat_r5d_all_to08",
        "model_type": "equal_rank",
        "strength": 0.50,
        "signal_ema_halflife": 5.0,
        "lgbm": None,
    },
    "nat_all_icir_ema5": {
        "factor_set_name": "csi800_nat_r5d_all_to08",
        "model_type": "ic_ir_linear",
        "strength": 0.50,
        "signal_ema_halflife": 5.0,
        "lgbm": None,
    },
    # Controlled smoothed LightGBM (2)
    "nat_all_lgbm_shallow": {
        "factor_set_name": "csi800_nat_r5d_all_to08",
        "model_type": "lgbm",
        "strength": 0.50,
        "signal_ema_halflife": 5.0,
        "lgbm": {
            "max_depth": 3,
            "num_leaves": 7,
            "min_data_in_leaf": 100,
            "learning_rate": 0.04,
            "num_boost_round": 60,
            "lambda_l2": 5.0,
            "feature_fraction": 0.8,
            "bagging_fraction": 0.8,
            "bagging_freq": 1,
        },
    },
    "nat_all_lgbm_med": {
        "factor_set_name": "csi800_nat_r5d_all_to08",
        "model_type": "lgbm",
        "strength": 0.50,
        "signal_ema_halflife": 5.0,
        "lgbm": {
            "max_depth": 4,
            "num_leaves": 15,
            "min_data_in_leaf": 80,
            "learning_rate": 0.03,
            "num_boost_round": 80,
            "lambda_l2": 10.0,
            "feature_fraction": 0.8,
            "bagging_fraction": 0.8,
            "bagging_freq": 1,
        },
    },
}


def _make_regime(
    *,
    hedge_mode: str,
    hedge_ratio_pct: int,
    split: str,
    top_k: int,
    hold_buffer_k: int,
    rebalance_days: int = 5,
    deadband_bps: int = 15,
    cost_buffer_bps: int = 60,
) -> dict[str, Any]:
    if split == "80/20":
        stock_share, fmin, ftar, fmax = 0.80, 1600, 2000, 2500
    elif split == "85/15":
        stock_share, fmin, ftar, fmax = 0.85, 1250, 1500, 1900
    else:
        raise ValueError(f"Unsupported split: {split}")
    return {
        "hedge_mode": hedge_mode,
        "hedge_ratio_pct": hedge_ratio_pct,
        "split": split,
        "stock_share": stock_share,
        "fut_min_share_bps": fmin,
        "fut_target_share_bps": ftar,
        "fut_max_share_bps": fmax,
        "top_k": top_k,
        "hold_buffer_k": hold_buffer_k,
        "rebalance_days": rebalance_days,
        "deadband_bps": deadband_bps,
        "cost_buffer_bps": cost_buffer_bps,
    }


REGIME_DEFS: dict[str, dict[str, Any]] = {
    # Default turnover (reb=5, buf=250/180, db=15)
    "cm_h80_k80": _make_regime(
        hedge_mode="CONSTITUENT_MATCHED", hedge_ratio_pct=80, split="80/20", top_k=80, hold_buffer_k=250
    ),
    "cm_h70_k80": _make_regime(
        hedge_mode="CONSTITUENT_MATCHED", hedge_ratio_pct=70, split="85/15", top_k=80, hold_buffer_k=250
    ),
    "cm_h60_k80": _make_regime(
        hedge_mode="CONSTITUENT_MATCHED", hedge_ratio_pct=60, split="85/15", top_k=80, hold_buffer_k=250
    ),
    "cm_h80_k60": _make_regime(
        hedge_mode="CONSTITUENT_MATCHED", hedge_ratio_pct=80, split="80/20", top_k=60, hold_buffer_k=180
    ),
    "mv_h50_k80": _make_regime(
        hedge_mode="SHRUNK_MINVAR", hedge_ratio_pct=50, split="85/15", top_k=80, hold_buffer_k=250
    ),
    "mv_h40_k80": _make_regime(
        hedge_mode="SHRUNK_MINVAR", hedge_ratio_pct=40, split="85/15", top_k=80, hold_buffer_k=250
    ),
    # Low-turnover controls (reb=10, buf=350/300, db=25)
    "cm_h80_k80_lowto": _make_regime(
        hedge_mode="CONSTITUENT_MATCHED", hedge_ratio_pct=80, split="80/20", top_k=80, hold_buffer_k=350, rebalance_days=10, deadband_bps=25
    ),
    "cm_h70_k80_lowto": _make_regime(
        hedge_mode="CONSTITUENT_MATCHED", hedge_ratio_pct=70, split="85/15", top_k=80, hold_buffer_k=350, rebalance_days=10, deadband_bps=25
    ),
    "cm_h80_k60_lowto": _make_regime(
        hedge_mode="CONSTITUENT_MATCHED", hedge_ratio_pct=80, split="80/20", top_k=60, hold_buffer_k=300, rebalance_days=10, deadband_bps=25
    ),
    "mv_h50_k80_lowto": _make_regime(
        hedge_mode="SHRUNK_MINVAR", hedge_ratio_pct=50, split="85/15", top_k=80, hold_buffer_k=350, rebalance_days=10, deadband_bps=25
    ),
    "mv_h40_k80_lowto": _make_regime(
        hedge_mode="SHRUNK_MINVAR", hedge_ratio_pct=40, split="85/15", top_k=80, hold_buffer_k=350, rebalance_days=10, deadband_bps=25
    ),
    # Stronger low-turnover controls (reb=10, buf=450, db=30)
    "cm_h80_k80_lowto2": _make_regime(
        hedge_mode="CONSTITUENT_MATCHED", hedge_ratio_pct=80, split="80/20", top_k=80, hold_buffer_k=450, rebalance_days=10, deadband_bps=30
    ),
    "mv_h50_k80_lowto2": _make_regime(
        hedge_mode="SHRUNK_MINVAR", hedge_ratio_pct=50, split="85/15", top_k=80, hold_buffer_k=450, rebalance_days=10, deadband_bps=30
    ),
}

SLOT_COMBO_DEFS: dict[str, dict[str, Any]] = {
    # Unsmoothed
    "N_2leg_ff": {
        "alpha": "nat_fund_eq",
        "alpha_b": "nat_flow_eq",
        "alpha_c": None,
        "alpha_b_weight_pct": 45,
        "alpha_c_weight_pct": 0,
        "weights_label": "55/45",
    },
    "N_3leg_eq34": {
        "alpha": "nat_fund_eq",
        "alpha_b": "nat_flow_eq",
        "alpha_c": "nat_intra_eq",
        "alpha_b_weight_pct": 33,
        "alpha_c_weight_pct": 33,
        "weights_label": "34/33/33",
    },
    "N_3leg_2045": {
        "alpha": "nat_intra_eq",
        "alpha_b": "nat_fund_eq",
        "alpha_c": "nat_flow_eq",
        "alpha_b_weight_pct": 45,
        "alpha_c_weight_pct": 35,
        "weights_label": "20/45/35",
    },
    "N_all_eq": {
        "alpha": "nat_all_eq",
        "alpha_b": None,
        "alpha_c": None,
        "alpha_b_weight_pct": 0,
        "alpha_c_weight_pct": 0,
        "weights_label": "100",
    },
    "N_all_lgbm": {
        "alpha": "nat_all_lgbm_shallow",
        "alpha_b": None,
        "alpha_c": None,
        "alpha_b_weight_pct": 0,
        "alpha_c_weight_pct": 0,
        "weights_label": "100",
    },
    "N_all_lgbm_med": {
        "alpha": "nat_all_lgbm_med",
        "alpha_b": None,
        "alpha_c": None,
        "alpha_b_weight_pct": 0,
        "alpha_c_weight_pct": 0,
        "weights_label": "100",
    },
    "N_all_icir": {
        "alpha": "nat_all_icir",
        "alpha_b": None,
        "alpha_c": None,
        "alpha_b_weight_pct": 0,
        "alpha_c_weight_pct": 0,
        "weights_label": "100",
    },
    "N_ens_eq_lgbm": {
        "alpha": "nat_all_eq",
        "alpha_b": "nat_all_lgbm_shallow",
        "alpha_c": None,
        "alpha_b_weight_pct": 50,
        "alpha_c_weight_pct": 0,
        "weights_label": "50/50",
    },
    "N_ens_3slot": {
        "alpha": "nat_fund_eq",
        "alpha_b": "nat_flow_eq",
        "alpha_c": "nat_all_lgbm_shallow",
        "alpha_b_weight_pct": 25,
        "alpha_c_weight_pct": 40,
        "weights_label": "35/25/40",
    },
    # EMA5 smoothed counterparts
    "N_2leg_ff_ema5": {
        "alpha": "nat_fund_eq_ema5",
        "alpha_b": "nat_flow_eq_ema5",
        "alpha_c": None,
        "alpha_b_weight_pct": 45,
        "alpha_c_weight_pct": 0,
        "weights_label": "55/45",
    },
    "N_3leg_eq34_ema5": {
        "alpha": "nat_fund_eq_ema5",
        "alpha_b": "nat_flow_eq_ema5",
        "alpha_c": "nat_intra_eq_ema5",
        "alpha_b_weight_pct": 33,
        "alpha_c_weight_pct": 33,
        "weights_label": "34/33/33",
    },
    "N_all_eq_ema5": {
        "alpha": "nat_all_eq_ema5",
        "alpha_b": None,
        "alpha_c": None,
        "alpha_b_weight_pct": 0,
        "alpha_c_weight_pct": 0,
        "weights_label": "100",
    },
    "N_all_icir_ema5": {
        "alpha": "nat_all_icir_ema5",
        "alpha_b": None,
        "alpha_c": None,
        "alpha_b_weight_pct": 0,
        "alpha_c_weight_pct": 0,
        "weights_label": "100",
    },
    "N_ens_eq_lgbm_ema5": {
        "alpha": "nat_all_eq_ema5",
        "alpha_b": "nat_all_lgbm_shallow",
        "alpha_c": None,
        "alpha_b_weight_pct": 50,
        "alpha_c_weight_pct": 0,
        "weights_label": "50/50",
    },
    "N_ens_3slot_ema5": {
        "alpha": "nat_fund_eq_ema5",
        "alpha_b": "nat_flow_eq_ema5",
        "alpha_c": "nat_all_lgbm_shallow",
        "alpha_b_weight_pct": 25,
        "alpha_c_weight_pct": 40,
        "weights_label": "35/25/40",
    },
}


# ---------------------------------------------------------------------------
# Pure Builders, Audits & Sanitizers
# ---------------------------------------------------------------------------
def resolve_qsuite_bin() -> str:
    """Resolve `qsuite` binary without hardcoding personal home directories."""
    found = shutil.which("qsuite")
    if found:
        return found
    return str(Path.home() / ".local" / "bin" / "qsuite")


def compute_slippage_slope_per_5bps(cagr_15bps_pct: float, cagr_25bps_pct: float) -> float:
    """Return CAGR sensitivity per +5bps one-way slippage delta (percentage points)."""
    return round((float(cagr_25bps_pct) - float(cagr_15bps_pct)) / 2.0, 3)


def validate_native_study_payload(
    study_payload: dict[str, Any],
    study_id: int = NATIVE_STUDY_ID,
) -> dict[str, Any]:
    """Assert native CSI 800 study contract and strictly LOCKED Segment 2."""
    guard = validate_study_guard_payload(study_payload, study_id)
    st = study_payload["study"]
    if st.get("universe") != EXPECTED_UNIVERSE:
        raise AssertionError(
            f"Study {study_id} universe mismatch: {st.get('universe')} != {EXPECTED_UNIVERSE}"
        )
    if st.get("benchmark") != EXPECTED_BENCHMARK:
        raise AssertionError(
            f"Study {study_id} benchmark mismatch: {st.get('benchmark')} != {EXPECTED_BENCHMARK}"
        )
    if st.get("neutralize") != EXPECTED_NEUTRALIZE:
        raise AssertionError(
            f"Study {study_id} neutralize mismatch: {st.get('neutralize')} != {EXPECTED_NEUTRALIZE}"
        )
    if abs(float(st.get("fee_bps", -1.0)) - EXPECTED_FEE_BPS) > 1e-9:
        raise AssertionError(
            f"Study {study_id} fee_bps mismatch: {st.get('fee_bps')} != {EXPECTED_FEE_BPS}"
        )
    if st.get("holdout_policy") != "rolling_continuation":
        raise AssertionError(
            f"Study {study_id} holdout_policy mismatch: {st.get('holdout_policy')}"
        )
    if st.get("ignore_discovery_watermark") is not False:
        raise AssertionError(
            f"Study {study_id} ignore_discovery_watermark must be False"
        )
    if st.get("is_default") is not False:
        raise AssertionError(f"Study {study_id} is_default must be False")
    return {
        **guard,
        "universe": str(st["universe"]),
        "benchmark": str(st["benchmark"]),
        "neutralize": str(st["neutralize"]),
        "exec_price": str(st["exec_price"]),
        "min_list_days": int(st["min_list_days"]),
        "holdout_policy": str(st["holdout_policy"]),
        "ignore_discovery_watermark": bool(st["ignore_discovery_watermark"]),
        "is_default": bool(st["is_default"]),
    }


def build_rolling_factor_set_spec(
    set_name: str,
    parent_set_id: int,
) -> dict[str, Any]:
    """Build causal 2y-rolling 5d factor-set spec (omits round_trip_cost_bps per PR #255)."""
    cfg = ROLLING_SET_DEFS[set_name]
    spec: dict[str, Any] = {
        "parent_set_id": int(parent_set_id),
        "accepted_only": False,
        "exact_orthogonal": True,
        "exclude_field_groups": ["ownership", "etf"],
        "exclude_sources": ["manual"],
        "max_abs_corr_vol": 0.25,
        "max_corr_vol": 0.25,
        "min_corr_vol": -0.25,
        "max_abs_rank_corr": 0.55,
        "max_discovery_end_date": DISCOVERY_MAX_DATE,
        "max_factors": int(cfg["max_factors"]),
        "max_tie_ratio": 0.2,
        "max_two_sided_turnover": float(cfg["max_two_sided_turnover"]),
        "min_coverage": 0.75,
        "min_net_top5_excess_5d": 0.001,
        "min_top5_ir_5d": 0.4,
        "sort_by": "net_top5_excess_5d",
        "rolling": {
            "auto_import_global": False,
            "eval_horizon": 5,
            "head_quantile": 0.05,
            "max_replacements": 8,
            "step_bars": 242,
            "watermark_mode": "segment_end",
            "window_bars": 484,
        },
    }
    assert "round_trip_cost_bps" not in spec
    assert spec["exclude_sources"] == ["manual"]
    return spec


def build_combine_overrides(combine_name: str) -> dict[str, Any]:
    """Build deterministic combine override JSON payload for Phase 3."""
    cfg = COMBINE_DEFS[combine_name]
    ov: dict[str, Any] = {
        "label_horizon": 5,
        "post_neutralize": {
            "style": "vol",
            "controls": "sector_size",
            "lookback_days": 60,
            "strength": float(cfg["strength"]),
        },
    }
    if cfg.get("signal_ema_halflife") is not None:
        ov["signal_ema_halflife"] = float(cfg["signal_ema_halflife"])
    if cfg.get("lgbm") is not None:
        ov["lgbm"] = dict(cfg["lgbm"])
    return ov


def extract_gain_concentration(
    feature_importance: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """Compute top-1 and top-5 feature concentration strictly by `gain_share` descending."""
    if not feature_importance:
        return {
            "feature_count": 0,
            "sum_gain_share": 0.0,
            "top1_gain_share": None,
            "top5_gain_share": None,
            "top5_features": [],
        }
    rows = sorted(
        feature_importance,
        key=lambda r: float(r.get("gain_share") or 0.0),
        reverse=True,
    )
    shares = [float(r.get("gain_share") or 0.0) for r in rows]
    top5 = [
        {
            "factor_id": int(r["factor_id"]),
            "name": str(r.get("name") or f"F#{r['factor_id']}"),
            "gain_share": round(float(r.get("gain_share") or 0.0), 6),
            "split_share": round(float(r.get("split_share") or 0.0), 6),
            "active_folds": int(r.get("active_folds") or 0),
            "total_folds": int(r.get("total_folds") or 0),
        }
        for r in rows[:5]
    ]
    return {
        "feature_count": len(rows),
        "sum_gain_share": round(sum(shares), 6),
        "top1_gain_share": round(shares[0], 6),
        "top5_gain_share": round(sum(shares[:5]), 6),
        "top5_features": top5,
    }


def extract_sanitized_signal_metrics(
    factor_payload: dict[str, Any],
    combine_payload: dict[str, Any],
    *,
    combine_name: str,
) -> dict[str, Any]:
    """Extract strictly in-sample signal metrics without emitting any `eval`/`evals` keys."""
    factor_meta = factor_payload["factor"]
    ev = factor_payload["eval"]
    end_date = str(ev.get("end_date") or "")[:10]
    if not end_date or end_date >= OOS_CUTOFF:
        raise AssertionError(f"OOS FIREWALL VIOLATION on {combine_name}: end_date={end_date}")
    if str(ev.get("universe") or "") != EXPECTED_UNIVERSE:
        raise AssertionError(
            f"Universe mismatch on {combine_name}: {ev.get('universe')} != {EXPECTED_UNIVERSE}"
        )
    fee_bps = float(ev.get("fee_bps", -1.0))
    if abs(fee_bps - EXPECTED_FEE_BPS) > 1e-9:
        raise AssertionError(f"fee_bps mismatch on {combine_name}: {fee_bps}")

    yearly_map: dict[str, dict[str, float]] = {}
    eval_list = factor_payload.get("evals") or []
    detail = eval_list[0].get("detail") if eval_list and isinstance(eval_list[0], dict) else None
    for yb in (detail or {}).get("yearly_breakdown") or []:
        yr = str(int(yb["year"]))
        if int(yr) >= 2025:
            raise AssertionError(f"OOS FIREWALL VIOLATION in yearly_breakdown: year={yr}")
        yearly_map[yr] = {
            "ann_excess_pct": round(float(yb.get("ann_excess_return") or 0.0) * 100.0, 2),
            "total_excess_pct": round(float(yb.get("total_excess_return") or 0.0) * 100.0, 2),
        }

    lgbm_spec = factor_payload.get("lgbm_spec") or {}
    cfg = COMBINE_DEFS[combine_name]
    gain_conc = extract_gain_concentration(lgbm_spec.get("feature_importance"))

    return {
        "combine_name": combine_name,
        "combine_id": int(combine_payload["id"]),
        "factor_id": int(factor_meta["id"]),
        "factor_name": str(factor_meta.get("name") or combine_name),
        "factor_kind": str(factor_meta.get("kind") or ""),
        "factor_set_id": int(combine_payload["factor_set_id"]),
        "factor_set_name": str(combine_payload.get("factor_set_name") or ""),
        "model_type": cfg["model_type"],
        "signal_ema_halflife": cfg["signal_ema_halflife"],
        "universe": str(ev["universe"]),
        "fee_bps": fee_bps,
        "period_end": end_date,
        "avg_pool_count": round(float(ev.get("avg_pool_count") or 0.0), 1),
        "coverage": round(float(ev.get("coverage") or 0.0), 4),
        "done_folds": int(combine_payload.get("done_folds") or 0),
        "total_folds": int(combine_payload.get("total_folds") or 0),
        "signal_metrics": {
            "ir": round(float(ev.get("ir") or 0.0), 3),
            "calmar": round(float(ev.get("calmar") or 0.0), 3),
            "max_dd_pct": round(float(ev.get("max_drawdown") or 0.0) * 100.0, 2),
            "ann_excess_pct": round(float(ev.get("ann_excess_return") or 0.0) * 100.0, 2),
            "rank_ic_mean": round(float(ev.get("rank_ic_mean") or 0.0), 5),
            "top5_5d_pct": round(float(ev.get("top5_ann_excess_5d") or 0.0) * 100.0, 2),
            "top5_ir_5d": round(float(ev.get("top5_ir_5d") or 0.0), 3),
            "top10_5d_pct": round(float(ev.get("top10_ann_excess_5d") or 0.0) * 100.0, 2),
            "top10_ir_5d": round(float(ev.get("top10_ir_5d") or 0.0), 3),
            "top10_20d_pct": round(float(ev.get("top10_ann_excess_20d") or 0.0) * 100.0, 2),
            "top10_ir_20d": round(float(ev.get("top10_ir_20d") or 0.0), 3),
            "two_sided_turnover": round(float(ev.get("two_sided_turnover") or 0.0), 4),
            "top10_one_sided_to_5d": round(float(ev.get("top10_one_sided_turnover_5d") or 0.0), 4),
            "corr_vol": round(float(ev.get("corr_vol") or 0.0), 4),
            "corr_size": round(float(ev.get("corr_size") or 0.0), 4),
            "corr_liq": round(float(ev.get("corr_liq") or 0.0), 4),
            "y2022_excess_pct": yearly_map.get("2022", {}).get("ann_excess_pct"),
            "y2024_excess_pct": yearly_map.get("2024", {}).get("ann_excess_pct"),
            "yearly_excess": yearly_map,
        },
        "gain_concentration": gain_conc,
    }


def build_h33a_backtest_command(
    *,
    study: int,
    run_name: str,
    combo_key: str,
    regime_key: str,
    factor_id_map: dict[str, int],
    capital_m: int = 100,
    slippage_bps: int = 15,
    future_slippage_ticks: int = 1,
    build_id: int = FROZEN_BUILD_ID,
    tags: list[str] | None = None,
    wait_timeout_secs: int = 1800,
) -> list[str]:
    """Build exact `qsuite backtest run` command for pure CSI 300+500 (`satellite_max_pct=0`)."""
    slot_cfg = SLOT_COMBO_DEFS[combo_key]
    reg_cfg = REGIME_DEFS[regime_key]
    total_cash = capital_m * 1_000_000
    stock_cash = round(total_cash * float(reg_cfg["stock_share"]))
    fut_cash = total_cash - stock_cash

    cmd: list[str] = [
        resolve_qsuite_bin(),
        "backtest",
        "run",
        "--study",
        str(study),
        "--strategy",
        FROZEN_STRATEGY,
        "--build-id",
        str(build_id),
        "--name",
        run_name,
        "--factor",
        f"alpha={int(factor_id_map[slot_cfg['alpha']])}",
    ]
    if slot_cfg.get("alpha_b") is not None:
        cmd.extend(["--factor", f"alpha_b={int(factor_id_map[slot_cfg['alpha_b']])}"])
    if slot_cfg.get("alpha_c") is not None:
        cmd.extend(["--factor", f"alpha_c={int(factor_id_map[slot_cfg['alpha_c']])}"])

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
            "0.02",
            "--holdings-attribution",
            "--wait",
            "--wait-timeout-secs",
            str(wait_timeout_secs),
            "--json",
        ]
    )
    for tag in tags or ["v2_h33a_native_csi800", combo_key.lower(), regime_key, f"{slippage_bps}bps"]:
        cmd.extend(["--tag", tag])

    params: dict[str, str] = {
        "alpha_b_weight_pct": str(slot_cfg["alpha_b_weight_pct"] if slot_cfg.get("alpha_b") else 0),
        "alpha_c_weight_pct": str(slot_cfg["alpha_c_weight_pct"] if slot_cfg.get("alpha_c") else 0),
        "beta_prior_shrink_pct": "25",
        "beta_window_days": "120",
        "cap_balance_mode": "NONE",
        "cost_buffer_bps": str(reg_cfg["cost_buffer_bps"]),
        "dd_guard_enabled": "false",
        "deadband_bps": str(reg_cfg["deadband_bps"]),
        "exclude_star": "true",
        "fut_max_share_bps": str(reg_cfg["fut_max_share_bps"]),
        "fut_min_share_bps": str(reg_cfg["fut_min_share_bps"]),
        "fut_target_share_bps": str(reg_cfg["fut_target_share_bps"]),
        "hedge_mode": str(reg_cfg["hedge_mode"]),
        "hedge_ratio_pct": str(reg_cfg["hedge_ratio_pct"]),
        "hold_buffer_k": str(reg_cfg["hold_buffer_k"]),
        "max_sector_pct": "20",
        "max_single_weight_bps": "300",
        "max_stock_weight_bps": "9700",
        "min_avg_amount_wan": "3000",
        "min_circ_cap_yi": "20",
        "min_list_days": "60",
        "rebalance_days": str(reg_cfg["rebalance_days"]),
        "risk_tier": "CUSTOM",
        "roll_lead_days": "5",
        "roll_policy": "FIXED_D_MINUS",
        "roll_split_days": "3",
        "satellite_max_pct": "0",
        "top_k": str(reg_cfg["top_k"]),
        "vol_ortho_lambda_pct": "0",
        "vol_ortho_window": "20",
        "weight_mode": "EQUAL",
    }
    for k, v in sorted(params.items()):
        cmd.extend(["--param", f"{k}={v}"])
    return cmd


def sanitize_snapshot_keys(obj: Any) -> Any:
    """Recursively ensure no forbidden `eval` / `evals` dict keys appear."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in FORBIDDEN_SNAPSHOT_KEYS:
                raise AssertionError(f"FORBIDDEN SNAPSHOT KEY DETECTED: {k!r}")
            out[str(k)] = sanitize_snapshot_keys(v)
        return out
    if isinstance(obj, list):
        return [sanitize_snapshot_keys(x) for x in obj]
    return obj


def assert_sanitized_snapshot(obj: Any, *, allow_doc_date_keys: frozenset[str] = frozenset()) -> None:
    """Hard recursive assertion: zero `eval`/`evals` keys and zero unwhitelisted >=2025 dates."""

    def _walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                ks = str(k)
                if ks.lower() in FORBIDDEN_SNAPSHOT_KEYS:
                    raise AssertionError(f"FORBIDDEN KEY {ks!r} at {path}.{ks}")
                if ks in allow_doc_date_keys:
                    continue
                _walk(v, f"{path}.{ks}")
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                _walk(item, f"{path}[{idx}]")
        elif isinstance(node, str):
            m = _OOS_DATE_RE.search(node)
            if m:
                raise AssertionError(f"UNWHITELISTED >=2025 DATE {m.group(0)!r} at {path}: {node}")

    _walk(obj, "$")


# ---------------------------------------------------------------------------
# Subprocess Helpers & Analysis Pipeline
# ---------------------------------------------------------------------------
def _run_qsuite_json(args: list[str]) -> Any:
    proc = subprocess.run(
        [resolve_qsuite_bin(), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"qsuite failed (rc={proc.returncode}): {' '.join(args[:6])}\n"
            f"STDOUT: {proc.stdout[:1200]}\nSTDERR: {proc.stderr[:600]}"
        )
    return json.loads(proc.stdout)


def _analyze_one_bt(
    bt_id: int,
    *,
    study: int,
    run_key: str,
    combo_key: str,
    regime_key: str,
    export_base: Path,
    pit_df: pd.DataFrame,
    pit_source: str,
    is_baseline: bool = False,
) -> dict[str, Any]:
    _hydrate_cached_exports([bt_id], export_base)
    rec = extract_run_record(bt_id, study)
    data, pos = load_export_bundle(bt_id, study, export_base)
    assert_oos_clean(pos["trade_date"], f"BT#{bt_id}:positions")
    ec = data["equity_curve"]
    assert_oos_clean([r["trade_date"] for r in ec], f"BT#{bt_id}:equity_curve")

    summary = data["summary"]
    m = summary["metrics"]
    params = summary.get("params") or {}
    yearly_map = {str(int(y["year"])): round(float(y["total_return"]) * 100.0, 2) for y in m.get("yearly", [])}
    pos_cnt = sum(1 for v in yearly_map.values() if v > 0.0)
    pos_years = f"{pos_cnt}/{len(yearly_map)}"

    tb = compute_three_bucket_attribution(bt_id, study, export_base, rec, pit_df, pit_source)
    buckets_by_name = {str(b["bucket"]): b for b in tb["buckets"]}
    b300 = buckets_by_name["300"]
    b500 = buckets_by_name["500"]
    bother = buckets_by_name["other"]
    b_total = buckets_by_name.get("total") or {}
    pure_stock_cagr_pct = b_total.get("standalone_cagr_pct")
    pure_stock_cagr = float(pure_stock_cagr_pct) / 100.0 if pure_stock_cagr_pct is not None else None
    ident = compute_exact_pnl_identity(rec, pure_stock_cagr, study)
    assert_pnl_identity_closed(ident, bt_id, max_err_wan=0.05)

    mc_peak = compute_window_ret_mdd_from_curve(ec, start=MICROCAP_PEAK_START, end=MICROCAP_PEAK_END)
    mc_2m = compute_window_ret_mdd_from_curve(ec, start=MICROCAP_PEAK_START, end=MICROCAP_2M_END)
    sq = compute_924_squeeze_diagnostics(bt_id, study, export_base, record=rec)
    w924 = sq.get("window_924") or {}

    tel = rec.get("telemetry") or {}
    mean_if_pct = float(tel.get("mean_if_pct") or 0.0)
    mean_ic_pct = float(tel.get("mean_ic_pct") or 0.0)
    if_share_pct = compute_if_notional_share_pct(mean_if_pct, mean_ic_pct)
    ann_drag_eq_pct = float(ident.get("exact_basis_drag_ann_pct") or 0.0)
    total_short_pct = mean_if_pct + mean_ic_pct
    ann_drag_per100s_pct = compute_iso_notional_drag_pct(ann_drag_eq_pct, total_short_pct)

    bp63 = evaluate_blueprint_63(
        {
            "bt": int(bt_id),
            "if_share_of_short_pct": float(if_share_pct or 0.0),
            "w_other_pct": float(bother["recon_weight_pct"]),
            "exact_basis_drag_ann_pct": ann_drag_eq_pct,
        }
    )

    return {
        "key": run_key,
        "bt": int(bt_id),
        "study_id": int(study),
        "run_name": str(summary.get("name") or run_key),
        "combo": combo_key,
        "regime": regime_key,
        "hedge_mode": str(params.get("hedge_mode") or tel.get("hedge_mode") or ""),
        "hedge_ratio_pct": int(params["hedge_ratio_pct"]) if "hedge_ratio_pct" in params else None,
        "top_k": int(params["top_k"]) if "top_k" in params else None,
        "hold_buffer_k": int(params["hold_buffer_k"]) if "hold_buffer_k" in params else None,
        "rebalance_days": int(params["rebalance_days"]) if "rebalance_days" in params else None,
        "deadband_bps": int(params["deadband_bps"]) if "deadband_bps" in params else None,
        "slippage_bps": float(rec.get("slippage_bps") or 0.0),
        "is_baseline": bool(is_baseline),
        "cagr_pct": round(float(m["cagr"]) * 100.0, 2),
        "total_return_pct": round(float(m["total_return"]) * 100.0, 2),
        "mdd_pct": round(float(m["max_drawdown"]) * 100.0, 2),
        "sharpe": round(float(m["sharpe"]), 3),
        "calmar": round(float(m["calmar"]), 3),
        "volatility_pct": round(float(m["volatility"]) * 100.0, 2),
        "turnover_x": round(float(m["turnover"]), 2),
        "stock_ann_to": round(float(tel.get("stock_ann_to") or 0.0), 2),
        "fut_ann_to": round(float(tel.get("fut_ann_to") or 0.0), 2),
        "pos_years": pos_years,
        "yearly_pct": yearly_map,
        "partial_fills": int(rec.get("partial_fills") or 0),
        "rejected": int(rec.get("rejected") or 0),
        "liquidations": int(rec.get("liquidations") or 0),
        "w_300_pct": float(b300["recon_weight_pct"]),
        "w_500_pct": float(b500["recon_weight_pct"]),
        "w_other_pct": float(bother["recon_weight_pct"]),
        "rust_w_300_pct": tb["weight_alignment"]["rust_telemetry_pct"]["300"],
        "rust_w_500_pct": tb["weight_alignment"]["rust_telemetry_pct"]["500"],
        "rust_w_other_pct": tb["weight_alignment"]["rust_telemetry_pct"]["other"],
        "pure_stock_cagr_pct": pure_stock_cagr_pct,
        "bucket_cagr_300_pct": float(b300["standalone_cagr_pct"]),
        "bucket_cagr_500_pct": float(b500["standalone_cagr_pct"]),
        "bucket_cagr_other_pct": float(bother["standalone_cagr_pct"]),
        "bucket_pnl_300_wan": float(b300["cum_pnl_wan"]),
        "bucket_pnl_500_wan": float(b500["cum_pnl_wan"]),
        "bucket_pnl_other_wan": float(bother["cum_pnl_wan"]),
        "bucket_closure_err_wan": float(tb["closure"]["closure_err_wan"]),
        "mean_if_short_pct": round(mean_if_pct, 2),
        "mean_ic_short_pct": round(mean_ic_pct, 2),
        "if_share_of_short_pct": round(float(if_share_pct), 2) if if_share_pct is not None else None,
        "ann_drag_eq_pct": round(ann_drag_eq_pct, 3),
        "ann_drag_per100s_pct": ann_drag_per100s_pct,
        "pnl_identity_residual_wan": round(float(ident.get("identity_err_wan") or 0.0), 4),
        "non_dom_fallbacks": int(tel.get("non_dom_fallbacks") or 0),
        "microcap_peak_window": mc_peak,
        "microcap_2m_window": mc_2m,
        "eod_peak_mu_924_pct": w924.get("peak_eod_mu_pct"),
        "min_maint_cov_x": w924.get("min_maint_cov_x"),
        "peak_eod_mu_924_date": w924.get("peak_eod_mu_date"),
        "bp63": bp63,
    }


def _load_bt2421_reference(repo_root: Path) -> dict[str, Any]:
    path = repo_root / H32_RESULTS_JSON_REL
    payload = json.loads(path.read_text(encoding="utf-8"))
    for row in payload.get("runs") or payload.get("matrix_rows") or []:
        if int(row.get("bt", -1)) == STUDY24_REF_4FUT_BT:
            sq = row.get("squeeze_924") or {}
            w924 = sq.get("window_924") or {}
            return {
                "key": "s24_bt2421_4fut_im_only_m0_u35_h70",
                "bt": STUDY24_REF_4FUT_BT,
                "study_id": REF_STUDY_ID,
                "strategy": "ridgeford_abs_v2_4fut (id=25, build=59)",
                "full": row.get("full"),
                "microcap_2401_02": row.get("microcap_2401_02"),
                "microcap_240102_240208": row.get("microcap_240102_240208"),
                "eod_peak_mu_924_pct": w924.get("peak_eod_mu_pct"),
                "min_maint_cov_x": w924.get("min_maint_cov_x"),
                "drag_full": row.get("drag_full"),
            }
    raise RuntimeError(f"BT#{STUDY24_REF_4FUT_BT} not found in {path}")


def _audit_rolling_set(set_name: str, set_id: int, study: int) -> dict[str, Any]:
    d = _run_qsuite_json(["factor-set", "show", "--study", str(study), str(set_id), "--json"])
    slices = d.get("slices") or []
    slice_summaries = []
    union_ids: set[int] = set()
    for sl in slices:
        wend = str(sl.get("window_end") or "")[:10]
        if wend and wend >= OOS_CUTOFF:
            raise AssertionError(f"OOS leak in FS#{set_id} slice {sl['slice_seq']}: window_end={wend}")
        fids = [int(x) for x in sl.get("factor_ids") or []]
        union_ids.update(fids)
        slice_summaries.append(
            {
                "slice_seq": int(sl["slice_seq"]),
                "effective_date": str(sl.get("effective_date") or "")[:10],
                "window_start": str(sl.get("window_start") or "")[:10],
                "window_end": wend,
                "factor_count": len(fids),
                "has_71001": 71001 in fids,
                "has_71459": 71459 in fids,
            }
        )
    return {
        "name": set_name,
        "id": int(set_id),
        "status": str(d.get("status")),
        "parent_set_id": d.get("spec", {}).get("parent_set_id"),
        "max_two_sided_turnover": d.get("spec", {}).get("max_two_sided_turnover"),
        "exclude_sources": d.get("spec", {}).get("exclude_sources"),
        "round_trip_cost_bps_present": "round_trip_cost_bps" in (d.get("spec") or {}),
        "union_count": len(union_ids),
        "slice_count": len(slices),
        "has_71001": 71001 in union_ids,
        "has_71459": 71459 in union_ids,
        "slices": slice_summaries,
        "_union_ids": sorted(union_ids),
    }


def _audit_single_factor_native(fid: int, study: int) -> dict[str, Any]:
    d = _run_qsuite_json(["factor", "show", "--study", str(study), str(fid), "--json"])
    f = d["factor"]
    ev = d["eval"]
    end_date = str(ev.get("end_date") or "")[:10]
    if end_date and end_date >= OOS_CUTOFF:
        raise AssertionError(f"OOS leak on F#{fid}: end_date={end_date}")
    return {
        "factor_id": int(fid),
        "name": str(f.get("name")),
        "source": str(f.get("source")),
        "universe": str(ev.get("universe")),
        "fee_bps": float(ev.get("fee_bps", 0.0)),
        "avg_pool_count": round(float(ev.get("avg_pool_count") or 0.0), 1),
        "ir": round(float(ev.get("ir") or 0.0), 3),
        "top5_5d_pct": round(float(ev.get("top5_ann_excess_5d") or 0.0) * 100.0, 2),
        "top5_ir_5d": round(float(ev.get("top5_ir_5d") or 0.0), 3),
        "two_sided_turnover": round(float(ev.get("two_sided_turnover") or 0.0), 4),
        "corr_vol": round(float(ev.get("corr_vol") or 0.0), 4),
        "corr_size": round(float(ev.get("corr_size") or 0.0), 4),
        "coverage": round(float(ev.get("coverage") or 0.0), 4),
        "tie_ratio": round(float(ev.get("tie_ratio") or 0.0), 4),
    }


def run_analysis(out_json: Path, *, repo_root: Path | None = None) -> dict[str, Any]:
    """Generate sanitized offline results JSON for H33a."""
    if not (PARENT_SET_IDS and ROLLING_SET_IDS and COMBINE_RUN_IDS and MATRIX_BT_IDS):
        raise RuntimeError("Frozen Study 26 IDs have not been backfilled yet.")

    root = repo_root or Path(__file__).resolve().parent.parent
    s26_guard = validate_native_study_payload(fetch_study_json(NATIVE_STUDY_ID), NATIVE_STUDY_ID)
    s24_guard = validate_study_guard_payload(fetch_study_json(REF_STUDY_ID), REF_STUDY_ID)

    # Phase 2 audit
    rolling_audit: dict[str, Any] = {}
    leg_unions: dict[str, set[int]] = {}
    for sname, sid in ROLLING_SET_IDS.items():
        info = _audit_rolling_set(sname, sid, NATIVE_STUDY_ID)
        leg = ROLLING_SET_DEFS[sname]["leg"]
        if sname == SELECTED_INTRA_SET_NAME:
            leg_unions["intra"] = set(info["_union_ids"])
        elif leg in ("fund", "flow"):
            leg_unions[leg] = set(info["_union_ids"])
        info.pop("_union_ids", None)
        rolling_audit[sname] = info

    cross_leg_overlap = {
        "fund_flow": len(leg_unions["fund"] & leg_unions["flow"]),
        "fund_intra": len(leg_unions["fund"] & leg_unions["intra"]),
        "flow_intra": len(leg_unions["flow"] & leg_unions["intra"]),
    }

    native_check_71001_71459 = {
        "71001": {
            "native_csi800": _audit_single_factor_native(71001, NATIVE_STUDY_ID),
            "study24_all_stock": _audit_single_factor_native(71001, REF_STUDY_ID),
        },
        "71459": {
            "native_csi800": _audit_single_factor_native(71459, NATIVE_STUDY_ID),
            "study24_all_stock": _audit_single_factor_native(71459, REF_STUDY_ID),
        },
    }

    # Phase 3 signal combine comparison
    combine_rows: list[dict[str, Any]] = []
    for cname, cid in COMBINE_RUN_IDS.items():
        cp = _run_qsuite_json(["combine", "show", "--study", str(NATIVE_STUDY_ID), str(cid), "--json"])
        rfid = int(cp["result_factor_id"])
        fp = _run_qsuite_json(["factor", "show", "--study", str(NATIVE_STUDY_ID), str(rfid), "--json"])
        combine_rows.append(extract_sanitized_signal_metrics(fp, cp, combine_name=cname))

    # Phase 4 backtests + PIT 3-bucket attribution
    cache = default_cache_root()
    export_base = cache / "exports"
    export_base.mkdir(parents=True, exist_ok=True)
    pit_df, pit_src = load_or_build_pit_constituents(cache)
    assert_oos_clean(pit_df["update_date"], "pit_df:update_date")

    matrix_rows: list[dict[str, Any]] = []
    row_by_key: dict[str, dict[str, Any]] = {}
    for key, bt_id in MATRIX_BT_IDS.items():
        combo_key, regime_key = key.split("__", 1)
        row = _analyze_one_bt(
            bt_id,
            study=NATIVE_STUDY_ID,
            run_key=key,
            combo_key=combo_key,
            regime_key=regime_key,
            export_base=export_base,
            pit_df=pit_df,
            pit_source=pit_src,
        )
        matrix_rows.append(row)
        row_by_key[key] = row

    slip25_rows: list[dict[str, Any]] = []
    slip25_by_key: dict[str, dict[str, Any]] = {}
    for key, bt_id in SLIPPAGE_25BPS_BT_IDS.items():
        base_key = key.removesuffix("__25bps")
        combo_key, regime_key = base_key.split("__", 1)
        row = _analyze_one_bt(
            bt_id,
            study=NATIVE_STUDY_ID,
            run_key=key,
            combo_key=combo_key,
            regime_key=regime_key,
            export_base=export_base,
            pit_df=pit_df,
            pit_source=pit_src,
        )
        slip25_rows.append(row)
        slip25_by_key[key] = row

    slippage_slope_summary: list[dict[str, Any]] = []
    for label, key_15, key_25 in SLIPPAGE_PAIRS:
        if key_15 in row_by_key and key_25 in slip25_by_key:
            r15 = row_by_key[key_15]
            r25 = slip25_by_key[key_25]
            slope = compute_slippage_slope_per_5bps(r15["cagr_pct"], r25["cagr_pct"])
            slippage_slope_summary.append(
                {
                    "label": label,
                    "bt_15bps": r15["bt"],
                    "bt_25bps": r25["bt"],
                    "stock_ann_to_15bps": r15["stock_ann_to"],
                    "cagr_15bps_pct": r15["cagr_pct"],
                    "cagr_25bps_pct": r25["cagr_pct"],
                    "mdd_15bps_pct": r15["mdd_pct"],
                    "mdd_25bps_pct": r25["mdd_pct"],
                    "slope_pct_per_5bps": slope,
                }
            )

    ref_s24_rows: list[dict[str, Any]] = []
    for bt_id, rkey in STUDY24_REF_V2_PRE_BTS:
        ref_s24_rows.append(
            _analyze_one_bt(
                bt_id,
                study=REF_STUDY_ID,
                run_key=rkey,
                combo_key="S24_REF",
                regime_key=rkey,
                export_base=export_base,
                pit_df=pit_df,
                pit_source=pit_src,
                is_baseline=True,
            )
        )

    bt2421_ref = _load_bt2421_reference(root)

    # PR #254 closure audit on top winners & controls
    pr254_rows: list[dict[str, Any]] = []
    if PR254_TARGET_KEYS:
        pr254_ids = [int(MATRIX_BT_IDS[k]) for k in PR254_TARGET_KEYS if k in MATRIX_BT_IDS]
        if pr254_ids:
            pr254_raw = run_pr254_with_delist(pr254_ids, NATIVE_STUDY_ID, export_base)
            pr254_rows = summarize_pr254_rows(pr254_raw)

    # Post-run blind-state double-check
    s26_post = validate_native_study_payload(fetch_study_json(NATIVE_STUDY_ID), NATIVE_STUDY_ID)
    s24_post = validate_study_guard_payload(fetch_study_json(REF_STUDY_ID), REF_STUDY_ID)

    # Sort matrix rows deterministically by (pos_years==6/6, calmar, sharpe, cagr)
    matrix_rows.sort(
        key=lambda r: (
            1 if r["pos_years"] == "6/6" else 0,
            float(r["calmar"]),
            float(r["sharpe"]),
            float(r["cagr_pct"]),
        ),
        reverse=True,
    )

    payload: dict[str, Any] = {
        "experiment": "H33a_native_csi800_study_and_lgbm",
        "strategy": f"{FROZEN_STRATEGY} (build_id={FROZEN_BUILD_ID})",
        "window": f"{IN_SAMPLE_START_DATE}..{IN_SAMPLE_MAX_DATE}",
        "selected_intra_set": SELECTED_INTRA_SET_NAME,
        "pit_source": pit_src,
        "study_guards": {
            "native_study_pre": s26_guard,
            "native_study_post": s26_post,
            "study24_pre": s24_guard,
            "study24_post": s24_post,
        },
        "phase2_factor_sets": {
            "parent_set_ids": PARENT_SET_IDS,
            "rolling_sets": rolling_audit,
            "cross_leg_overlap": cross_leg_overlap,
            "native_audit_71001_71459": native_check_71001_71459,
        },
        "phase3_combines": combine_rows,
        "phase4_matrix_rows": matrix_rows,
        "phase4_slippage_25bps_rows": slip25_rows,
        "phase4_slippage_slopes": slippage_slope_summary,
        "study24_reference_rows": ref_s24_rows,
        "study24_bt2421_reference": bt2421_ref,
        "pr254_closure_rows": pr254_rows,
    }
    payload = sanitize_snapshot_keys(payload)
    assert_sanitized_snapshot(payload)

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="H33a native CSI 800 runner and analyzer")
    parser.add_argument("--analyze", action="store_true", help="Run offline analysis and write JSON")
    parser.add_argument(
        "--out-json",
        type=Path,
        default=Path("docs/experiments/v2-h33a-native-csi800-study-and-lgbm-results.json"),
    )
    args = parser.parse_args()
    if args.analyze:
        payload = run_analysis(args.out_json)
        print(
            f"Wrote sanitized snapshot {args.out_json} "
            f"(combines={len(payload['phase3_combines'])}, "
            f"matrix={len(payload['phase4_matrix_rows'])}, "
            f"slip25={len(payload['phase4_slippage_25bps_rows'])}, "
            f"pr254={len(payload['pr254_closure_rows'])})"
        )
        return
    parser.error("Pass --analyze to reproduce sanitized JSON offline.")


if __name__ == "__main__":
    main()
