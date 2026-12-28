#!/usr/bin/env python3
"""End-to-end runner and reproducible offline analyzer for Ridgeford v2 H35b.

H35b deploys independent strategy `ridgeford_abs_v2_dualpool` (`v2.4.0-dualpool`,
`build_id=60`, 5 factor slots) to test PIT bucket-scoped signal routing on Study 24
(`CM3`: `IF + IC + IM`), eliminating the cross-pool contamination observed in H35a
global single-score blending:
  - Stage 1: Shallow smoothed LightGBM on zero-overlap `FS#145` (`s24_csi1000_lgbm_d3_ema5`).
    Note: `sample_filter.max_circ_cap_yi` is unsupported by the current `combine_config`
    schema (HTTP 422 `unknown field`), so the optional `20..250yi` control is skipped and
    recorded transparently.
  - Stage 2: Mandatory `G0` zero-error parity gate (`routing_mode=0` vs `BT#2509`):
    asserts `0.0000 bps` CAGR/MaxDD delta and `0.0000 yuan` equity/cash delta across all
    1,456 trading days.
  - Stage 3: 17-run `CM3` matrix (`routing_mode=1` explicit subpool sleeves across quotas
    `(48,20,12)`, `(52,20,8)`, `(56,24,0)`, `(60,20,0)` + buffer control + `routing_mode=2`
    within-pool percentile), PIT 5-bucket pure-stock & 4-futures ledgers (`<= 0.05w`),
    `PR #254` trade-level closure (`<= 0.01 yuan`), comparison vs H34 baselines
    (`BT#2509/2503/2526/2508`) and H35a global-mix runs (`BT#2574/2586`), and conditional
    8-cell Red-Team stress audits (`RT-G1..G8`).

Hard Safety & Compliance Guarantees:
  - Zero `llm-mine`, zero model calls, zero touch on `proposal 68 / task 6212`.
  - Zero `factor-set` deletion/archiving under Study 22/24/26/27.
  - Strict lock/IO/snapshot circuit breaker: NO auto-retry on `data store lock busy`,
    read/write errors, or `manifest_id` / `data_latest_date` mismatch.
  - Committed JSON snapshot contains recursively ZERO `"eval"` / `"evals"` keys
    and ZERO unwhitelisted `>= 2025` ISO date strings.
  - Out-of-repo caches only (`default_cache_root()`); zero hardcoded personal paths.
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
from analyze_v2_h32_4fut_im_ih_hedge import (
    IM_ERA_START_DATE,
    IN_SAMPLE_START_DATE,
    MICROCAP_2M_END,
    MICROCAP_2M_START,
    MICROCAP_PEAK_END,
    REDTEAM_CELL_ORDER,
    RISK_FREE_RATE,
    SPLIT_CASH_BANDS,
    audit_4fut_pr254_closure,
    compute_4fut_924_squeeze_diagnostics,
    compute_five_bucket_attribution,
    compute_window_metrics_from_curve,
    compute_window_ret_mdd,
    evaluate_4fut_redteam_gates,
    load_or_build_pit_5bucket_constituents,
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
    EXPECTED_MANIFEST_ID,
    LGBM_BASE_PARAMS,
    STUDY_24_ID,
    STUDY_26_ID,
    STUDY_27_ID,
    LockOrSnapshotError,
    assert_no_forbidden_keys_or_oos,
    extract_sanitized_combine_record,
    verify_task_snapshot,
)
from analyze_v2_m15_hotswap import compute_exact_pnl_identity
from analyze_v2_stage1bc import extract_run_record, fetch_logs, fetch_show
from v2_m2_intake_pipeline import (
    assert_pnl_identity_closed,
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
# Constants, Strategy Metadata & Frozen Backfill Placeholders
# ---------------------------------------------------------------------------
STRATEGY_DUALPOOL = "ridgeford_abs_v2_dualpool"
STRATEGY_DUALPOOL_VERSION = "2.4.0-dualpool"
FROZEN_STRATEGY_ID_DUALPOOL: int | None = 26
FROZEN_BUILD_ID_DUALPOOL: int = 60

FS_145_ID = 145
F_CSI1000_EQ = 72116
S24_LGBM_NAME = "s24_csi1000_lgbm_d3_ema5"
REGISTRY_FILENAME = "h35b_run_registry.json"
MAX_CIRC_CAP_DRYRUN_EVIDENCE = (
    'HTTP 422 invalid_json at combine_config.sample_filter.max_circ_cap_yi: '
    'unknown field (did you mean "min_circ_cap_yi"?)'
)

_LOCK_OR_IO_RE = re.compile(
    r"(data store lock busy|lock busy|database is locked|disk full|no space left|"
    r"permission denied|input/output error|i/o error|read-only file system)",
    flags=re.IGNORECASE,
)

# Read-only reference baselines (never rerun).
H34_BASELINE_SPECS: list[dict[str, Any]] = [
    {
        "key": "h34__bt2509",
        "bt": 2509,
        "block": "BASELINE_H34",
        "routing_mode": -1,
        "csi800_anchor": "P3_eq",
        "csi1000_sleeve": "none",
        "signals": "72089/72079/72090",
        "weights_label": "34/33/33",
        "quotas_label": "global_U35",
        "u_sat": 35,
        "h": 70,
        "split": "85/15",
        "is_baseline": True,
        "label": "H34基线 BT#2509 (CM3 U35 h70 85/15 P3_eq)",
    },
    {
        "key": "h34__bt2503",
        "bt": 2503,
        "block": "BASELINE_H34",
        "routing_mode": -1,
        "csi800_anchor": "P3_to08",
        "csi1000_sleeve": "none",
        "signals": "72089/72079/72106",
        "weights_label": "34/33/33",
        "quotas_label": "global_U35",
        "u_sat": 35,
        "h": 70,
        "split": "85/15",
        "is_baseline": True,
        "label": "H34基线 BT#2503 (CM3 U35 h70 85/15 P3_to08)",
    },
    {
        "key": "h34__bt2526",
        "bt": 2526,
        "block": "BASELINE_H34",
        "routing_mode": -1,
        "csi800_anchor": "P3_eq",
        "csi1000_sleeve": "none",
        "signals": "72089/72079/72090",
        "weights_label": "34/33/33",
        "quotas_label": "global_U35",
        "u_sat": 35,
        "h": 60,
        "split": "85/15",
        "is_baseline": True,
        "label": "H34基线 BT#2526 (CM3 U35 h60 85/15 P3_eq)",
    },
    {
        "key": "h34__bt2508",
        "bt": 2508,
        "block": "BASELINE_H34",
        "routing_mode": -1,
        "csi800_anchor": "P3_to08",
        "csi1000_sleeve": "none",
        "signals": "72089/72079/72106",
        "weights_label": "34/33/33",
        "quotas_label": "global_U0",
        "u_sat": 0,
        "h": 60,
        "split": "85/15",
        "is_baseline": True,
        "label": "H34基线 BT#2508 (纯CSI1800 U0 h60 85/15 P3_to08)",
    },
    {
        "key": "h35a__bt2574",
        "bt": 2574,
        "block": "REF_H35A_GLOBAL",
        "routing_mode": -1,
        "csi800_anchor": "72089/72079",
        "csi1000_sleeve": "global_30pct_72116",
        "signals": "72089/72079/72116",
        "weights_label": "35/35/30",
        "quotas_label": "global_mix_U35",
        "u_sat": 35,
        "h": 70,
        "split": "85/15",
        "is_baseline": True,
        "label": "H35a全局混排参考 BT#2574 (35/35/30 U35 h70 85/15)",
    },
    {
        "key": "h35a__bt2586",
        "bt": 2586,
        "block": "REF_H35A_GLOBAL",
        "routing_mode": -1,
        "csi800_anchor": "72089/72106",
        "csi1000_sleeve": "global_30pct_72117",
        "signals": "72089/72106/72117",
        "weights_label": "35/35/30",
        "quotas_label": "global_mix_U0",
        "u_sat": 0,
        "h": 60,
        "split": "85/15",
        "is_baseline": True,
        "label": "H35a全局混排纯1800参考 BT#2586 (35/35/30 U0 h60 85/15)",
    },
]

# Backfilled after execution so `--analyze` reproduces 100% offline.
FROZEN_S24_LGBM_COMBINE_ID: int | None = 7183
FROZEN_S24_LGBM_FACTOR_ID: int | None = 72118
FROZEN_G0_BT_ID: int | None = 2587
FROZEN_MATRIX_BT_IDS: dict[str, int] = {
    "m1_q48_20_12_b180__p3eq_ens__h70_8515": 2592,
    "m1_q48_20_12_b180__p3eq_ens__h60_8515": 2604,
    "m1_q48_20_12_b180__p3eq_eq__h70_8515": 2589,
    "m1_q48_20_12_b180__p3eq_eq__h60_8515": 2588,
    "m1_q48_20_12_b180__p3to08_ens__h70_8515": 2590,
    "m1_q48_20_12_b180__p3to08_ens__h60_8515": 2591,
    "m1_q48_20_12_b220__p3eq_ens__h70_8515": 2593,
    "m1_q48_20_12_b220__p3eq_ens__h60_8515": 2594,
    "m1_q52_20_8_b180__p3eq_ens__h70_8515": 2595,
    "m1_q52_20_8_b180__p3eq_ens__h60_8515": 2597,
    "m1_q56_24_0_b180__p3eq_ens__h70_8020": 2596,
    "m1_q56_24_0_b180__p3eq_ens__h60_8515": 2598,
    "m1_q60_20_0_b180__p3eq_ens__h60_8515": 2599,
    "m1_q60_20_0_b180__p3to08_ens__h60_8515": 2600,
    "m2_u35__p3eq_ens__h70_8515": 2601,
    "m2_u35__p3eq_ens__h60_8515": 2602,
    "m2_u0__p3eq_ens__h60_8515": 2603,
}
FROZEN_REDTEAM_GRIDS: dict[str, dict[str, int]] = {
    "m1_q48_20_12_b180__p3to08_ens__h70_8515": {
        "100m_r1": 2590,
        "50m_r1": 2608,
        "200m_r1": 2607,
        "200m_r3a": 2605,
        "300m_r3a": 2606,
        "100m_25bps_r1": 2609,
        "100m_3t_r1": 2610,
        "worst_200m_25bps_3t_r3a": 2611,
    },
    "m1_q60_20_0_b180__p3to08_ens__h60_8515": {
        "100m_r1": 2600,
        "50m_r1": 2612,
        "200m_r1": 2613,
        "200m_r3a": 2614,
        "300m_r3a": 2615,
        "100m_25bps_r1": 2616,
        "100m_3t_r1": 2617,
        "worst_200m_25bps_3t_r3a": 2618,
    },
}


# ---------------------------------------------------------------------------
# CLI & Circuit-Breaker Helpers
# ---------------------------------------------------------------------------
def resolve_qsuite_bin() -> str:
    found = shutil.which("qsuite")
    if found:
        return found
    return str(Path.home() / ".local" / "bin" / "qsuite")


def default_registry_path() -> Path:
    return default_cache_root() / REGISTRY_FILENAME


def _check_lock_or_io(text: str, context: str) -> None:
    m = _LOCK_OR_IO_RE.search(text or "")
    if m:
        raise LockOrSnapshotError(
            f"CIRCUIT BREAKER [{context}] detected lock/IO error '{m.group(0)}': {text[-600:]}"
        )


def _run_qsuite_json(args: list[str], *, timeout: int = 300) -> Any:
    cmd = [resolve_qsuite_bin(), *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    combined = f"{proc.stdout}\n{proc.stderr}"
    if proc.returncode != 0:
        _check_lock_or_io(combined, " ".join(args[:4]))
        raise RuntimeError(
            f"qsuite failed (rc={proc.returncode}): {' '.join(cmd[:8])}\n"
            f"stdout={proc.stdout[-1200:]}\nstderr={proc.stderr[-1200:]}"
        )
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


# ---------------------------------------------------------------------------
# Pure Builders: G0, 17-Run Matrix, Parity Check & Red-Team Triggers
# ---------------------------------------------------------------------------
def build_g0_spec() -> dict[str, Any]:
    return {
        "key": "g0_align_bt2509",
        "block": "G0_PARITY",
        "routing_mode": 0,
        "csi800_anchor": "P3_eq",
        "csi1000_sleeve": "ignored",
        "alpha": 72089,
        "alpha_b": 72079,
        "alpha_c": 72090,
        "alpha_d": None,
        "alpha_e": None,
        "wb": 33,
        "wc": 33,
        "we": 0,
        "signals": "72089/72079/72090",
        "weights_label": "34/33/33",
        "quotas_label": "legacy_U35_b450",
        "u_sat": 35,
        "h": 70,
        "split": "85/15",
        "hold_buffer_k": 450,
        "is_baseline": False,
        "label": "G0 零误差对齐 BT#2509 (routing_mode=0)",
    }


def build_h35b_matrix_specs(f_lgbm: int) -> list[dict[str, Any]]:
    """Build exact 17-run H35b Study 24 CM3 bucket-routing matrix."""
    anchors = {
        "p3eq": ("P3_eq", 72089, 72079, 72090),
        "p3to08": ("P3_to08", 72089, 72079, 72106),
    }
    sleeves = {
        "eq": ("C1000_eq", F_CSI1000_EQ, None, 0),
        "ens": ("C1000_ens", F_CSI1000_EQ, int(f_lgbm), 50),
    }

    def _mk(
        key: str,
        block: str,
        rmode: int,
        anchor_k: str,
        sleeve_k: str,
        h: int,
        split: str,
        *,
        q8: int = 48,
        q1: int = 20,
        qs: int = 12,
        b8: int = 180,
        b1: int = 220,
        bs: int = 220,
        u_sat: int = 35,
        hold_buffer_k: int = 450,
        csi1000_tilt_bps: int = 0,
        sat_tilt_bps: int = -250,
    ) -> dict[str, Any]:
        albl, fa, fb, fc = anchors[anchor_k]
        slbl, fd, fe, we = sleeves[sleeve_k]
        sig_s = f"{fa}/{fb}/{fc}|{fd}/{fe}" if fe is not None else f"{fa}/{fb}/{fc}|{fd}"
        if rmode == 1:
            q_lbl = f"Q({q8},{q1},{qs})_b({b8},{b1},{bs})"
            eff_usat = 0 if qs == 0 else u_sat
        else:
            q_lbl = f"M2_pct_U{u_sat}_st{sat_tilt_bps}"
            eff_usat = u_sat
        return {
            "key": key,
            "block": block,
            "routing_mode": rmode,
            "csi800_anchor": albl,
            "csi1000_sleeve": slbl,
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
            "hold_buffer_800_k": b8,
            "hold_buffer_1000_k": b1,
            "hold_buffer_sat_k": bs,
            "sat_signal_mode": 0,
            "csi1000_tilt_bps": csi1000_tilt_bps,
            "sat_tilt_bps": sat_tilt_bps,
            "signals": sig_s,
            "weights_label": f"34/33/33|{100 - we}/{we}" if we > 0 else "34/33/33|100",
            "quotas_label": q_lbl,
            "u_sat": eff_usat,
            "h": h,
            "split": split,
            "hold_buffer_k": hold_buffer_k,
            "is_baseline": False,
            "label": f"{block} {albl}+{slbl} {q_lbl} h{h} {split}",
        }

    specs: list[dict[str, Any]] = [
        # Block A (6): mode=1, Q(48,20,12), buf(180,220,220)
        _mk("m1_q48_20_12_b180__p3eq_ens__h70_8515", "M1_Q48_B180", 1, "p3eq", "ens", 70, "85/15"),
        _mk("m1_q48_20_12_b180__p3eq_ens__h60_8515", "M1_Q48_B180", 1, "p3eq", "ens", 60, "85/15"),
        _mk("m1_q48_20_12_b180__p3eq_eq__h70_8515", "M1_Q48_B180", 1, "p3eq", "eq", 70, "85/15"),
        _mk("m1_q48_20_12_b180__p3eq_eq__h60_8515", "M1_Q48_B180", 1, "p3eq", "eq", 60, "85/15"),
        _mk("m1_q48_20_12_b180__p3to08_ens__h70_8515", "M1_Q48_B180", 1, "p3to08", "ens", 70, "85/15"),
        _mk("m1_q48_20_12_b180__p3to08_ens__h60_8515", "M1_Q48_B180", 1, "p3to08", "ens", 60, "85/15"),
        # Block B (2): mode=1, Q(48,20,12), buf(220,260,240) turnover control
        _mk("m1_q48_20_12_b220__p3eq_ens__h70_8515", "M1_Q48_B220", 1, "p3eq", "ens", 70, "85/15", b8=220, b1=260, bs=240),
        _mk("m1_q48_20_12_b220__p3eq_ens__h60_8515", "M1_Q48_B220", 1, "p3eq", "ens", 60, "85/15", b8=220, b1=260, bs=240),
        # Block C (2): mode=1, Q(52,20,8), buf(180,220,220)
        _mk("m1_q52_20_8_b180__p3eq_ens__h70_8515", "M1_Q52_B180", 1, "p3eq", "ens", 70, "85/15", q8=52, q1=20, qs=8),
        _mk("m1_q52_20_8_b180__p3eq_ens__h60_8515", "M1_Q52_B180", 1, "p3eq", "ens", 60, "85/15", q8=52, q1=20, qs=8),
        # Block D (4): mode=1, Pure CSI 1800 (0% Sat)
        _mk("m1_q56_24_0_b180__p3eq_ens__h70_8020", "M1_PURE1800", 1, "p3eq", "ens", 70, "80/20", q8=56, q1=24, qs=0),
        _mk("m1_q56_24_0_b180__p3eq_ens__h60_8515", "M1_PURE1800", 1, "p3eq", "ens", 60, "85/15", q8=56, q1=24, qs=0),
        _mk("m1_q60_20_0_b180__p3eq_ens__h60_8515", "M1_PURE1800", 1, "p3eq", "ens", 60, "85/15", q8=60, q1=20, qs=0),
        _mk("m1_q60_20_0_b180__p3to08_ens__h60_8515", "M1_PURE1800", 1, "p3to08", "ens", 60, "85/15", q8=60, q1=20, qs=0),
        # Block E (3): mode=2, within-pool percentile
        _mk("m2_u35__p3eq_ens__h70_8515", "M2_PCT", 2, "p3eq", "ens", 70, "85/15", u_sat=35),
        _mk("m2_u35__p3eq_ens__h60_8515", "M2_PCT", 2, "p3eq", "ens", 60, "85/15", u_sat=35),
        _mk("m2_u0__p3eq_ens__h60_8515", "M2_PCT_PURE1800", 2, "p3eq", "ens", 60, "85/15", u_sat=0),
    ]
    assert len(specs) == 17
    return specs


def build_dualpool_bt_command(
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
    tags: list[str] | None = None,
) -> list[str]:
    total_cash = capital_m * 1_000_000
    stk_ratio, fmin_bps, ftgt_bps, fmax_bps = SPLIT_CASH_BANDS[str(spec["split"])]
    stock_cash = round(total_cash * stk_ratio)
    fut_cash = total_cash - stock_cash

    cmd: list[str] = [
        resolve_qsuite_bin(),
        "backtest",
        "run",
        "--study",
        str(study),
        "--strategy",
        STRATEGY_DUALPOOL,
        "--build-id",
        str(build_id),
        "--name",
        run_name,
        "--factor",
        f"alpha={int(spec['alpha'])}",
    ]
    for slot in ("alpha_b", "alpha_c", "alpha_d", "alpha_e"):
        if spec.get(slot) is not None:
            cmd.extend(["--factor", f"{slot}={int(spec[slot])}"])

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
            "1800",
            "--json",
        ]
    )
    for t in tags or ["v2_h35b", f"rm{spec['routing_mode']}"]:
        cmd.extend(["--tag", t])

    params: dict[str, str] = {
        "alpha_b_weight_pct": str(int(spec.get("wb", 0))),
        "alpha_c_weight_pct": str(int(spec.get("wc", 0))),
        "beta_prior_shrink_pct": "25",
        "beta_window_days": "120",
        "cap_balance_mode": "NONE",
        "dd_guard_enabled": "false",
        "deadband_bps": "15",
        "enable_ih": "0",
        "enable_im": "1",
        "fut_max_share_bps": str(fmax_bps),
        "fut_min_share_bps": str(fmin_bps),
        "fut_target_share_bps": str(ftgt_bps),
        "hedge_mode": "CONSTITUENT_MATCHED",
        "hedge_ratio_pct": str(int(spec["h"])),
        "hold_buffer_k": str(int(spec.get("hold_buffer_k", 450))),
        "max_sector_pct": "20",
        "max_single_weight_bps": "300",
        "min_avg_amount_wan": "3000",
        "min_circ_cap_yi": "20",
        "pre_im_cap_mode": "0",
        "rebalance_days": "5",
        "risk_tier": "CUSTOM",
        "roll_lead_days": str(roll_lead_days),
        "roll_policy": str(roll_policy),
        "roll_split_days": str(roll_split_days),
        "routing_mode": str(int(spec["routing_mode"])),
        "satellite_max_pct": str(int(spec["u_sat"])),
        "top_k": "80",
        "vol_ortho_lambda_pct": "0",
        "vol_ortho_window": "20",
        "weight_mode": "EQUAL",
    }
    if int(spec["routing_mode"]) > 0:
        params["csi1000_slot_e_weight_pct"] = str(int(spec.get("we", 0)))
        params["sat_signal_mode"] = str(int(spec.get("sat_signal_mode", 0)))
    if int(spec["routing_mode"]) == 1:
        params["quota_800_k"] = str(int(spec["quota_800_k"]))
        params["quota_1000_k"] = str(int(spec["quota_1000_k"]))
        params["hold_buffer_800_k"] = str(int(spec["hold_buffer_800_k"]))
        params["hold_buffer_1000_k"] = str(int(spec["hold_buffer_1000_k"]))
        params["hold_buffer_sat_k"] = str(int(spec["hold_buffer_sat_k"]))
    elif int(spec["routing_mode"]) == 2:
        params["csi1000_tilt_bps"] = str(int(spec.get("csi1000_tilt_bps", 0)))
        params["sat_tilt_bps"] = str(int(spec.get("sat_tilt_bps", -250)))
    for k, v in sorted(params.items()):
        cmd.extend(["--param", f"{k}={v}"])
    return cmd


def check_g0_strict_zero_parity(
    g0_exp: dict[str, Any],
    base_exp: dict[str, Any],
    *,
    tol_bps: float = 1e-6,
    tol_yuan: float = 1e-6,
) -> dict[str, Any]:
    """Assert strict `0.0000 bps` CAGR/MaxDD & `0.0000 yuan` equity/cash parity vs BT#2509."""
    gm = g0_exp["summary"]["metrics"]
    bm = base_exp["summary"]["metrics"]
    cagr_diff_bps = abs(float(gm["cagr"]) - float(bm["cagr"])) * 1e4
    mdd_diff_bps = abs(float(gm["max_drawdown"]) - float(bm["max_drawdown"])) * 1e4
    g_eq = float(g0_exp["summary"]["final_equity"])
    b_eq = float(base_exp["summary"]["final_equity"])
    final_eq_diff_yuan = abs(g_eq - b_eq)

    gc = g0_exp["equity_curve"]
    bc = base_exp["equity_curve"]
    assert len(gc) == len(bc), f"Curve length mismatch: {len(gc)} vs {len(bc)}"
    max_daily_eq_diff = 0.0
    max_daily_cash_diff = 0.0
    for gr, br in zip(gc, bc, strict=True):
        assert str(gr["trade_date"])[:10] == str(br["trade_date"])[:10]
        max_daily_eq_diff = max(max_daily_eq_diff, abs(float(gr["total_equity"]) - float(br["total_equity"])))
        max_daily_cash_diff = max(max_daily_cash_diff, abs(float(gr["cash"]) - float(br["cash"])))

    g_fills = int(gm.get("total_fills", 0))
    b_fills = int(bm.get("total_fills", 0))
    passed = (
        cagr_diff_bps <= tol_bps
        and mdd_diff_bps <= tol_bps
        and final_eq_diff_yuan <= tol_yuan
        and max_daily_eq_diff <= tol_yuan
        and max_daily_cash_diff <= tol_yuan
        and g_fills == b_fills
    )
    return {
        "passed": passed,
        "g0_bt": int(g0_exp["summary"]["id"]),
        "base_bt": int(base_exp["summary"]["id"]),
        "days": len(gc),
        "g0_cagr_pct": round(float(gm["cagr"]) * 100.0, 6),
        "base_cagr_pct": round(float(bm["cagr"]) * 100.0, 6),
        "cagr_diff_bps": round(cagr_diff_bps, 8),
        "g0_mdd_pct": round(float(gm["max_drawdown"]) * 100.0, 6),
        "base_mdd_pct": round(float(bm["max_drawdown"]) * 100.0, 6),
        "mdd_diff_bps": round(mdd_diff_bps, 8),
        "final_eq_diff_yuan": round(final_eq_diff_yuan, 8),
        "max_daily_eq_diff_yuan": round(max_daily_eq_diff, 8),
        "max_daily_cash_diff_yuan": round(max_daily_cash_diff, 8),
        "g0_total_fills": g_fills,
        "base_total_fills": b_fills,
    }


