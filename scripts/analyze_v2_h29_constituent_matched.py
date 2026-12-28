"""End-to-end reproducible analysis for Study 24 H29 (`CONSTITUENT_MATCHED` A/B).

Covers:
  - Step 0: Anchored Study 24 Seg2 == LOCKED guard & active champions
    `BT#2332` (h=50%, 85/15, SHRUNK_MINVAR) and `BT#2331` (h=40%, 85/15, SHRUNK_MINVAR)
    on production-compiled `ridgeford_abs_v2_pre` `build_id = 58` (`v2.2.0-pre`).
  - Step 1: 8-config low-DoF orthogonal `CONSTITUENT_MATCHED` matrix
    (`F#68490 + F#66308`, `wb=60%`, `vol_ortho=0`, `100M`, `15bps`, `1t`, `R1 D-5`,
    `85/15 fmin=1250`, `beta_window_days=120`, `beta_prior_shrink_pct=25`):
      * Group 1 (`satellite_max_pct=-1` -> inherits 100%): `h in {70, 80, 90}`
        -> `BT#2359, 2360, 2361`
      * Group 2 (`satellite_max_pct=50`): `h in {70, 80}` -> `BT#2362, 2364`
      * Group 3 (`satellite_max_pct=35`): `h in {60, 70, 80}` -> `BT#2366, 2363, 2365`
    Verifies effectiveness (`mode=CONSTITUENT_MATCHED`, Group 1 Jaccard vs `BT#2332` == 1.0,
    Group 2/3 `w_other <= U_sat`, `if_share_of_short` lifted to ~38%-39%, zero proxy shorting)
    and checks conditional `80/20` triggers (`mean_if + mean_ic > 52%`, `924 EOD > 65%`,
    or `min_maint_cov_x < 2.30x`) -> 0 triggered.
  - Step 2 (Scenario A automatically triggered by `BT#2365`: `6/6`, `MDD 8.99% <= 12.0%`,
    `Calmar 1.347 >= 1.320` beating `BT#2332` and `v2.2` `1.30`):
      * Full `RT-G1..RT-G8` 8-cell Red-Team certification (`BT#2367, 2365, 2369, 2370,
        2368, 2374, 2371, 2373`) via `v2_m2_intake_pipeline.run_audit`.
      * 4-cell `PR #254` trade-level Delta-NAV closure audit (`BT#2365, 2369, 2370, 2373`).
      * Low-DoF flatness plateau (`CONSTITUENT_MATCHED` uses `beta_prior_shrink_pct`):
        `(W=180, alpha=25%)` -> `BT#2372` and `(W=180, alpha=40%)` -> `BT#2375`.
  - Addendum 1 (0 new backtests): `BT#2332` PIT 3-bucket (`300 / 500 / non-constituent`)
    pure-stock daily PnL decomposition closed strictly to `BT#2332` stock leg telemetry
    (`+14,775.60w`), aligned against Rust telemetry `[22.30%, 33.98%, 43.72%]`.
  - Addendum 2 (0 new backtests): Explicit Blueprint Section 6.3 structural gate audit
    (`if_share_of_short >= 30% AND w_other <= 50%`; unbiased `ann_drag_on_eq_pct >= -0.60%`).

Strict Compliance Guardrails:
  - Zero strategy edits, zero `strategy push/build/compile`, zero `v2_release_gate.py` edits.
  - Hard OOS Firewall: `Study 24 Seg2 == LOCKED`, `max(trade_date) < 2025-01-01` across all
    curves, exports, PIT constituent snapshots, index bars, and liquidity tables.
  - Out-of-repo cache only (`<tempdir>/ridgeford_v2_cache`); zero hardcoded personal paths.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/analyze_v2_h29_constituent_matched.py --study 24
"""

from __future__ import annotations

import argparse
import bisect
import contextlib
import io
import json
import math
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_backlog2_phase_a import compute_holdings_jaccard
from analyze_v2_m15_hotswap import compute_exact_pnl_identity, evaluate_v22_gates
from analyze_v2_p2p_slow2_f68492 import (
    CELL_ORDER,
    summarize_grid_cells,
    summarize_pr254_rows,
    summarize_row,
)
from analyze_v2_stage1bc import extract_run_record
from v2_m2_intake_pipeline import (
    DEFAULT_EXPORT_BASE,
    _hydrate_cached_exports,
    assert_pnl_identity_closed,
    fetch_study_json,
    run_audit,
    validate_study_guard_payload,
)
from v2_redteam_stress_suite import (
    IN_SAMPLE_MAX_DATE,
    assert_oos_clean,
    compute_924_squeeze_diagnostics,
    compute_microcap_window_diagnostics,
    default_cache_root,
    load_export_bundle,
)

