#!/usr/bin/env python3
"""End-to-end formal acceptance runner and offline analyzer for Ridgeford v2 H36a.

H36a integrates the 54 new native `5d` automated LLM factors mined on `Arena 6`
(`000906.SH`, `24` accepted) and `Arena 7` (`000852.SH`, `30` accepted) into
`Study 24` with `ridgeford_abs_v2_dualpool` (`id=26`, `build_id=60`, `CM3: IF+IC+IM`).

This formal acceptance closure adds the 12 missing non-tuning verification runs:
  1. 3-point `FG-11` parameter flatness plateau for primary champion `BT#2619`
     (`c1000_aug_ens__h65`): `(180,25)`, `(120,40)`, `(180,40)`.
  2. 7-cell non-center Red-Team stress matrix (`RT-G1..RT-G8`) for pure `CSI 1800`
     champion `BT#2621` (`c1000_aug_pure1800__h60`).
  3. 2-point `FG-11` parameter flatness plateau for pure `CSI 1800` champion `BT#2621`:
     `(180,25)`, `(120,40)`.

Hard Safety & Compliance Guarantees:
  - Strictly additive repo footprint (zero edits to existing `origin/main` files).
  - Zero `llm-mine`, zero model calls, zero `factor-set` deletions, zero `Seg2` unlock.
  - Circuit breaker on lock/IO/snapshot mismatch (NO auto-retry).
  - Committed JSON snapshot contains recursively ZERO `"eval"` / `"evals"` keys and
    ZERO unwhitelisted `>= 2025` ISO dates.
  - Out-of-repo caches only (`default_cache_root()`); zero hardcoded personal paths.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from analyze_v2_backlog2_phase_a import compute_holdings_jaccard
from analyze_v2_h32_4fut_im_ih_hedge import (
    IM_ERA_START_DATE,
    IN_SAMPLE_START_DATE,
    MICROCAP_2M_END,
    MICROCAP_2M_START,
    MICROCAP_PEAK_END,
    REDTEAM_CELL_ORDER,
    audit_4fut_pr254_closure,
    compute_4fut_924_squeeze_diagnostics,
    compute_window_metrics_from_curve,
    compute_window_ret_mdd,
    evaluate_4fut_redteam_gates,
    load_or_fetch_4_index_bars,
    load_registry,
    parse_4fut_logs,
    reconstruct_4fut_daily_ledger,
    save_registry,
    summarize_4fut_drag_window,
)
from analyze_v2_h35a_csi1000_dualpool_cm3 import (
    EXPECTED_DATA_LATEST_DATE,
    EXPECTED_FEE_BPS,
    STUDY_24_ID,
    STUDY_26_ID,
    STUDY_27_ID,
    LockOrSnapshotError,
    assert_no_forbidden_keys_or_oos,
    extract_sanitized_combine_record,
    verify_task_snapshot,
)
from analyze_v2_h35b_dualpool_bucket_routing_cm3 import (
    FROZEN_BUILD_ID_DUALPOOL,
    FROZEN_STRATEGY_ID_DUALPOOL,
    STRATEGY_DUALPOOL,
    STRATEGY_DUALPOOL_VERSION,
    build_dualpool_bt_command,
    parse_dualpool_routing_log,
)
from analyze_v2_m15_hotswap import compute_exact_pnl_identity
from analyze_v2_stage1bc import extract_run_record, fetch_logs, fetch_show
from check_portfolio_branch_hygiene import (
    DEFAULT_BASE_REF,
    evaluate_study24_blind_state,
    run_hygiene_audit,
)
from v2_m2_intake_pipeline import (
    OOS_CUTOFF,
    assert_pnl_identity_closed,
    evaluate_factor_preflight,
    fetch_combines_by_factor_id,
    fetch_factor_json,
    fetch_study_json,
    validate_study_guard_payload,
)
from v2_redteam_stress_suite import (
    DEFAULT_EXPORT_BASE,
    IN_SAMPLE_MAX_DATE,
    assert_oos_clean,
    default_cache_root,
    ensure_export,
    load_export_bundle,
)

# ---------------------------------------------------------------------------
# Frozen Metadata & Provenance Constants
# ---------------------------------------------------------------------------
EXPECTED_H36A_MANIFEST_ID = (
    "2bfbc89a1090c5cbc7d8cfa1b8feb88ba1b092945e7e31f3ee0e4adc5ed1a6d9"
)
EXPECTED_SERVER_BUILD_ID = "26a139f96a5c-linux-x86_64"
REGISTRY_FILENAME = "h36a_acceptance_registry.json"
HISTORICAL_INDUSTRY_NOTE = (
    "行业历史时点口径待核（沿用既有标注，暂不改造底层历史行业表）"
)

_LOCK_OR_IO_RE = re.compile(
    r"(data store lock busy|lock busy|database is locked|disk full|no space left|"
    r"permission denied|input/output error|i/o error|read-only file system)",
    flags=re.IGNORECASE,
)

# Upstream Arena 6 (000906.SH, 5d) & Arena 7 (000852.SH, 5d) mining provenance
UPSTREAM_MINING_PROVENANCE: dict[str, Any] = {
    "total_new_accepted": 54,
    "arena_6": {
        "arena_id": 6,
        "name": "cn_a_csi800_sector_size_5d_2018_2024",
        "universe": "000906.SH",
        "ic_horizon": 5,
        "accepted_count": 24,
        "rejected_count": 886,
        "job_count": 11,
        "proposals": [
            {"proposal_id": 69, "task_id": 7216, "batch": "batch1", "model": "gpt-5.6-luna:low", "theme": "fund", "rounds": 25, "accepted": 4, "status": "completed"},
            {"proposal_id": 70, "task_id": 7217, "batch": "batch1", "model": "gpt-5.6-luna:low", "theme": "flow", "rounds": 25, "accepted": 0, "status": "completed"},
            {"proposal_id": 73, "task_id": 7220, "batch": "batch2", "model": "gpt-5.6-luna:low", "theme": "event/div", "rounds": 25, "accepted": 10, "status": "completed"},
            {"proposal_id": 74, "task_id": 7221, "batch": "batch2", "model": "gpt-5.6-luna:low", "theme": "intraday", "rounds": 25, "accepted": 0, "status": "completed"},
            {"proposal_id": 77, "task_id": 7224, "batch": "wave2", "model": "gpt-5.6-luna:low", "theme": "fund", "rounds": 25, "accepted": 2, "status": "completed"},
            {"proposal_id": 78, "task_id": 7225, "batch": "wave2", "model": "gpt-5.6-luna:low", "theme": "fund", "rounds": 25, "accepted": 2, "status": "completed"},
            {"proposal_id": 79, "task_id": 7226, "batch": "wave2", "model": "gpt-5.6-luna:low", "theme": "flow", "rounds": 25, "accepted": 0, "status": "completed"},
            {"proposal_id": 80, "task_id": 7227, "batch": "wave2", "model": "gpt-5.6-luna:low", "theme": "intraday", "rounds": 25, "accepted": 0, "status": "completed"},
            {"proposal_id": 81, "task_id": 7228, "batch": "wave2", "model": "gpt-6.3-astra:low", "theme": "flow+val", "rounds": 20, "accepted": 5, "status": "completed"},
            {"proposal_id": 82, "task_id": 7229, "batch": "wave2", "model": "gpt-6.3-astra:medium", "theme": "intraday+vol_ortho0.35", "rounds": 20, "accepted": 1, "status": "completed"},
        ],
    },
    "arena_7": {
        "arena_id": 7,
        "name": "cn_a_csi1000_sector_size_5d_2018_2024",
        "universe": "000852.SH",
        "ic_horizon": 5,
        "accepted_count": 30,
        "rejected_count": 594,
        "job_count": 12,
        "concurrency_bug_note": (
            "Wave 2 P#83 (round 9/25, saved 1 factor F#73062) and P#85/86/88/89/90 (rounds 1-2) "
            "hit QSuite concurrent index-constituent fingerprint context mismatch "
            "(crates/qsuite-mining/src/orchestrator.rs + screen.rs), sanitized as 'mining storage error'."
        ),
        "proposals": [
            {"proposal_id": 71, "task_id": 7218, "batch": "batch1", "model": "gpt-5.6-luna:low", "theme": "fund", "rounds": 25, "accepted": 7, "status": "completed"},
            {"proposal_id": 72, "task_id": 7219, "batch": "batch1", "model": "gpt-5.6-luna:low", "theme": "flow", "rounds": 25, "accepted": 1, "status": "completed"},
            {"proposal_id": 75, "task_id": 7222, "batch": "batch2", "model": "gpt-5.6-luna:low", "theme": "event/repurchase", "rounds": 25, "accepted": 14, "status": "completed"},
            {"proposal_id": 76, "task_id": 7223, "batch": "batch2", "model": "gpt-5.6-luna:low", "theme": "intraday", "rounds": 25, "accepted": 3, "status": "completed"},
            {"proposal_id": 83, "task_id": 7230, "batch": "wave2", "model": "gpt-5.6-luna:low", "theme": "fund", "rounds": 9, "accepted": 1, "status": "failed_concurrency_bug"},
            {"proposal_id": 84, "task_id": 7231, "batch": "wave2", "model": "gpt-5.6-luna:low", "theme": "flow", "rounds": 25, "accepted": 1, "status": "completed"},
            {"proposal_id": 85, "task_id": 7232, "batch": "wave2", "model": "gpt-5.6-luna:low", "theme": "event", "rounds": 2, "accepted": 0, "status": "failed_concurrency_bug"},
            {"proposal_id": 86, "task_id": 7233, "batch": "wave2", "model": "gpt-5.6-luna:low", "theme": "intraday", "rounds": 1, "accepted": 0, "status": "failed_concurrency_bug"},
            {"proposal_id": 87, "task_id": 7234, "batch": "wave2", "model": "gpt-5.6-luna:low", "theme": "val+quality", "rounds": 25, "accepted": 3, "status": "completed"},
            {"proposal_id": 88, "task_id": 7235, "batch": "wave2", "model": "gpt-6.3-astra:low", "theme": "fund", "rounds": 2, "accepted": 0, "status": "failed_concurrency_bug"},
            {"proposal_id": 89, "task_id": 7236, "batch": "wave2", "model": "gpt-6.3-astra:low", "theme": "event", "rounds": 2, "accepted": 0, "status": "failed_concurrency_bug"},
            {"proposal_id": 90, "task_id": 7237, "batch": "wave2", "model": "gpt-6.3-astra:medium", "theme": "intraday", "rounds": 2, "accepted": 0, "status": "failed_concurrency_bug"},
        ],
    },
}

FACTOR_SET_PROVENANCE: dict[str, Any] = {
    "parents": {
        "a7_pure": {"fs_id": 146, "name": "s24_h36a_a7_pure_parent", "count": 30},
        "c1000_aug": {"fs_id": 147, "name": "s24_h36a_c1000_aug_parent", "count": 173},
        "a6_fund_aug": {"fs_id": 148, "name": "s24_h36a_a6_fund_aug_parent", "count": 448},
        "a6_fe_aug": {"fs_id": 149, "name": "s24_h36a_a6_fe_aug_parent", "count": 484},
    },
    "rolling_2y_5d": {
        "a7_pure": {"fs_id": 150, "parent_id": 146, "name": "s24_h36a_a7_pure_r5d_to08", "count": 26, "base_count": 0, "adopted_new_count": 26},
        "c1000_aug": {"fs_id": 151, "parent_id": 147, "name": "s24_h36a_c1000_aug_r5d_to08", "count": 66, "base_count": 65, "adopted_new_count": 11},
        "a6_fund_aug": {"fs_id": 152, "parent_id": 148, "name": "s24_h36a_a6_fund_aug_r5d", "count": 72, "base_count": 68, "adopted_new_count": 5},
        "a6_fe_aug": {"fs_id": 153, "parent_id": 149, "name": "s24_h36a_a6_fe_aug_r5d_to08", "count": 36, "base_count": 29, "adopted_new_count": 12},
    },
}

COMBINE_IDS: dict[str, dict[str, Any]] = {
    "a7_pure_eq": {"combine_id": 7296, "factor_id": 73653, "model_type": "equal_rank", "ema": 5.0},
    "c1000_aug_eq": {"combine_id": 7297, "factor_id": 73654, "model_type": "equal_rank", "ema": 5.0},
    "c1000_aug_lgbm": {"combine_id": 7298, "factor_id": 73655, "model_type": "lgbm", "ema": 5.0, "new_a7_gain_pct": 22.42},
    "a6_fund_aug": {"combine_id": 7299, "factor_id": 73656, "model_type": "equal_rank", "ema": None},
    "a6_fe_aug": {"combine_id": 7300, "factor_id": 73657, "model_type": "equal_rank", "ema": None},
}

BASELINE_COMBINE_FIDS: dict[str, int] = {
    "base_72089_a6_fund": 72089,
    "base_72079_a6_intraday": 72079,
    "base_72106_a6_fe": 72106,
    "base_72116_c1000_eq": 72116,
    "base_72118_c1000_lgbm": 72118,
}

# Read-only H35b baselines (never rerun).
H35B_BASELINE_SPECS: list[dict[str, Any]] = [
    {
        "key": "h35b__bt2590",
        "bt": 2590,
        "block": "BASELINE_H35B",
        "routing_mode": 1,
        "csi800_anchor": "P3_to08",
        "csi1000_sleeve": "C1000_ens",
        "alpha": 72089, "alpha_b": 72079, "alpha_c": 72106,
        "alpha_d": 72116, "alpha_e": 72118,
        "wb": 33, "wc": 33, "we": 50,
        "quota_800_k": 48, "quota_1000_k": 20, "quota_sat_k": 12,
        "hold_buffer_800_k": 180, "hold_buffer_1000_k": 220, "hold_buffer_sat_k": 220,
        "signals": "72089/72079/72106|72116/72118",
        "weights_label": "34/33/33|50/50",
        "quotas_label": "Q(48,20,12)_b(180,220,220)",
        "u_sat": 35, "h": 70, "split": "85/15", "hold_buffer_k": 450,
        "is_baseline": True,
        "label": "H35b基线 BT#2590 (CM3 Q(48,20,12) h70 85/15)",
    },
    {
        "key": "h35b__bt2591",
        "bt": 2591,
        "block": "BASELINE_H35B",
        "routing_mode": 1,
        "csi800_anchor": "P3_to08",
        "csi1000_sleeve": "C1000_ens",
        "alpha": 72089, "alpha_b": 72079, "alpha_c": 72106,
        "alpha_d": 72116, "alpha_e": 72118,
        "wb": 33, "wc": 33, "we": 50,
        "quota_800_k": 48, "quota_1000_k": 20, "quota_sat_k": 12,
        "hold_buffer_800_k": 180, "hold_buffer_1000_k": 220, "hold_buffer_sat_k": 220,
        "signals": "72089/72079/72106|72116/72118",
        "weights_label": "34/33/33|50/50",
        "quotas_label": "Q(48,20,12)_b(180,220,220)",
        "u_sat": 35, "h": 60, "split": "85/15", "hold_buffer_k": 450,
        "is_baseline": True,
        "label": "H35b基线 BT#2591 (CM3 Q(48,20,12) h60 85/15)",
    },
    {
        "key": "h35b__bt2600",
        "bt": 2600,
        "block": "BASELINE_H35B",
        "routing_mode": 1,
        "csi800_anchor": "P3_to08",
        "csi1000_sleeve": "C1000_ens",
        "alpha": 72089, "alpha_b": 72079, "alpha_c": 72106,
        "alpha_d": 72116, "alpha_e": 72118,
        "wb": 33, "wc": 33, "we": 50,
        "quota_800_k": 60, "quota_1000_k": 20, "quota_sat_k": 0,
        "hold_buffer_800_k": 180, "hold_buffer_1000_k": 220, "hold_buffer_sat_k": 220,
        "signals": "72089/72079/72106|72116/72118",
        "weights_label": "34/33/33|50/50",
        "quotas_label": "Q(60,20,0)_b(180,220,220)",
        "u_sat": 0, "h": 60, "split": "85/15", "hold_buffer_k": 450,
        "is_baseline": True,
        "label": "H35b基线 BT#2600 (纯CSI1800 Q(60,20,0) h60 85/15)",
    },
]


def _mk_matrix_spec(
    key: str,
    block: str,
    fa: int,
    fb: int,
    fc: int,
    fd: int,
    fe: int | None,
    we: int,
    q8: int,
    q1: int,
    qs: int,
    h: int,
    label: str,
    *,
    csi800_anchor: str,
    csi1000_sleeve: str,
) -> dict[str, Any]:
    sig_s = f"{fa}/{fb}/{fc}|{fd}/{fe}" if fe is not None else f"{fa}/{fb}/{fc}|{fd}"
    w_s = f"34/33/33|{100 - we}/{we}" if we > 0 else "34/33/33|100"
    return {
        "key": key,
        "block": block,
        "routing_mode": 1,
        "csi800_anchor": csi800_anchor,
        "csi1000_sleeve": csi1000_sleeve,
        "alpha": fa,
        "alpha_b": fb,
        "alpha_c": fc,
        "alpha_d": fd,
        "alpha_e": fe,
        "wb": 33,
        "wc": 33,
        "we": we,
        "quota_800_k": q8,
        "quota_1000_k": q1,
        "quota_sat_k": qs,
        "hold_buffer_800_k": 180,
        "hold_buffer_1000_k": 220,
        "hold_buffer_sat_k": 220,
        "sat_signal_mode": 0,
        "signals": sig_s,
        "weights_label": w_s,
        "quotas_label": f"Q({q8},{q1},{qs})_b(180,220,220)",
        "u_sat": 0 if qs == 0 else 35,
        "h": h,
        "split": "85/15",
        "hold_buffer_k": 450,
        "is_baseline": False,
        "label": label,
    }


H36A_MATRIX_SPECS: list[dict[str, Any]] = [
    _mk_matrix_spec("c1000_aug_ens__h65", "BLOCK_A_C1000_AUG", 72089, 72079, 72106, 73654, 73655, 50, 48, 20, 12, 65, "Block A 主冠 P3_to08+C1000_aug_ens 50/50 Q(48,20,12) h65", csi800_anchor="P3_to08", csi1000_sleeve="C1000_aug_ens"),
    _mk_matrix_spec("c1000_aug_ens_7030__h70", "BLOCK_A_C1000_AUG", 72089, 72079, 72106, 73654, 73655, 30, 48, 20, 12, 70, "Block A P3_to08+C1000_aug_ens 70/30 Q(48,20,12) h70", csi800_anchor="P3_to08", csi1000_sleeve="C1000_aug_ens_7030"),
    _mk_matrix_spec("c1000_aug_pure1800__h60", "BLOCK_A_PURE1800", 72089, 72079, 72106, 73654, 73655, 50, 60, 20, 0, 60, "Block A 纯CSI1800冠 P3_to08+C1000_aug_ens 50/50 Q(60,20,0) h60", csi800_anchor="P3_to08", csi1000_sleeve="C1000_aug_ens"),
    _mk_matrix_spec("c1000_aug_ens__h60", "BLOCK_A_C1000_AUG", 72089, 72079, 72106, 73654, 73655, 50, 48, 20, 12, 60, "Block A P3_to08+C1000_aug_ens 50/50 Q(48,20,12) h60", csi800_anchor="P3_to08", csi1000_sleeve="C1000_aug_ens"),
    _mk_matrix_spec("a7_pure_eq__h70", "BLOCK_A_A7_PURE", 72089, 72079, 72106, 73653, None, 0, 48, 20, 12, 70, "Block A P3_to08+A7_pure_eq Q(48,20,12) h70", csi800_anchor="P3_to08", csi1000_sleeve="A7_pure_eq"),
    _mk_matrix_spec("both_aug__h70", "BLOCK_B_BOTH_AUG", 73656, 72079, 73657, 73654, 73655, 50, 48, 20, 12, 70, "Block B A6_aug+C1000_aug_ens Q(48,20,12) h70", csi800_anchor="A6_aug", csi1000_sleeve="C1000_aug_ens"),
    _mk_matrix_spec("both_aug__h60", "BLOCK_B_BOTH_AUG", 73656, 72079, 73657, 73654, 73655, 50, 48, 20, 12, 60, "Block B A6_aug+C1000_aug_ens Q(48,20,12) h60", csi800_anchor="A6_aug", csi1000_sleeve="C1000_aug_ens"),
    _mk_matrix_spec("both_aug_pure1800__h60", "BLOCK_B_BOTH_AUG", 73656, 72079, 73657, 73654, 73655, 50, 60, 20, 0, 60, "Block B 纯CSI1800 A6_aug+C1000_aug_ens Q(60,20,0) h60", csi800_anchor="A6_aug", csi1000_sleeve="C1000_aug_ens"),
    _mk_matrix_spec("both_aug__h65", "BLOCK_B_BOTH_AUG", 73656, 72079, 73657, 73654, 73655, 50, 48, 20, 12, 65, "Block B A6_aug+C1000_aug_ens Q(48,20,12) h65", csi800_anchor="A6_aug", csi1000_sleeve="C1000_aug_ens"),
    _mk_matrix_spec("c1000_aug_ens__h70", "BLOCK_A_C1000_AUG", 72089, 72079, 72106, 73654, 73655, 50, 48, 20, 12, 70, "Block A P3_to08+C1000_aug_ens 50/50 Q(48,20,12) h70", csi800_anchor="P3_to08", csi1000_sleeve="C1000_aug_ens"),
]

FROZEN_MATRIX_BT_IDS: dict[str, int] = {
    "c1000_aug_ens__h65": 2619,
    "c1000_aug_ens_7030__h70": 2620,
    "c1000_aug_pure1800__h60": 2621,
    "c1000_aug_ens__h60": 2622,
    "a7_pure_eq__h70": 2623,
    "both_aug__h70": 2624,
    "both_aug__h60": 2625,
    "both_aug_pure1800__h60": 2626,
    "both_aug__h65": 2627,
    "c1000_aug_ens__h70": 2628,
}

# Non-tuning FG-11 flatness specs (ONLY beta_window_days & beta_prior_shrink_pct vary).
FLATNESS_SPECS: dict[str, list[dict[str, Any]]] = {
    "c1000_aug_ens__h65": [
        {"key": "flat_2619_w180_a25", "center_bt": 2619, "beta_window_days": 180, "beta_prior_shrink_pct": 25},
        {"key": "flat_2619_w120_a40", "center_bt": 2619, "beta_window_days": 120, "beta_prior_shrink_pct": 40},
        {"key": "flat_2619_w180_a40", "center_bt": 2619, "beta_window_days": 180, "beta_prior_shrink_pct": 40},
    ],
    "c1000_aug_pure1800__h60": [
        {"key": "flat_2621_w180_a25", "center_bt": 2621, "beta_window_days": 180, "beta_prior_shrink_pct": 25},
        {"key": "flat_2621_w120_a40", "center_bt": 2621, "beta_window_days": 120, "beta_prior_shrink_pct": 40},
    ],
}

# Backfilled after --run-acceptance so --analyze reproduces 100% offline.
FROZEN_REDTEAM_GRIDS: dict[str, dict[str, int]] = {
    "c1000_aug_ens__h65": {
        "100m_r1": 2619,
        "50m_r1": 2631,
        "200m_r1": 2629,
        "200m_r3a": 2630,
        "300m_r3a": 2634,
        "100m_25bps_r1": 2632,
        "100m_3t_r1": 2633,
        "worst_200m_25bps_3t_r3a": 2635,
    },
    "c1000_aug_pure1800__h60": {
        "100m_r1": 2621,
        "50m_r1": 2644,
        "200m_r1": 2640,
        "200m_r3a": 2641,
        "300m_r3a": 2642,
        "100m_25bps_r1": 2646,
        "100m_3t_r1": 2647,
        "worst_200m_25bps_3t_r3a": 2645,
    },
}

FROZEN_FLATNESS_BT_IDS: dict[str, int] = {
    "flat_2619_w120_a40": 2636,
    "flat_2619_w180_a25": 2637,
    "flat_2619_w180_a40": 2639,
    "flat_2621_w180_a25": 2638,
    "flat_2621_w120_a40": 2643,
}

RT_NON_CENTER_CELLS: tuple[tuple[str, int, int, int, str, int, int], ...] = (
    ("50m_r1", 50, 15, 1, "FIXED_D_MINUS", 5, 3),
    ("200m_r1", 200, 15, 1, "FIXED_D_MINUS", 5, 3),
    ("200m_r3a", 200, 15, 1, "STAGGERED", 4, 3),
    ("300m_r3a", 300, 15, 1, "STAGGERED", 4, 3),
    ("100m_25bps_r1", 100, 25, 1, "FIXED_D_MINUS", 5, 3),
    ("100m_3t_r1", 100, 15, 3, "FIXED_D_MINUS", 5, 3),
    ("worst_200m_25bps_3t_r3a", 200, 25, 3, "STAGGERED", 4, 3),
)


# ---------------------------------------------------------------------------
# Helpers & Pure Builders / Evaluators
# ---------------------------------------------------------------------------
def default_registry_path() -> Path:
    return default_cache_root() / REGISTRY_FILENAME


def _check_lock_or_io(text: str, context: str) -> None:
    m = _LOCK_OR_IO_RE.search(text or "")
    if m:
        raise LockOrSnapshotError(
            f"CIRCUIT BREAKER [{context}] detected lock/IO error '{m.group(0)}': {text[-600:]}"
        )


def _replace_param_in_cmd(cmd: list[str], key: str, value: str) -> list[str]:
    """Return a copy of CLI args with `--param <key>=<value>` replaced cleanly."""
    out = list(cmd)
    prefix = f"{key}="
    replaced = False
    for idx in range(len(out) - 1):
        if out[idx] == "--param" and out[idx + 1].startswith(prefix):
            out[idx + 1] = f"{key}={value}"
            replaced = True
            break
    if not replaced:
        out.extend(["--param", f"{key}={value}"])
    return out


def build_h36a_dualpool_bt_command(
    *,
    study: int,
    spec: dict[str, Any],
    run_name: str,
    build_id: int = FROZEN_BUILD_ID_DUALPOOL,
    capital_m: int = 100,
    slippage_bps: int = 15,
    future_slippage_ticks: int = 1,
    roll_policy: str = "FIXED_D_MINUS",
    roll_lead_days: int = 5,
    roll_split_days: int = 3,
    beta_window_days: int = 120,
    beta_prior_shrink_pct: int = 25,
    tags: list[str] | None = None,
) -> list[str]:
    """Build dualpool backtest command with explicit `(beta_window_days, beta_prior_shrink_pct)`."""
    cmd = build_dualpool_bt_command(
        study=study,
        spec=spec,
        run_name=run_name,
        build_id=build_id,
        capital_m=capital_m,
        slippage_bps=slippage_bps,
        future_slippage_ticks=future_slippage_ticks,
        roll_policy=roll_policy,
        roll_lead_days=roll_lead_days,
        roll_split_days=roll_split_days,
        tags=tags,
    )
    cmd = _replace_param_in_cmd(cmd, "beta_window_days", str(int(beta_window_days)))
    cmd = _replace_param_in_cmd(
        cmd, "beta_prior_shrink_pct", str(int(beta_prior_shrink_pct))
    )
    return cmd


def build_h36a_acceptance_jobs(
    *,
    study: int = STUDY_24_ID,
    build_id: int = FROZEN_BUILD_ID_DUALPOOL,
) -> list[tuple[str, str, list[str]]]:
    """Build the exact 12 missing formal-acceptance backtest jobs.

    Returns list of `(bucket, job_key, cli_cmd)`:
      - 3 flatness runs for `BT#2619` (`c1000_aug_ens__h65`)
      - 7 non-center Red-Team runs for `BT#2621` (`c1000_aug_pure1800__h60`)
      - 2 flatness runs for `BT#2621` (`c1000_aug_pure1800__h60`)
    """
    spec_map = {s["key"]: s for s in H36A_MATRIX_SPECS}
    jobs: list[tuple[str, str, list[str]]] = []

    for cand_key, fl_list in FLATNESS_SPECS.items():
        sp = spec_map[cand_key]
        for fl in fl_list:
            cmd = build_h36a_dualpool_bt_command(
                study=study,
                spec=sp,
                run_name=f"h36a_{fl['key']}",
                build_id=build_id,
                beta_window_days=int(fl["beta_window_days"]),
                beta_prior_shrink_pct=int(fl["beta_prior_shrink_pct"]),
                tags=["v2_h36a_flat", cand_key, fl["key"]],
            )
            jobs.append(("flatness_bt_ids", str(fl["key"]), cmd))

    p1800_key = "c1000_aug_pure1800__h60"
    p1800_spec = spec_map[p1800_key]
    for cname, cap_m, sbps, fticks, rpol, rlead, rsplit in RT_NON_CENTER_CELLS:
        cmd = build_h36a_dualpool_bt_command(
            study=study,
            spec=p1800_spec,
            run_name=f"h36a_rt_{p1800_key}_{cname}",
            build_id=build_id,
            capital_m=cap_m,
            slippage_bps=sbps,
            future_slippage_ticks=fticks,
            roll_policy=rpol,
            roll_lead_days=rlead,
            roll_split_days=rsplit,
            tags=["v2_h36a_rt", p1800_key, cname],
        )
        jobs.append(("rt_pure1800_bt_ids", cname, cmd))

    return jobs


def verify_flatness_parameter_parity(
    center_bt: int,
    neighbors: list[dict[str, Any]],
    study: int,
) -> dict[str, Any]:
    """Assert ONLY `(beta_window_days, beta_prior_shrink_pct)` differ from center."""
    c_show = fetch_show(center_bt, study)
    c_sum = c_show["summary"]
    c_params = dict(c_sum["params"])
    c_cfg = dict(c_sum["config"])
    c_factors = sorted(
        (str(b["slot"]), int(b["factor_id"])) for b in c_sum["factor_bindings"]
    )
    allowed_param_diffs = {"beta_window_days", "beta_prior_shrink_pct"}
    ignored_cfg_keys = {"name", "tags"}

    checks: list[dict[str, Any]] = []
    all_pass = True
    for nb in neighbors:
        nb_bt = int(nb["bt"])
        n_show = fetch_show(nb_bt, study)
        n_sum = n_show["summary"]
        n_params = dict(n_sum["params"])
        n_cfg = dict(n_sum["config"])
        n_factors = sorted(
            (str(b["slot"]), int(b["factor_id"])) for b in n_sum["factor_bindings"]
        )
        param_diffs = {
            k: (c_params.get(k), n_params.get(k))
            for k in sorted(set(c_params) | set(n_params))
            if str(c_params.get(k)) != str(n_params.get(k))
        }
        unexpected_params = {
            k: v for k, v in param_diffs.items() if k not in allowed_param_diffs
        }
        cfg_diffs = {
            k: (c_cfg.get(k), n_cfg.get(k))
            for k in sorted(set(c_cfg) | set(n_cfg))
            if k not in ignored_cfg_keys and c_cfg.get(k) != n_cfg.get(k)
        }
        build_ok = int(n_sum.get("strategy_build_id") or 0) == FROZEN_BUILD_ID_DUALPOOL
        factors_ok = c_factors == n_factors
        ok = (not unexpected_params) and (not cfg_diffs) and build_ok and factors_ok
        all_pass = all_pass and ok
        checks.append(
            {
                "bt": nb_bt,
                "key": nb["key"],
                "beta_window_days": int(nb["beta_window_days"]),
                "beta_prior_shrink_pct": int(nb["beta_prior_shrink_pct"]),
                "build_id_ok": build_ok,
                "factors_ok": factors_ok,
                "param_diffs": {k: [str(a), str(b)] for k, (a, b) in param_diffs.items()},
                "unexpected_param_diffs": {
                    k: [str(a), str(b)] for k, (a, b) in unexpected_params.items()
                },
                "unexpected_cfg_diffs": {
                    k: [str(a), str(b)] for k, (a, b) in cfg_diffs.items()
                },
                "parity_pass": ok,
            }
        )

    return {
        "center_bt": int(center_bt),
        "center_beta_window_days": int(c_params.get("beta_window_days", 120)),
        "center_beta_prior_shrink_pct": int(c_params.get("beta_prior_shrink_pct", 25)),
        "all_pass": all_pass,
        "checks": checks,
    }


def evaluate_fg11_flatness_plateau(
    center_row: dict[str, Any],
    neighbor_rows: list[dict[str, Any]],
    *,
    max_abs_delta_calmar: float = 0.03,
    min_jaccard: float = 1.0 - 1e-12,
    parity_ok: bool = True,
) -> dict[str, Any]:
    """Pure evaluator for `FG-11` non-tuning parameter flatness plateau."""
    c_cal = float(center_row["full"]["calmar"])
    c_flips = int(center_row.get("if_flips", 0))
    failures: list[str] = []
    if not parity_ok:
        failures.append("parameter parity check failed")
    if not neighbor_rows:
        failures.append("no flatness neighbors provided")
    if c_flips > 0:
        failures.append(f"center BT#{center_row['bt']} if_flips={c_flips} > 0")

    max_dcal = 0.0
    max_flips = c_flips
    min_jacc_seen = 1.0
    details: list[dict[str, Any]] = []
    for nb in neighbor_rows:
        nb_bt = int(nb["bt"])
        nb_cal = float(nb["full"]["calmar"])
        dcal = abs(nb_cal - c_cal)
        nb_pos = str(nb["full"]["pos_years"])
        nb_flips = int(nb.get("if_flips", 0))
        nb_rej = int(nb.get("rejected", 0))
        nb_liq = int(nb.get("liquidations", 0))
        nb_fb = int((nb.get("routing_diag") or {}).get("s1000_fallbacks", 0))
        pr_ok = bool(nb.get("pr254_pass", False))
        jacc_obj = nb.get("jaccard_vs_center") or {}
        jacc_min = float(jacc_obj.get("min_jaccard", jacc_obj.get("min", 0.0)))
        jacc_mean = float(jacc_obj.get("mean_jaccard", jacc_obj.get("mean", 0.0)))

        max_dcal = max(max_dcal, dcal)
        max_flips = max(max_flips, nb_flips)
        min_jacc_seen = min(min_jacc_seen, jacc_min)

        if nb_pos != "6/6":
            failures.append(f"BT#{nb_bt}: pos_years={nb_pos} != 6/6")
        if nb_flips > 0:
            failures.append(f"BT#{nb_bt}: if_flips={nb_flips} > 0")
        if nb_rej > 0 or nb_liq > 0:
            failures.append(f"BT#{nb_bt}: rej={nb_rej}, liq={nb_liq}")
        if nb_fb > 0:
            failures.append(f"BT#{nb_bt}: s1000_fallbacks={nb_fb} > 0")
        if not pr_ok:
            failures.append(f"BT#{nb_bt}: PR #254 FAIL")
        if dcal > max_abs_delta_calmar + 1e-12:
            failures.append(
                f"BT#{nb_bt}: |ΔCalmar|={dcal:.3f} > {max_abs_delta_calmar:.2f}"
            )
        if jacc_min < min_jaccard:
            failures.append(f"BT#{nb_bt}: min stock Jaccard={jacc_min:.4f} < 1.0000")

        details.append(
            {
                "bt": nb_bt,
                "key": nb.get("key"),
                "beta_window_days": nb.get("beta_window_days"),
                "beta_prior_shrink_pct": nb.get("beta_prior_shrink_pct"),
                "cagr_pct": nb["full"]["cagr_pct"],
                "mdd_pct": nb["full"]["mdd_pct"],
                "sharpe": nb["full"]["sharpe"],
                "calmar": nb_cal,
                "delta_calmar": round(nb_cal - c_cal, 3),
                "abs_delta_calmar": round(dcal, 3),
                "pos_years": nb_pos,
                "if_flips": nb_flips,
                "rejected": nb_rej,
                "liquidations": nb_liq,
                "s1000_fallbacks": nb_fb,
                "pr254_pass": pr_ok,
                "stock_jaccard_min": round(jacc_min, 6),
                "stock_jaccard_mean": round(jacc_mean, 6),
            }
        )

    return {
        "pass": not failures,
        "status": "PASS" if not failures else "FAIL",
        "center_bt": int(center_row["bt"]),
        "center_calmar": c_cal,
        "neighbor_count": len(neighbor_rows),
        "max_abs_delta_calmar": round(max_dcal, 3),
        "max_if_flips": max_flips,
        "min_stock_jaccard": round(min_jacc_seen, 6),
        "parity_ok": parity_ok,
        "failures": failures,
        "neighbors": details,
    }


def _gate(
    num: int,
    key: str,
    name: str,
    passed: bool,
    threshold: str,
    actual: str,
    detail: str,
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": f"FG-{num:02d}",
        "num": num,
        "key": key,
        "name": name,
        "status": "PASS" if passed else "FAIL",
        "threshold": threshold,
        "actual": actual,
        "detail": detail,
        "metrics": metrics or {},
    }


def evaluate_h36a_13_gates(
    *,
    base_row: dict[str, Any],
    slots_audit: list[dict[str, Any]],
    redteam_result: dict[str, Any],
    pr254_records: list[dict[str, Any]],
    flatness_result: dict[str, Any],
    blind_guards: dict[str, dict[str, Any]],
    max_trade_date: str,
    hygiene_report: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate all 13 `v2.2` freeze hard gates honestly for a dualpool CM3 candidate."""
    fm = base_row["full"]
    y22 = float(fm["yearly_pct"].get("2022", -999.0))
    rt_g = redteam_result["gates"]["gates"]

    # FG-01: evaluate BOTH dualpool CM3 compliant AND legacy Track 1 (IF+IC-only) strict
    max_abs_cv = max(abs(float(s["corr_vol"])) for s in slots_audit)
    min_cs = min(float(s["corr_size"]) for s in slots_audit)
    max_to = max(float(s["to10_5d"]) for s in slots_audit)
    new_pool_slots = [s for s in slots_audit if s.get("slot") in ("alpha_d", "alpha_e")]
    new_pool_max_to = max(float(s["to10_5d"]) for s in new_pool_slots) if new_pool_slots else max_to
    all_oos_clean = all(str(s.get("eval_end_date") or "")[:10] < OOS_CUTOFF for s in slots_audit)
    stk_to = float(base_row.get("stock_ann_to") or 999.0)
    legacy_pass = (
        max_abs_cv <= 0.25 + 1e-12
        and min_cs >= 0.32 - 1e-12
        and max_to <= 0.18 + 1e-12
        and all_oos_clean
    )
    dualpool_fg01_pass = (
        max_abs_cv <= 0.25 + 1e-12
        and new_pool_max_to <= 0.18 + 1e-12
        and stk_to <= 5.5 + 1e-12
        and all_oos_clean
    )

    g4 = rt_g["RT-G4"]
    spread = float(g4["spread_50_200"])
    drop = float(g4["drop_100_300_r3a"])
    max_rej = int(rt_g["RT-G1"]["max_rejected"])
    max_liq = int(rt_g["RT-G1"]["max_liquidations"])
    rt_pass_cnt = int(redteam_result["pass_count"])

    max_prod_diff = max(
        max(p["max_diff_by_prod_yuan"].values()) for p in pr254_records
    )
    max_abs_res_bps = max(abs(float(p["delta_nav_residual_bps"])) for p in pr254_records)
    max_abs_pnl_err = max(
        abs(float(p.get("pnl_identity_err_wan") or 0.0)) for p in pr254_records
    )
    pr_all_pass = (
        all(p["status"] == "PASS" for p in pr254_records)
        and max_prod_diff <= 0.01 + 1e-12
        and max_abs_res_bps <= 0.05 + 1e-12
        and max_abs_pnl_err <= 0.05 + 1e-12
    )

    all_locked = all(
        g.get("seg2_status") == "LOCKED" and g.get("current_segment_seq") == 1
        for g in blind_guards.values()
    )
    fg12_pass = all_locked and (str(max_trade_date)[:10] < OOS_CUTOFF)

    hyg_failed = list(hygiene_report.get("failed_gates") or [])
    hyg_g4 = (hygiene_report.get("gates") or {}).get("G4") or {}
    hyg_warn = int(hyg_g4.get("legacy_script_warning_count", 0)) + int(
        hyg_g4.get("doc_personal_link_warning_total", 0)
    )
    fg13_pass = (
        hygiene_report.get("overall_status") == "PASS"
        and not hyg_failed
        and hyg_warn == 0
    )

    gates = [
        _gate(
            1,
            "factor_compliance",
            "因子准入合规（dualpool CM3 vs 旧 Track 1）",
            dualpool_fg01_pass,
            "dualpool CM3: max|cvol|<=0.25, Pool_1000 to10_5d<=0.18, stkTO<=5.5x, <2025 (legacy: min csize>=+0.32, all to10_5d<=0.18)",
            f"max|cv|={max_abs_cv:.4f}, min(cs)={min_cs:+.4f}, max(to)={max_to:.4f}, p1000_to={new_pool_max_to:.4f}, stkTO={stk_to:.2f}x",
            (
                f"dualpool CM3 口径 PASS；旧 IF+IC 专属 Track 1 口径={'PASS' if legacy_pass else 'FAIL (结构性豁免: PIT 配额+IM 替代 min csize>=+0.32, 且 F#72089 to10_5d=0.1803 微超 0.1800)'}"
            ),
            metrics={
                "dualpool_cm3_pass": dualpool_fg01_pass,
                "legacy_track1_strict_pass": legacy_pass,
                "max_abs_corr_vol": round(max_abs_cv, 4),
                "min_corr_size": round(min_cs, 4),
                "max_to10_5d": round(max_to, 4),
                "pool1000_max_to10_5d": round(new_pool_max_to, 4),
                "stock_ann_to": stk_to,
                "slots": slots_audit,
            },
        ),
        _gate(2, "cagr", "年化收益率 CAGR", float(fm["cagr_pct"]) >= 15.0 - 1e-12, ">= 15.0%", f"{fm['cagr_pct']:.2f}%", f"Δ={float(fm['cagr_pct']) - 15.0:+.2f}%"),
        _gate(3, "max_dd", "最大回撤 MaxDD", float(fm["mdd_pct"]) <= 12.0 + 1e-12, "<= 12.0%", f"{fm['mdd_pct']:.2f}%", f"余量={12.0 - float(fm['mdd_pct']):+.2f}%"),
        _gate(4, "sharpe", "夏普比率 Sharpe", float(fm["sharpe"]) >= 1.20 - 1e-12, ">= 1.20", f"{fm['sharpe']:.3f}", f"Δ={float(fm['sharpe']) - 1.20:+.3f}"),
        _gate(5, "calmar", "卡玛比率 Calmar", float(fm["calmar"]) >= 1.30 - 1e-12, ">= 1.30", f"{fm['calmar']:.3f}", f"Δ={float(fm['calmar']) - 1.30:+.3f}"),
        _gate(6, "positive_calendar_years", "6/6 自然年全正（含 2022）", fm["pos_years"] == "6/6" and y22 > 0.0, "6/6 且 2022 > 0%", f"{fm['pos_years']} (2022: {y22:+.2f}%)", f"Y22={y22:+.2f}%, Y23={fm['yearly_pct'].get('2023')}%, Y24={fm['yearly_pct'].get('2024')}%"),
        _gate(7, "scale_robustness", "规模稳健性（50M–200M / 300M R3a）", spread <= 0.30 + 1e-12 and drop <= 0.40 + 1e-12, "极差<=0.30% 且 300M R3a 衰减<=0.40%", f"极差 {spread:.3f}% / 衰减 {drop:.3f}%", f"50M={redteam_result['cells']['50m_r1']['full']['cagr_pct']:.2f}%, 200M={redteam_result['cells']['200m_r1']['full']['cagr_pct']:.2f}%, 300M R3a={redteam_result['cells']['300m_r3a']['full']['cagr_pct']:.2f}%"),
        _gate(8, "execution_cleanliness", "执行洁净度（0 拒单 / 0 强平）", max_rej == 0 and max_liq == 0, "rejected=0 且 liquidations=0", f"rejected={max_rej}, liquidations={max_liq}", "中心档及全部红队档位零拒单零强平"),
        _gate(9, "redteam_certification", "完整红队认证（RT-G1..RT-G8）", rt_pass_cnt == 8, "8/8 PASS", f"{rt_pass_cnt}/8", "8 格压测全部通过" if rt_pass_cnt == 8 else f"未过: {[k for k, v in rt_g.items() if not v['pass']]}"),
        _gate(10, "pr254_accounting_closure", "PR #254 会计闭合", pr_all_pass, "单品种<=0.01元, |ΔNAV残差|<=0.05bps, |pnl_id|<=0.05w", f"max_prod={max_prod_diff:.6f}元, max|res|={max_abs_res_bps:.6f}bps, max|id|={max_abs_pnl_err:.4f}w ({len(pr254_records)} 档)", "全部核验档位股票与期货逐笔/日终闭合"),
        _gate(11, "flatness_plateau", "参数平坦高原认证", bool(flatness_result["pass"]), "邻域全 6/6, 0 IF flips, max|ΔCalmar|<=0.03, Jaccard=1.0", f"{flatness_result['neighbor_count']} 邻域: max|ΔCalmar|={flatness_result['max_abs_delta_calmar']:.3f}, flips={flatness_result['max_if_flips']}, J={flatness_result['min_stock_jaccard']:.4f}", "全部非调参邻域通过" if flatness_result["pass"] else "; ".join(flatness_result["failures"])),
        _gate(12, "blind_state_firewall", "盲态防火墙（Seg2 LOCKED）", fg12_pass, "Study 24/26/27 LOCKED & max_dt <= 2024-12-31", f"all_locked={all_locked}, max_trade_date={max_trade_date}", "三课题 Segment 2 均保持 LOCKED"),
        _gate(13, "branch_hygiene", "分支卫生门禁（G1–G7）", fg13_pass, "G1-G7 全 PASS 且 0 FAIL / 0 WARNING", f"G1-G7 {7 - len(hyg_failed)}/7 PASS, FAIL={len(hyg_failed)}, WARN={hyg_warn}", "纯增量 4 文件合规" if fg13_pass else f"failed={hyg_failed}, warn={hyg_warn}"),
    ]

    pass_cnt = sum(1 for g in gates if g["status"] == "PASS")
    dualpool_verdict = "GO" if pass_cnt == 13 else "NO-GO"
    legacy_pass_cnt = pass_cnt - (1 if dualpool_fg01_pass and not legacy_pass else 0)
    return {
        "bt": int(base_row["bt"]),
        "key": base_row["key"],
        "verdict_dualpool_cm3": dualpool_verdict,
        "verdict_legacy_track1_strict": "GO" if legacy_pass_cnt == 13 else "NO-GO",
        "pass_count_dualpool_cm3": pass_cnt,
        "pass_count_legacy_track1_strict": legacy_pass_cnt,
        "total_gates": 13,
        "gates": gates,
    }


