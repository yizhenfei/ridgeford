"""100% offline deterministic mock end-to-end test suite for `scripts/audit_v2_m2_wave4.py`.

Zero `qworker` calls, zero `qsuite` invocations, zero network access.
Validates:
1. Full 8-route Wave 4 synthetic fixture end-to-end execution via `--dry-run-fixture`
   (including 100% exact accepted-count attribution closure & Wave 5+ in-flight isolation).
2. Wave 4 specialized hypothesis automated scorers:
   - Golden turnover window `2sTO in [0.05, 0.12]` hit rate, `P(rank_ic_1d >= 0.015 | IR >= 0.80)`,
     and single-wave `Accepted` yield rate (F-1 / W4-C).
   - 3D live-trading paradigm (`corr_vol in [-0.15, +0.10] & corr_size >= +0.25 & corr_liq >= +0.05`).
   - Vol-control operator compliance: dimensionally exact `sub(core, mul(w, mul(beta, vol)))`,
     wrong-dimension `sub(core, 0.25*beta)` capture, double-stage chained `ts_regbeta_if` capture,
     cross-sectional industry OLS hard vol-stripping capture, `F#63398` VoV cancellation,
     and T1/T2 native primitive adoption.
   - W4-02 F9 tombstone soft-penalty compliance: compliant smooth `raw_close` passes;
     hard binary low-price truncation (`where(lt(raw_close, 2.0), ...)` etc.) is caught.
3. PR #256 5th (6-stage) watermark zero-leakage closed-loop verification:
   `20,547 -> 20,554 -> 21,117 -> 21,981 -> 22,715 -> Wave 4 cutoff`, `rehit == 0`,
   `10/10` Arena 1 sentinels intact, Arena 1/2/3 zero drift, constant `manual == 116`,
   negative tampering interception, and mandatory recursive zero-`"eval"`-key disk-write guard.
"""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "docs" / "experiments" / "data"
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_wave4_module() -> ModuleType:
    path = SCRIPTS_DIR / "audit_v2_m2_wave4.py"
    spec = importlib.util.spec_from_file_location("audit_v2_m2_wave4_harness", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


W4 = _load_wave4_module()


# ---------------------------------------------------------------------------
# Deterministic 8-Route Wave 4 Synthetic Fixture Builder
# ---------------------------------------------------------------------------

MOCK_BUILTIN_FIELDS: list[dict[str, Any]] = [
    {"name": "close", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "open", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "vwap", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "ret", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "amount", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "turnover_rate_f", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "raw_close", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "circ_cap", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "free_cap", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "pb", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "pe_ttm", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "ps_ttm", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "dv_ttm", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "dv_ratio", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "fin_ocf_ttm", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_profit_dedt_ttm", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_roe_dt", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_total_liab", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_total_assets", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "mf_buy_elg_amount", "field_group": "flow_margin", "markets": ["cn_a"]},
    {"name": "mf_sell_elg_amount", "field_group": "flow_margin", "markets": ["cn_a"]},
    {"name": "mf_main_net_amount", "field_group": "flow_margin", "markets": ["cn_a"]},
    {"name": "margin_balance", "field_group": "flow_margin", "markets": ["cn_a"]},
    {"name": "margin_buy", "field_group": "flow_margin", "markets": ["cn_a"]},
    {"name": "margin_repay", "field_group": "flow_margin", "markets": ["cn_a"]},
    {"name": "short_balance", "field_group": "flow_margin", "markets": ["cn_a"]},
    {"name": "evt_repurchase_amount_90d", "field_group": "event", "markets": ["cn_a"]},
    {"name": "evt_pledge_ratio", "field_group": "event", "markets": ["cn_a"]},
    {"name": "evt_forecast_pchg", "field_group": "event", "markets": ["cn_a"]},
    {"name": "id_skew", "field_group": "intraday", "markets": ["cn_a"]},
    {"name": "id_down_vol_share", "field_group": "intraday", "markets": ["cn_a"]},
    {"name": "id_vol_share_first30m", "field_group": "intraday", "markets": ["cn_a"]},
    {"name": "id_smart_vwap_ratio", "field_group": "intraday", "markets": ["cn_a"]},
    {"name": "id_vol", "field_group": "intraday", "markets": ["cn_a"]},
    {"name": "bench_amount", "field_group": "benchmark", "markets": ["cn_a"]},
    {"name": "bench_close", "field_group": "benchmark", "markets": ["cn_a"]},
    {"name": "inst_hold_ratio", "field_group": "ownership", "markets": ["cn_a"]},
    {"name": "etf_share", "field_group": "etf", "markets": ["cn_a"]},
]


def _make_hist_factor(fid: int, status: str = "rejected") -> dict[str, Any]:
    return {
        "factor": {
            "id": fid,
            "name": f"hist_f_{fid}",
            "kind": "expr",
            "source": "llm",
            "source_model": "gpt-6.3-astra",
            "status": status,
            "discovery_end_date": "2024-12-31",
            "arena_ids": [4],
            "field_groups": ["ohlcv"],
            "created_at": "2026-12-27T08:00:00Z",
            "updated_at": "2026-12-27T08:00:00Z",
            "description": "historical stub",
            "expr_toml": 'output = "cs_rank(close)"',
        },
        "arena_ids": [4],
        "eval": None,
    }


def _make_hist_rejection(cid: int) -> dict[str, Any]:
    return {
        "candidate_id": cid,
        "reason": "quality_failed",
        "created_at": "2026-12-27T08:00:00Z",
        "source_model": "gpt-6.3-astra",
        "hypothesis": "historical rejection stub",
        "expr_toml": 'output = "cs_rank(close)"',
        "summary_json": json.dumps({"failures": ["weak_rank_ic"]}),
    }


def _make_wave4_eval(
    *,
    corr_vol: float,
    corr_size: float,
    corr_liq: float,
    two_sided_turnover: float,
    rank_ic_1d: float,
    ir: float,
    top5_ann_excess_5d: float = 0.06,
    margin_bps: float = 42.0,
    fitness: float = 0.55,
) -> dict[str, Any]:
    return {
        "corr_vol": corr_vol,
        "corr_size": corr_size,
        "corr_liq": corr_liq,
        "two_sided_turnover": two_sided_turnover,
        "rank_autocorr_1d": 0.91,
        "rank_ic_1d": rank_ic_1d,
        "rank_ic_5d": round(rank_ic_1d * 1.4, 4),
        "rank_ic_20d": round(rank_ic_1d * 2.1, 4),
        "top5_ann_excess_5d": top5_ann_excess_5d,
        "top10_ann_excess_5d": round(top5_ann_excess_5d * 0.75, 4),
        "margin_bps": margin_bps,
        "ir": ir,
        "fitness": fitness,
        "monotonicity": 0.85,
        "max_drawdown": -0.06,
    }


def build_wave4_mock_fixture(
    *,
    include_inflight_wave5: bool = False,
    w4_04_expr_override: str | None = None,
    w4_05_expr_override: str | None = None,
    w4_01_expr_override: str | None = None,
    w4_02_extra_expr: str | None = None,
) -> dict[str, Any]:
    """Construct a deterministic 8-route Wave 4 offline fixture grounded in real Wave 3 snapshots."""
    wave3_snap = json.loads((DATA_DIR / "v2_m2_wave3_pr256_audit_snapshot.json").read_text(encoding="utf-8"))

    # Exact historical factor IDs matching Pilot(7) + W1(563) + W2(864) + W3(734) = 2168
    hist_ids = (
        list(range(66299, 66306))  # 7 pilot (<= 66305)
        + list(range(66311, 66874))  # 563 wave1 (66306..66873)
        + list(range(66882, 67746))  # 864 wave2 (66874..67745)
        + list(range(67751, 68485))  # 734 wave3 (67746..68484)
    )
    assert len(hist_ids) == 2168
    # Match Wave 3 Arena 4 accepted=92, rejected=2076
    arena4_factors: list[dict[str, Any]] = [
        _make_hist_factor(fid, status="accepted" if idx < 92 else "rejected")
        for idx, fid in enumerate(hist_ids)
    ]

    # Exact historical rejections: Pilot(9) + W1(378) + W2(614) + W3(714) = 1715
    hist_cids = (
        list(range(4621, 4630))  # 9 pilot
        + list(range(4630, 5008))  # 378 w1
        + list(range(5008, 5622))  # 614 w2
        + list(range(5622, 6336))  # 714 w3
    )
    assert len(hist_cids) == 1715
    arena4_rejections: list[dict[str, Any]] = [_make_hist_rejection(cid) for cid in hist_cids]

    # Define 8 Wave 4 proposals (IDs 34..41) matching canonical titles
    slot_order = ["W4-01", "W4-02", "W4-03", "W4-04", "W4-05", "W4-06", "W4-07", "W4-08"]
    proposals: dict[str, dict[str, Any]] = {}
    for i, slot in enumerate(slot_order):
        pid = 34 + i
        spec = W4.WAVE4_SLOT_SPECS[slot]
        proposals[str(pid)] = {
            "id": pid,
            "job_id": 3301 + i,
            "title": spec["title"],
            "approved_model_id": 20,
            "preferred_field_groups": sorted(spec["preferred_groups"]),
            "max_candidates": 200,
            "max_rounds": 25,
            "max_two_sided_turnover": 0.18 if slot in {"W4-01", "W4-02", "W4-03", "W4-06"} else 0.20,
            "max_total_cost": "80.00",
            "job_progress": {
                "job_status": "completed",
                "stop_reason": "max_candidates_reached",
                "rounds_completed": 25,
                "generated_candidates": 200,
                "accepted_count": 0,  # filled dynamically below
                "started_at": "2026-12-27T10:00:00Z",
                "finished_at": f"2026-12-27T10:2{i}:00Z",
            },
        }

    # Clean Wave 4 expressions per route (deliberately testing all classifiers & hypotheses)
    expr_w4_01_acc = (
        w4_01_expr_override
        or 'core = "cs_ind_neutralize_industry(ts_decay_linear(cs_rank(safe_div(fin_ocf_ttm, circ_cap)), 15))"\n'
        'output = "mul(core, sqrt(cs_rank(circ_cap)))"'
    )
    expr_w4_02_acc = (
        'core = "cs_ind_neutralize_industry(ts_decay_linear(cs_rank(fin_profit_dedt_ttm), 15))"\n'
        'low_px = "sub(1.0, cs_rank(log1p(to_raw_number(raw_close))))"\n'
        'distress = "where(lt(fin_profit_dedt_ttm, 0.0), 1.0, cs_rank(safe_div(fin_total_liab, fin_total_assets)))"\n'
        'pen = "clip(mul(low_px, distress), 0.0, 0.4)"\n'
        'output = "mul(mul(core, sub(1.0, pen)), sqrt(cs_rank(circ_cap)))"'
    )
    expr_w4_03_acc = (
        'val = "cs_rank(add(cs_rank(dv_ttm), cs_rank(safe_div(1.0, pb))))"\n'
        'elg = "cs_rank(ts_decay_linear(safe_div(mf_buy_elg_amount, circ_cap), 15))"\n'
        'output = "mul(cs_ind_neutralize_industry(add(val, elg)), sqrt(cs_rank(circ_cap)))"'
    )
    expr_w4_04_acc = (
        w4_04_expr_override
        or 'core = "cs_rank(ts_decay_linear(safe_div(mf_buy_elg_amount, amount), 15))"\n'
        'vol = "ts_std(ret, 20)"\n'
        'beta = "ts_regbeta_if(core, vol, gt(amount, 0.0), 40)"\n'
        'clean = "sub(core, mul(0.45, mul(beta, vol)))"\n'
        'output = "mul(cs_ind_neutralize_industry(clean), sqrt(cs_rank(circ_cap)))"'
    )
    expr_w4_05_acc = (
        w4_05_expr_override
        or 'core = "cs_rank(ts_decay_linear(safe_div(margin_repay, add(margin_buy, 1.0)), 15))"\n'
        'short_c = "cs_rank(safe_div(short_balance, circ_cap))"\n'
        'output = "mul(cs_ind_neutralize_industry(sub(core, mul(0.3, short_c))), sqrt(cs_rank(circ_cap)))"'
    )
    expr_w4_06_acc = (
        'ev = "cs_rank(log1p(evt_repurchase_amount_90d))"\n'
        'gov = "sub(ev, cs_rank(evt_pledge_ratio))"\n'
        'output = "mul(cs_ind_neutralize_industry(ts_decay_linear(gov, 15)), sqrt(cs_rank(circ_cap)))"'
    )
    expr_w4_07_acc = (
        'edge = "log1p(add(id_down_vol_share, id_skew))"\n'
        'lvl = "cs_rank(ts_decay_linear(edge, 15))"\n'
        'disp = "cs_rank(ts_std(edge, 15))"\n'
        'q = "sub(lvl, mul(0.5, disp))"\n'
        'output = "mul(cs_ind_neutralize_industry(q), sqrt(cs_rank(circ_cap)))"'
    )
    expr_w4_08_acc = (
        'rel = "safe_div(amount, bench_amount)"\n'
        'edge = "where(gt(close, bench_close), mul(rel, id_smart_vwap_ratio), 0.0)"\n'
        'lvl = "cs_rank(ts_mean(edge, 15))"\n'
        'disp = "cs_rank(ts_std(edge, 15))"\n'
        'output = "mul(cs_ind_neutralize_industry(sub(lvl, mul(0.4, disp))), sqrt(cs_rank(circ_cap)))"'
    )

    # Wave 4 factors (16 evaluated: 8 accepted + 8 rejected_factors, covering all 8 routes)
    # Note: deliberately omit proposal_id/job_id on items so heuristic attribution is tested end-to-end!
    wave4_factor_specs: list[tuple[int, str, str, str, str, list[str], dict[str, Any]]] = [
        # --- Accepted (1 per route = 8 total) ---
        # W4-01 (p34): golden 2sTO=0.07, 3D pass, ic1=0.019, ir=1.15
        (
            34,
            "accepted",
            "w4_01_cash_defensive_mid",
            "2026-12-27T10:05:00Z",
            expr_w4_01_acc,
            ["fundamental", "cap_valuation", "ohlcv"],
            _make_wave4_eval(corr_vol=-0.08, corr_size=0.35, corr_liq=0.12, two_sided_turnover=0.07, rank_ic_1d=0.019, ir=1.15),
        ),
        # W4-02 (p35): golden 2sTO=0.08, 3D pass, ic1=0.021, ir=1.22
        (
            35,
            "accepted",
            "w4_02_f9_distress_soft_acc",
            "2026-12-27T10:06:00Z",
            expr_w4_02_acc,
            ["fundamental", "event", "cap_valuation", "ohlcv"],
            _make_wave4_eval(corr_vol=-0.06, corr_size=0.30, corr_liq=0.09, two_sided_turnover=0.08, rank_ic_1d=0.021, ir=1.22),
        ),
        # W4-03 (p36): golden 2sTO=0.06, 3D pass, ic1=0.018, ir=1.10
        (
            36,
            "accepted",
            "w4_03_div_elg_floor_mid",
            "2026-12-27T10:07:00Z",
            expr_w4_03_acc,
            ["cap_valuation", "flow_margin", "ohlcv"],
            _make_wave4_eval(corr_vol=-0.04, corr_size=0.38, corr_liq=0.15, two_sided_turnover=0.06, rank_ic_1d=0.018, ir=1.10),
        ),
        # W4-04 (p37): golden 2sTO=0.09, 3D pass, ic1=0.020, ir=1.18
        (
            37,
            "accepted",
            "w4_04_elg_partial_volclean",
            "2026-12-27T10:08:00Z",
            expr_w4_04_acc,
            ["flow_margin", "ohlcv", "cap_valuation"],
            _make_wave4_eval(corr_vol=-0.09, corr_size=0.28, corr_liq=0.10, two_sided_turnover=0.09, rank_ic_1d=0.020, ir=1.18),
        ),
        # W4-05 (p38): golden 2sTO=0.10, 3D pass, ic1=0.017, ir=0.95
        (
            38,
            "accepted",
            "w4_05_margin_contrarian_mid",
            "2026-12-27T10:09:00Z",
            expr_w4_05_acc,
            ["flow_margin", "cap_valuation", "ohlcv"],
            _make_wave4_eval(corr_vol=0.02, corr_size=0.31, corr_liq=0.08, two_sided_turnover=0.10, rank_ic_1d=0.017, ir=0.95),
        ),
        # W4-06 (p39): golden 2sTO=0.05, 3D FAIL on corr_liq=0.03 (<0.05), ic1=0.016, ir=0.90
        (
            39,
            "accepted",
            "w4_06_event_buyback_gov",
            "2026-12-27T10:10:00Z",
            expr_w4_06_acc,
            ["event", "cap_valuation", "ohlcv"],
            _make_wave4_eval(corr_vol=-0.05, corr_size=0.29, corr_liq=0.03, two_sided_turnover=0.05, rank_ic_1d=0.016, ir=0.90),
        ),
        # W4-07 (p40): golden 2sTO=0.11, 3D pass, ic1=0.022, ir=1.30
        (
            40,
            "accepted",
            "w4_07_id_vov_midfreq_liq",
            "2026-12-27T10:11:00Z",
            expr_w4_07_acc,
            ["intraday", "ohlcv", "cap_valuation"],
            _make_wave4_eval(corr_vol=-0.02, corr_size=0.33, corr_liq=0.14, two_sided_turnover=0.11, rank_ic_1d=0.022, ir=1.30),
        ),
        # W4-08 (p41): golden 2sTO=0.12, 3D pass, ic1=0.023, ir=1.40
        (
            41,
            "accepted",
            "w4_08_id_bench_asym_vov",
            "2026-12-27T10:12:00Z",
            expr_w4_08_acc,
            ["intraday", "benchmark", "ohlcv", "cap_valuation"],
            _make_wave4_eval(corr_vol=-0.11, corr_size=0.36, corr_liq=0.16, two_sided_turnover=0.12, rank_ic_1d=0.023, ir=1.40),
        ),
        # --- Rejected factors (RejF, 1 per route = 8 total, testing <0.05, [0.05,0.12], >0.12) ---
        # W4-01 RejF: slow 2sTO=0.025 (<0.05), high IR=1.05 but ic1=0.011 (<0.015) -> classic slow-window kill!
        (
            34,
            "rejected",
            "w4_01_cash_slow_rejf",
            "2026-12-27T10:13:00Z",
            'output = "mul(cs_rank(ts_mean(fin_roe_dt, 60)), sqrt(cs_rank(circ_cap)))"',
            ["fundamental", "cap_valuation"],
            _make_wave4_eval(corr_vol=-0.10, corr_size=0.40, corr_liq=0.10, two_sided_turnover=0.025, rank_ic_1d=0.011, ir=1.05),
        ),
        # W4-02 RejF: slow 2sTO=0.03 (<0.05), high IR=0.92, ic1=0.012 (<0.015), 3D pass
        (
            35,
            "rejected",
            "w4_02_f9_soft_rejf",
            "2026-12-27T10:14:00Z",
            expr_w4_02_acc,
            ["fundamental", "event", "cap_valuation", "ohlcv"],
            _make_wave4_eval(corr_vol=-0.12, corr_size=0.27, corr_liq=0.07, two_sided_turnover=0.030, rank_ic_1d=0.012, ir=0.92),
        ),
        # W4-03 RejF: golden 2sTO=0.07, high IR=0.88, ic1=0.016 (>=0.015)
        (
            36,
            "rejected",
            "w4_03_val_elg_rejf",
            "2026-12-27T10:15:00Z",
            expr_w4_03_acc,
            ["cap_valuation", "flow_margin", "ohlcv"],
            _make_wave4_eval(corr_vol=-0.18, corr_size=0.30, corr_liq=0.09, two_sided_turnover=0.070, rank_ic_1d=0.016, ir=0.88),
        ),
        # W4-04 RejF: high 2sTO=0.15 (>0.12), low IR=0.55 (<0.80), ic1=0.019 (fee drag)
        (
            37,
            "rejected",
            "w4_04_elg_fast_rejf",
            "2026-12-27T10:16:00Z",
            'output = "cs_rank(ts_decay_linear(safe_div(mf_main_net_amount, amount), 5))"',
            ["flow_margin", "ohlcv"],
            _make_wave4_eval(corr_vol=-0.05, corr_size=0.18, corr_liq=0.06, two_sided_turnover=0.150, rank_ic_1d=0.019, ir=0.55),
        ),
        # W4-05 RejF: high 2sTO=0.16 (>0.12), low IR=0.60, ic1=0.017
        (
            38,
            "rejected",
            "w4_05_margin_fast_rejf",
            "2026-12-27T10:17:00Z",
            'output = "cs_rank(safe_div(margin_balance, circ_cap))"',
            ["flow_margin", "cap_valuation"],
            _make_wave4_eval(corr_vol=0.04, corr_size=0.26, corr_liq=0.06, two_sided_turnover=0.160, rank_ic_1d=0.017, ir=0.60),
        ),
        # W4-06 RejF: golden 2sTO=0.08, IR=0.70 (<0.80), ic1=0.013
        (
            39,
            "rejected",
            "w4_06_event_pledge_rejf",
            "2026-12-27T10:18:00Z",
            'output = "cs_rank(evt_forecast_pchg)"',
            ["event"],
            _make_wave4_eval(corr_vol=-0.07, corr_size=0.22, corr_liq=0.04, two_sided_turnover=0.080, rank_ic_1d=0.013, ir=0.70),
        ),
        # W4-07 RejF: golden 2sTO=0.09, high IR=0.85, ic1=0.016, 3D pass
        (
            40,
            "rejected",
            "w4_07_id_vov_rejf",
            "2026-12-27T10:19:00Z",
            expr_w4_07_acc,
            ["intraday", "ohlcv", "cap_valuation"],
            _make_wave4_eval(corr_vol=-0.03, corr_size=0.26, corr_liq=0.08, two_sided_turnover=0.090, rank_ic_1d=0.016, ir=0.85),
        ),
        # W4-08 RejF: high 2sTO=0.14 (>0.12), IR=0.72, ic1=0.018
        (
            41,
            "rejected",
            "w4_08_id_bench_rejf",
            "2026-12-27T10:20:00Z",
            expr_w4_08_acc,
            ["intraday", "benchmark", "ohlcv", "cap_valuation"],
            _make_wave4_eval(corr_vol=-0.09, corr_size=0.31, corr_liq=0.11, two_sided_turnover=0.140, rank_ic_1d=0.018, ir=0.72),
        ),
    ]

    if w4_02_extra_expr is not None:
        wave4_factor_specs.append(
            (
                35,
                "rejected",
                "w4_02_f9_hard_trunc_violation",
                "2026-12-27T10:14:30Z",
                w4_02_extra_expr,
                ["fundamental", "event", "cap_valuation", "ohlcv"],
                _make_wave4_eval(corr_vol=-0.08, corr_size=0.26, corr_liq=0.06, two_sided_turnover=0.07, rank_ic_1d=0.014, ir=0.75),
            )
        )

    next_fid = 68485
    acc_by_pid: dict[int, int] = {pid: 0 for pid in range(34, 42)}
    for pid, status, name, created_at, expr_toml, fgroups, ev in wave4_factor_specs:
        if status == "accepted":
            acc_by_pid[pid] += 1
        arena4_factors.append(
            {
                "factor": {
                    "id": next_fid,
                    "name": name,
                    "kind": "expr",
                    "source": "llm",
                    "source_model": "gpt-6.3-astra",
                    "status": status,
                    "discovery_end_date": "2024-12-31",
                    "arena_ids": [4],
                    "field_groups": fgroups,
                    "created_at": created_at,
                    "updated_at": created_at,
                    "description": f"{name} wave4 hypothesis candidate",
                    "expr_toml": expr_toml,
                },
                "arena_ids": [4],
                "eval": ev,
            }
        )
        next_fid += 1

    wave4_max_fid = next_fid - 1
    n_wave4_factors = len(wave4_factor_specs)

    for pid in range(34, 42):
        proposals[str(pid)]["job_progress"]["accepted_count"] = acc_by_pid[pid]

    # Wave 4 arena rejections (4 synthetic rejections with candidate_id > 6335)
    wave4_rejs = [
        {
            "candidate_id": 6336,
            "reason": "quality_failed",
            "created_at": "2026-12-27T10:04:00Z",
            "source_model": "gpt-6.3-astra",
            "hypothesis": "cashflow defensive weak",
            "expr_toml": 'output = "cs_rank(fin_ocf_ttm)"',
            "summary_json": json.dumps({"failures": ["weak_rank_ic", "low_portfolio_ir"]}),
        },
        {
            "candidate_id": 6337,
            "reason": "too_correlated",
            "created_at": "2026-12-27T10:04:30Z",
            "source_model": "gpt-6.3-astra",
            "hypothesis": "intraday vov dedup",
            "expr_toml": expr_w4_07_acc,
            "summary_json": json.dumps({"failures": ["too_correlated"]}),
        },
    ]
    arena4_rejections.extend(wave4_rejs)
    wave4_max_cid = 6337

    inflight_count = 0
    if include_inflight_wave5:
        for k in range(2):
            arena4_factors.append(
                {
                    "factor": {
                        "id": next_fid,
                        "name": f"wave5_inflight_{k}",
                        "kind": "expr",
                        "source": "llm",
                        "source_model": "gpt-6.3-astra",
                        "status": "rejected",
                        "discovery_end_date": "2024-12-31",
                        "arena_ids": [4],
                        "field_groups": ["ohlcv"],
                        "created_at": "2026-12-27T11:00:00Z",
                        "updated_at": "2026-12-27T11:00:00Z",
                        "description": "inflight wave5 stub",
                        "expr_toml": 'output = "cs_rank(close)"',
                    },
                    "arena_ids": [4],
                    "eval": _make_wave4_eval(corr_vol=-0.1, corr_size=0.2, corr_liq=0.05, two_sided_turnover=0.08, rank_ic_1d=0.01, ir=0.5),
                }
            )
            next_fid += 1
            inflight_count += 1
        arena4_rejections.append(
            {
                "candidate_id": 6338,
                "reason": "quality_failed",
                "created_at": "2026-12-27T11:00:00Z",
                "source_model": "gpt-6.3-astra",
                "hypothesis": "wave5 inflight rejection",
                "expr_toml": 'output = "cs_rank(close)"',
                "summary_json": json.dumps({"failures": ["weak_rank_ic"]}),
            }
        )

    total_added_since_w3 = n_wave4_factors + inflight_count
    post_wm_expr = 22715 + total_added_since_w3
    post_nm_expr = 68197 + total_added_since_w3
    post_nm_all = 68374 + total_added_since_w3
    post_all_expr = post_nm_expr + 116
    post_all_all = post_nm_all + 116

    new_expr_meta_raw = [W4.extract_meta(it) for it in arena4_factors]
    latest_5_expr = list(reversed(new_expr_meta_raw[-5:]))

    # Arenas 1..3 copied verbatim from real Wave 3 snapshot; Arena 4 updated cleanly
    arenas_list_items = []
    for a in wave3_snap["arenas"]:
        aid = a["arena_id"]
        if aid == 4:
            a4_acc = sum(1 for it in arena4_factors if it["factor"]["status"] == "accepted")
            a4_rej = sum(1 for it in arena4_factors if it["factor"]["status"] == "rejected")
            arenas_list_items.append(
                {
                    "arena": {
                        "id": 4,
                        "name": a["name"],
                        "status": a["status"],
                        "start_date": a["start_date"],
                        "end_date": a["end_date"],
                        "fee_bps": a["fee_bps"],
                        "neutralize": a["neutralize"],
                        "benchmark": a["benchmark"],
                        "max_two_sided_turnover": a["max_two_sided_turnover"],
                        "min_rank_autocorr_1d": a["min_rank_autocorr_1d"],
                    },
                    "job_count": a["job_count"] + 8,
                    "active_task_count": 0,
                    "is_locked": True,
                    "accepted_factor_count": a4_acc,
                    "rejected_factor_count": a4_rej,
                }
            )
        else:
            arenas_list_items.append(
                {
                    "arena": {
                        "id": aid,
                        "name": a["name"],
                        "status": a["status"],
                        "start_date": a["start_date"],
                        "end_date": a["end_date"],
                        "fee_bps": a["fee_bps"],
                        "neutralize": a["neutralize"],
                        "benchmark": a["benchmark"],
                        "max_two_sided_turnover": a["max_two_sided_turnover"],
                        "min_rank_autocorr_1d": a["min_rank_autocorr_1d"],
                    },
                    "job_count": a["job_count"],
                    "active_task_count": 0,
                    "is_locked": a["is_locked"],
                    "accepted_factor_count": a["accepted_factor_count"],
                    "rejected_factor_count": a["rejected_factor_count"],
                }
            )

    sentinels_post = copy.deepcopy(wave3_snap["arena1_only_watermark_sentinels_postrun"])

    res = {
        "caps": {
            "build_id": "28244b345277-linux-x86_64",
            "server_version": "0.1.0",
            "protocol_version": 50,
            "factor_dsl": {"builtin_fields": MOCK_BUILTIN_FIELDS},
        },
        "whoami": {"role": "research", "username": "agent-research-mac"},
        "arena4_show": {"is_locked": True},
        "arenas_list": {"items": arenas_list_items},
        "wm_all": {"total": post_wm_expr},
        "wm_expr": {"total": post_wm_expr},
        "nm_all": {"total": post_nm_all},
        "nm_expr": {"total": post_nm_expr},
        "all_all": {"total": post_all_all},
        "all_expr": {"total": post_all_expr},
        "latest_all": {"items": [{"factor": latest_5_expr[0]}]},
        "a1_all": {"total": 45926},
        "a1_expr": {"total": 45926},
        "a2_all": {"total": 20545},
        "a2_expr": {"total": 20545},
        "a3_all": {"total": 186},
        "a3_expr": {"total": 186},
        "a4_expr": {"total": len(arena4_factors)},
    }

    timeline = [
        {
            "observed_at_utc": "2026-12-27T10:25:00Z",
            "target_count": 8,
            "done_count": 8,
            "proposals": [
                {
                    "id": pid,
                    "rounds_completed": 25,
                    "accepted_count": acc_by_pid[pid],
                }
                for pid in range(34, 42)
            ],
        }
    ]

    return {
        "bundle": {
            "res": res,
            "proposals": proposals,
            "arena4_factors_raw": arena4_factors,
            "arena4_rejections": arena4_rejections,
            "new_expr_meta_raw": new_expr_meta_raw,
            "latest_5_expr": latest_5_expr,
            "sentinels_post": sentinels_post,
        },
        "timeline": timeline,
        "wave4_max_factor_id": wave4_max_fid if include_inflight_wave5 else None,
        "wave4_max_candidate_id": wave4_max_cid if include_inflight_wave5 else None,
    }


# ---------------------------------------------------------------------------
# 1. CLI Parsing & Slot Resolution Unit Tests
# ---------------------------------------------------------------------------


def test_parse_proposal_ids_arg_and_slot_resolution() -> None:
    help_text = W4.build_arg_parser().format_help()
    assert "--proposal-ids" in help_text
    assert "--dry-run-fixture" in help_text
    assert "--wave3-snapshot" in help_text

    assert W4.parse_proposal_ids_arg("34,35,36,37,38,39,40,41") == list(range(34, 42))
    assert W4.parse_proposal_ids_arg("41, 34-36, 35") == [34, 35, 36, 41]
    assert W4.parse_proposal_ids_arg(None) == []
    with pytest.raises(ValueError):
        W4.parse_proposal_ids_arg("41-34")

    for slot, spec in W4.WAVE4_SLOT_SPECS.items():
        assert W4.resolve_wave4_slot({"title": spec["title"]}) == slot

    # Fallback resolution when title uses custom suffix
    assert W4.resolve_wave4_slot({"title": "custom_w4_02_test"}) == "W4-02"
    assert (
        W4.resolve_wave4_slot(
            {"title": "intraday_bench_custom", "preferred_field_groups": ["intraday", "benchmark", "ohlcv"]}
        )
        == "W4-08"
    )


# ---------------------------------------------------------------------------
# 2. Vol-Control Operator Compliance Classifier Unit Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expr_toml", "expected_primary", "expected_compliant"),
    [
        # Dimensionally exact partial vol residualization variants
        (
            (
                'vol = "ts_std(ret, 20)"\n'
                'beta = "ts_regbeta_if(core, vol, gt(amount, 0), 40)"\n'
                'output = "sub(core, mul(0.45, mul(beta, vol)))"'
            ),
            "regbeta_partial_dim_exact",
            True,
        ),
        (
            (
                "[params]\nw = 0.45\n[steps]\n"
                'vol = "ts_std(ret, 20)"\n'
                'beta = "ts_regbeta_if(core, vol, gt(amount, 0), 40)"\n'
                'bv = "mul(beta, vol)"\n'
                'output = "sub(core, mul(w, bv))"'
            ),
            "regbeta_partial_dim_exact",
            True,
        ),
        (
            (
                'vol = "ts_std(ret, 20)"\n'
                'beta = "ts_regbeta_if(core, vol, gt(amount, 0), 40)"\n'
                'output = "sub(core, mul(clip(beta, -1.0, 1.0), vol))"'
            ),
            "regbeta_partial_dim_exact",
            True,
        ),
        # Wrong-dimension `sub(core, 0.25*beta)` / `sub(core, mul(0.25, beta))` / `sub(core, beta)`
        (
            (
                'vol = "ts_std(ret, 20)"\n'
                'beta = "ts_regbeta_if(core, vol, gt(amount, 0), 40)"\n'
                'output = "sub(core, mul(0.25, beta))"'
            ),
            "regbeta_wrong_dim",
            False,
        ),
        (
            (
                'vol = "ts_std(ret, 20)"\n'
                'beta = "ts_regbeta_if(core, vol, gt(amount, 0), 40)"\n'
                'output = "sub(core, 0.25 * beta)"'
            ),
            "regbeta_wrong_dim",
            False,
        ),
        (
            (
                "[params]\nw = 0.30\n[steps]\n"
                'vol = "ts_std(ret, 20)"\n'
                'beta = "ts_regbeta_if(core, vol, gt(amount, 0), 40)"\n'
                'adj = "mul(w, beta)"\n'
                'output = "sub(core, adj)"'
            ),
            "regbeta_wrong_dim",
            False,
        ),
        (
            (
                'vol = "ts_std(ret, 20)"\n'
                'beta = "ts_regbeta_if(core, vol, gt(amount, 0), 40)"\n'
                'output = "sub(core, beta)"'
            ),
            "regbeta_wrong_dim",
            False,
        ),
        # Double-stage chained `ts_regbeta_if` (banned)
        (
            (
                'b1 = "ts_regbeta_if(core, ret, gt(amount, 0), 40)"\n'
                'u = "sub(core, mul(0.45, mul(b1, ret)))"\n'
                'b2 = "ts_regbeta_if(u, vol, gt(amount, 0), 40)"\n'
                'output = "sub(u, mul(0.45, mul(b2, vol)))"'
            ),
            "regbeta_double_chained",
            False,
        ),
        # Single-stage full 1.0x `ts_regbeta_if`
        (
            (
                'beta = "ts_regbeta_if(core, vol, gt(amount, 0), 40)"\n'
                'output = "sub(core, mul(beta, vol))"'
            ),
            "regbeta_full_single",
            True,
        ),
        # Cross-sectional industry OLS hard vol stripping (banned)
        (
            (
                'xy = "mul(x, y)"\n'
                'num = "sub(xy, cs_ind_neutralize_industry(xy))"\n'
                'output = "sub(y, mul(num, x))"'
            ),
            "industry_ols_strip",
            False,
        ),
        # F#63398 VoV cancellation (compliant)
        (
            (
                'lvl = "cs_rank(ts_decay_linear(id_skew, 15))"\n'
                'disp = "cs_rank(ts_std(id_skew, 15))"\n'
                'output = "mul(sub(lvl, mul(0.5, disp)), sqrt(cs_rank(circ_cap)))"'
            ),
            "vov_mean_std_cancel",
            True,
        ),
        # Pure native (compliant)
        (
            'output = "mul(cs_ind_neutralize_industry(cs_rank(safe_div(1.0, pb))), sqrt(cs_rank(circ_cap)))"',
            "pure_native",
            True,
        ),
    ],
)
def test_vol_control_compliance_all_mechanisms(
    expr_toml: str, expected_primary: str, expected_compliant: bool
) -> None:
    res = W4.analyze_vol_control_compliance(expr_toml)
    assert res["primary_mechanism"] == expected_primary
    assert res["is_vol_control_compliant"] is expected_compliant


