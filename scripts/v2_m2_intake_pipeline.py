"""Standardized One-Click v2-M2 Signal Intake, Preflight & Red-Team Audit CLI.

Consolidates the verified risk-control, accounting, OOS firewall, and Red-Team
engines from Study 24 Backlog #2-#5 into a single production-ready CLI targeting
frozen strategy `ridgeford_abs_v2_pre v2.2.0-pre (build_id=58)`.

Modes:
  1. `--mode preflight`:
       Zero-backtest read-only admission check:
         - Asserts `Study 24` `Seg2 == LOCKED` (`unlocked_at is None`).
         - Inspects each mounted slot factor (`alpha`, optional `alpha_b`, optional `alpha_c`)
           via `qsuite factor show` & `qsuite combine list`:
             * `|corr_vol| <= 0.25` (Track 1 hard PM gate; rejects unless `--allow-track2-reference`)
             * `corr_size >= +0.32`
             * `top10_one_sided_turnover_5d <= 0.18`
             * `eval.fee_bps == 15.0`
             * `eval.end_date < 2025-01-01` (OOS firewall)
         - Enforces anti-double-orthogonalization (`vol_ortho_lambda_pct == 0` for native
           `post_neutralize` signals) and 3-tier capital/roll iron rules:
             * `h <= 50%`  -> `85/15` (`fut_target=1500, fut_min=1250, fut_max=1900`)
             * `h >= 60%`  -> `80/20` (`fut_target=2000, fut_min=1600, fut_max=2500`)
             * `>= 200M`   -> `R3a` (`STAGGERED D-4..D-2`, `roll_lead_days=4, roll_split_days=3`)
         - Emits exact dry-run `qsuite backtest run --build-id 58 ...` command list.
  2. `--mode audit`:
       Zero-backtest offline audit on completed Study 24 backtests (`--bt-ids`,
       `--tier-spec <json>`, or `--preset champions`):
         - Hard OOS firewall assertion `max(trade_date) < 2025-01-01`.
         - 6-year exact PnL identity (`stock + spot_hedge + basis_drag == total`, `|err| <= 0.05w`).
         - Five canonical historical stress windows (`19.04-08`, `20.09-21.02`,
           `22.01-04`, `23.11-24.02`, `24.09-12`).
         - Full `RT-G1..RT-G8` Red-Team scorecard (with daily 924 `EOD peak_mu` & maintenance
           margin coverage replay).
         - Optional `--check-pr254`: PR #254 trade-level `realized_pnl` Delta-NAV closure &
           independent `IF/IC` leg accounting verification.
         - Dual-track structured Markdown scorecard and `v2.2` hard-gate exact gap table.
  3. `--mode run`:
       Runs `preflight` (hard circuit-breaker on any gate failure), submits the generated
       `Study 24` `build_id=58` backtests, and chains directly into `audit`.

Usage:
    # Preflight dry-run check (zero backtests)
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/v2_m2_intake_pipeline.py --mode preflight \\
        --alpha 66259 --alpha-b 66283 --wb 40 --hedge-ratio 50 --top-k 120 --hold-buffer-k 350

    # Offline audit on Study 24 canonical frozen champions (zero backtests)
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/v2_m2_intake_pipeline.py --mode audit --preset champions --check-pr254
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_m15_hotswap import (
    V22_GATES,
    compute_exact_pnl_identity,
    evaluate_v22_gates,
)
from analyze_v2_stage1bc import extract_run_record
from analyze_v2_wangshu_bl1 import (
    CANONICAL_STRESS_KEYS,
    audit_redteam_family,
    run_pr254_with_delist,
)
from v2_redteam_stress_suite import (
    CACHE_DIR_NAME,
    IDX_CACHE_FILENAME,
    IN_SAMPLE_MAX_DATE,
    LIQ_CACHE_FILENAME,
    REDTEAM_GATES,
    REPO_ROOT,
    assert_oos_clean,
    clear_qsuite_data_daily_probe_cache,
    compute_924_squeeze_diagnostics,
    compute_microcap_window_diagnostics,
    compute_yearly_basis_drag,
    default_cache_root,
    ensure_index_bars_csv,
    ensure_microcap_liq_csv,
    is_within_repo,
    normalize_qsuite_daily_to_liq_df,
    probe_qsuite_data_daily_supported,
    resolve_cache_csv_path,
    resolve_default_cache_file,
    resolve_export_base,
)

# Public cache/path helpers re-exported for downstream v2 CLIs & tests
SHARED_CACHE_HELPERS = (
    CACHE_DIR_NAME,
    IDX_CACHE_FILENAME,
    IN_SAMPLE_MAX_DATE,
    LIQ_CACHE_FILENAME,
    assert_oos_clean,
    clear_qsuite_data_daily_probe_cache,
    default_cache_root,
    is_within_repo,
    normalize_qsuite_daily_to_liq_df,
    probe_qsuite_data_daily_supported,
    resolve_cache_csv_path,
    resolve_default_cache_file,
    resolve_export_base,
)
DEFAULT_EXPORT_BASE: Path = resolve_export_base()
DEFAULT_IDX_CSV: Path = resolve_default_cache_file("RIDGEFORD_IDX_CSV", IDX_CACHE_FILENAME)
DEFAULT_LIQ_CSV: Path = resolve_default_cache_file("RIDGEFORD_LIQ_CSV", LIQ_CACHE_FILENAME)

# ---------------------------------------------------------------------------
# Frozen Governance Constants & Contracts
# ---------------------------------------------------------------------------
OOS_CUTOFF = "2025-01-01"
DEFAULT_STUDY = 24
FROZEN_STRATEGY = "ridgeford_abs_v2_pre"
FROZEN_VERSION = "2.2.0-pre"
FROZEN_BUILD_ID = 58
PNL_IDENTITY_MAX_ERR_WAN = 0.05

INTAKE_GATES: dict[str, float] = {
    "max_abs_corr_vol": 0.25,
    "min_corr_size": 0.32,
    "max_to10_5d": 0.18,
    "required_eval_fee_bps": 15.0,
}

# Pre-Wave-2A grandfathered Track 1 anchor whose |corr_vol|=-0.2499 & corr_size=+0.3335
# pass strictly, while eval.fee_bps=0.0 and to10_5d=0.1915 predate Wave 2A eval backfill.
GRANDFATHERED_LEGACY_ANCHORS: set[int] = {66259}

STRESS_WINDOW_LABELS: dict[str, str] = {
    "2019.04-08": "19.04-08 贸易摩擦",
    "2020.09-2021.02": "20.09-21.02 核心抱团",
    "2022.01-04": "22.01-04 深熊急跌",
    "2023.11-2024.02": "23.11-24.02 微盘冲击",
    "2024.09-12": "24.09-12 924急涨",
}

SECONDARY_EXPORT_BASES: tuple[Path, ...] = tuple(
    Path(p).expanduser()
    for p in os.environ.get("RIDGEFORD_SECONDARY_EXPORT_BASES", "").split(os.pathsep)
    if p.strip()
)

# Canonical Study 24 frozen Track 1 champions (strict RT 8/8 ALL-GREEN 3-tier suite):
#   - Conservative (<=8%): BT#2255 (P1* 66283+66308 wb=60% h=60% 80/20, Calmar 1.423, RT 8/8)
#   - Balanced All-Round & Sharpe (<=10%): BT#2332 (P2.0 68490+66308 wb=60% h=50% 85/15, 13.57% / Shp 1.131 / Cal 1.320, RT 8/8)
#   - Balanced CAGR (<=12%): BT#2331 (P2.0 68490+66308 wb=60% h=40% 85/15, 14.48% / MDD 11.80% / Shp 1.091, RT 8/8)
CANONICAL_CHAMPION_TIERS: list[dict[str, Any]] = [
    {
        "tier_id": "conservative_bt2255",
        "label": "稳健档总冠 (P1* 66283+66308 wb=60% h=60% 80/20, Calmar 1.423)",
        "track": "track1",
        "base_bt": 2255,
        "hedge_ratio_pct": 60,
        "split": "80/20",
        "grid": {
            "50m_r1": 2261,
            "100m_r1": 2255,
            "200m_r1": 2264,
            "200m_r3a": 2262,
            "300m_r3a": 2263,
            "100m_25bps_r1": 2266,
            "100m_3t_r1": 2265,
            "worst_200m_25bps_3t_r3a": 2267,
        },
        "pr254_bt_ids": [2255, 2264, 2262, 2267],
        "flatness_bts": [2355, 2357],
    },
    {
        "tier_id": "balanced_allround_bt2332",
        "label": "新均衡/Sharpe总冠 (P2.0 68490+66308 wb=60% h=50% 85/15, 13.57%/Shp 1.131/Cal 1.320)",
        "track": "track1",
        "base_bt": 2332,
        "hedge_ratio_pct": 50,
        "split": "85/15",
        "grid": {
            "50m_r1": 2337,
            "100m_r1": 2332,
            "200m_r1": 2338,
            "200m_r3a": 2335,
            "300m_r3a": 2339,
            "100m_25bps_r1": 2343,
            "100m_3t_r1": 2340,
            "worst_200m_25bps_3t_r3a": 2333,
        },
        "pr254_bt_ids": [2332, 2338, 2335, 2333],
        "flatness_bts": [2342, 2341],
    },
    {
        "tier_id": "balanced_cagr_bt2331",
        "label": "新合规CAGR总冠 (P2.0 68490+66308 wb=60% h=40% 85/15, 14.48%/MDD 11.80%/Shp 1.091)",
        "track": "track1",
        "base_bt": 2331,
        "hedge_ratio_pct": 40,
        "split": "85/15",
        "grid": {
            "50m_r1": 2347,
            "100m_r1": 2331,
            "200m_r1": 2344,
            "200m_r3a": 2348,
            "300m_r3a": 2346,
            "100m_25bps_r1": 2334,
            "100m_3t_r1": 2345,
            "worst_200m_25bps_3t_r3a": 2336,
        },
        "pr254_bt_ids": [2331, 2344, 2348, 2336],
        "flatness_bts": [2356, 2358, 2354],
    },
]

# Previous-gen P1*/P1** (67524+66308 wb=60%) 3-tier RT 8/8 suite archived for traceability (--preset legacy-p1ss)
LEGACY_P1SS_CHAMPION_TIERS: list[dict[str, Any]] = [
    {
        "tier_id": "legacy_p1ss_conservative_bt2255",
        "label": "稳健档总冠 (P1* 66283+66308 wb=60% h=60% 80/20, Calmar 1.423)",
        "track": "track1",
        "base_bt": 2255,
        "hedge_ratio_pct": 60,
        "split": "80/20",
        "grid": {
            "50m_r1": 2261,
            "100m_r1": 2255,
            "200m_r1": 2264,
            "200m_r3a": 2262,
            "300m_r3a": 2263,
            "100m_25bps_r1": 2266,
            "100m_3t_r1": 2265,
            "worst_200m_25bps_3t_r3a": 2267,
        },
        "pr254_bt_ids": [2255, 2264, 2262, 2267],
    },
    {
        "tier_id": "legacy_p1ss_balanced_bt2282",
        "label": "上代均衡全能锚 (P1** 67524+66308 wb=60% h=50% 85/15, Sharpe 1.123)",
        "track": "track1",
        "base_bt": 2282,
        "hedge_ratio_pct": 50,
        "split": "85/15",
        "grid": {
            "50m_r1": 2289,
            "100m_r1": 2282,
            "200m_r1": 2293,
            "200m_r3a": 2291,
            "300m_r3a": 2290,
            "100m_25bps_r1": 2296,
            "100m_3t_r1": 2292,
            "worst_200m_25bps_3t_r3a": 2294,
        },
        "pr254_bt_ids": [2282, 2293, 2291, 2294],
    },
    {
        "tier_id": "legacy_p1ss_cagr_bt2287",
        "label": "上代合规 CAGR 锚 (P1** 67524+66308 wb=60% h=45% 85/15, CAGR 13.76%)",
        "track": "track1",
        "base_bt": 2287,
        "hedge_ratio_pct": 45,
        "split": "85/15",
        "grid": {
            "50m_r1": 2309,
            "100m_r1": 2287,
            "200m_r1": 2307,
            "200m_r3a": 2308,
            "300m_r3a": 2306,
            "100m_25bps_r1": 2311,
            "100m_3t_r1": 2310,
            "worst_200m_25bps_3t_r3a": 2302,
        },
        "pr254_bt_ids": [2287, 2307, 2308, 2302],
    },
]

# Legacy unified P1* (66283+66308 wb=60%) 3-tier RT 8/8 suite retained for traceability (--preset legacy-p1star)
LEGACY_P1STAR_CHAMPION_TIERS: list[dict[str, Any]] = [
    {
        "tier_id": "legacy_p1star_conservative_bt2255",
        "label": "P1* 稳健档总冠 (66283+66308 wb=60% h=60% 80/20)",
        "track": "track1",
        "base_bt": 2255,
        "hedge_ratio_pct": 60,
        "split": "80/20",
        "grid": {
            "50m_r1": 2261,
            "100m_r1": 2255,
            "200m_r1": 2264,
            "200m_r3a": 2262,
            "300m_r3a": 2263,
            "100m_25bps_r1": 2266,
            "100m_3t_r1": 2265,
            "worst_200m_25bps_3t_r3a": 2267,
        },
        "pr254_bt_ids": [2255, 2264, 2262, 2267],
    },
    {
        "tier_id": "legacy_p1star_balanced_bt2242",
        "label": "旧 P1* 均衡全能锚 (66283+66308 wb=60% h=50% 85/15)",
        "track": "track1",
        "base_bt": 2242,
        "hedge_ratio_pct": 50,
        "split": "85/15",
        "grid": {
            "50m_r1": 2252,
            "100m_r1": 2242,
            "200m_r1": 2247,
            "200m_r3a": 2245,
            "300m_r3a": 2246,
            "100m_25bps_r1": 2249,
            "100m_3t_r1": 2250,
            "worst_200m_25bps_3t_r3a": 2251,
        },
        "pr254_bt_ids": [2242, 2247, 2245, 2251],
    },
    {
        "tier_id": "legacy_p1star_cagr_bt2244",
        "label": "旧 P1* 合规 CAGR 锚 (66283+66308 wb=60% h=40% 85/15)",
        "track": "track1",
        "base_bt": 2244,
        "hedge_ratio_pct": 40,
        "split": "85/15",
        "grid": {
            "50m_r1": 2256,
            "100m_r1": 2244,
            "200m_r1": 2253,
            "200m_r3a": 2259,
            "300m_r3a": 2257,
            "100m_25bps_r1": 2258,
            "100m_3t_r1": 2260,
            "worst_200m_25bps_3t_r3a": 2248,
        },
        "pr254_bt_ids": [2244, 2253, 2259, 2248],
    },
]

# Legacy P2 anchors retained for historical A/B traceability (--preset legacy-p2)
LEGACY_P2_CHAMPION_TIERS: list[dict[str, Any]] = [
    {
        "tier_id": "legacy_p2_conservative_bt2221",
        "label": "旧稳健档总冠 (P2 66259+66283 h=60% 80/20)",
        "track": "track1",
        "base_bt": 2221,
        "hedge_ratio_pct": 60,
        "split": "80/20",
        "grid": {
            "50m_r1": 2233,
            "100m_r1": 2221,
            "200m_r1": 2231,
            "200m_r3a": 2232,
            "300m_r3a": 2234,
            "100m_25bps_r1": 2235,
            "100m_3t_r1": 2236,
            "worst_200m_25bps_3t_r3a": 2237,
        },
        "pr254_bt_ids": [2221, 2231, 2232, 2237],
    },
    {
        "tier_id": "legacy_p2_calmar_bt2167",
        "label": "旧 P2 Calmar 锚 (P2 66259+66283 h=50% 85/15)",
        "track": "track1",
        "base_bt": 2167,
        "hedge_ratio_pct": 50,
        "split": "85/15",
        "grid": {
            "50m_r1": 2177,
            "100m_r1": 2167,
            "200m_r1": 2176,
            "200m_r3a": 2180,
            "300m_r3a": 2179,
            "100m_25bps_r1": 2175,
            "100m_3t_r1": 2174,
            "worst_200m_25bps_3t_r3a": 2184,
        },
        "pr254_bt_ids": [2167, 2176, 2184],
    },
    {
        "tier_id": "legacy_p2_cagr_bt2193",
        "label": "旧 P2 CAGR 锚 (P2 66259+66283 h=40% 85/15)",
        "track": "track1",
        "base_bt": 2193,
        "hedge_ratio_pct": 40,
        "split": "85/15",
        "grid": {
            "50m_r1": 2202,
            "100m_r1": 2193,
            "200m_r1": 2206,
            "200m_r3a": 2204,
            "300m_r3a": 2207,
            "100m_25bps_r1": 2208,
            "100m_3t_r1": 2212,
            "worst_200m_25bps_3t_r3a": 2213,
        },
        "pr254_bt_ids": [2193, 2206, 2213],
    },
]

# Pre-designed 3-slot `alpha_c` hot-standby discrete weight grids anchored to P1* (40/60 core)
# Tuple format: (alpha_pct [66283 slow], alpha_b_pct [66308 fast], alpha_c_pct [FS#81/82 3rd leg])
THIRD_LEG_GRID_PROFILES: dict[str, dict[str, Any]] = {
    "strong_ortho": {
        "label": "情形 1｜强正交高质第 3 腿 (ρ <= 0.25 且单腿净 IR >= 2.0)",
        "criteria": "rho <= 0.25 and net_ir >= 2.0",
        "grid_triples": [(34, 33, 33), (30, 40, 30), (25, 35, 40)],
        "h11_circuit_breaker_alert": False,
        "rationale": (
            "保持慢腿/快腿核心相对比例接近 P1* (2:3)，同时给予强正交高质第 3 腿 30%–40% 主力权重，"
            "最大化三族系零重叠超加性。"
        ),
    },
    "moderate_ortho": {
        "label": "情形 2｜中度正交稳健第 3 腿 (0.25 < ρ <= 0.40 或单腿净 IR 1.5–2.0)",
        "criteria": "0.25 < rho <= 0.40 or 1.5 <= net_ir < 2.0",
        "grid_triples": [(35, 45, 20), (30, 45, 25), (30, 40, 30)],
        "h11_circuit_breaker_alert": False,
        "rationale": (
            "以 P1* (40/60) 为压舱石，将第 3 腿收敛至 20%–30% 稳健增厚区间，兼顾增益与防稀释。"
        ),
    },
    "weak_or_corr": {
        "label": "情形 3｜偏弱/偏相关第 3 腿 (ρ > 0.40 或单腿净 IR < 1.5)",
        "criteria": "rho > 0.40 or net_ir < 1.5",
        "grid_triples": [(35, 50, 15), (35, 55, 10)],
        "h11_circuit_breaker_alert": True,
        "rationale": (
            "仅允许 10%–15% 小权重卫星探针；同步触发 H11 重叠稀释熔断警报"
            "（若实测与 F#66283/F#66308 持仓 Jaccard > 0.35 或 ρ > 0.55，建议直接放弃挂载 alpha_c）。"
        ),
    },
}

# 8-cell standardized Red-Team matrix cell definitions:
# (cell_key, cap_m, slip_bps, fut_ticks, roll_policy, roll_lead_days, roll_split_days, is_r1_probe)
REDTEAM_SUITE_CELLS: list[tuple[str, int, int, int, str, int, int, bool]] = [
    ("50m_r1", 50, 15, 1, "FIXED_D_MINUS", 5, 3, False),
    ("100m_r1", 100, 15, 1, "FIXED_D_MINUS", 5, 3, False),
    ("200m_r1", 200, 15, 1, "FIXED_D_MINUS", 5, 3, True),
    ("200m_r3a", 200, 15, 1, "STAGGERED", 4, 3, False),
    ("300m_r3a", 300, 15, 1, "STAGGERED", 4, 3, False),
    ("100m_25bps_r1", 100, 25, 1, "FIXED_D_MINUS", 5, 3, False),
    ("100m_3t_r1", 100, 15, 3, "FIXED_D_MINUS", 5, 3, False),
    ("worst_200m_25bps_3t_r3a", 200, 25, 3, "STAGGERED", 4, 3, False),
]


# ---------------------------------------------------------------------------
# Pure Governance, Weight, Capital & Gate Validators
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CapitalPolicy:
    stock_share: float
    fut_share: float
    fut_target_share_bps: int
    fut_min_share_bps: int
    fut_max_share_bps: int
    roll_policy: str
    roll_lead_days: int
    roll_split_days: int
    tier_label: str


def resolve_slot_weights(wb_pct: int, wc_pct: int) -> tuple[float, float, float]:
    """Deterministic 3-slot weight normalization mirroring Rust `resolve_slot_weights`."""
    if wb_pct < 0 or wc_pct < 0:
        raise ValueError(f"Slot weights must be non-negative: wb={wb_pct}, wc={wc_pct}")
    wb_raw = min(wb_pct, 100)
    wc_raw = min(wc_pct, 100)
    sum_bc = wb_raw + wc_raw
    if sum_bc <= 100:
        wa = (100 - sum_bc) / 100.0
        wb = wb_raw / 100.0
        wc = wc_raw / 100.0
        return (wa, wb, wc)
    denom = float(sum_bc)
    return (0.0, wb_raw / denom, wc_raw / denom)


def resolve_capital_policy(
    hedge_ratio_pct: int,
    capital_m: int,
    *,
    stock_share: float | None = None,
    fut_min_share_bps: int | None = None,
    roll_policy: str | None = None,
    is_redteam_r1_probe: bool = False,
) -> tuple[CapitalPolicy, list[str]]:
    """Enforce the 3-tier capital split, margin safety band, and >=200M R3a iron rules.

    Returns `(policy, violations)`. An empty `violations` list indicates full compliance.
    """
    violations: list[str] = []
    if not (0 <= hedge_ratio_pct <= 100):
        violations.append(f"hedge_ratio_pct={hedge_ratio_pct} outside [0, 100]")
    if capital_m <= 0:
        violations.append(f"capital_m={capital_m} must be positive")

    if hedge_ratio_pct <= 50:
        req_stock = 0.85
        req_target, req_min, req_max = 1500, 1250, 1900
        tier_label = "growth_or_balanced_85_15"
    else:
        # h >= 60% (and conservative guard for 50 < h < 60) locks 80/20 fmin=1600
        req_stock = 0.80
        req_target, req_min, req_max = 2000, 1600, 2500
        tier_label = "conservative_80_20"

    eff_stock = req_stock if stock_share is None else float(stock_share)
    eff_fmin = req_min if fut_min_share_bps is None else int(fut_min_share_bps)

    if abs(eff_stock - req_stock) > 1e-6:
        if hedge_ratio_pct <= 50:
            violations.append(
                f"CAPITAL IRON RULE VIOLATION: h={hedge_ratio_pct}% <= 50% requires 85/15 "
                f"(stock_share=0.85), got stock_share={eff_stock:.4f}"
            )
        else:
            violations.append(
                f"CAPITAL IRON RULE VIOLATION: h={hedge_ratio_pct}% > 50% requires 80/20 "
                f"(stock_share=0.80, prevents 924 EOD breach like BT#2218 77.52%), "
                f"got stock_share={eff_stock:.4f}"
            )

    if eff_fmin != req_min:
        if hedge_ratio_pct <= 50:
            violations.append(
                f"SAFETY BAND IRON RULE VIOLATION: h={hedge_ratio_pct}% <= 50% requires "
                f"fut_min_share_bps=1250 (1100/1150 trap rejected), got {eff_fmin}"
            )
        else:
            violations.append(
                f"SAFETY BAND IRON RULE VIOLATION: h={hedge_ratio_pct}% > 50% requires "
                f"fut_min_share_bps=1600, got {eff_fmin}"
            )

    if capital_m >= 200 and not is_redteam_r1_probe:
        req_roll, req_lead, req_split = "STAGGERED", 4, 3
    else:
        req_roll, req_lead, req_split = "FIXED_D_MINUS", 5, 3

    eff_roll = req_roll if roll_policy is None else str(roll_policy).upper()
    if capital_m >= 200 and not is_redteam_r1_probe and eff_roll != "STAGGERED":
        violations.append(
            f"ROLL IRON RULE VIOLATION: capital={capital_m}M >= 200M requires R3a "
            f"(roll_policy=STAGGERED, D-4..D-2), got roll_policy={eff_roll}"
        )

    policy = CapitalPolicy(
        stock_share=eff_stock,
        fut_share=round(1.0 - eff_stock, 6),
        fut_target_share_bps=req_target,
        fut_min_share_bps=eff_fmin,
        fut_max_share_bps=req_max,
        roll_policy=eff_roll,
        roll_lead_days=4 if eff_roll == "STAGGERED" else req_lead,
        roll_split_days=req_split,
        tier_label=tier_label,
    )
    return policy, violations


def validate_study_guard_payload(study_payload: dict[str, Any], study_id: int) -> dict[str, Any]:
    """Pure validator asserting Study Seg2 is strictly LOCKED (`unlocked_at is None`)."""
    st = study_payload.get("study") or {}
    actual_id = int(st.get("id", -1))
    if actual_id != study_id:
        raise AssertionError(f"Study ID mismatch: expected {study_id}, got {actual_id}")
    segments = st.get("segments") or []
    seg2 = next((s for s in segments if int(s.get("seq", -1)) == 2), None)
    if seg2 is None:
        raise AssertionError(f"Study {study_id} missing Segment 2 definition")
    if seg2.get("unlocked_at") is not None:
        raise AssertionError(
            f"OOS FIREWALL VIOLATION: Study {study_id} Seg2 is UNLOCKED "
            f"(unlocked_at={seg2['unlocked_at']})"
        )
    cur_seq = int(st.get("current_segment_seq", -1))
    if cur_seq != 1:
        raise AssertionError(
            f"OOS FIREWALL VIOLATION: Study {study_id} current_segment_seq={cur_seq} != 1"
        )
    return {
        "study_id": actual_id,
        "name": st.get("name"),
        "fee_bps": float(st.get("fee_bps", 0.0)),
        "current_segment_seq": cur_seq,
        "seg2_status": "LOCKED",
        "seg2_unlocked_at": seg2.get("unlocked_at"),
    }


def detect_native_post_neutralize(
    factor_payload: dict[str, Any],
    combine_entry: dict[str, Any] | None = None,
) -> tuple[bool, dict[str, Any] | None]:
    """Detect whether a factor already applied native combine `post_neutralize`."""
    if combine_entry is not None:
        pn = (combine_entry.get("combine_config") or {}).get("post_neutralize")
        if isinstance(pn, dict) and pn:
            return True, pn
    fname = str((factor_payload.get("factor") or {}).get("name") or "").lower()
    if "_pn_" in fname or "post_neutralize" in fname or "_pn_vol" in fname:
        return True, {"detected_via": "name_heuristic"}
    return False, None


def evaluate_factor_preflight(
    factor_payload: dict[str, Any],
    combine_entry: dict[str, Any] | None = None,
    *,
    allow_track2_reference: bool = False,
    legacy_exempt_ids: set[int] | None = None,
) -> dict[str, Any]:
    """Evaluate a single slot factor against Study 24 Track 1 & intake quality gates."""
    f = factor_payload.get("factor") or {}
    ev = factor_payload.get("eval") or {}
    fid = int(f["id"])
    fname = str(f.get("name") or f"F#{fid}")

    end_date = str(ev.get("end_date") or "")[:10]
    if end_date and end_date >= OOS_CUTOFF:
        raise AssertionError(
            f"OOS FIREWALL VIOLATION in factor F#{fid} eval: end_date={end_date} >= {OOS_CUTOFF}"
        )

    corr_vol = float(ev["corr_vol"])
    corr_size = float(ev["corr_size"])
    to10_5d = float(ev["top10_one_sided_turnover_5d"])
    eval_fee_bps = float(ev.get("fee_bps", 0.0))

    exempt = legacy_exempt_ids if legacy_exempt_ids is not None else GRANDFATHERED_LEGACY_ANCHORS
    is_legacy = fid in exempt

    corr_vol_ok = abs(corr_vol) <= INTAKE_GATES["max_abs_corr_vol"] + 1e-12
    corr_size_ok = corr_size >= INTAKE_GATES["min_corr_size"] - 1e-12
    to10_5d_ok = to10_5d <= INTAKE_GATES["max_to10_5d"] + 1e-12
    fee_bps_ok = abs(eval_fee_bps - INTAKE_GATES["required_eval_fee_bps"]) < 1e-6

    has_pn, pn_cfg = detect_native_post_neutralize(factor_payload, combine_entry)

    errors: list[str] = []
    warnings: list[str] = []

    if not corr_vol_ok:
        if allow_track2_reference:
            assigned_track = "track2_reference"
            warnings.append(
                f"F#{fid} ({fname}): |corr_vol|={abs(corr_vol):.4f} > 0.25 -> "
                "RELEGATED TO TRACK 2 REFERENCE (NOT freeze-eligible)"
            )
        else:
            assigned_track = "track1_rejected"
            errors.append(
                f"TRACK 1 HARD GATE FAIL F#{fid} ({fname}): |corr_vol|={abs(corr_vol):.4f} "
                "> 0.25 (pass --allow-track2-reference to run as non-freeze reference)"
            )
    else:
        assigned_track = "track1"

    if not corr_size_ok:
        errors.append(
            f"INTAKE GATE FAIL F#{fid} ({fname}): corr_size={corr_size:+.4f} < +0.32"
        )

    if not to10_5d_ok:
        msg = f"F#{fid} ({fname}): to10_5d={to10_5d:.4f} > 0.18"
        if is_legacy:
            warnings.append(f"GRANDFATHERED WAVE-1 ANCHOR WARN: {msg}")
        else:
            errors.append(f"INTAKE GATE FAIL {msg}")

    if not fee_bps_ok:
        msg = f"F#{fid} ({fname}): eval.fee_bps={eval_fee_bps:.1f} != 15.0"
        if is_legacy:
            warnings.append(f"GRANDFATHERED WAVE-1 ANCHOR WARN: {msg} (pre-Wave-2A eval)")
        else:
            errors.append(f"INTAKE GATE FAIL {msg}")

    return {
        "factor_id": fid,
        "name": fname,
        "eval_end_date": end_date,
        "corr_vol": round(corr_vol, 6),
        "abs_corr_vol": round(abs(corr_vol), 6),
        "corr_vol_ok": corr_vol_ok,
        "corr_size": round(corr_size, 6),
        "corr_size_ok": corr_size_ok,
        "to10_5d": round(to10_5d, 6),
        "to10_5d_ok": to10_5d_ok,
        "eval_fee_bps": eval_fee_bps,
        "eval_fee_bps_ok": fee_bps_ok,
        "has_native_post_neutralize": has_pn,
        "post_neutralize_config": pn_cfg,
        "is_grandfathered_legacy": is_legacy,
        "assigned_track": assigned_track,
        "passed": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
    }


def validate_anti_double_ortho(
    factor_reports: list[dict[str, Any]],
    vol_ortho_lambda_pct: int,
) -> list[str]:
    """Enforce zero double orthogonalization when any mounted signal has native post_neutralize."""
    if vol_ortho_lambda_pct == 0:
        return []
    pn_factors = [r["factor_id"] for r in factor_reports if r.get("has_native_post_neutralize")]
    if pn_factors:
        return [
            (
                f"DOUBLE-ORTHO IRON RULE VIOLATION: mounted native post_neutralize factor(s) "
                f"{pn_factors} require vol_ortho_lambda_pct=0, got {vol_ortho_lambda_pct}"
            )
        ]
    return []


def build_backtest_command(
    *,
    study: int,
    build_id: int,
    run_name: str,
    alpha_id: int,
    alpha_b_id: int | None,
    alpha_c_id: int | None,
    wb_pct: int,
    wc_pct: int,
    hedge_ratio_pct: int,
    capital_m: int,
    policy: CapitalPolicy,
    slippage_bps: int = 15,
    future_slippage_ticks: int = 1,
    top_k: int = 120,
    hold_buffer_k: int = 350,
    vol_ortho_lambda_pct: int = 0,
    beta_window_days: int = 120,
    beta_prior_shrink_pct: int = 25,
    max_sector_pct: int = 20,
    min_circ_cap_yi: int = 20,
    tags: list[str] | None = None,
) -> list[str]:
    """Construct exact `qsuite backtest run --build-id 58 ...` CLI command list."""
    total_cash = capital_m * 1_000_000
    stock_cash = round(total_cash * policy.stock_share)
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
        f"alpha={alpha_id}",
    ]
    if alpha_b_id is not None:
        cmd.extend(["--factor", f"alpha_b={alpha_b_id}"])
    if alpha_c_id is not None:
        cmd.extend(["--factor", f"alpha_c={alpha_c_id}"])

    cmd.extend(
        [
            "--start",
            "2019-01-02",
            "--end",
            "2024-12-31",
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
        ]
    )
    for tag in tags or ["v2_m2_intake"]:
        cmd.extend(["--tag", tag])

    params: dict[str, str] = {
        "alpha_b_weight_pct": str(wb_pct if alpha_b_id is not None else 0),
        "alpha_c_weight_pct": str(wc_pct if alpha_c_id is not None else 0),
        "beta_prior_shrink_pct": str(beta_prior_shrink_pct),
        "beta_window_days": str(beta_window_days),
        "cap_balance_mode": "NONE",
        "dd_guard_enabled": "false",
        "fut_max_share_bps": str(policy.fut_max_share_bps),
        "fut_min_share_bps": str(policy.fut_min_share_bps),
        "fut_target_share_bps": str(policy.fut_target_share_bps),
        "hedge_mode": "SHRUNK_MINVAR",
        "hedge_ratio_pct": str(hedge_ratio_pct),
        "hold_buffer_k": str(hold_buffer_k),
        "max_sector_pct": str(max_sector_pct),
        "max_single_weight_bps": "300",
        "min_circ_cap_yi": str(min_circ_cap_yi),
        "risk_tier": "CUSTOM",
        "roll_lead_days": str(policy.roll_lead_days),
        "roll_policy": policy.roll_policy,
        "roll_split_days": str(policy.roll_split_days),
        "top_k": str(top_k),
        "vol_ortho_lambda_pct": str(vol_ortho_lambda_pct),
        "vol_ortho_window": "20",
        "weight_mode": "EQUAL",
    }
    for k, v in sorted(params.items()):
        cmd.extend(["--param", f"{k}={v}"])
    cmd.extend(["--wait", "--json"])
    return cmd


def build_suite_commands(
    *,
    study: int,
    build_id: int,
    name_prefix: str,
    alpha_id: int,
    alpha_b_id: int | None,
    alpha_c_id: int | None,
    wb_pct: int,
    wc_pct: int,
    hedge_ratio_pct: int,
    capital_m: int,
    include_redteam_suite: bool,
    stock_share: float | None = None,
    fut_min_share_bps: int | None = None,
    roll_policy: str | None = None,
    top_k: int = 120,
    hold_buffer_k: int = 350,
    vol_ortho_lambda_pct: int = 0,
    tags: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Generate dry-run / run command specs while enforcing capital & roll iron rules."""
    all_violations: list[str] = []
    specs: list[dict[str, Any]] = []

    if not include_redteam_suite:
        policy, viols = resolve_capital_policy(
            hedge_ratio_pct,
            capital_m,
            stock_share=stock_share,
            fut_min_share_bps=fut_min_share_bps,
            roll_policy=roll_policy,
            is_redteam_r1_probe=False,
        )
        all_violations.extend(viols)
        roll_tag = "r3a" if policy.roll_policy == "STAGGERED" else "r1"
        run_name = f"{name_prefix}_{capital_m}m_h{hedge_ratio_pct}_{roll_tag}"
        cmd = build_backtest_command(
            study=study,
            build_id=build_id,
            run_name=run_name,
            alpha_id=alpha_id,
            alpha_b_id=alpha_b_id,
            alpha_c_id=alpha_c_id,
            wb_pct=wb_pct,
            wc_pct=wc_pct,
            hedge_ratio_pct=hedge_ratio_pct,
            capital_m=capital_m,
            policy=policy,
            top_k=top_k,
            hold_buffer_k=hold_buffer_k,
            vol_ortho_lambda_pct=vol_ortho_lambda_pct,
            tags=tags,
        )
        specs.append(
            {
                "cell": f"{capital_m}m_{roll_tag}",
                "run_name": run_name,
                "capital_m": capital_m,
                "policy": asdict(policy),
                "cmd": cmd,
                "cmd_shell": shlex.join(cmd),
            }
        )
        return specs, all_violations

    # Full 8-cell Red-Team stress suite
    for cell_key, cap_m, slip, ticks, rpol, _lead, _split, is_r1_probe in REDTEAM_SUITE_CELLS:
        policy, viols = resolve_capital_policy(
            hedge_ratio_pct,
            cap_m,
            stock_share=stock_share,
            fut_min_share_bps=fut_min_share_bps,
            roll_policy=rpol,
            is_redteam_r1_probe=is_r1_probe,
        )
        all_violations.extend(viols)
        run_name = f"{name_prefix}_rt_{cell_key}"
        cmd = build_backtest_command(
            study=study,
            build_id=build_id,
            run_name=run_name,
            alpha_id=alpha_id,
            alpha_b_id=alpha_b_id,
            alpha_c_id=alpha_c_id,
            wb_pct=wb_pct,
            wc_pct=wc_pct,
            hedge_ratio_pct=hedge_ratio_pct,
            capital_m=cap_m,
            policy=policy,
            slippage_bps=slip,
            future_slippage_ticks=ticks,
            top_k=top_k,
            hold_buffer_k=hold_buffer_k,
            vol_ortho_lambda_pct=vol_ortho_lambda_pct,
            tags=(tags or ["v2_m2_intake", "redteam_gate_suite"]),
        )
        specs.append(
            {
                "cell": cell_key,
                "run_name": run_name,
                "capital_m": cap_m,
                "slippage_bps": slip,
                "future_slippage_ticks": ticks,
                "policy": asdict(policy),
                "cmd": cmd,
                "cmd_shell": shlex.join(cmd),
            }
        )
    return specs, all_violations


