"""100% offline deterministic test suite for `scripts/audit_v2_m2_wave5r2.py`.

Zero `qworker` calls, zero `qsuite` invocations, zero network access.
Validates:
1. Full 8-route Wave 5r2 synthetic fixture end-to-end execution via `--dry-run-fixture`
   (including 100% exact accepted-count attribution closure & Wave 6+ in-flight isolation).
2. Wave 5r2 specialized F-6 & F-7 forensics classifiers:
   - Anti-flip guardrails: W4-01 single multiplier, banned undirected `buy+sell`,
     banned double `sqrt(circ_cap)*sqrt(amount)` multiplier, banned `bench_amount`.
   - Calibrated F-4 lag structure: upstream `40-120d` static anchor allowed,
     post-signal `21-60d` secondary equal-weight `ts_mean` caught, terminal `14-22d` `ts_decay_linear`.
   - W5-02 capped F9 soft discount: `<= 0.25..0.30` pass vs `0.85` over-discount violation vs hard truncation.
   - Leg C F-7 subset dissection: `vov_plus_partial_vol` (with `0.35x` weight) vs `pure_vov`, plus `W5-08` lag-1.
   - Strict Wave 5r2 3D paradigm (`cvol in [-0.15, +0.10] & csz >= +0.25 & cliq >= +0.08`) & 5-gate dedup `RejF`.
3. PR #256 6th (7-stage) watermark zero-leakage closed-loop verification:
   `20,547 -> 20,554 -> 21,117 -> 21,981 -> 22,715 -> 23,829 -> Wave 5r2 cutoff`,
   `rehit == 0`, `10/10` Arena 1 sentinels intact, Arena 1/2/3 zero drift, constant `manual == 116`,
   and mandatory recursive zero-`"eval"`-key disk-write guard.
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


def _load_wave5r2_module() -> ModuleType:
    path = SCRIPTS_DIR / "audit_v2_m2_wave5r2.py"
    spec = importlib.util.spec_from_file_location("audit_v2_m2_wave5r2_harness", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


W5 = _load_wave5r2_module()

MOCK_BUILTIN_FIELDS: list[dict[str, Any]] = [
    {"name": "close", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "open", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "high", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "low", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "vwap", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "ret", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "amount", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "volume", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "turnover_rate_f", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "raw_close", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "cap", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "circ_cap", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "free_cap", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "pb", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "pe_ttm", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "ps_ttm", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "dv_ttm", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "dv_ratio", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "fin_cur_assets", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_money_cap", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_cur_liab", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_revenue_ttm", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_ocf_ttm", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_gross_margin", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_rd_exp_ttm", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_profit_dedt_ttm", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_total_assets", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_total_liab", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "mf_buy_elg_amount", "field_group": "flow_margin", "markets": ["cn_a"]},
    {"name": "mf_sell_elg_amount", "field_group": "flow_margin", "markets": ["cn_a"]},
    {"name": "mf_buy_lg_amount", "field_group": "flow_margin", "markets": ["cn_a"]},
    {"name": "mf_sell_lg_amount", "field_group": "flow_margin", "markets": ["cn_a"]},
    {"name": "mf_main_net_amount", "field_group": "flow_margin", "markets": ["cn_a"]},
    {"name": "evt_repurchase_amount_90d", "field_group": "event", "markets": ["cn_a"]},
    {"name": "evt_pledge_ratio", "field_group": "event", "markets": ["cn_a"]},
    {"name": "evt_float_ratio_30d", "field_group": "event", "markets": ["cn_a"]},
    {"name": "evt_forecast_pchg", "field_group": "event", "markets": ["cn_a"]},
    {"name": "id_vol", "field_group": "intraday", "markets": ["cn_a"]},
    {"name": "id_kurt", "field_group": "intraday", "markets": ["cn_a"]},
    {"name": "id_skew", "field_group": "intraday", "markets": ["cn_a"]},
    {"name": "id_smart_vwap_ratio", "field_group": "intraday", "markets": ["cn_a"]},
    {"name": "id_path_efficiency", "field_group": "intraday", "markets": ["cn_a"]},
    {"name": "id_corr_ret_vol_lag1", "field_group": "intraday", "markets": ["cn_a"]},
    {"name": "id_amihud", "field_group": "intraday", "markets": ["cn_a"]},
    {"name": "bench_close", "field_group": "benchmark", "markets": ["cn_a"]},
    {"name": "bench_amount", "field_group": "benchmark", "markets": ["cn_a"]},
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
        "origin": "llm",
        "reason": "quality_failed",
        "created_at": "2026-12-27T08:00:00Z",
        "source_model": "gpt-6.3-astra",
        "hypothesis": "historical rejection stub",
        "expr_toml": 'output = "cs_rank(close)"',
        "summary_json": json.dumps({"failures": ["weak_rank_ic"]}),
    }


def _make_eval(
    *,
    corr_vol: float,
    corr_size: float,
    corr_liq: float,
    two_sided_turnover: float,
    rank_ic_1d: float,
    ir: float,
    top5_ann_excess_5d: float = 0.04,
    margin_bps: float = 30.0,
    fitness: float = 0.50,
    coverage: float = 0.92,
) -> dict[str, Any]:
    return {
        "corr_vol": corr_vol,
        "corr_size": corr_size,
        "corr_liq": corr_liq,
        "two_sided_turnover": two_sided_turnover,
        "rank_autocorr_1d": 0.92,
        "coverage": coverage,
        "rank_ic_1d": rank_ic_1d,
        "rank_ic_5d": round(rank_ic_1d * 1.5, 4),
        "rank_ic_20d": round(rank_ic_1d * 2.3, 4),
        "top5_ann_excess_5d": top5_ann_excess_5d,
        "top10_ann_excess_5d": round(top5_ann_excess_5d * 0.75, 4),
        "margin_bps": margin_bps,
        "ir": ir,
        "fitness": fitness,
        "monotonicity": 0.86,
        "max_drawdown": -0.05,
    }


def build_wave5r2_mock_fixture(
    *,
    include_inflight_wave6: bool = False,
    include_concurrent_gp: bool = False,
) -> dict[str, Any]:
    """Build a deterministic 8-route Wave 5r2 offline fixture grounded in real Wave 4 snapshots."""
    wave4_snap = json.loads((DATA_DIR / "v2_m2_wave4_pr256_audit_snapshot.json").read_text(encoding="utf-8"))

    # Historical IDs matching Pilot(7) + W1(563) + W2(864) + W3(734) + W4(1114) = 3282
    hist_ids = (
        list(range(66299, 66306))  # 7 pilot
        + list(range(66311, 66874))  # 563 w1
        + list(range(66882, 67746))  # 864 w2
        + list(range(67751, 68485))  # 734 w3
        + list(range(68510, 69624))  # 1114 w4 (<= 69623)
    )
    assert len(hist_ids) == 3282
    arena4_factors: list[dict[str, Any]] = [
        _make_hist_factor(fid, status="accepted" if idx < 128 else "rejected")
        for idx, fid in enumerate(hist_ids)
    ]

    # Historical rejections: Pilot(9) + W1(378) + W2(614) + W3(714) + W4(363) = 2078
    hist_cids = (
        list(range(4621, 4630))  # 9 pilot
        + list(range(4630, 5008))  # 378 w1
        + list(range(5008, 5622))  # 614 w2
        + list(range(5622, 6336))  # 714 w3
        + list(range(6336, 6699))  # 363 w4 (<= 6698)
    )
    assert len(hist_cids) == 2078
    arena4_rejections: list[dict[str, Any]] = [_make_hist_rejection(cid) for cid in hist_cids]

    slot_order = ["W5-01", "W5-02", "W5-03", "W5-04", "W5-05", "W5-06", "W5-07", "W5-08"]
    proposals: dict[str, dict[str, Any]] = {}
    for i, slot in enumerate(slot_order):
        pid = 52 + i
        spec = W5.WAVE5R2_SLOT_SPECS[slot]
        proposals[str(pid)] = {
            "id": pid,
            "job_id": 3355 + i,
            "title": spec["title"],
            "approved_model_id": 20,
            "preferred_field_groups": sorted(spec["preferred_groups"]),
            "max_candidates": 200,
            "max_rounds": 25,
            "max_two_sided_turnover": spec["max_turnover"],
            "max_total_cost": "80.00",
            "job_progress": {
                "job_status": "completed",
                "stop_reason": "max_candidates_reached",
                "rounds_completed": 25,
                "generated_candidates": 20,  # compact synthetic scale
                "accepted_count": 0,
                "started_at": "2026-12-27T11:22:00Z",
                "finished_at": f"2026-12-27T11:5{i}:00Z",
            },
        }

    # Representative compliant Wave 5r2 expressions for all 8 routes
    expr_w5_01 = (
        'anchor = "ts_mean(safe_div(sub(sub(fin_cur_assets, fin_money_cap), fin_cur_liab), fin_revenue_ttm), 90)"\n'
        'core = "cs_ind_neutralize_industry(ts_decay_linear(cs_rank(anchor), 16))"\n'
        'mult = "add(0.5, mul(0.5, sqrt(cs_rank(circ_cap))))"\n'
        'output = "mul(core, mult)"'
    )
    expr_w5_02 = (
        'anchor = "ts_mean(fin_gross_margin, 90)"\n'
        'rd_cash = "safe_div(sub(fin_ocf_ttm, fin_rd_exp_ttm), fin_total_assets)"\n'
        'low_px = "sub(1.0, cs_rank(log1p(to_raw_number(raw_close))))"\n'
        'pen = "clip(mul(low_px, where(lt(fin_profit_dedt_ttm, 0.0), 1.0, 0.0)), 0.0, 0.25)"\n'
        'core = "cs_ind_neutralize_industry(ts_decay_linear(mul(cs_rank(add(anchor, rd_cash)), sub(1.0, pen)), 18))"\n'
        'output = "mul(core, add(0.5, mul(0.5, sqrt(cs_rank(circ_cap)))))"'
    )
    expr_w5_03 = (
        'rel = "safe_div(close, bench_close)"\n'
        'dwell = "where(gt(safe_div(rel, ts_max(rel, 45)), 0.96), 1.0, 0.0)"\n'
        'net_elg = "safe_div(sub(mf_buy_elg_amount, mf_sell_elg_amount), amount)"\n'
        'core = "cs_ind_neutralize_industry(ts_decay_linear(mul(cs_rank(dwell), cs_rank(net_elg)), 18))"\n'
        'output = "mul(core, add(0.5, mul(0.5, sqrt(cs_rank(circ_cap)))))"'
    )
    expr_w5_04 = (
        'val = "cs_rank(safe_div(ps_ttm, pe_ttm))"\n'
        'gov = "cs_rank(ts_mean(log1p(evt_repurchase_amount_90d), 60))"\n'
        'core = "cs_ind_neutralize_industry(ts_decay_linear(add(val, gov), 20))"\n'
        'output = "mul(core, add(0.5, mul(0.5, sqrt(cs_rank(circ_cap)))))"'
    )
    expr_w5_05 = (
        'val = "cs_rank(add(cs_rank(dv_ratio), cs_rank(safe_div(1.0, pb))))"\n'
        'elg = "cs_rank(safe_div(sub(mf_buy_elg_amount, mf_sell_elg_amount), amount))"\n'
        'raw_sig = "cs_ind_neutralize_industry(mul(val, elg))"\n'
        'vol = "ts_std(ret, 20)"\n'
        'beta = "ts_regbeta_if(raw_sig, vol, gt(amount, 0.0), 60)"\n'
        'clean = "ts_decay_linear(sub(raw_sig, mul(0.45, mul(beta, vol))), 16)"\n'
        'output = "mul(clean, add(0.5, mul(0.5, sqrt(cs_rank(circ_cap)))))"'
    )
    expr_w5_06 = (
        'ev = "sub(cs_rank(ts_mean(evt_forecast_pchg, 60)), cs_rank(evt_float_ratio_30d))"\n'
        'core = "cs_ind_neutralize_industry(ts_decay_linear(ev, 20))"\n'
        'output = "mul(core, add(0.5, mul(0.5, sqrt(cs_rank(circ_cap)))))"'
    )
    expr_w5_07_vov_partial = (
        'diffuse = "safe_div(log1p(id_vol), add(1.0, log1p(abs(id_kurt))))"\n'
        'lvl = "cs_rank(ts_decay_linear(diffuse, 16))"\n'
        'disp = "cs_rank(ts_std(log1p(id_vol), 16))"\n'
        'vov = "sub(lvl, mul(0.5, disp))"\n'
        'vol = "ts_std(ret, 20)"\n'
        'beta = "ts_regbeta_if(vov, vol, gt(amount, 0.0), 40)"\n'
        'clean = "cs_ind_neutralize_industry(ts_decay_linear(sub(vov, mul(0.35, mul(beta, vol))), 16))"\n'
        'output = "mul(clean, add(0.5, mul(0.5, sqrt(cs_rank(circ_cap)))))"'
    )
    expr_w5_07_pure_vov = (
        'diffuse = "safe_div(log1p(id_vol), add(1.0, log1p(abs(id_kurt))))"\n'
        'lvl = "cs_rank(ts_decay_linear(diffuse, 16))"\n'
        'disp = "cs_rank(ts_std(log1p(id_vol), 16))"\n'
        'core = "cs_ind_neutralize_industry(ts_decay_linear(sub(lvl, mul(0.5, disp)), 16))"\n'
        'output = "mul(core, add(0.5, mul(0.5, sqrt(cs_rank(circ_cap)))))"'
    )
    expr_w5_08 = (
        'logged = "log1p(id_vol)"\n'
        'lag_e = "safe_div(ts_mean(mul(logged, ts_delay(logged, 1)), 25), add(ts_mean(mul(logged, logged), 25), 0.0001))"\n'
        'lvl = "cs_rank(ts_decay_linear(lag_e, 16))"\n'
        'disp = "cs_rank(ts_std(logged, 16))"\n'
        'core = "cs_ind_neutralize_industry(ts_decay_linear(sub(lvl, mul(0.4, disp)), 16))"\n'
        'output = "mul(core, add(0.5, mul(0.5, sqrt(cs_rank(circ_cap)))))"'
    )

    # Create 18 Wave 5r2 factors (12 accepted + 6 rejected_factors), testing all F-6 & F-7 criteria
    factor_specs: list[tuple[int, str, str, str, str, list[str], dict[str, Any]]] = [
        # W5-01 (p52): 1 Acc + 1 5-gate dedup RejF
        (52, "accepted", "w5_01_wc_acc", "2026-12-27T11:25:00Z", expr_w5_01, ["fundamental", "cap_valuation", "ohlcv"],
         _make_eval(corr_vol=-0.10, corr_size=0.35, corr_liq=0.14, two_sided_turnover=0.055, rank_ic_1d=0.020, ir=1.18)),
        (52, "rejected", "w5_01_wc_dedup", "2026-12-27T11:26:00Z", expr_w5_01, ["fundamental", "cap_valuation", "ohlcv"],
         _make_eval(corr_vol=-0.11, corr_size=0.32, corr_liq=0.12, two_sided_turnover=0.052, rank_ic_1d=0.018, ir=1.05)),
        # W5-02 (p53): 1 Acc + 1 RejF
        (53, "accepted", "w5_02_gm_rd_acc", "2026-12-27T11:27:00Z", expr_w5_02, ["fundamental", "cap_valuation", "ohlcv"],
         _make_eval(corr_vol=-0.12, corr_size=0.38, corr_liq=0.15, two_sided_turnover=0.058, rank_ic_1d=0.021, ir=1.12)),
        (53, "rejected", "w5_02_gm_rd_rejf", "2026-12-27T11:28:00Z", expr_w5_02, ["fundamental", "cap_valuation", "ohlcv"],
         _make_eval(corr_vol=-0.14, corr_size=0.30, corr_liq=0.10, two_sided_turnover=0.062, rank_ic_1d=0.012, ir=0.60)),
        # W5-03 (p54): 1 Leg B 3D Acc
        (54, "accepted", "w5_03_relhigh_3d", "2026-12-27T11:29:00Z", expr_w5_03, ["benchmark", "flow_margin", "ohlcv", "cap_valuation"],
         _make_eval(corr_vol=-0.12, corr_size=0.33, corr_liq=0.11, two_sided_turnover=0.064, rank_ic_1d=0.019, ir=1.08)),
        # W5-04 (p55): 1 Leg B 3D Acc
        (55, "accepted", "w5_04_val_gov_3d", "2026-12-27T11:30:00Z", expr_w5_04, ["cap_valuation", "event", "ohlcv"],
         _make_eval(corr_vol=-0.14, corr_size=0.45, corr_liq=0.13, two_sided_turnover=0.042, rank_ic_1d=0.020, ir=1.15)),
        # W5-05 (p56): 2 Leg B 3D Acc (so Leg B total = 4 >= 3!)
        (56, "accepted", "w5_05_div_elg_3d_1", "2026-12-27T11:31:00Z", expr_w5_05, ["cap_valuation", "flow_margin", "ohlcv"],
         _make_eval(corr_vol=-0.11, corr_size=0.36, corr_liq=0.12, two_sided_turnover=0.056, rank_ic_1d=0.021, ir=1.24)),
        (56, "accepted", "w5_05_div_elg_3d_2", "2026-12-27T11:32:00Z", expr_w5_05, ["cap_valuation", "flow_margin", "ohlcv"],
         _make_eval(corr_vol=-0.09, corr_size=0.31, corr_liq=0.09, two_sided_turnover=0.060, rank_ic_1d=0.018, ir=1.02)),
        # W5-06 (p57): 1 Acc
        (57, "accepted", "w5_06_unlock_acc", "2026-12-27T11:33:00Z", expr_w5_06, ["event", "ohlcv", "cap_valuation"],
         _make_eval(corr_vol=-0.22, corr_size=0.42, corr_liq=0.14, two_sided_turnover=0.038, rank_ic_1d=0.019, ir=0.98)),
        # W5-07 (p58): 4 Acc (3 VoV+0.35x partial vol + 1 Pure VoV) + 2 RejF -> median cvol >= -0.20, cliq >= +0.10
        (58, "accepted", "w5_07_kurt_pvol_1", "2026-12-27T11:34:00Z", expr_w5_07_vov_partial, ["intraday", "ohlcv", "cap_valuation"],
         _make_eval(corr_vol=-0.12, corr_size=0.34, corr_liq=0.16, two_sided_turnover=0.061, rank_ic_1d=0.021, ir=1.10)),
        (58, "accepted", "w5_07_kurt_pvol_2", "2026-12-27T11:35:00Z", expr_w5_07_vov_partial, ["intraday", "ohlcv", "cap_valuation"],
         _make_eval(corr_vol=-0.15, corr_size=0.31, corr_liq=0.14, two_sided_turnover=0.065, rank_ic_1d=0.020, ir=1.04)),
        (58, "accepted", "w5_07_kurt_pvol_3", "2026-12-27T11:36:00Z", expr_w5_07_vov_partial, ["intraday", "ohlcv", "cap_valuation"],
         _make_eval(corr_vol=-0.17, corr_size=0.29, corr_liq=0.12, two_sided_turnover=0.058, rank_ic_1d=0.019, ir=0.96)),
        (58, "accepted", "w5_07_kurt_pure_vov", "2026-12-27T11:37:00Z", expr_w5_07_pure_vov, ["intraday", "ohlcv", "cap_valuation"],
         _make_eval(corr_vol=-0.28, corr_size=0.30, corr_liq=0.11, two_sided_turnover=0.062, rank_ic_1d=0.020, ir=0.92)),
        (58, "rejected", "w5_07_kurt_rejf_cliff", "2026-12-27T11:38:00Z", expr_w5_07_pure_vov, ["intraday", "ohlcv", "cap_valuation"],
         _make_eval(corr_vol=-0.32, corr_size=0.26, corr_liq=0.08, two_sided_turnover=0.105, rank_ic_1d=0.016, ir=0.45)),
        # W5-08 (p59): 1 Acc + 1 RejF
        (59, "accepted", "w5_08_lag1_acc", "2026-12-27T11:39:00Z", expr_w5_08, ["intraday", "ohlcv", "cap_valuation"],
         _make_eval(corr_vol=-0.08, corr_size=0.36, corr_liq=0.22, two_sided_turnover=0.059, rank_ic_1d=0.022, ir=1.14)),
        (59, "rejected", "w5_08_lag1_rejf", "2026-12-27T11:40:00Z", expr_w5_08, ["intraday", "ohlcv", "cap_valuation"],
         _make_eval(corr_vol=-0.10, corr_size=0.28, corr_liq=0.18, two_sided_turnover=0.066, rank_ic_1d=0.013, ir=0.65)),
    ]

    next_fid = W5.WAVE4_MAX_FACTOR_ID + 1  # 69624
    acc_by_pid: dict[int, int] = {pid: 0 for pid in range(52, 60)}
    for pid, status, name, created_at, expr_toml, fgroups, ev in factor_specs:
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
                    "description": f"{name} description",
                    "expr_toml": expr_toml,
                },
                "arena_ids": [4],
                "eval": ev,
            }
        )
        next_fid += 1

    wave5r2_llm_factor_count = len(factor_specs)  # 16
    wave5r2_llm_acc_count = sum(acc_by_pid.values())  # 12
    for pid, cnt in acc_by_pid.items():
        proposals[str(pid)]["job_progress"]["accepted_count"] = cnt

    # Optional concurrent GP Wave 1 factors (`source == "gp"`) interleaved in the exact same time/ID window,
    # deliberately carrying poisoned metrics/patterns to prove ZERO contamination in LLM audit!
    gp_factor_count = 0
    gp_acc_count = 0
    if include_concurrent_gp:
        poison_gp_expr = (
            'g = "safe_div(add(mf_buy_elg_amount, mf_sell_elg_amount), bench_amount)"\n'
            'output = "-(mul(mul(cs_rank(g), sqrt(cs_rank(circ_cap))), sqrt(cs_rank(amount))))"'
        )
        gp_specs = [
            ("accepted", "gp_w1_acc_1", "2026-12-27T11:25:15Z", -0.92, -0.50, -0.60, 0.14, 0.025, 1.40),
            ("accepted", "gp_w1_acc_2", "2026-12-27T11:34:15Z", -0.88, -0.45, -0.55, 0.13, 0.022, 1.30),
            ("rejected", "gp_w1_rej_1", "2026-12-27T11:29:15Z", -0.80, -0.30, -0.40, 0.12, 0.011, 0.20),
            ("rejected", "gp_w1_rej_2", "2026-12-27T11:35:15Z", -0.85, -0.35, -0.45, 0.11, 0.012, 0.15),
            ("rejected", "gp_w1_rej_3", "2026-12-27T11:39:15Z", -0.78, -0.25, -0.35, 0.10, 0.010, 0.10),
        ]
        for st, name, ts_str, cv, cs, cl, to, ic1, ir in gp_specs:
            if st == "accepted":
                gp_acc_count += 1
            arena4_factors.append(
                {
                    "factor": {
                        "id": next_fid,
                        "name": name,
                        "kind": "expr",
                        "source": "gp",
                        "source_model": None,
                        "status": st,
                        "discovery_end_date": "2024-12-31",
                        "arena_ids": [4],
                        "field_groups": ["intraday", "ohlcv", "flow_margin", "benchmark", "cap_valuation"],
                        "created_at": ts_str,
                        "updated_at": ts_str,
                        "description": "concurrent GP Wave 1 factor",
                        "expr_toml": poison_gp_expr,
                    },
                    "arena_ids": [4],
                    "eval": _make_eval(
                        corr_vol=cv,
                        corr_size=cs,
                        corr_liq=cl,
                        two_sided_turnover=to,
                        rank_ic_1d=ic1,
                        ir=ir,
                    ),
                }
            )
            next_fid += 1
        gp_factor_count = len(gp_specs)

    wave5r2_max_fid = next_fid - 1
    wave5r2_factor_count = wave5r2_llm_factor_count + gp_factor_count
    wave5r2_acc_count = wave5r2_llm_acc_count + gp_acc_count

    # Optional in-flight Wave 6 factors to verify clean cutoff isolation
    inflight_count = 0
    if include_inflight_wave6:
        for k in range(2):
            arena4_factors.append(
                {
                    "factor": {
                        "id": next_fid + k,
                        "name": f"inflight_w6_{k}",
                        "kind": "expr",
                        "source": "llm",
                        "source_model": "gpt-6.3-astra",
                        "status": "rejected",
                        "discovery_end_date": "2024-12-31",
                        "arena_ids": [4],
                        "field_groups": ["ohlcv"],
                        "created_at": "2026-12-27T12:15:00Z",
                        "updated_at": "2026-12-27T12:15:00Z",
                        "description": "inflight wave6 stub",
                        "expr_toml": 'output = "cs_rank(close)"',
                    },
                    "arena_ids": [4],
                    "eval": _make_eval(corr_vol=-0.2, corr_size=0.1, corr_liq=0.0, two_sided_turnover=0.05, rank_ic_1d=0.01, ir=0.3),
                }
            )
        inflight_count = 2

    # Wave 5r2 arena rejections (2 LLM items + optional 3 concurrent GP items)
    wave5r2_rejs = [
        {
            "candidate_id": W5.WAVE4_MAX_CANDIDATE_ID + 1,
            "origin": "llm",
            "reason": "quality_failed",
            "created_at": "2026-12-27T11:25:30Z",
            "source_model": "gpt-6.3-astra",
            "hypothesis": "working capital rejection",
            "expr_toml": expr_w5_01,
            "summary_json": json.dumps({"failures": ["weak_rank_ic", "low_portfolio_ir"]}),
        },
        {
            "candidate_id": W5.WAVE4_MAX_CANDIDATE_ID + 2,
            "origin": "llm",
            "reason": "too_correlated",
            "created_at": "2026-12-27T11:34:30Z",
            "source_model": "gpt-6.3-astra",
            "hypothesis": "kurtosis diffusion too correlated",
            "expr_toml": expr_w5_07_pure_vov,
            "summary_json": json.dumps({"failures": []}),
        },
    ]
    next_cid = W5.WAVE4_MAX_CANDIDATE_ID + 3
    if include_concurrent_gp:
        for k in range(3):
            wave5r2_rejs.append(
                {
                    "candidate_id": next_cid + k,
                    "origin": "gp",
                    "reason": "quality_failed",
                    "created_at": f"2026-12-27T11:3{k}:45Z",
                    "source_model": None,
                    "hypothesis": f"gp wave1 rejection {k}",
                    "expr_toml": 'output = "-(bench_amount)"',
                    "summary_json": json.dumps({"failures": ["weak_rank_ic", "high_turnover"]}),
                }
            )
        next_cid += 3
    arena4_rejections.extend(wave5r2_rejs)
    wave5r2_max_cid = next_cid - 1

    # Construct live watermark totals & arenas metadata
    total_new = 3282 + wave5r2_factor_count + inflight_count
    post_wm_expr = 20547 + total_new
    post_nm_expr = 66029 + total_new
    post_all_expr = post_nm_expr + 116
    post_nm_all = 66225 + total_new
    post_all_all = post_nm_all + 116

    arenas_list_items = []
    for a in wave4_snap["arenas"]:
        aid = a["arena_id"]
        if aid == 4:
            acc_tot = 128 + wave5r2_acc_count
            rej_tot = 3154 + (wave5r2_factor_count - wave5r2_acc_count) + inflight_count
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
                    "accepted_factor_count": acc_tot,
                    "rejected_factor_count": rej_tot,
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

    new_expr_meta_raw = [W5.extract_meta(it) for it in arena4_factors]
    latest_5_expr = sorted(new_expr_meta_raw, key=lambda m: m["id"], reverse=True)[:5]

    bundle = {
        "res": {
            "caps": {
                "build_id": "test-build",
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
            "latest_all": {"items": [{"factor": m} for m in latest_5_expr]},
            "a1_all": {"total": 45926},
            "a1_expr": {"total": 45926},
            "a2_all": {"total": 20545},
            "a2_expr": {"total": 20545},
            "a3_all": {"total": 186},
            "a3_expr": {"total": 186},
            "a4_expr": {"total": total_new},
        },
        "proposals": proposals,
        "task_meta": {str(pid): {"total_core_secs": 1200.0, "error_message": None} for pid in range(52, 60)},
        "arena4_factors_raw": arena4_factors,
        "arena4_rejections": arena4_rejections,
        "new_expr_meta_raw": new_expr_meta_raw,
        "latest_5_expr": latest_5_expr,
        "sentinels_post": copy.deepcopy(wave4_snap["arena1_only_watermark_sentinels_postrun"]),
    }
    return {
        "bundle": bundle,
        "timeline": [],
        "wave5r2_max_factor_id": wave5r2_max_fid,
        "wave5r2_max_candidate_id": wave5r2_max_cid,
    }


# ---------------------------------------------------------------------------
# 1. End-to-End Dry-Run Fixture & 7-Stage PR #256 Watermark Tests
# ---------------------------------------------------------------------------


def test_wave5r2_dry_run_fixture_end_to_end_and_7stage_watermark(tmp_path: Path) -> None:
    fixture = build_wave5r2_mock_fixture(include_inflight_wave6=True)
    fixture_path = tmp_path / "wave5r2_fixture.json"
    snap_out = tmp_path / "wave5r2_snapshot.json"
    audit_out = tmp_path / "wave5r2_audit.json"
    fixture_path.write_text(json.dumps(fixture), encoding="utf-8")

    rc = W5.main(
        [
            "--proposal-ids",
            "52,53,54,55,56,57,58,59",
            "--dry-run-fixture",
            str(fixture_path),
            "--write-snapshot",
            str(snap_out),
            "--out",
            str(audit_out),
        ]
    )
    assert rc == 0
    assert snap_out.exists()
    assert audit_out.exists()

    snap = json.loads(snap_out.read_text(encoding="utf-8"))
    report = json.loads(audit_out.read_text(encoding="utf-8"))

    # Recursive zero "eval" key hard guarantee
    assert W5.contains_forbidden_key(snap, "eval") is False
    assert snap["p1_checks"]["postrun_snapshot_zero_eval_keys"] is True
    assert all(snap["p1_checks"].values())
    assert all(snap["p2_checks"].values())

    # 7-stage watermark conservation + Wave 6+ isolation
    rec = snap["watermark_reconciliation"]
    assert rec["seven_stage_progression"] == [20547, 20554, 21117, 21981, 22715, 23829, 23845]
    assert rec["new_arena4_wave5r2_expr"] == 16
    assert rec["new_arena4_inflight_wave6_plus_expr"] == 2
    assert rec["post_snapshot_compliant_expr"] == 23847
    assert rec["rehit_historical_count"] == 0
    assert rec["closure_exact"] is True

    # Exact attribution closure & F-6 / F-7 verdicts
    assert report["summary"]["attribution_accepted_exact_all_routes"] is True
    assert report["summary"]["wave5r2_accepted_total"] == 12
    assert report["summary"]["wave5r2_5gate_dedup_rejf_count"] == 1
    assert report["wave5r2_hypotheses"]["F6"]["pillar_2_auto_flip"]["pass_eval"] is True
    assert report["wave5r2_hypotheses"]["F6"]["pillar_3_leg_b_3d"]["leg_b_strict_3d_native_pos_count"] == 4
    assert report["wave5r2_hypotheses"]["F6"]["pillar_3_leg_b_3d"]["pass"] is True
    assert report["wave5r2_hypotheses"]["F7"]["verdict"] == "PASS"
    assert report["wave5r2_hypotheses"]["F7"]["w5_07_cvol_acc_ge_neg0_20"] is True
    assert report["wave5r2_hypotheses"]["F7"]["w5_07_accepted_ge_4"] is True
    assert report["wave5r2_hypotheses"]["F7"]["w5_07_cliq_acc_ge_0_10"] is True
    assert report["wave5r2_hypotheses"]["F7"]["w5_07_detail"]["subsets"]["vov_plus_partial_vol"]["accepted_count"] == 3
    assert report["wave5r2_hypotheses"]["F7"]["w5_07_detail"]["subsets"]["pure_vov"]["accepted_count"] == 1
    assert report["wave5r2_hypotheses"]["F7"]["w5_08_detail"]["bench_amount_violation_count"] == 0
    assert report["wave5r2_hypotheses"]["F7"]["w5_08_detail"]["lag1_adoption_count"] == 2


def test_wave5r2_zero_eval_guard_blocks_contaminated_snapshot(tmp_path: Path) -> None:
    contaminated = {"ok": True, "nested": [{"eval": {"ir": 1.2}}]}
    with pytest.raises(RuntimeError, match="eval"):
        W5.write_audit_snapshot_checked(contaminated, tmp_path / "bad.json")
    assert not (tmp_path / "bad.json").exists()


def test_wave5r2_mixed_llm_and_gp_strict_segregation_and_watermark_closure(tmp_path: Path) -> None:
    """Assert ZERO GP contamination in LLM metrics/F-6/F-7 AND exact PR #256 llm+gp watermark closure."""
    fixture = build_wave5r2_mock_fixture(include_inflight_wave6=False, include_concurrent_gp=True)
    fixture_path = tmp_path / "wave5r2_mixed_gp_fixture.json"
    snap_out = tmp_path / "wave5r2_mixed_gp_snapshot.json"
    audit_out = tmp_path / "wave5r2_mixed_gp_audit.json"
    fixture_path.write_text(json.dumps(fixture), encoding="utf-8")

    rc = W5.main(
        [
            "--proposal-ids",
            "52,53,54,55,56,57,58,59",
            "--dry-run-fixture",
            str(fixture_path),
            "--write-snapshot",
            str(snap_out),
            "--out",
            str(audit_out),
        ]
    )
    assert rc == 0
    snap = json.loads(snap_out.read_text(encoding="utf-8"))
    report = json.loads(audit_out.read_text(encoding="utf-8"))

    # 1. PR #256 7-stage watermark accounts for BOTH llm + gp (16 + 5 = 21 -> 23,850)
    assert W5.contains_forbidden_key(snap, "eval") is False
    assert all(snap["p1_checks"].values())
    assert all(snap["p2_checks"].values())
    rec = snap["watermark_reconciliation"]
    assert rec["seven_stage_progression"] == [20547, 20554, 21117, 21981, 22715, 23829, 23850]
    assert rec["delta_compliant_vs_wave4"] == 21
    assert rec["llm_new_expr"] == 16
    assert rec["gp_new_expr"] == 5
    assert rec["new_arena4_wave5r2_llm_expr"] == 16
    assert rec["new_arena4_wave5r2_gp_expr"] == 5
    assert rec["delta_compliant_vs_wave4"] == rec["llm_new_expr"] + rec["gp_new_expr"]
    assert rec["rehit_historical_count"] == 0
    assert rec["closure_exact"] is True

    # Rejections summary explicitly splits llm vs gp
    rej_sum = snap["arena4_rejections_summary"]
    assert rej_sum["wave5r2_count"] == 5
    assert rej_sum["wave5r2_llm_count"] == 2
    assert rej_sum["wave5r2_gp_count"] == 3
    assert rej_sum["wave5r2_other_origin_count"] == 0

    # 2. LLM metrics, attribution, anti-flip & F-6/F-7 have ZERO GP contamination!
    assert report["summary"]["zero_gp_contamination_in_llm_audit"] is True
    assert report["summary"]["attribution_accepted_exact_all_routes"] is True
    assert report["summary"]["wave5r2_evaluated_total"] == 16
    assert report["summary"]["wave5r2_accepted_total"] == 12
    assert report["summary"]["wave5r2_arena_rejections_total"] == 2
    assert report["summary"]["wave5r2_excluded_gp_factors_total"] == 5
    assert report["summary"]["wave5r2_excluded_gp_rejections_total"] == 3
    assert report["attribution_meta"]["excluded_gp_factor_count"] == 5
    assert report["attribution_meta"]["excluded_gp_rejection_count"] == 3

    # Poisoned GP expressions (auto-flip, bench_amount, buy+sell, double mult) MUST NOT leak into LLM counts!
    assert report["summary"]["wave5r2_eval_auto_flip_rate"] == 0.0
    af = report["wave5r2_hypotheses"]["F6"]["pillar_2_auto_flip"]["antiflip_compliance"]
    assert af["undirected_gross_flow_count"] == 0
    assert af["double_cap_amount_mult_count"] == 0
    assert af["bench_amount_count_all"] == 0
    assert report["wave5r2_hypotheses"]["F7"]["verdict"] == "PASS"
    assert report["wave5r2_hypotheses"]["F7"]["w5_07_cvol_acc_ge_neg0_20"] is True
    assert all(r["name"].startswith("w5_") for r in report["all_wave5r2_accepted"])

    # 3. Negative guard: GP factor with OOS discovery_end_date > 2024-12-31 MUST fail PR256 P1!
    bad_fixture = copy.deepcopy(fixture)
    for it in bad_fixture["bundle"]["arena4_factors_raw"]:
        if it["factor"]["source"] == "gp":
            it["factor"]["discovery_end_date"] = "2025-06-30"
            break
    for m in bad_fixture["bundle"]["new_expr_meta_raw"]:
        if m["source"] == "gp":
            m["discovery_end_date"] = "2025-06-30"
            break
    bad_path = tmp_path / "bad_gp_oos.json"
    bad_path.write_text(json.dumps(bad_fixture), encoding="utf-8")
    bad_rc = W5.main(["--proposal-ids", "52,53,54,55,56,57,58,59", "--dry-run-fixture", str(bad_path)])
    assert bad_rc == 1