@pytest.mark.parametrize(
    ("case_id", "expr_toml", "expected_primary", "expect_vov"),
    [
        # Legitimate same-dimension upside vs downside Beta difference features (Wave 4 W4-02/W4-08 14-case regression)
        (
            "upside_minus_downside_beta_raw",
            (
                'up_b = "ts_regbeta_if(ret, bench_ret, gt(bench_ret, 0.0), 40)"\n'
                'dn_b = "ts_regbeta_if(ret, bench_ret, lt(bench_ret, 0.0), 40)"\n'
                'asym = "sub(up_b, dn_b)"\n'
                'output = "mul(cs_ind_neutralize_industry(ts_decay_linear(cs_rank(asym), 15)), add(0.5, mul(0.5, sqrt(cs_rank(circ_cap)))))"'
            ),
            "regbeta_signal_only",
            False,
        ),
        (
            "upside_minus_downside_beta_ranked_and_smoothed",
            (
                'up_b = "ts_decay_linear(ts_regbeta_if(ret, bench_ret, gt(bench_ret, 0.0), 40), 15)"\n'
                'dn_b = "ts_decay_linear(ts_regbeta_if(ret, bench_ret, lt(bench_ret, 0.0), 40), 15)"\n'
                'asym = "sub(cs_rank(up_b), mul(0.8, cs_rank(dn_b)))"\n'
                'output = "mul(cs_ind_neutralize_industry(asym), sqrt(cs_rank(circ_cap)))"'
            ),
            "regbeta_signal_only",
            False,
        ),
        (
            "total_minus_day_beta_plus_single_stage_partial_vol",
            (
                'tot_b = "ts_regbeta_if(ret, bench_ret, gt(amount, 0.0), 40)"\n'
                'day_b = "ts_regbeta_if(day_ret, bench_ret, gt(amount, 0.0), 40)"\n'
                'core = "cs_rank(sub(tot_b, day_b))"\n'
                'vol = "ts_std(ret, 20)"\n'
                'vbeta = "ts_regbeta_if(core, vol, gt(amount, 0.0), 40)"\n'
                'output = "sub(core, mul(0.45, mul(vbeta, vol)))"'
            ),
            "regbeta_partial_dim_exact",
            False,
        ),
        # F#69216 / F#69120 regression: exact partial vol control + downstream VoV subtraction (variable-bound)
        (
            "f69216_exact_partial_vol_plus_vov_vars",
            (
                'core = "cs_rank(safe_div(sub(mf_buy_elg_amount, mf_sell_elg_amount), amount))"\n'
                'vol = "ts_std(ret, 20)"\n'
                'beta = "ts_regbeta_if(core, vol, gt(amount, 0.0), 40)"\n'
                'clean = "sub(core, mul(0.45, mul(beta, vol)))"\n'
                'lvl = "cs_rank(ts_decay_linear(clean, 15))"\n'
                'disp = "cs_rank(ts_std(clean, 15))"\n'
                'output = "mul(cs_ind_neutralize_industry(sub(lvl, mul(0.5, disp))), add(0.5, mul(0.5, sqrt(cs_rank(circ_cap)))))"'
            ),
            "regbeta_partial_dim_exact",
            True,
        ),
        # F#69120 inline variant: exact partial vol control nested directly inside VoV sub(lvl, disp)
        (
            "f69120_exact_partial_vol_plus_vov_inline",
            (
                'vol = "ts_std(ret, 20)"\n'
                'beta = "ts_regbeta_if(core, vol, gt(amount, 0.0), 40)"\n'
                'output = "sub(cs_rank(ts_decay_linear(sub(core, mul(0.45, mul(beta, vol))), 15)), mul(0.5, cs_rank(ts_std(sub(core, mul(0.45, mul(beta, vol))), 15))))"'
            ),
            "regbeta_partial_dim_exact",
            True,
        ),
    ],
)
def test_vol_control_wave4_false_positive_regressions(
    case_id: str, expr_toml: str, expected_primary: str, expect_vov: bool
) -> None:
    res = W4.analyze_vol_control_compliance(expr_toml)
    assert res["primary_mechanism"] == expected_primary, f"{case_id}: {res}"
    assert res["has_regbeta_wrong_dim"] is False, f"{case_id}: false wrong_dim: {res}"
    assert res["has_regbeta_double_chained"] is False, f"{case_id}: false double_chained: {res}"
    assert res["is_vol_control_compliant"] is True, f"{case_id}: should be compliant: {res}"
    assert res["has_vov_cancel"] is expect_vov, f"{case_id}: unexpected vov flag: {res}"


