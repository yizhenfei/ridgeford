"""End-to-end batch runner and reproducible analyzer for Study 24 H31a.

Covers:
  - Pre/post OOS blind-state guard: `Study 24` `current_segment_seq == 1`, `Seg2 == LOCKED`,
    backtest window strictly `2019-01-02..2024-12-31`, local Tushare PIT `index_weight`
    strictly `2018..2024` only.
  - Read-only baselines (never rerun):
      * `BT#2365`: `[68490, 66308]`, `wb=60`, `CONSTITUENT_MATCHED`, `U_sat=35, h=80, k=120, buf=350`
      * `BT#2380`: `[68490, 66308, 70808]`, `30/45/25`, `CONSTITUENT_MATCHED`, `U_sat=35, h=80, k=120, buf=350`
      * `BT#2332`: `[68490, 66308]`, `wb=60`, `SHRUNK_MINVAR`, `h=50, k=120, buf=350`
      * `BT#2331`: `[68490, 66308]`, `wb=60`, `SHRUNK_MINVAR`, `h=40, k=120, buf=350`
  - Part A — Raw CSI800 fast-leg replacement (`F#72079` vs `F#66308`, 7 backtests `BT#2398..2404`):
      * `A1_wb50`: `[68490, 72079]`, `wb=50` -> `CM (U_sat=35, h=80)`, `MV (h=50)`, `MV (h=40)`
      * `A2_wb60`: `[68490, 72079]`, `wb=60` -> `CM (U_sat=35, h=80)`, `MV (h=50)`, `MV (h=40)`
      * `A3_3leg`: `[68490, 72079, 70808]`, `30/45/25` -> `CM (U_sat=35, h=80)`
  - Part B1 — Blocked `equal_rank + sample_filter` combines (`#4751/#4752/#4753`) + 3 isolation probes
    (`#4761/#4762/#4763`) + 1-shot minimal `lgbm` isolation probe (`--submit-lgbm-probe`, no retries).
  - Part B Option 2 — 7 strategy-layer fast backtests (`build_id=58`, `85/15`, `fmin=1250`, `wb=60`):
      * `[68490, 66308]`: `CM (U_sat=35/20/0, h=80, k=80/buf=250)`, `CM (U_sat=0, h=80, k=120/buf=350)`,
        `MV (h=50, k=80/buf=250)`, `MV (h=40, k=80/buf=250)`
      * `[68490, 72079]`: `CM (U_sat=0, h=80, k=80/buf=250)`
  - Part C — PIT 3-bucket (`000300.SH / 000905.SH / non-constituent`) pure-stock decomposition,
    explicit `H-CSI800-2` verdict (`>= +0.75%/yr` CSI300/CSI500/CSI800-core standalone CAGR gain),
    and conditional `RT-G1..RT-G8` + `PR #254` + `v2_eod_reconcile.py` trigger.

Strict Compliance Guardrails:
  - Zero edits to `.qsuite.toml`, `strategies/`, `scripts/v2_release_gate.py`, or `main`.
  - Zero `strategy push/build/compile` (reuses `ridgeford_abs_v2_pre`, `build_id = 58`).
  - Zero hardcoded personal paths; all runtime caches/registries stay under out-of-repo temp dir.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_h31a_csi800_fastleg.py --study 24 --submit-lgbm-probe --submit-part-b

    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_h31a_csi800_fastleg.py --study 24 --analyze \\
        --out-json docs/experiments/v2-h31a-csi800-fastleg-results.json
"""

from __future__ import annotations

import argparse
import bisect
import concurrent.futures
import copy
import json
import math
import shutil
import subprocess
import sys
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_backlog2_phase_a import compute_holdings_jaccard
from analyze_v2_h29_constituent_matched import (
    _fut_mult,
    _window_ret_mdd,
    evaluate_blueprint_63,
    load_or_build_pit_constituents,
)
from analyze_v2_h30_largecap_3leg import (
    IN_SAMPLE_START_DATE,
    MICROCAP_2M_END,
    MICROCAP_PEAK_END,
    MICROCAP_PEAK_START,
    compute_if_notional_share_pct,
    compute_iso_notional_drag_pct,
    compute_window_ret_mdd_from_curve,
    extract_run_id_from_cli_payload,
)
from analyze_v2_m15_hotswap import compute_exact_pnl_identity, evaluate_v22_gates
from analyze_v2_p2p_slow2_f68492 import (
    CELL_ORDER,
    summarize_grid_cells,
    summarize_pr254_rows,
    summarize_row,
)
from analyze_v2_stage1bc import extract_run_record
from v2_m2_intake_pipeline import (
    FROZEN_BUILD_ID,
    FROZEN_STRATEGY,
    REDTEAM_SUITE_CELLS,
    _hydrate_cached_exports,
    assert_pnl_identity_closed,
    fetch_factor_json,
    fetch_study_json,
    run_audit,
    validate_study_guard_payload,
)
from v2_redteam_stress_suite import (
    DEFAULT_EXPORT_BASE,
    IN_SAMPLE_MAX_DATE,
    OOS_CUTOFF,
    assert_oos_clean,
    compute_924_squeeze_diagnostics,
    compute_microcap_window_diagnostics,
    default_cache_root,
    load_export_bundle,
)

# ---------------------------------------------------------------------------
# Constants, Baselines & Experiment Matrix
# ---------------------------------------------------------------------------
DEFAULT_STUDY = 24
DEFAULT_MAX_WORKERS = 6
REGISTRY_FILENAME = "h31a_run_registry.json"
RECONCILE_CACHE_FILENAME = "h31a_eod_reconcile_summary.json"
EXPECTED_FEE_BPS = 15.0
MAX_ABS_CORR_VOL = 0.25
CALIBRATION_STRENGTH_STEP = 0.10
H_CSI800_2_MIN_GAIN_PCT = 0.75

STATIC_FACTOR_IDS: tuple[int, ...] = (68490, 66308, 70808, 72079)

BASELINE_SPECS: list[dict[str, Any]] = [
    {
        "key": "baseline__bt2365",
        "part": "baseline",
        "bt": 2365,
        "combo": "B_H29",
        "signals": "68490/66308",
        "weights_label": "40/60/0",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "regime": "m_u35_h80_k120",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 35,
        "h": 80,
        "top_k": 120,
        "hold_buffer_k": 350,
        "split": "85/15",
        "is_baseline": True,
        "label": "基线 BT#2365 (H29 CM U_sat=35 h=80 k=120)",
    },
    {
        "key": "baseline__bt2380",
        "part": "baseline",
        "bt": 2380,
        "combo": "B_H30",
        "signals": "68490/66308/70808",
        "weights_label": "30/45/25",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": 70808,
        "alpha_b_weight_pct": 45,
        "alpha_c_weight_pct": 25,
        "regime": "m_u35_h80_k120",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 35,
        "h": 80,
        "top_k": 120,
        "hold_buffer_k": 350,
        "split": "85/15",
        "is_baseline": True,
        "label": "基线 BT#2380 (H30 3-leg CM U_sat=35 h=80 k=120)",
    },
    {
        "key": "baseline__bt2332",
        "part": "baseline",
        "bt": 2332,
        "combo": "B_H22",
        "signals": "68490/66308",
        "weights_label": "40/60/0",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "regime": "v_h50_k120",
        "mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 50,
        "top_k": 120,
        "hold_buffer_k": 350,
        "split": "85/15",
        "is_baseline": True,
        "label": "基线 BT#2332 (SHRUNK_MINVAR h=50 k=120)",
    },
    {
        "key": "baseline__bt2331",
        "part": "baseline",
        "bt": 2331,
        "combo": "B_H22",
        "signals": "68490/66308",
        "weights_label": "40/60/0",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "regime": "v_h40_k120",
        "mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 40,
        "top_k": 120,
        "hold_buffer_k": 350,
        "split": "85/15",
        "is_baseline": True,
        "label": "基线 BT#2331 (SHRUNK_MINVAR h=40 k=120)",
    },
]

PART_A_SPECS: list[dict[str, Any]] = [
    {
        "key": "A1_wb50__m_u35_h80",
        "part": "A",
        "combo": "A1_wb50",
        "alpha": 68490,
        "alpha_b": 72079,
        "alpha_c": None,
        "alpha_b_weight_pct": 50,
        "alpha_c_weight_pct": 0,
        "weights_label": "50/50/0",
        "regime": "m_u35_h80_k120",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 35,
        "h": 80,
        "top_k": 120,
        "hold_buffer_k": 350,
        "split": "85/15",
        "base_bt": 2365,
    },
    {
        "key": "A1_wb50__v_h50",
        "part": "A",
        "combo": "A1_wb50",
        "alpha": 68490,
        "alpha_b": 72079,
        "alpha_c": None,
        "alpha_b_weight_pct": 50,
        "alpha_c_weight_pct": 0,
        "weights_label": "50/50/0",
        "regime": "v_h50_k120",
        "mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 50,
        "top_k": 120,
        "hold_buffer_k": 350,
        "split": "85/15",
        "base_bt": 2332,
    },
    {
        "key": "A1_wb50__v_h40",
        "part": "A",
        "combo": "A1_wb50",
        "alpha": 68490,
        "alpha_b": 72079,
        "alpha_c": None,
        "alpha_b_weight_pct": 50,
        "alpha_c_weight_pct": 0,
        "weights_label": "50/50/0",
        "regime": "v_h40_k120",
        "mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 40,
        "top_k": 120,
        "hold_buffer_k": 350,
        "split": "85/15",
        "base_bt": 2331,
    },
    {
        "key": "A2_wb60__m_u35_h80",
        "part": "A",
        "combo": "A2_wb60",
        "alpha": 68490,
        "alpha_b": 72079,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "weights_label": "40/60/0",
        "regime": "m_u35_h80_k120",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 35,
        "h": 80,
        "top_k": 120,
        "hold_buffer_k": 350,
        "split": "85/15",
        "base_bt": 2365,
    },
    {
        "key": "A2_wb60__v_h50",
        "part": "A",
        "combo": "A2_wb60",
        "alpha": 68490,
        "alpha_b": 72079,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "weights_label": "40/60/0",
        "regime": "v_h50_k120",
        "mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 50,
        "top_k": 120,
        "hold_buffer_k": 350,
        "split": "85/15",
        "base_bt": 2332,
    },
    {
        "key": "A2_wb60__v_h40",
        "part": "A",
        "combo": "A2_wb60",
        "alpha": 68490,
        "alpha_b": 72079,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "weights_label": "40/60/0",
        "regime": "v_h40_k120",
        "mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 40,
        "top_k": 120,
        "hold_buffer_k": 350,
        "split": "85/15",
        "base_bt": 2331,
    },
    {
        "key": "A3_3leg__m_u35_h80",
        "part": "A",
        "combo": "A3_3leg",
        "alpha": 68490,
        "alpha_b": 72079,
        "alpha_c": 70808,
        "alpha_b_weight_pct": 45,
        "alpha_c_weight_pct": 25,
        "weights_label": "30/45/25",
        "regime": "m_u35_h80_k120",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 35,
        "h": 80,
        "top_k": 120,
        "hold_buffer_k": 350,
        "split": "85/15",
        "base_bt": 2380,
    },
]