def assert_pnl_identity_closed(
    pnl_identity: dict[str, Any],
    run_id: int,
    max_err_wan: float = PNL_IDENTITY_MAX_ERR_WAN,
) -> float:
    """Assert 6-year exact PnL identity closure `|stock + spot + drag - total| <= max_err_wan`."""
    err = pnl_identity.get("identity_err_wan")
    if err is None:
        return 0.0
    err_f = float(err)
    if abs(err_f) > max_err_wan + 1e-12:
        raise AssertionError(
            f"PNL IDENTITY CLOSURE VIOLATION on BT#{run_id}: "
            f"|identity_err_wan|={abs(err_f):.4f}w > {max_err_wan:.2f}w"
        )
    return err_f


def evaluate_rt_gates_pure(
    *,
    max_rejected: int,
    max_liquidations: int,
    slip_slope_per_5bps_pct: float,
    stress25_mdd_pct: float,
    stress25_pos_years: int,
    fut_drag_slope_per_tick_pct: float,
    spread_50_200_pct: float,
    drop_100_to_300_r3a_pct: float,
    ic_vol_share_200m_r1_pct: float,
    ic_vol_share_300m_r3a_pct: float,
    max_d0_pct: float,
    max_fallbacks: int,
    worst_pos_years: int,
    worst_mdd_pct: float,
    worst_loss_vs_base_pct: float,
    p10_amt_wan: float,
    p5_amt_wan: float,
    vr_p95_200m_pct: float,
    recovery_tdays_200m: int | None,
    max_open_mu_pct: float,
    max_eod_mu_924_pct: float,
    min_maint_cov_x: float,
) -> dict[str, Any]:
    """Pure threshold evaluator for RT-G1..RT-G8 (deterministic & unit-testable)."""
    g = REDTEAM_GATES
    gates = {
        "RT-G1": {
            "pass": (
                max_rejected <= g["rt_g1_zero_rejected"]
                and max_liquidations <= g["rt_g1_zero_liquidations"]
            ),
            "max_rejected": max_rejected,
            "max_liquidations": max_liquidations,
        },
        "RT-G2": {
            "pass": (
                abs(slip_slope_per_5bps_pct) <= g["rt_g2_max_stock_slip_slope_per_5bps_pct"] + 1e-12
                and stress25_mdd_pct <= g["rt_g2_stress25_max_dd_pct"] + 1e-12
                and stress25_pos_years >= g["rt_g2_stress25_min_pos_years"]
            ),
            "slope_per_5bps_pct": round(slip_slope_per_5bps_pct, 3),
            "stress25_mdd_pct": round(stress25_mdd_pct, 2),
            "stress25_pos_years": stress25_pos_years,
        },
        "RT-G3": {
            "pass": (
                abs(fut_drag_slope_per_tick_pct)
                <= g["rt_g3_max_fut_drag_slope_per_tick_pct"] + 1e-12
            ),
            "delta_drag_per_tick_pct": round(fut_drag_slope_per_tick_pct, 4),
        },
        "RT-G4": {
            "pass": (
                spread_50_200_pct <= g["rt_g4_scale_50_200_max_cagr_spread_pct"] + 1e-12
                and drop_100_to_300_r3a_pct
                <= g["rt_g4_scale_100_300_r3a_max_cagr_drop_pct"] + 1e-12
            ),
            "spread_50_200_pct": round(spread_50_200_pct, 3),
            "drop_100_to_300_r3a_pct": round(drop_100_to_300_r3a_pct, 3),
        },
        "RT-G5": {
            "pass": (
                ic_vol_share_200m_r1_pct <= g["rt_g5_max_ic_roll_vol_share_pct"] + 1e-12
                and ic_vol_share_300m_r3a_pct <= g["rt_g5_warn_ic_roll_vol_share_pct"] + 1e-12
                and max_d0_pct <= g["rt_g5_max_d0_roll_share_pct"] + 1e-12
                and max_fallbacks == 0
            ),
            "ic_vol_share_200m_r1_pct": round(ic_vol_share_200m_r1_pct, 3),
            "ic_vol_share_300m_r3a_pct": round(ic_vol_share_300m_r3a_pct, 3),
            "max_d0_pct": round(max_d0_pct, 2),
            "max_fallbacks": max_fallbacks,
        },
        "RT-G6": {
            "pass": (
                worst_pos_years >= g["rt_g6_worst_case_min_pos_years"]
                and worst_mdd_pct <= g["rt_g6_worst_case_max_dd_pct"] + 1e-12
                and worst_loss_vs_base_pct
                <= g["rt_g6_worst_case_max_cagr_loss_vs_base_pct"] + 1e-12
            ),
            "worst_pos_years": worst_pos_years,
            "worst_mdd_pct": round(worst_mdd_pct, 2),
            "worst_loss_vs_100m_base_pct": round(worst_loss_vs_base_pct, 3),
        },
        "RT-G7": {
            "pass": (
                p10_amt_wan >= g["rt_g7_microcap_min_p10_amt_wan"] - 1e-12
                and p5_amt_wan >= g["rt_g7_microcap_min_p5_amt_wan"] - 1e-12
                and vr_p95_200m_pct <= g["rt_g7_microcap_200m_max_p95_vol_ratio_pct"] + 1e-12
                and recovery_tdays_200m is not None
                and recovery_tdays_200m <= g["rt_g7_microcap_max_recovery_tdays"]
            ),
            "p10_amt_wan": p10_amt_wan,
            "p5_amt_wan": p5_amt_wan,
            "vr_p95_200m_pct": vr_p95_200m_pct,
            "recovery_tdays_200m": recovery_tdays_200m,
        },
        "RT-G8": {
            "pass": (
                max_open_mu_pct <= g["rt_g8_max_bar_open_peak_mu_pct"] + 1e-12
                and max_eod_mu_924_pct <= g["rt_g8_max_eod_peak_mu_pct"] + 1e-12
                and min_maint_cov_x >= g["rt_g8_min_maint_coverage_ratio"] - 1e-12
            ),
            "max_bar_open_peak_mu_pct": round(max_open_mu_pct, 2),
            "max_924_eod_peak_mu_pct": round(max_eod_mu_924_pct, 2),
            "min_924_maint_cov_x": round(min_maint_cov_x, 2),
        },
    }
    passed = sum(1 for v in gates.values() if v["pass"])
    return {"passed_gates": f"{passed}/8", "all_passed": passed == 8, "gates": gates}