def test_attribute_wave4_items_splits_same_second_mixed_batch_f69371() -> None:
    """Regression for Wave 4 F#69371: len(batch)==6 <= 8 mixing 5 W4-01 fundamental + 1 W4-07 intraday."""
    slot_order = ["W4-01", "W4-02", "W4-03", "W4-04", "W4-05", "W4-06", "W4-07", "W4-08"]
    proposals: dict[int, dict[str, Any]] = {}
    slot_by_pid: dict[int, str] = {}
    for idx, slot in enumerate(slot_order):
        pid = 42 + idx
        slot_by_pid[pid] = slot
        spec = W4.WAVE4_SLOT_SPECS[slot]
        proposals[pid] = {
            "id": pid,
            "job_id": 3330 - idx,
            "title": spec["title"],
            "job_progress": {
                "started_at": "2026-12-27T10:15:00Z",
                "finished_at": "2026-12-27T10:55:00Z",
                "generated_candidates": 200,
                "accepted_count": 1 if slot == "W4-01" else 0,
            },
        }

    shared_ts_str = "2026-12-27T10:40:46Z"
    shared_ts = W4.parse_ts(shared_ts_str)
    items: list[dict[str, Any]] = []
    # 5 W4-01 fundamental items (F#69369, 69370, 69372, 69373, 69374)
    for k, fid in enumerate((69369, 69370, 69372, 69373, 69374)):
        items.append(
            {
                "kind": "F",
                "status": "accepted" if k == 0 else "rejected",
                "id": fid,
                "name": f"w4_01_cash_defensive_{fid}",
                "created_at": shared_ts_str,
                "ts": shared_ts,
                "fields": ["fin_ocf_ttm", "circ_cap", "pb"],
                "groups": ["fundamental", "cap_valuation", "ohlcv"],
                "expr": 'output = "mul(cs_ind_neutralize_industry(ts_decay_linear(cs_rank(fin_ocf_ttm), 15)), add(0.5, mul(0.5, sqrt(cs_rank(circ_cap)))))"',
                "text": "defensive cashflow balance-sheet ocf",
                "explicit_proposal_id": None,
                "explicit_job_id": None,
            }
        )
    # 1 W4-07 intraday item (F#69371) landing in the exact same second -> total batch len = 6 <= 8
    items.append(
        {
            "kind": "F",
            "status": "rejected",
            "id": 69371,
            "name": "inventory_release_multiscale_floor",
            "created_at": shared_ts_str,
            "ts": shared_ts,
            "fields": ["id_down_vol_share", "id_skew", "circ_cap"],
            "groups": ["intraday", "cap_valuation", "ohlcv"],
            "expr": 'lvl = "cs_rank(ts_decay_linear(id_down_vol_share, 15))"\ndisp = "cs_rank(ts_std(id_down_vol_share, 15))"\noutput = "mul(sub(lvl, mul(0.5, disp)), sqrt(cs_rank(circ_cap)))"',
            "text": "vov down_vol skew intraday absorption",
            "explicit_proposal_id": None,
            "explicit_job_id": None,
        }
    )

    timeline = [
        {
            "observed_at_utc": "2026-12-27T10:41:00Z",
            "proposals": [
                {"id": pid, "rounds_completed": 15, "accepted_count": 1 if pid == 42 else 0}
                for pid in range(42, 50)
            ],
        }
    ]

    assigned, meta = W4.attribute_wave4_items(
        items, proposals, list(range(42, 50)), slot_by_pid, timeline
    )
    assert meta["all_routes_accepted_count_exact"] is True
    w4_01_ids = {it["id"] for it in assigned[42]}
    w4_07_ids = {it["id"] for it in assigned[48]}
    assert w4_01_ids == {69369, 69370, 69372, 69373, 69374}
    assert w4_07_ids == {69371}
    assert all("intraday" not in it["groups"] for it in assigned[42])
    assert all("fundamental" not in it["groups"] for it in assigned[48])