# Blocked Part B1 combine contracts (kept for auditability & bug reproduction evidence)
COMBINE_SPECS: dict[str, dict[str, Any]] = {
    "F_fast_cap50": {
        "key": "F_fast_cap50",
        "factor_set": 116,
        "model_type": "equal_rank",
        "name_prefix": "csi800_w1_c5d_id_cap50_eqrank_pn_ss_lb60",
        "role": "fast_cap50 (FS#116, >=50yi)",
        "overrides": {
            "sample_filter": {"min_circ_cap_yi": 50.0, "exclude_st": True, "exclude_bj": True},
            "rank_within_filtered": True,
            "predict_scope": "filtered",
            "post_neutralize": {
                "controls": "sector_size",
                "lookback_days": 60,
                "strength": 0.35,
                "style": "vol",
            },
        },
    },
    "F_fast_cap80": {
        "key": "F_fast_cap80",
        "factor_set": 116,
        "model_type": "equal_rank",
        "name_prefix": "csi800_w1_c5d_id_cap80_eqrank_pn_ss_lb60",
        "role": "fast_cap80 (FS#116, >=80yi)",
        "overrides": {
            "sample_filter": {"min_circ_cap_yi": 80.0, "exclude_st": True, "exclude_bj": True},
            "rank_within_filtered": True,
            "predict_scope": "filtered",
            "post_neutralize": {
                "controls": "sector_size",
                "lookback_days": 60,
                "strength": 0.35,
                "style": "vol",
            },
        },
    },
    "F_slow_cap50": {
        "key": "F_slow_cap50",
        "factor_set": 85,
        "model_type": "equal_rank",
        "name_prefix": "v2_m2_w2_fs85_cap50_eqrank_pn_ss_lb60",
        "role": "slow_cap50 (FS#85, >=50yi)",
        "overrides": {
            "sample_filter": {"min_circ_cap_yi": 50.0, "exclude_st": True, "exclude_bj": True},
            "rank_within_filtered": True,
            "predict_scope": "filtered",
            "post_neutralize": {
                "controls": "sector_size",
                "lookback_days": 60,
                "strength": 0.20,
                "style": "vol",
            },
        },
    },
}

LGBM_DIAG_PROBE_SPEC: dict[str, Any] = {
    "key": "lgbm_diag_cap50_filt",
    "factor_set": 116,
    "model_type": "lgbm",
    "target_name": "h31a_diag_lgbm_cap50_filt",
    "role": "lgbm_diag_cap50_filt (FS#116, >=50yi, 1-shot probe)",
    "overrides": {
        "sample_filter": {"min_circ_cap_yi": 50.0, "exclude_st": True, "exclude_bj": True},
        "predict_scope": "filtered",
    },
}

COMBINE_BUG_REPRO_RUNS: list[dict[str, Any]] = [
    {
        "combine_id": 3840,
        "factor_set_id": 116,
        "model_type": "equal_rank",
        "target_name": "csi800_w1_c5d_id_eqrank_pn_ss_lb60_s35",
        "sample_filter_cap_yi": None,
        "rank_within_filtered": None,
        "predict_scope": None,
        "post_neutralize_s": 0.35,
        "status": "completed",
        "result_factor_id": 72079,
        "stage": "归档",
        "finalize_req_bytes": 44555987,
        "error_message": None,
        "note": "控制组（无 sample_filter）成功",
    },
    {
        "combine_id": 4751,
        "factor_set_id": 116,
        "model_type": "equal_rank",
        "target_name": "csi800_w1_c5d_id_cap80_eqrank_pn_ss_lb60_s35",
        "sample_filter_cap_yi": 80,
        "rank_within_filtered": True,
        "predict_scope": "filtered",
        "post_neutralize_s": 0.35,
        "status": "failed",
        "result_factor_id": None,
        "stage": "评估",
        "finalize_req_bytes": None,
        "error_message": "invalid combination result",
        "note": "Part B1 原规格 F_fast_cap80",
    },
    {
        "combine_id": 4752,
        "factor_set_id": 85,
        "model_type": "equal_rank",
        "target_name": "v2_m2_w2_fs85_cap50_eqrank_pn_ss_lb60_s20",
        "sample_filter_cap_yi": 50,
        "rank_within_filtered": True,
        "predict_scope": "filtered",
        "post_neutralize_s": 0.20,
        "status": "failed",
        "result_factor_id": None,
        "stage": "评估",
        "finalize_req_bytes": None,
        "error_message": "invalid combination result",
        "note": "Part B1 原规格 F_slow_cap50",
    },
    {
        "combine_id": 4753,
        "factor_set_id": 116,
        "model_type": "equal_rank",
        "target_name": "csi800_w1_c5d_id_cap50_eqrank_pn_ss_lb60_s35",
        "sample_filter_cap_yi": 50,
        "rank_within_filtered": True,
        "predict_scope": "filtered",
        "post_neutralize_s": 0.35,
        "status": "failed",
        "result_factor_id": None,
        "stage": "评估",
        "finalize_req_bytes": 23281584,
        "error_message": "invalid combination result",
        "note": "Part B1 原规格 F_fast_cap50",
    },
    {
        "combine_id": 4762,
        "factor_set_id": 116,
        "model_type": "equal_rank",
        "target_name": "h31a_diag_cap50_filt_nopn",
        "sample_filter_cap_yi": 50,
        "rank_within_filtered": True,
        "predict_scope": "filtered",
        "post_neutralize_s": None,
        "status": "failed",
        "result_factor_id": None,
        "stage": "评估",
        "finalize_req_bytes": 23281520,
        "error_message": "invalid combination result",
        "note": "隔离探针 1：剔除 post_neutralize",
    },
    {
        "combine_id": 4763,
        "factor_set_id": 116,
        "model_type": "equal_rank",
        "target_name": "h31a_diag_cap50_predall_pn35",
        "sample_filter_cap_yi": 50,
        "rank_within_filtered": True,
        "predict_scope": "all",
        "post_neutralize_s": 0.35,
        "status": "failed",
        "result_factor_id": None,
        "stage": "评估",
        "finalize_req_bytes": 44446941,
        "error_message": "invalid combination result",
        "note": "隔离探针 2：predict_scope=all（全市场 44.4MB 仍失败）",
    },
    {
        "combine_id": 4761,
        "factor_set_id": 116,
        "model_type": "equal_rank",
        "target_name": "h31a_diag_cap20_filt_pn35",
        "sample_filter_cap_yi": 20,
        "rank_within_filtered": True,
        "predict_scope": "filtered",
        "post_neutralize_s": 0.35,
        "status": "failed",
        "result_factor_id": None,
        "stage": "评估",
        "finalize_req_bytes": 37437633,
        "error_message": "invalid combination result",
        "note": "隔离探针 3：min_circ_cap_yi=20",
    },
]

# Option 2 — Strategy-layer fast backtests (7 runs, build_id=58, 85/15, fmin=1250, wb=60)
PART_B_OPTION2_SPECS: list[dict[str, Any]] = [
    {
        "key": "B2_cur__m_u35_h80_k80",
        "part": "B_opt2",
        "combo": "B2_cur",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "weights_label": "40/60/0",
        "regime": "m_u35_h80_k80",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 35,
        "h": 80,
        "top_k": 80,
        "hold_buffer_k": 250,
        "split": "85/15",
        "base_bt": 2365,
    },
    {
        "key": "B2_cur__m_u20_h80_k80",
        "part": "B_opt2",
        "combo": "B2_cur",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "weights_label": "40/60/0",
        "regime": "m_u20_h80_k80",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 20,
        "h": 80,
        "top_k": 80,
        "hold_buffer_k": 250,
        "split": "85/15",
        "base_bt": 2365,
    },
    {
        "key": "B2_cur__m_u0_h80_k80",
        "part": "B_opt2",
        "combo": "B2_cur",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "weights_label": "40/60/0",
        "regime": "m_u0_h80_k80",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 0,
        "h": 80,
        "top_k": 80,
        "hold_buffer_k": 250,
        "split": "85/15",
        "base_bt": 2365,
    },
    {
        "key": "B2_cur__m_u0_h80_k120",
        "part": "B_opt2",
        "combo": "B2_cur",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "weights_label": "40/60/0",
        "regime": "m_u0_h80_k120",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 0,
        "h": 80,
        "top_k": 120,
        "hold_buffer_k": 350,
        "split": "85/15",
        "base_bt": 2365,
    },
    {
        "key": "B2_cur__v_h50_k80",
        "part": "B_opt2",
        "combo": "B2_cur",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "weights_label": "40/60/0",
        "regime": "v_h50_k80",
        "mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 50,
        "top_k": 80,
        "hold_buffer_k": 250,
        "split": "85/15",
        "base_bt": 2332,
    },
    {
        "key": "B2_cur__v_h40_k80",
        "part": "B_opt2",
        "combo": "B2_cur",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "weights_label": "40/60/0",
        "regime": "v_h40_k80",
        "mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 40,
        "top_k": 80,
        "hold_buffer_k": 250,
        "split": "85/15",
        "base_bt": 2331,
    },
    {
        "key": "B2_csi800__m_u0_h80_k80",
        "part": "B_opt2",
        "combo": "B2_csi800",
        "alpha": 68490,
        "alpha_b": 72079,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "weights_label": "40/60/0",
        "regime": "m_u0_h80_k80",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 0,
        "h": 80,
        "top_k": 80,
        "hold_buffer_k": 250,
        "split": "85/15",
        "base_bt": 2365,
    },
]

THREE_BUCKET_TARGET_KEYS: tuple[str, ...] = (
    "baseline__bt2332",
    "baseline__bt2365",
    "baseline__bt2380",
    "A2_wb60__m_u35_h80",
    "A2_wb60__v_h50",
    "A3_3leg__m_u35_h80",
    "B2_cur__m_u35_h80_k80",
    "B2_cur__m_u20_h80_k80",
    "B2_cur__m_u0_h80_k80",
    "B2_cur__m_u0_h80_k120",
    "B2_cur__v_h50_k80",
    "B2_cur__v_h40_k80",
    "B2_csi800__m_u0_h80_k80",
)