def evaluate_h35b_redteam_trigger(row: dict[str, Any]) -> dict[str, Any]:
    """Check H35b conditional 8-cell Red-Team trigger thresholds."""
    if row.get("is_baseline") or row.get("block") == "G0_PARITY":
        return {"triggered": False, "reasons": []}
    fm = row["full"]
    cagr = float(fm["cagr_pct"])
    mdd = float(fm["mdd_pct"])
    shp = float(fm["sharpe"])
    pos_ok = fm["pos_years"] == "6/6"
    stk_to = float(row["stock_ann_to"]) if row.get("stock_ann_to") is not None else 999.0
    is_pure1800 = int(row["u_sat"]) == 0
    reasons: list[str] = []
    if cagr > 14.11 and mdd <= 8.00:
        reasons.append("cagr_gt_1411_mdd_le_800")
    if cagr >= 14.95 and mdd <= 9.30:
        reasons.append("cagr_ge_1495_mdd_le_930")
    if shp >= 1.21:
        reasons.append("sharpe_ge_121")
    if stk_to <= 5.5 and cagr >= 13.85:
        reasons.append("low_to_le_55x_cagr_ge_1385")
    if is_pure1800 and cagr >= 10.50 and pos_ok:
        reasons.append("pure1800_ge_1050_6of6")
    return {"triggered": bool(reasons), "reasons": reasons}