def test_t1_t2_native_primitives_and_neg_id_vol_detector() -> None:
    rich_expr = (
        'edge = "where(gt(amount, 0), log1p(id_down_vol_share), 0.0)"\n'
        'lvl = "cs_rank(ts_decay_linear(edge, 15))"\n'
        'disp = "cs_rank(ts_std(edge, 15))"\n'
        'clean = "cs_ind_neutralize_industry(sub(lvl, mul(0.5, disp)))"\n'
        'output = "mul(clean, sqrt(cs_rank(circ_cap)))"'
    )
    prims = set(W4.detect_t1_t2_native_primitives(rich_expr))
    assert prims == {
        "sqrt_cs_rank_circ_cap",
        "where",
        "log1p",
        "cs_ind_neutralize_industry",
        "ts_decay_linear",
        "f63398_vov_cancel",
    }

    assert W4.has_neg_id_vol_proxy('output = "neg(cs_rank(id_vol))"') is True
    assert W4.has_neg_id_vol_proxy('output = "sub(1.0, cs_rank(id_vol))"') is True
    assert W4.has_neg_id_vol_proxy(rich_expr) is False

    # AST-accurate strict additive cap/vol tail detector (zero false positives on mul(..., sqrt(cs_rank(circ_cap))))
    assert W4.has_strict_additive_cap_vol_tail('output = "add(sig, mul(0.35, cs_rank(circ_cap)))"') is True
    assert W4.has_strict_additive_cap_vol_tail('output = "sub(sig, cs_rank(ts_std(ret, 20)))"') is True
    assert (
        W4.has_strict_additive_cap_vol_tail(
            'output = "mul(cs_ind_neutralize_industry(add(val, elg)), sqrt(cs_rank(circ_cap)))"'
        )
        is False
    )
    assert (
        W4.has_strict_additive_cap_vol_tail(
            'output = "mul(quality, add(0.5, mul(0.5, cs_rank(circ_cap))))"'
        )
        is False
    )