BREAKTHROUGH_THRESHOLDS: dict[str, dict[str, float]] = {
    "cm_vs_bt2365_2380": {
        "cagr_gt_pct": 12.40,
        "if_share_ge_pct": 30.0,
        "mdd_le_pct": 10.50,
    },
    "minvar_vs_bt2332": {
        "cagr_gt_pct": 13.65,
        "sharpe_gt": 1.135,
    },
}

# Frozen IDs (backfilled after execution for 100% deterministic offline reproduction).
FROZEN_PART_A_BT_IDS: dict[str, int] = {
    "A1_wb50__v_h50": 2398,
    "A1_wb50__m_u35_h80": 2399,
    "A2_wb60__v_h40": 2400,
    "A2_wb60__m_u35_h80": 2401,
    "A1_wb50__v_h40": 2402,
    "A3_3leg__m_u35_h80": 2403,
    "A2_wb60__v_h50": 2404,
}
FROZEN_PART_B_BT_IDS: dict[str, int] = {
    "B2_cur__v_h40_k80": 2405,
    "B2_cur__m_u0_h80_k80": 2406,
    "B2_cur__v_h50_k80": 2407,
    "B2_cur__m_u0_h80_k120": 2408,
    "B2_cur__m_u20_h80_k80": 2409,
    "B2_cur__m_u35_h80_k80": 2410,
    "B2_csi800__m_u0_h80_k80": 2411,
}
FROZEN_LGBM_PROBE: dict[str, Any] | None = {
    "bonus_bt_id": None,
    "combine_id": 4768,
    "error_message": None,
    "eval_meta": {
        "avg_pool_count": 1714.7,
        "calmar": 0.158,
        "corr_liq": -0.1166,
        "corr_size": 0.1756,
        "corr_vol": -0.258,
        "coverage": 0.4036,
        "eval_end_date": "2024-12-31",
        "factor_id": 72080,
        "fee_bps": 15.0,
        "ir": 0.336,
        "max_dd_pct": 6.97,
        "name": "h31a_diag_lgbm_cap50_filt",
        "role": "lgbm_diag_cap50_filt (FS#116, >=50yi, 1-shot probe)",
        "to10_5d": 0.2972,
        "top10_20d_pct": 2.4,
        "top10_5d_pct": 2.12,
        "top10_ir_20d": 0.432,
        "top10_ir_5d": 0.358,
        "top5_5d_pct": 1.65,
        "top5_ir_5d": 0.22,
    },
    "factor_set_id": 116,
    "finalize_req_bytes": 13313369,
    "gate": {
        "abs_corr_vol": 0.258,
        "corr_vol": -0.258,
        "corr_vol_ok": False,
        "factor_id": 72080,
        "fee_bps": 15.0,
        "fee_bps_alert": False,
        "fee_bps_ok": True,
        "needs_calibration": True,
    },
    "model_type": "lgbm",
    "post_neutralize_s": None,
    "predict_scope": "filtered",
    "rank_within_filtered": None,
    "result_factor_id": 72080,
    "sample_filter_cap_yi": 50,
    "stage": "归档",
    "status": "completed",
    "target_name": "h31a_diag_lgbm_cap50_filt",
}
FROZEN_REDTEAM_GRIDS: dict[str, dict[str, int]] = {}


# ---------------------------------------------------------------------------
# Pure Helpers: CLI Construction, Factor Gates, H-CSI800-2 & Breakthroughs
# ---------------------------------------------------------------------------
def resolve_qsuite_bin() -> str:
    """Resolve `qsuite` binary without hardcoding personal home paths."""
    found = shutil.which("qsuite")
    if found:
        return found
    cand = Path.home() / ".local" / "bin" / "qsuite"
    return str(cand) if cand.is_file() else "qsuite"


def combine_target_name(prefix: str, strength: float) -> str:
    """Build deterministic combine target factor name matching Study 24 conventions."""
    return f"{prefix}_s{round(strength * 100):02d}"


def build_combine_command(
    *,
    study: int,
    factor_set: int,
    model_type: str,
    target_name: str,
    overrides: dict[str, Any],
    wait_timeout_secs: int = 1200,
) -> list[str]:
    """Construct `qsuite combine run` command strictly within Study 24 Seg1."""
    return [
        resolve_qsuite_bin(),
        "combine",
        "run",
        "--study",
        str(study),
        "--factor-set",
        str(factor_set),
        "--model-type",
        str(model_type),
        "--name",
        target_name,
        "--overrides",
        json.dumps(overrides, separators=(",", ":"), sort_keys=True),
        "--wait",
        "--wait-timeout-secs",
        str(wait_timeout_secs),
        "--json",
    ]


def build_h31a_backtest_command(
    *,
    study: int,
    run_name: str,
    spec: dict[str, Any],
    capital_m: int = 100,
    slippage_bps: int = 15,
    future_slippage_ticks: int = 1,
    roll_policy: str = "FIXED_D_MINUS",
    roll_lead_days: int = 5,
    roll_split_days: int = 3,
    build_id: int = FROZEN_BUILD_ID,
    tags: list[str] | None = None,
    wait_timeout_secs: int = 1800,
) -> list[str]:
    """Construct exact `qsuite backtest run` command for H31a (build_id=58, 85/15)."""
    if capital_m <= 0:
        raise ValueError(f"capital_m must be positive, got {capital_m}")
    total_cash = capital_m * 1_000_000
    stock_cash = round(total_cash * 0.85)
    fut_cash = total_cash - stock_cash

    top_k = int(spec["top_k"])
    hold_buffer_k = int(spec["hold_buffer_k"])
    if hold_buffer_k < top_k:
        raise ValueError(f"hold_buffer_k ({hold_buffer_k}) must be >= top_k ({top_k})")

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
        f"alpha={int(spec['alpha'])}",
        "--factor",
        f"alpha_b={int(spec['alpha_b'])}",
    ]
    if spec.get("alpha_c") is not None:
        cmd.extend(["--factor", f"alpha_c={int(spec['alpha_c'])}"])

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
    for tag in tags or ["v2_h31a_csi800_fastleg"]:
        cmd.extend(["--tag", tag])

    params: dict[str, str] = {
        "alpha_b_weight_pct": str(int(spec["alpha_b_weight_pct"])),
        "alpha_c_weight_pct": str(int(spec["alpha_c_weight_pct"])),
        "beta_prior_shrink_pct": "25",
        "beta_window_days": "120",
        "cap_balance_mode": "NONE",
        "dd_guard_enabled": "false",
        "fut_max_share_bps": "1900",
        "fut_min_share_bps": "1250",
        "fut_target_share_bps": "1500",
        "hedge_mode": str(spec["mode"]),
        "hedge_ratio_pct": str(int(spec["h"])),
        "hold_buffer_k": str(hold_buffer_k),
        "max_sector_pct": "20",
        "max_single_weight_bps": "300",
        "min_avg_amount_wan": "3000",
        "min_circ_cap_yi": "20",
        "rebalance_days": "5",
        "risk_tier": "CUSTOM",
        "roll_lead_days": str(roll_lead_days),
        "roll_policy": str(roll_policy),
        "roll_split_days": str(roll_split_days),
        "satellite_max_pct": str(int(spec["u_sat"])),
        "top_k": str(top_k),
        "vol_ortho_lambda_pct": "0",
        "vol_ortho_window": "20",
        "weight_mode": "EQUAL",
    }
    for k, v in sorted(params.items()):
        cmd.extend(["--param", f"{k}={v}"])
    return cmd


def extract_combine_ids_from_payload(payload: dict[str, Any]) -> tuple[int | None, int | None]:
    """Extract `(combine_id, result_factor_id)` robustly from `qsuite combine run --json`."""
    containers: list[dict[str, Any]] = [payload]
    for nested in ("combine", "run", "result", "data"):
        val = payload.get(nested)
        if isinstance(val, dict):
            containers.append(val)

    combine_id: int | None = None
    factor_id: int | None = None
    for obj in containers:
        if combine_id is None and obj.get("id") is not None:
            combine_id = int(obj["id"])
        if combine_id is None and obj.get("combine_id") is not None:
            combine_id = int(obj["combine_id"])
        if combine_id is None and obj.get("run_id") is not None:
            combine_id = int(obj["run_id"])
        if factor_id is None and obj.get("result_factor_id") is not None:
            factor_id = int(obj["result_factor_id"])
        if factor_id is None and obj.get("factor_id") is not None:
            factor_id = int(obj["factor_id"])
    return combine_id, factor_id


def compact_factor_eval(factor_payload: dict[str, Any], *, role: str) -> dict[str, Any]:
    """Extract strictly in-sample, hygiene-clean factor evaluation metadata."""
    f = factor_payload["factor"]
    ev = factor_payload["eval"]
    ed = str(ev.get("end_date") or "")[:10]
    if ed and ed >= OOS_CUTOFF:
        raise AssertionError(f"OOS FIREWALL VIOLATION on F#{f.get('id')}: end_date={ed}")
    return {
        "factor_id": int(f["id"]),
        "name": str(f.get("name") or f"F#{f['id']}"),
        "role": role,
        "eval_end_date": ed,
        "fee_bps": float(ev.get("fee_bps", 0.0)),
        "avg_pool_count": round(float(ev.get("avg_pool_count", 0.0)), 1),
        "coverage": round(float(ev.get("coverage", 0.0)), 4),
        "ir": round(float(ev["ir"]), 3),
        "calmar": round(float(ev["calmar"]), 3),
        "max_dd_pct": round(float(ev["max_drawdown"]) * 100.0, 2),
        "corr_vol": round(float(ev["corr_vol"]), 4),
        "corr_size": round(float(ev["corr_size"]), 4),
        "corr_liq": round(float(ev["corr_liq"]), 4),
        "to10_5d": round(float(ev["top10_one_sided_turnover_5d"]), 4),
        "top5_5d_pct": round(float(ev["top5_ann_excess_5d"]) * 100.0, 2),
        "top5_ir_5d": round(float(ev["top5_ir_5d"]), 3),
        "top10_5d_pct": round(float(ev["top10_ann_excess_5d"]) * 100.0, 2),
        "top10_ir_5d": round(float(ev["top10_ir_5d"]), 3),
        "top10_20d_pct": round(float(ev["top10_ann_excess_20d"]) * 100.0, 2),
        "top10_ir_20d": round(float(ev["top10_ir_20d"]), 3),
    }


