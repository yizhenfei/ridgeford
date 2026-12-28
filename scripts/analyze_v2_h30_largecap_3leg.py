"""End-to-end batch runner and reproducible analyzer for Study 24 H30 (large-cap 3-leg & F#71184).

Covers:
  - Pre/post OOS blind-state guard: `Study 24` `current_segment_seq == 1`, `Seg2 == LOCKED`,
    backtest window strictly `2019-01-02..2024-12-31`, local Tushare PIT `index_weight`
    strictly `2018..2024` only.
  - Read-only baselines (never rerun):
      * `BT#2365`: `[F#68490, F#66308]`, `wb=60`, `CONSTITUENT_MATCHED`, `U_sat=35, h=80`
      * `BT#2332`: `[F#68490, F#66308]`, `wb=60`, `SHRUNK_MINVAR`, `h=50`
      * `BT#2331`: `[F#68490, F#66308]`, `wb=60`, `SHRUNK_MINVAR`, `h=40`
  - 5 signal combos x 4 regimes (20 primary runs, submitted concurrently via ThreadPoolExecutor):
      * `C1a`: `alpha=68490, alpha_b=66308, alpha_c=70808` (`34/51/15`)
      * `C1b`: `alpha=68490, alpha_b=66308, alpha_c=70808` (`30/45/25`)
      * `C2` : `alpha=71184, alpha_b=66308` (`40/60/0`)
      * `C3a`: `alpha=71184, alpha_b=66308, alpha_c=70808` (`34/51/15`)
      * `C3b`: `alpha=71184, alpha_b=66308, alpha_c=70808` (`30/45/25`)
    Regimes:
      * `m_u35_h80`: `CONSTITUENT_MATCHED, U_sat=35, h=80`
      * `m_u50_h80`: `CONSTITUENT_MATCHED, U_sat=50, h=80`
      * `v_h50`    : `SHRUNK_MINVAR, U_sat=-1, h=50`
      * `v_h40`    : `SHRUNK_MINVAR, U_sat=-1, h=40`
  - Conditional pure-CM probe (`m_unlim_h80`: `CONSTITUENT_MATCHED, U_sat=-1, h=80`) on best
    `C1`/`C3` combo(s).
  - Generalized PIT 3-bucket (`000300.SH / 000905.SH / non-constituent`) pure-stock PnL &
    crisis-window decomposition closed strictly (`<= 0.05w`) to telemetry `stock_net_wan`.
  - Conditional `RT-G1..RT-G8` 8-cell Red-Team suite + `PR #254` closure + `v2_eod_reconcile.py`
    invocation for any breakthrough winners.

Strict Compliance Guardrails:
  - Zero edits to `.qsuite.toml`, `strategies/`, `scripts/v2_release_gate.py`, or `main`.
  - Zero `strategy push/build/compile` (reuses `ridgeford_abs_v2_pre`, `build_id = 58`).
  - Zero hardcoded personal paths; all runtime caches/registries stay under out-of-repo temp dir.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_h30_largecap_3leg.py --study 24 --submit-matrix

    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_h30_largecap_3leg.py --study 24 --analyze \\
        --out-json docs/experiments/v2-h30-largecap-3leg-results.json
"""

from __future__ import annotations

import argparse
import bisect
import concurrent.futures
import json
import math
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
# Frozen Experiment Specification & Control Parameters
# ---------------------------------------------------------------------------
DEFAULT_STUDY = 24
DEFAULT_MAX_WORKERS = 6
IN_SAMPLE_START_DATE = "2019-01-02"
MICROCAP_PEAK_START = "2024-01-02"
MICROCAP_PEAK_END = "2024-02-08"
MICROCAP_2M_END = "2024-02-29"
REGISTRY_FILENAME = "h30_run_registry.json"
RECONCILE_CACHE_FILENAME = "h30_eod_reconcile_summary.json"
FACTOR_IDS: tuple[int, ...] = (68490, 66308, 70808, 71184)

BASELINE_SPECS: list[dict[str, Any]] = [
    {
        "key": "baseline__bt2365",
        "bt": 2365,
        "combo": "B_H29",
        "signals": "68490/66308",
        "weights_label": "40/60/0",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "regime": "m_u35_h80",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 35,
        "h": 80,
        "split": "85/15",
        "is_baseline": True,
        "label": "基线 BT#2365 (H29 CM U_sat=35 h=80)",
    },
    {
        "key": "baseline__bt2332",
        "bt": 2332,
        "combo": "B_H22",
        "signals": "68490/66308",
        "weights_label": "40/60/0",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "regime": "v_h50",
        "mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 50,
        "split": "85/15",
        "is_baseline": True,
        "label": "基线 BT#2332 (SHRUNK_MINVAR h=50)",
    },
    {
        "key": "baseline__bt2331",
        "bt": 2331,
        "combo": "B_H22",
        "signals": "68490/66308",
        "weights_label": "40/60/0",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "regime": "v_h40",
        "mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 40,
        "split": "85/15",
        "is_baseline": True,
        "label": "基线 BT#2331 (SHRUNK_MINVAR h=40)",
    },
]