# ---------------------------------------------------------------------------
# 3. W4-02 F9 Tombstone Soft-Penalty Guard Unit Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expr_toml", "expect_violation", "expect_smooth"),
    [
        # Compliant upstream continuous smooth soft penalty (from W4-02 CLI card)
        (
            (
                'low_px = "sub(1.0, cs_rank(log1p(to_raw_number(raw_close))))"\n'
                'distress = "where(lt(fin_profit_dedt_ttm, 0.0), 1.0, cs_rank(safe_div(fin_total_liab, fin_total_assets)))"\n'
                'pen = "clip(mul(low_px, distress), 0.0, 0.5)"\n'
                'output = "mul(core, sub(1.0, pen))"'
            ),
            False,
            True,
        ),
        # Positive-price data-validity guard `gt(raw_close, 0.0)` is NOT a low-price cutoff
        (
            (
                'valid = "gt(raw_close, 0.0)"\n'
                'low_px = "sub(1.0, cs_rank(log1p(to_raw_number(raw_close))))"\n'
                'output = "where(valid, mul(core, sub(1.0, mul(0.2, low_px))), 0.0)"'
            ),
            False,
            True,
        ),
        # Violation 1: Direct `where(lt(raw_close, 2.0), ...)` hard truncation
        (
            'output = "where(lt(raw_close, 2.0), 0.0, core)"',
            True,
            False,
        ),
        # Violation 2: `le(to_raw_number(raw_close), 3.0)` hard penalty cutoff
        (
            'output = "where(le(to_raw_number(raw_close), 3.0), -1.0, core)"',
            True,
            False,
        ),
        # Violation 3: Variable-bound `px_ok = ge(raw_close, 2.0)` + `where(px_ok, core, 0)`
        (
            (
                'px_ok = "ge(raw_close, 2.0)"\n'
                'output = "where(px_ok, core, 0.0)"'
            ),
            True,
            False,
        ),
        # Violation 4: Parameterized threshold in `[params]`
        (
            (
                "[params]\nmin_px = 2.5\n[steps]\n"
                'raw_p = "to_raw_number(raw_close)"\n'
                'output = "where(gt(raw_p, min_px), core, 0.0)"'
            ),
            True,
            False,
        ),
        # Violation 5: Hard binary cross-sectional rank truncation solely on raw_close rank
        (
            (
                'px_r = "cs_rank(log1p(to_raw_number(raw_close)))"\n'
                'output = "where(lt(px_r, 0.10), 0.0, core)"'
            ),
            True,
            False,
        ),
    ],
)
def test_f9_hard_price_truncation_detector(
    expr_toml: str, expect_violation: bool, expect_smooth: bool
) -> None:
    res = W4.check_f9_hard_price_truncation(expr_toml)
    assert res["has_hard_truncation_violation"] is expect_violation
    assert res["uses_smooth_soft_penalty"] is expect_smooth