# ---------------------------------------------------------------------------
# 2. Anti-Flip, F-4, F9 Capped Discount & Leg C Subset Classifier Tests
# ---------------------------------------------------------------------------


def test_antiflip_compliance_classifiers() -> None:
    clean = (
        'net = "safe_div(sub(mf_buy_elg_amount, mf_sell_elg_amount), amount)"\n'
        'core = "cs_ind_neutralize_industry(ts_decay_linear(cs_rank(net), 16))"\n'
        'output = "mul(core, add(0.5, mul(0.5, sqrt(cs_rank(circ_cap)))))"'
    )
    res_clean = W5.analyze_wave5r2_antiflip_compliance(clean)
    assert res_clean["uses_w4_01_single_multiplier"] is True
    assert res_clean["uses_single_cap_multiplier"] is True
    assert res_clean["has_undirected_gross_flow"] is False
    assert res_clean["has_double_cap_amount_multiplier"] is False
    assert res_clean["uses_bench_amount"] is False

    gross_and_double = (
        'gross = "safe_div(add(mf_buy_elg_amount, mf_sell_elg_amount), bench_amount)"\n'
        'output = "mul(mul(cs_rank(gross), sqrt(cs_rank(circ_cap))), sqrt(cs_rank(amount)))"'
    )
    res_bad = W5.analyze_wave5r2_antiflip_compliance(gross_and_double)
    assert res_bad["has_undirected_gross_flow"] is True
    assert res_bad["has_double_cap_amount_multiplier"] is True
    assert res_bad["uses_bench_amount"] is True


