"""100% offline deterministic unit tests for Offline-13 CSI 800 (Arena 5) forensics.

Zero network, zero `qsuite`, zero `qworker`, and zero `scratch/` dependencies.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "forensics_csi800_arena5_wave1.py"
DOC_PATH = REPO_ROOT / "docs" / "experiments" / "v2-m2-csi800-arena5-wave1-forensics-and-5d-calibration.md"


def _load_forensics_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("forensics_csi800_arena5_wave1", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MOD = _load_forensics_module()


def _make_item(
    fid: int,
    name: str,
    status: str,
    field_groups: list[str],
    expr_toml: str,
    *,
    ir: float = 0.90,
    fitness: float = 0.45,
    monotonicity: float = 0.90,
    coverage: float = 0.95,
    rank_ic_1d: float = 0.011,
    rank_ic_5d: float = 0.022,
    rank_ic_ir_5d: float = 0.35,
    rank_ic_20d: float = 0.035,
    margin_bps: float = 30.0,
    two_sided_turnover: float = 0.032,
    rank_autocorr_1d: float = 0.999,
    top5_ann_excess_5d: float = 0.045,
    top10_ann_excess_5d: float = 0.032,
    top10_ann_excess_20d: float = 0.040,
    corr_vol: float = -0.15,
    corr_size: float = 0.12,
    corr_liq: float = 0.02,
    calmar: float = 0.60,
    max_drawdown: float = 0.05,
    status_note: str | None = None,
    arena_ids: list[int] | None = None,
    discovery_end_date: str = "2024-12-31",
    universe: str = "000906.SH",
) -> dict[str, Any]:
    return {
        "arena_ids": [5] if arena_ids is None else arena_ids,
        "segment_history": [],
        "factor": {
            "id": fid,
            "name": name,
            "status": status,
            "status_note": status_note,
            "field_groups": field_groups,
            "discovery_end_date": discovery_end_date,
            "expr_toml": expr_toml,
            "description": name.replace("_", " "),
        },
        "eval": {
            "universe": universe,
            "ir": ir,
            "fitness": fitness,
            "monotonicity": monotonicity,
            "coverage": coverage,
            "rank_ic_1d": rank_ic_1d,
            "rank_ic_5d": rank_ic_5d,
            "rank_ic_ir_5d": rank_ic_ir_5d,
            "rank_ic_20d": rank_ic_20d,
            "margin_bps": margin_bps,
            "two_sided_turnover": two_sided_turnover,
            "rank_autocorr_1d": rank_autocorr_1d,
            "top5_ann_excess_5d": top5_ann_excess_5d,
            "top10_ann_excess_5d": top10_ann_excess_5d,
            "top10_ann_excess_20d": top10_ann_excess_20d,
            "corr_vol": corr_vol,
            "corr_size": corr_size,
            "corr_liq": corr_liq,
            "calmar": calmar,
            "max_drawdown": max_drawdown,
            "ts_metrics_json": None,
        },
    }


def _study24_payload(*, seq: int = 1, unlocked_at: str | None = None) -> dict[str, Any]:
    return {
        "study": {
            "id": 24,
            "current_segment_seq": seq,
            "segments": [
                {"seq": 1, "unlocked_at": "2026-12-26T13:40:44Z"},
                {"seq": 2, "unlocked_at": unlocked_at},
            ],
        },
        "total_factor_count": 1400,
        "evaluated_expr_count": 1258,
        "active_task_counts": {},
    }


def _synthetic_items() -> list[dict[str, Any]]:
    return [
        # Accepted Parent B event gem (passes 1d + 5d + Arena 6)
        _make_item(
            71189,
            "dividend_overnight_dislocation",
            "accepted",
            ["ohlcv", "benchmark", "industry", "cap_valuation", "event"],
            "[params]\nsmooth = 20\n[steps]\na = 'min(dv_ratio, dv_ttm)'\n"
            "b = 'evt_holder_num_chg'\noutput = 'ts_decay_linear(cs_ind_neutralize_industry(a), smooth)'",
            ir=0.97,
            rank_ic_1d=0.017,
            rank_ic_5d=0.030,
            rank_ic_ir_5d=0.45,
            margin_bps=35.0,
            two_sided_turnover=0.035,
            top5_ann_excess_5d=0.044,
            corr_vol=-0.23,
            calmar=0.60,
        ),
        # Rejected Parent A gem (killed ONLY by 1d IC < 0.015; ic5=0.0081 so tests G1 vs b9279fc)
        _make_item(
            71493,
            "release_supplier_independent_turnover",
            "rejected",
            ["industry", "cap_valuation", "fundamental"],
            "[params]\nsmooth = 19\n[steps]\na = 'safe_div(fin_ocf_ttm, cap)'\n"
            "b = 'safe_div(fin_money_cap, fin_cur_liab)'\n"
            "c = 'sqrt(mul(a, b))'\noutput = 'ts_decay_linear(cs_ind_neutralize_industry(c), smooth)'",
            ir=1.31,
            rank_ic_1d=0.0043,
            rank_ic_5d=0.0081,
            rank_ic_ir_5d=0.223,
            margin_bps=42.7,
            two_sided_turnover=0.0264,
            top5_ann_excess_5d=0.0428,
            corr_vol=-0.009,
            calmar=0.686,
        ),
        # Rejected Parent B G2 gem (Top5 >= 5%, passes b9279fc & Arena 6)
        _make_item(
            71657,
            "unlock_pressure_price_resilience",
            "rejected",
            ["ohlcv", "industry", "cap_valuation", "event"],
            "[params]\nsmooth = 20\n[steps]\na = 'evt_float_ratio_30d'\n"
            "b = 'safe_div(a, add(1, abs(a)))'\noutput = 'ts_decay_linear(cs_ind_neutralize_industry(b), smooth)'",
            ir=1.03,
            rank_ic_1d=0.0133,
            rank_ic_5d=0.0242,
            rank_ic_ir_5d=0.411,
            margin_bps=41.5,
            two_sided_turnover=0.0306,
            top5_ann_excess_5d=0.0656,
            corr_vol=-0.154,
            calmar=0.686,
        ),
        # Rejected Parent C dup clone of #70931
        _make_item(
            71603,
            "execution_disagreement_resolution",
            "rejected",
            ["ohlcv", "industry", "intraday"],
            "[params]\nsmooth = 20\n[steps]\na = 'id_smart_vwap_ratio'\n"
            "v = 'ts_std(log1p(id_vol), 90)'\noutput = 'ts_decay_linear(safe_div(a, v), smooth)'",
            ir=0.86,
            rank_ic_1d=0.0187,
            rank_ic_5d=0.0302,
            rank_ic_ir_5d=0.417,
            margin_bps=34.2,
            two_sided_turnover=0.0314,
            top5_ann_excess_5d=0.0425,
            corr_vol=-0.277,
            calmar=0.528,
            status_note="dup of #70931 (corr=0.879)",
        ),
        # Sparse regime mask trap (ac1d = 0.2343, fake high margin_bps)
        _make_item(
            71956,
            "benchmark_intraday_drawdown_absorption",
            "rejected",
            ["ohlcv", "benchmark", "industry", "intraday"],
            "[params]\nsmooth = 20\n[steps]\na = 'where(lt(bench_close, bench_open), id_smart_vwap_ratio, 0)'\n"
            "output = 'ts_decay_linear(cs_ind_neutralize_industry(a), smooth)'",
            ir=0.822,
            fitness=0.263,
            rank_ic_1d=0.0060,
            rank_ic_5d=0.0098,
            rank_ic_ir_5d=0.243,
            margin_bps=90.9,
            two_sided_turnover=0.0058,
            rank_autocorr_1d=0.2343,
            top5_ann_excess_5d=0.0071,
            corr_vol=-0.356,
        ),
        # High-turnover factor between 0.10 and 0.25 (passes b9279fc max_2sTO=0.25, blocked by Arena 6 max_2sTO=0.10)
        _make_item(
            71800,
            "fast_flow_over_cliff",
            "rejected",
            ["ohlcv", "industry", "flow_margin"],
            "[params]\nsmooth = 14\n[steps]\na = 'mf_main_net_amount'\n"
            "output = 'ts_decay_linear(cs_ind_neutralize_industry(a), smooth)'",
            ir=0.35,
            fitness=0.10,
            rank_ic_1d=0.016,
            rank_ic_5d=0.018,
            rank_ic_ir_5d=0.28,
            margin_bps=16.0,
            two_sided_turnover=0.14,
            top5_ann_excess_5d=0.002,
            corr_vol=-0.20,
        ),
        # neg-IR noise factor with margin_bps slightly > 0 (+0.20)
        _make_item(
            71019,
            "relative_trough_recovery_speed",
            "rejected",
            ["ohlcv", "benchmark", "industry"],
            "[params]\nsmooth = 18\n[steps]\na = 'safe_div(vwap, bench_close)'\n"
            "output = '-(ts_decay_linear(cs_ind_neutralize_industry(a), smooth))'",
            ir=-1.28,
            fitness=-0.50,
            monotonicity=0.30,
            rank_ic_1d=0.0154,
            rank_ic_5d=0.0209,
            rank_ic_ir_5d=0.30,
            margin_bps=0.20,
            two_sided_turnover=0.107,
            top5_ann_excess_5d=-0.04,
            corr_vol=-0.41,
            calmar=-0.20,
        ),
        # Slow flow winner (< 0.04)
        _make_item(
            71627,
            "dividend_book_stress_margin",
            "accepted",
            ["ohlcv", "benchmark", "industry", "cap_valuation", "flow_margin"],
            "[params]\nsmooth = 20\n[steps]\na = 'mf_main_net_amount'\n"
            "output = 'ts_decay_linear(cs_ind_neutralize_industry(a), smooth)'",
            ir=0.856,
            fitness=0.413,
            rank_ic_1d=0.0192,
            rank_ic_5d=0.0285,
            rank_ic_ir_5d=0.345,
            margin_bps=41.0,
            two_sided_turnover=0.0293,
            top5_ann_excess_5d=0.0461,
            corr_vol=-0.238,
            calmar=0.488,
        ),
    ]


def test_blind_guard_and_forbidden_eval_keys() -> None:
    assert MOD.assert_study24_seg2_locked(_study24_payload())["seg2_locked"] is True
    with pytest.raises(ValueError, match="UNLOCKED"):
        MOD.assert_study24_seg2_locked(_study24_payload(unlocked_at="2026-12-27T15:00:00Z"))
    with pytest.raises(ValueError, match="current_segment_seq"):
        MOD.assert_study24_seg2_locked(_study24_payload(seq=2))

    clean_items = _synthetic_items()
    MOD.assert_no_arena1_contamination(clean_items)

    with pytest.raises(ValueError, match="Arena 1"):
        MOD.assert_no_arena1_contamination([_make_item(1, "bad", "rejected", ["ohlcv"], "x", arena_ids=[1, 5])])
    with pytest.raises(ValueError, match="Watermark"):
        MOD.assert_no_arena1_contamination(
            [_make_item(2, "bad", "rejected", ["ohlcv"], "x", discovery_end_date="2025-06-30")]
        )
    with pytest.raises(ValueError, match="Universe"):
        MOD.assert_no_arena1_contamination(
            [_make_item(3, "bad", "rejected", ["ohlcv"], "x", universe="all-stock")]
        )

    assert MOD.contains_forbidden_keys({"a": [{"b": 1}]}, ("eval", "evals")) is False
    assert MOD.contains_forbidden_keys({"eval": {}}, ("eval", "evals")) is True
    assert MOD.contains_forbidden_keys({"a": [{"evals": []}]}, ("eval", "evals")) is True


def test_1d_failure_funnel_and_margin_bps_gap() -> None:
    items = _synthetic_items()
    rejections = [
        {"reason": "quality_failed", "summary_json": '{"failures":["weak_rank_ic","low_portfolio_ir"]}'},
        {"reason": "too_correlated", "summary_json": '{"conflict_id":70931,"corr":0.966}'},
    ]
    funnel = MOD.compute_1d_failure_funnel(items, rejections)
    assert funnel["factor_total"] == 8
    assert funnel["accepted_total"] == 2
    assert funnel["rejected_total"] == 6
    assert funnel["gate_checks"]["status_note_corr_dedup"]["all"] == 1
    assert funnel["gate_checks"]["auto_flip_neg_expr"]["all"] == 1
    assert funnel["gate_checks"]["rank_autocorr_1d_lt_080"]["all"] == 1
    assert funnel["arena_rejections"]["by_reason"] == {"quality_failed": 1, "too_correlated": 1}
    assert funnel["arena_rejections"]["too_correlated_by_conflict_id"] == {"70931": 1}

    gap = MOD.compute_margin_bps_gap(items)
    assert gap["ir_bands"]["neg_ir_lt_0"]["mbps_max"] == 0.2
    assert gap["gem_tier_profiles"]["G2_ir80_t5_5_vol28"]["n"] == 1
    assert gap["gem_tier_profiles"]["G1_ir80_t5_4_vol28"]["n"] == 5


def test_5d_gate_packages_b9279fc_vs_arena6_and_plateau() -> None:
    items = _synthetic_items()
    b9 = MOD.evaluate_5d_package(items, MOD.B9279FC_PACKAGE)
    a6 = MOD.evaluate_5d_package(items, MOD.ARENA6_RECOMMENDED_PACKAGE)

    assert b9["neg_ir_leaks"] == 0
    assert b9["neg_ir_interception_pct"] == 100.0
    assert a6["neg_ir_leaks"] == 0
    assert a6["neg_ir_interception_pct"] == 100.0

    # F#71800 (2sTO=0.14) passes b9279fc (max 0.25) but is blocked by Arena 6 (max 0.10)
    assert b9["n5_only"] == a6["n5_only"] + 1
    # Sparse mask F#71956 (ac1d=0.2343) is blocked by both
    assert a6["min_ac1d_among_n5"] >= 0.80
    # F#71493 (ic5=0.0081) is missed by 0.009 so G1 recall = 4/5, G2 recall = 1/1
    assert a6["gem_recalls"]["G1_ir80_t5_4_vol28"]["hits"] == 4
    assert a6["gem_recalls"]["G1_ir80_t5_4_vol28"]["total"] == 5
    assert a6["gem_recalls"]["G2_ir80_t5_5_vol28"]["hits"] == 1

    sweep = MOD.sweep_5d_grid_and_plateau(items)
    a6_entry = next(r for r in sweep["reference_packages"] if r["name"] == "arena6_recommended")
    assert a6_entry["plateau_1step"]["available"] is True
    assert a6_entry["plateau_1step"]["max_neg_ir_leaks"] == 0


def test_turnover_cliff_and_parent_disjoint_attribution() -> None:
    items = _synthetic_items()
    curves = MOD.compute_turnover_curves(items)
    assert curves["count_2sto_ge_005"] == 2
    flow_map = {r["band"]: r for r in curves["flow_conditioned_by_2sto"]}
    assert flow_map["<0.04"]["ir_ge_080"] == 1
    assert flow_map[">=0.06"]["ir_ge_080"] == 0

    assert MOD.classify_parent_leg(["fundamental", "cap_valuation"]) == "Parent_A_fund"
    assert MOD.classify_parent_leg(["flow_margin", "event", "benchmark"]) == "Parent_B_flow_evt_bench"
    assert MOD.classify_parent_leg(["intraday", "ohlcv"]) == "Parent_C_intraday"
    assert MOD.classify_parent_leg(["fundamental", "intraday"]) == "MIXED_fund_and_id"

    # Check deterministic attribution across all 8 routes 60..67
    route_cases = [
        (["fundamental", "cap_valuation"], "a = 'fin_ocf_ttm'\nb = 'fin_money_cap'", 60),
        (["fundamental", "cap_valuation"], "a = 'fin_gross_margin'\nb = 'fin_cur_assets'", 61),
        (["fundamental", "event"], "a = 'evt_forecast_pchg'\nb = 'fin_roe_dt'", 62),
        (["flow_margin", "ohlcv"], "a = 'mf_buy_elg_amount'", 63),
        (["benchmark", "ohlcv", "flow_margin"], "a = 'bench_close'\nb = 'mf_main_net_amount'", 64),
        (["event", "cap_valuation", "ohlcv"], "a = 'evt_holder_num_chg'\nb = 'dv_ratio'", 65),
        (["intraday", "ohlcv"], "a = 'id_smart_vwap_ratio'", 66),
        (["intraday", "ohlcv"], "a = 'id_down_vol_share'\nb = 'id_path_efficiency'", 67),
    ]
    for fgs, expr, expected_pid in route_cases:
        item = _make_item(90000 + expected_pid, "sample", "rejected", fgs, expr)
        assert MOD.attribute_route(item) == expected_pid


def test_ast_motif_and_trap_detectors() -> None:
    assert MOD.is_auto_negated('output = "-(ts_decay_linear(x, 20))"') is True
    assert MOD.is_auto_negated('output = "ts_decay_linear(x, 20)"') is False
    assert MOD.extract_smooth_window("[params]\nsmooth = 24\n[steps]\na = 'x'") == 24
    assert MOD.extract_smooth_window("output = 'ts_decay_linear(x, 18)'") == 18

    expr_win = (
        "a = 'evt_float_ratio_30d'\n"
        "b = 'evt_holder_net_ratio_60d'\n"
        "c = 'safe_div(fin_money_cap, fin_cur_liab)'\n"
        "d = 'safe_div(c, add(1, abs(c)))'\n"
        "e = 'neg(ts_mean(turnover_rate_f, 20))'\n"
        "f = 'id_ret_last30m'"
    )
    motifs_win = set(MOD.detect_csi800_motifs(expr_win))
    assert {
        "evt_float_ratio_30d",
        "evt_holder_net_ratio_60d",
        "cash_debt_shield",
        "soft_rational_squash",
        "neg_or_inv_turnover_rate",
        "id_ret_last30m",
    }.issubset(motifs_win)

    expr_trap = (
        "a = 'id_down_vol_share'\n"
        "b = 'mul(a, turnover_rate_f)'\n"
        "beta = 'ts_regbeta_if(a, vol, ok, 40)'\n"
        "output = 'sub(a, mul(0.35, mul(beta, vol)))'"
    )
    motifs_trap = set(MOD.detect_csi800_motifs(expr_trap))
    assert {"id_down_vol_share", "mul_amount_or_turnover", "partial_regbeta_matched"}.issubset(motifs_trap)


def test_end_to_end_run_forensics_sanitized_no_eval_keys() -> None:
    raw_dump = {
        "study24_pre": _study24_payload(),
        "study24_post": _study24_payload(),
        "cn_a_fields_by_group": {"fundamental": ["fin_profit_dedt_ttm", "fin_ocf_ttm"]},
        "proposals": [
            {
                "id": pid,
                "job_id": 3448 + idx,
                "title": f"csi800_w1_0{idx + 1}",
                "topic": "fin_net_profit_dedt_ttm" if pid == 62 else "clean",
                "guidance_notes": "fin_op_profit_ttm" if pid == 61 else "clean",
                "preferred_field_groups": ["ohlcv"],
                "effective_max_two_sided_turnover": 0.15,
                "job_progress": {
                    "generated_candidates": 10,
                    "rounds_completed": 2,
                    "stop_reason": "max_candidates_reached",
                    "accepted_count": 1 if pid in (64, 65) else 0,
                },
            }
            for idx, pid in enumerate(range(60, 68))
        ],
        "factors": _synthetic_items(),
        "rejections": [
            {
                "expr_toml": "a = 'fin_ocf_ttm'",
                "reason": "quality_failed",
                "summary_json": '{"failures":["weak_rank_ic"]}',
            }
        ],
    }
    summary = MOD.run_forensics(raw_dump)
    assert MOD.contains_forbidden_keys(summary, ("eval", "evals")) is False
    assert summary["module_b_parents_and_routes"]["mixed_parent_count"] == 0
    assert summary["module_b_prompt_field_audit"]["unknown_by_proposal"] == {
        "61": ["fin_op_profit_ttm"],
        "62": ["fin_net_profit_dedt_ttm"],
    }


def test_experiment_doc_guardrails_and_wave2_blueprint_integrity() -> None:
    text = DOC_PATH.read_text(encoding="utf-8")
    assert "DO NOT EXECUTE UNTIL `PR #271` DEPLOYS" in text
    assert '"eval": {' not in text
    assert '"eval": [' not in text
    assert '"evals": {' not in text
    assert '"evals": [' not in text

    bash_blocks = re.findall(r"```bash\n(.*?)```", text, re.DOTALL)
    assert len(bash_blocks) == 1, "Expected exactly one Wave 2 CLI blueprint bash block"
    cli_block = bash_blocks[0]
    assert cli_block.count("--arena <ARENA_6_ID>") == 8
    for idx in range(1, 9):
        assert f"csi800_w2_0{idx}_" in cli_block
    assert "fin_op_profit_ttm" not in cli_block
    assert "fin_net_profit_dedt_ttm" not in cli_block