SIGNAL_COMBOS: dict[str, dict[str, Any]] = {
    "C1a": {
        "combo": "C1a",
        "family": "C1",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": 70808,
        "alpha_b_weight_pct": 51,
        "alpha_c_weight_pct": 15,
        "signals": "68490/66308/70808",
        "weights_label": "34/51/15",
    },
    "C1b": {
        "combo": "C1b",
        "family": "C1",
        "alpha": 68490,
        "alpha_b": 66308,
        "alpha_c": 70808,
        "alpha_b_weight_pct": 45,
        "alpha_c_weight_pct": 25,
        "signals": "68490/66308/70808",
        "weights_label": "30/45/25",
    },
    "C2": {
        "combo": "C2",
        "family": "C2",
        "alpha": 71184,
        "alpha_b": 66308,
        "alpha_c": None,
        "alpha_b_weight_pct": 60,
        "alpha_c_weight_pct": 0,
        "signals": "71184/66308",
        "weights_label": "40/60/0",
    },
    "C3a": {
        "combo": "C3a",
        "family": "C3",
        "alpha": 71184,
        "alpha_b": 66308,
        "alpha_c": 70808,
        "alpha_b_weight_pct": 51,
        "alpha_c_weight_pct": 15,
        "signals": "71184/66308/70808",
        "weights_label": "34/51/15",
    },
    "C3b": {
        "combo": "C3b",
        "family": "C3",
        "alpha": 71184,
        "alpha_b": 66308,
        "alpha_c": 70808,
        "alpha_b_weight_pct": 45,
        "alpha_c_weight_pct": 25,
        "signals": "71184/66308/70808",
        "weights_label": "30/45/25",
    },
}

REGIME_SPECS: dict[str, dict[str, Any]] = {
    "m_u35_h80": {
        "regime": "m_u35_h80",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 35,
        "h": 80,
        "split": "85/15",
    },
    "m_u50_h80": {
        "regime": "m_u50_h80",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 50,
        "h": 80,
        "split": "85/15",
    },
    "v_h50": {
        "regime": "v_h50",
        "mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 50,
        "split": "85/15",
    },
    "v_h40": {
        "regime": "v_h40",
        "mode": "SHRUNK_MINVAR",
        "u_sat": -1,
        "h": 40,
        "split": "85/15",
    },
}

PROBE_REGIME_SPEC: dict[str, Any] = {
    "regime": "m_unlim_h80",
    "mode": "CONSTITUENT_MATCHED",
    "u_sat": -1,
    "h": 80,
    "split": "85/15",
}

BREAKTHROUGH_THRESHOLDS: dict[str, dict[str, float]] = {
    "cm_vs_bt2365": {
        "cagr_gt_pct": 12.3,
        "if_share_ge_pct": 30.0,
        "mdd_le_pct": 10.5,
    },
    "minvar_vs_bt2332": {
        "sharpe_gt": 1.135,
        "cagr_gt_pct": 13.6,
    },
    "minvar_vs_bt2331": {
        "cagr_gt_pct": 14.55,
        "mdd_le_pct": 12.0,
    },
}

# Backfilled after execution so `--analyze` reproduces offline with zero reruns.
FROZEN_MATRIX_BT_IDS: dict[str, int] = {
    "C1a__m_u35_h80": 2379,
    "C1a__m_u50_h80": 2376,
    "C1a__v_h50": 2377,
    "C1a__v_h40": 2395,
    "C1b__m_u35_h80": 2380,
    "C1b__m_u50_h80": 2378,
    "C1b__v_h50": 2381,
    "C1b__v_h40": 2382,
    "C2__m_u35_h80": 2383,
    "C2__m_u50_h80": 2384,
    "C2__v_h50": 2385,
    "C2__v_h40": 2386,
    "C3a__m_u35_h80": 2387,
    "C3a__m_u50_h80": 2388,
    "C3a__v_h50": 2389,
    "C3a__v_h40": 2390,
    "C3b__m_u35_h80": 2391,
    "C3b__m_u50_h80": 2392,
    "C3b__v_h50": 2393,
    "C3b__v_h40": 2394,
}
FROZEN_PROBE_BT_IDS: dict[str, int] = {
    "C1b__m_unlim_h80": 2396,
    "C3b__m_unlim_h80": 2397,
}
FROZEN_REDTEAM_GRIDS: dict[str, dict[str, int]] = {}