def test_calibrated_f4_lag_structure_classifier() -> None:
    compliant = (
        'base = "ts_mean(safe_div(fin_ocf_ttm, fin_revenue_ttm), 90)"\n'
        'core = "cs_ind_neutralize_industry(ts_decay_linear(cs_rank(base), 18))"\n'
        'output = "mul(core, add(0.5, mul(0.5, sqrt(cs_rank(circ_cap)))))"'
    )
    res_ok = W5.analyze_calibrated_f4_lag_structure(compliant)
    assert res_ok["has_upstream_40_120_anchor"] is True
    assert res_ok["has_post_signal_21_60_ts_mean_violation"] is False
    assert res_ok["terminal_smooth_op"] == "ts_decay_linear"
    assert res_ok["terminal_smooth_window"] == 18
    assert res_ok["terminal_is_14_22_decay"] is True

    stacked_bad = (
        'core = "cs_ind_neutralize_industry(cs_rank(safe_div(fin_ocf_ttm, fin_revenue_ttm)))"\n'
        'slow = "ts_mean(core, 40)"\n'
        'output = "ts_decay_linear(slow, 16)"'
    )
    res_bad = W5.analyze_calibrated_f4_lag_structure(stacked_bad)
    assert res_bad["has_post_signal_21_60_ts_mean_violation"] is True