def select_h35b_redteam_candidates(rows: list[dict[str, Any]], max_candidates: int = 2) -> list[str]:
    triggered = [r for r in rows if r["redteam_trigger"]["triggered"]]
    if not triggered:
        return []
    overall = max(
        triggered,
        key=lambda r: (float(r["full"]["sharpe"]), float(r["full"]["cagr_pct"]), -float(r["full"]["mdd_pct"])),
    )
    out = [str(overall["key"])]
    pure1800 = [r for r in triggered if int(r["u_sat"]) == 0 and "pure1800_ge_1050_6of6" in r["redteam_trigger"]["reasons"]]
    if pure1800 and len(out) < max_candidates:
        best_p = max(
            pure1800,
            key=lambda r: (float(r["full"]["cagr_pct"]), float(r["full"]["sharpe"]), -float(r["full"]["mdd_pct"])),
        )
        if str(best_p["key"]) not in out:
            out.append(str(best_p["key"]))
    for r in sorted(
        triggered,
        key=lambda r: (float(r["full"]["cagr_pct"]), float(r["full"]["sharpe"]), -float(r["full"]["mdd_pct"])),
        reverse=True,
    ):
        if len(out) >= max_candidates:
            break
        if str(r["key"]) not in out:
            out.append(str(r["key"]))
    return out[:max_candidates]