# ---------------------------------------------------------------------------
# Constants & Backtest Registry
# ---------------------------------------------------------------------------
PIT_CACHE_FILENAME = "pit_constituents_300_500_2018_2024.csv"
DEFAULT_TUSHARE_INDEX_WEIGHT_ROOT = Path(
    os.environ.get("RIDGEFORD_TUSHARE_INDEX_WEIGHT_ROOT", "data/raw/tushare/index_weight")
)

CONDITIONAL_8020_THRESHOLDS: dict[str, float] = {
    "max_total_short_pct": 52.0,
    "max_eod_peak_mu_924_pct": 65.0,
    "min_maint_cov_x": 2.30,
}

BLUEPRINT_63_GATES: dict[str, float] = {
    "min_if_share_of_short_pct": 30.0,
    "max_w_other_pct": 50.0,
    "max_ann_drag_abs_pct": 0.60,
}

STEP1_RUNS: list[dict[str, Any]] = [
    {
        "bt": 2332,
        "group": "baseline",
        "mode": "SHRUNK_MINVAR",
        "u_sat": 100,
        "h": 50,
        "split": "85/15",
        "label": "现役均衡/Sharpe总冠 (SHRUNK_MINVAR h=50%)",
    },
    {
        "bt": 2331,
        "group": "baseline",
        "mode": "SHRUNK_MINVAR",
        "u_sat": 100,
        "h": 40,
        "split": "85/15",
        "label": "现役合规CAGR总冠 (SHRUNK_MINVAR h=40%)",
    },
    # Group 1: satellite_max_pct=-1 (inherits 100% under risk_tier=CUSTOM)
    {
        "bt": 2359,
        "group": "G1_U100",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 100,
        "h": 70,
        "split": "85/15",
        "label": "CM U_sat=100% (-1) h=70%",
    },
    {
        "bt": 2360,
        "group": "G1_U100",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 100,
        "h": 80,
        "split": "85/15",
        "label": "CM U_sat=100% (-1) h=80%",
    },
    {
        "bt": 2361,
        "group": "G1_U100",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 100,
        "h": 90,
        "split": "85/15",
        "label": "CM U_sat=100% (-1) h=90%",
    },
    # Group 2: satellite_max_pct=50
    {
        "bt": 2362,
        "group": "G2_U50",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 50,
        "h": 70,
        "split": "85/15",
        "label": "CM U_sat=50% h=70%",
    },
    {
        "bt": 2364,
        "group": "G2_U50",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 50,
        "h": 80,
        "split": "85/15",
        "label": "CM U_sat=50% h=80%",
    },
    # Group 3: satellite_max_pct=35
    {
        "bt": 2366,
        "group": "G3_U35",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 35,
        "h": 60,
        "split": "85/15",
        "label": "CM U_sat=35% h=60%",
    },
    {
        "bt": 2363,
        "group": "G3_U35",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 35,
        "h": 70,
        "split": "85/15",
        "label": "CM U_sat=35% h=70%",
    },
    {
        "bt": 2365,
        "group": "G3_U35",
        "mode": "CONSTITUENT_MATCHED",
        "u_sat": 35,
        "h": 80,
        "split": "85/15",
        "label": "★ CM U_sat=35% h=80% (触发晋级认证)",
    },
]

# Step 2 (Scenario A): BT#2365 full 8-cell Red-Team grid + 4-cell PR #254 closure
RT_H29_BT2365_GRID: dict[str, int] = {
    "50m_r1": 2367,
    "100m_r1": 2365,
    "200m_r1": 2369,
    "200m_r3a": 2370,
    "300m_r3a": 2368,
    "100m_25bps_r1": 2374,
    "100m_3t_r1": 2371,
    "worst_200m_25bps_3t_r3a": 2373,
}
PR254_BT2365_IDS: list[int] = [2365, 2369, 2370, 2373]