# ---------------------------------------------------------------------------
# 4. End-to-End Offline Dry-Run Fixture Tests (8 Routes + Hypothesis Scoring)
# ---------------------------------------------------------------------------


def test_e2e_wave4_clean_8route_fixture_cli_and_exact_hypotheses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Hard proof: zero `qsuite` subprocess invocations in dry-run fixture mode!
    def _forbid_subprocess(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("subprocess.run MUST NOT be called in offline --dry-run-fixture mode")

    monkeypatch.setattr(W4.subprocess, "run", _forbid_subprocess)

    fixture = build_wave4_mock_fixture()
    fixture_path = tmp_path / "wave4_clean_fixture.json"
    snap_out = tmp_path / "wave4_pr256_snapshot.json"
    report_out = tmp_path / "wave4_audit_report.json"
    fixture_path.write_text(json.dumps(fixture), encoding="utf-8")

    rc = W4.main(
        [
            "--dry-run-fixture",
            str(fixture_path),
            "--prerun-snapshot",
            str(DATA_DIR / "wave2b_pr256_prerun_snapshot.json"),
            "--stage2-snapshot",
            str(DATA_DIR / "wave2b_pr256_postrun_snapshot.json"),
            "--wave1-snapshot",
            str(DATA_DIR / "v2_m2_wave1_pr256_audit_snapshot.json"),
            "--wave2-snapshot",
            str(DATA_DIR / "v2_m2_wave2_pr256_audit_snapshot.json"),
            "--wave3-snapshot",
            str(DATA_DIR / "v2_m2_wave3_pr256_audit_snapshot.json"),
            "--write-snapshot",
            str(snap_out),
            "--out",
            str(report_out),
        ]
    )
    assert rc == 0
    assert snap_out.exists()
    assert report_out.exists()

    written_snap = json.loads(snap_out.read_text(encoding="utf-8"))
    report = json.loads(report_out.read_text(encoding="utf-8"))

    # 1) Recursive zero-"eval"-key guard on written PR #256 snapshot
    assert W4.contains_forbidden_key(written_snap, "eval") is False

    # 2) 6-stage PR #256 watermark exact conservation: 20547 -> 20554 -> 21117 -> 21981 -> 22715 -> 22731 (+16)
    rec = written_snap["watermark_reconciliation"]
    assert rec["six_stage_progression"] == [20547, 20554, 21117, 21981, 22715, 22731]
    assert rec["rehit_historical_count"] == 0
    assert rec["manual_expr_count"] == 116
    assert rec["manual_all_count"] == 116
    assert rec["closure_exact"] is True
    assert report["summary"]["PR256_P1_PASS"] is True
    assert report["summary"]["PR256_P2_PASS"] is True
    assert report["pr256_audit"]["sentinels_intact_count"] == 10
    assert all(report["pr256_audit"]["arena_123_unchanged"].values())

    # 3) Exact 8/8 route attribution closure (without explicit proposal_id tags!)
    assert report["summary"]["attribution_accepted_exact_all_routes"] is True
    assert report["attribution_meta"]["direct_locked_items"] == 0
    assert len(report["routes"]) == 8
    assert [r["slot"] for r in report["routes"]] == [f"W4-0{i}" for i in range(1, 9)]

    # 4) Wave 4 F-1 / W4-C turnover & P(ic1|IR) hypothesis metrics (exact verification)
    # 16 evaluated factors:
    # - 11 in golden window [0.05, 0.12] (8 acc + 3 rejf): 10 with IR>=0.80, ALL 10 with ic1>=0.015 => P(ic1|IR)=1.0
    # - 2 below 0.05 (w4_01_rejf, w4_02_rejf): 2 with IR>=0.80, 0 with ic1>=0.015 => P(ic1|IR)=0.0
    # - 3 above 0.12 (w4_04_rejf, w4_05_rejf, w4_08_rejf): 0 with IR>=0.80 => P(ic1|IR)=None
    # Overall: 12 with IR>=0.80, 10 with both => P(ic1|IR) = 10/12 = 0.8333
    hyp = report["wave4_hypotheses"]["f1_w4c_turnover_and_ic_ir"]
    assert hyp["generated_candidates"] == 1600
    assert hyp["evaluated_count"] == 16
    assert hyp["accepted_count"] == 8
    assert hyp["single_wave_yield_rate"] == 0.005
    assert hyp["golden_turnover_hit_count"] == 11
    assert hyp["golden_turnover_hit_rate"] == round(11 / 16, 4)
    assert hyp["accepted_golden_turnover_hit_count"] == 8
    assert hyp["accepted_golden_turnover_hit_rate"] == 1.0
    assert hyp["overall_ic1_ir"]["ir_ge_0_80_count"] == 12
    assert hyp["overall_ic1_ir"]["both_ic1_and_ir_count"] == 10
    assert hyp["overall_ic1_ir"]["p_ic1_given_ir"] == round(10 / 12, 4)
    assert hyp["in_golden_window_ic1_ir"]["p_ic1_given_ir"] == 1.0
    assert hyp["below_golden_window_ic1_ir"]["p_ic1_given_ir"] == 0.0
    assert hyp["above_golden_window_ic1_ir"]["p_ic1_given_ir"] is None

    # 5) 3D live-trading paradigm scorecard:
    # Accepted: 7/8 pass (W4-06 fails corr_liq=0.03 < 0.05)
    # RejF: 5 pass (w4_01, w4_02, w4_05, w4_07, w4_08) -> total evaluated = 12/16
    p3d_acc = report["wave4_hypotheses"]["paradigm_3d_accepted"]
    p3d_eval = report["wave4_hypotheses"]["paradigm_3d_evaluated"]
    assert p3d_acc["paradigm_3d_pass_count"] == 7
    assert p3d_acc["paradigm_3d_pass_rate"] == 0.875
    assert p3d_eval["paradigm_3d_pass_count"] == 12
    assert report["summary"]["wave4_rejf_paradigm_3d_count"] == 5

    # 6) Vol-control compliance & T1/T2 primitives + W4-02 F9 clean pass
    vol = report["wave4_hypotheses"]["vol_control_and_primitives"]
    assert vol["strict_additive_tail_count"] == 0
    assert vol["regbeta_partial_dim_exact_count"] == 1
    assert vol["regbeta_wrong_dim_count"] == 0
    assert vol["regbeta_double_chained_count"] == 0
    assert vol["industry_ols_strip_count"] == 0
    assert vol["f63398_vov_cancel_count"] >= 4
    assert vol["zero_vol_control_violations"] is True
    assert vol["any_t1_t2_native_primitive_count"] > 0

    f9 = report["wave4_hypotheses"]["f9_w4_02_tombstone_audit"]
    assert f9["w4_02_found"] is True
    assert f9["w4_02_proposal_id"] == 35
    assert f9["hard_truncation_violation_count"] == 0
    assert f9["smooth_soft_penalty_count"] == 2
    assert f9["f9_zero_hard_truncation_pass"] is True


def test_e2e_wave4_captures_all_four_policy_violations(tmp_path: Path) -> None:
    """Inject wrong-dim regbeta, double-stage regbeta, industry OLS, and W4-02 hard price truncation."""
    wrong_dim_expr = (
        'core = "cs_rank(ts_decay_linear(safe_div(mf_buy_elg_amount, amount), 15))"\n'
        'vol = "ts_std(ret, 20)"\n'
        'beta = "ts_regbeta_if(core, vol, gt(amount, 0.0), 40)"\n'
        'output = "sub(core, mul(0.25, beta))"'
    )
    double_regbeta_expr = (
        'core = "cs_rank(ts_decay_linear(safe_div(margin_repay, add(margin_buy, 1.0)), 15))"\n'
        'b1 = "ts_regbeta_if(core, ret, gt(amount, 0.0), 40)"\n'
        'u = "sub(core, mul(0.45, mul(b1, ret)))"\n'
        'vol = "ts_std(ret, 20)"\n'
        'b2 = "ts_regbeta_if(u, vol, gt(amount, 0.0), 40)"\n'
        'output = "sub(u, mul(0.45, mul(b2, vol)))"'
    )
    industry_ols_expr = (
        'y = "cs_ind_neutralize_industry(cs_rank(safe_div(fin_ocf_ttm, circ_cap)))"\n'
        'x = "cs_ind_neutralize_industry(cs_rank(ts_std(ret, 20)))"\n'
        'xy = "mul(x, y)"\n'
        'cov = "sub(xy, cs_ind_neutralize_industry(xy))"\n'
        'output = "sub(y, mul(cov, x))"'
    )
    w4_02_hard_trunc_expr = (
        'core = "cs_rank(ts_decay_linear(fin_profit_dedt_ttm, 15))"\n'
        'output = "where(lt(raw_close, 2.0), 0.0, core)"'
    )

    fixture = build_wave4_mock_fixture(
        w4_01_expr_override=industry_ols_expr,
        w4_04_expr_override=wrong_dim_expr,
        w4_05_expr_override=double_regbeta_expr,
        w4_02_extra_expr=w4_02_hard_trunc_expr,
    )
    fixture_path = tmp_path / "wave4_violations_fixture.json"
    fixture_path.write_text(json.dumps(fixture), encoding="utf-8")

    result = W4.run_audit(
        proposal_ids=[],
        prerun_path=DATA_DIR / "wave2b_pr256_prerun_snapshot.json",
        stage2_path=DATA_DIR / "wave2b_pr256_postrun_snapshot.json",
        wave1_path=DATA_DIR / "v2_m2_wave1_pr256_audit_snapshot.json",
        wave2_path=DATA_DIR / "v2_m2_wave2_pr256_audit_snapshot.json",
        wave3_path=DATA_DIR / "v2_m2_wave3_pr256_audit_snapshot.json",
        postrun_write_path=None,
        timeline_path=tmp_path / "unused.jsonl",
        dry_run_fixture=fixture_path,
    )

    vol = result["wave4_hypotheses"]["vol_control_and_primitives"]
    assert vol["regbeta_wrong_dim_count"] == 1
    assert vol["wrong_dim_records"][0]["name"] == "w4_04_elg_partial_volclean"
    assert vol["regbeta_double_chained_count"] == 1
    assert vol["double_chained_records"][0]["name"] == "w4_05_margin_contrarian_mid"
    assert vol["industry_ols_strip_count"] == 1
    assert vol["industry_ols_records"][0]["name"] == "w4_01_cash_defensive_mid"
    assert vol["zero_vol_control_violations"] is False
    assert result["summary"]["vol_control_zero_violations"] is False

    f9 = result["wave4_hypotheses"]["f9_w4_02_tombstone_audit"]
    assert f9["w4_02_found"] is True
    assert f9["hard_truncation_violation_count"] == 1
    assert f9["hard_truncation_violations"][0]["name"] == "w4_02_f9_hard_trunc_violation"
    assert f9["f9_zero_hard_truncation_pass"] is False
    assert result["summary"]["f9_w4_02_zero_hard_truncation_pass"] is False


def test_e2e_wave4_isolates_inflight_wave5_inserts(tmp_path: Path) -> None:
    fixture = build_wave4_mock_fixture(include_inflight_wave5=True)
    fixture_path = tmp_path / "wave4_with_inflight_w5.json"
    fixture_path.write_text(json.dumps(fixture), encoding="utf-8")

    result = W4.run_audit(
        proposal_ids=[],
        prerun_path=DATA_DIR / "wave2b_pr256_prerun_snapshot.json",
        stage2_path=DATA_DIR / "wave2b_pr256_postrun_snapshot.json",
        wave1_path=DATA_DIR / "v2_m2_wave1_pr256_audit_snapshot.json",
        wave2_path=DATA_DIR / "v2_m2_wave2_pr256_audit_snapshot.json",
        wave3_path=DATA_DIR / "v2_m2_wave3_pr256_audit_snapshot.json",
        postrun_write_path=None,
        timeline_path=tmp_path / "unused.jsonl",
        dry_run_fixture=fixture_path,
    )
    rec = result["pr256_audit"]["reconciliation"]
    assert rec["new_arena4_wave4_expr"] == 16
    assert rec["new_arena4_inflight_wave5_plus_expr"] == 2
    assert rec["wave4_isolated_compliant_expr"] == 22731
    assert rec["post_snapshot_compliant_expr"] == 22733
    assert rec["closure_exact"] is True
    assert result["summary"]["PR256_P1_PASS"] is True
    assert result["pr256_audit"]["rejections_summary"]["wave4_count"] == 2
    assert result["pr256_audit"]["rejections_summary"]["inflight_wave5_plus_count"] == 1
    assert result["wave4_hypotheses"]["f1_w4c_turnover_and_ic_ir"]["evaluated_count"] == 16


# ---------------------------------------------------------------------------
# 5. PR #256 Watermark & Recursive Zero-"eval"-Key Guard Negative Interception
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case_name", "mutator", "expected_failed_check"),
    [
        (
            "watermark_delta_plus_1_mismatch",
            lambda f: (
                f["bundle"]["res"]["wm_expr"].__setitem__("total", f["bundle"]["res"]["wm_expr"]["total"] + 1),
                f["bundle"]["res"]["wm_all"].__setitem__("total", f["bundle"]["res"]["wm_all"]["total"] + 1),
            ),
            "watermark_delta_100pct_closed_6_stages",
        ),
        (
            "watermark_delta_minus_1_mismatch",
            lambda f: (
                f["bundle"]["res"]["wm_expr"].__setitem__("total", f["bundle"]["res"]["wm_expr"]["total"] - 1),
                f["bundle"]["res"]["wm_all"].__setitem__("total", f["bundle"]["res"]["wm_all"]["total"] - 1),
            ),
            "watermark_delta_100pct_closed_6_stages",
        ),
        (
            "historical_rehit_injected",
            lambda f: f["bundle"]["arena4_factors_raw"].append(
                {
                    "factor": {
                        "id": 45808,
                        "name": "raw_extreme_event_quality",
                        "kind": "expr",
                        "source": "llm",
                        "source_model": "gpt-6.3-astra",
                        "status": "rejected",
                        "discovery_end_date": "2024-12-31",
                        "arena_ids": [1, 4],
                        "field_groups": ["ohlcv"],
                        "created_at": "2026-12-13T15:59:18Z",
                        "updated_at": "2026-12-27T10:15:00Z",
                    },
                    "arena_ids": [1, 4],
                    "eval": {"ir": 9.99, "end_date": "2026-12-04"},
                }
            ),
            "zero_rehit_historical",
        ),
        (
            "arena1_sentinel_tightened",
            lambda f: f["bundle"]["sentinels_post"][0].update(
                {"discovery_end_date": "2024-12-31", "intact": False}
            ),
            "sentinels_10_of_10_intact",
        ),
        (
            "arena2_factor_count_drifted",
            lambda f: f["bundle"]["res"]["arenas_list"]["items"][1].__setitem__("accepted_factor_count", 2077),
            "arenas_1_2_3_unchanged",
        ),
        (
            "manual_factor_count_drifted",
            lambda f: f["bundle"]["res"]["all_expr"].__setitem__(
                "total", f["bundle"]["res"]["all_expr"]["total"] + 1
            ),
            "manual_count_constant_116",
        ),
    ],
)
def test_pr256_watermark_negative_cases_intercepted(
    tmp_path: Path, case_name: str, mutator: Any, expected_failed_check: str
) -> None:
    fixture = build_wave4_mock_fixture()
    mutator(fixture)
    fixture_path = tmp_path / f"neg_{case_name}.json"
    fixture_path.write_text(json.dumps(fixture), encoding="utf-8")

    rc = W4.main(
        [
            "--dry-run-fixture",
            str(fixture_path),
            "--prerun-snapshot",
            str(DATA_DIR / "wave2b_pr256_prerun_snapshot.json"),
            "--stage2-snapshot",
            str(DATA_DIR / "wave2b_pr256_postrun_snapshot.json"),
            "--wave1-snapshot",
            str(DATA_DIR / "v2_m2_wave1_pr256_audit_snapshot.json"),
            "--wave2-snapshot",
            str(DATA_DIR / "v2_m2_wave2_pr256_audit_snapshot.json"),
            "--wave3-snapshot",
            str(DATA_DIR / "v2_m2_wave3_pr256_audit_snapshot.json"),
            "--out",
            str(tmp_path / f"out_{case_name}.json"),
        ]
    )
    assert rc == 1
    out = json.loads((tmp_path / f"out_{case_name}.json").read_text(encoding="utf-8"))
    assert out["summary"]["PR256_P1_PASS"] is False
    assert out["pr256_audit"]["p1_checks"][expected_failed_check] is False