def build_h35b_redteam_jobs(
    study: int,
    rt_key: str,
    spec: dict[str, Any],
    center_bt: int,
    *,
    build_id: int = FROZEN_BUILD_ID_DUALPOOL,
) -> tuple[list[tuple[str, list[str]]], dict[str, int]]:
    cell_defs = [
        ("50m_r1", 50, 15, 1, "FIXED_D_MINUS", 5, 3),
        ("200m_r1", 200, 15, 1, "FIXED_D_MINUS", 5, 3),
        ("200m_r3a", 200, 15, 1, "STAGGERED", 4, 3),
        ("300m_r3a", 300, 15, 1, "STAGGERED", 4, 3),
        ("100m_25bps_r1", 100, 25, 1, "FIXED_D_MINUS", 5, 3),
        ("100m_3t_r1", 100, 15, 3, "FIXED_D_MINUS", 5, 3),
        ("worst_200m_25bps_3t_r3a", 200, 25, 3, "STAGGERED", 4, 3),
    ]
    jobs = [
        (
            f"{rt_key}__{cname}",
            build_dualpool_bt_command(
                study=study,
                spec=spec,
                run_name=f"h35b_rt_{rt_key}_{cname}",
                build_id=build_id,
                capital_m=cap_m,
                slippage_bps=sbps,
                future_slippage_ticks=fticks,
                roll_policy=rpol,
                roll_lead_days=rlead,
                roll_split_days=rsplit,
                tags=["v2_h35b_rt", rt_key, cname],
            ),
        )
        for cname, cap_m, sbps, fticks, rpol, rlead, rsplit in cell_defs
    ]
    return jobs, {"100m_r1": center_bt}