def test_w5_02_f9_capped_soft_discount_classifier() -> None:
    good_25 = (
        'low_px = "sub(1.0, cs_rank(log1p(to_raw_number(raw_close))))"\n'
        'pen = "clip(mul(low_px, where(lt(fin_profit_dedt_ttm, 0.0), 1.0, 0.0)), 0.0, 0.25)"\n'
        'output = "mul(cs_rank(fin_gross_margin), sub(1.0, pen))"'
    )
    r_good = W5.analyze_f9_capped_soft_discount(good_25)
    assert r_good["uses_raw_close"] is True
    assert r_good["has_hard_truncation_violation"] is False
    assert r_good["cap_le_0_25"] is True
    assert r_good["cap_le_0_30"] is True
    assert r_good["exceeds_0_30_violation"] is False

    over_85 = (
        'low_px = "sub(1.0, cs_rank(log1p(to_raw_number(raw_close))))"\n'
        'pen = "clip(mul(low_px, where(lt(fin_profit_dedt_ttm, 0.0), 1.0, 0.0)), 0.0, 0.85)"\n'
        'output = "mul(cs_rank(fin_gross_margin), sub(1.0, pen))"'
    )
    r_over = W5.analyze_f9_capped_soft_discount(over_85)
    assert r_over["exceeds_0_30_violation"] is True
    assert r_over["max_discount_cap"] == 0.85

    hard_cut = 'output = "where(lt(raw_close, 2.0), 0.0, cs_rank(fin_gross_margin))"'
    r_hard = W5.analyze_f9_capped_soft_discount(hard_cut)
    assert r_hard["has_hard_truncation_violation"] is True