def recommend_third_leg_grid(
    *,
    profile: str | None = None,
    rho: float | None = None,
    net_ir: float | None = None,
) -> dict[str, Any]:
    """Recommend low-DoF 3-point discrete weight grid for 3-slot `alpha_c` handoff.

    Either `profile` (`strong_ortho` / `moderate_ortho` / `weak_or_corr`) or `(rho, net_ir)`
    may be supplied. If both are omitted, raises ValueError.
    """
    resolved_profile: str
    if profile is not None:
        if profile not in THIRD_LEG_GRID_PROFILES:
            raise ValueError(
                f"Unknown third-leg profile '{profile}'; expected one of "
                f"{sorted(THIRD_LEG_GRID_PROFILES.keys())}"
            )
        resolved_profile = profile
    else:
        if rho is None and net_ir is None:
            raise ValueError("Provide --third-leg-profile or at least one of --third-leg-rho / --third-leg-ir")
        eff_rho = 0.25 if rho is None else float(rho)
        eff_ir = 2.0 if net_ir is None else float(net_ir)
        if eff_rho > 0.40 + 1e-12 or eff_ir < 1.5 - 1e-12:
            resolved_profile = "weak_or_corr"
        elif eff_rho <= 0.25 + 1e-12 and eff_ir >= 2.0 - 1e-12:
            resolved_profile = "strong_ortho"
        else:
            resolved_profile = "moderate_ortho"

    meta = THIRD_LEG_GRID_PROFILES[resolved_profile]
    points = [
        {"wa_pct": wa, "wb_pct": wb, "wc_pct": wc, "tag": f"{wa}_{wb}_{wc}"}
        for wa, wb, wc in meta["grid_triples"]
    ]
    return {
        "profile": resolved_profile,
        "label": meta["label"],
        "criteria": meta["criteria"],
        "input_rho": rho,
        "input_net_ir": net_ir,
        "h11_circuit_breaker_alert": bool(meta["h11_circuit_breaker_alert"]),
        "rationale": meta["rationale"],
        "grid_points": points,
    }