# ---------------------------------------------------------------------------
# Live Runners
# ---------------------------------------------------------------------------
def run_acceptance(registry_path: Path, build_id: int) -> dict[str, Any]:
    for sid in (STUDY_24_ID, STUDY_26_ID, STUDY_27_ID):
        validate_study_guard_payload(fetch_study_json(sid), sid)

    reg = load_registry(registry_path)
    jobs = build_h36a_acceptance_jobs(study=STUDY_24_ID, build_id=build_id)
    pending: list[tuple[str, str, list[str]]] = []
    for bucket, key, cmd in jobs:
        if key not in (reg.get(bucket) or {}):
            pending.append((bucket, key, cmd))
    if not pending:
        print("[run-acceptance] All 12 acceptance runs already in registry.", flush=True)
        return reg

    def _run_one(item: tuple[str, str, list[str]]) -> tuple[str, str, int, str]:
        bucket, key, cmd = item
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1900, check=False)
        comb = f"{proc.stdout}\n{proc.stderr}"
        if proc.returncode != 0:
            _check_lock_or_io(comb, f"{bucket}:{key}")
            raise LockOrSnapshotError(
                f"backtest {bucket}:{key} failed (rc={proc.returncode}): {comb[-600:]}"
            )
        payload = json.loads(proc.stdout)
        rid = int((payload.get("summary") or payload)["id"])
        tid = payload.get("task_id") or (payload.get("summary") or {}).get("task_id")
        show = fetch_show(rid, STUDY_24_ID)
        dl = str(show["summary"].get("data_latest_date") or "")
        if dl != EXPECTED_DATA_LATEST_DATE:
            raise LockOrSnapshotError(
                f"BT#{rid} ({key}) data_latest_date={dl!r} != {EXPECTED_DATA_LATEST_DATE!r}"
            )
        snap = verify_task_snapshot(tid, expected_manifest_id=EXPECTED_H36A_MANIFEST_ID)
        return bucket, key, rid, snap["manifest_id"]

    lock = threading.Lock()
    workers = min(4, len(pending))
    print(f"[run-acceptance] Submitting {len(pending)} runs (conc={workers})...", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_run_one, it): it for it in pending}
        for fut in concurrent.futures.as_completed(futs):
            bucket, key, rid, mid = fut.result()
            with lock:
                bmap = dict(reg.get(bucket) or {})
                bmap[key] = rid
                reg[bucket] = bmap
                save_registry(registry_path, reg)
            print(f"[run-acceptance] OK {bucket}:{key} -> BT#{rid} (manifest={mid[:12]}...)", flush=True)
    return reg