def parse_dualpool_routing_log(log_text: str) -> dict[str, Any] | None:
    for line in log_text.splitlines():
        if "v2_dualpool_routing:" in line:
            m = re.search(
                r"mode=(\d+),\s*days=(\d+),\s*s1000_fallbacks=(\d+),\s*"
                r"mean_sel_800=([0-9.]+),\s*mean_sel_1000=([0-9.]+),\s*mean_sel_sat=([0-9.]+)",
                line,
            )
            if m:
                return {
                    "mode": int(m.group(1)),
                    "days": int(m.group(2)),
                    "s1000_fallbacks": int(m.group(3)),
                    "mean_sel_800": float(m.group(4)),
                    "mean_sel_1000": float(m.group(5)),
                    "mean_sel_sat": float(m.group(6)),
                }
    return None


# ---------------------------------------------------------------------------
# Live Runners
# ---------------------------------------------------------------------------
def _submit_bt_batch_checked(
    *,
    jobs: list[tuple[str, list[str]]],
    study: int,
    registry_path: Path,
    reg_bucket: str,
    max_workers: int = 4,
) -> dict[str, int]:
    reg = load_registry(registry_path)
    out: dict[str, int] = {k: int(v) for k, v in (reg.get(reg_bucket) or {}).items()}
    pending = [(k, cmd) for k, cmd in jobs if k not in out]
    if not pending:
        return out

    def _run_one(item: tuple[str, list[str]]) -> tuple[str, int, str]:
        k, cmd = item
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1900, check=False)
        comb = f"{proc.stdout}\n{proc.stderr}"
        if proc.returncode != 0:
            _check_lock_or_io(comb, f"backtest {k}")
            raise LockOrSnapshotError(f"backtest {k} failed (rc={proc.returncode}): {comb[-600:]}")
        payload = json.loads(proc.stdout)
        rid = int((payload.get("summary") or payload)["id"])
        tid = payload.get("task_id") or (payload.get("summary") or {}).get("task_id")
        show = fetch_show(rid, study)
        dl = str(show["summary"].get("data_latest_date") or "")
        if dl != EXPECTED_DATA_LATEST_DATE:
            raise LockOrSnapshotError(
                f"BT#{rid} ({k}) data_latest_date={dl!r} != {EXPECTED_DATA_LATEST_DATE!r}"
            )
        snap = verify_task_snapshot(tid)
        return k, rid, snap["manifest_id"]

    lock = threading.Lock()
    workers = min(max_workers, 4, len(pending))
    print(f"[bt S{study}] Submitting {len(pending)} runs into '{reg_bucket}' (conc={workers})...", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_run_one, item): item[0] for item in pending}
        for fut in concurrent.futures.as_completed(futs):
            k, rid, mid = fut.result()
            with lock:
                out[k] = rid
                reg[reg_bucket] = out
                save_registry(registry_path, reg)
            print(f"[bt S{study}] OK {k} -> BT#{rid} (manifest={mid[:12]}...)", flush=True)
    return out


