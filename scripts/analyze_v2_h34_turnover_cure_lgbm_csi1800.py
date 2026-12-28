#!/usr/bin/env python3
"""End-to-end runner and reproducible analyzer for Study 24 H34.

H34 executes three parallel research prongs strictly on Study 24 (Seg2 LOCKED,
in-sample `2019-01-02..2024-12-31`, zero manual factors):
  - Phase 1: Reuses ready Study 24 factor sets (`FS#116/120/125/121/106/108`),
    creates the static deduplicated union `h34_static_clean_multi_v1`
    (`FS#106 + FS#108 + FS#121`), runs 5 linear `equal_rank` combines (EMA5 &
    tighter `FS#125` flow) and 4 controlled shallow smoothed `LightGBM`
    combines (`d3/l7/n100/lr=0.04/round=60/l2=5/ema5`, including
    `min_circ_cap_yi=50` vs unfiltered control).
  - Phase 2: Focused 27-run backtest matrix across:
      * Prong A (12): `P3_eq`, `P3_to08`, `P3_ema5` with relaxed
        `hold_buffer_k in {450, 600}` and `deadband_bps in {15, 25}`.
      * Prong B (9): Linear + `>=50yi` shallow smoothed LightGBM 3-slot blends.
      * Prong C (6): Pure `CSI 1800` (`IF+IC+IM`, `U_sat=0`, `build_id=59`)
        zero-mismatch hedging (`h=70 80/20` and `h=60 85/15`, `buf=400 db=15`).
  - Phase 3: TI600 monthly PIT 5-bucket & 3-bucket pure-stock attribution
    (`<=0.05w`), exact `PR #254` trade-level closure (`<=0.01 yuan`), conditional
    8-cell Red-Team stress audits (`RT-G1..G8`), and OOS/key-sanitized JSON
    export (zero `"eval"` / `"evals"` keys, zero unwhitelisted `>=2025` dates).

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_h34_turnover_cure_lgbm_csi1800.py --study 24 --run-phase1

    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_h34_turnover_cure_lgbm_csi1800.py --study 24 --submit-matrix

    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_h34_turnover_cure_lgbm_csi1800.py --study 24 --submit-redteam

    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_h34_turnover_cure_lgbm_csi1800.py --study 24 --analyze \\
        --out-json docs/experiments/v2-h34-turnover-cure-lgbm-csi1800-results.json
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_h31b_csi800_3leg_and_im import (
    compute_dual_3_5_bucket_attribution,
    evaluate_h31b_redteam_gates,
)
from analyze_v2_h32_4fut_im_ih_hedge import (
    BUILD_ID_4FUT,
    IM_ERA_START_DATE,
    IN_SAMPLE_START_DATE,
    MICROCAP_2M_END,
    MICROCAP_2M_START,
    MICROCAP_PEAK_END,
    REDTEAM_CELL_ORDER,
    RISK_FREE_RATE,
    SPLIT_CASH_BANDS,
    STRATEGY_4FUT,
    audit_4fut_pr254_closure,
    compute_4fut_924_squeeze_diagnostics,
    compute_window_metrics_from_curve,
    compute_window_ret_mdd,
    load_or_build_pit_5bucket_constituents,
    load_or_fetch_4_index_bars,
    load_registry,
    parse_4fut_logs,
    reconstruct_4fut_daily_ledger,
    save_registry,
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
    OOS_CUTOFF,
    assert_oos_clean,
    default_cache_root,
    ensure_export,
    ensure_microcap_liq_csv,
    load_export_bundle,
)

# ---------------------------------------------------------------------------
# Constants, Contracts & Frozen Backfill Placeholders
# ---------------------------------------------------------------------------
DEFAULT_STUDY = 24
DEFAULT_MAX_WORKERS = 6
EXPECTED_FEE_BPS = 15.0
EXPECTED_NEW_DATA_LATEST_DATE = "2026-12-18"  # firewall-guard-marker
REGISTRY_FILENAME = "h34_run_registry.json"
REQUIRED_READY_FACTOR_SETS: tuple[int, ...] = (116, 120, 125, 121, 106, 108)
UNION_SOURCE_SETS: tuple[int, ...] = (106, 108, 121)
STATIC_UNION_SET_NAME = "h34_static_clean_multi_v1"

FORBIDDEN_SNAPSHOT_KEYS: frozenset[str] = frozenset({"eval", "evals"})
_OOS_DATE_RE = re.compile(r"(202[5-9]|20[3-9]\d)-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])")

LGBM_BASE_PARAMS: dict[str, Any] = {
    "max_depth": 3,
    "num_leaves": 7,
    "min_data_in_leaf": 100,
    "learning_rate": 0.04,
    "num_boost_round": 60,
    "lambda_l2": 5.0,
    "feature_fraction": 0.8,
    "bagging_fraction": 0.8,
    "bagging_freq": 1,
}

# Backfilled after live execution so `--analyze` reproduces 100% offline.
FROZEN_UNION_SET_ID: int | None = 137
FROZEN_COMBINE_IDS: dict[str, int] = {
    "s24_fund_ema5": 6131,
    "s24_intra_ema5": 6132,
    "s24_flow_to08_ema5": 6133,
    "s24_flow_to08_raw": 6134,
    "s24_lgbm50yi_accfund_d3_ema5": 6135,
    "s24_all800_ema5": 6136,
    "s24_lgbm50yi_csi800_d3_ema5": 6137,
    "s24_lgbm50yi_multi_d3_ema5": 6138,
    "s24_lgbm_all_multi_d3_ema5": 6139,
}
FROZEN_FACTOR_IDS: dict[str, int] = {
    "s24_all800_ema5": 72104,
    "s24_fund_ema5": 72105,
    "s24_flow_to08_raw": 72106,
    "s24_flow_to08_ema5": 72107,
    "s24_intra_ema5": 72108,
    "s24_lgbm50yi_accfund_d3_ema5": 72109,
    "s24_lgbm50yi_csi800_d3_ema5": 72110,
    "s24_lgbm_all_multi_d3_ema5": 72111,
    "s24_lgbm50yi_multi_d3_ema5": 72112,
}
FROZEN_COMBINE_PREDICT_SCOPES: dict[str, str | None] = {
    "s24_all800_ema5": None,
    "s24_flow_to08_ema5": None,
    "s24_flow_to08_raw": None,
    "s24_fund_ema5": None,
    "s24_intra_ema5": None,
    "s24_lgbm50yi_accfund_d3_ema5": "all",
    "s24_lgbm50yi_csi800_d3_ema5": "all",
    "s24_lgbm50yi_multi_d3_ema5": "all",
    "s24_lgbm_all_multi_d3_ema5": None,
}
FROZEN_BEST_LGBM50YI_KEY: str | None = "s24_lgbm50yi_accfund_d3_ema5"
FROZEN_BT_IDS: dict[str, int] = {
    "pa_p3eq_b450_d15__mv_h50": 2495,
    "pa_p3eq_b600_d25__cm3_u35_h70": 2496,
    "pa_p3eq_b600_d25__mv_h40": 2497,
    "pa_p3eq_b450_d15__mv_h40": 2498,
    "pa_p3eq_b600_d25__mv_h50": 2499,
    "pa_p3to08_b450_d15__mv_h50": 2500,
    "pa_p3to08_b450_d15__mv_h40": 2501,
    "pa_p3ema5_b450_d15__mv_h50": 2502,
    "pa_p3to08_b450_d15__cm3_u35_h70": 2503,
    "pa_p3ema5_b450_d15__cm3_u35_h70": 2504,
    "pa_p3ema5_b450_d15__mv_h40": 2505,
    "pc_p3to08__cm3_u0_h70_8020": 2506,
    "pc_cur__cm3_u0_h70_8020": 2507,
    "pc_p3to08__cm3_u0_h60_8515": 2508,
    "pa_p3eq_b450_d15__cm3_u35_h70": 2509,
    "pc_cur__cm3_u0_h60_8515": 2510,
    "pb_ens_cur_lgbm__mv_h40": 2511,
    "pb_ens_cur_lgbm__mv_h50": 2512,
    "pb_ens_cur_lgbm__cm3_u35_h70": 2513,
    "pb_ens_csi800_lgbm__mv_h50": 2514,
    "pb_ens_csi800_lgbm__cm3_u35_h70": 2515,
    "pb_ens_pure800_lgbm__cm3_u35_h70": 2516,
    "pb_ens_pure800_lgbm__mv_h40": 2517,
    "pb_ens_pure800_lgbm__mv_h50": 2518,
    "pc_ens_cur_lgbm__cm3_u0_h70_8020": 2519,
    "pc_ens_cur_lgbm__cm3_u0_h60_8515": 2520,
    "pb_ens_csi800_lgbm__mv_h40": 2521,
    "pa_p3eq_b450_d15__mv_h45": 2522,
    "pa_p3eq_b450_d15__cm3_u35_h60": 2526,
    "pa_p3to08_b450_d15__cm3_u35_h60": 2529,
}
FROZEN_REDTEAM_GRIDS: dict[str, dict[str, int]] = {
    "pa_p3eq_b450_d15__mv_h40": {
        "50m_r1": 2525,
        "100m_r1": 2498,
        "200m_r1": 2528,
        "200m_r3a": 2523,
        "300m_r3a": 2524,
        "100m_25bps_r1": 2527,
        "100m_3t_r1": 2531,
        "worst_200m_25bps_3t_r3a": 2530,
    },
    "pa_p3eq_b450_d15__mv_h45": {
        "50m_r1": 2534,
        "100m_r1": 2522,
        "200m_r1": 2535,
        "200m_r3a": 2536,
        "300m_r3a": 2532,
        "100m_25bps_r1": 2533,
        "100m_3t_r1": 2537,
        "worst_200m_25bps_3t_r3a": 2539,
    },
    "pa_p3eq_b450_d15__mv_h50": {
        "50m_r1": 2553,
        "100m_r1": 2495,
        "200m_r1": 2555,
        "200m_r3a": 2556,
        "300m_r3a": 2554,
        "100m_25bps_r1": 2557,
        "100m_3t_r1": 2558,
        "worst_200m_25bps_3t_r3a": 2560,
    },
    "pa_p3eq_b450_d15__cm3_u35_h70": {
        "50m_r1": 2541,
        "100m_r1": 2509,
        "200m_r1": 2540,
        "200m_r3a": 2538,
        "300m_r3a": 2543,
        "100m_25bps_r1": 2544,
        "100m_3t_r1": 2542,
        "worst_200m_25bps_3t_r3a": 2545,
    },
    "pa_p3eq_b450_d15__cm3_u35_h60": {
        "50m_r1": 2559,
        "100m_r1": 2526,
        "200m_r1": 2561,
        "200m_r3a": 2562,
        "300m_r3a": 2566,
        "100m_25bps_r1": 2563,
        "100m_3t_r1": 2564,
        "worst_200m_25bps_3t_r3a": 2565,
    },
    "pa_p3to08_b450_d15__cm3_u35_h70": {
        "50m_r1": 2546,
        "100m_r1": 2503,
        "200m_r1": 2547,
        "200m_r3a": 2549,
        "300m_r3a": 2548,
        "100m_25bps_r1": 2550,
        "100m_3t_r1": 2551,
        "worst_200m_25bps_3t_r3a": 2552,
    },
}
FROZEN_REDTEAM_DEFERRAL: dict[str, Any] = {
    "status": "RESOLVED_COMPLETED",
    "historical_lock_failed_task_ids": [*range(6167, 6190), *range(6205, 6212)],
    "server_build_id": "6f959fbfc248-linux-x86_64",
    "manifest_id": "2bfbc89a1090c5cbc7d8cfa1b8feb88ba1b092945e7e31f3ee0e4adc5ed1a6d9",
    "phase3_total_new_runs": 45,
    "phase3_task_ranges": ["6190..6204", "6213..6217", "6219..6226", "6228..6244"],
    "phase3_bt_range": "2522..2566",
    "final_25_verified_count": 25,
    "final_25_task_ranges": ["6219..6226", "6228..6244"],
    "final_25_bt_range": "2542..2566",
}

# Phase 1: 9 combines (5 linear equal_rank + 4 shallow smoothed LightGBM)
PHASE1_COMBINE_SPECS: list[dict[str, Any]] = [
    {
        "key": "s24_flow_to08_raw",
        "factor_set": 125,
        "model_type": "equal_rank",
        "strength": 0.50,
        "signal_ema_halflife": None,
        "min_circ_cap_yi": None,
        "predict_scope": None,
        "lgbm": None,
        "desc": "FS#125 flow_to08 equal_rank raw (s=0.50)",
    },
    {
        "key": "s24_flow_to08_ema5",
        "factor_set": 125,
        "model_type": "equal_rank",
        "strength": 0.50,
        "signal_ema_halflife": 5.0,
        "min_circ_cap_yi": None,
        "predict_scope": None,
        "lgbm": None,
        "desc": "FS#125 flow_to08 equal_rank EMA5 (s=0.50)",
    },
    {
        "key": "s24_fund_ema5",
        "factor_set": 120,
        "model_type": "equal_rank",
        "strength": 0.15,
        "signal_ema_halflife": 5.0,
        "min_circ_cap_yi": None,
        "predict_scope": None,
        "lgbm": None,
        "desc": "FS#120 fund equal_rank EMA5 (s=0.15)",
    },
    {
        "key": "s24_intra_ema5",
        "factor_set": 116,
        "model_type": "equal_rank",
        "strength": 0.35,
        "signal_ema_halflife": 5.0,
        "min_circ_cap_yi": None,
        "predict_scope": None,
        "lgbm": None,
        "desc": "FS#116 intra equal_rank EMA5 (s=0.35)",
    },
    {
        "key": "s24_all800_ema5",
        "factor_set": 121,
        "model_type": "equal_rank",
        "strength": 0.50,
        "signal_ema_halflife": 5.0,
        "min_circ_cap_yi": None,
        "predict_scope": None,
        "lgbm": None,
        "desc": "FS#121 all800 equal_rank EMA5 (s=0.50)",
    },
    {
        "key": "s24_lgbm50yi_csi800_d3_ema5",
        "factor_set": 121,
        "model_type": "lgbm",
        "strength": 0.50,
        "signal_ema_halflife": 5.0,
        "min_circ_cap_yi": 50.0,
        "predict_scope": "all",
        "lgbm": dict(LGBM_BASE_PARAMS),
        "desc": "FS#121 LightGBM d3/l7/n100/l2=5/ema5 (>=50yi)",
    },
    {
        "key": "s24_lgbm50yi_accfund_d3_ema5",
        "factor_set": 106,
        "model_type": "lgbm",
        "strength": 0.50,
        "signal_ema_halflife": 5.0,
        "min_circ_cap_yi": 50.0,
        "predict_scope": "all",
        "lgbm": dict(LGBM_BASE_PARAMS),
        "desc": "FS#106 accfund LightGBM d3/l7/n100/l2=5/ema5 (>=50yi)",
    },
    {
        "key": "s24_lgbm50yi_multi_d3_ema5",
        "factor_set": STATIC_UNION_SET_NAME,
        "model_type": "lgbm",
        "strength": 0.50,
        "signal_ema_halflife": 5.0,
        "min_circ_cap_yi": 50.0,
        "predict_scope": "all",
        "lgbm": dict(LGBM_BASE_PARAMS),
        "desc": "Static union multi LightGBM d3/l7/n100/l2=5/ema5 (>=50yi)",
    },
    {
        "key": "s24_lgbm_all_multi_d3_ema5",
        "factor_set": STATIC_UNION_SET_NAME,
        "model_type": "lgbm",
        "strength": 0.50,
        "signal_ema_halflife": 5.0,
        "min_circ_cap_yi": None,
        "predict_scope": None,
        "lgbm": dict(LGBM_BASE_PARAMS),
        "desc": "Static union multi LightGBM d3/l7/n100/l2=5/ema5 (unfiltered control)",
    },
]
PHASE1_COMBINE_MAP: dict[str, dict[str, Any]] = {s["key"]: s for s in PHASE1_COMBINE_SPECS}

# Read-only reference baselines (never rerun).
BASELINE_SPECS: list[dict[str, Any]] = [
    {
        "key": "baseline__bt2448",
        "bt": 2448,
        "prong": "BASE",
        "block": "BASE_H31B",
        "regime_family": "MV",
        "strategy": FROZEN_STRATEGY,
        "build_id": FROZEN_BUILD_ID,
        "signal": "P3_eq",
        "signals": "72089/72079/72090",
        "weights_label": "34/33/33",
        "hedge_mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 40,
        "top_k": 80,
        "hold_buffer_k": 250,
        "deadband_bps": 15,
        "split": "85/15",
        "is_baseline": True,
        "label": "基线 BT#2448 (MV h40 k80 buf250 P3_eq)",
    },
    {
        "key": "baseline__bt2451",
        "bt": 2451,
        "prong": "BASE",
        "block": "BASE_H31B",
        "regime_family": "MV",
        "strategy": FROZEN_STRATEGY,
        "build_id": FROZEN_BUILD_ID,
        "signal": "P3_eq",
        "signals": "72089/72079/72090",
        "weights_label": "34/33/33",
        "hedge_mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 50,
        "top_k": 80,
        "hold_buffer_k": 250,
        "deadband_bps": 15,
        "split": "85/15",
        "is_baseline": True,
        "label": "基线 BT#2451 (MV h50 k80 buf250 P3_eq)",
    },
    {
        "key": "baseline__bt2440",
        "bt": 2440,
        "prong": "BASE",
        "block": "BASE_H31B",
        "regime_family": "CM3",
        "strategy": STRATEGY_4FUT,
        "build_id": BUILD_ID_4FUT,
        "signal": "P3_eq",
        "signals": "72089/72079/72090",
        "weights_label": "34/33/33",
        "hedge_mode": "CONSTITUENT_MATCHED",
        "u_sat": 35,
        "h": 70,
        "top_k": 80,
        "hold_buffer_k": 250,
        "deadband_bps": 15,
        "split": "85/15",
        "enable_ih": 0,
        "enable_im": 1,
        "pre_im_cap_mode": 0,
        "is_baseline": True,
        "label": "基线 BT#2440 (CM3 U35 h70 k80 buf250 P3_eq)",
    },
    {
        "key": "baseline__bt2439",
        "bt": 2439,
        "prong": "BASE",
        "block": "BASE_H31B",
        "regime_family": "CM3",
        "strategy": STRATEGY_4FUT,
        "build_id": BUILD_ID_4FUT,
        "signal": "CUR_k80",
        "signals": "68490/66308",
        "weights_label": "40/60",
        "hedge_mode": "CONSTITUENT_MATCHED",
        "u_sat": 35,
        "h": 70,
        "top_k": 80,
        "hold_buffer_k": 250,
        "deadband_bps": 15,
        "split": "85/15",
        "enable_ih": 0,
        "enable_im": 1,
        "pre_im_cap_mode": 0,
        "is_baseline": True,
        "label": "基线 BT#2439 (CM3 U35 h70 k80 buf250 CUR)",
    },
    {
        "key": "baseline__bt2332",
        "bt": 2332,
        "prong": "BASE",
        "block": "BASE_CURR",
        "regime_family": "MV",
        "strategy": FROZEN_STRATEGY,
        "build_id": FROZEN_BUILD_ID,
        "signal": "CUR_k120",
        "signals": "68490/66308",
        "weights_label": "40/60",
        "hedge_mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 50,
        "top_k": 120,
        "hold_buffer_k": 350,
        "deadband_bps": 15,
        "split": "85/15",
        "is_baseline": True,
        "label": "现役基线 BT#2332 (MV h50 k120 buf350 CUR)",
    },
    {
        "key": "baseline__bt2365",
        "bt": 2365,
        "prong": "BASE",
        "block": "BASE_CURR",
        "regime_family": "CM2",
        "strategy": FROZEN_STRATEGY,
        "build_id": FROZEN_BUILD_ID,
        "signal": "CUR_k120",
        "signals": "68490/66308",
        "weights_label": "40/60",
        "hedge_mode": "CONSTITUENT_MATCHED",
        "u_sat": 35,
        "h": 80,
        "top_k": 120,
        "hold_buffer_k": 350,
        "deadband_bps": 15,
        "split": "85/15",
        "is_baseline": True,
        "label": "现役基线 BT#2365 (CM2 U35 h80 k120 buf350 CUR)",
    },
    {
        "key": "baseline__bt2405",
        "bt": 2405,
        "prong": "BASE",
        "block": "BASE_H31A",
        "regime_family": "MV",
        "strategy": FROZEN_STRATEGY,
        "build_id": FROZEN_BUILD_ID,
        "signal": "CUR_k80",
        "signals": "68490/66308",
        "weights_label": "40/60",
        "hedge_mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 40,
        "top_k": 80,
        "hold_buffer_k": 250,
        "deadband_bps": 15,
        "split": "85/15",
        "is_baseline": True,
        "label": "基线 BT#2405 (MV h40 k80 buf250 CUR)",
    },
    {
        "key": "baseline__bt2406",
        "bt": 2406,
        "prong": "BASE",
        "block": "BASE_CSI800",
        "regime_family": "CM2",
        "strategy": FROZEN_STRATEGY,
        "build_id": FROZEN_BUILD_ID,
        "signal": "CUR_k80",
        "signals": "68490/66308",
        "weights_label": "40/60",
        "hedge_mode": "CONSTITUENT_MATCHED",
        "u_sat": 0,
        "h": 80,
        "top_k": 80,
        "hold_buffer_k": 250,
        "deadband_bps": 15,
        "split": "85/15",
        "is_baseline": True,
        "label": "基线 BT#2406 (纯CSI800 U0 h80 85/15 CUR)",
    },
    {
        "key": "baseline__bt2438",
        "bt": 2438,
        "prong": "BASE",
        "block": "BASE_CSI800",
        "regime_family": "CM2",
        "strategy": FROZEN_STRATEGY,
        "build_id": FROZEN_BUILD_ID,
        "signal": "P3_eq",
        "signals": "72089/72079/72090",
        "weights_label": "34/33/33",
        "hedge_mode": "CONSTITUENT_MATCHED",
        "u_sat": 0,
        "h": 80,
        "top_k": 80,
        "hold_buffer_k": 250,
        "deadband_bps": 15,
        "split": "80/20",
        "is_baseline": True,
        "label": "基线 BT#2438 (纯CSI800 U0 h80 80/20 P3_eq)",
    },
    {
        "key": "baseline__bt2427",
        "bt": 2427,
        "prong": "BASE",
        "block": "BASE_CSI1800",
        "regime_family": "CM3",
        "strategy": STRATEGY_4FUT,
        "build_id": BUILD_ID_4FUT,
        "signal": "CUR_k120",
        "signals": "68490/66308",
        "weights_label": "40/60",
        "hedge_mode": "CONSTITUENT_MATCHED",
        "u_sat": 0,
        "h": 80,
        "top_k": 120,
        "hold_buffer_k": 350,
        "deadband_bps": 15,
        "split": "80/20",
        "enable_ih": 1,
        "enable_im": 1,
        "pre_im_cap_mode": 0,
        "is_baseline": True,
        "label": "基线 BT#2427 (纯CSI1800 4F U0 h80 80/20 k120)",
    },
]


# ---------------------------------------------------------------------------
# CLI, Guard & Recursive Sanitizer Helpers
# ---------------------------------------------------------------------------
def resolve_qsuite_bin() -> str:
    """Resolve `qsuite` binary without hardcoding personal home directories."""
    found = shutil.which("qsuite")
    if found:
        return found
    return str(Path.home() / ".local" / "bin" / "qsuite")


def default_registry_path() -> Path:
    return default_cache_root() / REGISTRY_FILENAME


def _run_qsuite_json(args: list[str], *, timeout: int = 180) -> Any:
    cmd = [resolve_qsuite_bin(), *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"qsuite failed (rc={proc.returncode}): {' '.join(cmd)}\n"
            f"stdout={proc.stdout[-1200:]}\nstderr={proc.stderr[-1200:]}"
        )
    return json.loads(proc.stdout)


def assert_no_forbidden_keys_or_oos(obj: Any, path: str = "$") -> None:
    """Recursively reject `"eval"` / `"evals"` keys and unwhitelisted >=2025 dates."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            ks = str(k)
            if ks in FORBIDDEN_SNAPSHOT_KEYS:
                raise AssertionError(f"Forbidden key '{ks}' found at {path}.{ks}")
            assert_no_forbidden_keys_or_oos(v, f"{path}.{ks}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            assert_no_forbidden_keys_or_oos(item, f"{path}[{idx}]")
    elif isinstance(obj, str):
        m = _OOS_DATE_RE.search(obj)
        if m:
            raise AssertionError(f"Unwhitelisted >=2025 date '{m.group(0)}' found at {path}: {obj}")


# ---------------------------------------------------------------------------
# Phase 1: Pure Combine Override Builders, Gain Audit & Selection
# ---------------------------------------------------------------------------
def build_combine_overrides(
    spec: dict[str, Any],
    *,
    predict_scope_override: str | None = None,
) -> dict[str, Any]:
    """Build exact `qsuite combine run --overrides` JSON payload for H34 Phase 1."""
    ov: dict[str, Any] = {
        "label_horizon": 5,
        "post_neutralize": {
            "controls": "sector_size",
            "lookback_days": 60,
            "strength": float(spec["strength"]),
            "style": "vol",
        },
    }
    if spec.get("signal_ema_halflife") is not None:
        ov["signal_ema_halflife"] = float(spec["signal_ema_halflife"])
    if spec.get("min_circ_cap_yi") is not None:
        ov["sample_filter"] = {
            "min_circ_cap_yi": float(spec["min_circ_cap_yi"]),
            "exclude_st": True,
            "exclude_bj": True,
        }
        ps = predict_scope_override or spec.get("predict_scope") or "all"
        ov["predict_scope"] = str(ps)
    if spec.get("lgbm") is not None:
        ov["lgbm"] = dict(spec["lgbm"])
    return ov


def extract_gain_concentration(
    feature_importance: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """Compute top-1 and top-5 feature concentration strictly by `gain_share` desc."""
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


def select_best_lgbm50yi(rows: list[dict[str, Any]]) -> str:
    """Deterministically pick best `s24_lgbm50yi_*` model without backtest snooping."""
    cands = [
        r
        for r in rows
        if str(r.get("key", "")).startswith("s24_lgbm50yi_") and r.get("status") == "completed"
    ]
    if not cands:
        raise RuntimeError("No completed s24_lgbm50yi_* models available for selection")

    healthy = [
        r
        for r in cands
        if (r["gain_concentration"]["top1_gain_share"] or 0.0) <= 0.35
        and abs(float(r["metrics"]["cvol"])) <= 0.30
    ]
    pool = healthy if healthy else cands
    if not healthy:
        print("[WARN] No lgbm50yi model passed top1<=0.35 & |cvol|<=0.30; falling back to all.")

    def rank_key(r: dict[str, Any]) -> tuple[float, float, float]:
        m = r["metrics"]
        composite_ir = float(m["ir"]) + float(m["top5_ir_5d"]) + float(m["top10_ir_5d"])
        return (composite_ir, float(m["ir"]), float(m["top5_5d_pct"]))

    return str(max(pool, key=rank_key)["key"])


def extract_sanitized_signal_record(
    *,
    key: str,
    spec: dict[str, Any],
    combine_payload: dict[str, Any],
    factor_payload: dict[str, Any],
    predict_scope_used: str | None,
) -> dict[str, Any]:
    """Extract strictly in-sample signal metrics without emitting `eval`/`evals` keys."""
    fmeta = factor_payload["factor"]
    ev = factor_payload.get("eval") or {}
    end_date = str(ev.get("end_date") or "")[:10]
    if not end_date or end_date >= OOS_CUTOFF:
        raise AssertionError(f"OOS FIREWALL VIOLATION on {key}: end_date={end_date}")
    fee_bps = float(ev.get("fee_bps", -1.0))
    if abs(fee_bps - EXPECTED_FEE_BPS) > 1e-9:
        raise AssertionError(f"fee_bps mismatch on {key}: {fee_bps} != {EXPECTED_FEE_BPS}")

    yearly_map: dict[str, dict[str, float]] = {}
    eval_list = factor_payload.get("evals") or []
    detail = eval_list[0].get("detail") if eval_list and isinstance(eval_list[0], dict) else None
    for yb in (detail or {}).get("yearly_breakdown") or []:
        yr = str(int(yb["year"]))
        if int(yr) >= 2025:
            raise AssertionError(f"OOS FIREWALL VIOLATION in yearly_breakdown on {key}: {yr}")
        yearly_map[yr] = {
            "ann_excess_pct": round(float(yb.get("ann_excess_return") or 0.0) * 100.0, 2),
            "total_excess_pct": round(float(yb.get("total_excess_return") or 0.0) * 100.0, 2),
        }

    lgbm_spec = factor_payload.get("lgbm_spec") or {}
    gain_conc = extract_gain_concentration(lgbm_spec.get("feature_importance"))

    return {
        "key": key,
        "status": str(combine_payload.get("status") or ""),
        "combine_id": int(combine_payload["id"]),
        "factor_id": int(fmeta["id"]),
        "factor_name": str(fmeta.get("name") or key),
        "factor_kind": str(fmeta.get("kind") or ""),
        "factor_set_id": int(combine_payload["factor_set_id"]),
        "factor_set_name": str(combine_payload.get("factor_set_name") or ""),
        "model_type": str(spec["model_type"]),
        "strength": float(spec["strength"]),
        "signal_ema_halflife": spec.get("signal_ema_halflife"),
        "min_circ_cap_yi": spec.get("min_circ_cap_yi"),
        "predict_scope_used": predict_scope_used,
        "fee_bps": fee_bps,
        "period_end": end_date,
        "coverage": round(float(ev.get("coverage") or 0.0), 4),
        "avg_pool_count": round(float(ev.get("avg_pool_count") or 0.0), 1),
        "done_folds": int(combine_payload.get("done_folds") or 0),
        "total_folds": int(combine_payload.get("total_folds") or 0),
        "metrics": {
            "ir": round(float(ev.get("ir") or 0.0), 3),
            "top5_5d_pct": round(float(ev.get("top5_ann_excess_5d") or 0.0) * 100.0, 2),
            "top5_ir_5d": round(float(ev.get("top5_ir_5d") or 0.0), 3),
            "top10_5d_pct": round(float(ev.get("top10_ann_excess_5d") or 0.0) * 100.0, 2),
            "top10_ir_5d": round(float(ev.get("top10_ir_5d") or 0.0), 3),
            "top10_20d_pct": round(float(ev.get("top10_ann_excess_20d") or 0.0) * 100.0, 2),
            "y22_ann_excess_pct": (yearly_map.get("2022") or {}).get("ann_excess_pct"),
            "y24_ann_excess_pct": (yearly_map.get("2024") or {}).get("ann_excess_pct"),
            "to2s": round(float(ev.get("two_sided_turnover") or 0.0), 4),
            "cvol": round(float(ev.get("corr_vol") or 0.0), 4),
            "csize": round(float(ev.get("corr_size") or 0.0), 4),
            "cliq": round(float(ev.get("corr_liq") or 0.0), 4),
        },
        "yearly_ann_excess_pct": {yr: v["ann_excess_pct"] for yr, v in sorted(yearly_map.items())},
        "gain_concentration": gain_conc,
        "desc": str(spec["desc"]),
    }


def _resolve_phase1_state(registry_path: Path) -> dict[str, Any]:
    reg = load_registry(registry_path)
    p1 = reg.get("phase1") or {}
    c_ids = dict(FROZEN_COMBINE_IDS)
    c_ids.update({k: int(v) for k, v in (p1.get("combine_ids") or {}).items()})
    f_ids = dict(FROZEN_FACTOR_IDS)
    f_ids.update({k: int(v) for k, v in (p1.get("factor_ids") or {}).items()})
    p_scopes = dict(FROZEN_COMBINE_PREDICT_SCOPES)
    p_scopes.update(p1.get("predict_scopes") or {})
    union_id = FROZEN_UNION_SET_ID if FROZEN_UNION_SET_ID is not None else p1.get("union_set_id")
    best_lgbm = FROZEN_BEST_LGBM50YI_KEY or p1.get("best_lgbm50yi_key")
    return {
        "union_set_id": int(union_id) if union_id is not None else None,
        "combine_ids": c_ids,
        "factor_ids": f_ids,
        "predict_scopes": p_scopes,
        "best_lgbm50yi_key": best_lgbm,
        "audit": p1.get("factor_set_audit") or {},
    }


def _submit_one_combine(
    *,
    study: int,
    spec: dict[str, Any],
    factor_set_id: int,
    predict_scope_override: str | None = None,
) -> tuple[str, dict[str, Any], str | None]:
    ov = build_combine_overrides(spec, predict_scope_override=predict_scope_override)
    ps_used = ov.get("predict_scope")
    cmd = [
        resolve_qsuite_bin(),
        "combine",
        "run",
        "--study",
        str(study),
        "--factor-set",
        str(factor_set_id),
        "--model-type",
        str(spec["model_type"]),
        "--name",
        str(spec["key"]),
        "--overrides",
        json.dumps(ov, separators=(",", ":")),
        "--wait",
        "--wait-timeout-secs",
        "1800",
        "--json",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1900, check=False)
    try:
        payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
    except json.JSONDecodeError:
        payload = {}
    if proc.returncode != 0 or payload.get("status") != "completed":
        err = (
            payload.get("error_message")
            or proc.stderr.strip()[-600:]
            or proc.stdout.strip()[-600:]
        )
        return str(spec["key"]), {"status": "failed", "error": err, "raw": payload}, ps_used
    return str(spec["key"]), payload, ps_used


def run_phase1(study: int, registry_path: Path) -> dict[str, Any]:
    """Audit ready sets, create static union set, submit 9 combines, pick best_lgbm50yi."""
    validate_study_guard_payload(fetch_study_json(study), study)
    reg = load_registry(registry_path)
    p1 = dict(reg.get("phase1") or {})

    # 1. Verify all 6 required ready sets and 0 manual factors
    set_members: dict[int, list[int]] = {}
    all_fids: set[int] = set()
    fs_audit: dict[str, Any] = {}
    for fsid in REQUIRED_READY_FACTOR_SETS:
        d = _run_qsuite_json(["factor-set", "show", "--study", str(study), str(fsid), "--json"])
        if d.get("status") != "ready":
            raise RuntimeError(f"FS#{fsid} is not ready: status={d.get('status')}")
        fids = [int(x) for x in d["factor_ids"]]
        set_members[fsid] = fids
        all_fids.update(fids)
        fs_audit[str(fsid)] = {
            "name": str(d.get("name")),
            "status": str(d.get("status")),
            "factor_count": len(fids),
        }

    def _fetch_src(fid: int) -> tuple[int, str]:
        d = _run_qsuite_json(["factor", "show", "--study", str(study), str(fid), "--json"])
        return fid, str((d.get("factor") or {}).get("source") or "")

    sources: dict[int, str] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        for fid, src in pool.map(_fetch_src, sorted(all_fids)):
            sources[fid] = src

    for fsid in REQUIRED_READY_FACTOR_SETS:
        bad = [f for f in set_members[fsid] if sources[f] == "manual"]
        if bad:
            raise AssertionError(f"FS#{fsid} contains manual factors: {bad}")
        fs_audit[str(fsid)]["manual_count"] = 0

    union_ids = sorted(set().union(*(set_members[fid] for fid in UNION_SOURCE_SETS)))
    non_llm_gp = [(f, sources[f]) for f in union_ids if sources[f] not in {"llm", "gp"}]
    if non_llm_gp:
        raise AssertionError(f"Static union contains non-llm/gp factors: {non_llm_gp}")
    src_counts: dict[str, int] = {}
    for f in union_ids:
        s = sources[f]
        src_counts[s] = src_counts.get(s, 0) + 1

    # 2. Idempotently create static deduplicated union factor set
    union_set_id = p1.get("union_set_id")
    if union_set_id is None:
        fs_list = _run_qsuite_json(["factor-set", "list", "--study", str(study), "--json"])
        items = fs_list if isinstance(fs_list, list) else fs_list.get("items") or []
        for item in items:
            if item.get("name") == STATIC_UNION_SET_NAME and item.get("status") == "ready":
                union_set_id = int(item["id"])
                break
    if union_set_id is None:
        print(
            f"[phase1] Creating {STATIC_UNION_SET_NAME} ({len(union_ids)} factors, {src_counts})...",
            flush=True,
        )
        created = _run_qsuite_json(
            [
                "factor-set",
                "create",
                "--study",
                str(study),
                "--name",
                STATIC_UNION_SET_NAME,
                "--description",
                "H34 static deduplicated union of FS#106+FS#108+FS#121 (0 manual)",
                "--factors",
                ",".join(str(x) for x in union_ids),
                "--wait",
                "--json",
            ],
            timeout=600,
        )
        union_set_id = int(created["id"])
        if created.get("status") != "ready":
            raise RuntimeError(f"Static union set failed: {created}")
    print(f"[phase1] {STATIC_UNION_SET_NAME} -> FS#{union_set_id} ({len(union_ids)}u)", flush=True)

    p1["union_set_id"] = union_set_id
    p1["factor_set_audit"] = {
        "sets": fs_audit,
        "union_name": STATIC_UNION_SET_NAME,
        "union_id": union_set_id,
        "union_count": len(union_ids),
        "union_sources": src_counts,
        "manual_count": 0,
    }
    combine_ids: dict[str, int] = dict(p1.get("combine_ids") or {})
    factor_ids: dict[str, int] = dict(p1.get("factor_ids") or {})
    predict_scopes: dict[str, str | None] = dict(p1.get("predict_scopes") or {})
    p1["combine_ids"] = combine_ids
    p1["factor_ids"] = factor_ids
    p1["predict_scopes"] = predict_scopes
    reg["phase1"] = p1
    save_registry(registry_path, reg)

    # 3. Submit all pending combines in parallel (with fallback predict_scope='filtered' for lgbm)
    pending = [s for s in PHASE1_COMBINE_SPECS if s["key"] not in factor_ids]
    lock = threading.Lock()
    if pending:
        print(f"[phase1] Submitting {len(pending)} combines in parallel...", flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(pending)) as pool:
            futs = {}
            for spec in pending:
                fs_ref = union_set_id if spec["factor_set"] == STATIC_UNION_SET_NAME else int(spec["factor_set"])
                futs[
                    pool.submit(
                        _submit_one_combine,
                        study=study,
                        spec=spec,
                        factor_set_id=fs_ref,
                    )
                ] = (spec, fs_ref)
            retry_specs: list[tuple[dict[str, Any], int]] = []
            for fut in concurrent.futures.as_completed(futs):
                spec, fs_ref = futs[fut]
                k, payload, ps_used = fut.result()
                if payload.get("status") == "completed" and payload.get("result_factor_id") is not None:
                    with lock:
                        combine_ids[k] = int(payload["id"])
                        factor_ids[k] = int(payload["result_factor_id"])
                        predict_scopes[k] = ps_used
                        reg["phase1"] = p1
                        save_registry(registry_path, reg)
                    print(f"[phase1] OK {k} -> C#{payload['id']} / F#{payload['result_factor_id']} (ps={ps_used})", flush=True)
                elif spec["model_type"] == "lgbm" and ps_used == "all":
                    print(f"[phase1] WARN {k} failed with predict_scope=all ({payload.get('error')}); queueing retry with filtered", flush=True)
                    retry_specs.append((spec, fs_ref))
                else:
                    raise RuntimeError(f"[phase1] Combine {k} failed: {payload.get('error')}")

        if retry_specs:
            print(f"[phase1] Retrying {len(retry_specs)} lgbm combines with predict_scope=filtered...", flush=True)
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(retry_specs)) as pool:
                rfuts = {
                    pool.submit(
                        _submit_one_combine,
                        study=study,
                        spec=spec,
                        factor_set_id=fs_ref,
                        predict_scope_override="filtered",
                    ): spec
                    for spec, fs_ref in retry_specs
                }
                for fut in concurrent.futures.as_completed(rfuts):
                    spec = rfuts[fut]
                    k, payload, ps_used = fut.result()
                    if payload.get("status") == "completed" and payload.get("result_factor_id") is not None:
                        with lock:
                            combine_ids[k] = int(payload["id"])
                            factor_ids[k] = int(payload["result_factor_id"])
                            predict_scopes[k] = ps_used
                            reg["phase1"] = p1
                            save_registry(registry_path, reg)
                        print(f"[phase1] OK(retry filtered) {k} -> C#{payload['id']} / F#{payload['result_factor_id']}", flush=True)
                    else:
                        print(f"[phase1] ERROR(retry filtered) {k}: {payload.get('error')}", file=sys.stderr, flush=True)
                        raise RuntimeError(f"[phase1] Combine {k} failed even with filtered: {payload.get('error')}")

    # 4. Collect all 9 signal summaries + select best_lgbm50yi
    rows: list[dict[str, Any]] = []
    for spec in PHASE1_COMBINE_SPECS:
        k = spec["key"]
        cid = int(combine_ids[k])
        fid = int(factor_ids[k])
        c_pay = _run_qsuite_json(["combine", "show", "--study", str(study), str(cid), "--json"])
        f_pay = _run_qsuite_json(["factor", "show", "--study", str(study), str(fid), "--json"])
        rec = extract_sanitized_signal_record(
            key=k,
            spec=spec,
            combine_payload=c_pay,
            factor_payload=f_pay,
            predict_scope_used=predict_scopes.get(k),
        )
        rows.append(rec)

    best_key = select_best_lgbm50yi(rows)
    p1["best_lgbm50yi_key"] = best_key
    reg["phase1"] = p1
    save_registry(registry_path, reg)

    print("\n=== PHASE 1 SIGNAL SUMMARY ===")
    for r in rows:
        m = r["metrics"]
        gc = r["gain_concentration"]
        gstr = f" top1={gc['top1_gain_share']:.3f} top5={gc['top5_gain_share']:.3f}" if gc["top1_gain_share"] is not None else ""
        print(
            f"{r['key']:30s} C#{r['combine_id']} F#{r['factor_id']} ps={r['predict_scope_used']} "
            f"IR={m['ir']:.3f} T5_5d={m['top5_5d_pct']:+.2f}% T10_5d={m['top10_5d_pct']:+.2f}% "
            f"T10_20d={m['top10_20d_pct']:+.2f}% Y22={m['y22_ann_excess_pct']} Y24={m['y24_ann_excess_pct']} "
            f"to2s={m['to2s']:.4f} cvol={m['cvol']:+.3f} csize={m['csize']:+.3f} cliq={m['cliq']:+.3f}{gstr}"
        )
    print(f"\nSelected best_lgbm50yi: {best_key} (F#{factor_ids[best_key]})")
    return {"union_set_id": union_set_id, "best_lgbm50yi_key": best_key, "signals": rows}


# ---------------------------------------------------------------------------
# Phase 2: Focused 27-Run Matrix Builder & CLI Generator
# ---------------------------------------------------------------------------
def build_h34_matrix_specs(
    factor_ids: dict[str, int],
    best_lgbm50yi_key: str,
) -> list[dict[str, Any]]:
    """Build exact 30-run H34 matrix (Prong A: 15 incl. 3 sweet spots, B: 9, C: 6)."""
    f_flow_raw = int(factor_ids["s24_flow_to08_raw"])
    f_flow_ema5 = int(factor_ids["s24_flow_to08_ema5"])
    f_fund_ema5 = int(factor_ids["s24_fund_ema5"])
    f_intra_ema5 = int(factor_ids["s24_intra_ema5"])
    f_all800_ema5 = int(factor_ids["s24_all800_ema5"])
    f_lgbm_csi800 = int(factor_ids["s24_lgbm50yi_csi800_d3_ema5"])
    f_lgbm_best = int(factor_ids[best_lgbm50yi_key])

    regimes_ab: list[dict[str, Any]] = [
        {
            "rkey": "mv_h40",
            "regime_family": "MV",
            "strategy": FROZEN_STRATEGY,
            "build_id": FROZEN_BUILD_ID,
            "hedge_mode": "SHRUNK_MINVAR",
            "u_sat": -1,
            "h": 40,
            "split": "85/15",
        },
        {
            "rkey": "mv_h50",
            "regime_family": "MV",
            "strategy": FROZEN_STRATEGY,
            "build_id": FROZEN_BUILD_ID,
            "hedge_mode": "SHRUNK_MINVAR",
            "u_sat": -1,
            "h": 50,
            "split": "85/15",
        },
        {
            "rkey": "cm3_u35_h70",
            "regime_family": "CM3",
            "strategy": STRATEGY_4FUT,
            "build_id": BUILD_ID_4FUT,
            "hedge_mode": "CONSTITUENT_MATCHED",
            "u_sat": 35,
            "h": 70,
            "split": "85/15",
            "enable_ih": 0,
            "enable_im": 1,
            "pre_im_cap_mode": 0,
        },
    ]

    def _mk(
        *,
        key: str,
        prong: str,
        block: str,
        signal: str,
        alpha: int,
        alpha_b: int | None,
        alpha_c: int | None,
        wb: int,
        wc: int,
        weights_label: str,
        reg: dict[str, Any],
        top_k: int,
        hold_buffer_k: int,
        deadband_bps: int,
        label: str,
    ) -> dict[str, Any]:
        parts = [str(alpha)]
        if alpha_b is not None:
            parts.append(str(alpha_b))
        if alpha_c is not None:
            parts.append(str(alpha_c))
        out: dict[str, Any] = {
            "key": key,
            "prong": prong,
            "block": block,
            "regime_family": reg["regime_family"],
            "strategy": reg["strategy"],
            "build_id": reg["build_id"],
            "signal": signal,
            "signals": "/".join(parts),
            "weights_label": weights_label,
            "alpha": int(alpha),
            "alpha_b": int(alpha_b) if alpha_b is not None else None,
            "alpha_c": int(alpha_c) if alpha_c is not None else None,
            "wb": int(wb),
            "wc": int(wc),
            "hedge_mode": reg["hedge_mode"],
            "u_sat": int(reg["u_sat"]),
            "h": int(reg["h"]),
            "top_k": int(top_k),
            "hold_buffer_k": int(hold_buffer_k),
            "deadband_bps": int(deadband_bps),
            "split": reg["split"],
            "is_baseline": False,
            "label": label,
        }
        if reg["strategy"] == STRATEGY_4FUT:
            out["enable_ih"] = int(reg["enable_ih"])
            out["enable_im"] = int(reg["enable_im"])
            out["pre_im_cap_mode"] = int(reg["pre_im_cap_mode"])
        return out

    specs: list[dict[str, Any]] = []

    # Prong A (12 runs): P3 turnover cure
    prong_a_defs = [
        ("pa_p3eq_b450_d15", "P3_eq", 72089, 72079, 72090, 33, 33, "34/33/33", 450, 15),
        ("pa_p3eq_b600_d25", "P3_eq", 72089, 72079, 72090, 33, 33, "34/33/33", 600, 25),
        ("pa_p3to08_b450_d15", "P3_to08", 72089, 72079, f_flow_raw, 33, 33, "34/33/33", 450, 15),
        ("pa_p3ema5_b450_d15", "P3_ema5", f_fund_ema5, f_intra_ema5, f_flow_ema5, 33, 33, "34/33/33", 450, 15),
    ]
    for prefix, sig_name, a, b, c, wb, wc, wl, buf, db in prong_a_defs:
        for reg in regimes_ab:
            specs.append(
                _mk(
                    key=f"{prefix}__{reg['rkey']}",
                    prong="A",
                    block=f"PA_{sig_name.upper()}_B{buf}_D{db}",
                    signal=sig_name,
                    alpha=a,
                    alpha_b=b,
                    alpha_c=c,
                    wb=wb,
                    wc=wc,
                    weights_label=wl,
                    reg=reg,
                    top_k=80,
                    hold_buffer_k=buf,
                    deadband_bps=db,
                    label=f"A {sig_name} buf{buf} db{db} {reg['rkey']}",
                )
            )

    # Prong A Phase 3 sweet-spot extensions (3 runs: MV h45 + CM3 U35 h60 x2)
    sweet_defs = [
        (
            "pa_p3eq_b450_d15__mv_h45",
            "PA_P3_EQ_B450_D15",
            "P3_eq",
            72089,
            72079,
            72090,
            33,
            33,
            "34/33/33",
            {
                "rkey": "mv_h45",
                "regime_family": "MV",
                "strategy": FROZEN_STRATEGY,
                "build_id": FROZEN_BUILD_ID,
                "hedge_mode": "SHRUNK_MINVAR",
                "u_sat": -1,
                "h": 45,
                "split": "85/15",
            },
            "A P3_eq buf450 db15 mv_h45",
        ),
        (
            "pa_p3eq_b450_d15__cm3_u35_h60",
            "PA_P3_EQ_B450_D15",
            "P3_eq",
            72089,
            72079,
            72090,
            33,
            33,
            "34/33/33",
            {
                "rkey": "cm3_u35_h60",
                "regime_family": "CM3",
                "strategy": STRATEGY_4FUT,
                "build_id": BUILD_ID_4FUT,
                "hedge_mode": "CONSTITUENT_MATCHED",
                "u_sat": 35,
                "h": 60,
                "split": "85/15",
                "enable_ih": 0,
                "enable_im": 1,
                "pre_im_cap_mode": 0,
            },
            "A P3_eq buf450 db15 cm3_u35_h60",
        ),
        (
            "pa_p3to08_b450_d15__cm3_u35_h60",
            "PA_P3_TO08_B450_D15",
            "P3_to08",
            72089,
            72079,
            f_flow_raw,
            33,
            33,
            "34/33/33",
            {
                "rkey": "cm3_u35_h60",
                "regime_family": "CM3",
                "strategy": STRATEGY_4FUT,
                "build_id": BUILD_ID_4FUT,
                "hedge_mode": "CONSTITUENT_MATCHED",
                "u_sat": 35,
                "h": 60,
                "split": "85/15",
                "enable_ih": 0,
                "enable_im": 1,
                "pre_im_cap_mode": 0,
            },
            "A P3_to08 buf450 db15 cm3_u35_h60",
        ),
    ]
    for skey, sblk, ssig, sa, sb, sc, swb, swc, swl, sreg, slbl in sweet_defs:
        specs.append(
            _mk(
                key=skey,
                prong="A",
                block=sblk,
                signal=ssig,
                alpha=sa,
                alpha_b=sb,
                alpha_c=sc,
                wb=swb,
                wc=swc,
                weights_label=swl,
                reg=sreg,
                top_k=80,
                hold_buffer_k=450,
                deadband_bps=15,
                label=slbl,
            )
        )

    # Prong B (9 runs): Linear + >=50yi shallow smoothed LightGBM 3-slot blends
    prong_b_defs = [
        ("pb_ens_cur_lgbm", "ENS_cur_lgbm", 68490, 66308, f_lgbm_best, 40, 30, "30/40/30"),
        ("pb_ens_csi800_lgbm", "ENS_csi800_lgbm", f_all800_ema5, 66308, f_lgbm_best, 35, 30, "35/35/30"),
        ("pb_ens_pure800_lgbm", "ENS_pure800_lgbm", 72089, f_flow_raw, f_lgbm_csi800, 30, 35, "35/30/35"),
    ]
    for prefix, sig_name, a, b, c, wb, wc, wl in prong_b_defs:
        for reg in regimes_ab:
            specs.append(
                _mk(
                    key=f"{prefix}__{reg['rkey']}",
                    prong="B",
                    block=f"PB_{sig_name.upper()}",
                    signal=sig_name,
                    alpha=a,
                    alpha_b=b,
                    alpha_c=c,
                    wb=wb,
                    wc=wc,
                    weights_label=wl,
                    reg=reg,
                    top_k=80,
                    hold_buffer_k=450,
                    deadband_bps=15,
                    label=f"B {sig_name} buf450 db15 {reg['rkey']}",
                )
            )

    # Prong C (6 runs): Pure CSI 1800 zero-mismatch hedge (U_sat=0, IF+IC+IM, buf=400, db=15)
    regimes_c: list[dict[str, Any]] = [
        {
            "rkey": "cm3_u0_h70_8020",
            "regime_family": "CM3",
            "strategy": STRATEGY_4FUT,
            "build_id": BUILD_ID_4FUT,
            "hedge_mode": "CONSTITUENT_MATCHED",
            "u_sat": 0,
            "h": 70,
            "split": "80/20",
            "enable_ih": 0,
            "enable_im": 1,
            "pre_im_cap_mode": 0,
        },
        {
            "rkey": "cm3_u0_h60_8515",
            "regime_family": "CM3",
            "strategy": STRATEGY_4FUT,
            "build_id": BUILD_ID_4FUT,
            "hedge_mode": "CONSTITUENT_MATCHED",
            "u_sat": 0,
            "h": 60,
            "split": "85/15",
            "enable_ih": 0,
            "enable_im": 1,
            "pre_im_cap_mode": 0,
        },
    ]
    prong_c_defs = [
        ("pc_cur", "CUR", 68490, 66308, None, 60, 0, "40/60"),
        ("pc_p3to08", "P3_to08", 72089, 72079, f_flow_raw, 33, 33, "34/33/33"),
        ("pc_ens_cur_lgbm", "ENS_cur_lgbm", 68490, 66308, f_lgbm_best, 40, 30, "30/40/30"),
    ]
    for prefix, sig_name, a, b, c, wb, wc, wl in prong_c_defs:
        for reg in regimes_c:
            specs.append(
                _mk(
                    key=f"{prefix}__{reg['rkey']}",
                    prong="C",
                    block=f"PC_PURE1800_{reg['rkey'].upper()}",
                    signal=sig_name,
                    alpha=a,
                    alpha_b=b,
                    alpha_c=c,
                    wb=wb,
                    wc=wc,
                    weights_label=wl,
                    reg=reg,
                    top_k=80,
                    hold_buffer_k=400,
                    deadband_bps=15,
                    label=f"C Pure1800 {sig_name} {reg['rkey']}",
                )
            )
    return specs


def build_h34_backtest_command(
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
    """Construct exact `qsuite backtest run` command (explicitly passing deadband_bps)."""
    if spec["split"] not in SPLIT_CASH_BANDS:
        raise ValueError(f"Unsupported split: {spec['split']}")
    stk_ratio, fmin_bps, ftgt_bps, fmax_bps = SPLIT_CASH_BANDS[spec["split"]]
    total_cash = capital_m * 1_000_000
    stock_cash = round(total_cash * stk_ratio)
    fut_cash = total_cash - stock_cash

    cmd: list[str] = [
        resolve_qsuite_bin(),
        "backtest",
        "run",
        "--study",
        str(study),
        "--strategy",
        str(spec["strategy"]),
        "--build-id",
        str(spec["build_id"]),
        "--name",
        run_name or f"h34_{spec['key']}",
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
    for tag in tags or ["v2_h34", f"prong_{spec['prong'].lower()}", spec["signal"].lower()]:
        cmd.extend(["--tag", tag])

    params: dict[str, str] = {
        "alpha_b_weight_pct": str(spec["wb"]),
        "alpha_c_weight_pct": str(spec["wc"]),
        "beta_prior_shrink_pct": "25",
        "beta_window_days": "120",
        "cap_balance_mode": "NONE",
        "dd_guard_enabled": "false",
        "deadband_bps": str(spec["deadband_bps"]),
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
    if spec["strategy"] == STRATEGY_4FUT:
        params["enable_ih"] = str(spec["enable_ih"])
        params["enable_im"] = str(spec["enable_im"])
        params["pre_im_cap_mode"] = str(spec["pre_im_cap_mode"])

    for k, v in sorted(params.items()):
        cmd.extend(["--param", f"{k}={v}"])
    return cmd


# ---------------------------------------------------------------------------
# Phase 3: Conditional Red-Team Trigger, Selection & Job Builder
# ---------------------------------------------------------------------------
def evaluate_h34_redteam_trigger(row: dict[str, Any]) -> dict[str, Any]:
    """Evaluate H34 conditional Red-Team trigger rules."""
    if row.get("is_baseline"):
        return {
            "breakthrough_15_12": False,
            "sharpe_lowto": False,
            "cm3_record": False,
            "triggered": False,
            "reasons": [],
        }
    fm = row["full"]
    cagr = float(fm["cagr_pct"])
    mdd = float(fm["mdd_pct"])
    sharpe = float(fm["sharpe"])
    pos_ok = fm["pos_years"] == "6/6"
    to_raw = row.get("stock_ann_to")
    stock_to = float(to_raw) if to_raw is not None else float("inf")
    fam = str(row["regime_family"])

    t1 = cagr >= 15.0 and mdd <= 12.0 and pos_ok
    t2 = sharpe > 1.144 and stock_to <= 6.2
    t3 = fam == "CM3" and cagr > 13.58
    reasons: list[str] = []
    if t1:
        reasons.append("breakthrough_15_12 (CAGR>=15.0, MDD<=12.0, 6/6)")
    if t2:
        reasons.append("sharpe_lowto (Sharpe>1.144, stock_ann_to<=6.2x)")
    if t3:
        reasons.append("cm3_record (CM3 CAGR>13.58)")
    return {
        "breakthrough_15_12": t1,
        "sharpe_lowto": t2,
        "cm3_record": t3,
        "triggered": bool(reasons),
        "reasons": reasons,
    }


def select_h34_redteam_candidates(rows: list[dict[str, Any]], max_candidates: int = 2) -> list[str]:
    """Pick the single best candidate per triggered track, deduplicated, capped at 2."""
    non_base = [r for r in rows if not r.get("is_baseline")]
    selected: list[str] = []

    t1_pool = [r for r in non_base if r["redteam_trigger"]["breakthrough_15_12"]]
    if t1_pool:
        best_t1 = max(
            t1_pool,
            key=lambda r: (
                float(r["full"]["cagr_pct"]),
                float(r["full"]["sharpe"]),
                -float(r["full"]["mdd_pct"]),
            ),
        )
        selected.append(str(best_t1["key"]))

    t2_pool = [r for r in non_base if r["redteam_trigger"]["sharpe_lowto"]]
    if t2_pool:
        best_t2 = max(
            t2_pool,
            key=lambda r: (
                float(r["full"]["sharpe"]),
                float(r["full"]["cagr_pct"]),
                -float(r.get("stock_ann_to") or 999.0),
            ),
        )
        k2 = str(best_t2["key"])
        if k2 not in selected:
            selected.append(k2)

    t3_pool = [r for r in non_base if r["redteam_trigger"]["cm3_record"]]
    if t3_pool:
        best_t3 = max(
            t3_pool,
            key=lambda r: (
                float(r["full"]["cagr_pct"]),
                float(r["full"]["sharpe"]),
                -float(r["full"]["mdd_pct"]),
            ),
        )
        k3 = str(best_t3["key"])
        if k3 not in selected:
            selected.append(k3)

    return selected[:max_candidates]


def build_redteam_jobs(
    study: int,
    rt_key: str,
    spec: dict[str, Any],
    center_bt: int,
) -> tuple[list[tuple[str, list[str]]], dict[str, int]]:
    """Build 7 non-center Red-Team cells preserving hold_buffer_k & deadband_bps."""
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
        cmd = build_h34_backtest_command(
            study=study,
            spec=spec,
            run_name=f"h34_rt_{rt_key}_{cell_name}",
            capital_m=cap_m,
            slippage_bps=sbps,
            future_slippage_ticks=fticks,
            roll_policy=rpol,
            roll_lead_days=rlead,
            roll_split_days=rsplit,
            tags=["v2_h34_rt", rt_key, cell_name],
        )
        jobs.append((f"{rt_key}__{cell_name}", cmd))
    return jobs, {"100m_r1": center_bt}


# ---------------------------------------------------------------------------
# Single-Run Summarizer & Full Analysis Pipeline
# ---------------------------------------------------------------------------
def _resolve_bt_maps(registry_path: Path) -> tuple[dict[str, int], dict[str, dict[str, int]]]:
    reg = load_registry(registry_path)
    runs: dict[str, int] = dict(FROZEN_BT_IDS)
    runs.update({k: int(v) for k, v in (reg.get("runs") or {}).items()})
    rt_grids: dict[str, dict[str, int]] = {
        rk: dict(gv) for rk, gv in FROZEN_REDTEAM_GRIDS.items()
    }
    for flat_k, rid in (reg.get("redteam") or {}).items():
        rt_key, cell = flat_k.rsplit("__", 1)
        rt_grids.setdefault(rt_key, {})[cell] = int(rid)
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
    data_latest = show_payload["summary"].get("data_latest_date")
    data_latest_verified = data_latest == EXPECTED_NEW_DATA_LATEST_DATE
    if bt_id >= 2522 and not data_latest_verified:
        raise AssertionError(
            f"BT#{bt_id} data_latest_date mismatch: {data_latest!r} != {EXPECTED_NEW_DATA_LATEST_DATE!r}"
        )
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
        "prong": spec["prong"],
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
        "deadband_bps": spec["deadband_bps"],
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
        "data_latest_date_verified": bool(data_latest_verified),
        "stock_ann_to": rec["telemetry"].get("stock_ann_to"),
        "fut_ann_to": rec["telemetry"].get("fut_ann_to"),
        "pnl_identity_err_wan": round(float(rec["pnl_identity"]["identity_err_wan"]), 4),
        "fut_ledger_err_wan": round(fut_err_wan, 4),
        "drag_full": drag_full,
        "drag_im_era": drag_im,
        "parsed_4fut": parsed_4fut,
    }
    row["redteam_trigger"] = evaluate_h34_redteam_trigger(row)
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
    """Run complete offline-reproducible H34 attribution, PR #254 closure, and RT audit."""
    guard = validate_study_guard_payload(fetch_study_json(study), study)
    p1_state = _resolve_phase1_state(registry_path)
    factor_ids = p1_state["factor_ids"]
    combine_ids = p1_state["combine_ids"]
    best_lgbm = p1_state["best_lgbm50yi_key"]
    if not best_lgbm or not factor_ids:
        raise RuntimeError("Missing Phase 1 factor IDs; run --run-phase1 first")

    matrix_specs = build_h34_matrix_specs(factor_ids, best_lgbm)
    matrix_map = {s["key"]: s for s in matrix_specs}
    runs_map, rt_grids = _resolve_bt_maps(registry_path)

    idx_df = load_or_fetch_4_index_bars(study, idx_csv)
    idx_source = f"cache_or_fetch:{idx_csv}" if idx_csv else "default_4_index_cache"
    pit_df, pit_source = load_or_build_pit_5bucket_constituents(pit_csv)

    # Phase 1 signal summary (fresh sanitized extract)
    phase1_signals: list[dict[str, Any]] = []
    for spec in PHASE1_COMBINE_SPECS:
        k = spec["key"]
        if k not in combine_ids or k not in factor_ids:
            continue
        c_pay = _run_qsuite_json(["combine", "show", "--study", str(study), str(combine_ids[k]), "--json"])
        f_pay = _run_qsuite_json(["factor", "show", "--study", str(study), str(factor_ids[k]), "--json"])
        phase1_signals.append(
            extract_sanitized_signal_record(
                key=k,
                spec=spec,
                combine_payload=c_pay,
                factor_payload=f_pay,
                predict_scope_used=p1_state["predict_scopes"].get(k),
            )
        )

    # Analyze baselines + all available matrix runs
    all_rows: list[dict[str, Any]] = []
    bucket_attributions: dict[str, Any] = {}
    pr254_audits: list[dict[str, Any]] = []
    audited_bt_ids: set[int] = set()
    cache_by_bt: dict[int, tuple[dict[str, Any], dict[str, Any], pd.DataFrame, dict[str, Any], pd.DataFrame]] = {}

    for spec in [*BASELINE_SPECS, *matrix_specs]:
        bt_id = int(spec["bt"]) if spec.get("is_baseline") else runs_map.get(spec["key"])
        if bt_id is None:
            print(f"[analyze] SKIP missing run {spec['key']}", flush=True)
            continue
        row, rec, ledger_df, exp, pos = _summarize_single_run(
            bt_id, spec, study, export_base, idx_df
        )
        cache_by_bt[bt_id] = (row, rec, ledger_df, exp, pos)
        attr = compute_dual_3_5_bucket_attribution(
            bt_id, exp, pos, rec, pit_df, pit_source, ledger_df, row["parsed_4fut"]
        )
        bucket_attributions[spec["key"]] = attr
        row["w5_full_pct"] = attr["recon_eod_weights_5_full_pct"]
        row["w3_full_pct"] = attr["recon_eod_weights_3_full_pct"]
        row["bucket_closure_err_wan"] = attr["closure_err_wan"]

        if not spec.get("is_baseline") and bt_id not in audited_bt_ids:
            pr_res = audit_4fut_pr254_closure(bt_id, exp, pos, ledger_df)
            max_err = max(pr_res["max_diff_by_prod_yuan"].values(), default=0.0)
            pr_res["source"] = f"Prong{spec['prong']}"
            pr_res["max_trade_err_yuan"] = round(max_err, 6)
            if pr_res["status"] != "PASS" or max_err > 0.01:
                raise AssertionError(f"BT#{bt_id} PR #254 closure FAIL: {pr_res}")
            pr254_audits.append(pr_res)
            audited_bt_ids.add(bt_id)

        all_rows.append(row)

    # Check Prong C B_other ~ 0%
    prong_c_b_other: dict[str, float] = {}
    for r in all_rows:
        if r["prong"] == "C":
            prong_c_b_other[r["key"]] = float(r["w5_full_pct"]["other"])

    # Conditional Red-Team evaluation
    selected_rt_keys = select_h34_redteam_candidates(all_rows, max_candidates=2)
    redteam_results: dict[str, Any] = {}
    if rt_grids:
        liq_bt_ids = sorted(
            {
                int(grid[cell])
                for grid in rt_grids.values()
                for cell in ("100m_r1", "200m_r1", "worst_200m_25bps_3t_r3a")
                if cell in grid
            }
        )
        liq_df: pd.DataFrame | None = None
        try:
            liq_df = ensure_microcap_liq_csv(
                study=study, export_base=export_base, bt_ids=liq_bt_ids
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] Could not load microcap liq CSV: {exc}", flush=True)
        for rt_key, grid in rt_grids.items():
            if not all(c in grid for c in REDTEAM_CELL_ORDER):
                print(f"[redteam] INCOMPLETE grid for {rt_key}: {sorted(grid.keys())}", flush=True)
                continue
            spec = matrix_map[rt_key]
            rt_rows_map: dict[str, dict[str, Any]] = {}
            for cell in REDTEAM_CELL_ORDER:
                bt_id = int(grid[cell])
                if bt_id in cache_by_bt:
                    rr, _, rt_ledger, rt_exp, rt_pos = cache_by_bt[bt_id]
                else:
                    rr, _, rt_ledger, rt_exp, rt_pos = _summarize_single_run(
                        bt_id, spec, study, export_base, idx_df
                    )
                rt_rows_map[cell] = rr
                if bt_id not in audited_bt_ids:
                    pr_res = audit_4fut_pr254_closure(bt_id, rt_exp, rt_pos, rt_ledger)
                    max_err = max(pr_res["max_diff_by_prod_yuan"].values(), default=0.0)
                    pr_res["source"] = f"RT:{rt_key}:{cell}"
                    pr_res["max_trade_err_yuan"] = round(max_err, 6)
                    if pr_res["status"] != "PASS" or max_err > 0.01:
                        raise AssertionError(f"RT BT#{bt_id} PR #254 closure FAIL: {pr_res}")
                    pr254_audits.append(pr_res)
                    audited_bt_ids.add(bt_id)
            eval_rt = evaluate_h31b_redteam_gates(
                rt_rows_map, liq_df=liq_df, study=study, export_base=export_base
            )

            def _extract_d0_exact(rows_map: dict[str, dict[str, Any]], prod: str) -> dict[str, Any]:
                out_d0: dict[str, Any] = {}
                for cell, rr in rows_map.items():
                    p4 = rr.get("parsed_4fut") or {}
                    r4 = p4.get("rolls_4fut") or {}
                    if prod in r4:
                        d0 = int(r4[prod].get("d0") or 0)
                        rolls = int(r4[prod].get("rolls") or 0)
                        out_d0[cell] = {
                            "d0": d0,
                            "rolls": rolls,
                            "pct": round(d0 / rolls * 100.0, 2) if rolls > 0 else 0.0,
                            "vol_share_pct": float(r4[prod].get("vol_share_pct") or 0.0),
                        }
                    elif prod == "IC":
                        leg = p4.get("legacy") or {}
                        d0 = int(leg.get("ic_d0") or 0)
                        rolls = int(leg.get("ic_rolls") or 0)
                        out_d0[cell] = {
                            "d0": d0,
                            "rolls": rolls,
                            "pct": round(d0 / rolls * 100.0, 2) if rolls > 0 else 0.0,
                            "vol_share_pct": float(leg.get("ic_vol_share_pct") or 0.0),
                        }
                return out_d0

            redteam_results[rt_key] = {
                "grid_bts": {c: int(grid[c]) for c in REDTEAM_CELL_ORDER},
                "im_d0_exact": _extract_d0_exact(rt_rows_map, "IM"),
                "ic_d0_exact": _extract_d0_exact(rt_rows_map, "IC"),
                "cells": {
                    c: {
                        "bt": rt_rows_map[c]["bt"],
                        "full": rt_rows_map[c]["full"],
                        "im_era": rt_rows_map[c]["im_era"],
                        "stock_ann_to": rt_rows_map[c]["stock_ann_to"],
                        "fut_ann_to": rt_rows_map[c]["fut_ann_to"],
                        "drag_full_eq_pct": rt_rows_map[c]["drag_full"]["total_ann_drag_eq_pct"],
                        "squeeze_924_eod_pct": rt_rows_map[c]["squeeze_924"]["window_924"]["peak_eod_mu_pct"],
                        "squeeze_924_min_cov_x": rt_rows_map[c]["squeeze_924"]["window_924"]["min_maint_cov_x"],
                        "partial_fills": rt_rows_map[c]["partial_fills"],
                        "rejected": rt_rows_map[c]["rejected"],
                        "liquidations": rt_rows_map[c]["liquidations"],
                        "data_latest_date_verified": rt_rows_map[c]["data_latest_date_verified"],
                    }
                    for c in REDTEAM_CELL_ORDER
                },
                "evaluation": eval_rt,
            }

    # Verify Study 24 Seg2 still LOCKED at end of analysis
    guard_after = validate_study_guard_payload(fetch_study_json(study), study)

    # Strip verbose parsed_4fut raw log dicts if huge? Keep compact telemetry summary
    redteam_status = "COMPLETED" if redteam_results else (
        "DEFERRED_DATA_STORE_LOCK" if selected_rt_keys else "NOT_TRIGGERED"
    )
    redteam_deferral = (
        dict(FROZEN_REDTEAM_DEFERRAL, selected_top2_candidates=selected_rt_keys)
        if redteam_status == "DEFERRED_DATA_STORE_LOCK"
        else None
    )

    payload: dict[str, Any] = {
        "experiment": "H34",
        "study_id": study,
        "study_guard_before": {
            "current_segment_seq": guard["current_segment_seq"],
            "seg2_locked": True,
        },
        "study_guard_after": {
            "current_segment_seq": guard_after["current_segment_seq"],
            "seg2_locked": True,
        },
        "data_sources": {"idx_4_source": idx_source, "pit_5_source": pit_source},
        "phase1": {
            "factor_set_audit": p1_state["audit"],
            "union_set_id": p1_state["union_set_id"],
            "best_lgbm50yi_key": best_lgbm,
            "best_lgbm50yi_factor_id": int(factor_ids[best_lgbm]),
            "signals": phase1_signals,
        },
        "matrix_count": sum(1 for r in all_rows if not r["is_baseline"]),
        "baseline_count": sum(1 for r in all_rows if r["is_baseline"]),
        "prong_c_b_other_pct": prong_c_b_other,
        "triggered_redteam_candidates": [
            {
                "key": r["key"],
                "bt": r["bt"],
                "cagr_pct": r["full"]["cagr_pct"],
                "mdd_pct": r["full"]["mdd_pct"],
                "sharpe": r["full"]["sharpe"],
                "stock_ann_to": r["stock_ann_to"],
                "reasons": r["redteam_trigger"]["reasons"],
            }
            for r in all_rows
            if r["redteam_trigger"]["triggered"]
        ],
        "selected_redteam_keys": selected_rt_keys,
        "redteam_status": redteam_status,
        "redteam_deferral": redteam_deferral,
        "runs": all_rows,
        "bucket_attributions": bucket_attributions,
        "pr254_closure_audits": pr254_audits,
        "pr254_max_trade_err_yuan": round(
            max((float(x["max_trade_err_yuan"]) for x in pr254_audits), default=0.0), 6
        ),
        "redteam_audits": redteam_results,
    }

    assert_no_forbidden_keys_or_oos(payload)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\nWrote sanitized JSON snapshot -> {out_json}", flush=True)
    print(f"PR #254 audits: {len(pr254_audits)} checked, max_trade_err={payload['pr254_max_trade_err_yuan']:.6f} yuan")
    print(f"Prong C B_other %: {json.dumps(prong_c_b_other, ensure_ascii=False)}")
    print(f"Selected Red-Team candidates: {selected_rt_keys}")
    for rk, rv in redteam_results.items():
        print(f"  RT[{rk}]: {rv['evaluation']['passed_gates']}")
    return payload


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Study 24 H34 turnover cure / LightGBM / CSI1800 runner.")
    p.add_argument("--study", type=int, default=DEFAULT_STUDY)
    p.add_argument("--max-workers", type=int, default=DEFAULT_MAX_WORKERS)
    p.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    p.add_argument("--registry", type=Path, default=default_registry_path())
    p.add_argument("--idx-csv", type=Path, default=None)
    p.add_argument("--pit-csv", type=Path, default=None)
    p.add_argument("--out-json", type=Path, default=None)
    p.add_argument("--run-phase1", action="store_true")
    p.add_argument("--submit-matrix", action="store_true")
    p.add_argument("--submit-redteam", action="store_true")
    p.add_argument("--rt-key", action="append", default=[])
    p.add_argument("--analyze", action="store_true")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    validate_study_guard_payload(fetch_study_json(args.study), args.study)

    if args.run_phase1:
        run_phase1(args.study, args.registry)

    if args.submit_matrix:
        p1_state = _resolve_phase1_state(args.registry)
        if not p1_state["best_lgbm50yi_key"] or not p1_state["factor_ids"]:
            raise RuntimeError("Missing Phase 1 outputs; run --run-phase1 first")
        specs = build_h34_matrix_specs(p1_state["factor_ids"], p1_state["best_lgbm50yi_key"])
        jobs = [(s["key"], build_h34_backtest_command(study=args.study, spec=s)) for s in specs]
        submit_jobs_parallel(
            jobs,
            section="runs",
            registry_path=args.registry,
            max_workers=args.max_workers,
        )

    if args.submit_redteam:
        p1_state = _resolve_phase1_state(args.registry)
        matrix_map = {
            s["key"]: s
            for s in build_h34_matrix_specs(p1_state["factor_ids"], p1_state["best_lgbm50yi_key"])
        }
        runs_map, _ = _resolve_bt_maps(args.registry)
        rt_keys = list(args.rt_key)
        if not rt_keys:
            raise ValueError("Pass one or more --rt-key <key> after reviewing --analyze triggers")
        for rk in rt_keys:
            if rk not in matrix_map or rk not in runs_map:
                raise RuntimeError(f"Unknown or missing --rt-key {rk}")
            jobs, fixed = build_redteam_jobs(args.study, rk, matrix_map[rk], runs_map[rk])
            print(f"[redteam] key={rk}, center 100m_r1=BT#{fixed['100m_r1']}", flush=True)
            submit_jobs_parallel(
                jobs,
                section="redteam",
                registry_path=args.registry,
                max_workers=args.max_workers,
            )

    if args.analyze or not (args.run_phase1 or args.submit_matrix or args.submit_redteam):
        out_path = args.out_json or (default_cache_root() / "h34_results.json")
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