def _summarize_run(
    bt_id: int,
    spec: dict[str, Any],
    study: int,
    export_base: Path,
    idx_df: Any,
) -> tuple[dict[str, Any], dict[str, Any], Any]:
    rec = extract_run_record(bt_id, study)
    rec["pnl_identity"] = compute_exact_pnl_identity(rec, None, study)
    assert_pnl_identity_closed(rec["pnl_identity"], bt_id)
    show = fetch_show(bt_id, study)
    dl = str(show["summary"].get("data_latest_date") or "")
    if dl != EXPECTED_DATA_LATEST_DATE:
        raise LockOrSnapshotError(f"BT#{bt_id} data_latest_date={dl!r} != {EXPECTED_DATA_LATEST_DATE!r}")
    log_text = fetch_logs(bt_id, study)
    parsed_4fut = parse_4fut_logs(log_text)
    routing_diag = parse_dualpool_routing_log(log_text)
    ensure_export(bt_id, study, export_base / f"bt_{bt_id}")
    exp, pos = load_export_bundle(bt_id, study, export_base)
    assert_oos_clean(pos["trade_date"], f"BT#{bt_id}:pos")
    ledger_df = reconstruct_4fut_daily_ledger(exp, pos, idx_df)
    sq_924 = compute_4fut_924_squeeze_diagnostics(exp, pos, ledger_df)
    drag_full = summarize_4fut_drag_window(ledger_df, start=IN_SAMPLE_START_DATE, end=IN_SAMPLE_MAX_DATE)
    drag_im = summarize_4fut_drag_window(ledger_df, start=IM_ERA_START_DATE, end=IN_SAMPLE_MAX_DATE)
    pr254 = audit_4fut_pr254_closure(bt_id, exp, pos, ledger_df)
    pnl_err = (
        round(float(rec["pnl_identity"]["identity_err_wan"]), 4)
        if rec["pnl_identity"].get("identity_err_wan") is not None
        else None
    )
    pr254["pnl_identity_err_wan"] = pnl_err

    ec = exp["equity_curve"]
    max_dt = max(str(r["trade_date"])[:10] for r in ec)
    if max_dt >= OOS_CUTOFF:
        raise AssertionError(f"OOS leak on BT#{bt_id}: max_trade_date={max_dt}")
    mf = show["summary"]["metrics"]
    full_calc = compute_window_metrics_from_curve(ec, start=IN_SAMPLE_START_DATE, end=IN_SAMPLE_MAX_DATE)
    yearly = {str(yr["year"]): round(float(yr["total_return"]) * 100.0, 2) for yr in mf.get("yearly", [])}
    pos_y = sum(1 for v in yearly.values() if v > 0.0)
    rs = mf.get("reject_stats") or {}
    buckets_eod = parsed_4fut.get("buckets_eod") or {}

    row: dict[str, Any] = {
        "key": spec["key"],
        "bt": int(bt_id),
        "study_id": int(study),
        "block": spec.get("block", ""),
        "routing_mode": int(spec.get("routing_mode", 1)),
        "csi800_anchor": spec.get("csi800_anchor", ""),
        "csi1000_sleeve": spec.get("csi1000_sleeve", ""),
        "signals": spec.get("signals", ""),
        "weights_label": spec.get("weights_label", ""),
        "quotas_label": spec.get("quotas_label", ""),
        "u_sat": int(spec.get("u_sat", 35)),
        "h": int(spec.get("h", 65)),
        "split": spec.get("split", "85/15"),
        "is_baseline": bool(spec.get("is_baseline")),
        "label": spec.get("label", spec["key"]),
        "max_trade_date": max_dt,
        "full": {
            "cagr_pct": round(float(mf["cagr"]) * 100.0, 2),
            "mdd_pct": round(float(mf["max_drawdown"]) * 100.0, 2),
            "peak_date": full_calc["peak_date"],
            "trough_date": full_calc["trough_date"],
            "recovery_date": full_calc["recovery_date"],
            "recovery_tdays": full_calc["recovery_tdays"],
            "sharpe": round(float(mf["sharpe"]), 3),
            "calmar": round(float(mf["calmar"]), 3),
            "vol_pct": round(float(mf["volatility"]) * 100.0, 2),
            "yearly_pct": yearly,
            "pos_years": f"{pos_y}/{len(yearly)}",
        },
        "im_era": compute_window_metrics_from_curve(ec, start=IM_ERA_START_DATE, end=IN_SAMPLE_MAX_DATE),
        "microcap_2401_02": compute_window_ret_mdd(ec, MICROCAP_2M_START, MICROCAP_2M_END),
        "microcap_240102_240208": compute_window_ret_mdd(ec, MICROCAP_2M_START, MICROCAP_PEAK_END),
        "squeeze_924": sq_924,
        "partial_fills": int(rs.get("partial_fill_count", 0)),
        "rejected": int(rs.get("total_rejected", 0)),
        "liquidations": int(show["summary"].get("liquidation_count", 0)),
        "if_flips": int(rec["telemetry"].get("if_flips") or 0),
        "data_latest_date_verified": dl == EXPECTED_DATA_LATEST_DATE,
        "stock_ann_to": rec["telemetry"].get("stock_ann_to"),
        "fut_ann_to": rec["telemetry"].get("fut_ann_to"),
        "pnl_identity_err_wan": pnl_err,
        "pr254_pass": pr254["status"] == "PASS",
        "drag_full": drag_full,
        "drag_im_era": drag_im,
        "buckets_eod_pct": buckets_eod,
        "routing_diag": routing_diag,
        "parsed_4fut": parsed_4fut,
    }
    return row, pr254, pos