def evaluate_partial_rt_pure(
    *,
    present_cells: list[str],
    max_rejected: int,
    max_liquidations: int,
    worst_pos_years: int | None,
    worst_mdd_pct: float | None,
    worst_loss_vs_base_pct: float | None,
    p10_amt_wan: float | None,
    p5_amt_wan: float | None,
    vr_p95_pct: float | None,
    recovery_tdays: int | None,
    max_open_mu_pct: float | None,
    max_eod_mu_924_pct: float | None,
    min_maint_cov_x: float | None,
) -> dict[str, Any]:
    """Pure evaluator for partial Red-Team grids (e.g., base + worst-case cell only)."""
    g = REDTEAM_GATES
    all_cell_keys = [c[0] for c in REDTEAM_SUITE_CELLS]
    present_set = set(present_cells)
    missing_cells = [k for k in all_cell_keys if k not in present_set]

    gates: dict[str, dict[str, Any]] = {
        "RT-G1": {
            "pass": (
                max_rejected <= g["rt_g1_zero_rejected"]
                and max_liquidations <= g["rt_g1_zero_liquidations"]
            ),
            "max_rejected": max_rejected,
            "max_liquidations": max_liquidations,
        }
    }
    if (
        worst_pos_years is not None
        and worst_mdd_pct is not None
        and worst_loss_vs_base_pct is not None
    ):
        gates["RT-G6"] = {
            "pass": (
                worst_pos_years >= g["rt_g6_worst_case_min_pos_years"]
                and worst_mdd_pct <= g["rt_g6_worst_case_max_dd_pct"] + 1e-12
                and worst_loss_vs_base_pct
                <= g["rt_g6_worst_case_max_cagr_loss_vs_base_pct"] + 1e-12
            ),
            "worst_pos_years": worst_pos_years,
            "worst_mdd_pct": round(worst_mdd_pct, 2),
            "worst_loss_vs_100m_base_pct": round(worst_loss_vs_base_pct, 3),
        }
    if (
        p10_amt_wan is not None
        and p5_amt_wan is not None
        and vr_p95_pct is not None
    ):
        gates["RT-G7"] = {
            "pass": (
                p10_amt_wan >= g["rt_g7_microcap_min_p10_amt_wan"] - 1e-12
                and p5_amt_wan >= g["rt_g7_microcap_min_p5_amt_wan"] - 1e-12
                and vr_p95_pct <= g["rt_g7_microcap_200m_max_p95_vol_ratio_pct"] + 1e-12
                and recovery_tdays is not None
                and recovery_tdays <= g["rt_g7_microcap_max_recovery_tdays"]
            ),
            "p10_amt_wan": p10_amt_wan,
            "p5_amt_wan": p5_amt_wan,
            "vr_p95_pct": vr_p95_pct,
            "recovery_tdays": recovery_tdays,
        }
    if (
        max_open_mu_pct is not None
        and max_eod_mu_924_pct is not None
        and min_maint_cov_x is not None
    ):
        gates["RT-G8"] = {
            "pass": (
                max_open_mu_pct <= g["rt_g8_max_bar_open_peak_mu_pct"] + 1e-12
                and max_eod_mu_924_pct <= g["rt_g8_max_eod_peak_mu_pct"] + 1e-12
                and min_maint_cov_x >= g["rt_g8_min_maint_coverage_ratio"] - 1e-12
            ),
            "max_bar_open_peak_mu_pct": round(max_open_mu_pct, 2),
            "max_924_eod_peak_mu_pct": round(max_eod_mu_924_pct, 2),
            "min_924_maint_cov_x": round(min_maint_cov_x, 2),
        }

    passed = sum(1 for v in gates.values() if v["pass"])
    total = len(gates)
    return {
        "is_partial": True,
        "present_cells": sorted(present_cells),
        "missing_cells": missing_cells,
        "checked_gates": f"{passed}/{total}",
        "all_checked_passed": passed == total,
        "gates": gates,
    }