def evaluate_combine_factor_gate(
    meta: dict[str, Any],
    *,
    expected_fee_bps: float = EXPECTED_FEE_BPS,
    max_abs_corr_vol: float = MAX_ABS_CORR_VOL,
) -> dict[str, Any]:
    """Validate `fee_bps == 15.0` and `|corr_vol| <= 0.25` for a newly combined factor."""
    fee = float(meta["fee_bps"])
    cvol = float(meta["corr_vol"])
    fee_ok = abs(fee - expected_fee_bps) <= 1e-9
    cvol_ok = abs(cvol) <= max_abs_corr_vol
    return {
        "factor_id": int(meta["factor_id"]),
        "fee_bps": fee,
        "fee_bps_ok": fee_ok,
        "fee_bps_alert": not fee_ok,
        "corr_vol": cvol,
        "abs_corr_vol": round(abs(cvol), 4),
        "corr_vol_ok": cvol_ok,
        "needs_calibration": not cvol_ok,
    }


def make_lgbm_bonus_spec(factor_id: int) -> dict[str, Any]:
    """Build the single conditional CM bonus backtest spec if `lgbm` probe succeeds."""
    return {
        "key": "B_lgbm__m_u35_h80_k120",
        "part": "B_lgbm",
        "combo": "B_lgbm",
        "alpha": 68490,
        "alpha_b": int(factor_id),
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "weights_label": "40/60/0",
        "regime": "m_u35_h80_k120",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 35,
        "h": 80,
        "top_k": 120,
        "hold_buffer_k": 350,
        "split": "85/15",
        "base_bt": 2365,
    }


def evaluate_h31a_breakthrough_triggers(row: dict[str, Any]) -> dict[str, Any]:
    """Check H31a conditional Red-Team breakthrough rules."""
    mode = str(row.get("mode") or "")
    pos_ok = str(row.get("pos_years") or "") == "6/6"
    cagr = float(row.get("cagr_pct") or 0.0)
    mdd = float(row.get("mdd_pct") or 999.0)
    sharpe = float(row.get("sharpe") or 0.0)
    if_sh = float(row.get("if_share_of_short_pct") or 0.0)

    cm_t = BREAKTHROUGH_THRESHOLDS["cm_vs_bt2365_2380"]
    mv_t = BREAKTHROUGH_THRESHOLDS["minvar_vs_bt2332"]

    beats_cm = (
        mode == "CONSTITUENT_MATCHED"
        and cagr > cm_t["cagr_gt_pct"]
        and if_sh >= cm_t["if_share_ge_pct"]
        and mdd <= cm_t["mdd_le_pct"]
        and pos_ok
    )
    beats_mv = (
        mode == "SHRUNK_MINVAR"
        and cagr > mv_t["cagr_gt_pct"]
        and sharpe > mv_t["sharpe_gt"]
    )
    tracks: list[str] = []
    if beats_cm:
        tracks.append("cm_vs_bt2365_2380")
    if beats_mv:
        tracks.append("minvar_vs_bt2332")
    return {
        "beats_cm": beats_cm,
        "beats_mv": beats_mv,
        "triggered": bool(tracks),
        "tracks": tracks,
    }


def _rank_key_row(row: dict[str, Any]) -> tuple[int, float, float, float]:
    return (
        1 if str(row.get("pos_years")) == "6/6" else 0,
        float(row.get("calmar") or 0.0),
        float(row.get("sharpe") or 0.0),
        float(row.get("cagr_pct") or 0.0),
    )


def evaluate_h_csi800_2_verdict(
    three_bucket_map: dict[str, dict[str, Any]],
    spec_by_key: dict[str, dict[str, Any]],
    *,
    min_gain_pct: float = H_CSI800_2_MIN_GAIN_PCT,
) -> dict[str, Any]:
    """Compare CSI300 / CSI500 / CSI800-core standalone CAGR vs matched baseline.

    Includes head-to-head `B2_csi800__m_u0_h80_k80` vs `B2_cur__m_u0_h80_k80` when both exist.
    """
    key_to_base_label = {
        2332: "baseline__bt2332",
        2365: "baseline__bt2365",
        2380: "baseline__bt2380",
    }

    def bucket_cagr(entry: dict[str, Any], bname: str) -> float:
        by_b = {b["bucket"]: b for b in entry["buckets"]}
        return float(by_b[bname]["standalone_cagr_pct"])

    def _compare(key: str, base_key: str, group: str) -> dict[str, Any]:
        attr = three_bucket_map[key]
        base_attr = three_bucket_map[base_key]
        d300 = round(bucket_cagr(attr, "300") - bucket_cagr(base_attr, "300"), 2)
        d500 = round(bucket_cagr(attr, "500") - bucket_cagr(base_attr, "500"), 2)
        c800_cur = float(attr["csi800_core"]["standalone_cagr_pct"])
        c800_base = float(base_attr["csi800_core"]["standalone_cagr_pct"])
        d800 = round(c800_cur - c800_base, 2)
        return {
            "group": group,
            "key": key,
            "bt": int(attr["bt"]),
            "base_key": base_key,
            "base_bt": int(base_attr["bt"]),
            "cagr_300_pct": bucket_cagr(attr, "300"),
            "cagr_500_pct": bucket_cagr(attr, "500"),
            "cagr_800_core_pct": c800_cur,
            "delta_300_pct": d300,
            "delta_500_pct": d500,
            "delta_800_core_pct": d800,
            "pass_300": d300 >= min_gain_pct,
            "pass_500": d500 >= min_gain_pct,
            "pass_800_core": d800 >= min_gain_pct,
        }

    # Primary H-CSI800-2 comparisons: F#72079 vs matched F#66308 configuration
    primary_comps: list[dict[str, Any]] = []
    for k, bkey in (
        ("A2_wb60__m_u35_h80", "baseline__bt2365"),
        ("A2_wb60__v_h50", "baseline__bt2332"),
        ("A3_3leg__m_u35_h80", "baseline__bt2380"),
        ("B2_csi800__m_u0_h80_k80", "B2_cur__m_u0_h80_k80"),
    ):
        if k in three_bucket_map and bkey in three_bucket_map:
            primary_comps.append(_compare(k, bkey, "csi800_vs_f66308"))

    # Secondary structural comparisons: concentration (k=80) & U_sat=0 vs baselines
    secondary_comps: list[dict[str, Any]] = []
    primary_keys = {c["key"] for c in primary_comps}
    for key in three_bucket_map:
        if key.startswith("baseline__") or key in primary_keys:
            continue
        base_bt = int(spec_by_key[key]["base_bt"])
        bkey = key_to_base_label.get(base_bt)
        if bkey and bkey in three_bucket_map:
            secondary_comps.append(_compare(key, bkey, "structural_vs_base"))

    any_pass_300 = any(c["pass_300"] for c in primary_comps)
    any_pass_500 = any(c["pass_500"] for c in primary_comps)
    any_pass_800 = any(c["pass_800_core"] for c in primary_comps)

    return {
        "threshold_pct": min_gain_pct,
        "any_pass_300": any_pass_300,
        "any_pass_500": any_pass_500,
        "any_pass_800_core": any_pass_800,
        "overall_status": (
            "PASS" if any_pass_800 else ("PARTIAL" if (any_pass_300 or any_pass_500) else "FAIL")
        ),
        "best_delta_300": max(primary_comps, key=lambda r: r["delta_300_pct"])
        if primary_comps
        else None,
        "best_delta_500": max(primary_comps, key=lambda r: r["delta_500_pct"])
        if primary_comps
        else None,
        "best_delta_800_core": max(primary_comps, key=lambda r: r["delta_800_core_pct"])
        if primary_comps
        else None,
        "comparisons": primary_comps,
        "structural_comparisons": secondary_comps,
    }


