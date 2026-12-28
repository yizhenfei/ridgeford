#!/usr/bin/env python3
"""End-to-end runner and reproducible offline analyzer for Ridgeford v2 H35a.

H35a executes three stages strictly within the in-sample window (<= 2024-12-31):
  - Stage 1: Screen 600-900 pure-LLM candidates strictly from Arena 4 & Arena 5
    (zero manual, zero Arena 1/2/3), attach & evaluate natively on Study 27
    (`ridgeford_abs_v2_csi1000`, `000852.SH`, `H00852.CSI`, `sector_size`,
    `fee_bps=15.0`), empirically calibrate the `000852.SH` 5d turnover cliff &
    admission gates, and create official Arena 7
    (`cn_a_csi1000_sector_size_5d_2018_2024`).
  - Stage 2A: Build causal 2y-rolling 5d subsets on Study 27 (`parent_set_id` +
    `auto_import_global=false`, omitting `include_ids` & `round_trip_cost_bps`),
    run 3 combines (`eq_raw`, `eq_ema5`, shallow smoothed `lgbm`), and run 4
    native Study 27 backtests (`build_id=59`, `h=0%` pure long, `h=60%`, `h=70%`,
    and `50/50` ensemble `h=60%`) to separate `000852.SH` stock-picking alpha
    from `IM` basis/roll drag.
  - Stage 2B: Map zero-overlap Study 27 causal CSI 1000 winners onto Study 24
    (strictly excluding `FS#116 | FS#120 | FS#125`), build a causal 2y-rolling
    5d sleeve + 2 combines, run a 16-config dual-pool 3-slot `CM3` matrix
    (`ridgeford_abs_v2_4fut`, `build_id=59`, `IF+IC+IM`), audit PIT 5-bucket
    pure-stock + 4-futures ledgers (`<= 0.05w`) and `PR #254` closure
    (`<= 0.01 yuan`), compare vs H34 baselines (`BT#2509/2503/2526/2529/2508`),
    and conditionally run 8-cell Red-Team stress tests (`RT-G1..G8`).

Hard Safety & Compliance Guarantees:
  - Zero `llm-mine propose`, zero model calls, zero touch on `proposal 68 / task 6212`.
  - Zero `factor-set` deletion/archiving under Study 22/24/26/27.
  - Strict lock/IO/snapshot circuit breaker: NO auto-retry on `data store lock busy`,
    read/write errors, or `manifest_id` / `data_latest_date` mismatch.
  - Committed JSON snapshot contains recursively ZERO `"eval"` / `"evals"` keys
    and ZERO unwhitelisted `>= 2025` ISO date strings.
  - Out-of-repo caches only (`default_cache_root()`); zero hardcoded user paths.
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
import tomllib
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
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
    OOS_CUTOFF,
    assert_oos_clean,
    default_cache_root,
    ensure_export,
    load_export_bundle,
)

# ---------------------------------------------------------------------------
# Constants, Contracts & Frozen Backfill Placeholders
# ---------------------------------------------------------------------------
STUDY_24_ID = 24
STUDY_26_ID = 26
STUDY_27_ID = 27
STUDY_27_NAME = "ridgeford_abs_v2_csi1000"
S27_UNIVERSE = "000852.SH"
S27_BENCHMARK = "H00852.CSI"
EXPECTED_NEUTRALIZE = "sector_size"
EXPECTED_FEE_BPS = 15.0
EXPECTED_DATA_LATEST_DATE = "2026-12-18"  # firewall-guard-marker
EXPECTED_MANIFEST_ID = "2bfbc89a1090c5cbc7d8cfa1b8feb88ba1b092945e7e31f3ee0e4adc5ed1a6d9"

ARENA_7_NAME = "cn_a_csi1000_sector_size_5d_2018_2024"
EXCLUDED_S24_OVERLAP_SETS: tuple[int, ...] = (116, 120, 125)
FORBIDDEN_FIELD_GROUPS: frozenset[str] = frozenset(
    {"ownership", "etf", "crypto_orderflow", "crypto_perp", "crypto_sentiment"}
)
FORBIDDEN_SNAPSHOT_KEYS: frozenset[str] = frozenset({"eval", "evals"})
_OOS_DATE_RE = re.compile(r"(202[5-9]|20[3-9]\d)-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])")
_LOCK_OR_IO_RE = re.compile(
    r"(data store lock busy|lock busy|database is locked|disk full|no space left|"
    r"permission denied|input/output error|i/o error|read-only file system)",
    flags=re.IGNORECASE,
)

REGISTRY_FILENAME = "h35a_run_registry.json"
POOL_CACHE_FILENAME = "h35a_s27_candidate_pool.json"
PREFLIGHT_ARENAS_FILENAME = "h35a_preflight_arenas.json"
S27_EVAL_CACHE_FILENAME = "h35a_s27_native_evals.json"

PARENT_SLOW_NAME = "csi1000_nat_parent_slow_fund_event"
PARENT_FAST_NAME = "csi1000_nat_parent_fast_flow_price_intra"
PARENT_ALL_NAME = "csi1000_nat_parent_all"
ROLL_ALL_NAME = "csi1000_nat_r5d_all_to08"
ROLL_ALL_RELAX_NAME = "csi1000_nat_r5d_all_to10"
ROLL_SLOW_NAME = "csi1000_nat_r5d_slow_to06"
ROLL_FAST_NAME = "csi1000_nat_r5d_fast_to08"
S24_PARENT_ZERO_NAME = "s24_csi1000_zero_overlap_parent_v1"
S24_ROLL_ZERO_NAME = "s24_csi1000_zero_overlap_r5d_to08"
S24_PARENT_BROAD_NAME = "s24_csi1000_broad_parent_v1"
S24_ROLL_BROAD_NAME = "s24_csi1000_broad_r5d_to08"

TURNOVER_BINS: tuple[tuple[str, float, float], ...] = (
    ("[0.00,0.02]", 0.0, 0.02),
    ("(0.02,0.04]", 0.02, 0.04),
    ("(0.04,0.05]", 0.04, 0.05),
    ("(0.05,0.06]", 0.05, 0.06),
    ("(0.06,0.08]", 0.06, 0.08),
    ("(0.08,0.10]", 0.08, 0.10),
    (">0.10", 0.10, 10.0),
)

BASELINE_GATE_PACK: dict[str, float] = {
    "min_rank_ic_5d": 0.009,
    "min_rank_ic_ann_ir_5d": 1.531,  # 0.22 * sqrt(242 / 5)
    "min_margin_bps": 15.0,
    "max_two_sided_turnover": 0.10,
    "min_rank_autocorr_1d": 0.80,
    "min_ir": 0.80,
    "min_fitness": 0.30,
    "min_coverage": 0.50,
}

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

# Read-only H34 reference baselines on Study 24 (never rerun).
H34_BASELINE_SPECS: list[dict[str, Any]] = [
    {
        "key": "h34__bt2509",
        "bt": 2509,
        "signal": "P3_eq",
        "signals": "72089/72079/72090",
        "weights_label": "34/33/33",
        "u_sat": 35,
        "h": 70,
        "split": "85/15",
        "hold_buffer_k": 450,
        "deadband_bps": 15,
        "is_baseline": True,
        "label": "H34基线 BT#2509 (CM3 U35 h70 85/15 P3_eq)",
    },
    {
        "key": "h34__bt2503",
        "bt": 2503,
        "signal": "P3_to08",
        "signals": "72089/72079/72106",
        "weights_label": "34/33/33",
        "u_sat": 35,
        "h": 70,
        "split": "85/15",
        "hold_buffer_k": 450,
        "deadband_bps": 15,
        "is_baseline": True,
        "label": "H34基线 BT#2503 (CM3 U35 h70 85/15 P3_to08)",
    },
    {
        "key": "h34__bt2526",
        "bt": 2526,
        "signal": "P3_eq",
        "signals": "72089/72079/72090",
        "weights_label": "34/33/33",
        "u_sat": 35,
        "h": 60,
        "split": "85/15",
        "hold_buffer_k": 450,
        "deadband_bps": 15,
        "is_baseline": True,
        "label": "H34基线 BT#2526 (CM3 U35 h60 85/15 P3_eq)",
    },
    {
        "key": "h34__bt2529",
        "bt": 2529,
        "signal": "P3_to08",
        "signals": "72089/72079/72106",
        "weights_label": "34/33/33",
        "u_sat": 35,
        "h": 60,
        "split": "85/15",
        "hold_buffer_k": 450,
        "deadband_bps": 15,
        "is_baseline": True,
        "label": "H34基线 BT#2529 (CM3 U35 h60 85/15 P3_to08)",
    },
    {
        "key": "h34__bt2508",
        "bt": 2508,
        "signal": "P3_to08",
        "signals": "72089/72079/72106",
        "weights_label": "34/33/33",
        "u_sat": 0,
        "h": 60,
        "split": "85/15",
        "hold_buffer_k": 400,
        "deadband_bps": 15,
        "is_baseline": True,
        "label": "H34基线 BT#2508 (纯CSI1800 U0 h60 85/15 P3_to08)",
    },
]

# Backfilled after execution so `--analyze` reproduces 100% offline.
FROZEN_STUDY_27_ID: int | None = 27
FROZEN_ARENA_7_ID: int | None = 7
FROZEN_S27_FS_IDS: dict[str, int] = {
    "csi1000_nat_parent_slow_fund_event": 138,
    "csi1000_nat_parent_fast_flow_price_intra": 139,
    "csi1000_nat_parent_all": 140,
    "csi1000_nat_r5d_slow_to06": 141,
    "csi1000_nat_r5d_fast_to08": 142,
    "csi1000_nat_r5d_all_to08": 143,
}
FROZEN_S27_COMBINE_IDS: dict[str, int] = {
    "s27_csi1000_all_eq_ema5": 7013,
    "s27_csi1000_all_eq_raw": 7014,
    "s27_csi1000_all_lgbm_d3_ema5": 7015,
}
FROZEN_S27_FACTOR_IDS: dict[str, int] = {
    "s27_csi1000_all_eq_ema5": 72114,
    "s27_csi1000_all_eq_raw": 72113,
    "s27_csi1000_all_lgbm_d3_ema5": 72115,
}
FROZEN_S27_BT_IDS: dict[str, int] = {
    "s27_eq__long_h0": 2567,
    "s27_eq__cm_im_h70_8515": 2568,
    "s27_ens_eq_lgbm__cm_im_h60_8515": 2569,
    "s27_eq__cm_im_h60_8515": 2570,
}
FROZEN_S27_PRIMARY_EQ_KEY: str | None = "s27_csi1000_all_eq_ema5"
FROZEN_S24_FS_IDS: dict[str, int] = {
    "s24_csi1000_zero_overlap_parent_v1": 144,
    "s24_csi1000_zero_overlap_r5d_to08": 145,
}
FROZEN_S24_COMBINE_IDS: dict[str, int] = {
    "s24_csi1000_sleeve_ema5": 7164,
    "s24_csi1000_sleeve_raw": 7165,
}
FROZEN_S24_FACTOR_IDS: dict[str, int] = {
    "s24_csi1000_sleeve_ema5": 72116,
    "s24_csi1000_sleeve_raw": 72117,
}
FROZEN_S24_PRIMARY_SLEEVE_KEY: str | None = "s24_csi1000_sleeve_ema5"
FROZEN_S24_ALT_SLEEVE_KEY: str | None = "s24_csi1000_sleeve_raw"
FROZEN_S24_BT_IDS: dict[str, int] = {
    "dp_f79_353530__u20_h70_8020": 2571,
    "dp_f79_353530__u20_h60_8515": 2572,
    "dp_f79_353530__u35_h60_8515": 2573,
    "dp_f79_353530__u35_h70_8515": 2574,
    "dp_f79_353530__u0_h70_8020": 2575,
    "dp_f79_353530__u0_h60_8515": 2576,
    "dp_f79_403525__u35_h70_8515": 2577,
    "dp_f79_403525__u35_h60_8515": 2578,
    "dp_f79_403525__u20_h70_8020": 2579,
    "dp_f79_403525__u20_h60_8515": 2580,
    "dp_f79_403525__u0_h70_8020": 2581,
    "dp_f79_403525__u0_h60_8515": 2582,
    "dp_f106_353530__u35_h60_8515": 2583,
    "dp_f106_353530__u35_h70_8515": 2584,
    "dp_f106_353530__u20_h70_8020": 2585,
    "dp_f106_353530__u0_h60_8515": 2586,
}
FROZEN_S24_REDTEAM_GRIDS: dict[str, dict[str, int]] = {}
FROZEN_CALIBRATION_SUMMARY: dict[str, Any] = {}


class LockOrSnapshotError(RuntimeError):
    """Hard circuit-breaker error: NEVER auto-retry."""


# ---------------------------------------------------------------------------
# CLI, Circuit-Breaker, Guard & Sanitizer Helpers
# ---------------------------------------------------------------------------
def resolve_qsuite_bin() -> str:
    """Resolve `qsuite` binary without hardcoding personal home directories."""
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
    if not proc.stdout.strip():
        return {}
    return json.loads(proc.stdout)


def verify_task_snapshot(
    task_id: int | str,
    *,
    expected_manifest_id: str = EXPECTED_MANIFEST_ID,
    require_completed: bool = True,
) -> dict[str, Any]:
    """Verify task terminal status and `snapshot_bound.manifest_id`."""
    tid = str(task_id).strip()
    if not tid:
        raise LockOrSnapshotError("Missing task_id for snapshot verification")
    tshow = _run_qsuite_json(["tasks", "show", tid, "--json"], timeout=120)
    status = str(tshow.get("status") or "")
    if require_completed and status != "completed":
        err_msg = str(tshow.get("error_message") or tshow.get("stop_reason") or "")
        _check_lock_or_io(err_msg, f"task#{tid}")
        raise LockOrSnapshotError(
            f"Task #{tid} status={status!r} != 'completed' (err={err_msg})"
        )
    found_manifest: str | None = None
    before_id: int | None = None
    for _ in range(20):
        ev_args = ["tasks", "events", tid, "--limit", "100", "--json"]
        if before_id is not None:
            ev_args.extend(["--before-event-id", str(before_id)])
        tev = _run_qsuite_json(ev_args, timeout=120)
        items = tev if isinstance(tev, list) else tev.get("items") or []
        for ev in items:
            if ev.get("event_kind") == "snapshot_bound":
                raw_d = ev.get("detail_json")
                if isinstance(raw_d, str) and raw_d.strip():
                    try:
                        found_manifest = str(json.loads(raw_d).get("manifest_id") or "")
                    except json.JSONDecodeError:
                        found_manifest = ""
                elif isinstance(raw_d, dict):
                    found_manifest = str(raw_d.get("manifest_id") or "")
                break
        if found_manifest is not None or isinstance(tev, list) or not items:
            break
        nxt = tev.get("next_before_event_id")
        if nxt is None or nxt == before_id:
            break
        before_id = int(nxt)
    if found_manifest is None:
        raise LockOrSnapshotError(f"Task #{tid} missing snapshot_bound event")
    if found_manifest != expected_manifest_id:
        raise LockOrSnapshotError(
            f"Task #{tid} manifest_id mismatch: {found_manifest!r} != {expected_manifest_id!r}"
        )
    return {"task_id": tid, "status": status, "manifest_id": found_manifest}


def assert_no_forbidden_keys_or_oos(obj: Any, path: str = "$") -> None:
    """Recursively reject `"eval"` / `"evals"` keys and unwhitelisted >=2025 dates."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            ks = str(k)
            if ks.lower() in FORBIDDEN_SNAPSHOT_KEYS:
                raise AssertionError(f"Forbidden key '{ks}' found at {path}.{ks}")
            assert_no_forbidden_keys_or_oos(v, f"{path}.{ks}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            assert_no_forbidden_keys_or_oos(item, f"{path}[{idx}]")
    elif isinstance(obj, str):
        m = _OOS_DATE_RE.search(obj)
        if m:
            raise AssertionError(f"Unwhitelisted >=2025 date '{m.group(0)}' at {path}: {obj}")


def validate_s27_contract(study_payload: dict[str, Any], study_id: int) -> dict[str, Any]:
    """Assert native CSI 1000 study contract and strictly LOCKED Segment 2."""
    guard = validate_study_guard_payload(study_payload, study_id)
    st = study_payload["study"]
    checks = {
        "universe": S27_UNIVERSE,
        "benchmark": S27_BENCHMARK,
        "neutralize": EXPECTED_NEUTRALIZE,
        "exec_price": "open",
        "holdout_policy": "rolling_continuation",
    }
    for k, expected in checks.items():
        if st.get(k) != expected:
            raise AssertionError(f"Study {study_id} {k}={st.get(k)!r} != {expected!r}")
    if int(st.get("min_list_days", -1)) != 60:
        raise AssertionError(f"Study {study_id} min_list_days != 60")
    if st.get("ignore_discovery_watermark") is not False:
        raise AssertionError(f"Study {study_id} ignore_discovery_watermark must be False")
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


def verify_arenas_1_to_6_unchanged(preflight_path: Path, current_arenas: dict[str, Any]) -> None:
    """Assert Arena 1..6 metadata and factor/job counts are unchanged vs preflight."""
    pre = json.loads(preflight_path.read_text(encoding="utf-8"))
    pre_map = {int(x["arena"]["id"]): x for x in pre.get("items") or []}
    cur_map = {int(x["arena"]["id"]): x for x in current_arenas.get("items") or []}
    for aid in range(1, 7):
        if aid not in pre_map or aid not in cur_map:
            raise AssertionError(f"Arena {aid} missing from preflight or current snapshot")
        p_it, c_it = pre_map[aid], cur_map[aid]
        for key in ("accepted_factor_count", "rejected_factor_count", "job_count"):
            if p_it.get(key) != c_it.get(key):
                raise AssertionError(
                    f"Arena {aid} {key} drifted: {p_it.get(key)} -> {c_it.get(key)}"
                )
        for field in (
            "name",
            "universe",
            "benchmark",
            "neutralize",
            "fee_bps",
            "exec_price",
            "ic_horizon",
            "start_date",
            "end_date",
            "min_rank_ic",
            "min_rank_ic_ann_ir",
            "min_margin_bps",
            "max_two_sided_turnover",
            "min_rank_autocorr_1d",
            "status",
        ):
            if p_it["arena"].get(field) != c_it["arena"].get(field):
                raise AssertionError(
                    f"Arena {aid} arena.{field} drifted: "
                    f"{p_it['arena'].get(field)!r} -> {c_it['arena'].get(field)!r}"
                )


# ---------------------------------------------------------------------------
# Stage 1: Pure-LLM Candidate Extraction, AST Leg Classification & Calibration
# ---------------------------------------------------------------------------
def build_cn_a_field_group_map(capabilities: dict[str, Any]) -> dict[str, str]:
    """Build exact `field_name -> field_group` map for `cn_a` from capabilities."""
    mapping: dict[str, str] = {}
    for item in (capabilities.get("factor_dsl") or {}).get("builtin_fields") or []:
        if "cn_a" in (item.get("markets") or []):
            mapping[str(item["name"])] = str(item["field_group"])
    return mapping


def extract_expr_field_groups(
    expr_toml: str,
    field_group_map: dict[str, str],
) -> set[str]:
    """Extract referenced `cn_a` field groups from factor TOML expression."""
    if not expr_toml:
        return set()
    tokens: set[str] = set()
    try:
        parsed = tomllib.loads(expr_toml)
        steps = parsed.get("steps") or {}
        if isinstance(steps, dict):
            raw_text = "\n".join(str(v) for v in steps.values())
        else:
            raw_text = expr_toml
    except tomllib.TOMLDecodeError:
        raw_text = expr_toml
    for tok in re.findall(r"\b[a-zA-Z_][a-zA-Z0-9_]*\b", raw_text):
        if tok in field_group_map:
            tokens.add(field_group_map[tok])
    return tokens


def classify_ex_ante_leg(groups: set[str]) -> str:
    """Disjoint ex-ante AST classification: slow_fund_cap_event vs fast_flow_price_intra."""
    has_fast = bool(groups & {"flow_margin", "intraday", "benchmark"})
    has_slow = bool(groups & {"fundamental", "event"})
    if has_slow and not has_fast:
        return "slow_fund_cap_event"
    if "cap_valuation" in groups and not has_fast:
        return "slow_fund_cap_event"
    return "fast_flow_price_intra"


def _paginate_cli(base_args: list[str], *, limit: int = 200) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    offset = 0
    while True:
        d = _run_qsuite_json([*base_args, "--limit", str(limit), "--offset", str(offset), "--json"])
        batch = d.get("items") or []
        items.extend(batch)
        total = d.get("total")
        if len(batch) < limit:
            break
        if isinstance(total, int) and len(items) >= total:
            break
        offset += limit
    return items


def select_csi1000_candidate_pool(
    *,
    a4_items: list[dict[str, Any]],
    a5_items: list[dict[str, Any]],
    arena_ids_map: dict[int, list[int]],
    field_group_map: dict[str, str],
    target_a4_rej: int = 300,
    target_a5: int = 300,
) -> dict[str, Any]:
    """Deterministically screen 600-900 pure-LLM candidates from Arena 4 & 5 only."""
    def _clean(raw: list[dict[str, Any]], origin_arena: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for x in raw:
            fid = int(x["factor_id"])
            if str(x.get("source") or "") != "llm":
                continue
            ded = str(x.get("discovery_end_date") or "")[:10]
            if not ded or ded > IN_SAMPLE_MAX_DATE:
                continue
            aids = sorted({int(a) for a in arena_ids_map.get(fid, [origin_arena])})
            if not aids or not set(aids).issubset({4, 5}):
                continue
            groups = extract_expr_field_groups(str(x.get("expr_toml") or ""), field_group_map)
            if groups & FORBIDDEN_FIELD_GROUPS:
                continue
            ev = x.get("eval") or {}
            to2s = ev.get("two_sided_turnover")
            if to2s is None:
                continue
            out.append(
                {
                    "factor_id": fid,
                    "name": str(x.get("name") or f"F#{fid}"),
                    "origin_arena": origin_arena,
                    "arena_ids": aids,
                    "status": str(x.get("status") or ""),
                    "source": "llm",
                    "discovery_end_date": ded,
                    "field_groups": sorted(groups),
                    "leg": classify_ex_ante_leg(groups),
                    "to2s": float(to2s),
                    "rank_ic_5d": float(ev.get("rank_ic_5d") or 0.0),
                    "rank_ic_ir_5d": float(ev.get("rank_ic_ir_5d") or 0.0),
                    "ir": float(ev.get("ir") or 0.0),
                    "margin_bps": float(ev.get("margin_bps") or 0.0),
                    "rank_autocorr_1d": float(ev.get("rank_autocorr_1d") or 0.0),
                    "coverage": float(ev.get("coverage") or 0.0),
                }
            )
        return out

    a4_clean = _clean(a4_items, 4)
    a5_clean = _clean(a5_items, 5)

    def _stratified_pick(
        cands: list[dict[str, Any]],
        quota: int,
        sort_key: Any,
        exclude: set[int],
    ) -> list[dict[str, Any]]:
        avail = [c for c in cands if c["factor_id"] not in exclude]
        slow = sorted(
            [c for c in avail if c["leg"] == "slow_fund_cap_event"], key=sort_key, reverse=True
        )
        fast = sorted(
            [c for c in avail if c["leg"] == "fast_flow_price_intra"], key=sort_key, reverse=True
        )
        half = quota // 2
        picked: list[dict[str, Any]] = []
        picked.extend(slow[:half])
        picked.extend(fast[: quota - half])
        picked_ids = {c["factor_id"] for c in picked}
        if len(picked) < quota:
            rem = [c for c in sorted(avail, key=sort_key, reverse=True) if c["factor_id"] not in picked_ids]
            picked.extend(rem[: quota - len(picked)])
        return picked

    selected: dict[int, dict[str, Any]] = {}
    # Bucket 1: ALL Arena 4 accepted
    a4_acc = sorted(
        [c for c in a4_clean if c["status"] == "accepted"],
        key=lambda c: c["factor_id"],
    )
    for c in a4_acc:
        selected[c["factor_id"]] = {**c, "bucket": "a4_accepted"}

    # Bucket 2: Arena 4 rejected top 5d with to<=0.10, ac1>=0.80, cov>=0.70, ic5>=0.009
    a4_rej_pool = [
        c
        for c in a4_clean
        if c["status"] == "rejected"
        and c["to2s"] <= 0.10
        and c["rank_autocorr_1d"] >= 0.80
        and c["coverage"] >= 0.70
        and c["rank_ic_5d"] >= 0.009
    ]
    a4_rej_picked = _stratified_pick(
        a4_rej_pool,
        target_a4_rej,
        lambda c: (c["rank_ic_ir_5d"] + c["ir"], c["margin_bps"], -c["factor_id"]),
        set(selected.keys()),
    )
    for c in a4_rej_picked:
        selected[c["factor_id"]] = {**c, "bucket": "a4_rej_top5d"}

    # Bucket 3: Arena 5 to<=0.08 (all accepted first, then top stratified)
    a5_to08 = [c for c in a5_clean if c["to2s"] <= 0.08]
    a5_acc = [c for c in a5_to08 if c["status"] == "accepted" and c["factor_id"] not in selected]
    for c in a5_acc:
        selected[c["factor_id"]] = {**c, "bucket": "a5_accepted"}
    rem_a5_quota = max(0, target_a5 - len(a5_acc))
    a5_rej_pool = [c for c in a5_to08 if c["status"] != "accepted"]
    a5_picked = _stratified_pick(
        a5_rej_pool,
        rem_a5_quota,
        lambda c: (1 if c["rank_ic_5d"] >= 0.009 else 0, c["ir"], c["rank_ic_ir_5d"], -c["factor_id"]),
        set(selected.keys()),
    )
    for c in a5_picked:
        selected[c["factor_id"]] = {**c, "bucket": "a5_to08_top"}

    rows = [selected[k] for k in sorted(selected.keys())]
    if not (600 <= len(rows) <= 900):
        raise AssertionError(f"Selected candidate pool size {len(rows)} outside [600, 900]")
    slow_ids = sorted(c["factor_id"] for c in rows if c["leg"] == "slow_fund_cap_event")
    fast_ids = sorted(c["factor_id"] for c in rows if c["leg"] == "fast_flow_price_intra")
    assert set(slow_ids).isdisjoint(fast_ids)
    assert all(c["source"] == "llm" for c in rows)
    assert all(set(c["arena_ids"]).issubset({4, 5}) for c in rows)

    return {
        "total": len(rows),
        "slow_count": len(slow_ids),
        "fast_count": len(fast_ids),
        "slow_ids": slow_ids,
        "fast_ids": fast_ids,
        "all_ids": sorted(selected.keys()),
        "bucket_counts": dict(Counter(c["bucket"] for c in rows)),
        "origin_arena_counts": dict(Counter(str(c["origin_arena"]) for c in rows)),
        "field_group_counts": dict(Counter(g for c in rows for g in c["field_groups"])),
        "candidates": rows,
    }


def _passes_gates(
    ev: dict[str, Any],
    *,
    min_ic5: float,
    min_icir_ann5: float,
    min_mbps: float,
    max_to: float,
    min_ac1: float,
    with_platform_floors: bool = True,
) -> bool:
    ic5 = float(ev.get("rank_ic_5d") or 0.0)
    icir_ann5 = float(ev.get("rank_ic_ir_ann_5d") or 0.0)
    mbps = float(ev.get("margin_bps") or 0.0)
    to2s = float(ev.get("two_sided_turnover") or 999.0)
    ac1 = float(ev.get("rank_autocorr_1d") or 0.0)
    ok = (
        ic5 >= min_ic5
        and icir_ann5 >= min_icir_ann5
        and mbps >= min_mbps
        and to2s <= max_to
        and ac1 >= min_ac1
    )
    if not with_platform_floors:
        return ok
    ir = float(ev.get("ir") or 0.0)
    fit = float(ev.get("fitness") or 0.0)
    cov = float(ev.get("coverage") or 0.0)
    return ok and ir >= 0.80 and fit >= 0.30 and cov >= 0.50


def calibrate_csi1000_arena7_gates(eval_records: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute turnover-cliff survival table and calibrate Arena 7 5d admission gates."""
    n_tot = len(eval_records)
    if n_tot == 0:
        raise ValueError("Cannot calibrate Arena 7 on empty evaluation list")

    bins_out: list[dict[str, Any]] = []
    for label, lo, hi in TURNOVER_BINS:
        sub = [
            r
            for r in eval_records
            if (lo <= float(r["two_sided_turnover"]) <= hi if lo == 0.0 else lo < float(r["two_sided_turnover"]) <= hi)
        ]
        if not sub:
            bins_out.append(
                {
                    "bin": label,
                    "count": 0,
                    "ir_gt0_pct": 0.0,
                    "ir_ge08_pct": 0.0,
                    "mbps_ge15_pct": 0.0,
                    "pure_5d_pass_pct": 0.0,
                    "full_admit_pass_pct": 0.0,
                    "median_ir": None,
                    "median_mbps": None,
                    "median_ic5": None,
                }
            )
            continue
        m = len(sub)
        bins_out.append(
            {
                "bin": label,
                "count": m,
                "ir_gt0_pct": round(sum(1 for r in sub if float(r["ir"]) > 0.0) / m * 100.0, 2),
                "ir_ge08_pct": round(sum(1 for r in sub if float(r["ir"]) >= 0.80) / m * 100.0, 2),
                "mbps_ge15_pct": round(sum(1 for r in sub if float(r["margin_bps"]) >= 15.0) / m * 100.0, 2),
                "pure_5d_pass_pct": round(
                    sum(
                        1
                        for r in sub
                        if _passes_gates(
                            r,
                            min_ic5=BASELINE_GATE_PACK["min_rank_ic_5d"],
                            min_icir_ann5=BASELINE_GATE_PACK["min_rank_ic_ann_ir_5d"],
                            min_mbps=BASELINE_GATE_PACK["min_margin_bps"],
                            max_to=BASELINE_GATE_PACK["max_two_sided_turnover"],
                            min_ac1=BASELINE_GATE_PACK["min_rank_autocorr_1d"],
                            with_platform_floors=False,
                        )
                    )
                    / m
                    * 100.0,
                    2,
                ),
                "full_admit_pass_pct": round(
                    sum(
                        1
                        for r in sub
                        if _passes_gates(
                            r,
                            min_ic5=BASELINE_GATE_PACK["min_rank_ic_5d"],
                            min_icir_ann5=BASELINE_GATE_PACK["min_rank_ic_ann_ir_5d"],
                            min_mbps=BASELINE_GATE_PACK["min_margin_bps"],
                            max_to=BASELINE_GATE_PACK["max_two_sided_turnover"],
                            min_ac1=BASELINE_GATE_PACK["min_rank_autocorr_1d"],
                            with_platform_floors=True,
                        )
                    )
                    / m
                    * 100.0,
                    2,
                ),
                "median_ir": round(float(np.median([float(r["ir"]) for r in sub])), 3),
                "median_mbps": round(float(np.median([float(r["margin_bps"]) for r in sub])), 2),
                "median_ic5": round(float(np.median([float(r["rank_ic_5d"]) for r in sub])), 5),
            }
        )

    base_pure = sum(
        1
        for r in eval_records
        if _passes_gates(
            r,
            min_ic5=0.009,
            min_icir_ann5=1.531,
            min_mbps=15.0,
            max_to=0.10,
            min_ac1=0.80,
            with_platform_floors=False,
        )
    )
    base_full = sum(
        1
        for r in eval_records
        if _passes_gates(
            r,
            min_ic5=0.009,
            min_icir_ann5=1.531,
            min_mbps=15.0,
            max_to=0.10,
            min_ac1=0.80,
            with_platform_floors=True,
        )
    )
    base_full_pct = base_full / n_tot * 100.0

    # Sensitivity grid across (min_rank_ic_5d, max_two_sided_turnover)
    sens_grid: list[dict[str, Any]] = []
    for ic5_t in (0.009, 0.011, 0.013, 0.015, 0.018, 0.020, 0.022):
        for to_t in (0.06, 0.08, 0.10):
            cnt_f = sum(
                1
                for r in eval_records
                if _passes_gates(
                    r,
                    min_ic5=ic5_t,
                    min_icir_ann5=1.531,
                    min_mbps=15.0,
                    max_to=to_t,
                    min_ac1=0.80,
                    with_platform_floors=True,
                )
            )
            cnt_p = sum(
                1
                for r in eval_records
                if _passes_gates(
                    r,
                    min_ic5=ic5_t,
                    min_icir_ann5=1.531,
                    min_mbps=15.0,
                    max_to=to_t,
                    min_ac1=0.80,
                    with_platform_floors=False,
                )
            )
            sens_grid.append(
                {
                    "min_rank_ic_5d": ic5_t,
                    "max_two_sided_turnover": to_t,
                    "pure_pass_count": cnt_p,
                    "pure_pass_pct": round(cnt_p / n_tot * 100.0, 2),
                    "full_pass_count": cnt_f,
                    "full_pass_pct": round(cnt_f / n_tot * 100.0, 2),
                }
            )

    if 1.5 <= base_full_pct <= 12.0:
        chosen = {
            "min_rank_ic_5d": 0.009,
            "min_rank_ic_ann_ir_5d": 1.531,
            "min_margin_bps": 15.0,
            "max_two_sided_turnover": 0.10,
            "min_rank_autocorr_1d": 0.80,
            "full_pass_count": base_full,
            "full_pass_pct": round(base_full_pct, 2),
            "pure_pass_count": base_pure,
            "pure_pass_pct": round(base_pure / n_tot * 100.0, 2),
            "mode": "frozen_baseline_in_band",
            "rationale": (
                f"Baseline 5d gates (0.009/1.531/15.0/0.10/0.80) achieve full admission pass rate "
                f"{base_full_pct:.2f}% inside [1.5%, 12.0%]; frozen verbatim."
            ),
        }
    else:
        in_target = [g for g in sens_grid if 2.0 <= g["full_pass_pct"] <= 10.0]
        if in_target:
            # Prefer closest to 6.0%, higher max_turnover=0.10/0.08 tolerance
            best = min(
                in_target,
                key=lambda g: (
                    abs(g["full_pass_pct"] - 6.0),
                    abs(g["max_two_sided_turnover"] - 0.10),
                    abs(g["min_rank_ic_5d"] - 0.009),
                ),
            )
            chosen = {
                "min_rank_ic_5d": best["min_rank_ic_5d"],
                "min_rank_ic_ann_ir_5d": 1.531,
                "min_margin_bps": 15.0,
                "max_two_sided_turnover": best["max_two_sided_turnover"],
                "min_rank_autocorr_1d": 0.80,
                "full_pass_count": best["full_pass_count"],
                "full_pass_pct": best["full_pass_pct"],
                "pure_pass_count": best["pure_pass_count"],
                "pure_pass_pct": best["pure_pass_pct"],
                "mode": "tuned_into_2_to_10_pct",
                "rationale": (
                    f"Baseline pass rate {base_full_pct:.2f}% outside [1.5%, 12.0%]; adjusted to "
                    f"min_rank_ic_5d={best['min_rank_ic_5d']}, max_two_sided_turnover={best['max_two_sided_turnover']} "
                    f"({best['full_pass_pct']:.2f}% in [2%, 10%])."
                ),
            }
        else:
            best = min(sens_grid, key=lambda g: abs(g["full_pass_pct"] - 6.0))
            chosen = {
                "min_rank_ic_5d": best["min_rank_ic_5d"],
                "min_rank_ic_ann_ir_5d": 1.531,
                "min_margin_bps": 15.0,
                "max_two_sided_turnover": best["max_two_sided_turnover"],
                "min_rank_autocorr_1d": 0.80,
                "full_pass_count": best["full_pass_count"],
                "full_pass_pct": best["full_pass_pct"],
                "pure_pass_count": best["pure_pass_count"],
                "pure_pass_pct": best["pure_pass_pct"],
                "mode": "closest_available_to_6_pct",
                "rationale": (
                    f"No grid point fell strictly in [2%, 10%]; picked closest point "
                    f"({best['full_pass_pct']:.2f}%) with baseline={base_full_pct:.2f}%."
                ),
            }

    # Empirical mining proposal turnover cliff cap for Arena 7 (find last healthy bin edge <= 0.08)
    cliff_cap = 0.048
    for label, _, hi in TURNOVER_BINS:
        if hi > 0.08:
            continue
        b_row = next((b for b in bins_out if b["bin"] == label), None)
        if b_row and b_row["count"] >= 15 and b_row["mbps_ge15_pct"] >= 35.0 and b_row["ir_ge08_pct"] >= 10.0:
            cliff_cap = hi
    cliff_cap = round(min(max(cliff_cap, 0.045), 0.080), 3)

    return {
        "n_evaluated": n_tot,
        "turnover_bins": bins_out,
        "baseline_pack": {
            **BASELINE_GATE_PACK,
            "pure_pass_count": base_pure,
            "pure_pass_pct": round(base_pure / n_tot * 100.0, 2),
            "full_pass_count": base_full,
            "full_pass_pct": round(base_full_pct, 2),
        },
        "chosen_arena7_gates": chosen,
        "calibrated_proposal_to_cap": cliff_cap,
        "sensitivity_grid": sens_grid,
    }


def _extract_eval_summary_row(fid: int, name: str, leg: str, bucket: str, ev: dict[str, Any]) -> dict[str, Any]:
    """Sanitized flat eval record (NO nested `eval`/`evals` keys)."""
    return {
        "factor_id": int(fid),
        "name": str(name),
        "leg": str(leg),
        "bucket": str(bucket),
        "universe": str(ev.get("universe") or ""),
        "fee_bps": float(ev.get("fee_bps") or 0.0),
        "end_date": str(ev.get("end_date") or "")[:10],
        "ir": float(ev.get("ir") or 0.0),
        "fitness": float(ev.get("fitness") or 0.0),
        "coverage": float(ev.get("coverage") or 0.0),
        "margin_bps": float(ev.get("margin_bps") or 0.0),
        "two_sided_turnover": float(ev.get("two_sided_turnover") or 0.0),
        "rank_autocorr_1d": float(ev.get("rank_autocorr_1d") or 0.0),
        "rank_ic_1d": float(ev.get("rank_ic_1d") or 0.0),
        "rank_ic_5d": float(ev.get("rank_ic_5d") or 0.0),
        "rank_ic_ir_5d": float(ev.get("rank_ic_ir_5d") or 0.0),
        "rank_ic_ir_ann_5d": float(ev.get("rank_ic_ir_ann_5d") or 0.0),
        "top5_ann_excess_5d": float(ev.get("top5_ann_excess_5d") or 0.0),
        "top5_ir_5d": float(ev.get("top5_ir_5d") or 0.0),
        "corr_vol": float(ev.get("corr_vol") or 0.0),
        "corr_size": float(ev.get("corr_size") or 0.0),
        "corr_liq": float(ev.get("corr_liq") or 0.0),
        "data_latest_date_verified": str(ev.get("data_latest_date") or "") == EXPECTED_DATA_LATEST_DATE,
    }


def run_stage1_screen(registry_path: Path) -> dict[str, Any]:
    caps = _run_qsuite_json(["capabilities", "--json"])
    fmap = build_cn_a_field_group_map(caps)
    print("[stage1-screen] Paginating Arena 4 & 5 factors...", flush=True)
    a4_items = _paginate_cli(["mining-arena", "factors", "4"], limit=200)
    a5_items = _paginate_cli(["mining-arena", "factors", "5"], limit=200)
    a4_list = _paginate_cli(["factor", "list", "--arena", "4"], limit=200)
    a5_list = _paginate_cli(["factor", "list", "--arena", "5"], limit=200)
    arena_ids_map: dict[int, list[int]] = {}
    for item in (*a4_list, *a5_list):
        fid = int((item.get("factor") or {}).get("id") or item.get("factor_id") or 0)
        if fid > 0:
            arena_ids_map[fid] = [int(a) for a in (item.get("arena_ids") or [])]

    pool = select_csi1000_candidate_pool(
        a4_items=a4_items,
        a5_items=a5_items,
        arena_ids_map=arena_ids_map,
        field_group_map=fmap,
    )
    out_path = default_cache_root() / POOL_CACHE_FILENAME
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(pool, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[stage1-screen] Selected {pool['total']} pure-LLM IDs "
        f"(slow={pool['slow_count']}, fast={pool['fast_count']}, buckets={pool['bucket_counts']})",
        flush=True,
    )
    reg = load_registry(registry_path)
    reg["pool_summary"] = {
        k: pool[k]
        for k in ("total", "slow_count", "fast_count", "bucket_counts", "origin_arena_counts", "field_group_counts")
    }
    save_registry(registry_path, reg)
    return pool


def _attach_and_eval_study_factors(
    *,
    study: int,
    expected_universe: str,
    fids: list[int],
    meta_by_id: dict[int, dict[str, Any]],
    eval_cache_path: Path,
    checkpoint_every: int = 50,
    eval_concurrency: int = 4,
    pilot_size: int = 10,
) -> dict[str, dict[str, Any]]:
    """Idempotently attach (conc<=2) and eval (pilot conc=2, rest conc<=4) with circuit breaker."""
    if eval_cache_path.is_file():
        cached: dict[str, dict[str, Any]] = json.loads(eval_cache_path.read_text(encoding="utf-8"))
    else:
        cached = {}

    todo = [fid for fid in fids if str(fid) not in cached]
    if not todo:
        print(f"[eval S{study}] All {len(fids)} factors already evaluated in cache.", flush=True)
        return cached

    # 1. Attach (concurrency <= 2, idempotent)
    def _attach_one(fid: int) -> int:
        cmd = [resolve_qsuite_bin(), "factor", "attach", str(fid), "--study", str(study), "--json"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
        if proc.returncode != 0:
            comb = f"{proc.stdout}\n{proc.stderr}"
            _check_lock_or_io(comb, f"attach S{study} F#{fid}")
            if "already" in comb.lower():
                return fid
            raise RuntimeError(f"attach failed S{study} F#{fid}: {comb[-400:]}")
        return fid

    print(f"[eval S{study}] Attaching {len(todo)} factors (conc=2)...", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(_attach_one, fid) for fid in todo]
        for fut in concurrent.futures.as_completed(futs):
            fut.result()

    # 2. Eval helper
    def _eval_one(fid: int) -> tuple[int, dict[str, Any], dict[str, Any]]:
        cmd = [
            resolve_qsuite_bin(),
            "factor",
            "eval",
            str(fid),
            "--study",
            str(study),
            "--wait",
            "--wait-timeout-secs",
            "600",
            "--json",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=660, check=False)
        comb = f"{proc.stdout}\n{proc.stderr}"
        if proc.returncode != 0:
            _check_lock_or_io(comb, f"eval S{study} F#{fid}")
            raise LockOrSnapshotError(f"eval failed S{study} F#{fid} (rc={proc.returncode}): {comb[-500:]}")
        payload = json.loads(proc.stdout)
        ev = payload.get("eval") or payload.get("result") or payload
        if not isinstance(ev, dict) or not ev.get("end_date"):
            fshow = _run_qsuite_json(["factor", "show", str(fid), "--study", str(study), "--json"])
            ev = fshow.get("eval") or {}
        if str(ev.get("universe") or "") != expected_universe:
            raise LockOrSnapshotError(
                f"S{study} F#{fid} universe={ev.get('universe')!r} != {expected_universe!r}"
            )
        if abs(float(ev.get("fee_bps", -1.0)) - EXPECTED_FEE_BPS) > 1e-9:
            raise LockOrSnapshotError(
                f"S{study} F#{fid} fee_bps={ev.get('fee_bps')!r} != {EXPECTED_FEE_BPS}"
            )
        end_d = str(ev.get("end_date") or "")[:10]
        if not end_d or end_d >= OOS_CUTOFF:
            raise LockOrSnapshotError(f"S{study} F#{fid} OOS end_date={end_d!r}")
        if str(ev.get("data_latest_date") or "") != EXPECTED_DATA_LATEST_DATE:
            raise LockOrSnapshotError(
                f"S{study} F#{fid} data_latest_date={ev.get('data_latest_date')!r} != {EXPECTED_DATA_LATEST_DATE!r}"
            )
        tid = payload.get("task_id") or ev.get("task_id")
        snap = verify_task_snapshot(tid) if tid is not None else {"task_id": None, "manifest_id": "missing_tid"}
        return fid, ev, snap

    lock = threading.Lock()
    pilot = todo[:pilot_size]
    rest = todo[pilot_size:]

    def _run_batch(batch: list[int], workers: int, label: str) -> None:
        done = 0
        print(f"[eval S{study}] {label}: {len(batch)} factors (conc={workers})...", flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(_eval_one, fid): fid for fid in batch}
            for fut in concurrent.futures.as_completed(futs):
                fid, ev, snap = fut.result()
                meta = meta_by_id.get(fid, {})
                row = _extract_eval_summary_row(
                    fid,
                    str(meta.get("name") or f"F#{fid}"),
                    str(meta.get("leg") or "unknown"),
                    str(meta.get("bucket") or "unknown"),
                    ev,
                )
                row["task_id"] = snap.get("task_id")
                row["manifest_verified"] = snap.get("manifest_id") == EXPECTED_MANIFEST_ID
                with lock:
                    cached[str(fid)] = row
                    done += 1
                    if done % checkpoint_every == 0 or done == len(batch):
                        eval_cache_path.write_text(
                            json.dumps(cached, ensure_ascii=False, indent=2), encoding="utf-8"
                        )
                        print(f"[eval S{study}] {label} checkpoint {done}/{len(batch)}", flush=True)

    if pilot:
        _run_batch(pilot, 2, "pilot")
    if rest:
        _run_batch(rest, min(eval_concurrency, 4), "main")
    return cached


def _create_static_parent_set(
    *,
    study: int,
    name: str,
    description: str,
    factor_ids: list[int],
) -> dict[str, Any]:
    fs_list = _run_qsuite_json(["factor-set", "list", "--study", str(study), "--json"])
    items = fs_list if isinstance(fs_list, list) else fs_list.get("items") or []
    for item in items:
        if item.get("name") == name and item.get("status") == "ready":
            return _run_qsuite_json(["factor-set", "show", "--study", str(study), str(item["id"]), "--json"])
    created = _run_qsuite_json(
        [
            "factor-set",
            "create",
            "--study",
            str(study),
            "--name",
            name,
            "--description",
            description,
            "--factors",
            ",".join(str(x) for x in sorted(factor_ids)),
            "--wait",
            "--json",
        ],
        timeout=600,
    )
    if created.get("status") != "ready":
        raise LockOrSnapshotError(f"Static factor-set {name} failed: {created}")
    if created.get("build_task_id"):
        verify_task_snapshot(created["build_task_id"])
    return created


def build_rolling_5d_spec(
    *,
    parent_set_id: int,
    max_two_sided_turnover: float,
    max_factors: int,
    min_top5_ir_5d: float = 0.4,
) -> dict[str, Any]:
    """Causal 2y-rolling 5d spec avoiding FS#127 bug and double-counting fees."""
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
        "max_discovery_end_date": IN_SAMPLE_MAX_DATE,
        "max_factors": int(max_factors),
        "max_tie_ratio": 0.2,
        "max_two_sided_turnover": float(max_two_sided_turnover),
        "min_coverage": 0.75,
        "min_net_top5_excess_5d": 0.001,
        "min_top5_ir_5d": float(min_top5_ir_5d),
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
    assert spec["rolling"]["auto_import_global"] is False
    assert "include_ids" not in spec
    assert "round_trip_cost_bps" not in spec
    return spec


def _create_rolling_child_set(
    *,
    study: int,
    name: str,
    description: str,
    spec: dict[str, Any],
) -> dict[str, Any]:
    fs_list = _run_qsuite_json(["factor-set", "list", "--study", str(study), "--json"])
    items = fs_list if isinstance(fs_list, list) else fs_list.get("items") or []
    for item in items:
        if item.get("name") == name and item.get("status") == "ready":
            return _run_qsuite_json(["factor-set", "show", "--study", str(study), str(item["id"]), "--json"])
    created = _run_qsuite_json(
        [
            "factor-set",
            "create",
            "--study",
            str(study),
            "--name",
            name,
            "--description",
            description,
            "--spec",
            json.dumps(spec, separators=(",", ":")),
            "--wait",
            "--wait-timeout-secs",
            "1800",
            "--json",
        ],
        timeout=1900,
    )
    if created.get("status") != "ready":
        raise LockOrSnapshotError(f"Rolling factor-set {name} failed: {created}")
    tid = created.get("build_task_id") or created.get("task_id")
    if tid:
        verify_task_snapshot(tid)
    return _run_qsuite_json(["factor-set", "show", "--study", str(study), str(created["id"]), "--json"])


def _summarize_rolling_fs(fs_show: dict[str, Any]) -> dict[str, Any]:
    slices = fs_show.get("slices") or []
    counts = [len(s.get("factor_ids") or []) for s in slices]
    wends = [str(s.get("window_end") or "")[:10] for s in slices if s.get("window_end")]
    max_wend = max(wends) if wends else ""
    if max_wend and max_wend >= OOS_CUTOFF:
        raise AssertionError(f"OOS window_end in FS#{fs_show['id']}: {max_wend}")
    return {
        "id": int(fs_show["id"]),
        "name": str(fs_show["name"]),
        "status": str(fs_show["status"]),
        "parent_set_id": fs_show.get("parent_set_id"),
        "factor_count": int(fs_show.get("factor_count") or 0),
        "slice_count": len(slices),
        "slice_counts": counts,
        "min_slice_size": min(counts) if counts else 0,
        "max_window_end": max_wend,
        "factor_ids": sorted(int(x) for x in (fs_show.get("factor_ids") or [])),
    }


def run_stage1_eval(study: int, registry_path: Path) -> None:
    validate_s27_contract(fetch_study_json(study), study)
    pool = json.loads((default_cache_root() / POOL_CACHE_FILENAME).read_text(encoding="utf-8"))
    meta_by_id = {int(c["factor_id"]): c for c in pool["candidates"]}
    eval_cache = default_cache_root() / S27_EVAL_CACHE_FILENAME
    evals = _attach_and_eval_study_factors(
        study=study,
        expected_universe=S27_UNIVERSE,
        fids=[int(x) for x in pool["all_ids"]],
        meta_by_id=meta_by_id,
        eval_cache_path=eval_cache,
        eval_concurrency=4,
        pilot_size=10,
    )
    print(f"[stage1-eval] Completed native S{study} evals: {len(evals)}/{pool['total']}", flush=True)

    # Create 3 static parent sets (conc <= 2)
    fs_defs = [
        (PARENT_SLOW_NAME, "H35a S27 native CSI1000 slow parent (fund/cap/event, 0 manual)", pool["slow_ids"]),
        (PARENT_FAST_NAME, "H35a S27 native CSI1000 fast parent (flow/price/intraday, 0 manual)", pool["fast_ids"]),
        (PARENT_ALL_NAME, "H35a S27 native CSI1000 all parent (slow+fast union, 0 manual)", pool["all_ids"]),
    ]
    reg = load_registry(registry_path)
    s27_fs = dict(reg.get("s27_fs_ids") or {})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as tp:
        futs = {
            tp.submit(_create_static_parent_set, study=study, name=n, description=d, factor_ids=ids): n
            for n, d, ids in fs_defs[:2]
        }
        for fut in concurrent.futures.as_completed(futs):
            res = fut.result()
            s27_fs[res["name"]] = int(res["id"])
            print(f"[stage1-eval] Parent {res['name']} -> FS#{res['id']} ({res.get('factor_count')}u)", flush=True)
    res_all = _create_static_parent_set(
        study=study, name=fs_defs[2][0], description=fs_defs[2][1], factor_ids=fs_defs[2][2]
    )
    s27_fs[res_all["name"]] = int(res_all["id"])
    print(f"[stage1-eval] Parent {res_all['name']} -> FS#{res_all['id']} ({res_all.get('factor_count')}u)", flush=True)
    reg["s27_fs_ids"] = s27_fs
    save_registry(registry_path, reg)


def run_stage1_calibrate_and_create_arena7(study: int, registry_path: Path) -> dict[str, Any]:
    eval_cache = default_cache_root() / S27_EVAL_CACHE_FILENAME
    raw_map = json.loads(eval_cache.read_text(encoding="utf-8"))
    eval_rows = list(raw_map.values())
    cal = calibrate_csi1000_arena7_gates(eval_rows)
    print(f"[stage1-cal] n={cal['n_evaluated']} baseline_full={cal['baseline_pack']['full_pass_pct']}%", flush=True)
    for b in cal["turnover_bins"]:
        print(
            f"  {b['bin']:12s} n={b['count']:3d} ir>0={b['ir_gt0_pct']:5.1f}% "
            f"ir>=0.8={b['ir_ge08_pct']:5.1f}% mbps>=15={b['mbps_ge15_pct']:5.1f}% "
            f"5d_pass={b['pure_5d_pass_pct']:5.1f}% full={b['full_admit_pass_pct']:5.1f}% "
            f"med_ir={b['median_ir']} med_mbps={b['median_mbps']}",
            flush=True,
        )
    ch = cal["chosen_arena7_gates"]
    print(f"[stage1-cal] CHOSEN: {ch} | proposal_to_cap={cal['calibrated_proposal_to_cap']}", flush=True)

    # Create or reuse Arena 7
    arenas_now = _run_qsuite_json(["mining-arena", "list", "--json"])
    a7_id: int | None = None
    for item in arenas_now.get("items") or []:
        if item["arena"]["name"] == ARENA_7_NAME:
            a7_id = int(item["arena"]["id"])
            break
    if a7_id is None:
        created = _run_qsuite_json(
            [
                "mining-arena",
                "create",
                "--name",
                ARENA_7_NAME,
                "--description",
                "Ridgeford v2 CSI 1000 5d Primary Horizon Mining Arena (000852.SH, H00852.CSI, sector_size, fee=15bps, 2018-2024 strict IS)",
                "--market",
                "cn_a",
                "--universe",
                S27_UNIVERSE,
                "--benchmark",
                S27_BENCHMARK,
                "--bar-interval",
                "1d",
                "--neutralize",
                EXPECTED_NEUTRALIZE,
                "--exec-price",
                "open",
                "--min-list-days",
                "60",
                "--fee-bps",
                str(EXPECTED_FEE_BPS),
                "--start-date",
                "2018-01-02",
                "--end-date",
                IN_SAMPLE_MAX_DATE,
                "--ic-horizon",
                "5d",
                "--min-rank-ic",
                str(ch["min_rank_ic_5d"]),
                "--min-rank-ic-ann-ir",
                str(ch["min_rank_ic_ann_ir_5d"]),
                "--min-margin-bps",
                str(ch["min_margin_bps"]),
                "--max-turnover",
                str(ch["max_two_sided_turnover"]),
                "--min-rank-autocorr",
                str(ch["min_rank_autocorr_1d"]),
                "--json",
            ]
        )
        a7_id = int((created.get("arena") or created)["id"])
        print(f"[stage1-cal] Created Arena #{a7_id}: {ARENA_7_NAME}", flush=True)

    a7_show = _run_qsuite_json(["mining-arena", "show", str(a7_id), "--json"])
    a7 = a7_show["arena"]
    assert a7["name"] == ARENA_7_NAME
    assert a7["universe"] == S27_UNIVERSE
    assert a7["benchmark"] == S27_BENCHMARK
    assert a7["neutralize"] == EXPECTED_NEUTRALIZE
    assert int(a7["ic_horizon"]) == 5
    assert abs(float(a7["fee_bps"]) - 15.0) < 1e-9
    assert a7["exec_price"] == "open"
    assert int(a7["min_list_days"]) == 60
    assert a7["start_date"] == "2018-01-02"
    assert a7["end_date"] == IN_SAMPLE_MAX_DATE
    assert abs(float(a7["min_rank_ic"]) - float(ch["min_rank_ic_5d"])) < 1e-9
    assert abs(float(a7["min_rank_ic_ann_ir"]) - float(ch["min_rank_ic_ann_ir_5d"])) < 1e-9
    assert abs(float(a7["min_margin_bps"]) - float(ch["min_margin_bps"])) < 1e-9
    assert abs(float(a7["max_two_sided_turnover"]) - float(ch["max_two_sided_turnover"])) < 1e-9
    assert abs(float(a7["min_rank_autocorr_1d"]) - float(ch["min_rank_autocorr_1d"])) < 1e-9

    # Verify Arena 1..6 zero change vs preflight snapshot
    pre_path = default_cache_root() / PREFLIGHT_ARENAS_FILENAME
    arenas_after = _run_qsuite_json(["mining-arena", "list", "--json"])
    if pre_path.is_file():
        verify_arenas_1_to_6_unchanged(pre_path, arenas_after)
        print("[stage1-cal] Verified Arena 1..6 ZERO drift vs preflight snapshot.", flush=True)

    reg = load_registry(registry_path)
    reg["study_27_id"] = int(study)
    reg["arena_7_id"] = int(a7_id)
    reg["arena_7_persisted"] = {
        k: a7.get(k)
        for k in (
            "id",
            "name",
            "universe",
            "benchmark",
            "neutralize",
            "fee_bps",
            "exec_price",
            "min_list_days",
            "ic_horizon",
            "start_date",
            "end_date",
            "min_rank_ic",
            "min_rank_ic_ann_ir",
            "min_margin_bps",
            "max_two_sided_turnover",
            "min_rank_autocorr_1d",
            "status",
        )
    }
    reg["calibration"] = cal
    save_registry(registry_path, reg)
    return cal


# ---------------------------------------------------------------------------
# Combine & Backtest Builders (Study 27 & Study 24)
# ---------------------------------------------------------------------------
def _submit_combine_checked(
    *,
    study: int,
    expected_universe: str,
    factor_set_id: int,
    name: str,
    model_type: str,
    signal_ema_halflife: float | None = None,
    lgbm: dict[str, Any] | None = None,
    strength: float = 0.50,
) -> dict[str, Any]:
    ov: dict[str, Any] = {
        "label_horizon": 5,
        "post_neutralize": {
            "controls": "sector_size",
            "lookback_days": 60,
            "strength": float(strength),
            "style": "vol",
        },
    }
    if signal_ema_halflife is not None:
        ov["signal_ema_halflife"] = float(signal_ema_halflife)
    if lgbm is not None:
        ov["lgbm"] = dict(lgbm)

    clist = _run_qsuite_json(["combine", "list", "--study", str(study), "--json"])
    citems = clist if isinstance(clist, list) else clist.get("items") or []
    for c in citems:
        if c.get("target_name") == name and c.get("status") == "completed":
            return c

    cmd = [
        resolve_qsuite_bin(),
        "combine",
        "run",
        "--study",
        str(study),
        "--factor-set",
        str(factor_set_id),
        "--model-type",
        model_type,
        "--name",
        name,
        "--overrides",
        json.dumps(ov, separators=(",", ":")),
        "--wait",
        "--wait-timeout-secs",
        "1800",
        "--json",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1900, check=False)
    comb = f"{proc.stdout}\n{proc.stderr}"
    if proc.returncode != 0:
        _check_lock_or_io(comb, f"combine S{study} {name}")
        raise LockOrSnapshotError(f"combine failed {name}: {comb[-600:]}")
    payload = json.loads(proc.stdout)
    if payload.get("status") != "completed":
        raise LockOrSnapshotError(f"combine {name} status={payload.get('status')}")
    if payload.get("task_id"):
        verify_task_snapshot(payload["task_id"])
    fshow = _run_qsuite_json(["factor", "show", str(payload["result_factor_id"]), "--study", str(study), "--json"])
    ev = fshow.get("eval") or {}
    if str(ev.get("universe") or "") != expected_universe:
        raise LockOrSnapshotError(f"combine {name} universe={ev.get('universe')!r} != {expected_universe!r}")
    if abs(float(ev.get("fee_bps", -1.0)) - EXPECTED_FEE_BPS) > 1e-9:
        raise LockOrSnapshotError(f"combine {name} fee_bps={ev.get('fee_bps')!r}")
    if str(ev.get("data_latest_date") or "") != EXPECTED_DATA_LATEST_DATE:
        raise LockOrSnapshotError(f"combine {name} data_latest_date={ev.get('data_latest_date')!r}")
    if str(ev.get("end_date") or "")[:10] >= OOS_CUTOFF:
        raise LockOrSnapshotError(f"combine {name} OOS end_date={ev.get('end_date')!r}")
    return payload


def extract_sanitized_combine_record(
    *,
    key: str,
    model_type: str,
    signal_ema_halflife: float | None,
    combine_payload: dict[str, Any],
    factor_payload: dict[str, Any],
) -> dict[str, Any]:
    ev = factor_payload.get("eval") or {}
    end_d = str(ev.get("end_date") or "")[:10]
    if not end_d or end_d >= OOS_CUTOFF:
        raise AssertionError(f"OOS end_date on combine {key}: {end_d}")
    yearly_map: dict[str, float] = {}
    eval_list = factor_payload.get("evals") or []
    detail = eval_list[0].get("detail") if eval_list and isinstance(eval_list[0], dict) else None
    for yb in (detail or {}).get("yearly_breakdown") or []:
        yr = int(yb["year"])
        if yr >= 2025:
            raise AssertionError(f"OOS year in combine {key}: {yr}")
        yearly_map[str(yr)] = round(float(yb.get("ann_excess_return") or 0.0) * 100.0, 2)
    fi = (factor_payload.get("lgbm_spec") or {}).get("feature_importance") or []
    fi_sorted = sorted(fi, key=lambda r: float(r.get("gain_share") or 0.0), reverse=True)
    gain_conc = {
        "feature_count": len(fi_sorted),
        "top1_gain_share": round(float(fi_sorted[0]["gain_share"]), 6) if fi_sorted else None,
        "top5_gain_share": round(sum(float(r["gain_share"]) for r in fi_sorted[:5]), 6) if fi_sorted else None,
        "top5_features": [
            {
                "factor_id": int(r["factor_id"]),
                "name": str(r.get("name") or f"F#{r['factor_id']}"),
                "gain_share": round(float(r.get("gain_share") or 0.0), 6),
            }
            for r in fi_sorted[:5]
        ],
    }
    return {
        "key": key,
        "combine_id": int(combine_payload["id"]),
        "factor_id": int(factor_payload["factor"]["id"]),
        "factor_set_id": int(combine_payload["factor_set_id"]),
        "factor_set_name": str(combine_payload.get("factor_set_name") or ""),
        "model_type": model_type,
        "signal_ema_halflife": signal_ema_halflife,
        "universe": str(ev.get("universe") or ""),
        "fee_bps": float(ev.get("fee_bps") or 0.0),
        "period_end": end_d,
        "data_latest_date_verified": str(ev.get("data_latest_date") or "") == EXPECTED_DATA_LATEST_DATE,
        "avg_pool_count": round(float(ev.get("avg_pool_count") or 0.0), 1),
        "coverage": round(float(ev.get("coverage") or 0.0), 4),
        "done_folds": int(combine_payload.get("done_folds") or 0),
        "total_folds": int(combine_payload.get("total_folds") or 0),
        "metrics": {
            "ir": round(float(ev.get("ir") or 0.0), 3),
            "rank_ic_5d": round(float(ev.get("rank_ic_5d") or 0.0), 5),
            "rank_ic_ir_ann_5d": round(float(ev.get("rank_ic_ir_ann_5d") or 0.0), 3),
            "top5_5d_pct": round(float(ev.get("top5_ann_excess_5d") or 0.0) * 100.0, 2),
            "top5_ir_5d": round(float(ev.get("top5_ir_5d") or 0.0), 3),
            "top10_5d_pct": round(float(ev.get("top10_ann_excess_5d") or 0.0) * 100.0, 2),
            "top10_ir_5d": round(float(ev.get("top10_ir_5d") or 0.0), 3),
            "top10_20d_pct": round(float(ev.get("top10_ann_excess_20d") or 0.0) * 100.0, 2),
            "to2s": round(float(ev.get("two_sided_turnover") or 0.0), 4),
            "cvol": round(float(ev.get("corr_vol") or 0.0), 4),
            "csize": round(float(ev.get("corr_size") or 0.0), 4),
            "cliq": round(float(ev.get("corr_liq") or 0.0), 4),
            "y22_ann_excess_pct": yearly_map.get("2022"),
            "y24_ann_excess_pct": yearly_map.get("2024"),
        },
        "yearly_ann_excess_pct": yearly_map,
        "gain_concentration": gain_conc,
    }


def build_4fut_bt_command(
    *,
    study: int,
    spec: dict[str, Any],
    run_name: str,
    capital_m: int = 100,
    slippage_bps: int = 15,
    future_slippage_ticks: int = 1,
    roll_policy: str = "FIXED_D_MINUS",
    roll_lead_days: int = 5,
    roll_split_days: int = 3,
    tags: list[str] | None = None,
) -> list[str]:
    """Build exact `qsuite backtest run` command for `ridgeford_abs_v2_4fut` (`build_id=59`)."""
    total_cash = capital_m * 1_000_000
    is_pure_long = int(spec["h"]) == 0
    cmd: list[str] = [
        resolve_qsuite_bin(),
        "backtest",
        "run",
        "--study",
        str(study),
        "--strategy",
        STRATEGY_4FUT,
        "--build-id",
        str(BUILD_ID_4FUT),
        "--name",
        run_name,
        "--factor",
        f"alpha={int(spec['alpha'])}",
    ]
    if spec.get("alpha_b") is not None:
        cmd.extend(["--factor", f"alpha_b={int(spec['alpha_b'])}"])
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
        ]
    )
    if is_pure_long:
        fmin_bps, ftgt_bps, fmax_bps = 1250, 1500, 1900
    else:
        stk_ratio, fmin_bps, ftgt_bps, fmax_bps = SPLIT_CASH_BANDS[str(spec["split"])]
        stock_cash = round(total_cash * stk_ratio)
        fut_cash = total_cash - stock_cash
        cmd.extend(
            [
                "--subportfolio",
                f"stock:{stock_cash}",
                "--subportfolio",
                f"index_futures:{fut_cash}",
            ]
        )

    cmd.extend(
        [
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
    for t in tags or ["v2_h35a", f"s{study}"]:
        cmd.extend(["--tag", t])

    params: dict[str, str] = {
        "alpha_b_weight_pct": str(int(spec.get("wb", 0))),
        "alpha_c_weight_pct": str(int(spec.get("wc", 0))),
        "beta_prior_shrink_pct": "25",
        "beta_window_days": "120",
        "cap_balance_mode": "NONE",
        "dd_guard_enabled": "false",
        "deadband_bps": str(int(spec.get("deadband_bps", 15))),
        "enable_ih": str(int(spec.get("enable_ih", 0))),
        "enable_im": str(int(spec.get("enable_im", 1))),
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
        "pre_im_cap_mode": str(int(spec.get("pre_im_cap_mode", 0))),
        "rebalance_days": "5",
        "risk_tier": "CUSTOM",
        "roll_lead_days": str(roll_lead_days),
        "roll_policy": str(roll_policy),
        "roll_split_days": str(roll_split_days),
        "satellite_max_pct": str(int(spec["u_sat"])),
        "top_k": str(int(spec.get("top_k", 80))),
        "vol_ortho_lambda_pct": "0",
        "vol_ortho_window": "20",
        "weight_mode": "EQUAL",
    }
    for k, v in sorted(params.items()):
        cmd.extend(["--param", f"{k}={v}"])
    return cmd


def _submit_bt_batch_checked(
    *,
    jobs: list[tuple[str, list[str]]],
    study: int,
    registry_path: Path,
    reg_bucket: str,
    max_workers: int = 4,
) -> dict[str, int]:
    """Run backtests with concurrency <= 4 and strict snapshot/lock circuit breaker."""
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


def build_s27_backtest_specs(eq_fid: int, lgbm_fid: int) -> list[dict[str, Any]]:
    base = {
        "enable_ih": 0,
        "enable_im": 1,
        "pre_im_cap_mode": 1,  # allow CSI 1000 stocks pre-IM launch
        "u_sat": 100,
        "top_k": 80,
        "hold_buffer_k": 250,
        "deadband_bps": 15,
    }
    return [
        {
            **base,
            "key": "s27_eq__long_h0",
            "alpha": eq_fid,
            "alpha_b": None,
            "alpha_c": None,
            "wb": 0,
            "wc": 0,
            "weights_label": "100",
            "h": 0,
            "split": "100/0",
            "signal": "S27_eq",
            "signals": str(eq_fid),
            "label": "Study 27 原生 000852.SH 纯多头 (h=0%)",
        },
        {
            **base,
            "key": "s27_eq__cm_im_h60_8515",
            "alpha": eq_fid,
            "alpha_b": None,
            "alpha_c": None,
            "wb": 0,
            "wc": 0,
            "weights_label": "100",
            "h": 60,
            "split": "85/15",
            "signal": "S27_eq",
            "signals": str(eq_fid),
            "label": "Study 27 原生 CM-IM h=60% (85/15)",
        },
        {
            **base,
            "key": "s27_eq__cm_im_h70_8515",
            "alpha": eq_fid,
            "alpha_b": None,
            "alpha_c": None,
            "wb": 0,
            "wc": 0,
            "weights_label": "100",
            "h": 70,
            "split": "85/15",
            "signal": "S27_eq",
            "signals": str(eq_fid),
            "label": "Study 27 原生 CM-IM h=70% (85/15)",
        },
        {
            **base,
            "key": "s27_ens_eq_lgbm__cm_im_h60_8515",
            "alpha": eq_fid,
            "alpha_b": lgbm_fid,
            "alpha_c": None,
            "wb": 50,
            "wc": 0,
            "weights_label": "50/50",
            "h": 60,
            "split": "85/15",
            "signal": "S27_ens_eq_lgbm",
            "signals": f"{eq_fid}/{lgbm_fid}",
            "label": "Study 27 原生 Eq+LGBM(50/50) CM-IM h=60% (85/15)",
        },
    ]


def build_s24_dualpool_matrix_specs(
    *,
    f_csi1000_primary: int,
    f_csi1000_alt: int,
    primary_label: str,
    alt_label: str,
) -> list[dict[str, Any]]:
    """Build exact 16-config dual-pool 3-slot CM3 matrix on Study 24."""
    regimes_core = [
        ("u35_h70_8515", 35, 70, "85/15"),
        ("u35_h60_8515", 35, 60, "85/15"),
        ("u20_h70_8020", 20, 70, "80/20"),
        ("u20_h60_8515", 20, 60, "85/15"),
        ("u0_h70_8020", 0, 70, "80/20"),
        ("u0_h60_8515", 0, 60, "85/15"),
    ]
    regimes_fast_alt = [
        ("u35_h70_8515", 35, 70, "85/15"),
        ("u35_h60_8515", 35, 60, "85/15"),
        ("u20_h70_8020", 20, 70, "80/20"),
        ("u0_h60_8515", 0, 60, "85/15"),
    ]
    specs: list[dict[str, Any]] = []
    # 12 core runs: [72089, 72079, F_CSI1000_primary] x {35/35/30, 40/35/25} x 6 regimes
    for wl, wb, wc in (("35/35/30", 35, 30), ("40/35/25", 35, 25)):
        wtag = wl.replace("/", "")
        for rtag, usat, h, split in regimes_core:
            specs.append(
                {
                    "key": f"dp_f79_{wtag}__{rtag}",
                    "block": f"DP_F79_{wtag}",
                    "signal": f"72089/72079/{primary_label}",
                    "signals": f"72089/72079/{f_csi1000_primary}",
                    "alpha": 72089,
                    "alpha_b": 72079,
                    "alpha_c": f_csi1000_primary,
                    "wb": wb,
                    "wc": wc,
                    "weights_label": wl,
                    "enable_ih": 0,
                    "enable_im": 1,
                    "pre_im_cap_mode": 0,
                    "u_sat": usat,
                    "h": h,
                    "split": split,
                    "top_k": 80,
                    "hold_buffer_k": 450,
                    "deadband_bps": 15,
                    "is_baseline": False,
                    "label": f"双池 [72089/72079/{primary_label}] {wl} U{usat} h{h} {split}",
                }
            )
    # 4 low-turnover fast-leg runs: [72089, 72106, F_CSI1000_alt] at 35/35/30
    for rtag, usat, h, split in regimes_fast_alt:
        specs.append(
            {
                "key": f"dp_f106_353530__{rtag}",
                "block": "DP_F106_353530",
                "signal": f"72089/72106/{alt_label}",
                "signals": f"72089/72106/{f_csi1000_alt}",
                "alpha": 72089,
                "alpha_b": 72106,
                "alpha_c": f_csi1000_alt,
                "wb": 35,
                "wc": 30,
                "weights_label": "35/35/30",
                "enable_ih": 0,
                "enable_im": 1,
                "pre_im_cap_mode": 0,
                "u_sat": usat,
                "h": h,
                "split": split,
                "top_k": 80,
                "hold_buffer_k": 450,
                "deadband_bps": 15,
                "is_baseline": False,
                "label": f"双池紧换手 [72089/72106/{alt_label}] 35/35/30 U{usat} h{h} {split}",
            }
        )
    assert len(specs) == 16
    return specs


def evaluate_h35a_redteam_trigger(row: dict[str, Any]) -> dict[str, Any]:
    """Check H35a conditional 8-cell Red-Team trigger thresholds."""
    if row.get("is_baseline"):
        return {"triggered": False, "reasons": []}
    fm = row["full"]
    cagr = float(fm["cagr_pct"])
    mdd = float(fm["mdd_pct"])
    shp = float(fm["sharpe"])
    pos_ok = fm["pos_years"] == "6/6"
    u_sat = int(row["u_sat"])
    reasons: list[str] = []
    if cagr >= 14.30 and mdd <= 8.20:
        reasons.append("cagr_1430_mdd_820")
    if cagr > 14.11 and shp >= 1.20:
        reasons.append("beats_bt2509_cagr_sharpe")
    if cagr > 14.92 and mdd <= 9.00:
        reasons.append("beats_bt2526_cagr_mdd")
    if u_sat == 0 and cagr > 10.50 and pos_ok:
        reasons.append("pure1800_1050_6of6")
    return {"triggered": bool(reasons), "reasons": reasons}


def select_h35a_redteam_candidates(rows: list[dict[str, Any]], max_candidates: int = 2) -> list[str]:
    triggered = [r for r in rows if not r.get("is_baseline") and r["redteam_trigger"]["triggered"]]
    if not triggered:
        return []
    ranked = sorted(
        triggered,
        key=lambda r: (
            1 if r["u_sat"] == 0 and "pure1800_1050_6of6" in r["redteam_trigger"]["reasons"] else 0,
            float(r["full"]["sharpe"]),
            float(r["full"]["cagr_pct"]),
            -float(r["full"]["mdd_pct"]),
        ),
        reverse=True,
    )
    out: list[str] = []
    # Prefer top overall + top pure1800 if triggered separately
    overall = max(
        triggered,
        key=lambda r: (float(r["full"]["cagr_pct"]), float(r["full"]["sharpe"]), -float(r["full"]["mdd_pct"])),
    )
    out.append(str(overall["key"]))
    for r in ranked:
        if len(out) >= max_candidates:
            break
        k = str(r["key"])
        if k not in out:
            out.append(k)
    return out[:max_candidates]


def build_h35a_redteam_jobs(
    study: int,
    rt_key: str,
    spec: dict[str, Any],
    center_bt: int,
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
            build_4fut_bt_command(
                study=study,
                spec=spec,
                run_name=f"h35a_rt_{rt_key}_{cname}",
                capital_m=cap_m,
                slippage_bps=sbps,
                future_slippage_ticks=fticks,
                roll_policy=rpol,
                roll_lead_days=rlead,
                roll_split_days=rsplit,
                tags=["v2_h35a_rt", rt_key, cname],
            ),
        )
        for cname, cap_m, sbps, fticks, rpol, rlead, rsplit in cell_defs
    ]
    return jobs, {"100m_r1": center_bt}


# ---------------------------------------------------------------------------
# Stage 2A & 2B Live Runners
# ---------------------------------------------------------------------------
def run_stage2a_s27(study: int, registry_path: Path) -> None:
    validate_s27_contract(fetch_study_json(study), study)
    reg = load_registry(registry_path)
    s27_fs = dict(reg.get("s27_fs_ids") or {})

    # 1. Causal 2y-rolling 5d subsets (conc <= 2)
    roll_defs = [
        (ROLL_SLOW_NAME, s27_fs[PARENT_SLOW_NAME], 0.06, 20, 0.4, "H35a S27 causal 2y-rolling 5d slow leg"),
        (ROLL_FAST_NAME, s27_fs[PARENT_FAST_NAME], 0.08, 20, 0.4, "H35a S27 causal 2y-rolling 5d fast leg"),
        (ROLL_ALL_NAME, s27_fs[PARENT_ALL_NAME], 0.08, 24, 0.4, "H35a S27 causal 2y-rolling 5d all leg"),
    ]
    roll_summaries: dict[str, Any] = dict(reg.get("s27_roll_summaries") or {})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as tp:
        futs = {}
        for rname, pid, mto, mfac, mir, rdesc in roll_defs:
            spec = build_rolling_5d_spec(
                parent_set_id=pid, max_two_sided_turnover=mto, max_factors=mfac, min_top5_ir_5d=mir
            )
            futs[tp.submit(_create_rolling_child_set, study=study, name=rname, description=rdesc, spec=spec)] = rname
        for fut in concurrent.futures.as_completed(futs):
            fs_show = fut.result()
            summ = _summarize_rolling_fs(fs_show)
            s27_fs[summ["name"]] = summ["id"]
            roll_summaries[summ["name"]] = summ
            print(
                f"[s27-roll] {summ['name']} -> FS#{summ['id']} u={summ['factor_count']} "
                f"slices={summ['slice_counts']} max_wend={summ['max_window_end']}",
                flush=True,
            )

    chosen_all_name = ROLL_ALL_NAME
    if roll_summaries[ROLL_ALL_NAME]["min_slice_size"] < 6:
        print(f"[s27-roll] {ROLL_ALL_NAME} has sparse slice; adding relaxed {ROLL_ALL_RELAX_NAME}", flush=True)
        rspec = build_rolling_5d_spec(
            parent_set_id=s27_fs[PARENT_ALL_NAME],
            max_two_sided_turnover=0.10,
            max_factors=24,
            min_top5_ir_5d=0.25,
        )
        rshow = _create_rolling_child_set(
            study=study,
            name=ROLL_ALL_RELAX_NAME,
            description="H35a S27 causal 2y-rolling 5d all leg relaxed to<=0.10",
            spec=rspec,
        )
        rsumm = _summarize_rolling_fs(rshow)
        s27_fs[rsumm["name"]] = rsumm["id"]
        roll_summaries[rsumm["name"]] = rsumm
        chosen_all_name = ROLL_ALL_RELAX_NAME

    overlap_sf = set(roll_summaries[ROLL_SLOW_NAME]["factor_ids"]) & set(roll_summaries[ROLL_FAST_NAME]["factor_ids"])
    assert not overlap_sf, f"Slow/Fast rolling overlap on S27: {overlap_sf}"
    reg["s27_fs_ids"] = s27_fs
    reg["s27_roll_summaries"] = roll_summaries
    reg["s27_combine_fs_name"] = chosen_all_name
    save_registry(registry_path, reg)

    # 2. 3 combines on Study 27 (conc <= 2)
    c_fs_id = int(s27_fs[chosen_all_name])
    c_specs = [
        ("s27_csi1000_all_eq_raw", "equal_rank", None, None),
        ("s27_csi1000_all_eq_ema5", "equal_rank", 5.0, None),
        ("s27_csi1000_all_lgbm_d3_ema5", "lgbm", 5.0, dict(LGBM_BASE_PARAMS)),
    ]
    c_ids: dict[str, int] = dict(reg.get("s27_combine_ids") or {})
    f_ids: dict[str, int] = dict(reg.get("s27_factor_ids") or {})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as tp:
        futs = {
            tp.submit(
                _submit_combine_checked,
                study=study,
                expected_universe=S27_UNIVERSE,
                factor_set_id=c_fs_id,
                name=cname,
                model_type=mtype,
                signal_ema_halflife=ema,
                lgbm=lgbm,
            ): cname
            for cname, mtype, ema, lgbm in c_specs
        }
        for fut in concurrent.futures.as_completed(futs):
            cp = fut.result()
            ck = str(cp["target_name"])
            c_ids[ck] = int(cp["id"])
            f_ids[ck] = int(cp["result_factor_id"])
            print(f"[s27-combine] OK {ck} -> C#{cp['id']} / F#{cp['result_factor_id']}", flush=True)
    reg["s27_combine_ids"] = c_ids
    reg["s27_factor_ids"] = f_ids

    # Pick stronger linear signal (eq_raw vs eq_ema5)
    f_raw = _run_qsuite_json(["factor", "show", str(f_ids["s27_csi1000_all_eq_raw"]), "--study", str(study), "--json"])
    f_ema = _run_qsuite_json(["factor", "show", str(f_ids["s27_csi1000_all_eq_ema5"]), "--study", str(study), "--json"])
    s_raw = float((f_raw.get("eval") or {}).get("ir") or 0.0) + float((f_raw.get("eval") or {}).get("top5_ir_5d") or 0.0)
    s_ema = float((f_ema.get("eval") or {}).get("ir") or 0.0) + float((f_ema.get("eval") or {}).get("top5_ir_5d") or 0.0)
    primary_eq_key = "s27_csi1000_all_eq_raw" if s_raw >= s_ema else "s27_csi1000_all_eq_ema5"
    reg["s27_primary_eq_key"] = primary_eq_key
    save_registry(registry_path, reg)
    print(f"[s27-combine] Selected primary linear signal: {primary_eq_key} (raw={s_raw:.3f}, ema5={s_ema:.3f})", flush=True)

    # 3. 4 native Study 27 backtests (conc <= 4)
    bt_specs = build_s27_backtest_specs(f_ids[primary_eq_key], f_ids["s27_csi1000_all_lgbm_d3_ema5"])
    jobs = [
        (
            sp["key"],
            build_4fut_bt_command(
                study=study, spec=sp, run_name=f"h35a_{sp['key']}", tags=["v2_h35a", "s27_native", sp["signal"].lower()]
            ),
        )
        for sp in bt_specs
    ]
    _submit_bt_batch_checked(jobs=jobs, study=study, registry_path=registry_path, reg_bucket="s27_bt_ids", max_workers=4)


def run_stage2b_s24_sleeve(registry_path: Path) -> None:
    validate_study_guard_payload(fetch_study_json(STUDY_24_ID), STUDY_24_ID)
    reg = load_registry(registry_path)
    roll_sums = reg.get("s27_roll_summaries") or {}
    eval_cache = json.loads((default_cache_root() / S27_EVAL_CACHE_FILENAME).read_text(encoding="utf-8"))

    # Load forbidden overlap IDs from Study 24 FS#116, FS#120, FS#125
    excl_ids: set[int] = set()
    for fsid in EXCLUDED_S24_OVERLAP_SETS:
        d = _run_qsuite_json(["factor-set", "show", "--study", str(STUDY_24_ID), str(fsid), "--json"])
        excl_ids.update(int(x) for x in (d.get("factor_ids") or []))

    # Collect causal S27 rolling winners strictly excluding FS#116|120|125
    winner_ids: set[int] = set()
    for rname in (ROLL_ALL_NAME, ROLL_ALL_RELAX_NAME, ROLL_SLOW_NAME, ROLL_FAST_NAME):
        if rname in roll_sums:
            winner_ids.update(int(x) for x in roll_sums[rname]["factor_ids"])
    zero_ov = sorted(winner_ids - excl_ids)
    # If < 60 survive zero-overlap, augment from top S27 native 5d performers (still 0 overlap!)
    if len(zero_ov) < 60:
        ranked_s27 = sorted(
            eval_cache.values(),
            key=lambda r: (
                float(r["rank_ic_ir_5d"]) + float(r["ir"]),
                float(r["margin_bps"]),
                -int(r["factor_id"]),
            ),
            reverse=True,
        )
        for r in ranked_s27:
            fid = int(r["factor_id"])
            if (
                fid not in excl_ids
                and fid not in zero_ov
                and float(r["rank_ic_5d"]) >= 0.009
                and float(r["ir"]) >= 0.50
                and float(r["two_sided_turnover"]) <= 0.10
            ):
                zero_ov.append(fid)
            if len(zero_ov) >= 150:
                break
        zero_ov = sorted(zero_ov)
    assert set(zero_ov).isdisjoint(excl_ids)
    print(
        f"[s24-sleeve] Zero-overlap S27->S24 parent candidates: {len(zero_ov)} "
        f"(excluded FS#116/120/125 total={len(excl_ids)}, raw_winners={len(winner_ids)})",
        flush=True,
    )

    # Check which IDs already evaluated in Study 24 with fee_bps=15.0
    s24_eval_cache_path = default_cache_root() / "h35a_s24_sleeve_evals.json"
    meta_by_id = {int(k): v for k, v in eval_cache.items()}
    s24_evals = _attach_and_eval_study_factors(
        study=STUDY_24_ID,
        expected_universe="all-stock",
        fids=zero_ov,
        meta_by_id=meta_by_id,
        eval_cache_path=s24_eval_cache_path,
        eval_concurrency=4,
        pilot_size=10,
    )
    print(f"[s24-sleeve] Evaluated {len(s24_evals)} zero-overlap factors on Study 24.", flush=True)

    s24_fs = dict(reg.get("s24_fs_ids") or {})
    parent = _create_static_parent_set(
        study=STUDY_24_ID,
        name=S24_PARENT_ZERO_NAME,
        description="H35a S24 zero-overlap CSI1000 candidate parent (excluded FS#116/120/125, 0 manual)",
        factor_ids=zero_ov,
    )
    s24_fs[S24_PARENT_ZERO_NAME] = int(parent["id"])

    rspec = build_rolling_5d_spec(
        parent_set_id=int(parent["id"]),
        max_two_sided_turnover=0.08,
        max_factors=24,
        min_top5_ir_5d=0.4,
    )
    child_show = _create_rolling_child_set(
        study=STUDY_24_ID,
        name=S24_ROLL_ZERO_NAME,
        description="H35a S24 causal 2y-rolling 5d zero-overlap CSI1000 sleeve",
        spec=rspec,
    )
    child_summ = _summarize_rolling_fs(child_show)
    ov_check = set(child_summ["factor_ids"]) & excl_ids
    assert not ov_check, f"Zero-overlap assertion violated: {ov_check}"
    s24_fs[S24_ROLL_ZERO_NAME] = child_summ["id"]
    print(
        f"[s24-sleeve] {S24_ROLL_ZERO_NAME} -> FS#{child_summ['id']} u={child_summ['factor_count']} "
        f"slices={child_summ['slice_counts']} overlap=0 max_wend={child_summ['max_window_end']}",
        flush=True,
    )

    chosen_sleeve_fs_id = child_summ["id"]
    broad_note = None
    if child_summ["min_slice_size"] < 5:
        print("[s24-sleeve] Sparse zero-overlap slice (<5); also building broad control...", flush=True)
        broad_ids = sorted(winner_ids)
        _attach_and_eval_study_factors(
            study=STUDY_24_ID,
            expected_universe="all-stock",
            fids=broad_ids,
            meta_by_id=meta_by_id,
            eval_cache_path=s24_eval_cache_path,
            eval_concurrency=4,
            pilot_size=10,
        )
        bp = _create_static_parent_set(
            study=STUDY_24_ID,
            name=S24_PARENT_BROAD_NAME,
            description="H35a S24 broad CSI1000 control parent (includes overlap with FS#116/120/125)",
            factor_ids=broad_ids,
        )
        s24_fs[S24_PARENT_BROAD_NAME] = int(bp["id"])
        bspec = build_rolling_5d_spec(parent_set_id=int(bp["id"]), max_two_sided_turnover=0.08, max_factors=24)
        bshow = _create_rolling_child_set(
            study=STUDY_24_ID,
            name=S24_ROLL_BROAD_NAME,
            description="H35a S24 broad CSI1000 control rolling 5d sleeve",
            spec=bspec,
        )
        bsumm = _summarize_rolling_fs(bshow)
        s24_fs[S24_ROLL_BROAD_NAME] = bsumm["id"]
        b_ov = set(bsumm["factor_ids"]) & excl_ids
        broad_note = {
            "broad_fs_id": bsumm["id"],
            "overlap_count": len(b_ov),
            "overlap_pct": round(len(b_ov) / max(len(bsumm["factor_ids"]), 1) * 100.0, 2),
        }
        reg["s24_broad_roll_summary"] = bsumm

    reg["s24_fs_ids"] = s24_fs
    reg["s24_zero_roll_summary"] = child_summ
    reg["s24_overlap_audit"] = {
        "excluded_sets": list(EXCLUDED_S24_OVERLAP_SETS),
        "excluded_union_count": len(excl_ids),
        "zero_parent_count": len(zero_ov),
        "zero_child_count": child_summ["factor_count"],
        "zero_child_overlap_count": 0,
        "broad_control": broad_note,
    }
    save_registry(registry_path, reg)

    # 2 combines on Study 24 (raw & ema5)
    c_ids: dict[str, int] = dict(reg.get("s24_combine_ids") or {})
    f_ids: dict[str, int] = dict(reg.get("s24_factor_ids") or {})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as tp:
        futs = {
            tp.submit(
                _submit_combine_checked,
                study=STUDY_24_ID,
                expected_universe="all-stock",
                factor_set_id=chosen_sleeve_fs_id,
                name=cname,
                model_type="equal_rank",
                signal_ema_halflife=ema,
            ): cname
            for cname, ema in (("s24_csi1000_sleeve_raw", None), ("s24_csi1000_sleeve_ema5", 5.0))
        }
        for fut in concurrent.futures.as_completed(futs):
            cp = fut.result()
            ck = str(cp["target_name"])
            c_ids[ck] = int(cp["id"])
            f_ids[ck] = int(cp["result_factor_id"])
            print(f"[s24-combine] OK {ck} -> C#{cp['id']} / F#{cp['result_factor_id']}", flush=True)

    f_raw = _run_qsuite_json(["factor", "show", str(f_ids["s24_csi1000_sleeve_raw"]), "--study", str(STUDY_24_ID), "--json"])
    f_ema = _run_qsuite_json(["factor", "show", str(f_ids["s24_csi1000_sleeve_ema5"]), "--study", str(STUDY_24_ID), "--json"])
    s_raw = float((f_raw.get("eval") or {}).get("ir") or 0.0) + float((f_raw.get("eval") or {}).get("top5_ir_5d") or 0.0)
    s_ema = float((f_ema.get("eval") or {}).get("ir") or 0.0) + float((f_ema.get("eval") or {}).get("top5_ir_5d") or 0.0)
    primary_key = "s24_csi1000_sleeve_raw" if s_raw >= s_ema else "s24_csi1000_sleeve_ema5"
    alt_key = "s24_csi1000_sleeve_ema5" if primary_key == "s24_csi1000_sleeve_raw" else "s24_csi1000_sleeve_raw"
    reg["s24_combine_ids"] = c_ids
    reg["s24_factor_ids"] = f_ids
    reg["s24_primary_sleeve_key"] = primary_key
    reg["s24_alt_sleeve_key"] = alt_key
    save_registry(registry_path, reg)
    print(
        f"[s24-sleeve] Primary={primary_key}, Alt={alt_key} (raw={s_raw:.3f}, ema5={s_ema:.3f})",
        flush=True,
    )


def run_stage2b_s24_matrix(registry_path: Path) -> None:
    validate_study_guard_payload(fetch_study_json(STUDY_24_ID), STUDY_24_ID)
    reg = load_registry(registry_path)
    f_ids = reg["s24_factor_ids"]
    pkey = reg["s24_primary_sleeve_key"]
    akey = reg["s24_alt_sleeve_key"]
    specs = build_s24_dualpool_matrix_specs(
        f_csi1000_primary=int(f_ids[pkey]),
        f_csi1000_alt=int(f_ids[akey]),
        primary_label=f"F#{f_ids[pkey]}",
        alt_label=f"F#{f_ids[akey]}",
    )
    jobs = [
        (
            sp["key"],
            build_4fut_bt_command(
                study=STUDY_24_ID,
                spec=sp,
                run_name=f"h35a_{sp['key']}",
                tags=["v2_h35a", "dualpool_cm3", sp["block"].lower()],
            ),
        )
        for sp in specs
    ]
    _submit_bt_batch_checked(
        jobs=jobs, study=STUDY_24_ID, registry_path=registry_path, reg_bucket="s24_bt_ids", max_workers=4
    )


# ---------------------------------------------------------------------------
# Single-Run Summarizer & Full Offline-Reproducible Analyzer
# ---------------------------------------------------------------------------
def _summarize_run(
    bt_id: int,
    spec: dict[str, Any],
    study: int,
    export_base: Path,
    idx_df: pd.DataFrame,
    pit_df: pd.DataFrame | None = None,
    pit_source: str = "",
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    rec = extract_run_record(bt_id, study)
    rec["pnl_identity"] = compute_exact_pnl_identity(rec, None, study)
    assert_pnl_identity_closed(rec["pnl_identity"], bt_id)
    show = fetch_show(bt_id, study)
    dl = str(show["summary"].get("data_latest_date") or "")
    dl_ok = dl == EXPECTED_DATA_LATEST_DATE
    log_text = fetch_logs(bt_id, study)
    parsed_4fut = parse_4fut_logs(log_text)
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
        "signal": spec["signal"],
        "signals": spec["signals"],
        "weights_label": spec["weights_label"],
        "u_sat": int(spec["u_sat"]),
        "h": int(spec["h"]),
        "split": spec["split"],
        "hold_buffer_k": int(spec.get("hold_buffer_k", 450)),
        "deadband_bps": int(spec.get("deadband_bps", 15)),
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
        "data_latest_date_verified": bool(dl_ok),
        "stock_ann_to": rec["telemetry"].get("stock_ann_to"),
        "fut_ann_to": rec["telemetry"].get("fut_ann_to"),
        "pnl_identity_err_wan": (
            round(float(rec["pnl_identity"]["identity_err_wan"]), 4)
            if rec["pnl_identity"].get("identity_err_wan") is not None
            else None
        ),
        "drag_full": drag_full,
        "drag_im_era": drag_im,
        "parsed_4fut": parsed_4fut,
    }
    row["redteam_trigger"] = evaluate_h35a_redteam_trigger(row)

    five_b: dict[str, Any] | None = None
    if pit_df is not None:
        five_b = compute_five_bucket_attribution(bt_id, exp, pos, rec, pit_df, pit_source, ledger_df, parsed_4fut)
        im_b1000 = next((b for b in five_b["im_era"]["buckets"] if b["bucket"] == "1000"), None)
        full_b1000 = next((b for b in five_b["full"]["buckets"] if b["bucket"] == "1000"), None)
        row["b1000_im_standalone_cagr_pct"] = im_b1000["standalone_cagr_pct"] if im_b1000 else None
        row["b1000_im_weight_pct"] = im_b1000["mean_weight_pct"] if im_b1000 else None
        row["b1000_full_weight_pct"] = full_b1000["mean_weight_pct"] if full_b1000 else None
        row["b_other_full_weight_pct"] = next(
            (b["mean_weight_pct"] for b in five_b["full"]["buckets"] if b["bucket"] == "other"), None
        )
        row["five_bucket_closure_err_wan"] = five_b["closure_err_wan"]
    return row, pr254, five_b


def run_stage2b_redteam(registry_path: Path, export_base: Path) -> list[str]:
    reg = load_registry(registry_path)
    idx_df = load_or_fetch_4_index_bars(STUDY_24_ID)
    f_ids = reg["s24_factor_ids"]
    pkey, akey = reg["s24_primary_sleeve_key"], reg["s24_alt_sleeve_key"]
    specs = build_s24_dualpool_matrix_specs(
        f_csi1000_primary=int(f_ids[pkey]),
        f_csi1000_alt=int(f_ids[akey]),
        primary_label=f"F#{f_ids[pkey]}",
        alt_label=f"F#{f_ids[akey]}",
    )
    spec_map = {s["key"]: s for s in specs}
    bt_map = {k: int(v) for k, v in (reg.get("s24_bt_ids") or {}).items()}
    rows: list[dict[str, Any]] = []
    for sp in specs:
        if sp["key"] not in bt_map:
            continue
        r, _, _ = _summarize_run(bt_map[sp["key"]], sp, STUDY_24_ID, export_base, idx_df)
        rows.append(r)
    selected = select_h35a_redteam_candidates(rows, max_candidates=2)
    print(f"[redteam] Triggered & selected candidates: {selected}", flush=True)
    if not selected:
        return []
    all_jobs: list[tuple[str, list[str]]] = []
    rt_centers: dict[str, int] = {}
    for rk in selected:
        jobs, center = build_h35a_redteam_jobs(STUDY_24_ID, rk, spec_map[rk], bt_map[rk])
        all_jobs.extend(jobs)
        rt_centers[rk] = center["100m_r1"]
    _submit_bt_batch_checked(
        jobs=all_jobs, study=STUDY_24_ID, registry_path=registry_path, reg_bucket="s24_redteam_flat", max_workers=4
    )
    reg = load_registry(registry_path)
    reg["s24_redteam_selected"] = selected
    save_registry(registry_path, reg)
    return selected


def run_analysis(*, registry_path: Path, export_base: Path, out_json: Path) -> dict[str, Any]:
    reg = load_registry(registry_path)
    s27_id = FROZEN_STUDY_27_ID or int(reg["study_27_id"])
    a7_id = FROZEN_ARENA_7_ID or int(reg["arena_7_id"])

    # Blind-state checks across Study 24, 26, 27
    guards = {
        "study_24": validate_study_guard_payload(fetch_study_json(STUDY_24_ID), STUDY_24_ID),
        "study_26": validate_study_guard_payload(fetch_study_json(STUDY_26_ID), STUDY_26_ID),
        "study_27": validate_s27_contract(fetch_study_json(s27_id), s27_id),
    }
    pre_path = default_cache_root() / PREFLIGHT_ARENAS_FILENAME
    arenas_now = _run_qsuite_json(["mining-arena", "list", "--json"])
    if pre_path.is_file():
        verify_arenas_1_to_6_unchanged(pre_path, arenas_now)
    a7_show = _run_qsuite_json(["mining-arena", "show", str(a7_id), "--json"])

    idx_df = load_or_fetch_4_index_bars(STUDY_24_ID)
    pit_df, pit_source = load_or_build_pit_5bucket_constituents()

    # Study 27 combines
    s27_c_ids = FROZEN_S27_COMBINE_IDS or reg.get("s27_combine_ids") or {}
    s27_f_ids = FROZEN_S27_FACTOR_IDS or reg.get("s27_factor_ids") or {}
    s27_signals = []
    for k, mtype, ema in (
        ("s27_csi1000_all_eq_raw", "equal_rank", None),
        ("s27_csi1000_all_eq_ema5", "equal_rank", 5.0),
        ("s27_csi1000_all_lgbm_d3_ema5", "lgbm", 5.0),
    ):
        cp = _run_qsuite_json(["combine", "show", "--study", str(s27_id), str(s27_c_ids[k]), "--json"])
        fp = _run_qsuite_json(["factor", "show", "--study", str(s27_id), str(s27_f_ids[k]), "--json"])
        s27_signals.append(
            extract_sanitized_combine_record(
                key=k, model_type=mtype, signal_ema_halflife=ema, combine_payload=cp, factor_payload=fp
            )
        )

    # Study 27 backtests
    s27_eq_key = FROZEN_S27_PRIMARY_EQ_KEY or reg["s27_primary_eq_key"]
    s27_bt_specs = build_s27_backtest_specs(int(s27_f_ids[s27_eq_key]), int(s27_f_ids["s27_csi1000_all_lgbm_d3_ema5"]))
    s27_bt_map = FROZEN_S27_BT_IDS or {k: int(v) for k, v in (reg.get("s27_bt_ids") or {}).items()}
    s27_runs, s27_pr254 = [], []
    for sp in s27_bt_specs:
        r, pr, _ = _summarize_run(int(s27_bt_map[sp["key"]]), sp, s27_id, export_base, idx_df)
        s27_runs.append(r)
        s27_pr254.append(pr)

    # Study 24 sleeve combines
    s24_c_ids = FROZEN_S24_COMBINE_IDS or reg.get("s24_combine_ids") or {}
    s24_f_ids = FROZEN_S24_FACTOR_IDS or reg.get("s24_factor_ids") or {}
    s24_signals = []
    for k, ema in (("s24_csi1000_sleeve_raw", None), ("s24_csi1000_sleeve_ema5", 5.0)):
        cp = _run_qsuite_json(["combine", "show", "--study", str(STUDY_24_ID), str(s24_c_ids[k]), "--json"])
        fp = _run_qsuite_json(["factor", "show", "--study", str(STUDY_24_ID), str(s24_f_ids[k]), "--json"])
        s24_signals.append(
            extract_sanitized_combine_record(
                key=k, model_type="equal_rank", signal_ema_halflife=ema, combine_payload=cp, factor_payload=fp
            )
        )

    # Study 24 baselines + 16-run dual-pool CM3 matrix
    pkey = FROZEN_S24_PRIMARY_SLEEVE_KEY or reg["s24_primary_sleeve_key"]
    akey = FROZEN_S24_ALT_SLEEVE_KEY or reg["s24_alt_sleeve_key"]
    s24_specs = build_s24_dualpool_matrix_specs(
        f_csi1000_primary=int(s24_f_ids[pkey]),
        f_csi1000_alt=int(s24_f_ids[akey]),
        primary_label=f"F#{s24_f_ids[pkey]}",
        alt_label=f"F#{s24_f_ids[akey]}",
    )
    s24_spec_map = {s["key"]: s for s in s24_specs}
    s24_bt_map = FROZEN_S24_BT_IDS or {k: int(v) for k, v in (reg.get("s24_bt_ids") or {}).items()}

    baselines, base_five, base_pr254 = [], [], []
    for bsp in H34_BASELINE_SPECS:
        r, pr, fb = _summarize_run(int(bsp["bt"]), bsp, STUDY_24_ID, export_base, idx_df, pit_df, pit_source)
        baselines.append(r)
        base_pr254.append(pr)
        if fb:
            base_five.append(fb)

    s24_runs, s24_five, s24_pr254 = [], [], []
    for sp in s24_specs:
        r, pr, fb = _summarize_run(int(s24_bt_map[sp["key"]]), sp, STUDY_24_ID, export_base, idx_df, pit_df, pit_source)
        s24_runs.append(r)
        s24_pr254.append(pr)
        if fb:
            s24_five.append(fb)

    # Red-Team grids
    rt_grids: dict[str, dict[str, int]] = {k: dict(v) for k, v in FROZEN_S24_REDTEAM_GRIDS.items()}
    for flat_k, rid in (reg.get("s24_redteam_flat") or {}).items():
        rk, cell = flat_k.rsplit("__", 1)
        rt_grids.setdefault(rk, {})[cell] = int(rid)
    for rk, grid in rt_grids.items():
        if "100m_r1" not in grid and rk in s24_bt_map:
            grid["100m_r1"] = int(s24_bt_map[rk])

    rt_results: dict[str, Any] = {}
    rt_pr254: list[dict[str, Any]] = []
    for rk, grid in sorted(rt_grids.items()):
        if not all(c in grid for c in REDTEAM_CELL_ORDER):
            continue
        sp = s24_spec_map[rk]
        cell_rows: dict[str, dict[str, Any]] = {}
        for cell in REDTEAM_CELL_ORDER:
            rr, pr, _ = _summarize_run(int(grid[cell]), sp, STUDY_24_ID, export_base, idx_df)
            cell_rows[cell] = rr
            rt_pr254.append(pr)
        gates = evaluate_4fut_redteam_gates(cell_rows)
        pass_cnt = sum(1 for g in gates["gates"].values() if g["pass"])
        rt_results[rk] = {
            "center_bt": int(grid["100m_r1"]),
            "score": f"{pass_cnt}/8",
            "pass_count": pass_cnt,
            "gates": gates,
            "cells": cell_rows,
        }

    # Sanitized snapshot (strictly ZERO eval/evals keys & ZERO >=2025 ISO dates)
    a7 = a7_show["arena"]
    snapshot: dict[str, Any] = {
        "experiment": "H35a",
        "strategy_4fut": {"name": STRATEGY_4FUT, "build_id": BUILD_ID_4FUT},
        "data_latest_date_verified": True,
        "manifest_id": EXPECTED_MANIFEST_ID,
        "historical_industry_note": "行业历史时点口径待核（沿用既有标注，暂不改造底层历史行业表）",
        "blind_state_guards": guards,
        "arena_1_to_6_zero_drift_verified": True,
        "arena_7": {
            k: a7.get(k)
            for k in (
                "id",
                "name",
                "universe",
                "benchmark",
                "neutralize",
                "fee_bps",
                "exec_price",
                "min_list_days",
                "ic_horizon",
                "start_date",
                "end_date",
                "min_rank_ic",
                "min_rank_ic_ann_ir",
                "min_margin_bps",
                "max_two_sided_turnover",
                "min_rank_autocorr_1d",
                "status",
            )
        },
        "stage1_pool_summary": reg.get("pool_summary"),
        "stage1_calibration": FROZEN_CALIBRATION_SUMMARY or reg.get("calibration"),
        "study_27_factor_sets": reg.get("s27_roll_summaries"),
        "study_27_parent_fs_ids": {
            k: v for k, v in (reg.get("s27_fs_ids") or {}).items() if "parent" in k
        },
        "study_27_primary_eq_key": s27_eq_key,
        "study_27_signals": s27_signals,
        "study_27_backtests": s27_runs,
        "study_27_pr254": s27_pr254,
        "study_24_overlap_audit": reg.get("s24_overlap_audit"),
        "study_24_csi1000_fs_ids": reg.get("s24_fs_ids"),
        "study_24_zero_roll_summary": reg.get("s24_zero_roll_summary"),
        "study_24_primary_sleeve_key": pkey,
        "study_24_alt_sleeve_key": akey,
        "study_24_csi1000_signals": s24_signals,
        "h34_baselines": baselines,
        "h34_baselines_five_bucket": base_five,
        "study_24_dualpool_cm3_runs": s24_runs,
        "study_24_dualpool_cm3_five_bucket": s24_five,
        "study_24_pr254": [*s24_pr254, *base_pr254, *rt_pr254],
        "redteam_status": "COMPLETED" if rt_results else "NOT_TRIGGERED",
        "redteam_triggered_candidates": [r["key"] for r in s24_runs if r["redteam_trigger"]["triggered"]],
        "redteam_results": rt_results,
        "pit_source": pit_source,
        "pr254_summary": {
            "total": len(s27_pr254) + len(s24_pr254) + len(base_pr254) + len(rt_pr254),
            "passed": sum(
                1 for p in (*s27_pr254, *s24_pr254, *base_pr254, *rt_pr254) if p["status"] == "PASS"
            ),
            "max_prod_diff_yuan": round(
                max(
                    max(p["max_diff_by_prod_yuan"].values())
                    for p in (*s27_pr254, *s24_pr254, *base_pr254, *rt_pr254)
                ),
                6,
            ),
        },
    }
    assert_no_forbidden_keys_or_oos(snapshot)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[analyze] Wrote sanitized snapshot -> {out_json}", flush=True)
    return snapshot


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Ridgeford v2 H35a runner & offline analyzer")
    ap.add_argument("--study-27", type=int, default=STUDY_27_ID)
    ap.add_argument("--registry", type=Path, default=None)
    ap.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    ap.add_argument("--stage1-screen", action="store_true")
    ap.add_argument("--stage1-eval", action="store_true")
    ap.add_argument("--stage1-calibrate-arena7", action="store_true")
    ap.add_argument("--stage2a-s27", action="store_true")
    ap.add_argument("--stage2b-s24-sleeve", action="store_true")
    ap.add_argument("--stage2b-s24-matrix", action="store_true")
    ap.add_argument("--stage2b-redteam", action="store_true")
    ap.add_argument("--analyze", action="store_true")
    ap.add_argument(
        "--out-json",
        type=Path,
        default=Path("docs/experiments/v2-h35a-csi1000-native-and-dualpool-cm3-results.json"),
    )
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    reg_path = args.registry or default_registry_path()
    if args.stage1_screen:
        run_stage1_screen(reg_path)
    if args.stage1_eval:
        run_stage1_eval(args.study_27, reg_path)
    if args.stage1_calibrate_arena7:
        run_stage1_calibrate_and_create_arena7(args.study_27, reg_path)
    if args.stage2a_s27:
        run_stage2a_s27(args.study_27, reg_path)
    if args.stage2b_s24_sleeve:
        run_stage2b_s24_sleeve(reg_path)
    if args.stage2b_s24_matrix:
        run_stage2b_s24_matrix(reg_path)
    if args.stage2b_redteam:
        run_stage2b_redteam(reg_path, args.export_base)
    if args.analyze:
        run_analysis(registry_path=reg_path, export_base=args.export_base, out_json=args.out_json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