def _hydrate_cached_exports(bt_ids: list[int], export_base: Path) -> None:
    """Reuse local read-only cached exports from secondary roots via symlinks when missing."""
    export_base.mkdir(parents=True, exist_ok=True)
    sec_roots: list[Path] = list(SECONDARY_EXPORT_BASES)
    for raw in os.environ.get("RIDGEFORD_SECONDARY_EXPORT_BASES", "").split(os.pathsep):
        if raw.strip():
            p = Path(raw.strip()).expanduser()
            if p not in sec_roots:
                sec_roots.append(p)
    repo_scratch_exports = REPO_ROOT / "scratch" / "exports"
    if repo_scratch_exports.is_dir() and repo_scratch_exports not in sec_roots:
        sec_roots.append(repo_scratch_exports)
    for rid in bt_ids:
        target = export_base / f"bt_{rid}"
        if (
            (target / "export.json").exists()
            and (target / "positions.csv").exists()
            and (target / "logs.txt").exists()
        ):
            continue
        for sec_root in sec_roots:
            cand = sec_root / f"bt_{rid}"
            if (
                (cand / "export.json").exists()
                and (cand / "positions.csv").exists()
                and (cand / "logs.txt").exists()
            ):
                if not target.exists() and not target.is_symlink():
                    target.symlink_to(cand)
                break


# ---------------------------------------------------------------------------
# Read-Only QSuite Fetchers
# ---------------------------------------------------------------------------
def fetch_study_json(study: int) -> dict[str, Any]:
    out = subprocess.check_output(["qsuite", "study", "show", str(study), "--json"], text=True)
    return json.loads(out)


def fetch_factor_json(factor_id: int, study: int) -> dict[str, Any]:
    out = subprocess.check_output(
        ["qsuite", "factor", "show", str(factor_id), "--study", str(study), "--json"],
        text=True,
    )
    return json.loads(out)


def fetch_combines_by_factor_id(study: int) -> dict[int, dict[str, Any]]:
    try:
        out = subprocess.check_output(
            ["qsuite", "combine", "list", "--study", str(study), "--json"],
            text=True,
        )
        items = json.loads(out)
        if isinstance(items, list):
            return {
                int(c["result_factor_id"]): c
                for c in items
                if c.get("result_factor_id") is not None
            }
    except (subprocess.CalledProcessError, json.JSONDecodeError, KeyError, ValueError):
        return {}
    return {}


# ---------------------------------------------------------------------------
# Mode 1: Preflight (Zero Backtest)
# ---------------------------------------------------------------------------
def run_preflight(
    *,
    study: int,
    build_id: int,
    alpha_id: int,
    alpha_b_id: int | None,
    alpha_c_id: int | None,
    wb_pct: int,
    wc_pct: int,
    hedge_ratio_pct: int,
    capital_m: int,
    top_k: int,
    hold_buffer_k: int,
    vol_ortho_lambda_pct: int,
    name_prefix: str,
    include_redteam_suite: bool,
    allow_track2_reference: bool,
    no_legacy_exempt: bool,
    stock_share: float | None = None,
    fut_min_share_bps: int | None = None,
    roll_policy: str | None = None,
    third_leg_profile: str | None = None,
    third_leg_rho: float | None = None,
    third_leg_ir: float | None = None,
) -> dict[str, Any]:
    """Execute full zero-backtest preflight admission check and Dry-Run command generation."""
    study_guard = validate_study_guard_payload(fetch_study_json(study), study)
    combines_map = fetch_combines_by_factor_id(study)

    slot_pairs: list[tuple[str, int]] = [("alpha", alpha_id)]
    if alpha_b_id is not None:
        slot_pairs.append(("alpha_b", alpha_b_id))
    if alpha_c_id is not None:
        slot_pairs.append(("alpha_c", alpha_c_id))

    eff_wb = wb_pct if alpha_b_id is not None else 0
    eff_wc = wc_pct if alpha_c_id is not None else 0
    weights = resolve_slot_weights(eff_wb, eff_wc)

    exempt_ids: set[int] = set() if no_legacy_exempt else set(GRANDFATHERED_LEGACY_ANCHORS)
    factor_reports: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []

    for slot_name, fid in slot_pairs:
        f_payload = fetch_factor_json(fid, study)
        rep = evaluate_factor_preflight(
            f_payload,
            combines_map.get(fid),
            allow_track2_reference=allow_track2_reference,
            legacy_exempt_ids=exempt_ids,
        )
        rep["slot"] = slot_name
        factor_reports.append(rep)
        errors.extend(rep["errors"])
        warnings.extend(rep["warnings"])

    ortho_errors = validate_anti_double_ortho(factor_reports, vol_ortho_lambda_pct)
    errors.extend(ortho_errors)

    # Determine overall track assignment
    if any(r["assigned_track"] == "track1_rejected" for r in factor_reports):
        overall_track = "track1_rejected"
    elif any(r["assigned_track"] == "track2_reference" for r in factor_reports):
        overall_track = "track2_reference"
    else:
        overall_track = "track1"

    third_leg_rec: dict[str, Any] | None = None
    if third_leg_profile is not None or third_leg_rho is not None or third_leg_ir is not None:
        third_leg_rec = recommend_third_leg_grid(
            profile=third_leg_profile,
            rho=third_leg_rho,
            net_ir=third_leg_ir,
        )
        if third_leg_rec["h11_circuit_breaker_alert"]:
            warnings.append(
                "H11 DILUTION CIRCUIT BREAKER ALERT: 3rd leg classified as weak_or_corr "
                "(ρ > 0.40 or net IR < 1.5); restricted to 10%-15% satellite probe only — "
                "abort alpha_c if realized Jaccard > 0.35 or ρ > 0.55."
            )

    if third_leg_rec is not None and alpha_b_id is not None and alpha_c_id is not None:
        cmd_specs: list[dict[str, Any]] = []
        cap_violations: list[str] = []
        for pt in third_leg_rec["grid_points"]:
            pt_prefix = f"{name_prefix}_w{pt['tag']}"
            pt_specs, pt_viols = build_suite_commands(
                study=study,
                build_id=build_id,
                name_prefix=pt_prefix,
                alpha_id=alpha_id,
                alpha_b_id=alpha_b_id,
                alpha_c_id=alpha_c_id,
                wb_pct=pt["wb_pct"],
                wc_pct=pt["wc_pct"],
                hedge_ratio_pct=hedge_ratio_pct,
                capital_m=capital_m,
                include_redteam_suite=include_redteam_suite,
                stock_share=stock_share,
                fut_min_share_bps=fut_min_share_bps,
                roll_policy=roll_policy,
                top_k=top_k,
                hold_buffer_k=hold_buffer_k,
                vol_ortho_lambda_pct=vol_ortho_lambda_pct,
            )
            for s in pt_specs:
                s["slot_grid_point"] = pt["tag"]
            cmd_specs.extend(pt_specs)
            cap_violations.extend(pt_viols)
    else:
        cmd_specs, cap_violations = build_suite_commands(
            study=study,
            build_id=build_id,
            name_prefix=name_prefix,
            alpha_id=alpha_id,
            alpha_b_id=alpha_b_id,
            alpha_c_id=alpha_c_id,
            wb_pct=eff_wb,
            wc_pct=eff_wc,
            hedge_ratio_pct=hedge_ratio_pct,
            capital_m=capital_m,
            include_redteam_suite=include_redteam_suite,
            stock_share=stock_share,
            fut_min_share_bps=fut_min_share_bps,
            roll_policy=roll_policy,
            top_k=top_k,
            hold_buffer_k=hold_buffer_k,
            vol_ortho_lambda_pct=vol_ortho_lambda_pct,
        )
    errors.extend(cap_violations)

    passed = len(errors) == 0
    return {
        "mode": "preflight",
        "passed": passed,
        "overall_track": overall_track,
        "freeze_eligible": passed and overall_track == "track1",
        "study_guard": study_guard,
        "strategy_contract": {
            "strategy": FROZEN_STRATEGY,
            "version": FROZEN_VERSION,
            "build_id": build_id,
            "slot_weights_pct": {
                "alpha": round(weights[0] * 100.0, 2),
                "alpha_b": round(weights[1] * 100.0, 2),
                "alpha_c": round(weights[2] * 100.0, 2),
            },
            "vol_ortho_lambda_pct": vol_ortho_lambda_pct,
            "hedge_ratio_pct": hedge_ratio_pct,
            "top_k": top_k,
            "hold_buffer_k": hold_buffer_k,
        },
        "third_leg_recommendation": third_leg_rec,
        "factors": factor_reports,
        "errors": errors,
        "warnings": warnings,
        "dry_run_commands": cmd_specs,
    }