def run_stage1_combine(registry_path: Path) -> dict[str, Any]:
    validate_study_guard_payload(fetch_study_json(STUDY_24_ID), STUDY_24_ID)
    clist = _run_qsuite_json(["combine", "list", "--study", str(STUDY_24_ID), "--json"])
    items = clist if isinstance(clist, list) else clist.get("items") or []
    cp = next((x for x in items if x.get("target_name") == S24_LGBM_NAME and x.get("status") == "completed"), None)
    if cp is None:
        ov = {
            "label_horizon": 5,
            "signal_ema_halflife": 5.0,
            "post_neutralize": {
                "controls": "sector_size",
                "lookback_days": 60,
                "strength": 0.5,
                "style": "vol",
            },
            "lgbm": dict(LGBM_BASE_PARAMS),
        }
        cp = _run_qsuite_json(
            [
                "combine",
                "run",
                "--study",
                str(STUDY_24_ID),
                "--factor-set",
                str(FS_145_ID),
                "--model-type",
                "lgbm",
                "--name",
                S24_LGBM_NAME,
                "--overrides",
                json.dumps(ov, separators=(",", ":")),
                "--wait",
                "--wait-timeout-secs",
                "1800",
                "--json",
            ],
            timeout=1900,
        )
    if cp.get("status") != "completed":
        raise LockOrSnapshotError(f"Combine {S24_LGBM_NAME} status={cp.get('status')}")
    if cp.get("task_id"):
        verify_task_snapshot(cp["task_id"])
    fid = int(cp["result_factor_id"])
    fp = _run_qsuite_json(["factor", "show", str(fid), "--study", str(STUDY_24_ID), "--json"])
    ev = fp.get("eval") or {}
    if str(ev.get("universe") or "") != "all-stock":
        raise LockOrSnapshotError(f"universe mismatch: {ev.get('universe')!r}")
    if abs(float(ev.get("fee_bps", -1.0)) - EXPECTED_FEE_BPS) > 1e-9:
        raise LockOrSnapshotError(f"fee_bps mismatch: {ev.get('fee_bps')!r}")
    if str(ev.get("data_latest_date") or "") != EXPECTED_DATA_LATEST_DATE:
        raise LockOrSnapshotError(f"data_latest_date mismatch: {ev.get('data_latest_date')!r}")
    reg = load_registry(registry_path)
    reg["s24_lgbm_combine_id"] = int(cp["id"])
    reg["s24_lgbm_factor_id"] = fid
    save_registry(registry_path, reg)
    print(f"[stage1] OK {S24_LGBM_NAME} -> C#{cp['id']} / F#{fid}", flush=True)
    return cp


def run_stage2_g0(registry_path: Path, export_base: Path, build_id: int) -> dict[str, Any]:
    g0_spec = build_g0_spec()
    jobs = [(g0_spec["key"], build_dualpool_bt_command(study=STUDY_24_ID, spec=g0_spec, run_name="h35b_g0_align_bt2509", build_id=build_id, tags=["v2_h35b", "g0"]))]
    res = _submit_bt_batch_checked(jobs=jobs, study=STUDY_24_ID, registry_path=registry_path, reg_bucket="g0_bt_ids", max_workers=1)
    g0_bt = int(res[g0_spec["key"]])
    g0_exp, _ = load_export_bundle(g0_bt, STUDY_24_ID, export_base)
    base_exp, _ = load_export_bundle(2509, STUDY_24_ID, export_base)
    parity = check_g0_strict_zero_parity(g0_exp, base_exp)
    print(f"[stage2-g0] parity={json.dumps(parity)}", flush=True)
    if not parity["passed"]:
        raise AssertionError(f"G0 ZERO-ERROR PARITY FAILED: {parity}")
    return parity


def run_stage3_matrix(registry_path: Path, export_base: Path, build_id: int) -> dict[str, int]:
    reg = load_registry(registry_path)
    g0_bt = FROZEN_G0_BT_ID or int((reg.get("g0_bt_ids") or {})["g0_align_bt2509"])
    g0_exp, _ = load_export_bundle(g0_bt, STUDY_24_ID, export_base)
    base_exp, _ = load_export_bundle(2509, STUDY_24_ID, export_base)
    parity = check_g0_strict_zero_parity(g0_exp, base_exp)
    if not parity["passed"]:
        raise AssertionError(f"Refusing to run Stage 3 matrix without G0 parity PASS: {parity}")
    f_lgbm = FROZEN_S24_LGBM_FACTOR_ID or int(reg["s24_lgbm_factor_id"])
    specs = build_h35b_matrix_specs(f_lgbm)
    jobs = [
        (
            sp["key"],
            build_dualpool_bt_command(
                study=STUDY_24_ID,
                spec=sp,
                run_name=f"h35b_{sp['key']}",
                build_id=build_id,
                tags=["v2_h35b", sp["block"].lower()],
            ),
        )
        for sp in specs
    ]
    return _submit_bt_batch_checked(jobs=jobs, study=STUDY_24_ID, registry_path=registry_path, reg_bucket="matrix_bt_ids", max_workers=4)