def compact_reconcile_summary(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    """Keep hygiene-clean (zero >=2025 timestamps) summary of `v2_eod_reconcile.py` output."""
    if not raw:
        return None
    runs_out: list[dict[str, Any]] = []
    for item in raw.get("runs") or []:
        rl_statuses = {
            k: v.get("status")
            for k, v in (item.get("redlines") or {}).items()
            if isinstance(v, dict)
        }
        pr = item.get("pr254") or {}
        runs_out.append(
            {
                "bt_id": item.get("bt_id"),
                "as_of": str(item.get("as_of") or "")[:10],
                "overall_status": item.get("overall_status"),
                "redlines": rl_statuses,
                "pr254_status": pr.get("status"),
                "pr254_max_abs_diff_cny": pr.get("max_abs_diff_cny"),
                "pr254_delta_nav_residual_bps": pr.get("delta_nav_residual_bps"),
            }
        )
    return {
        "exit_code": raw.get("exit_code"),
        "overall_status": raw.get("overall_status"),
        "runs": runs_out,
    }


# ---------------------------------------------------------------------------
# Generalized PIT 3-Bucket Decomposition (handles U_sat = 0 cleanly)
# ---------------------------------------------------------------------------
def compute_three_bucket_attribution_ext(
    bt_id: int,
    study: int,
    export_base: Path,
    rec: dict[str, Any],
    pit_df: pd.DataFrame,
    pit_source: str,
) -> dict[str, Any]:
    """Decompose pure-stock leg into PIT CSI300 / CSI500 / non-constituent + CSI800 core."""
    assert_oos_clean(pit_df["update_date"], "pit_df:update_date")
    snaps_300 = {
        str(d): frozenset(g["security_id"])
        for d, g in pit_df[pit_df["index_code"] == "000300.SH"].groupby("update_date")
    }
    snaps_500 = {
        str(d): frozenset(g["security_id"])
        for d, g in pit_df[pit_df["index_code"] == "000905.SH"].groupby("update_date")
    }
    d300 = sorted(snaps_300.keys())
    d500 = sorted(snaps_500.keys())

    def get_sets(td: str) -> tuple[frozenset[str], frozenset[str]]:
        i3 = bisect.bisect_left(d300, td) - 1
        i5 = bisect.bisect_left(d500, td) - 1
        s3 = snaps_300[d300[i3]] if i3 >= 0 else frozenset()
        s5 = snaps_500[d500[i5]] if i5 >= 0 else frozenset()
        return s3, s5 - s3

    data, pos = load_export_bundle(bt_id, study, export_base)
    assert_oos_clean(pos["trade_date"], f"BT#{bt_id}:positions")
    ec = data["equity_curve"]
    tr = data["trades"]
    assert_oos_clean([r["trade_date"] for r in ec], f"BT#{bt_id}:equity_curve")
    assert_oos_clean([t["trade_date"] for t in tr], f"BT#{bt_id}:trades")

    tel = rec["telemetry"]
    tel_stock_net_yuan = float(tel["stock_net_wan"]) * 1e4
    rust_weights = {
        "300": float(tel["w_300_pct"]),
        "500": float(tel["w_500_pct"]),
        "other": float(tel["w_other_pct"]),
    }

    stk_pos_by_d: dict[str, dict[str, tuple[float, float, float, float]]] = defaultdict(dict)
    fut_pos_by_d: dict[str, dict[str, tuple[float, float]]] = defaultdict(dict)
    for row in pos.itertuples(index=False):
        td, sid = str(row.trade_date), str(row.security_id)
        if sid.endswith(".CCFX"):
            fut_pos_by_d[td][sid] = (float(row.qty), float(row.close_price))
        else:
            stk_pos_by_d[td][sid] = (
                float(row.qty),
                float(row.avg_cost),
                float(row.close_price),
                float(row.market_value),
            )

    stk_tr_by_d: dict[str, list[dict[str, Any]]] = defaultdict(list)
    fut_tr_by_d: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in tr:
        if str(t["security_id"]).endswith(".CCFX"):
            fut_tr_by_d[str(t["trade_date"])].append(t)
        else:
            stk_tr_by_d[str(t["trade_date"])].append(t)

    dates = [str(r["trade_date"])[:10] for r in ec]
    buckets = ("300", "500", "other")
    daily_rows: list[dict[str, Any]] = []
    w_daily_rows: list[tuple[float, float, float]] = []
    active_days = {b: 0 for b in buckets}
    active_days_800 = 0
    matched_ntcf_yuan = 0.0
    unmatched_ntcf_days = 0
    unmatched_ntcf_yuan = 0.0
    est_delist_yuan = 0.0
    est_exdiv_yuan = 0.0
    tot_stock_pnl_yuan = 0.0

    for i in range(1, len(dates)):
        dt, pdt = dates[i], dates[i - 1]
        deq = float(ec[i]["total_equity"]) - float(ec[i - 1]["total_equity"])
        dsmv = float(ec[i]["market_value"]) - float(ec[i - 1]["market_value"])
        s3, s5 = get_sets(dt)

        def classify(sym: str, _s3: frozenset[str] = s3, _s5: frozenset[str] = s5) -> str:
            if sym in _s3:
                return "300"
            if sym in _s5:
                return "500"
            return "other"

        cur_mv_b = {b: 0.0 for b in buckets}
        for sym, (_, _, _, cmv) in stk_pos_by_d[dt].items():
            if cmv > 0.0:
                cur_mv_b[classify(sym)] += cmv
        cur_mv_tot = sum(cur_mv_b.values())
        if cur_mv_tot > 0.0:
            w_daily_rows.append(
                (
                    cur_mv_b["300"] / cur_mv_tot * 100.0,
                    cur_mv_b["500"] / cur_mv_tot * 100.0,
                    cur_mv_b["other"] / cur_mv_tot * 100.0,
                )
            )
            for b in buckets:
                if cur_mv_b[b] > 0.0:
                    active_days[b] += 1
            if (cur_mv_b["300"] + cur_mv_b["500"]) > 0.0:
                active_days_800 += 1

        fut_syms = (
            set(fut_pos_by_d[pdt])
            | set(fut_pos_by_d[dt])
            | {str(t["security_id"]) for t in fut_tr_by_d[dt]}
        )
        fut_pnl = 0.0
        for sym in fut_syms:
            mult = _fut_mult(sym)
            pq, pcp = fut_pos_by_d[pdt].get(sym, (0.0, 0.0))
            _, ccp = fut_pos_by_d[dt].get(sym, (0.0, 0.0))
            for t in fut_tr_by_d[dt]:
                if str(t["security_id"]) == sym:
                    q = float(t["qty"])
                    px = float(t["price"])
                    comm = float(t["commission"])
                    dq = q if t["side"] == "Buy" else -q
                    fut_pnl += dq * (ccp - px) * mult - comm
            fut_pnl += pq * (ccp - pcp) * mult

        day_tr_by_sym: dict[str, list[dict[str, Any]]] = defaultdict(list)
        tot_stk_cf = 0.0
        for t in stk_tr_by_d[dt]:
            day_tr_by_sym[str(t["security_id"])].append(t)
            amt = float(t["amount"])
            fees = float(t["commission"]) + float(t["stamp_duty"]) + float(t["transfer_fee"])
            tot_stk_cf += (-amt - fees) if t["side"] == "Buy" else (amt - fees)

        ntcf = deq - (dsmv + tot_stk_cf) - fut_pnl
        all_syms = set(stk_pos_by_d[pdt]) | set(stk_pos_by_d[dt]) | set(day_tr_by_sym)

        pnl_sym: dict[str, float] = {}
        ca_est: dict[str, float] = {}
        prev_mv_sym: dict[str, float] = {}
        buy_amt_b = {b: 0.0 for b in buckets}
        sell_amt_b = {b: 0.0 for b in buckets}
        prev_mv_b = {b: 0.0 for b in buckets}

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
                est_delist_yuan += pmv
            else:
                drop = (exp_book - cq * ca) if (cq > 0.0 and abs(cq - exp_q) < 1e-6) else 0.0
                est = max(0.0, drop) + max(0.0, sell_rp_diff)
                if est > max(1.0, pq * 0.0005):
                    ca_est[sym] = est
                    est_exdiv_yuan += est

        if abs(ntcf) > 1e-6:
            sum_ca = sum(ca_est.values())
            if sum_ca > 0.0:
                matched_ntcf_yuan += ntcf
                for sym, w_val in ca_est.items():
                    pnl_sym[sym] += ntcf * (w_val / sum_ca)
            else:
                unmatched_ntcf_days += 1
                unmatched_ntcf_yuan += ntcf
                sum_pmv = sum(prev_mv_sym.values())
                if sum_pmv > 0.0:
                    for sym, pmv in prev_mv_sym.items():
                        if pmv > 0.0:
                            pnl_sym[sym] += ntcf * (pmv / sum_pmv)

        row_d: dict[str, Any] = {"trade_date": dt}
        day_tot_pnl = 0.0
        for b in buckets:
            bpnl = sum(v for s, v in pnl_sym.items() if classify(s) == b)
            day_tot_pnl += bpnl
            net_in = buy_amt_b[b] - sell_amt_b[b]
            denom = prev_mv_b[b] + net_in if prev_mv_b[b] == 0.0 else prev_mv_b[b] + 0.5 * net_in
            row_d[f"pnl_{b}"] = bpnl
            row_d[f"ret_{b}"] = (bpnl / denom) if denom > 0.0 else 0.0

        pnl_800 = row_d["pnl_300"] + row_d["pnl_500"]
        prev_800 = prev_mv_b["300"] + prev_mv_b["500"]
        net_in_800 = (buy_amt_b["300"] + buy_amt_b["500"]) - (sell_amt_b["300"] + sell_amt_b["500"])
        denom_800 = prev_800 + net_in_800 if prev_800 == 0.0 else prev_800 + 0.5 * net_in_800
        row_d["pnl_800"] = pnl_800
        row_d["ret_800"] = (pnl_800 / denom_800) if denom_800 > 0.0 else 0.0

        row_d["pnl_total"] = day_tot_pnl
        tot_prev_mv = sum(prev_mv_b.values())
        tot_net_in = sum(buy_amt_b[b] - sell_amt_b[b] for b in buckets)
        tot_denom = tot_net_in if tot_prev_mv == 0.0 else tot_prev_mv + 0.5 * tot_net_in
        row_d["ret_total"] = day_tot_pnl / max(tot_denom, 1.0)
        tot_stock_pnl_yuan += day_tot_pnl
        daily_rows.append(row_d)

    df = pd.DataFrame(daily_rows)
    closure_err_wan = (tot_stock_pnl_yuan - tel_stock_net_yuan) / 1e4
    if abs(closure_err_wan) > 0.05:
        raise AssertionError(
            f"BT#{bt_id} 3-bucket PnL closure error {closure_err_wan:+.4f}w exceeds 0.05w"
        )

    w_df = pd.DataFrame(w_daily_rows, columns=["300", "500", "other"])
    recon_weights = {b: round(float(w_df[b].mean()), 2) for b in buckets}
    weight_deltas = {b: round(recon_weights[b] - rust_weights[b], 2) for b in buckets}

    years = len(df) / 252.0
    tot_nav = (1.0 + df["ret_total"]).cumprod()
    tot_cagr_pct = (math.pow(float(tot_nav.iloc[-1]), 1.0 / years) - 1.0) * 100.0
    tot_pnl_wan = tot_stock_pnl_yuan / 1e4

    def _summarize_bucket(
        bname: str, rcol: str, pcol: str, act_d: int, rw: float, tw: float
    ) -> dict[str, Any]:
        nav = (1.0 + df[rcol]).cumprod()
        last_nav = max(float(nav.iloc[-1]), 1e-12)
        cagr_pct = (math.pow(last_nav, 1.0 / years) - 1.0) * 100.0
        pnl_w = float(df[pcol].sum()) / 1e4
        share_pct = pnl_w / tot_pnl_wan * 100.0 if abs(tot_pnl_wan) > 1e-9 else 0.0
        ann_contrib_pct = tot_cagr_pct * (pnl_w / tot_pnl_wan) if abs(tot_pnl_wan) > 1e-9 else 0.0
        yearly = {
            yr: round(_window_ret_mdd(df[df["trade_date"].str.startswith(str(yr))], rcol)[0], 2)
            for yr in range(2019, 2025)
        }
        mc_peak_ret, mc_peak_mdd = _window_ret_mdd(
            df[
                (df["trade_date"] >= MICROCAP_PEAK_START)
                & (df["trade_date"] <= MICROCAP_PEAK_END)
            ],
            rcol,
        )
        mc2_ret, mc2_mdd = _window_ret_mdd(
            df[
                (df["trade_date"] >= MICROCAP_PEAK_START)
                & (df["trade_date"] <= MICROCAP_2M_END)
            ],
            rcol,
        )
        mc4_ret, mc4_mdd = _window_ret_mdd(
            df[(df["trade_date"] >= "2023-11-01") & (df["trade_date"] <= MICROCAP_2M_END)], rcol
        )
        return {
            "bucket": bname,
            "active_days": int(act_d),
            "recon_weight_pct": round(rw, 2),
            "rust_weight_pct": round(tw, 2),
            "cum_pnl_wan": round(pnl_w, 2),
            "pnl_share_pct": round(share_pct, 2),
            "standalone_cagr_pct": round(cagr_pct, 2),
            "ann_contrib_pct": round(ann_contrib_pct, 2),
            "yearly_pct": yearly,
            "y2022_pct": yearly[2022],
            "microcap_240102_240208": {
                "ret_pct": round(mc_peak_ret, 2),
                "mdd_pct": round(mc_peak_mdd, 2),
            },
            "microcap_2401_02": {"ret_pct": round(mc2_ret, 2), "mdd_pct": round(mc2_mdd, 2)},
            "microcap_2311_2402": {"ret_pct": round(mc4_ret, 2), "mdd_pct": round(mc4_mdd, 2)},
        }

    bucket_metrics = [
        _summarize_bucket(b, f"ret_{b}", f"pnl_{b}", active_days[b], recon_weights[b], rust_weights[b])
        for b in buckets
    ]
    bucket_metrics.append(
        _summarize_bucket("total", "ret_total", "pnl_total", len(df), 100.0, 100.0)
    )
    csi800_core = _summarize_bucket(
        "csi800_core",
        "ret_800",
        "pnl_800",
        active_days_800,
        recon_weights["300"] + recon_weights["500"],
        rust_weights["300"] + rust_weights["500"],
    )

    return {
        "bt": int(bt_id),
        "pit_source": pit_source,
        "pit_snapshot_count_300": len(d300),
        "pit_snapshot_count_500": len(d500),
        "pit_date_range": [min(d300[0], d500[0]), max(d300[-1], d500[-1])],
        "invested_days": len(df),
        "years_252": round(years, 4),
        "weight_alignment": {
            "rust_telemetry_pct": rust_weights,
            "reconstructed_eod_mv_pct": recon_weights,
            "delta_pct": weight_deltas,
        },
        "closure": {
            "sum_3bucket_pnl_wan": round(tot_pnl_wan, 4),
            "telemetry_stock_net_wan": round(tel_stock_net_yuan / 1e4, 4),
            "closure_err_wan": round(closure_err_wan, 4),
            "matched_ntcf_wan": round(matched_ntcf_yuan / 1e4, 2),
            "unmatched_ntcf_days": unmatched_ntcf_days,
            "unmatched_ntcf_wan": round(unmatched_ntcf_yuan / 1e4, 2),
            "est_delist_wan": round(est_delist_yuan / 1e4, 2),
            "est_exdiv_wan": round(est_exdiv_yuan / 1e4, 2),
        },
        "buckets": bucket_metrics,
        "csi800_core": csi800_core,
    }


# ---------------------------------------------------------------------------
# Registry Persistence & Runners (1-shot lgbm probe + parallel backtests)
# ---------------------------------------------------------------------------
def default_registry_path() -> Path:
    return default_cache_root() / REGISTRY_FILENAME


def load_registry(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"combines": {}, "lgbm_probe": None, "part_a": {}, "part_b": {}, "redteam": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("combines", {})
    data.setdefault("lgbm_probe", None)
    data.setdefault("part_a", {})
    data.setdefault("part_b", {})
    data.setdefault("redteam", {})
    return data


def save_registry(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _run_single_bt_job(job: dict[str, Any]) -> tuple[str, int, dict[str, Any]]:
    proc = subprocess.run(job["cmd"], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Job {job['key']} ({job['run_name']}) failed rc={proc.returncode}: "
            f"{proc.stderr.strip() or proc.stdout.strip()[:800]}"
        )
    payload = json.loads(proc.stdout)
    bt_id = extract_run_id_from_cli_payload(payload)
    meta = {
        "bt": bt_id,
        "run_name": job["run_name"],
        "combo": job["combo"],
        "regime": job["regime"],
    }
    if "cell" in job:
        meta["cell"] = job["cell"]
    return job["key"], bt_id, meta


def submit_bt_jobs_parallel(
    jobs: list[dict[str, Any]],
    *,
    section: str,
    registry_path: Path,
    max_workers: int = DEFAULT_MAX_WORKERS,
) -> dict[str, int]:
    """Run backtest jobs concurrently via ThreadPoolExecutor with incremental checkpointing."""
    reg = load_registry(registry_path)
    sec_map = reg[section]
    pending = [j for j in jobs if j["key"] not in sec_map]
    print(
        f"[{section}] total={len(jobs)}, reused={len(jobs) - len(pending)}, "
        f"submitting={len(pending)} (workers={max_workers})",
        flush=True,
    )
    if not pending:
        return {j["key"]: int(sec_map[j["key"]]["bt"]) for j in jobs}

    lock = threading.Lock()
    errors: list[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        fmap = {pool.submit(_run_single_bt_job, j): j for j in pending}
        for fut in concurrent.futures.as_completed(fmap):
            job = fmap[fut]
            try:
                key, bt_id, meta = fut.result()
                with lock:
                    cur_reg = load_registry(registry_path)
                    cur_reg[section][key] = meta
                    save_registry(registry_path, cur_reg)
                print(f"  DONE [{section}] {key} -> BT#{bt_id} ({job['run_name']})", flush=True)
            except (RuntimeError, OSError, ValueError, json.JSONDecodeError) as exc:
                errors.append(f"{job['key']}: {exc}")
                print(f"  FAIL [{section}] {job['key']}: {exc}", file=sys.stderr, flush=True)
    if errors:
        raise RuntimeError(f"{len(errors)} job(s) failed in [{section}]: " + " | ".join(errors))
    final_reg = load_registry(registry_path)
    return {j["key"]: int(final_reg[section][j["key"]]["bt"]) for j in jobs}


def run_lgbm_diag_probe_once(study: int, registry_path: Path) -> dict[str, Any]:
    """Execute the single authorized `lgbm + sample_filter` isolation probe (NO retries)."""
    reg = load_registry(registry_path)
    if reg.get("lgbm_probe") is not None:
        print(f"[lgbm_probe] reused status={reg['lgbm_probe'].get('status')}", flush=True)
        return reg["lgbm_probe"]

    spec = LGBM_DIAG_PROBE_SPEC
    cmd = build_combine_command(
        study=study,
        factor_set=int(spec["factor_set"]),
        model_type=str(spec["model_type"]),
        target_name=str(spec["target_name"]),
        overrides=copy.deepcopy(spec["overrides"]),
        wait_timeout_secs=900,
    )
    print(f"[lgbm_probe] submitting 1-shot {spec['target_name']} (NO retries)...", flush=True)
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)

    probe_rec: dict[str, Any] = {
        "combine_id": None,
        "factor_set_id": int(spec["factor_set"]),
        "model_type": str(spec["model_type"]),
        "target_name": str(spec["target_name"]),
        "sample_filter_cap_yi": 50,
        "rank_within_filtered": None,
        "predict_scope": "filtered",
        "post_neutralize_s": None,
        "status": "unknown",
        "result_factor_id": None,
        "stage": None,
        "finalize_req_bytes": None,
        "error_message": None,
        "eval_meta": None,
        "gate": None,
        "bonus_bt_id": None,
    }

    qbin = resolve_qsuite_bin()
    cl = subprocess.run(
        [qbin, "combine", "list", "--study", str(study), "--limit", "30", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    if cl.returncode == 0:
        rows = json.loads(cl.stdout)
        hit = next((r for r in rows if r.get("target_name") == spec["target_name"]), None)
        if hit:
            cid = int(hit["id"])
            probe_rec["combine_id"] = cid
            probe_rec["status"] = hit.get("status")
            probe_rec["error_message"] = hit.get("error_message")
            probe_rec["result_factor_id"] = hit.get("result_factor_id")
            ts = subprocess.run(
                [qbin, "tasks", "show", str(cid), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            if ts.returncode == 0:
                td = json.loads(ts.stdout)
                probe_rec["stage"] = td.get("stage")
                fc = ((td.get("biz_counters") or {}).get("compute") or {}).get("FinalizeCombine")
                if isinstance(fc, dict):
                    probe_rec["finalize_req_bytes"] = fc.get("request_bytes")

    if probe_rec["result_factor_id"] is not None:
        fid = int(probe_rec["result_factor_id"])
        meta = compact_factor_eval(fetch_factor_json(fid, study), role=spec["role"])
        gate = evaluate_combine_factor_gate(meta)
        probe_rec["eval_meta"] = meta
        probe_rec["gate"] = gate
        print(
            f"  DONE [lgbm_probe] combine#{probe_rec['combine_id']} -> F#{fid} "
            f"(fee={meta['fee_bps']}, pool={meta['avg_pool_count']}, cvol={meta['corr_vol']:+.4f}, "
            f"csz={meta['corr_size']:+.4f}, ir={meta['ir']:.3f})",
            flush=True,
        )
        if gate["fee_bps_ok"] and gate["corr_vol_ok"]:
            bspec = make_lgbm_bonus_spec(fid)
            bjob = {
                "key": bspec["key"],
                "run_name": "h31a_b_lgbm_m_u35_h80_k120_8515_100m_r1",
                "combo": bspec["combo"],
                "regime": bspec["regime"],
                "cmd": build_h31a_backtest_command(
                    study=study,
                    run_name="h31a_b_lgbm_m_u35_h80_k120_8515_100m_r1",
                    spec=bspec,
                    tags=["v2_h31a_csi800_fastleg", "h31a_lgbm_bonus"],
                ),
            }
            bt_map = submit_bt_jobs_parallel(
                [bjob], section="part_b", registry_path=registry_path, max_workers=1
            )
            probe_rec["bonus_bt_id"] = bt_map[bspec["key"]]
    else:
        if probe_rec["status"] == "unknown" and proc.returncode != 0:
            probe_rec["status"] = "failed"
            probe_rec["error_message"] = (proc.stderr or proc.stdout).strip()[:300]
        print(
            f"  FAIL [lgbm_probe] combine#{probe_rec['combine_id']} stage={probe_rec['stage']} "
            f"req_bytes={probe_rec['finalize_req_bytes']} err={probe_rec['error_message']}",
            flush=True,
        )

    cur_reg = load_registry(registry_path)
    cur_reg["lgbm_probe"] = probe_rec
    save_registry(registry_path, cur_reg)
    return probe_rec


def build_part_a_jobs(study: int) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    for spec in PART_A_SPECS:
        run_name = f"h31a_{spec['key'].lower().replace('__', '_')}_8515_100m_r1"
        cmd = build_h31a_backtest_command(
            study=study,
            run_name=run_name,
            spec=spec,
            tags=["v2_h31a_csi800_fastleg", "h31a_part_a"],
        )
        jobs.append(
            {
                "key": spec["key"],
                "run_name": run_name,
                "combo": spec["combo"],
                "regime": spec["regime"],
                "cmd": cmd,
            }
        )
    return jobs


def build_part_b_option2_jobs(study: int) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    for spec in PART_B_OPTION2_SPECS:
        run_name = f"h31a_{spec['key'].lower().replace('__', '_')}_8515_100m_r1"
        cmd = build_h31a_backtest_command(
            study=study,
            run_name=run_name,
            spec=spec,
            tags=["v2_h31a_csi800_fastleg", "h31a_part_b_opt2"],
        )
        jobs.append(
            {
                "key": spec["key"],
                "run_name": run_name,
                "combo": spec["combo"],
                "regime": spec["regime"],
                "cmd": cmd,
            }
        )
    return jobs


def build_redteam_jobs(
    study: int,
    rt_key: str,
    spec: dict[str, Any],
    base_bt: int,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Build 7 non-center Red-Team jobs preserving winner's exact `top_k/buf/U_sat/factors`."""
    jobs: list[dict[str, Any]] = []
    fixed_map: dict[str, int] = {"100m_r1": int(base_bt)}
    for cell_key, cap_m, slip, ticks, rpol, lead, split_d, _is_r1_probe in REDTEAM_SUITE_CELLS:
        if cell_key == "100m_r1":
            continue
        key = f"{rt_key}__{cell_key}"
        run_name = f"h31a_rt_{rt_key.lower().replace('__', '_')}_{cell_key}"
        cmd = build_h31a_backtest_command(
            study=study,
            run_name=run_name,
            spec=spec,
            capital_m=cap_m,
            slippage_bps=slip,
            future_slippage_ticks=ticks,
            roll_policy=rpol,
            roll_lead_days=lead,
            roll_split_days=split_d,
            tags=["v2_h31a_csi800_fastleg", "h31a_redteam"],
        )
        jobs.append(
            {
                "key": key,
                "run_name": run_name,
                "combo": spec["combo"],
                "regime": spec["regime"],
                "cell": cell_key,
                "cmd": cmd,
            }
        )
    return jobs, fixed_map


# ---------------------------------------------------------------------------
# Resolution & Full Analysis Orchestrator
# ---------------------------------------------------------------------------
def _resolve_state_maps(
    registry_path: Path,
) -> tuple[dict[str, int], dict[str, int], dict[str, dict[str, int]], dict[str, Any] | None]:
    reg = load_registry(registry_path)
    part_a_ids = dict(FROZEN_PART_A_BT_IDS)
    for k, v in reg["part_a"].items():
        part_a_ids.setdefault(k, int(v["bt"]))
    part_b_ids = dict(FROZEN_PART_B_BT_IDS)
    for k, v in reg["part_b"].items():
        part_b_ids.setdefault(k, int(v["bt"]))
    lgbm_probe = FROZEN_LGBM_PROBE if FROZEN_LGBM_PROBE is not None else reg.get("lgbm_probe")
    rt_grids: dict[str, dict[str, int]] = {k: dict(v) for k, v in FROZEN_REDTEAM_GRIDS.items()}
    for k, v in reg["redteam"].items():
        rt_key, cell = k.rsplit("__", 1)
        rt_grids.setdefault(rt_key, {})[cell] = int(v["bt"])
    for rt_key, grid in rt_grids.items():
        if "100m_r1" not in grid:
            if rt_key in part_a_ids:
                grid["100m_r1"] = part_a_ids[rt_key]
            elif rt_key in part_b_ids:
                grid["100m_r1"] = part_b_ids[rt_key]
    return part_a_ids, part_b_ids, rt_grids, lgbm_probe


def run_analysis(
    *,
    study: int,
    export_base: Path,
    registry_path: Path,
    pit_csv: Path | None,
    reconcile_json: Path | None,
    out_json: Path,
) -> dict[str, Any]:
    export_base.mkdir(parents=True, exist_ok=True)
    study_guard = validate_study_guard_payload(fetch_study_json(study), study)
    part_a_ids, part_b_ids, rt_grids, lgbm_probe = _resolve_state_maps(registry_path)

    static_roles = {
        68490: "现役慢支柱 (alpha, FS#85)",
        66308: "现役快支柱 (alpha_b, FS#80)",
        70808: "H30第3腿大盘锚 (alpha_c, FS#99)",
        72079: "CSI800原口径快腿 (FS#116, s=0.35)",
    }
    factor_rows: list[dict[str, Any]] = [
        compact_factor_eval(fetch_factor_json(fid, study), role=static_roles[fid])
        for fid in STATIC_FACTOR_IDS
    ]
    if lgbm_probe and lgbm_probe.get("result_factor_id") is not None:
        fid = int(lgbm_probe["result_factor_id"])
        factor_rows.append(
            compact_factor_eval(fetch_factor_json(fid, study), role=LGBM_DIAG_PROBE_SPEC["role"])
        )

    run_specs: list[dict[str, Any]] = list(BASELINE_SPECS)
    for spec in [*PART_A_SPECS, *PART_B_OPTION2_SPECS]:
        k = spec["key"]
        id_src = part_a_ids if spec["part"] == "A" else part_b_ids
        if k not in id_src:
            raise RuntimeError(f"Missing run ID for {k}")
        s = dict(spec)
        s["bt"] = int(id_src[k])
        s["signals"] = (
            f"{s['alpha']}/{s['alpha_b']}/{s['alpha_c']}"
            if s.get("alpha_c") is not None
            else f"{s['alpha']}/{s['alpha_b']}"
        )
        s["is_baseline"] = False
        s["label"] = (
            f"{k} ({s['weights_label']}, {s['mode']}, U={s['u_sat']}, h={s['h']}, k={s['top_k']})"
        )
        run_specs.append(s)

    target_keys = list(THREE_BUCKET_TARGET_KEYS)
    if lgbm_probe and lgbm_probe.get("bonus_bt_id") is not None:
        bspec = make_lgbm_bonus_spec(int(lgbm_probe["result_factor_id"]))
        bspec["bt"] = int(lgbm_probe["bonus_bt_id"])
        bspec["signals"] = f"{bspec['alpha']}/{bspec['alpha_b']}"
        bspec["is_baseline"] = False
        bspec["label"] = f"{bspec['key']} (bonus lgbm CM U=35 h=80 k=120)"
        run_specs.append(bspec)
        target_keys.append(bspec["key"])

    spec_by_key = {s["key"]: s for s in run_specs}
    all_ids = sorted(
        {int(s["bt"]) for s in run_specs}
        | {int(bt) for g in rt_grids.values() for bt in g.values()}
    )
    _hydrate_cached_exports(all_ids, export_base)

    records: dict[int, dict[str, Any]] = {}
    for rid in all_ids:
        rec = extract_run_record(rid, study)
        rec["pnl_identity"] = compute_exact_pnl_identity(rec, None, study)
        assert_pnl_identity_closed(rec["pnl_identity"], rid)
        rec["v22_gates"] = evaluate_v22_gates(rec)
        records[rid] = rec

    _, pos_2332 = load_export_bundle(2332, study, export_base)
    _, pos_2365 = load_export_bundle(2365, study, export_base)
    _, pos_2380 = load_export_bundle(2380, study, export_base)
    assert_oos_clean(pos_2332["trade_date"], "BT#2332:positions")
    assert_oos_clean(pos_2365["trade_date"], "BT#2365:positions")
    assert_oos_clean(pos_2380["trade_date"], "BT#2380:positions")

    rows: list[dict[str, Any]] = []
    for meta in run_specs:
        rid = int(meta["bt"])
        rec = records[rid]
        exp_data, pos = load_export_bundle(rid, study, export_base)
        assert_oos_clean(pos["trade_date"], f"BT#{rid}:positions")
        sq = compute_924_squeeze_diagnostics(rid, study, export_base, rec)
        mc = compute_microcap_window_diagnostics(rid, study, export_base, None)
        mc_peak = compute_window_ret_mdd_from_curve(
            exp_data["equity_curve"], start=MICROCAP_PEAK_START, end=MICROCAP_PEAK_END
        )
        t = rec["telemetry"]
        mean_if = t.get("mean_if_pct")
        mean_ic = t.get("mean_ic_pct")
        tot_short = (
            round(float(mean_if) + float(mean_ic), 2)
            if (mean_if is not None and mean_ic is not None)
            else None
        )
        row = summarize_row(rec, meta=meta, mc_diag=mc, sq_diag=sq)
        row["part"] = meta["part"]
        row["top_k"] = int(meta["top_k"])
        row["hold_buffer_k"] = int(meta["hold_buffer_k"])
        row["mean_if_pct"] = mean_if
        row["mean_ic_pct"] = mean_ic
        row["total_short_notional_pct"] = tot_short
        row["if_notional_share_pct"] = compute_if_notional_share_pct(mean_if, mean_ic)
        row["mean_net_exp_pct"] = t.get("mean_net_exp_pct")
        row["mean_b_if"] = t.get("mean_b_if")
        row["mean_b_ic"] = t.get("mean_b_ic")
        row["if_days_pct"] = t.get("if_days_pct")
        row["ann_drag_per_100pct_short"] = compute_iso_notional_drag_pct(
            row.get("ann_drag_pct"), tot_short
        )
        row["microcap_240102_240208"] = mc_peak
        row["microcap_2401_02"] = {
            "ret_pct": round(rec["stress"]["2024.01-02"]["ret"] * 100.0, 2),
            "mdd_pct": round(rec["stress"]["2024.01-02"]["mdd"] * 100.0, 2),
        }
        row["jaccard_vs_bt2332"] = (
            1.0
            if rid == 2332
            else round(float(compute_holdings_jaccard(pos, pos_2332)["mean_jaccard"]), 4)
        )
        row["jaccard_vs_bt2365"] = (
            1.0
            if rid == 2365
            else round(float(compute_holdings_jaccard(pos, pos_2365)["mean_jaccard"]), 4)
        )
        row["jaccard_vs_bt2380"] = (
            1.0
            if rid == 2380
            else round(float(compute_holdings_jaccard(pos, pos_2380)["mean_jaccard"]), 4)
        )
        row["blueprint_63"] = evaluate_blueprint_63(row)
        row["breakthrough"] = evaluate_h31a_breakthrough_triggers(row)
        rows.append(row)

    by_bt = {int(r["bt"]): r for r in rows}
    for row in rows:
        base_bt = int(spec_by_key[row["key"]].get("base_bt", row["bt"]))
        b = by_bt[base_bt]
        row["delta_vs_base"] = {
            "base_bt": base_bt,
            "cagr_pct": round(row["cagr_pct"] - b["cagr_pct"], 2),
            "mdd_pct": round(row["mdd_pct"] - b["mdd_pct"], 2),
            "sharpe": round(row["sharpe"] - b["sharpe"], 3),
            "calmar": round(row["calmar"] - b["calmar"], 3),
            "y2022_pct": round(row["yearly_pct"][2022] - b["yearly_pct"][2022], 2),
            "drag_bps": round((row["ann_drag_pct"] - b["ann_drag_pct"]) * 100.0, 1),
        }

    pit_df, pit_source = load_or_build_pit_constituents(pit_csv)
    three_bucket_results: dict[str, dict[str, Any]] = {}
    for target_key in target_keys:
        bt_id = int(spec_by_key[target_key]["bt"])
        three_bucket_results[target_key] = compute_three_bucket_attribution_ext(
            bt_id, study, export_base, records[bt_id], pit_df, pit_source
        )

    h_csi800_2 = evaluate_h_csi800_2_verdict(three_bucket_results, spec_by_key)

    redteam_results: dict[str, Any] = {}
    for rt_key, grid in sorted(rt_grids.items()):
        if not all(c in grid for c in CELL_ORDER):
            continue
        spec = spec_by_key[rt_key]
        base_bt = int(grid["100m_r1"])
        pr254_ids = [
            int(grid["100m_r1"]),
            int(grid["200m_r1"]),
            int(grid["200m_r3a"]),
            int(grid["worst_200m_25bps_3t_r3a"]),
        ]
        tier = {
            "tier_id": f"h31a_{rt_key}_bt{base_bt}",
            "label": (
                f"H31a {rt_key} ({spec['mode']} U_sat={spec['u_sat']} "
                f"h={spec['h']} k={spec['top_k']}/{spec['hold_buffer_k']})"
            ),
            "track": "track1",
            "base_bt": base_bt,
            "hedge_ratio_pct": int(spec["h"]),
            "split": "85/15",
            "grid": {c: int(grid[c]) for c in CELL_ORDER},
            "pr254_bt_ids": pr254_ids,
        }
        audit_res = run_audit(
            study=study,
            tiers=[tier],
            export_base=export_base,
            idx_csv=None,
            liq_csv=None,
            check_pr254=True,
        )
        rt_info = audit_res["tiers"][0]["redteam"]
        rt_cells = summarize_grid_cells(tier["grid"], records, study, export_base)
        for cr in rt_cells:
            cr["blueprint_63"] = evaluate_blueprint_63(cr)
        pr_rows = summarize_pr254_rows(audit_res["pr254_audits"])
        redteam_results[rt_key] = {
            "base_bt": base_bt,
            "passed_gates": rt_info["passed_gates"],
            "gates": rt_info["gates"],
            "cell_order": list(CELL_ORDER),
            "cells": rt_cells,
            "pr254": pr_rows,
        }

    raw_reconcile = (
        json.loads(reconcile_json.read_text(encoding="utf-8"))
        if (reconcile_json is not None and reconcile_json.is_file())
        else None
    )

    non_base = [r for r in rows if not r.get("is_baseline")]
    triggered = [r for r in non_base if r["breakthrough"]["triggered"]]
    cm_hits = [r for r in non_base if r["breakthrough"]["beats_cm"]]
    mv_hits = [r for r in non_base if r["breakthrough"]["beats_mv"]]
    best_cm_hit = max(cm_hits, key=_rank_key_row) if cm_hits else None
    best_mv_hit = (
        max(mv_hits, key=lambda r: (r["sharpe"], r["calmar"], r["cagr_pct"]))
        if mv_hits
        else None
    )
    nearest_cm = max(
        [r for r in non_base if r["mode"] == "CONSTITUENT_MATCHED"],
        key=_rank_key_row,
    )
    nearest_mv = max(
        [r for r in non_base if r["mode"] == "SHRUNK_MINVAR"],
        key=lambda r: (r["sharpe"], r["calmar"], r["cagr_pct"]),
    )

    compact_study_guard = {
        "study_id": study_guard["study_id"],
        "name": study_guard["name"],
        "fee_bps": study_guard["fee_bps"],
        "current_segment_seq": study_guard["current_segment_seq"],
        "seg2_status": study_guard["seg2_status"],
        "seg2_unlocked_at": study_guard["seg2_unlocked_at"],
        "backtest_window": f"{IN_SAMPLE_START_DATE}..{IN_SAMPLE_MAX_DATE}",
    }

    def _brief(r: dict[str, Any] | None) -> dict[str, Any] | None:
        if r is None:
            return None
        return {
            "key": r["key"],
            "bt": int(r["bt"]),
            "cagr_pct": r["cagr_pct"],
            "mdd_pct": r["mdd_pct"],
            "sharpe": r["sharpe"],
            "calmar": r["calmar"],
            "if_share_of_short_pct": r["if_share_of_short_pct"],
            "pos_years": r["pos_years"],
        }

    bug_matrix = list(COMBINE_BUG_REPRO_RUNS)
    if lgbm_probe is not None:
        bug_matrix.append(
            {
                "combine_id": lgbm_probe.get("combine_id"),
                "factor_set_id": lgbm_probe.get("factor_set_id"),
                "model_type": lgbm_probe.get("model_type"),
                "target_name": lgbm_probe.get("target_name"),
                "sample_filter_cap_yi": lgbm_probe.get("sample_filter_cap_yi"),
                "rank_within_filtered": lgbm_probe.get("rank_within_filtered"),
                "predict_scope": lgbm_probe.get("predict_scope"),
                "post_neutralize_s": lgbm_probe.get("post_neutralize_s"),
                "status": lgbm_probe.get("status"),
                "result_factor_id": lgbm_probe.get("result_factor_id"),
                "stage": lgbm_probe.get("stage"),
                "finalize_req_bytes": lgbm_probe.get("finalize_req_bytes"),
                "error_message": lgbm_probe.get("error_message"),
                "note": "最小隔离探针 4：lgbm + sample_filter (无 rank_within_filtered)",
            }
        )

    payload: dict[str, Any] = {
        "hypothesis": "H31a",
        "study_guard": compact_study_guard,
        "factors": factor_rows,
        "combine_bug_repro": bug_matrix,
        "lgbm_probe": lgbm_probe,
        "runs": rows,
        "three_bucket_attribution": three_bucket_results,
        "h_csi800_2_verdict": h_csi800_2,
        "breakthrough_summary": {
            "thresholds": BREAKTHROUGH_THRESHOLDS,
            "triggered_count": len(triggered),
            "triggered_keys": [r["key"] for r in triggered],
            "cm_hit_keys": [r["key"] for r in cm_hits],
            "mv_hit_keys": [r["key"] for r in mv_hits],
            "best_cm_hit": _brief(best_cm_hit),
            "best_mv_hit": _brief(best_mv_hit),
            "nearest_cm": _brief(nearest_cm),
            "nearest_mv": _brief(nearest_mv),
        },
        "redteam_audits": redteam_results,
        "eod_reconcile": compact_reconcile_summary(raw_reconcile),
    }

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {out_json}", flush=True)
    print(json.dumps(payload["breakthrough_summary"], indent=2, ensure_ascii=False), flush=True)
    print(f"H-CSI800-2 overall_status={h_csi800_2['overall_status']}", flush=True)
    return payload


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Study 24 H31a CSI800 fast-leg & Option 2 runner.")
    parser.add_argument("--study", type=int, default=DEFAULT_STUDY)
    parser.add_argument("--max-workers", type=int, default=DEFAULT_MAX_WORKERS)
    parser.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    parser.add_argument("--registry", type=Path, default=default_registry_path())
    parser.add_argument("--pit-csv", type=Path, default=None)
    parser.add_argument("--reconcile-json", type=Path, default=None)
    parser.add_argument("--out-json", type=Path, default=None)
    parser.add_argument("--submit-part-a", action="store_true")
    parser.add_argument("--submit-lgbm-probe", action="store_true")
    parser.add_argument("--submit-part-b", action="store_true")
    parser.add_argument("--submit-redteam", action="store_true")
    parser.add_argument("--rt-key", action="append", default=[])
    parser.add_argument("--analyze", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    validate_study_guard_payload(fetch_study_json(args.study), args.study)

    if args.submit_part_a:
        submit_bt_jobs_parallel(
            build_part_a_jobs(args.study),
            section="part_a",
            registry_path=args.registry,
            max_workers=args.max_workers,
        )

    if args.submit_lgbm_probe and args.submit_part_b:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f_p = pool.submit(run_lgbm_diag_probe_once, args.study, args.registry)
            f_b = pool.submit(
                submit_bt_jobs_parallel,
                build_part_b_option2_jobs(args.study),
                section="part_b",
                registry_path=args.registry,
                max_workers=args.max_workers,
            )
            f_b.result()
            f_p.result()
    else:
        if args.submit_lgbm_probe:
            run_lgbm_diag_probe_once(args.study, args.registry)
        if args.submit_part_b:
            submit_bt_jobs_parallel(
                build_part_b_option2_jobs(args.study),
                section="part_b",
                registry_path=args.registry,
                max_workers=args.max_workers,
            )

    if args.submit_redteam:
        if not args.rt_key:
            raise ValueError("--submit-redteam requires at least one --rt-key <KEY>")
        part_a_ids, part_b_ids, _, lgbm_probe = _resolve_state_maps(args.registry)
        all_specs: dict[str, dict[str, Any]] = {
            s["key"]: dict(s) for s in [*PART_A_SPECS, *PART_B_OPTION2_SPECS]
        }
        if lgbm_probe and lgbm_probe.get("result_factor_id") is not None:
            bs = make_lgbm_bonus_spec(int(lgbm_probe["result_factor_id"]))
            all_specs[bs["key"]] = bs
        for rt_key in args.rt_key:
            if rt_key not in all_specs:
                raise RuntimeError(f"Unknown --rt-key {rt_key}")
            base_bt = part_a_ids.get(rt_key) or part_b_ids.get(rt_key)
            if base_bt is None:
                raise RuntimeError(f"Missing base BT ID for --rt-key {rt_key}")
            jobs, fixed_map = build_redteam_jobs(args.study, rt_key, all_specs[rt_key], base_bt)
            print(f"[redteam] key={rt_key}, center 100m_r1=BT#{fixed_map['100m_r1']}", flush=True)
            submit_bt_jobs_parallel(
                jobs,
                section="redteam",
                registry_path=args.registry,
                max_workers=args.max_workers,
            )

    if args.analyze or not (
        args.submit_part_a or args.submit_lgbm_probe or args.submit_part_b or args.submit_redteam
    ):
        out_path = args.out_json or (default_cache_root() / "h31a_csi800_fastleg_results.json")
        run_analysis(
            study=args.study,
            export_base=args.export_base,
            registry_path=args.registry,
            pit_csv=args.pit_csv,
            reconcile_json=args.reconcile_json,
            out_json=out_path,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