# ---------------------------------------------------------------------------
# Pure Helpers: CLI Construction, Metrics & Breakthrough Gates
# ---------------------------------------------------------------------------
def build_h30_backtest_command(
    *,
    study: int,
    run_name: str,
    combo_spec: dict[str, Any],
    regime_spec: dict[str, Any],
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
    """Construct exact `qsuite backtest run` command matching H29 BT#2365/2332/2331."""
    if capital_m <= 0:
        raise ValueError(f"capital_m must be positive, got {capital_m}")
    total_cash = capital_m * 1_000_000
    stock_cash = round(total_cash * 0.85)
    fut_cash = total_cash - stock_cash

    cmd: list[str] = [
        "qsuite",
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
        f"alpha={combo_spec['alpha']}",
        "--factor",
        f"alpha_b={combo_spec['alpha_b']}",
    ]
    if combo_spec.get("alpha_c") is not None:
        cmd.extend(["--factor", f"alpha_c={combo_spec['alpha_c']}"])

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
    for tag in tags or ["v2_h30_largecap_3leg"]:
        cmd.extend(["--tag", tag])

    params: dict[str, str] = {
        "alpha_b_weight_pct": str(combo_spec["alpha_b_weight_pct"]),
        "alpha_c_weight_pct": str(combo_spec["alpha_c_weight_pct"]),
        "beta_prior_shrink_pct": "25",
        "beta_window_days": "120",
        "cap_balance_mode": "NONE",
        "dd_guard_enabled": "false",
        "fut_max_share_bps": "1900",
        "fut_min_share_bps": "1250",
        "fut_target_share_bps": "1500",
        "hedge_mode": str(regime_spec["mode"]),
        "hedge_ratio_pct": str(regime_spec["h"]),
        "hold_buffer_k": "350",
        "max_sector_pct": "20",
        "max_single_weight_bps": "300",
        "min_avg_amount_wan": "3000",
        "min_circ_cap_yi": "20",
        "rebalance_days": "5",
        "risk_tier": "CUSTOM",
        "roll_lead_days": str(roll_lead_days),
        "roll_policy": str(roll_policy),
        "roll_split_days": str(roll_split_days),
        "satellite_max_pct": str(regime_spec["u_sat"]),
        "top_k": "120",
        "vol_ortho_lambda_pct": "0",
        "vol_ortho_window": "20",
        "weight_mode": "EQUAL",
    }
    for k, v in sorted(params.items()):
        cmd.extend(["--param", f"{k}={v}"])
    return cmd


def extract_run_id_from_cli_payload(payload: dict[str, Any]) -> int:
    """Extract numeric backtest run_id from `qsuite backtest run --wait --json` output."""
    cand = payload.get("run_id")
    if cand is None:
        cand = payload.get("id")
    if cand is None and isinstance(payload.get("summary"), dict):
        cand = payload["summary"].get("id")
    if cand is None:
        raise ValueError(f"Could not locate run_id in CLI payload keys={sorted(payload.keys())}")
    return int(cand)


def compute_if_notional_share_pct(
    mean_if_pct: float | None, mean_ic_pct: float | None
) -> float | None:
    """Compute `mean_if / (mean_if + mean_ic) * 100` safely."""
    if mean_if_pct is None or mean_ic_pct is None:
        return None
    denom = float(mean_if_pct) + float(mean_ic_pct)
    if denom <= 1e-12:
        return 0.0
    return round(float(mean_if_pct) / denom * 100.0, 2)


def compute_iso_notional_drag_pct(
    ann_drag_pct: float | None, total_short_pct: float | None
) -> float | None:
    """Normalize annualized basis/roll drag per 100% average short notional."""
    if ann_drag_pct is None or total_short_pct is None:
        return None
    denom = float(total_short_pct) / 100.0
    if denom <= 1e-12:
        return None
    return round(float(ann_drag_pct) / denom, 3)


def compute_window_ret_mdd_from_curve(
    equity_curve: list[dict[str, Any]],
    *,
    start: str = MICROCAP_PEAK_START,
    end: str = MICROCAP_PEAK_END,
) -> dict[str, Any]:
    """Compute exact cumulative return (%) and max drawdown (%) over [start, end]."""
    if not equity_curve:
        return {"start": start, "end": end, "days": 0, "ret_pct": 0.0, "mdd_pct": 0.0}
    dates = [str(r["trade_date"])[:10] for r in equity_curve]
    assert_oos_clean(dates, f"window_curve:{start}..{end}")
    if start >= OOS_CUTOFF or end >= OOS_CUTOFF:
        raise AssertionError(f"OOS FIREWALL VIOLATION: requested window {start}..{end}")

    sub = [
        r for r in equity_curve if start <= str(r["trade_date"])[:10] <= end
    ]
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


def evaluate_h30_breakthrough_triggers(row: dict[str, Any]) -> dict[str, Any]:
    """Check the three explicit H30 conditional Red-Team breakthrough rules."""
    mode = str(row.get("mode") or "")
    pos_ok = str(row.get("pos_years") or "") == "6/6"
    cagr = float(row.get("cagr_pct") or 0.0)
    mdd = float(row.get("mdd_pct") or 999.0)
    sharpe = float(row.get("sharpe") or 0.0)
    if_sh = float(row.get("if_share_of_short_pct") or 0.0)

    cm_t = BREAKTHROUGH_THRESHOLDS["cm_vs_bt2365"]
    v50_t = BREAKTHROUGH_THRESHOLDS["minvar_vs_bt2332"]
    v40_t = BREAKTHROUGH_THRESHOLDS["minvar_vs_bt2331"]

    beats_2365 = (
        mode == "CONSTITUENT_MATCHED"
        and cagr > cm_t["cagr_gt_pct"]
        and if_sh >= cm_t["if_share_ge_pct"]
        and mdd <= cm_t["mdd_le_pct"]
        and pos_ok
    )
    beats_2332 = (
        mode == "SHRUNK_MINVAR"
        and sharpe > v50_t["sharpe_gt"]
        and cagr > v50_t["cagr_gt_pct"]
    )
    beats_2331 = (
        mode == "SHRUNK_MINVAR"
        and cagr > v40_t["cagr_gt_pct"]
        and mdd <= v40_t["mdd_le_pct"]
        and pos_ok
    )
    tracks: list[str] = []
    if beats_2365:
        tracks.append("cm_vs_bt2365")
    if beats_2332:
        tracks.append("minvar_vs_bt2332")
    if beats_2331:
        tracks.append("minvar_vs_bt2331")
    return {
        "beats_bt2365": beats_2365,
        "beats_bt2332": beats_2332,
        "beats_bt2331": beats_2331,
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


def select_best_probe_combos(step1_rows: list[dict[str, Any]]) -> list[str]:
    """Select top 3-leg (`C1*`/`C3*`) combo(s) for the `(U_sat=-1, h=80)` CM probe."""
    three_leg_cm = [
        r
        for r in step1_rows
        if not r.get("is_baseline")
        and r.get("combo") in ("C1a", "C1b", "C3a", "C3b")
        and r.get("regime") in ("m_u35_h80", "m_u50_h80")
    ]
    if not three_leg_cm:
        return []
    overall_best = max(three_leg_cm, key=_rank_key_row)
    selected = [str(overall_best["combo"])]

    by_u: dict[str, dict[str, Any]] = {}
    for reg in ("m_u35_h80", "m_u50_h80"):
        sub = [r for r in three_leg_cm if r.get("regime") == reg]
        if sub:
            by_u[reg] = max(sub, key=_rank_key_row)
    if len(by_u) == 2:
        c35 = by_u["m_u35_h80"]
        c50 = by_u["m_u50_h80"]
        f35 = SIGNAL_COMBOS[str(c35["combo"])]["family"]
        f50 = SIGNAL_COMBOS[str(c50["combo"])]["family"]
        if f35 != f50:
            for cand in (str(c35["combo"]), str(c50["combo"])):
                if cand not in selected:
                    selected.append(cand)
    return selected[:2]


# ---------------------------------------------------------------------------
# Generalized PIT 3-Bucket Pure-Stock PnL Decomposition (Closure <= 0.05w)
# ---------------------------------------------------------------------------
def compute_three_bucket_attribution(
    bt_id: int,
    study: int,
    export_base: Path,
    rec: dict[str, Any],
    pit_df: pd.DataFrame,
    pit_source: str,
) -> dict[str, Any]:
    """Decompose pure-stock leg into PIT CSI300 / CSI500 / non-constituent buckets."""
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
            if denom <= 0.0:
                denom = max(prev_mv_b[b], buy_amt_b[b], 1.0)
            row_d[f"pnl_{b}"] = bpnl
            row_d[f"ret_{b}"] = bpnl / denom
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

    bucket_metrics: list[dict[str, Any]] = []
    for b in (*buckets, "total"):
        rcol = f"ret_{b}"
        pcol = f"pnl_{b}"
        nav = (1.0 + df[rcol]).cumprod()
        cagr_pct = (math.pow(float(nav.iloc[-1]), 1.0 / years) - 1.0) * 100.0
        pnl_w = float(df[pcol].sum()) / 1e4
        share_pct = pnl_w / tot_pnl_wan * 100.0
        ann_contrib_pct = tot_cagr_pct * (pnl_w / tot_pnl_wan)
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
        bucket_metrics.append(
            {
                "bucket": b,
                "recon_weight_pct": recon_weights.get(b, 100.0),
                "rust_weight_pct": rust_weights.get(b, 100.0),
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
    }


# ---------------------------------------------------------------------------
# Registry Persistence & Parallel Backtest Submission
# ---------------------------------------------------------------------------
def default_registry_path() -> Path:
    return default_cache_root() / REGISTRY_FILENAME


def load_registry(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"matrix": {}, "probes": {}, "redteam": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("matrix", {})
    data.setdefault("probes", {})
    data.setdefault("redteam", {})
    return data


def save_registry(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _run_single_cli_job(job: dict[str, Any]) -> tuple[str, int, dict[str, Any]]:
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


def submit_jobs_parallel(
    jobs: list[dict[str, Any]],
    *,
    section: str,
    registry_path: Path,
    max_workers: int = DEFAULT_MAX_WORKERS,
) -> dict[str, int]:
    """Run jobs concurrently via ThreadPoolExecutor and checkpoint every completed run."""
    reg = load_registry(registry_path)
    sec_map = reg[section]
    pending = [j for j in jobs if j["key"] not in sec_map]
    skipped = len(jobs) - len(pending)
    print(f"[{section}] total={len(jobs)}, reused={skipped}, submitting={len(pending)} (workers={max_workers})")
    if not pending:
        return {j["key"]: int(sec_map[j["key"]]["bt"]) for j in jobs}

    lock = threading.Lock()
    errors: list[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {pool.submit(_run_single_cli_job, j): j for j in pending}
        for fut in concurrent.futures.as_completed(future_map):
            job = future_map[fut]
            try:
                key, bt_id, meta = fut.result()
                with lock:
                    sec_map[key] = meta
                    save_registry(registry_path, reg)
                print(f"  DONE [{section}] {key} -> BT#{bt_id} ({job['run_name']})", flush=True)
            except (RuntimeError, OSError, ValueError, json.JSONDecodeError) as exc:
                errors.append(f"{job['key']}: {exc}")
                print(f"  FAIL [{section}] {job['key']}: {exc}", file=sys.stderr, flush=True)

    if errors:
        raise RuntimeError(f"{len(errors)} job(s) failed in [{section}]: " + " | ".join(errors))
    return {j["key"]: int(sec_map[j["key"]]["bt"]) for j in jobs}


def build_matrix_jobs(study: int) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    for combo_key, combo in SIGNAL_COMBOS.items():
        for reg_key, reg in REGIME_SPECS.items():
            key = f"{combo_key}__{reg_key}"
            run_name = f"h30_{combo_key.lower()}_{reg_key}_8515_100m_r1"
            cmd = build_h30_backtest_command(
                study=study,
                run_name=run_name,
                combo_spec=combo,
                regime_spec=reg,
                tags=["v2_h30_largecap_3leg", "h30_matrix"],
            )
            jobs.append(
                {
                    "key": key,
                    "run_name": run_name,
                    "combo": combo_key,
                    "regime": reg_key,
                    "cmd": cmd,
                }
            )
    return jobs


def build_probe_jobs(study: int, combos: list[str]) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    for combo_key in combos:
        combo = SIGNAL_COMBOS[combo_key]
        key = f"{combo_key}__{PROBE_REGIME_SPEC['regime']}"
        run_name = f"h30_{combo_key.lower()}_m_unlim_h80_8515_100m_r1"
        cmd = build_h30_backtest_command(
            study=study,
            run_name=run_name,
            combo_spec=combo,
            regime_spec=PROBE_REGIME_SPEC,
            tags=["v2_h30_largecap_3leg", "h30_probe"],
        )
        jobs.append(
            {
                "key": key,
                "run_name": run_name,
                "combo": combo_key,
                "regime": str(PROBE_REGIME_SPEC["regime"]),
                "cmd": cmd,
            }
        )
    return jobs


def build_redteam_jobs(
    study: int,
    rt_key: str,
    base_bt: int,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Build the 7 non-center Red-Team jobs (reusing `base_bt` as `100m_r1`)."""
    combo_key, reg_key = rt_key.split("__", 1)
    combo = SIGNAL_COMBOS[combo_key]
    reg = PROBE_REGIME_SPEC if reg_key == PROBE_REGIME_SPEC["regime"] else REGIME_SPECS[reg_key]
    jobs: list[dict[str, Any]] = []
    fixed_map: dict[str, int] = {"100m_r1": int(base_bt)}
    for cell_key, cap_m, slip, ticks, rpol, lead, split_d, _is_r1_probe in REDTEAM_SUITE_CELLS:
        if cell_key == "100m_r1":
            continue
        key = f"{rt_key}__{cell_key}"
        run_name = f"h30_rt_{combo_key.lower()}_{reg_key}_{cell_key}"
        cmd = build_h30_backtest_command(
            study=study,
            run_name=run_name,
            combo_spec=combo,
            regime_spec=reg,
            capital_m=cap_m,
            slippage_bps=slip,
            future_slippage_ticks=ticks,
            roll_policy=rpol,
            roll_lead_days=lead,
            roll_split_days=split_d,
            tags=["v2_h30_largecap_3leg", "h30_redteam"],
        )
        jobs.append(
            {
                "key": key,
                "run_name": run_name,
                "combo": combo_key,
                "regime": reg_key,
                "cell": cell_key,
                "cmd": cmd,
            }
        )
    return jobs, fixed_map


# ---------------------------------------------------------------------------
# Analysis & Reporting Orchestrator
# ---------------------------------------------------------------------------
def _resolve_bt_maps(registry_path: Path) -> tuple[dict[str, int], dict[str, int], dict[str, dict[str, int]]]:
    reg = load_registry(registry_path)
    matrix_ids = dict(FROZEN_MATRIX_BT_IDS)
    for k, v in reg["matrix"].items():
        matrix_ids.setdefault(k, int(v["bt"]))
    probe_ids = dict(FROZEN_PROBE_BT_IDS)
    for k, v in reg["probes"].items():
        probe_ids.setdefault(k, int(v["bt"]))
    rt_grids: dict[str, dict[str, int]] = {k: dict(v) for k, v in FROZEN_REDTEAM_GRIDS.items()}
    for k, v in reg["redteam"].items():
        rt_key, cell = k.rsplit("__", 1)
        rt_grids.setdefault(rt_key, {})[cell] = int(v["bt"])
    for rt_key, grid in rt_grids.items():
        if "100m_r1" not in grid:
            if rt_key in matrix_ids:
                grid["100m_r1"] = matrix_ids[rt_key]
            elif rt_key in probe_ids:
                grid["100m_r1"] = probe_ids[rt_key]
    return matrix_ids, probe_ids, rt_grids


def _collect_factor_meta(study: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for fid in FACTOR_IDS:
        payload = fetch_factor_json(fid, study)
        f = payload["factor"]
        ev = payload["eval"]
        ed = str(ev.get("end_date") or "")[:10]
        if ed and ed >= OOS_CUTOFF:
            raise AssertionError(f"OOS FIREWALL VIOLATION on F#{fid}: end_date={ed}")
        rows.append(
            {
                "factor_id": fid,
                "name": str(f.get("name") or f"F#{fid}"),
                "eval_end_date": ed,
                "fee_bps": float(ev.get("fee_bps", 0.0)),
                "ir": round(float(ev["ir"]), 3),
                "calmar": round(float(ev["calmar"]), 3),
                "max_dd_pct": round(float(ev["max_drawdown"]) * 100.0, 2),
                "corr_vol": round(float(ev["corr_vol"]), 4),
                "corr_size": round(float(ev["corr_size"]), 4),
                "corr_liq": round(float(ev["corr_liq"]), 4),
                "to10_5d": round(float(ev["top10_one_sided_turnover_5d"]), 4),
                "top10_5d_pct": round(float(ev["top10_ann_excess_5d"]) * 100.0, 2),
                "top10_ir_5d": round(float(ev["top10_ir_5d"]), 3),
                "top10_20d_pct": round(float(ev["top10_ann_excess_20d"]) * 100.0, 2),
                "top10_ir_20d": round(float(ev["top10_ir_20d"]), 3),
            }
        )
    return rows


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
    factor_meta = _collect_factor_meta(study)

    matrix_ids, probe_ids, rt_grids = _resolve_bt_maps(registry_path)
    run_specs: list[dict[str, Any]] = list(BASELINE_SPECS)

    for combo_key, combo in SIGNAL_COMBOS.items():
        for reg_key, reg in REGIME_SPECS.items():
            key = f"{combo_key}__{reg_key}"
            if key not in matrix_ids:
                raise RuntimeError(f"Missing matrix run for {key}; run --submit-matrix first.")
            run_specs.append(
                {
                    "key": key,
                    "bt": int(matrix_ids[key]),
                    "combo": combo_key,
                    "signals": combo["signals"],
                    "weights_label": combo["weights_label"],
                    "alpha": combo["alpha"],
                    "alpha_b": combo["alpha_b"],
                    "alpha_c": combo["alpha_c"],
                    "alpha_b_weight_pct": combo["alpha_b_weight_pct"],
                    "alpha_c_weight_pct": combo["alpha_c_weight_pct"],
                    "regime": reg_key,
                    "mode": reg["mode"],
                    "u_sat": reg["u_sat"],
                    "h": reg["h"],
                    "split": reg["split"],
                    "is_baseline": False,
                    "is_probe": False,
                    "label": f"{combo_key} {combo['weights_label']} {reg_key}",
                }
            )

    for key, bt_id in sorted(probe_ids.items()):
        combo_key, reg_key = key.split("__", 1)
        combo = SIGNAL_COMBOS[combo_key]
        run_specs.append(
            {
                "key": key,
                "bt": int(bt_id),
                "combo": combo_key,
                "signals": combo["signals"],
                "weights_label": combo["weights_label"],
                "alpha": combo["alpha"],
                "alpha_b": combo["alpha_b"],
                "alpha_c": combo["alpha_c"],
                "alpha_b_weight_pct": combo["alpha_b_weight_pct"],
                "alpha_c_weight_pct": combo["alpha_c_weight_pct"],
                "regime": reg_key,
                "mode": PROBE_REGIME_SPEC["mode"],
                "u_sat": PROBE_REGIME_SPEC["u_sat"],
                "h": PROBE_REGIME_SPEC["h"],
                "split": PROBE_REGIME_SPEC["split"],
                "is_baseline": False,
                "is_probe": True,
                "label": f"{combo_key} {combo['weights_label']} {reg_key} (纯CM探针)",
            }
        )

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
    assert_oos_clean(pos_2332["trade_date"], "BT#2332:positions")
    assert_oos_clean(pos_2365["trade_date"], "BT#2365:positions")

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
        if_notional_share = compute_if_notional_share_pct(mean_if, mean_ic)
        row = summarize_row(rec, meta=meta, mc_diag=mc, sq_diag=sq)
        row["mean_if_pct"] = mean_if
        row["mean_ic_pct"] = mean_ic
        row["total_short_notional_pct"] = tot_short
        row["if_notional_share_pct"] = if_notional_share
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
        row["blueprint_63"] = evaluate_blueprint_63(row)
        row["breakthrough"] = evaluate_h30_breakthrough_triggers(row)
        rows.append(row)

    # Deltas vs matched baseline
    base_by_reg = {
        "m_u35_h80": next(r for r in rows if r["bt"] == 2365),
        "m_u50_h80": next(r for r in rows if r["bt"] == 2365),
        "m_unlim_h80": next(r for r in rows if r["bt"] == 2365),
        "v_h50": next(r for r in rows if r["bt"] == 2332),
        "v_h40": next(r for r in rows if r["bt"] == 2331),
    }
    for row in rows:
        b = base_by_reg[row["regime"]]
        row["delta_vs_base"] = {
            "base_bt": b["bt"],
            "cagr_pct": round(row["cagr_pct"] - b["cagr_pct"], 2),
            "mdd_pct": round(row["mdd_pct"] - b["mdd_pct"], 2),
            "sharpe": round(row["sharpe"] - b["sharpe"], 3),
            "calmar": round(row["calmar"] - b["calmar"], 3),
            "y2022_pct": round(row["yearly_pct"][2022] - b["yearly_pct"][2022], 2),
            "drag_bps": round((row["ann_drag_pct"] - b["ann_drag_pct"]) * 100.0, 1),
        }

    # Pick targets for PIT 3-bucket pure-stock decomposition
    non_base_rows = [r for r in rows if not r.get("is_baseline")]
    three_leg_v50 = [
        r for r in non_base_rows if r["combo"] in ("C1a", "C1b", "C3a", "C3b") and r["regime"] == "v_h50"
    ]
    three_leg_cm = [
        r
        for r in non_base_rows
        if r["combo"] in ("C1a", "C1b", "C3a", "C3b") and r["regime"] in ("m_u35_h80", "m_u50_h80", "m_unlim_h80")
    ]
    best_3leg_v50 = max(three_leg_v50, key=_rank_key_row)
    best_3leg_cm = max(three_leg_cm, key=_rank_key_row)
    c2_v50 = next(r for r in non_base_rows if r["combo"] == "C2" and r["regime"] == "v_h50")

    attr_targets: list[tuple[str, int]] = [
        ("baseline_bt2332", 2332),
        (f"c2_v_h50_bt{c2_v50['bt']}", int(c2_v50["bt"])),
        (f"best_3leg_v_h50_{best_3leg_v50['combo'].lower()}_bt{best_3leg_v50['bt']}", int(best_3leg_v50["bt"])),
    ]
    seen_bts = {bt for _, bt in attr_targets}
    if best_3leg_cm["combo"] != best_3leg_v50["combo"]:
        alt_v50 = next(
            r for r in non_base_rows if r["combo"] == best_3leg_cm["combo"] and r["regime"] == "v_h50"
        )
        if int(alt_v50["bt"]) not in seen_bts:
            attr_targets.append(
                (f"best_cm_combo_v_h50_{alt_v50['combo'].lower()}_bt{alt_v50['bt']}", int(alt_v50["bt"]))
            )
            seen_bts.add(int(alt_v50["bt"]))
    if int(best_3leg_cm["bt"]) not in seen_bts:
        attr_targets.append(
            (f"best_3leg_cm_{best_3leg_cm['combo'].lower()}_{best_3leg_cm['regime']}_bt{best_3leg_cm['bt']}", int(best_3leg_cm["bt"]))
        )
        seen_bts.add(int(best_3leg_cm["bt"]))
    if 2365 not in seen_bts:
        attr_targets.append(("baseline_bt2365", 2365))

    pit_df, pit_source = load_or_build_pit_constituents(pit_csv)
    three_bucket_results: dict[str, Any] = {}
    for label, bt_id in attr_targets:
        three_bucket_results[label] = compute_three_bucket_attribution(
            bt_id, study, export_base, records[bt_id], pit_df, pit_source
        )

    # Conditional Red-Team audit (only for complete 8-cell grids present)
    redteam_results: dict[str, Any] = {}
    for rt_key, grid in sorted(rt_grids.items()):
        if not all(c in grid for c in CELL_ORDER):
            continue
        combo_key, reg_key = rt_key.split("__", 1)
        base_bt = int(grid["100m_r1"])
        reg_spec = PROBE_REGIME_SPEC if reg_key == PROBE_REGIME_SPEC["regime"] else REGIME_SPECS[reg_key]
        pr254_ids = [
            int(grid["100m_r1"]),
            int(grid["200m_r1"]),
            int(grid["200m_r3a"]),
            int(grid["worst_200m_25bps_3t_r3a"]),
        ]
        tier = {
            "tier_id": f"h30_{rt_key}_bt{base_bt}",
            "label": f"H30 {combo_key} {reg_key} ({reg_spec['mode']} U_sat={reg_spec['u_sat']} h={reg_spec['h']})",
            "track": "track1",
            "base_bt": base_bt,
            "hedge_ratio_pct": int(reg_spec["h"]),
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

    reconcile_summary: dict[str, Any] | None = None
    if reconcile_json is not None and reconcile_json.is_file():
        reconcile_summary = json.loads(reconcile_json.read_text(encoding="utf-8"))

    triggered_rows = [r for r in non_base_rows if r["breakthrough"]["triggered"]]
    best_by_track: dict[str, dict[str, Any] | None] = {
        "cm_vs_bt2365": None,
        "minvar_vs_bt2332": None,
        "minvar_vs_bt2331": None,
    }
    cm_hits = [r for r in non_base_rows if r["breakthrough"]["beats_bt2365"]]
    if cm_hits:
        best_by_track["cm_vs_bt2365"] = max(cm_hits, key=_rank_key_row)
    v50_hits = [r for r in non_base_rows if r["breakthrough"]["beats_bt2332"]]
    if v50_hits:
        best_by_track["minvar_vs_bt2332"] = max(v50_hits, key=lambda r: (r["sharpe"], r["calmar"], r["cagr_pct"]))
    v40_hits = [r for r in non_base_rows if r["breakthrough"]["beats_bt2331"]]
    if v40_hits:
        best_by_track["minvar_vs_bt2331"] = max(v40_hits, key=lambda r: (r["cagr_pct"], r["calmar"], r["sharpe"]))

    # Strip any possible raw timestamps from study_guard before persisting to repo JSON
    compact_study_guard = {
        "study_id": study_guard["study_id"],
        "name": study_guard["name"],
        "fee_bps": study_guard["fee_bps"],
        "current_segment_seq": study_guard["current_segment_seq"],
        "seg2_status": study_guard["seg2_status"],
        "seg2_unlocked_at": study_guard["seg2_unlocked_at"],
        "backtest_window": f"{IN_SAMPLE_START_DATE}..{IN_SAMPLE_MAX_DATE}",
    }

    payload: dict[str, Any] = {
        "hypothesis": "H30",
        "study_guard": compact_study_guard,
        "factors": factor_meta,
        "runs": rows,
        "recommended_probe_combos": select_best_probe_combos(rows),
        "three_bucket_attribution": three_bucket_results,
        "breakthrough_summary": {
            "triggered_count": len(triggered_rows),
            "triggered_keys": [r["key"] for r in triggered_rows],
            "best_by_track": {
                k: (
                    {
                        "key": v["key"],
                        "bt": v["bt"],
                        "cagr_pct": v["cagr_pct"],
                        "mdd_pct": v["mdd_pct"],
                        "sharpe": v["sharpe"],
                        "calmar": v["calmar"],
                        "if_share_of_short_pct": v["if_share_of_short_pct"],
                        "pos_years": v["pos_years"],
                    }
                    if v is not None
                    else None
                )
                for k, v in best_by_track.items()
            },
            "best_3leg_v50": {"key": best_3leg_v50["key"], "bt": best_3leg_v50["bt"]},
            "best_3leg_cm": {"key": best_3leg_cm["key"], "bt": best_3leg_cm["bt"]},
        },
        "redteam_audits": redteam_results,
        "eod_reconcile": reconcile_summary,
    }

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {out_json}")
    print(json.dumps(payload["breakthrough_summary"], indent=2, ensure_ascii=False))
    return payload


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Study 24 H30 large-cap 3-leg runner & analyzer.")
    parser.add_argument("--study", type=int, default=DEFAULT_STUDY)
    parser.add_argument("--max-workers", type=int, default=DEFAULT_MAX_WORKERS)
    parser.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    parser.add_argument("--registry", type=Path, default=default_registry_path())
    parser.add_argument("--pit-csv", type=Path, default=None)
    parser.add_argument("--reconcile-json", type=Path, default=None)
    parser.add_argument("--out-json", type=Path, default=None)
    parser.add_argument("--submit-matrix", action="store_true")
    parser.add_argument("--submit-probe", action="store_true")
    parser.add_argument("--probe-combos", nargs="+", default=None)
    parser.add_argument("--submit-redteam", action="store_true")
    parser.add_argument("--rt-key", action="append", default=[])
    parser.add_argument("--analyze", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    # Hard pre-flight OOS guard on every invocation
    validate_study_guard_payload(fetch_study_json(args.study), args.study)

    if args.submit_matrix:
        jobs = build_matrix_jobs(args.study)
        submit_jobs_parallel(
            jobs,
            section="matrix",
            registry_path=args.registry,
            max_workers=args.max_workers,
        )

    if args.submit_probe:
        combos = args.probe_combos
        if not combos:
            raise ValueError("--submit-probe requires --probe-combos <C1a|C1b|C3a|C3b ...>")
        for c in combos:
            if c not in SIGNAL_COMBOS or c == "C2":
                raise ValueError(f"Probe combo must be one of C1a/C1b/C3a/C3b, got {c}")
        jobs = build_probe_jobs(args.study, combos)
        submit_jobs_parallel(
            jobs,
            section="probes",
            registry_path=args.registry,
            max_workers=args.max_workers,
        )

    if args.submit_redteam:
        if not args.rt_key:
            raise ValueError("--submit-redteam requires at least one --rt-key <COMBO__REGIME>")
        matrix_ids, probe_ids, _ = _resolve_bt_maps(args.registry)
        for rt_key in args.rt_key:
            if rt_key in matrix_ids:
                base_bt = matrix_ids[rt_key]
            elif rt_key in probe_ids:
                base_bt = probe_ids[rt_key]
            else:
                raise RuntimeError(f"Unknown --rt-key {rt_key}; missing center run in registry.")
            jobs, fixed_map = build_redteam_jobs(args.study, rt_key, base_bt)
            print(f"[redteam] key={rt_key}, center 100m_r1=BT#{fixed_map['100m_r1']}")
            submit_jobs_parallel(
                jobs,
                section="redteam",
                registry_path=args.registry,
                max_workers=args.max_workers,
            )

    if args.analyze or not (args.submit_matrix or args.submit_probe or args.submit_redteam):
        out_path = args.out_json or (default_cache_root() / "h30_largecap_3leg_results.json")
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