# ---------------------------------------------------------------------------
# Summarizer & Full Offline-Reproducible Analyzer
# ---------------------------------------------------------------------------
def _summarize_run(
    bt_id: int,
    spec: dict[str, Any],
    study: int,
    export_base: Path,
    idx_df: pd.DataFrame,
    pit_df: pd.DataFrame,
    pit_source: str,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    rec = extract_run_record(bt_id, study)
    rec["pnl_identity"] = compute_exact_pnl_identity(rec, None, study)
    assert_pnl_identity_closed(rec["pnl_identity"], bt_id)
    show = fetch_show(bt_id, study)
    dl = str(show["summary"].get("data_latest_date") or "")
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

    ec = exp["equity_curve"]
    mf = show["summary"]["metrics"]
    full_calc = compute_window_metrics_from_curve(ec, start=IN_SAMPLE_START_DATE, end=IN_SAMPLE_MAX_DATE)
    yearly = {str(yr["year"]): round(float(yr["total_return"]) * 100.0, 2) for yr in mf.get("yearly", [])}
    pos_y = sum(1 for v in yearly.values() if v > 0.0)
    rs = mf.get("reject_stats") or {}

    row: dict[str, Any] = {
        "key": spec["key"],
        "bt": int(bt_id),
        "study_id": int(study),
        "block": spec.get("block", ""),
        "routing_mode": int(spec.get("routing_mode", -1)),
        "csi800_anchor": spec.get("csi800_anchor", ""),
        "csi1000_sleeve": spec.get("csi1000_sleeve", ""),
        "signals": spec["signals"],
        "weights_label": spec["weights_label"],
        "quotas_label": spec.get("quotas_label", ""),
        "u_sat": int(spec["u_sat"]),
        "h": int(spec["h"]),
        "split": spec["split"],
        "is_baseline": bool(spec.get("is_baseline")),
        "label": spec["label"],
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
        "data_latest_date_verified": dl == EXPECTED_DATA_LATEST_DATE,
        "stock_ann_to": rec["telemetry"].get("stock_ann_to"),
        "fut_ann_to": rec["telemetry"].get("fut_ann_to"),
        "pnl_identity_err_wan": (
            round(float(rec["pnl_identity"]["identity_err_wan"]), 4)
            if rec["pnl_identity"].get("identity_err_wan") is not None
            else None
        ),
        "drag_full": drag_full,
        "drag_im_era": drag_im,
        "routing_diag": routing_diag,
        "parsed_4fut": parsed_4fut,
    }
    row["redteam_trigger"] = evaluate_h35b_redteam_trigger(row)

    five_b = compute_five_bucket_attribution(bt_id, exp, pos, rec, pit_df, pit_source, ledger_df, parsed_4fut)
    for bkey in ("50", "300_ex50", "500", "1000", "other"):
        im_b = next((b for b in five_b["im_era"]["buckets"] if b["bucket"] == bkey), None)
        row[f"b_{bkey}_im_cagr_pct"] = im_b["standalone_cagr_pct"] if im_b else None
        row[f"b_{bkey}_im_weight_pct"] = im_b["mean_weight_pct"] if im_b else None
    row["five_bucket_closure_err_wan"] = five_b["closure_err_wan"]
    return row, pr254, five_b


def run_stage3_redteam(registry_path: Path, export_base: Path, build_id: int) -> list[str]:
    reg = load_registry(registry_path)
    idx_df = load_or_fetch_4_index_bars(STUDY_24_ID)
    pit_df, pit_source = load_or_build_pit_5bucket_constituents()
    f_lgbm = FROZEN_S24_LGBM_FACTOR_ID or int(reg["s24_lgbm_factor_id"])
    specs = build_h35b_matrix_specs(f_lgbm)
    spec_map = {s["key"]: s for s in specs}
    bt_map = {k: int(v) for k, v in (FROZEN_MATRIX_BT_IDS or reg.get("matrix_bt_ids") or {}).items()}
    rows = []
    for sp in specs:
        if sp["key"] in bt_map:
            r, _, _ = _summarize_run(bt_map[sp["key"]], sp, STUDY_24_ID, export_base, idx_df, pit_df, pit_source)
            rows.append(r)
    selected = select_h35b_redteam_candidates(rows, max_candidates=2)
    print(f"[stage3-redteam] Triggered & selected: {selected}", flush=True)
    if not selected:
        return []
    all_jobs: list[tuple[str, list[str]]] = []
    for rk in selected:
        jobs, _ = build_h35b_redteam_jobs(STUDY_24_ID, rk, spec_map[rk], bt_map[rk], build_id=build_id)
        all_jobs.extend(jobs)
    _submit_bt_batch_checked(jobs=all_jobs, study=STUDY_24_ID, registry_path=registry_path, reg_bucket="redteam_flat", max_workers=4)
    reg = load_registry(registry_path)
    reg["redteam_selected"] = selected
    save_registry(registry_path, reg)
    return selected


def run_analysis(*, registry_path: Path, export_base: Path, out_json: Path) -> dict[str, Any]:
    reg = load_registry(registry_path)
    guards = {
        "study_24": validate_study_guard_payload(fetch_study_json(STUDY_24_ID), STUDY_24_ID),
        "study_26": validate_study_guard_payload(fetch_study_json(STUDY_26_ID), STUDY_26_ID),
        "study_27": validate_study_guard_payload(fetch_study_json(STUDY_27_ID), STUDY_27_ID),
    }

    strat_show = _run_qsuite_json(["strategy", "show", STRATEGY_DUALPOOL, "--json"])
    strat_id = FROZEN_STRATEGY_ID_DUALPOOL or int((strat_show.get("strategy") or strat_show)["id"])
    build_id = FROZEN_BUILD_ID_DUALPOOL

    lgbm_cid = FROZEN_S24_LGBM_COMBINE_ID or int(reg["s24_lgbm_combine_id"])
    lgbm_fid = FROZEN_S24_LGBM_FACTOR_ID or int(reg["s24_lgbm_factor_id"])
    cp = _run_qsuite_json(["combine", "show", "--study", str(STUDY_24_ID), str(lgbm_cid), "--json"])
    fp = _run_qsuite_json(["factor", "show", str(lgbm_fid), "--study", str(STUDY_24_ID), "--json"])
    lgbm_rec = extract_sanitized_combine_record(
        key=S24_LGBM_NAME,
        model_type="lgbm",
        signal_ema_halflife=5.0,
        combine_payload=cp,
        factor_payload=fp,
    )

    idx_df = load_or_fetch_4_index_bars(STUDY_24_ID)
    pit_df, pit_source = load_or_build_pit_5bucket_constituents()

    g0_bt = FROZEN_G0_BT_ID or int((reg.get("g0_bt_ids") or {})["g0_align_bt2509"])
    g0_exp, _ = load_export_bundle(g0_bt, STUDY_24_ID, export_base)
    base_exp, _ = load_export_bundle(2509, STUDY_24_ID, export_base)
    g0_parity = check_g0_strict_zero_parity(g0_exp, base_exp)
    if not g0_parity["passed"]:
        raise AssertionError(f"G0 parity failed in analyze: {g0_parity}")

    g0_row, g0_pr254, g0_five = _summarize_run(g0_bt, build_g0_spec(), STUDY_24_ID, export_base, idx_df, pit_df, pit_source)

    baselines, base_pr254, base_five = [], [], []
    for bsp in H34_BASELINE_SPECS:
        r, pr, fb = _summarize_run(int(bsp["bt"]), bsp, STUDY_24_ID, export_base, idx_df, pit_df, pit_source)
        baselines.append(r)
        base_pr254.append(pr)
        base_five.append(fb)

    specs = build_h35b_matrix_specs(lgbm_fid)
    spec_map = {s["key"]: s for s in specs}
    bt_map = {k: int(v) for k, v in (FROZEN_MATRIX_BT_IDS or reg.get("matrix_bt_ids") or {}).items()}
    matrix_rows, matrix_pr254, matrix_five = [], [], []
    for sp in specs:
        r, pr, fb = _summarize_run(int(bt_map[sp["key"]]), sp, STUDY_24_ID, export_base, idx_df, pit_df, pit_source)
        matrix_rows.append(r)
        matrix_pr254.append(pr)
        matrix_five.append(fb)

    # Red-Team grids
    rt_grids: dict[str, dict[str, int]] = {k: dict(v) for k, v in FROZEN_REDTEAM_GRIDS.items()}
    for flat_k, rid in (reg.get("redteam_flat") or {}).items():
        rk, cell = flat_k.rsplit("__", 1)
        rt_grids.setdefault(rk, {})[cell] = int(rid)
    for rk, grid in rt_grids.items():
        if "100m_r1" not in grid and rk in bt_map:
            grid["100m_r1"] = int(bt_map[rk])

    rt_results: dict[str, Any] = {}
    rt_pr254: list[dict[str, Any]] = []
    for rk, grid in sorted(rt_grids.items()):
        if not all(c in grid for c in REDTEAM_CELL_ORDER):
            continue
        sp = spec_map[rk]
        cell_rows: dict[str, dict[str, Any]] = {}
        for cell in REDTEAM_CELL_ORDER:
            rr, pr, _ = _summarize_run(int(grid[cell]), sp, STUDY_24_ID, export_base, idx_df, pit_df, pit_source)
            cell_rows[cell] = rr
            rt_pr254.append(pr)
        gates = evaluate_4fut_redteam_gates(cell_rows)
        # Include RT-G7 (PR #254 closure across all 8 cells)
        g7_pass = all(
            p["status"] == "PASS"
            for p in rt_pr254[-len(REDTEAM_CELL_ORDER) :]
        )
        gates["gates"]["RT-G7"] = {"pass": g7_pass, "cells_checked": len(REDTEAM_CELL_ORDER)}
        pass_cnt = sum(1 for g in gates["gates"].values() if g["pass"])
        gates["passed_gates"] = f"{pass_cnt}/{len(gates['gates'])}"
        rt_results[rk] = {
            "center_bt": int(grid["100m_r1"]),
            "score": f"{pass_cnt}/8",
            "pass_count": pass_cnt,
            "gates": gates,
            "cells": cell_rows,
        }

    all_pr254 = [g0_pr254, *matrix_pr254, *base_pr254, *rt_pr254]
    snapshot: dict[str, Any] = {
        "experiment": "H35b",
        "strategy_dualpool": {
            "id": strat_id,
            "name": STRATEGY_DUALPOOL,
            "version": STRATEGY_DUALPOOL_VERSION,
            "build_id": build_id,
        },
        "data_latest_date_verified": True,
        "manifest_id": EXPECTED_MANIFEST_ID,
        "historical_industry_note": "行业历史时点口径待核（沿用既有标注，暂不改造底层历史行业表）",
        "blind_state_guards": guards,
        "stage1_s24_lgbm": lgbm_rec,
        "stage1_max_circ_cap_yi_skipped_reason": MAX_CIRC_CAP_DRYRUN_EVIDENCE,
        "g0_parity": g0_parity,
        "g0_run": g0_row,
        "g0_five_bucket": g0_five,
        "baselines_and_h35a_refs": baselines,
        "baselines_five_bucket": base_five,
        "matrix_runs": matrix_rows,
        "matrix_five_bucket": matrix_five,
        "pr254_records": all_pr254,
        "pr254_summary": {
            "total": len(all_pr254),
            "passed": sum(1 for p in all_pr254 if p["status"] == "PASS"),
            "max_prod_diff_yuan": round(max(max(p["max_diff_by_prod_yuan"].values()) for p in all_pr254), 6),
        },
        "redteam_status": "COMPLETED" if rt_results else "NOT_TRIGGERED",
        "redteam_triggered_candidates": [r["key"] for r in matrix_rows if r["redteam_trigger"]["triggered"]],
        "redteam_results": rt_results,
        "pit_source": pit_source,
    }
    assert_no_forbidden_keys_or_oos(snapshot)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[analyze] Wrote sanitized snapshot -> {out_json}", flush=True)
    return snapshot


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Ridgeford v2 H35b runner & offline analyzer")
    ap.add_argument("--build-id", type=int, default=FROZEN_BUILD_ID_DUALPOOL)
    ap.add_argument("--registry", type=Path, default=None)
    ap.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    ap.add_argument("--stage1-combine", action="store_true")
    ap.add_argument("--stage2-g0", action="store_true")
    ap.add_argument("--stage3-matrix", action="store_true")
    ap.add_argument("--stage3-redteam", action="store_true")
    ap.add_argument("--analyze", action="store_true")
    ap.add_argument(
        "--out-json",
        type=Path,
        default=Path("docs/experiments/v2-h35b-dualpool-bucket-routing-cm3-results.json"),
    )
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    reg_path = args.registry or default_registry_path()
    if args.stage1_combine:
        run_stage1_combine(reg_path)
    if args.stage2_g0:
        run_stage2_g0(reg_path, args.export_base, args.build_id)
    if args.stage3_matrix:
        run_stage3_matrix(reg_path, args.export_base, args.build_id)
    if args.stage3_redteam:
        run_stage3_redteam(reg_path, args.export_base, args.build_id)
    if args.analyze:
        run_analysis(registry_path=reg_path, export_base=args.export_base, out_json=args.out_json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