# ---------------------------------------------------------------------------
# Mode 2: Offline Audit (Zero Backtest)
# ---------------------------------------------------------------------------
def _summarize_base_run(
    rec: dict[str, Any],
    *,
    label: str,
    track: str,
    sq_diag: dict[str, Any] | None = None,
    mc_diag: dict[str, Any] | None = None,
) -> dict[str, Any]:
    t = rec["telemetry"]
    pi = rec["pnl_identity"]
    g = rec["v22_gates"]
    yearly = {int(y["year"]): round(y["ret"] * 100.0, 2) for y in rec["yearly"]}
    stress = {
        k: {
            "ret_pct": round(rec["stress"][k]["ret"] * 100.0, 2),
            "mdd_pct": round(rec["stress"][k]["mdd"] * 100.0, 2),
        }
        for k in CANONICAL_STRESS_KEYS
    }
    return {
        "bt": rec["id"],
        "name": rec["name"],
        "label": label,
        "track": track,
        "initial_cash_m": round(rec["initial_cash"] / 1e6, 1),
        "cagr_pct": round(rec["cagr"] * 100.0, 2),
        "mdd_pct": round(rec["max_dd"] * 100.0, 2),
        "mdd_span": f"{rec['mdd_detail']['peak_date']}..{rec['mdd_detail']['trough_date']}",
        "mdd_recovery_tdays": rec["mdd_detail"]["recovery_tdays"],
        "ann_vol_pct": round(rec["ann_vol"] * 100.0, 2),
        "sharpe": round(rec["sharpe"], 3),
        "sortino": round(rec["sortino"], 3),
        "calmar": round(rec["calmar"], 3),
        "pos_years": f"{rec['pos_years']}/{rec['total_years']}",
        "yearly_pct": yearly,
        "stress": stress,
        "stock_ann_to": t.get("stock_ann_to"),
        "w_300_pct": t.get("w_300_pct"),
        "w_500_pct": t.get("w_500_pct"),
        "w_other_pct": t.get("w_other_pct"),
        "capacity_wan": round(rec["capacity_wan"], 0),
        "peak_mu_pct": t.get("peak_mu_pct"),
        "ic_vol_share_pct": t.get("ic_vol_share_pct"),
        "ann_drag_pct": t.get("ann_drag_on_eq_pct"),
        "pnl_identity": {
            "stock_net_wan": pi.get("stock_net_wan"),
            "spot_hedge_wan": pi.get("exact_spot_tot_wan"),
            "basis_drag_wan": pi.get("exact_basis_drag_wan"),
            "tot_pnl_wan": round(float(pi["tot_pnl_wan"]), 2),
            "identity_err_wan": (
                round(float(pi["identity_err_wan"]), 4)
                if pi.get("identity_err_wan") is not None
                else None
            ),
        },
        "v22_gaps": {
            "cagr_gap_to_15pct": round(float(g["cagr_gap_pct"]), 2),
            "mdd_margin_to_12pct": round(float(g["mdd_margin_pct"]), 2),
            "sharpe_gap_to_1p20": round(float(g["sharpe_gap"]), 3),
            "calmar_gap_to_1p30": round(float(g["calmar_gap"]), 3),
            "pos_years_ok": bool(g["pos_years_ok"]),
            "core_gates_passed": sum(
                [
                    rec["cagr"] >= V22_GATES["cagr_min"],
                    rec["max_dd"] <= V22_GATES["mdd_max"],
                    rec["sharpe"] >= V22_GATES["sharpe_min"],
                    rec["calmar"] >= V22_GATES["calmar_min"],
                    bool(g["pos_years_ok"]),
                ]
            ),
        },
        "squeeze_924": (
            {
                "open_peak_mu_pct": sq_diag["log_bar_open_peak_mu_pct"],
                "eod_peak_mu_924_pct": sq_diag["window_924"]["peak_eod_mu_pct"],
                "eod_peak_mu_924_date": sq_diag["window_924"]["peak_eod_mu_date"],
                "min_maint_cov_x": sq_diag["window_924"]["min_maint_cov_x"],
                "min_extra_jump_pct": sq_diag["window_924"]["min_extra_jump_to_liq_pct"],
            }
            if sq_diag is not None
            else None
        ),
        "microcap_diag": (
            {
                "window_ret_pct": mc_diag["window_ret_pct"],
                "window_mdd_pct": mc_diag["window_mdd_pct"],
                "recovery_tdays": mc_diag["recovery_tdays"],
                "p10_amt_wan": mc_diag["liquidity"].get("daily_p10_amt_wan_mean"),
                "p5_amt_wan": mc_diag["liquidity"].get("daily_p5_amt_wan_mean"),
                "vr_p95_pct": mc_diag["liquidity"].get("trade_vol_ratio_p95_pct"),
            }
            if mc_diag is not None
            else None
        ),
        "rejected": rec["rejected"],
        "liquidations": rec["liquidations"],
        "partial_fills": rec["partial_fills"],
    }


def run_audit(
    *,
    study: int,
    tiers: list[dict[str, Any]],
    export_base: Path | None = None,
    idx_csv: Path | None = None,
    liq_csv: Path | None = None,
    check_pr254: bool = False,
) -> dict[str, Any]:
    """Run standardized offline audit on one or more backtest tiers (zero new backtests)."""
    eff_export_base = resolve_export_base(export_base)
    eff_export_base.mkdir(parents=True, exist_ok=True)
    study_guard = validate_study_guard_payload(fetch_study_json(study), study)

    all_ids: set[int] = set()
    liq_diag_ids: set[int] = set()
    for tier in tiers:
        base_bt = int(tier["base_bt"])
        all_ids.add(base_bt)
        liq_diag_ids.add(base_bt)
        grid = {k: int(v) for k, v in (tier.get("grid") or {}).items()}
        for rid in grid.values():
            all_ids.add(rid)
        if "200m_r1" in grid:
            liq_diag_ids.add(grid["200m_r1"])
        if "worst_200m_25bps_3t_r3a" in grid:
            liq_diag_ids.add(grid["worst_200m_25bps_3t_r3a"])
        for rid in tier.get("pr254_bt_ids") or []:
            all_ids.add(int(rid))

    _hydrate_cached_exports(sorted(all_ids), eff_export_base)

    records: dict[int, dict[str, Any]] = {}
    for rid in sorted(all_ids):
        rec = extract_run_record(rid, study)
        rec["pnl_identity"] = compute_exact_pnl_identity(rec, None, study)
        assert_pnl_identity_closed(rec["pnl_identity"], rid)
        rec["v22_gates"] = evaluate_v22_gates(rec)
        records[rid] = rec

    idx_df = ensure_index_bars_csv(study, idx_csv)
    liq_df = ensure_microcap_liq_csv(
        liq_csv,
        study=study,
        export_base=eff_export_base,
        bt_ids=sorted(liq_diag_ids),
    )

    tier_audits: list[dict[str, Any]] = []
    pr254_ids_to_check: list[int] = []

    for tier in tiers:
        base_bt = int(tier["base_bt"])
        label = str(tier.get("label") or f"BT#{base_bt}")
        track = str(tier.get("track") or "track1")
        grid = {k: int(v) for k, v in (tier.get("grid") or {}).items()}

        rt_result: dict[str, Any] | None = None
        partial_rt: dict[str, Any] | None = None
        if len(grid) == 8:
            rt_result = audit_redteam_family(
                label,
                grid,
                records,
                study,
                eff_export_base,
                idx_df,
                liq_df,
            )
            sq_diag = rt_result["squeeze_924"]["base_100m"]
            mc_diag = rt_result["microcap_diag"]["base_100m"]
            yearly_basis = rt_result["yearly_basis_drag"]["base_100m"]
        else:
            sq_diag = compute_924_squeeze_diagnostics(
                base_bt, study, eff_export_base, records[base_bt]
            )
            mc_diag = compute_microcap_window_diagnostics(
                base_bt, study, eff_export_base, liq_df, records[base_bt]
            )
            yearly_basis = compute_yearly_basis_drag(
                base_bt, study, eff_export_base, idx_df, records[base_bt]
            )
            if grid:
                present_recs = [records[rid] for rid in grid.values()]
                max_rej = max(int(r["rejected"]) for r in present_recs)
                max_liq = max(int(r["liquidations"]) for r in present_recs)

                worst_bt = grid.get("worst_200m_25bps_3t_r3a")
                sq_cells = [sq_diag]
                mc_for_g7 = mc_diag
                worst_summary: dict[str, Any] | None = None
                worst_pos_years: int | None = None
                worst_mdd_pct: float | None = None
                worst_loss_pct: float | None = None
                if worst_bt is not None:
                    r_base = records[base_bt]
                    r_worst = records[worst_bt]
                    sq_worst = compute_924_squeeze_diagnostics(
                        worst_bt, study, eff_export_base, r_worst
                    )
                    mc_worst = compute_microcap_window_diagnostics(
                        worst_bt, study, eff_export_base, liq_df, r_worst
                    )
                    sq_cells.append(sq_worst)
                    mc_for_g7 = mc_worst
                    worst_pos_years = int(r_worst["pos_years"])
                    worst_mdd_pct = float(r_worst["max_dd"] * 100.0)
                    worst_loss_pct = float((r_base["cagr"] - r_worst["cagr"]) * 100.0)
                    worst_summary = _summarize_base_run(
                        r_worst,
                        label=f"{label} [Worst-Case]",
                        track=track,
                        sq_diag=sq_worst,
                        mc_diag=mc_worst,
                    )

                partial_rt = evaluate_partial_rt_pure(
                    present_cells=list(grid.keys()),
                    max_rejected=max_rej,
                    max_liquidations=max_liq,
                    worst_pos_years=worst_pos_years,
                    worst_mdd_pct=worst_mdd_pct,
                    worst_loss_vs_base_pct=worst_loss_pct,
                    p10_amt_wan=mc_for_g7["liquidity"].get("daily_p10_amt_wan_mean"),
                    p5_amt_wan=mc_for_g7["liquidity"].get("daily_p5_amt_wan_mean"),
                    vr_p95_pct=mc_for_g7["liquidity"].get("trade_vol_ratio_p95_pct"),
                    recovery_tdays=mc_for_g7.get("recovery_tdays"),
                    max_open_mu_pct=max(float(s["log_bar_open_peak_mu_pct"]) for s in sq_cells),
                    max_eod_mu_924_pct=max(
                        float(s["window_924"]["peak_eod_mu_pct"]) for s in sq_cells
                    ),
                    min_maint_cov_x=min(float(s["window_924"]["min_maint_cov_x"]) for s in sq_cells),
                )
                partial_rt["worst_summary"] = worst_summary

        summary = _summarize_base_run(
            records[base_bt],
            label=label,
            track=track,
            sq_diag=sq_diag,
            mc_diag=mc_diag,
        )

        if check_pr254:
            ids_for_tier = [int(x) for x in (tier.get("pr254_bt_ids") or [base_bt])]
            for x in ids_for_tier:
                if x not in pr254_ids_to_check:
                    pr254_ids_to_check.append(x)

        tier_audits.append(
            {
                "tier_id": tier.get("tier_id") or f"bt_{base_bt}",
                "label": label,
                "track": track,
                "base_summary": summary,
                "redteam": rt_result,
                "partial_redteam": partial_rt,
                "yearly_basis_base": yearly_basis,
            }
        )

    pr254_audits: dict[int, dict[str, Any]] = {}
    if check_pr254 and pr254_ids_to_check:
        pr254_audits = run_pr254_with_delist(pr254_ids_to_check, study, eff_export_base)

    return {
        "mode": "audit",
        "study_guard": study_guard,
        "oos_cutoff": OOS_CUTOFF,
        "pnl_identity_max_err_wan": PNL_IDENTITY_MAX_ERR_WAN,
        "tiers": tier_audits,
        "pr254_audits": pr254_audits,
    }