def test_w5_slot_resolution_and_3d_5gate_thresholds() -> None:
    for slot, spec in W5.WAVE5R2_SLOT_SPECS.items():
        assert W5.resolve_wave5r2_slot({"title": spec["title"]}) == slot

    assert W5.is_3d_w5_pass(-0.15, 0.25, 0.08) is True
    assert W5.is_3d_w5_pass(-0.15, 0.25, 0.0799) is False  # tightened vs W4's 0.05
    assert W5.is_3d_w4_compat_pass(-0.15, 0.25, 0.06) is True
    assert W5.is_3d_w5_pass(-0.16, 0.30, 0.15) is False

    dedup_row = {
        "status": "rejected",
        "ir": 0.85,
        "fitness": 0.35,
        "rank_ic_1d": 0.016,
        "margin_bps": 12.0,
        "coverage": 0.80,
    }
    assert W5.is_5gate_dedup_rejf(dedup_row) is True
    assert W5.is_5gate_dedup_rejf({**dedup_row, "rank_ic_1d": 0.014}) is False


def test_wave5r2_vov_forms_and_fill_nan_regbeta_detection() -> None:
    w507_vov_pvol = (
        'vol = "log1p(id_vol)"\n'
        'diffuse = "safe_div(vol, add(1, log1p(abs(id_kurt))))"\n'
        'core = "sub(cs_rank(diffuse), cs_rank(ts_std(vol, 36)))"\n'
        'risk = "sub(cs_rank(vol), 0.5)"\n'
        'beta = "fill_nan(ts_regbeta_if(core, risk, gt(volume, 0), 36), 0)"\n'
        'clean = "sub(core, mul(0.35, mul(beta, risk)))"\n'
        'output = "ts_decay_linear(cs_ind_neutralize_industry(clean), 20)"'
    )
    vc1 = W5.analyze_wave5r2_vol_compliance(w507_vov_pvol)
    sub1 = W5.analyze_vov_and_partial_vol_subset(w507_vov_pvol, vc1)
    assert vc1["has_regbeta_partial_dim_exact"] is True
    assert vc1["has_regbeta_wrong_dim"] is False
    assert vc1["has_vov_cancel"] is True
    assert sub1["subset"] == "vov_plus_partial_vol"
    assert sub1["uses_lightweight_035_weight"] is True

    w508_ratio_vov = (
        'logged = "log1p(id_vol)"\n'
        'cross = "ts_mean(mul(logged, ts_delay(logged, 1)), 25)"\n'
        'energy = "ts_mean(mul(logged, logged), 25)"\n'
        'persistence = "safe_div(cross, energy)"\n'
        'dispersion = "safe_div(ts_std(logged, 25), ts_mean(logged, 25))"\n'
        'quality = "safe_div(persistence, add(1, dispersion))"\n'
        'output = "ts_decay_linear(cs_ind_neutralize_industry(quality), 18)"'
    )
    vc2 = W5.analyze_wave5r2_vol_compliance(w508_ratio_vov)
    sub2 = W5.analyze_vov_and_partial_vol_subset(w508_ratio_vov, vc2)
    assert vc2["has_vov_cancel"] is True
    assert sub2["subset"] == "pure_vov"
    assert sub2["uses_lag1_cont_var"] is True