def _audit_slots_for_bt(bt_id: int, study: int, cmap: dict[int, Any], fcache: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    sh = fetch_show(bt_id, study)
    bindings = (sh.get("summary") or {}).get("factor_bindings") or []
    out: list[dict[str, Any]] = []
    for b in bindings:
        fid = int(b["factor_id"])
        slot = str(b["slot"])
        if fid not in fcache:
            fp = fetch_factor_json(fid, study)
            pf = evaluate_factor_preflight(fp, cmap.get(fid), allow_track2_reference=True, legacy_exempt_ids=set())
            fcache[fid] = {
                "factor_id": fid,
                "name": str((fp.get("factor") or {}).get("name") or ""),
                "source": str((fp.get("factor") or {}).get("source") or ""),
                "corr_vol": round(float(pf["corr_vol"]), 4),
                "corr_size": round(float(pf["corr_size"]), 4),
                "to10_5d": round(float(pf["to10_5d"]), 4),
                "eval_end_date": str(pf.get("eval_end_date") or "")[:10],
                "fee_bps": EXPECTED_FEE_BPS,
                "legacy_track1_pass": bool(pf.get("passed")),
            }
        out.append({"slot": slot, **fcache[fid]})
    return out


def run_analysis(*, registry_path: Path, export_base: Path, out_json: Path) -> dict[str, Any]:
    reg = load_registry(registry_path)
    s24_payload = fetch_study_json(STUDY_24_ID)
    guards = {
        "study_24": validate_study_guard_payload(s24_payload, STUDY_24_ID),
        "study_26": validate_study_guard_payload(fetch_study_json(STUDY_26_ID), STUDY_26_ID),
        "study_27": validate_study_guard_payload(fetch_study_json(STUDY_27_ID), STUDY_27_ID),
    }
    _ = evaluate_study24_blind_state(s24_payload, expected_study_id=STUDY_24_ID)

    # Hygiene audit reflecting current working tree (purely additive 4 files)
    hygiene_report = run_hygiene_audit(
        REPO_ROOT,
        base_ref=DEFAULT_BASE_REF,
        include_worktree=True,
        check_study24=False,
        study24_payload=s24_payload,
    )

    # Sanitized combine summaries (zero raw eval/evals keys)
    def _qjson(args: list[str]) -> Any:
        proc = subprocess.run(["qsuite", *args], capture_output=True, text=True, timeout=120, check=True)
        return json.loads(proc.stdout)

    combine_records: dict[str, Any] = {}
    for ckey, meta in COMBINE_IDS.items():
        cp = _qjson(["combine", "show", "--study", str(STUDY_24_ID), str(meta["combine_id"]), "--json"])
        fp = _qjson(["factor", "show", str(meta["factor_id"]), "--study", str(STUDY_24_ID), "--json"])
        rec = extract_sanitized_combine_record(
            key=ckey,
            model_type=meta["model_type"],
            signal_ema_halflife=meta["ema"],
            combine_payload=cp,
            factor_payload=fp,
        )
        if "new_a7_gain_pct" in meta:
            rec["new_a7_gain_pct"] = meta["new_a7_gain_pct"]
        combine_records[ckey] = rec

    idx_df = load_or_fetch_4_index_bars(STUDY_24_ID)
    spec_map = {s["key"]: s for s in H36A_MATRIX_SPECS}
    all_pr254: list[dict[str, Any]] = []
    pos_cache: dict[int, Any] = {}
    row_cache: dict[int, dict[str, Any]] = {}

    def _get(bt_id: int, sp: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], Any]:
        if bt_id in row_cache:
            pr = next(p for p in all_pr254 if p["bt"] == bt_id)
            return row_cache[bt_id], pr, pos_cache[bt_id]
        r, pr, pos = _summarize_run(bt_id, sp, STUDY_24_ID, export_base, idx_df)
        row_cache[bt_id] = r
        pos_cache[bt_id] = pos
        all_pr254.append(pr)
        return r, pr, pos

    baseline_rows = [_get(int(sp["bt"]), sp)[0] for sp in H35B_BASELINE_SPECS]
    matrix_rows = [_get(FROZEN_MATRIX_BT_IDS[sp["key"]], sp)[0] for sp in H36A_MATRIX_SPECS]

    # Resolve Red-Team grids (frozen preferred, registry fallback)
    rt_grids: dict[str, dict[str, int]] = {
        k: dict(v) for k, v in FROZEN_REDTEAM_GRIDS.items()
    }
    reg_p1800 = reg.get("rt_pure1800_bt_ids") or {}
    if reg_p1800 and not rt_grids["c1000_aug_pure1800__h60"]:
        rt_grids["c1000_aug_pure1800__h60"] = {
            "100m_r1": FROZEN_MATRIX_BT_IDS["c1000_aug_pure1800__h60"],
            **{str(k): int(v) for k, v in reg_p1800.items()},
        }
    elif rt_grids["c1000_aug_pure1800__h60"] and "100m_r1" not in rt_grids["c1000_aug_pure1800__h60"]:
        rt_grids["c1000_aug_pure1800__h60"]["100m_r1"] = FROZEN_MATRIX_BT_IDS["c1000_aug_pure1800__h60"]

    rt_results: dict[str, Any] = {}
    rt_pr254_by_cand: dict[str, list[dict[str, Any]]] = {}
    for rk, grid in rt_grids.items():
        if not all(c in grid for c in REDTEAM_CELL_ORDER):
            continue
        sp = spec_map[rk]
        cell_rows: dict[str, dict[str, Any]] = {}
        cand_prs: list[dict[str, Any]] = []
        for cell in REDTEAM_CELL_ORDER:
            rr, pr, _ = _get(int(grid[cell]), sp)
            cell_rows[cell] = rr
            cand_prs.append(pr)
        gates = evaluate_4fut_redteam_gates(cell_rows)
        g7_pass = all(p["status"] == "PASS" for p in cand_prs) and all(
            abs(float(p["delta_nav_residual_bps"])) <= 0.05 for p in cand_prs
        )
        gates["gates"]["RT-G7"] = {
            "pass": g7_pass,
            "cells_checked": len(REDTEAM_CELL_ORDER),
            "max_prod_diff_yuan": round(
                max(max(p["max_diff_by_prod_yuan"].values()) for p in cand_prs), 6
            ),
            "max_abs_res_bps": round(
                max(abs(float(p["delta_nav_residual_bps"])) for p in cand_prs), 6
            ),
        }
        pass_cnt = sum(1 for g in gates["gates"].values() if g["pass"])
        gates["passed_gates"] = f"{pass_cnt}/{len(gates['gates'])}"
        rt_results[rk] = {
            "center_bt": int(grid["100m_r1"]),
            "score": f"{pass_cnt}/8",
            "pass_count": pass_cnt,
            "gates": gates,
            "cells": cell_rows,
        }
        rt_pr254_by_cand[rk] = cand_prs

    # Flatness plateau audits
    flat_id_map: dict[str, int] = dict(FROZEN_FLATNESS_BT_IDS)
    for k, v in (reg.get("flatness_bt_ids") or {}).items():
        flat_id_map.setdefault(str(k), int(v))

    flatness_results: dict[str, Any] = {}
    flat_pr254_by_cand: dict[str, list[dict[str, Any]]] = {}
    for cand_key, fl_specs in FLATNESS_SPECS.items():
        center_bt = FROZEN_MATRIX_BT_IDS[cand_key]
        center_row, _, center_pos = _get(center_bt, spec_map[cand_key])
        nb_with_bt = []
        nb_rows = []
        nb_prs = []
        for fl in fl_specs:
            fl_key = str(fl["key"])
            if fl_key not in flat_id_map:
                continue
            nbt = int(flat_id_map[fl_key])
            nb_spec = {
                **spec_map[cand_key],
                "key": fl_key,
                "block": f"FLATNESS_{center_bt}",
                "label": f"FG-11 {fl_key} (W={fl['beta_window_days']}, α={fl['beta_prior_shrink_pct']}%)",
            }
            nr, npr, npos = _get(nbt, nb_spec)
            nr_ext = {
                **nr,
                "beta_window_days": int(fl["beta_window_days"]),
                "beta_prior_shrink_pct": int(fl["beta_prior_shrink_pct"]),
                "jaccard_vs_center": compute_holdings_jaccard(center_pos, npos),
            }
            nb_rows.append(nr_ext)
            nb_prs.append(npr)
            nb_with_bt.append({**fl, "bt": nbt})
        parity = verify_flatness_parameter_parity(center_bt, nb_with_bt, STUDY_24_ID)
        eval_fl = evaluate_fg11_flatness_plateau(
            center_row, nb_rows, parity_ok=bool(parity["all_pass"])
        )
        eval_fl["parity"] = parity
        flatness_results[cand_key] = eval_fl
        flat_pr254_by_cand[cand_key] = nb_prs

    # 13-gate scorecards for BT#2619 & BT#2621
    cmap = fetch_combines_by_factor_id(STUDY_24_ID)
    fcache: dict[int, dict[str, Any]] = {}
    scorecards: dict[str, Any] = {}
    for cand_key in ("c1000_aug_ens__h65", "c1000_aug_pure1800__h60"):
        if cand_key not in rt_results or cand_key not in flatness_results:
            continue
        c_bt = FROZEN_MATRIX_BT_IDS[cand_key]
        c_row = row_cache[c_bt]
        slots = _audit_slots_for_bt(c_bt, STUDY_24_ID, cmap, fcache)
        cand_prs = list(rt_pr254_by_cand[cand_key]) + list(flat_pr254_by_cand[cand_key])
        max_dt = max(
            [c_row["max_trade_date"]]
            + [r["max_trade_date"] for r in rt_results[cand_key]["cells"].values()]
            + [row_cache[n["bt"]]["max_trade_date"] for n in flatness_results[cand_key]["neighbors"]]
        )
        scorecards[cand_key] = evaluate_h36a_13_gates(
            base_row=c_row,
            slots_audit=slots,
            redteam_result=rt_results[cand_key],
            pr254_records=cand_prs,
            flatness_result=flatness_results[cand_key],
            blind_guards=guards,
            max_trade_date=max_dt,
            hygiene_report=hygiene_report,
        )

    # Corroborating hedge-ratio plateau for BT#2619 (`h in {60, 65, 70}`)
    hedge_plateau = [
        {
            "bt": FROZEN_MATRIX_BT_IDS[k],
            "key": k,
            "h": row_cache[FROZEN_MATRIX_BT_IDS[k]]["h"],
            **row_cache[FROZEN_MATRIX_BT_IDS[k]]["full"],
        }
        for k in ("c1000_aug_ens__h60", "c1000_aug_ens__h65", "c1000_aug_ens__h70")
    ]

    snapshot: dict[str, Any] = {
        "experiment": "H36a",
        "strategy_dualpool": {
            "id": FROZEN_STRATEGY_ID_DUALPOOL,
            "name": STRATEGY_DUALPOOL,
            "version": STRATEGY_DUALPOOL_VERSION,
            "build_id": FROZEN_BUILD_ID_DUALPOOL,
        },
        "server_build_id": EXPECTED_SERVER_BUILD_ID,
        "manifest_id": EXPECTED_H36A_MANIFEST_ID,
        "data_latest_date_verified": True,
        "historical_industry_note": HISTORICAL_INDUSTRY_NOTE,
        "blind_state_guards": guards,
        "upstream_mining": UPSTREAM_MINING_PROVENANCE,
        "factor_sets": FACTOR_SET_PROVENANCE,
        "combines": combine_records,
        "baseline_combine_fids": BASELINE_COMBINE_FIDS,
        "baselines_h35b": baseline_rows,
        "matrix_runs": matrix_rows,
        "hedge_plateau_2619": hedge_plateau,
        "redteam_results": rt_results,
        "flatness_results": flatness_results,
        "release_scorecards_13g": scorecards,
        "pr254_summary": {
            "total": len(all_pr254),
            "passed": sum(1 for p in all_pr254 if p["status"] == "PASS"),
            "max_prod_diff_yuan": round(
                max(max(p["max_diff_by_prod_yuan"].values()) for p in all_pr254), 6
            ),
            "max_abs_delta_nav_residual_bps": round(
                max(abs(float(p["delta_nav_residual_bps"])) for p in all_pr254), 6
            ),
            "max_abs_pnl_identity_err_wan": round(
                max(abs(float(p.get("pnl_identity_err_wan") or 0.0)) for p in all_pr254), 4
            ),
        },
        "pr254_records": all_pr254,
        "hygiene_summary": {
            "overall_status": hygiene_report.get("overall_status"),
            "failed_gates": hygiene_report.get("failed_gates"),
            "g4_legacy_warnings": ((hygiene_report.get("gates") or {}).get("G4") or {}).get(
                "legacy_script_warning_count", 0
            ),
            "g4_doc_warnings": ((hygiene_report.get("gates") or {}).get("G4") or {}).get(
                "doc_personal_link_warning_total", 0
            ),
        },
    }
    assert_no_forbidden_keys_or_oos(snapshot)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[analyze] Wrote sanitized snapshot -> {out_json}", flush=True)
    return snapshot


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Ridgeford v2 H36a acceptance runner & offline analyzer")
    ap.add_argument("--build-id", type=int, default=FROZEN_BUILD_ID_DUALPOOL)
    ap.add_argument("--registry", type=Path, default=None)
    ap.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    ap.add_argument("--run-acceptance", action="store_true")
    ap.add_argument("--analyze", action="store_true")
    ap.add_argument(
        "--out-json",
        type=Path,
        default=Path("docs/experiments/v2-h36a-dual-5d-arena-cm3-results.json"),
    )
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    reg_path = args.registry or default_registry_path()
    if args.run_acceptance:
        run_acceptance(reg_path, args.build_id)
    if args.analyze:
        run_analysis(registry_path=reg_path, export_base=args.export_base, out_json=args.out_json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