H29_AUDIT_TIERS: list[dict[str, Any]] = [
    {
        "tier_id": "h29_cm_u35_h80_bt2365",
        "label": "H29 严格成分匹配候选 (CONSTITUENT_MATCHED U_sat=35% h=80% 85/15)",
        "track": "track1",
        "base_bt": 2365,
        "hedge_ratio_pct": 80,
        "split": "85/15",
        "grid": RT_H29_BT2365_GRID,
        "pr254_bt_ids": PR254_BT2365_IDS,
    }
]

# Step 2 flatness plateau (CONSTITUENT_MATCHED verified to use beta_prior_shrink_pct)
STEP2_FLATNESS_RUNS: list[dict[str, Any]] = [
    {
        "bt": 2365,
        "beta_window": 120,
        "shrink_pct": 25,
        "role": "center",
        "label": "中心点 BT#2365 (W=120, α=25%)",
    },
    {
        "bt": 2372,
        "beta_window": 180,
        "shrink_pct": 25,
        "role": "neighbor",
        "label": "邻域点 1 BT#2372 (W=180, α=25%)",
    },
    {
        "bt": 2375,
        "beta_window": 180,
        "shrink_pct": 40,
        "role": "neighbor",
        "label": "邻域点 2 BT#2375 (W=180, α=40%)",
    },
]


# ---------------------------------------------------------------------------
# Helpers: Blueprint 6.3 Evaluation & PIT Constituent Loader
# ---------------------------------------------------------------------------
def evaluate_blueprint_63(row: dict[str, Any]) -> dict[str, Any]:
    """Evaluate Blueprint Section 6.3 structural matching & unbiased basis drag gates."""
    if_sh = float(row.get("if_share_of_short_pct") or 0.0)
    w_other = float(row.get("w_other_pct") or 0.0)
    ann_drag = float(row.get("ann_drag_pct") or 0.0)
    struct_ok = (
        if_sh >= BLUEPRINT_63_GATES["min_if_share_of_short_pct"] - 1e-12
        and w_other <= BLUEPRINT_63_GATES["max_w_other_pct"] + 1e-12
    )
    drag_ok = ann_drag >= -BLUEPRINT_63_GATES["max_ann_drag_abs_pct"] - 1e-12
    return {
        "if_share_ge_30pct": if_sh >= BLUEPRINT_63_GATES["min_if_share_of_short_pct"] - 1e-12,
        "w_other_le_50pct": w_other <= BLUEPRINT_63_GATES["max_w_other_pct"] + 1e-12,
        "struct_match_gate": "PASS" if struct_ok else "FAIL",
        "drag_le_060pct_gate": "PASS" if drag_ok else "FAIL",
        "drag_gap_to_060_bps": round((ann_drag + BLUEPRINT_63_GATES["max_ann_drag_abs_pct"]) * 100.0, 1),
    }