@pytest.mark.parametrize(
    "injector",
    [
        lambda d: d.__setitem__("eval", {"rank_ic_1d": 0.03}),
        lambda d: d["arenas"][0].__setitem__("eval", {"ir": 2.1}),
        lambda d: d["arena1_only_watermark_sentinels_postrun"][2].__setitem__("eval", None),
        lambda d: d["id_high_water"]["latest_5_factors_expr"][0].__setitem__("nested", [{"eval": {"ir": 1.0}}]),
    ],
    ids=["top_level", "nested_arena", "nested_sentinel", "deeply_nested_list"],
)
def test_snapshot_eval_key_guard_raises_and_refuses_disk_write(
    tmp_path: Path, injector: Any
) -> None:
    fixture = build_wave4_mock_fixture()
    fixture_path = tmp_path / "base_fixture.json"
    fixture_path.write_text(json.dumps(fixture), encoding="utf-8")

    result = W4.run_audit(
        proposal_ids=[],
        prerun_path=DATA_DIR / "wave2b_pr256_prerun_snapshot.json",
        stage2_path=DATA_DIR / "wave2b_pr256_postrun_snapshot.json",
        wave1_path=DATA_DIR / "v2_m2_wave1_pr256_audit_snapshot.json",
        wave2_path=DATA_DIR / "v2_m2_wave2_pr256_audit_snapshot.json",
        wave3_path=DATA_DIR / "v2_m2_wave3_pr256_audit_snapshot.json",
        postrun_write_path=None,
        timeline_path=tmp_path / "unused.jsonl",
        dry_run_fixture=fixture_path,
    )
    corrupted_snapshot = copy.deepcopy(result["audit_snapshot"])
    injector(corrupted_snapshot)

    refused_path = tmp_path / "must_not_be_written.json"
    with pytest.raises(RuntimeError, match="eval"):
        W4.write_audit_snapshot_checked(corrupted_snapshot, refused_path)
    assert not refused_path.exists()