def render_preflight_markdown(res: dict[str, Any]) -> str:
    """Render concise structured Markdown preflight scorecard."""
    sg = res["study_guard"]
    sc = res["strategy_contract"]
    status = "PASS" if res["passed"] else "BLOCKED"
    lines = [
        f"# v2-M2 Preflight Admission Report ({status})",
        "",
        (
            f"- **Study Guard**: Study `{sg['study_id']}` (`{sg['name']}`), `Seg2 = {sg['seg2_status']}`, "
            f"`unlocked_at = {sg['seg2_unlocked_at']}`, `fee_bps = {sg['fee_bps']}`"
        ),
        (
            f"- **Strategy**: `{sc['strategy']}` `{sc['version']}` (`build_id = {sc['build_id']}`), "
            f"slots = `{sc['slot_weights_pct']}`, `h = {sc['hedge_ratio_pct']}%`, "
            f"`k/b = {sc['top_k']}/{sc['hold_buffer_k']}`, `vol_ortho = {sc['vol_ortho_lambda_pct']}`"
        ),
        f"- **Track Assignment**: `{res['overall_track']}` | **Freeze Eligible**: `{res['freeze_eligible']}`",
        "",
        "## Factor Admission Checks",
        "",
        "| Slot | Factor ID | Name | `corr_vol` (`<=0.25`) | `corr_size` (`>=0.32`) | `to10_5d` (`<=0.18`) | `fee_bps` (`==15`) | Native PN | Track | Status |",
        "|---|---:|---|---:|---:|---:|---:|---|---|---|",
    ]
    for f in res["factors"]:
        cv = f"{f['corr_vol']:+.4f} {'✓' if f['corr_vol_ok'] else '✗'}"
        cs = f"{f['corr_size']:+.4f} {'✓' if f['corr_size_ok'] else '✗'}"
        to = f"{f['to10_5d']:.4f} {'✓' if f['to10_5d_ok'] else ('⚠' if f['is_grandfathered_legacy'] else '✗')}"
        fb = f"{f['eval_fee_bps']:.1f} {'✓' if f['eval_fee_bps_ok'] else ('⚠' if f['is_grandfathered_legacy'] else '✗')}"
        st = "PASS" if f["passed"] else "FAIL"
        lines.append(
            f"| `{f['slot']}` | `{f['factor_id']}` | `{f['name']}` | {cv} | {cs} | {to} | {fb} | "
            f"`{f['has_native_post_neutralize']}` | `{f['assigned_track']}` | **{st}** |"
        )
    if res.get("third_leg_recommendation") is not None:
        tl = res["third_leg_recommendation"]
        grid_str = ", ".join(
            f"`{p['wa_pct']}/{p['wb_pct']}/{p['wc_pct']}`" for p in tl["grid_points"]
        )
        lines.extend(
            [
                "",
                "## 3-Slot `alpha_c` Hot-Standby Discrete Grid Recommendation",
                "",
                f"- **Profile**: `{tl['profile']}` — {tl['label']}",
                f"- **Discrete Weight Grid (`alpha / alpha_b / alpha_c`)**: {grid_str}",
                f"- **H11 Dilution Circuit-Breaker Alert**: `{tl['h11_circuit_breaker_alert']}`",
                f"- **Rationale**: {tl['rationale']}",
            ]
        )
    if res["warnings"]:
        lines.extend(["", "### Warnings"])
        for w in res["warnings"]:
            lines.append(f"- ⚠ {w}")
    if res["errors"]:
        lines.extend(["", "### Blocking Errors"])
        for e in res["errors"]:
            lines.append(f"- ✗ {e}")
    lines.extend(["", "## Dry-Run Commands"])
    for item in res["dry_run_commands"]:
        lines.append(f"- `{item['cell']}` (`{item['run_name']}`):")
        lines.append(f"  ```bash\n  {item['cmd_shell']}\n  ```")
    return "\n".join(lines) + "\n"