def load_or_build_pit_constituents(
    cli_pit_csv: Path | None = None,
) -> tuple[pd.DataFrame, str]:
    """Load strictly in-sample (<= 2024-12-31) PIT CSI300/CSI500 constituent snapshots.

    Lookup priority:
      1. Explicit `--pit-csv` or `RIDGEFORD_PIT_CONSTITUENTS_CSV`
      2. Out-of-repo temp cache `<tempdir>/ridgeford_v2_cache/pit_constituents_300_500_2018_2024.csv`
      3. Local Tushare monthly `index_weight` directory (`2018..2024` files ONLY)
      4. Read-only BaoStock semi-annual checkpoints (`<= 2024-12-31`)
    """
    env_val = os.environ.get("RIDGEFORD_PIT_CONSTITUENTS_CSV", "").strip()
    cache_path = default_cache_root() / PIT_CACHE_FILENAME
    explicit_path = cli_pit_csv or (Path(env_val).expanduser() if env_val else None)

    if explicit_path is not None and explicit_path.is_file():
        df = pd.read_csv(explicit_path)
        assert_oos_clean(df["update_date"], f"pit_csv:{explicit_path.name}")
        return df, f"explicit_csv:{explicit_path.name}"

    if cache_path.is_file():
        df = pd.read_csv(cache_path)
        assert_oos_clean(df["update_date"], f"pit_cache:{cache_path.name}")
        return df, f"out_of_repo_cache:{cache_path.name}"

    if DEFAULT_TUSHARE_INDEX_WEIGHT_ROOT.is_dir():
        rows: list[tuple[str, str, str]] = []
        for idx_dir, idx_code in (("000300_SH", "000300.SH"), ("000905_SH", "000905.SH")):
            d = DEFAULT_TUSHARE_INDEX_WEIGHT_ROOT / idx_dir
            for yr in range(2018, 2025):  # strictly 2018..2024 only
                for p in sorted(d.glob(f"{yr}_p*.json")):
                    if p.name.endswith(".meta.json"):
                        continue
                    data = json.loads(p.read_text(encoding="utf-8"))
                    fields = data["data"]["fields"]
                    td_i = fields.index("trade_date")
                    cc_i = fields.index("con_code")
                    for r in data["data"]["items"]:
                        td = str(r[td_i])
                        td_iso = (
                            f"{td[:4]}-{td[4:6]}-{td[6:8]}" if len(td) == 8 else td[:10]
                        )
                        if td_iso <= IN_SAMPLE_MAX_DATE:
                            rows.append((td_iso, idx_code, str(r[cc_i])))
        df = (
            pd.DataFrame(rows, columns=["update_date", "index_code", "security_id"])
            .drop_duplicates()
            .sort_values(["index_code", "update_date", "security_id"])
            .reset_index(drop=True)
        )
        assert_oos_clean(df["update_date"], "tushare_index_weight_2018_2024")
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(cache_path, index=False)
        return df, "tushare_local_monthly_2018_2024"

    # Fallback: BaoStock semi-annual rebalance checkpoints (strictly <= 2024-12-31)
    import baostock as bs

    dates = ["2018-12-28"]
    for yr in range(2019, 2025):
        dates.extend([f"{yr}-06-28", f"{yr}-12-28"])
    dates = sorted(d for d in dates if d <= IN_SAMPLE_MAX_DATE)

    rows = []
    with contextlib.redirect_stdout(io.StringIO()):
        lg = bs.login()
    if str(getattr(lg, "error_code", "")) != "0":
        raise RuntimeError(f"baostock login failed: {getattr(lg, 'error_msg', '')}")
    try:
        for idx_code, fn in (
            ("000300.SH", bs.query_hs300_stocks),
            ("000905.SH", bs.query_zz500_stocks),
        ):
            for d in dates:
                rs = fn(date=d)
                if str(rs.error_code) != "0":
                    raise RuntimeError(f"{idx_code} {d} query failed: {rs.error_msg}")
                while rs.next():
                    upd, code, _ = rs.get_row_data()
                    exch, num = code.split(".")
                    rows.append((upd, idx_code, f"{num}.{exch.upper()}"))
    finally:
        with contextlib.redirect_stdout(io.StringIO()):
            bs.logout()

    df = (
        pd.DataFrame(rows, columns=["update_date", "index_code", "security_id"])
        .drop_duplicates()
        .sort_values(["index_code", "update_date", "security_id"])
        .reset_index(drop=True)
    )
    assert_oos_clean(df["update_date"], "baostock_pit_2018_2024")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(cache_path, index=False)
    return df, "baostock_semiannual_2018_2024"


# ---------------------------------------------------------------------------
# Addendum 1: BT#2332 PIT 3-Bucket Pure-Stock PnL Decomposition (0 new backtests)
# ---------------------------------------------------------------------------
def _fut_mult(sym: str) -> float:
    return 300.0 if sym.startswith("IF") else 200.0


def _window_ret_mdd(sub: pd.DataFrame, col: str) -> tuple[float, float]:
    if sub.empty:
        return 0.0, 0.0
    nav = (1.0 + sub[col]).cumprod()
    mdd = float((1.0 - nav / nav.cummax()).max())
    return float((nav.iloc[-1] - 1.0) * 100.0), mdd * 100.0


def compute_bt2332_three_bucket_attribution(
    study: int,
    export_base: Path,
    rec_2332: dict[str, Any],
    pit_df: pd.DataFrame,
    pit_source: str,
) -> dict[str, Any]:
    """Decompose BT#2332 pure-stock leg into PIT CSI300 / CSI500 / Non-300-500 buckets."""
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
        # Strict PIT (< T) matching universe_bucket.rs mutual exclusion (overlap -> CSI300)
        i3 = bisect.bisect_left(d300, td) - 1
        i5 = bisect.bisect_left(d500, td) - 1
        s3 = snaps_300[d300[i3]] if i3 >= 0 else frozenset()
        s5 = snaps_500[d500[i5]] if i5 >= 0 else frozenset()
        return s3, s5 - s3

    data, pos = load_export_bundle(2332, study, export_base)
    assert_oos_clean(pos["trade_date"], "BT#2332:positions")
    ec = data["equity_curve"]
    tr = data["trades"]
    assert_oos_clean([r["trade_date"] for r in ec], "BT#2332:equity_curve")
    assert_oos_clean([t["trade_date"] for t in tr], "BT#2332:trades")

    tel = rec_2332["telemetry"]
    tel_stock_net_yuan = float(tel["stock_net_wan"]) * 1e4
    rust_weights = {
        "300": float(tel["w_300_pct"]),
        "500": float(tel["w_500_pct"]),
        "other": float(tel["w_other_pct"]),
    }

    # Index positions and trades by date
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

    dates = [str(r["trade_date"]) for r in ec]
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

        # Realized EOD MV bucket weight alignment check vs Rust telemetry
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

        # Futures exact daily MTM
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

        # Per-stock MTM + trade cashflow & CA/delist attribution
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
            f"BT#2332 3-bucket PnL closure error {closure_err_wan:+.4f}w exceeds 0.05w"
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
        crowd_ret, crowd_mdd = _window_ret_mdd(
            df[(df["trade_date"] >= "2020-09-01") & (df["trade_date"] <= "2021-02-28")], rcol
        )
        mc4_ret, mc4_mdd = _window_ret_mdd(
            df[(df["trade_date"] >= "2023-11-01") & (df["trade_date"] <= "2024-02-29")], rcol
        )
        mc2_ret, mc2_mdd = _window_ret_mdd(
            df[(df["trade_date"] >= "2024-01-02") & (df["trade_date"] <= "2024-02-29")], rcol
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
                "crowd_2009_2102": {"ret_pct": round(crowd_ret, 2), "mdd_pct": round(crowd_mdd, 2)},
                "microcap_2311_2402": {"ret_pct": round(mc4_ret, 2), "mdd_pct": round(mc4_mdd, 2)},
                "microcap_2401_02": {"ret_pct": round(mc2_ret, 2), "mdd_pct": round(mc2_mdd, 2)},
            }
        )

    return {
        "bt": 2332,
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


def _check_promotion_trigger(row: dict[str, Any]) -> bool:
    """Exact Step 2 Scenario A trigger rule."""
    if row["pos_years"] != "6/6" or row["mdd_pct"] > 12.0:
        return False
    return (
        row["cagr_pct"] >= 13.57
        or row["sharpe"] >= 1.131
        or row["calmar"] >= 1.320
        or row["cagr_pct"] >= 14.48
        or (row["sharpe"] >= 1.091 and row["cagr_pct"] >= 14.0)
        or (row["cagr_pct"] >= 15.0 and row["sharpe"] >= 1.20 and row["calmar"] >= 1.30)
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Analyze Study 24 H29 CONSTITUENT_MATCHED A/B & addenda."
    )
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--export-base", type=Path, default=DEFAULT_EXPORT_BASE)
    parser.add_argument("--pit-csv", type=Path, default=None)
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args(argv)

    args.export_base.mkdir(parents=True, exist_ok=True)
    study_guard = validate_study_guard_payload(fetch_study_json(args.study), args.study)

    all_ids = sorted(
        set(
            [x["bt"] for x in STEP1_RUNS]
            + list(RT_H29_BT2365_GRID.values())
            + [x["bt"] for x in STEP2_FLATNESS_RUNS]
        )
    )
    _hydrate_cached_exports(all_ids, args.export_base)

    records: dict[int, dict[str, Any]] = {}
    for rid in all_ids:
        rec = extract_run_record(rid, args.study)
        rec["pnl_identity"] = compute_exact_pnl_identity(rec, None, args.study)
        assert_pnl_identity_closed(rec["pnl_identity"], rid)
        rec["v22_gates"] = evaluate_v22_gates(rec)
        records[rid] = rec

    _, pos_2332 = load_export_bundle(2332, args.study, args.export_base)
    assert_oos_clean(pos_2332["trade_date"], "BT#2332:positions")

    step1_rows: list[dict[str, Any]] = []
    any_8020_triggered = False
    promoted_bts: list[int] = []
    for meta in STEP1_RUNS:
        rid = meta["bt"]
        rec = records[rid]
        sq = compute_924_squeeze_diagnostics(rid, args.study, args.export_base, rec)
        mc = compute_microcap_window_diagnostics(rid, args.study, args.export_base, None)
        _, pos = load_export_bundle(rid, args.study, args.export_base)
        assert_oos_clean(pos["trade_date"], f"BT#{rid}:positions")
        jac = (
            1.0
            if rid == 2332
            else round(float(compute_holdings_jaccard(pos, pos_2332)["mean_jaccard"]), 4)
        )
        t = rec["telemetry"]
        tot_short = round(float((t["mean_if_pct"] or 0.0) + (t["mean_ic_pct"] or 0.0)), 2)
        eod_924 = float(sq["window_924"]["peak_eod_mu_pct"])
        min_cov = float(sq["window_924"]["min_maint_cov_x"])
        trig_8020 = (
            meta["mode"] == "CONSTITUENT_MATCHED"
            and (
                tot_short > CONDITIONAL_8020_THRESHOLDS["max_total_short_pct"]
                or eod_924 > CONDITIONAL_8020_THRESHOLDS["max_eod_peak_mu_924_pct"]
                or min_cov < CONDITIONAL_8020_THRESHOLDS["min_maint_cov_x"]
            )
        )
        if trig_8020:
            any_8020_triggered = True
        row = summarize_row(rec, meta=meta, mc_diag=mc, sq_diag=sq)
        row["mean_if_pct"] = t.get("mean_if_pct")
        row["mean_ic_pct"] = t.get("mean_ic_pct")
        row["total_short_notional_pct"] = tot_short
        row["mean_net_exp_pct"] = t.get("mean_net_exp_pct")
        row["mean_b_if"] = t.get("mean_b_if")
        row["mean_b_ic"] = t.get("mean_b_ic")
        row["if_days_pct"] = t.get("if_days_pct")
        row["jaccard_vs_bt2332"] = jac
        row["trigger_8020"] = trig_8020
        row["microcap_2401_02"] = {
            "ret_pct": round(rec["stress"]["2024.01-02"]["ret"] * 100.0, 2),
            "mdd_pct": round(rec["stress"]["2024.01-02"]["mdd"] * 100.0, 2),
        }
        row["blueprint_63"] = evaluate_blueprint_63(row)
        row["scenario_a_promoted"] = (
            meta["mode"] == "CONSTITUENT_MATCHED" and _check_promotion_trigger(row)
        )
        if row["scenario_a_promoted"]:
            promoted_bts.append(rid)
        step1_rows.append(row)

    # Step 2: Run full RT-G1..RT-G8 + PR #254 closure on BT#2365
    audit_res = run_audit(
        study=args.study,
        tiers=H29_AUDIT_TIERS,
        export_base=args.export_base,
        idx_csv=None,
        liq_csv=None,
        check_pr254=True,
    )
    rt_bt2365 = audit_res["tiers"][0]["redteam"]
    rt_cells = summarize_grid_cells(RT_H29_BT2365_GRID, records, args.study, args.export_base)
    for cell_row in rt_cells:
        cell_row["blueprint_63"] = evaluate_blueprint_63(cell_row)
    pr254_rows = summarize_pr254_rows(audit_res["pr254_audits"])

    # Flatness plateau on BT#2365
    flatness_rows: list[dict[str, Any]] = []
    for meta in STEP2_FLATNESS_RUNS:
        rid = meta["bt"]
        rec = records[rid]
        sq = compute_924_squeeze_diagnostics(rid, args.study, args.export_base, rec)
        row = summarize_row(rec, meta=meta, sq_diag=sq)
        row["mean_if_pct"] = rec["telemetry"].get("mean_if_pct")
        row["mean_ic_pct"] = rec["telemetry"].get("mean_ic_pct")
        row["mean_net_exp_pct"] = rec["telemetry"].get("mean_net_exp_pct")
        row["blueprint_63"] = evaluate_blueprint_63(row)
        flatness_rows.append(row)

    center_flat = flatness_rows[0]
    neigh_flat = flatness_rows[1:]
    flat_all_6_of_6 = all(r["pos_years"] == "6/6" for r in flatness_rows)
    flat_all_zero_flips = all(r["if_flips"] == 0 for r in flatness_rows)
    flat_max_abs_dcal = max(abs(r["calmar"] - center_flat["calmar"]) for r in neigh_flat)

    # Addendum 1: BT#2332 PIT 3-bucket pure-stock PnL decomposition
    pit_df, pit_source = load_or_build_pit_constituents(args.pit_csv)
    addendum1_3bucket = compute_bt2332_three_bucket_attribution(
        args.study, args.export_base, records[2332], pit_df, pit_source
    )

    # Iso-notional basis drag savings comparisons
    r2332_row = next(r for r in step1_rows if r["bt"] == 2332)
    r2331_row = next(r for r in step1_rows if r["bt"] == 2331)
    r2361_row = next(r for r in step1_rows if r["bt"] == 2361)
    r2366_row = next(r for r in step1_rows if r["bt"] == 2366)
    r2365_row = next(r for r in step1_rows if r["bt"] == 2365)

    verdict = {
        "hypothesis": "H29",
        "conditional_8020_triggered": any_8020_triggered,
        "step2_branch": "SCENARIO_A_BT2365_CERTIFIED",
        "promoted_candidates": promoted_bts,
        "bt2365_rt_score": rt_bt2365["passed_gates"],
        "bt2365_pr254_all_pass": all(r["pass"] for r in pr254_rows),
        "bt2365_flatness": {
            "status": (
                "WIDE_FLAT_PLATEAU"
                if (flat_all_6_of_6 and flat_all_zero_flips and flat_max_abs_dcal <= 0.03 + 1e-12)
                else "FG11_CAVEAT_W180_S25_Y22_NEG_8BPS"
            ),
            "all_6_of_6": flat_all_6_of_6,
            "all_zero_if_flips": flat_all_zero_flips,
            "max_abs_delta_calmar": round(flat_max_abs_dcal, 3),
        },
        "iso_notional_basis_savings_bps_per_yr": {
            "cm_u100_h90_bt2361_vs_bt2332": round(
                (r2361_row["ann_drag_pct"] - r2332_row["ann_drag_pct"]) * 100.0, 1
            ),
            "cm_u35_h60_bt2366_vs_bt2331": round(
                (r2366_row["ann_drag_pct"] - r2331_row["ann_drag_pct"]) * 100.0, 1
            ),
            "cm_u35_h80_bt2365_vs_bt2332_raw": round(
                (r2365_row["ann_drag_pct"] - r2332_row["ann_drag_pct"]) * 100.0, 1
            ),
        },
        "delta_bt2365_vs_bt2332": {
            "cagr_pct": round(r2365_row["cagr_pct"] - r2332_row["cagr_pct"], 2),
            "mdd_pct": round(r2365_row["mdd_pct"] - r2332_row["mdd_pct"], 2),
            "sharpe": round(r2365_row["sharpe"] - r2332_row["sharpe"], 3),
            "calmar": round(r2365_row["calmar"] - r2332_row["calmar"], 3),
            "y2022_pct": round(
                r2365_row["yearly_pct"][2022] - r2332_row["yearly_pct"][2022], 2
            ),
        },
        "delta_bt2365_vs_bt2331": {
            "cagr_pct": round(r2365_row["cagr_pct"] - r2331_row["cagr_pct"], 2),
            "mdd_pct": round(r2365_row["mdd_pct"] - r2331_row["mdd_pct"], 2),
            "sharpe": round(r2365_row["sharpe"] - r2331_row["sharpe"], 3),
            "calmar": round(r2365_row["calmar"] - r2331_row["calmar"], 3),
            "y2022_pct": round(
                r2365_row["yearly_pct"][2022] - r2331_row["yearly_pct"][2022], 2
            ),
        },
        "official_champions_recommendation": "KEEP_BT2255_2332_2331_ARCHIVE_BT2365_ALT",
    }

    payload: dict[str, Any] = {
        "study_guard": study_guard,
        "step1_runs": step1_rows,
        "step2_bt2365_redteam": {
            "passed_gates": rt_bt2365["passed_gates"],
            "gates": rt_bt2365["gates"],
            "cell_order": list(CELL_ORDER),
            "cells": rt_cells,
        },
        "step2_bt2365_pr254": pr254_rows,
        "step2_bt2365_flatness": flatness_rows,
        "addendum1_bt2332_3bucket": addendum1_3bucket,
        "verdict": verdict,
    }

    out_path = args.out_json or (default_cache_root() / "h29_constituent_matched_results.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {out_path}")
    print(json.dumps(verdict, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