def render_audit_markdown(res: dict[str, Any]) -> str:
    """Render dual-track structured Markdown audit scorecard and v2.2 gap table."""
    sg = res["study_guard"]
    track1 = [t for t in res["tiers"] if t["track"] == "track1"]
    track2 = [t for t in res["tiers"] if t["track"] != "track1"]

    lines = [
        "# Ridgeford v2-M2 Standardized Audit Scorecard",
        "",
        (
            f"- **Study Firewall**: Study `{sg['study_id']}` (`{sg['name']}`), "
            f"`Seg2 = {sg['seg2_status']}` (`unlocked_at = {sg['seg2_unlocked_at']}`), "
            f"`max(trade_date) < {res['oos_cutoff']}` verified across all curves, positions, and trades."
        ),
        f"- **Exact 6-Year PnL Identity Closure**: All audited runs verified `|err| <= {res['pnl_identity_max_err_wan']:.2f}w`.",
        "",
    ]

    def append_track_section(title: str, items: list[dict[str, Any]]) -> None:
        if not items:
            return
        lines.extend(
            [
                f"## {title}",
                "",
                "### Core Performance, Exact 6-Year PnL Identity & `v2.2` Hard-Gate Gaps",
                "",
                "| Tier / Role | `BT#` | CAGR (`Δ15%`) | MaxDD (`+12%`) | Sharpe (`Δ1.20`) | Calmar (`Δ1.30`) | PosYrs | `2022` | Stock / Spot / Drag (Err) | 924 EOD MU (Cov) | RT Score |",
                "|---|---:|---:|---:|---:|---:|---|---:|---|---|---|",
            ]
        )
        for item in items:
            b = item["base_summary"]
            g = b["v22_gaps"]
            pi = b["pnl_identity"]
            sq = b["squeeze_924"]
            rt = item["redteam"]
            prt = item.get("partial_redteam")
            if rt is not None:
                rt_str = f"**{rt['passed_gates']}**"
            elif prt is not None:
                badge = "PASS" if prt["all_checked_passed"] else "FAIL"
                n_pend = len(prt["missing_cells"])
                rt_str = f"**Partial {badge}** ({prt['checked_gates']}, {n_pend} pending)"
            else:
                rt_str = "Single-Run"
            sq_str = (
                f"{sq['eod_peak_mu_924_pct']:.2f}% ({sq['min_maint_cov_x']:.2f}x)"
                if sq is not None
                else "—"
            )
            pnl_str = (
                f"{pi['stock_net_wan']:+.1f} / {pi['spot_hedge_wan']:+.1f} / "
                f"{pi['basis_drag_wan']:+.1f}w ({pi['identity_err_wan']:+.3f}w)"
                if pi["stock_net_wan"] is not None
                else f"Net {pi['tot_pnl_wan']:+.1f}w"
            )
            lines.append(
                f"| {b['label']} | `{b['bt']}` | {b['cagr_pct']:.2f}% (`{g['cagr_gap_to_15pct']:+.2f}%`) | "
                f"{b['mdd_pct']:.2f}% (`{g['mdd_margin_to_12pct']:+.2f}%`) | "
                f"{b['sharpe']:.3f} (`{g['sharpe_gap_to_1p20']:+.3f}`) | "
                f"{b['calmar']:.3f} (`{g['calmar_gap_to_1p30']:+.3f}`) | "
                f"{b['pos_years']} | {b['yearly_pct'].get(2022, 0.0):+.2f}% | "
                f"{pnl_str} | {sq_str} | {rt_str} |"
            )

        lines.extend(
            [
                "",
                "### Five Canonical Historical Stress Windows (Return / Window MDD)",
                "",
                "| Tier / Role | `BT#` | `19.04-08` 贸易摩擦 | `20.09-21.02` 抱团 | `22.01-04` 深熊 | `23.11-24.02` 微盘 | `24.09-12` 924急涨 |",
                "|---|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for item in items:
            b = item["base_summary"]
            st = b["stress"]
            cols = [
                f"{st[k]['ret_pct']:+.2f}% / {st[k]['mdd_pct']:.2f}%"
                for k in CANONICAL_STRESS_KEYS
            ]
            lines.append(f"| {b['label']} | `{b['bt']}` | " + " | ".join(cols) + " |")

        rt_items = [x for x in items if x["redteam"] is not None]
        if rt_items:
            lines.extend(
                [
                    "",
                    "### Red-Team Hard Gate Scorecard (`RT-G1..RT-G8`)",
                    "",
                    "| Tier / Role | `BT#` | RT-G1 | RT-G2 (Slip) | RT-G3 (Tick) | RT-G4 (Scale) | RT-G5 (IC Roll) | RT-G6 (Worst) | RT-G7 (Micro) | RT-G8 (924) | Score |",
                    "|---|---:|---|---|---|---|---|---|---|---|---|",
                ]
            )
            def _fmt_g(gt_map: dict[str, Any], key: str, detail: str) -> str:
                status_tag = "PASS" if gt_map[key]["pass"] else "FAIL"
                return f"{status_tag} ({detail})"

            for item in rt_items:
                b = item["base_summary"]
                rt = item["redteam"]
                gt = rt["gates"]
                g1_d = f"{gt['RT-G1']['max_rejected']}/{gt['RT-G1']['max_liquidations']}"
                g2_d = f"{gt['RT-G2']['slope_per_5bps_pct']:+.3f}%/5b, {gt['RT-G2']['stress25_mdd_pct']:.2f}%"
                g3_d = f"{gt['RT-G3']['delta_drag_per_tick_pct']:+.4f}%/t"
                g4_d = f"{gt['RT-G4']['spread_50_200_pct']:.3f}%/{gt['RT-G4']['drop_100_to_300_r3a_pct']:.3f}%"
                g5_d = f"{gt['RT-G5']['ic_vol_share_200m_r1_pct']:.3f}%→{gt['RT-G5']['ic_vol_share_200m_r3a_pct']:.3f}%"
                g6_d = f"-{gt['RT-G6']['worst_loss_vs_100m_base_pct']:.3f}%, {gt['RT-G6']['worst_mdd_pct']:.2f}%"
                g7_d = f"P10 {gt['RT-G7']['p10_amt_wan']}w, {gt['RT-G7']['recovery_tdays_200m']}td"
                g8_d = f"EOD {gt['RT-G8']['max_924_eod_peak_mu_pct']:.2f}%, {gt['RT-G8']['min_924_maint_cov_x']:.2f}x"
                lines.append(
                    f"| {b['label']} | `{b['bt']}` | "
                    f"{_fmt_g(gt, 'RT-G1', g1_d)} | {_fmt_g(gt, 'RT-G2', g2_d)} | "
                    f"{_fmt_g(gt, 'RT-G3', g3_d)} | {_fmt_g(gt, 'RT-G4', g4_d)} | "
                    f"{_fmt_g(gt, 'RT-G5', g5_d)} | {_fmt_g(gt, 'RT-G6', g6_d)} | "
                    f"{_fmt_g(gt, 'RT-G7', g7_d)} | {_fmt_g(gt, 'RT-G8', g8_d)} | "
                    f"**{rt['passed_gates']}** |"
                )

        prt_items = [x for x in items if x.get("partial_redteam") is not None]
        if prt_items:
            lines.extend(
                [
                    "",
                    "### Partial / Worst-Case Red-Team Verification (`RT-G1 / RT-G6 / RT-G7 / RT-G8`)",
                    "",
                    "| Tier / Role | Base `BT#` | Worst `BT#` | Worst CAGR (Loss) | Worst MDD | Checked Gates | Pending Cells |",
                    "|---|---:|---:|---:|---:|---|---|",
                ]
            )
            for item in prt_items:
                b = item["base_summary"]
                prt = item["partial_redteam"]
                ws = prt.get("worst_summary")
                gt = prt["gates"]
                worst_bt_s = f"`{ws['bt']}`" if ws is not None else "—"
                worst_cagr_s = (
                    f"{ws['cagr_pct']:.2f}% (`-{gt['RT-G6']['worst_loss_vs_100m_base_pct']:.3f}%`)"
                    if ws is not None and "RT-G6" in gt
                    else "—"
                )
                worst_mdd_s = f"{ws['mdd_pct']:.2f}%" if ws is not None else "—"
                pend_s = ", ".join(f"`{c}`" for c in prt["missing_cells"]) or "None"
                status_s = "PASS" if prt["all_checked_passed"] else "FAIL"
                lines.append(
                    f"| {b['label']} | `{b['bt']}` | {worst_bt_s} | {worst_cagr_s} | {worst_mdd_s} | "
                    f"**{status_s} ({prt['checked_gates']})** | {pend_s} |"
                )
        lines.append("")

    append_track_section("Track 1｜严格合规主轨 (`|corr_vol| <= 0.25`, Freeze-Eligible)", track1)
    append_track_section(
        "Track 2｜宽松去波参考轨 (`|corr_vol| > 0.25`, Reference Only — NOT Freeze-Eligible)",
        track2,
    )

    pr254 = res.get("pr254_audits") or {}
    if pr254:
        lines.extend(
            [
                "## PR #254 Trade-Level `realized_pnl` ΔNAV Closure & `IF/IC` Audit",
                "",
                "| `BT#` | Total Fills | Close Coverage | Delist Adj (元) | Post-Delist Unrounded Residual (元 / bps) | Clean Stock Max Diff | `IF / IC` Total Diff | Verdict |",
                "|---:|---:|---|---:|---:|---:|---:|---|",
            ]
        )
        for rid, au in sorted(pr254.items(), key=lambda kv: int(kv[0])):
            nc = au["nav_closure"]
            fl = au["futures_leg_audit"]
            pf = nc["csv_4dp_rounding_proof"]
            dl = au["delist_reconciliation"]
            ok = (
                au["close_coverage_pct"] == 100.0
                and abs(float(dl["residual_after_delist_unround_bps"])) < 0.05
                and fl["pass"]
            )
            lines.append(
                f"| `{rid}` | {au['total_fills']} | {au['close_non_null']}/{au['close_count']} "
                f"({au['close_coverage_pct']:.2f}%) | {dl['total_unbooked_delist_pnl_yuan']:+.2f} | "
                f"{dl['residual_after_delist_unround_yuan']:+.2f} ({dl['residual_after_delist_unround_bps']:+.6f} bps) | "
                f"{pf['clean_closed_stock_max_abs_diff_yuan']} | "
                f"{fl['legs']['IF']['total_diff']} / {fl['legs']['IC']['total_diff']} | "
                f"{'**PASS**' if ok else '**FAIL**'} |"
            )
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Mode 3: End-to-End Run (Preflight Circuit-Breaker -> Submit -> Audit)
# ---------------------------------------------------------------------------
def run_end_to_end(
    *,
    preflight_kwargs: dict[str, Any],
    export_base: Path | None = None,
    idx_csv: Path | None = None,
    liq_csv: Path | None = None,
    check_pr254: bool = False,
    submit_fn: Any = None,
) -> dict[str, Any]:
    """Run preflight, abort on any gate failure, else submit backtests and chain into audit."""
    pre = run_preflight(**preflight_kwargs)
    if not pre["passed"]:
        raise RuntimeError(
            "PREFLIGHT CIRCUIT BREAKER TRIPPED — zero backtests submitted:\n"
            + "\n".join(f"  - {e}" for e in pre["errors"])
        )

    def _default_submit(cmd: list[str]) -> int:
        out = subprocess.check_output(cmd, text=True)
        resp = json.loads(out)
        return int(resp.get("summary", resp)["id"])

    exec_submit = submit_fn or _default_submit
    submitted: dict[str, int] = {}
    for spec in pre["dry_run_commands"]:
        rid = exec_submit(spec["cmd"])
        submitted[spec["cell"]] = rid

    if len(submitted) == 8:
        base_bt = submitted["100m_r1"]
        tier_spec = [
            {
                "tier_id": preflight_kwargs["name_prefix"],
                "label": preflight_kwargs["name_prefix"],
                "track": pre["overall_track"],
                "base_bt": base_bt,
                "grid": submitted,
                "pr254_bt_ids": [base_bt, submitted["200m_r1"], submitted["worst_200m_25bps_3t_r3a"]],
            }
        ]
    else:
        only_bt = next(iter(submitted.values()))
        tier_spec = [
            {
                "tier_id": preflight_kwargs["name_prefix"],
                "label": preflight_kwargs["name_prefix"],
                "track": pre["overall_track"],
                "base_bt": only_bt,
                "grid": {},
                "pr254_bt_ids": [only_bt],
            }
        ]

    audit_res = run_audit(
        study=preflight_kwargs["study"],
        tiers=tier_spec,
        export_base=export_base,
        idx_csv=idx_csv,
        liq_csv=liq_csv,
        check_pr254=check_pr254,
    )
    return {"mode": "run", "preflight": pre, "submitted_bt_ids": submitted, "audit": audit_res}


# ---------------------------------------------------------------------------
# CLI Argument Parsing & Entrypoint
# ---------------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Ridgeford v2-M2 One-Click Signal Intake Preflight & Red-Team Audit CLI."
    )
    parser.add_argument(
        "--mode",
        choices=["preflight", "audit", "run"],
        required=True,
        help="Execution mode: preflight (read-only), audit (offline), or run (preflight->submit->audit).",
    )
    parser.add_argument("--study", type=int, default=DEFAULT_STUDY)
    parser.add_argument("--build-id", type=int, default=FROZEN_BUILD_ID)

    # Preflight / Run parameters
    parser.add_argument("--alpha", type=int, default=None, help="Primary slot `alpha` factor ID.")
    parser.add_argument("--alpha-b", type=int, default=None, help="Optional `alpha_b` factor ID.")
    parser.add_argument("--alpha-c", type=int, default=None, help="Optional `alpha_c` factor ID.")
    parser.add_argument("--wb", type=int, default=0, help="Slot `alpha_b` weight pct (0..100).")
    parser.add_argument("--wc", type=int, default=0, help="Slot `alpha_c` weight pct (0..100).")
    parser.add_argument("--hedge-ratio", type=int, default=50, help="Target hedge ratio pct.")
    parser.add_argument("--capital-m", type=int, default=100, help="Initial capital in million CNY.")
    parser.add_argument("--top-k", type=int, default=120)
    parser.add_argument("--hold-buffer-k", type=int, default=350)
    parser.add_argument("--vol-ortho", type=int, default=0, help="Strategy vol_ortho_lambda_pct.")
    parser.add_argument("--stock-share", type=float, default=None, help="Explicit stock share override.")
    parser.add_argument("--fut-min-share-bps", type=int, default=None, help="Explicit fmin override.")
    parser.add_argument("--roll-policy", type=str, default=None, help="Explicit roll_policy override.")
    parser.add_argument("--name-prefix", type=str, default="v2m2_cand")
    parser.add_argument(
        "--redteam-suite",
        action="store_true",
        help="Generate/submit full 8-cell Red-Team stress matrix instead of single base run.",
    )
    parser.add_argument(
        "--allow-track2-reference",
        action="store_true",
        help="Allow |corr_vol| > 0.25 signals explicitly as Track 2 Reference (NOT freeze-eligible).",
    )
    parser.add_argument(
        "--no-legacy-exempt",
        action="store_true",
        help="Disable pre-Wave-2A legacy eval exemption (enforces fee_bps==15 & to10_5d<=0.18 on all IDs).",
    )
    parser.add_argument(
        "--third-leg-profile",
        choices=sorted(THIRD_LEG_GRID_PROFILES.keys()),
        default=None,
        help="3-slot alpha_c hot-standby weight grid profile (strong_ortho, moderate_ortho, weak_or_corr).",
    )
    parser.add_argument(
        "--third-leg-rho",
        type=float,
        default=None,
        help="Estimated correlation rho of candidate alpha_c vs P1* core (auto-selects 3-point grid).",
    )
    parser.add_argument(
        "--third-leg-ir",
        type=float,
        default=None,
        help="Single-leg net IR of candidate alpha_c (auto-selects 3-point grid alongside --third-leg-rho).",
    )

    # Audit parameters
    parser.add_argument("--bt-ids", type=int, nargs="+", default=None, help="Ad-hoc BT IDs to audit.")
    parser.add_argument(
        "--tier-spec",
        type=Path,
        default=None,
        help="JSON file specifying one or more tiers with 8-cell Red-Team grids.",
    )
    parser.add_argument(
        "--preset",
        choices=["champions", "legacy-p1ss", "legacy-p1star", "legacy-p2", "all-champions"],
        default=None,
        help=(
            "Built-in preset (`champions`: latest RT 8/8 suite BT#2255 conservative P1*, "
            "BT#2332 balanced/Sharpe champion P2.0, BT#2331 CAGR champion P2.0; "
            "`legacy-p1ss`: BT#2255/2282/2287; `legacy-p1star`: BT#2255/2242/2244; "
            "`legacy-p2`: BT#2221/2167/2193; `all-champions`: deduplicated union of all 10 unique tiers)."
        ),
    )
    parser.add_argument("--check-pr254", action="store_true", help="Run PR #254 Delta-NAV closure.")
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

    # Outputs
    parser.add_argument("--out-json", type=Path, default=None)
    parser.add_argument("--out-md", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.mode in ("preflight", "run"):
        if args.alpha is None:
            parser.error(f"--mode {args.mode} requires --alpha <factor_id>")
        pre_kwargs = {
            "study": args.study,
            "build_id": args.build_id,
            "alpha_id": args.alpha,
            "alpha_b_id": args.alpha_b,
            "alpha_c_id": args.alpha_c,
            "wb_pct": args.wb,
            "wc_pct": args.wc,
            "hedge_ratio_pct": args.hedge_ratio,
            "capital_m": args.capital_m,
            "top_k": args.top_k,
            "hold_buffer_k": args.hold_buffer_k,
            "vol_ortho_lambda_pct": args.vol_ortho,
            "name_prefix": args.name_prefix,
            "include_redteam_suite": args.redteam_suite,
            "allow_track2_reference": args.allow_track2_reference,
            "no_legacy_exempt": args.no_legacy_exempt,
            "stock_share": args.stock_share,
            "fut_min_share_bps": args.fut_min_share_bps,
            "roll_policy": args.roll_policy,
            "third_leg_profile": args.third_leg_profile,
            "third_leg_rho": args.third_leg_rho,
            "third_leg_ir": args.third_leg_ir,
        }
        if args.mode == "preflight":
            res = run_preflight(**pre_kwargs)
            md = render_preflight_markdown(res)
            if args.out_json is not None:
                args.out_json.parent.mkdir(parents=True, exist_ok=True)
                args.out_json.write_text(
                    json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8"
                )
            if args.out_md is not None:
                args.out_md.parent.mkdir(parents=True, exist_ok=True)
                args.out_md.write_text(md, encoding="utf-8")
            print(md)
            return 0 if res["passed"] else 2

        res = run_end_to_end(
            preflight_kwargs=pre_kwargs,
            export_base=args.export_base,
            idx_csv=args.idx_csv,
            liq_csv=args.liq_csv,
            check_pr254=args.check_pr254,
        )
        md = render_audit_markdown(res["audit"])
        if args.out_json is not None:
            args.out_json.parent.mkdir(parents=True, exist_ok=True)
            args.out_json.write_text(
                json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        if args.out_md is not None:
            args.out_md.parent.mkdir(parents=True, exist_ok=True)
            args.out_md.write_text(md, encoding="utf-8")
        print(md)
        return 0

    # Audit mode
    tiers: list[dict[str, Any]] = []
    if args.preset == "champions":
        tiers = CANONICAL_CHAMPION_TIERS
    elif args.preset == "legacy-p1ss":
        tiers = LEGACY_P1SS_CHAMPION_TIERS
    elif args.preset == "legacy-p1star":
        tiers = LEGACY_P1STAR_CHAMPION_TIERS
    elif args.preset == "legacy-p2":
        tiers = LEGACY_P2_CHAMPION_TIERS
    elif args.preset == "all-champions":
        seen_base: set[int] = set()
        tiers = []
        for t in (
            CANONICAL_CHAMPION_TIERS
            + LEGACY_P1SS_CHAMPION_TIERS
            + LEGACY_P1STAR_CHAMPION_TIERS
            + LEGACY_P2_CHAMPION_TIERS
        ):
            bt = int(t["base_bt"])
            if bt not in seen_base:
                tiers.append(t)
                seen_base.add(bt)
    elif args.tier_spec is not None:
        raw_spec = json.loads(args.tier_spec.read_text(encoding="utf-8"))
        tiers = raw_spec if isinstance(raw_spec, list) else raw_spec.get("tiers", [])
    elif args.bt_ids:
        tiers = [
            {
                "tier_id": f"bt_{rid}",
                "label": f"BT#{rid}",
                "track": "track1",
                "base_bt": rid,
                "grid": {},
                "pr254_bt_ids": [rid],
            }
            for rid in args.bt_ids
        ]
    else:
        parser.error("--mode audit requires one of --preset champions, --tier-spec, or --bt-ids")

    res = run_audit(
        study=args.study,
        tiers=tiers,
        export_base=args.export_base,
        idx_csv=args.idx_csv,
        liq_csv=args.liq_csv,
        check_pr254=args.check_pr254,
    )
    md = render_audit_markdown(res)
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
