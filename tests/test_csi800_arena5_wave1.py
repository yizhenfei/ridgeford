"""100% offline deterministic unit tests for `scripts/audit_csi800_arena5_wave1.py`.

Zero `qworker`, zero `qsuite`, zero network calls.
Validates:
1. End-to-end `--dry-run-fixture` 8-route (`60..67`) attribution + exact accepted closure
   + PR #256 8-stage watermark conservation (`24,999 -> 24,999 + arena5_expr`, reconciling
   concurrent non-Arena-5 `expr` factors, `manual == 116`, `10/10` Arena 1 sentinels intact).
2. Recursive zero-`"eval"` AND zero-`"evals"` key guard catches nested leaks at any depth.
3. `min_margin_bps = 15.0` vs Arena 4 `10.0` and `1d`-gate vs `5d`-gate (`b9279fc`) forensic classifiers.
4. Phase 2 3-leg strictly disjoint partition, pure-Arena 5 whitelist spec (`accepted_only=true`,
   `min_ir=999.0`, omitting `round_trip_cost_bps` and `neutralize`), and purity verifier catching
   Arena 4 / Arena 2 / non-accepted / non-null-cost contamination.
5. `Top-200` Jaccard, `Tail250_cos`, `fc_3322` quadratic calibration, and blind-state cutoff
   rejection (`date > 2024-12-31`).
6. Regression assertions on committed `docs/experiments/data/csi800_arena5_w1_pr256_snapshot.json`
   and all committed `configs/factor_sets/csi800_w1_*.json` (once generated).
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
SCRIPTS_DIR = REPO_ROOT / "scripts"
DATA_DIR = REPO_ROOT / "docs" / "experiments" / "data"
FACTOR_SETS_DIR = REPO_ROOT / "configs" / "factor_sets"


def _load_mod() -> ModuleType:
    path = SCRIPTS_DIR / "audit_csi800_arena5_wave1.py"
    spec = importlib.util.spec_from_file_location("audit_csi800_arena5_wave1_unit", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


A5 = _load_mod()

MOCK_FIELDS: list[dict[str, Any]] = [
    {"name": "close", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "open", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "vwap", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "amount", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "ret", "field_group": "ohlcv", "markets": ["cn_a"]},
    {"name": "cap", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "circ_cap", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "dv_ratio", "field_group": "cap_valuation", "markets": ["cn_a"]},
    {"name": "fin_ocf_ttm", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_money_cap", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_cur_liab", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_gross_margin", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_cur_assets", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_revenue_ttm", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "fin_roe", "field_group": "fundamental", "markets": ["cn_a"]},
    {"name": "evt_forecast_pchg", "field_group": "event", "markets": ["cn_a"]},
    {"name": "evt_holder_num_chg", "field_group": "event", "markets": ["cn_a"]},
    {"name": "mf_buy_elg_amount", "field_group": "flow_margin", "markets": ["cn_a"]},
    {"name": "mf_sell_elg_amount", "field_group": "flow_margin", "markets": ["cn_a"]},
    {"name": "bench_close", "field_group": "benchmark", "markets": ["cn_a"]},
    {"name": "id_smart_vwap_ratio", "field_group": "intraday", "markets": ["cn_a"]},
    {"name": "id_vol", "field_group": "intraday", "markets": ["cn_a"]},
    {"name": "id_path_efficiency", "field_group": "intraday", "markets": ["cn_a"]},
    {"name": "inst_hold_ratio", "field_group": "ownership", "markets": ["cn_a"]},
    {"name": "etf_share", "field_group": "etf", "markets": ["cn_a"]},
]


def _make_eval(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "ir": 1.05,
        "fitness": 0.45,
        "rank_ic_1d": 0.019,
        "rank_ic_5d": 0.025,
        "rank_ic_ir_5d": 0.36,
        "rank_ic_20d": 0.022,
        "top5_ann_excess_5d": 0.042,
        "top10_ann_excess_5d": 0.031,
        "top10_ann_excess_20d": 0.024,
        "margin_bps": 22.5,
        "two_sided_turnover": 0.055,
        "rank_autocorr_1d": 0.992,
        "coverage": 0.98,
        "corr_vol": -0.18,
        "corr_size": 0.35,
        "corr_liq": 0.14,
        "monotonicity": 1.0,
        "max_drawdown": 0.06,
        "fee_bps": 15.0,
        "end_date": "2024-12-31",
    }
    base.update(overrides)
    return base


def _make_factor(
    fid: int,
    name: str,
    status: str,
    expr_toml: str,
    field_groups: list[str],
    created_at: str,
    *,
    source: str = "llm",
    status_note: str | None = None,
    eval_overrides: dict[str, Any] | None = None,
    arena_ids: list[int] | None = None,
) -> dict[str, Any]:
    return {
        "factor": {
            "id": fid,
            "name": name,
            "kind": "expr",
            "source": source,
            "source_model": "gpt-6.3-astra",
            "status": status,
            "status_note": status_note,
            "discovery_end_date": "2024-12-31",
            "arena_ids": arena_ids if arena_ids is not None else [5],
            "field_groups": field_groups,
            "created_at": created_at,
            "updated_at": created_at,
            "description": f"Synthetic {name}",
            "expr_toml": expr_toml,
        },
        "arena_ids": arena_ids if arena_ids is not None else [5],
        "eval": _make_eval(**(eval_overrides or {})),
    }


def _build_synthetic_bundle(*, concurrent_non_a5_expr: int = 0) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    prerun = json.loads((DATA_DIR / "wave2b_pr256_prerun_snapshot.json").read_text(encoding="utf-8"))
    w5_snap = json.loads((DATA_DIR / "v2_m2_wave5r2_pr256_audit_snapshot.json").read_text(encoding="utf-8"))

    # Create 8 Arena 5 LLM factors (one per route, 4 accepted + 4 rejected covering edge cases)
    specs = [
        (70824, "fcf_shield_acc", "accepted", 'output = "ts_decay_linear(cs_rank(safe_div(fin_ocf_ttm, fin_cur_liab)), 18)"', ["fundamental", "ohlcv"], "2026-12-27T14:25:01Z", None, {}),
        (70825, "margin_wc_mb12", "rejected", 'output = "ts_decay_linear(cs_rank(safe_div(fin_gross_margin, fin_revenue_ttm)), 16)"', ["fundamental", "ohlcv"], "2026-12-27T14:25:02Z", None, {"margin_bps": 12.5}),
        (70826, "pead_accel_acc", "accepted", 'output = "ts_decay_linear(cs_rank(add(fin_roe, evt_forecast_pchg)), 18)"', ["fundamental", "event", "ohlcv"], "2026-12-27T14:25:03Z", None, {}),
        (70827, "elg_pullback_5dgem", "rejected", 'output = "ts_decay_linear(cs_rank(sub(mf_buy_elg_amount, mf_sell_elg_amount)), 18)"', ["flow_margin", "ohlcv"], "2026-12-27T14:25:04Z", None, {"rank_ic_1d": 0.009, "rank_ic_5d": 0.018, "rank_ic_ir_5d": 0.31, "margin_bps": 24.0}),
        (70828, "relhigh_chip_dedup", "rejected", 'output = "ts_decay_linear(cs_rank(safe_div(close, bench_close)), 18)"', ["benchmark", "flow_margin", "ohlcv"], "2026-12-27T14:25:05Z", "dup of #70826 (corr=0.68)", {}),
        (70829, "div_holder_acc", "accepted", 'output = "ts_decay_linear(cs_rank(add(dv_ratio, evt_holder_num_chg)), 18)"', ["event", "cap_valuation", "ohlcv"], "2026-12-27T14:25:06Z", None, {}),
        (70830, "id_smart_vwap_acc", "accepted", 'output = "ts_decay_linear(cs_rank(safe_div(id_smart_vwap_ratio, add(1, ts_std(log1p(id_vol), 20)))), 18)"', ["intraday", "ohlcv"], "2026-12-27T14:25:07Z", None, {}),
        (70831, "id_path_rejf", "rejected", 'output = "ts_decay_linear(cs_rank(id_path_efficiency), 18)"', ["intraday", "ohlcv"], "2026-12-27T14:25:08Z", None, {"ir": 0.40, "fitness": 0.12, "rank_ic_5d": 0.004, "rank_ic_ir_5d": 0.08}),
    ]
    a5_factors = [
        _make_factor(fid, nm, st, expr, gs, ts, status_note=note, eval_overrides=eo)
        for fid, nm, st, expr, gs, ts, note, eo in specs
    ]

    acc_by_pid = {60: 1, 61: 0, 62: 1, 63: 0, 64: 0, 65: 1, 66: 1, 67: 0}
    proposals: dict[int, dict[str, Any]] = {}
    for sp in A5.CSI800_W1_SLOT_SPECS.values():
        pid = sp["proposal_id"]
        proposals[pid] = {
            "id": pid,
            "job_id": 3448 + (pid - 60),
            "title": sp["title"],
            "mining_arena_id": 5,
            "approved_model_id": 20,
            "preferred_field_groups": sorted(sp["preferred_groups"]),
            "max_candidates": 200,
            "max_rounds": 25,
            "max_two_sided_turnover": sp["max_turnover"],
            "max_total_cost": "80.00",
            "job_progress": {
                "job_status": "completed",
                "stop_reason": "max_candidates_reached",
                "rounds_completed": 25,
                "generated_candidates": 200,
                "accepted_count": acc_by_pid[pid],
                "started_at": "2026-12-27T14:23:34Z",
                "finished_at": "2026-12-27T14:50:00Z",
            },
        }

    new_expr_meta = [A5.extract_meta(it) for it in a5_factors]
    for i in range(concurrent_non_a5_expr):
        new_expr_meta.append(
            {
                "id": 70900 + i,
                "name": f"concurrent_other_{i}",
                "kind": "expr",
                "source": "llm",
                "source_model": "gpt-6.3-astra",
                "status": "draft",
                "discovery_end_date": "2024-12-31",
                "arena_ids": [4],
                "field_groups": ["ohlcv"],
                "created_at": "2026-12-27T14:40:00Z",
                "updated_at": "2026-12-27T14:40:00Z",
            }
        )

    arenas_items = []
    for w5_a in w5_snap["arenas"]:
        aid = w5_a["arena_id"]
        arenas_items.append(
            {
                "arena": {
                    "id": aid,
                    "name": w5_a["name"],
                    "status": w5_a["status"],
                    "universe": "all-stock",
                    "start_date": w5_a["start_date"],
                    "end_date": w5_a["end_date"],
                    "fee_bps": w5_a["fee_bps"],
                    "neutralize": w5_a["neutralize"],
                    "benchmark": w5_a["benchmark"],
                    "min_margin_bps": None,
                    "max_two_sided_turnover": w5_a["max_two_sided_turnover"],
                    "min_rank_autocorr_1d": w5_a["min_rank_autocorr_1d"],
                },
                "job_count": w5_a["job_count"],
                "active_task_count": 0,
                "is_locked": w5_a["is_locked"],
                "accepted_factor_count": w5_a["accepted_factor_count"],
                "rejected_factor_count": w5_a["rejected_factor_count"],
            }
        )
    arenas_items.append(
        {
            "arena": {
                "id": 5,
                "name": "cn_a_csi800_sector_size_2018_2024",
                "status": "active",
                "universe": "000906.SH",
                "start_date": "2018-01-02",
                "end_date": "2024-12-31",
                "fee_bps": 15.0,
                "neutralize": "sector_size",
                "benchmark": "H00300.CSI",
                "min_margin_bps": 15.0,
                "max_two_sided_turnover": 0.25,
                "min_rank_autocorr_1d": 0.80,
            },
            "job_count": 8,
            "active_task_count": 0,
            "is_locked": True,
            "accepted_factor_count": 4,
            "rejected_factor_count": 4,
        }
    )

    sentinels_post = [
        {
            "id": s["id"],
            "name": s["name"],
            "discovery_end_date": "2026-12-04",  # whitelist: Arena 1 metadata sentinel
            "intact": True,
        }
        for s in prerun["arena1_only_watermark_sentinels"]
    ]

    total_new_expr = len(a5_factors) + concurrent_non_a5_expr
    wm_expr = 24999 + total_new_expr
    nm_expr = 70481 + total_new_expr
    all_expr = nm_expr + 116
    res = {
        "caps": {
            "build_id": "2d710ad8fa41-linux-x86_64",
            "server_version": "0.1.0",
            "protocol_version": 50,
            "factor_dsl": {"builtin_fields": MOCK_FIELDS},
        },
        "whoami": {"role": "research", "subject": "agent-research-mac"},
        "study24": {
            "study": {
                "id": 24,
                "current_segment_seq": 1,
                "segments": [
                    {"seq": 1, "start_date": "2018-01-02", "end_date": "2024-12-31", "unlocked_at": "2026-12-26T13:40:44Z"},
                    {"seq": 2, "start_date": "2025-01-02", "end_date": None, "unlocked_at": None},  # whitelist: Seg2 LOCKED
                ],
            }
        },
        "arena5_show": {"is_locked": True},
        "arenas_list": {"items": arenas_items},
        "wm_all": {"total": wm_expr},
        "wm_expr": {"total": wm_expr},
        "nm_all": {"total": nm_expr},
        "nm_expr": {"total": nm_expr},
        "all_all": {"total": all_expr},
        "all_expr": {"total": all_expr},
        "latest_all": {"items": [{"factor": new_expr_meta[-1]}]},
        "a1_expr": {"total": 45926},
        "a2_expr": {"total": 20545},
        "a3_expr": {"total": 186},
        "a4_expr": {"total": 4452},
        "a5_expr": {"total": len(a5_factors)},
    }

    rejs = [
        {
            "arena_id": 5,
            "candidate_id": 7100,
            "origin": "llm",
            "reason": "quality_failed",
            "created_at": "2026-12-27T14:26:00Z",
            "expr_toml": 'output = "ts_decay_linear(cs_rank(id_path_efficiency), 18)"',
            "hypothesis": "path efficiency downside",
            "summary_json": json.dumps({"failures": ["weak_rank_ic", "low_turnover_margin"]}),
        }
    ]
    bundle = {
        "res": res,
        "proposals": proposals,
        "task_meta": {},
        "arena5_factors_raw": a5_factors,
        "arena5_rejections": rejs,
        "new_expr_meta_raw": new_expr_meta,
        "latest_5_expr": list(reversed(new_expr_meta[-5:])),
        "sentinels_post": sentinels_post,
    }
    return bundle, prerun, w5_snap


def test_dry_run_8route_attribution_and_8stage_watermark_closure(tmp_path: Path) -> None:
    bundle, prerun, w5_snap = _build_synthetic_bundle(concurrent_non_a5_expr=2)
    snap_out = tmp_path / "csi800_snap.json"
    result = A5.run_audit_from_bundle(
        bundle=bundle,
        proposal_ids=list(range(60, 68)),
        prerun=prerun,
        wave5r2_snap=w5_snap,
        timeline=[],
        prior_snaps={},
        write_snapshot_path=snap_out,
        live_mode=False,
    )
    assert result["summary"]["PR256_P1_PASS"] is True
    assert result["summary"]["PR256_P2_PASS"] is True
    assert result["summary"]["attribution_accepted_exact_all_routes"] is True
    assert result["summary"]["arena5_accepted_total"] == 4
    assert result["summary"]["arena5_blocked_only_by_margin_15_vs_10_total"] == 1
    assert result["summary"]["arena5_blocked_1d_but_pass_5d_total"] == 1
    assert result["summary"]["arena5_corr_dedup_rejf_total"] == 1

    rec = result["pr256_audit"]["reconciliation"]
    assert rec["eight_stage_progression"] == [20547, 20554, 21117, 21981, 22715, 23829, 24999, 25007]
    assert rec["concurrent_non_arena5_expr"] == 2
    assert rec["post_snapshot_compliant_expr"] == 25009
    assert rec["closure_exact"] is True

    written = json.loads(snap_out.read_text(encoding="utf-8"))
    assert A5.find_forbidden_keys_recursive(written) == []


@pytest.mark.parametrize(
    ("bad_key", "injector"),
    [
        ("eval", lambda d: d.__setitem__("eval", {"ir": 1.0})),
        ("evals", lambda d: d["arenas"][0].__setitem__("evals", [])),
        ("eval", lambda d: d["id_high_water"]["latest_5_factors_expr"][0].__setitem__("x", [{"eval": None}])),
        ("evals", lambda d: d["arena1_only_watermark_sentinels_postrun"][0].__setitem__("evals", [{"a": 1}])),
    ],
)
def test_zero_eval_and_evals_recursive_guard_blocks_writes(
    tmp_path: Path, bad_key: str, injector: Any
) -> None:
    payload: dict[str, Any] = {
        "arenas": [{"arena_id": 1}],
        "id_high_water": {"latest_5_factors_expr": [{"id": 1}]},
        "arena1_only_watermark_sentinels_postrun": [{"id": 45808}],
    }
    injector(payload)
    hits = A5.find_forbidden_keys_recursive(payload)
    assert any(bad_key in h for h in hits)
    with pytest.raises(RuntimeError, match="eval"):
        A5.write_snapshot_checked(copy.deepcopy(payload), tmp_path / "should_not_exist.json")
    assert not (tmp_path / "should_not_exist.json").exists()


def test_margin_15_vs_10_and_1d_vs_5d_gate_classifiers() -> None:
    mb12 = A5.evaluate_gate_flags(_make_eval(margin_bps=12.0))
    assert mb12["pass_1d_arena4_mb10"] is True
    assert mb12["pass_1d_arena5_mb15"] is False
    assert mb12["blocked_only_by_margin_15_vs_10"] is True

    gem5d = A5.evaluate_gate_flags(
        _make_eval(rank_ic_1d=0.008, rank_ic_5d=0.017, rank_ic_ir_5d=0.30, margin_bps=21.0)
    )
    assert gem5d["pass_1d_arena5_mb15"] is False
    assert gem5d["pass_5d_b9279fc"] is True
    assert gem5d["blocked_1d_but_pass_5d"] is True


def test_phase2_3leg_partition_whitelist_spec_and_purity_guard() -> None:
    accepted = [
        {"id": 70824, "status": "accepted", "groups": ["fundamental", "ohlcv"]},
        {"id": 70826, "status": "accepted", "groups": ["fundamental", "event", "ohlcv"]},
        {"id": 70829, "status": "accepted", "groups": ["event", "cap_valuation", "ohlcv"]},
        {"id": 70830, "status": "accepted", "groups": ["intraday", "ohlcv"]},
    ]
    legs = A5.partition_arena5_accepted_into_3_legs(accepted)
    assert [r["id"] for r in legs["Leg_A_fundamental"]] == [70824, 70826]
    assert [r["id"] for r in legs["Leg_B_flow_event"]] == [70829]
    assert [r["id"] for r in legs["Leg_C_intraday"]] == [70830]

    spec = A5.build_arena5_whitelist_spec([70826, 70824])
    assert spec["accepted_only"] is True
    assert spec["exact_orthogonal"] is True
    assert spec["exclude_sources"] == ["manual"]
    assert spec["exclude_field_groups"] == ["ownership", "etf"]
    assert spec["max_discovery_end_date"] == "2024-12-31"
    assert spec["min_ir"] == 999.0
    assert spec["include_ids"] == [70824, 70826]
    assert spec["max_factors"] == 20
    assert "round_trip_cost_bps" not in spec
    assert "neutralize" not in spec

    ok = A5.verify_factor_set_arena5_purity(
        {
            "id": 109,
            "name": "csi800_w1_sleeve_fund_v1",
            "status": "ready",
            "factor_ids": [70824, 70826],
            "round_trip_cost_bps": None,
            "neutralize": None,
        },
        {70824, 70826},
    )
    assert ok["pure_arena5_accepted"] is True

    with pytest.raises(AssertionError, match="Purity violation"):
        A5.verify_factor_set_arena5_purity(
            {"id": 109, "factor_ids": [70824, 68490], "round_trip_cost_bps": None, "neutralize": None},
            {70824, 70826},
        )
    with pytest.raises(AssertionError, match="PR #255 violation"):
        A5.verify_factor_set_arena5_purity(
            {"id": 109, "factor_ids": [70824], "round_trip_cost_bps": 35.0, "neutralize": None},
            {70824},
        )


def test_arena1_blind_guard_blocks_factor_show() -> None:
    with pytest.raises(RuntimeError, match="Arena 1 blind guard"):
        A5.fetch_arena5_yearly_breakdown(45808, [1])
    with pytest.raises(RuntimeError, match="non-exclusive"):
        A5.fetch_arena5_yearly_breakdown(70824, [4, 5])


def test_tail250_overlap_calibration_and_blind_cutoff() -> None:
    # Exact fc_3322 coordinator anchor: tail250_cos=0.1792 -> calib_spearman_est≈0.2655
    assert A5.apply_fc3322_quadratic_calibration(0.1792) == pytest.approx(0.2655, abs=1e-4)
    assert A5.apply_fc3322_quadratic_calibration(0.95) <= 1.0
    assert A5.apply_fc3322_quadratic_calibration(-1.0) >= -1.0

    recs_a = [
        {"date": "2024-01-02", "symbol": "000001.SZ", "score": 3.0},
        {"date": "2024-01-02", "symbol": "000002.SZ", "score": 2.0},
        {"date": "2024-01-02", "symbol": "000003.SZ", "score": -2.0},
        {"date": "2024-01-02", "symbol": "000004.SZ", "score": -3.0},
    ]
    recs_b = [
        {"date": "2024-01-02", "symbol": "000001.SZ", "score": 3.0},
        {"date": "2024-01-02", "symbol": "000002.SZ", "score": 2.0},
        {"date": "2024-01-02", "symbol": "000003.SZ", "score": -2.0},
        {"date": "2024-01-02", "symbol": "000004.SZ", "score": -3.0},
    ]
    # Exact signed_indicator mode with tail_k=2 -> denominator = 2 * 2 = 4.0
    out_signed = A5.compute_tail250_overlap_and_calibrated_spearman(
        recs_a, recs_b, tail_cos_mode="signed_indicator", top_k=2, tail_k=2
    )
    assert out_signed["top200_overlap_mean"] == 1.0
    assert out_signed["top200_jaccard_mean"] == 1.0
    assert out_signed["tail250_cos_mean"] == 1.0
    assert out_signed["calibrated_spearman"] == 1.0

    # Partial match: 1 of 2 top matches, 1 of 2 bottom matches -> dot = 1 + (-1) + (-1) + 1 = 0 -> cos = 0.0
    recs_c = [
        {"date": "2024-01-02", "symbol": "000001.SZ", "score": 3.0},
        {"date": "2024-01-02", "symbol": "000003.SZ", "score": 2.0},
        {"date": "2024-01-02", "symbol": "000002.SZ", "score": -2.0},
        {"date": "2024-01-02", "symbol": "000004.SZ", "score": -3.0},
    ]
    out_part = A5.compute_tail250_overlap_and_calibrated_spearman(
        recs_a, recs_c, tail_cos_mode="signed_indicator", top_k=2, tail_k=2
    )
    assert out_part["top200_overlap_mean"] == 0.5
    assert out_part["top200_jaccard_mean"] == pytest.approx(1.0 / 3.0, abs=1e-6)
    assert out_part["tail250_cos_mean"] == 0.0
    assert out_part["calibrated_spearman"] == pytest.approx(A5.FC3322_QUAD_COEFFS[2], abs=1e-6)

    with pytest.raises(ValueError, match="Blind-state guard"):
        A5.compute_tail250_overlap_and_calibrated_spearman(
            [{"date": "2025-01-02", "symbol": "000001.SZ", "score": 1.0}],  # whitelist: blind cutoff test >= 2025-01-01
            recs_b,
        )


def test_phase2b_ex_ante_partition_causal5d_spec_and_verifier() -> None:
    meta_rows = [
        {"id": 70824, "source": "llm", "discovery_end_date": "2024-12-31", "arena_ids": [5], "field_groups": ["intraday", "ohlcv"]},
        {"id": 70828, "source": "llm", "discovery_end_date": "2024-12-31", "arena_ids": [5], "field_groups": ["fundamental", "ohlcv"]},
        {"id": 70829, "source": "llm", "discovery_end_date": "2024-12-31", "arena_ids": [5], "field_groups": ["fundamental", "intraday"]},
        {"id": 70830, "source": "llm", "discovery_end_date": "2024-12-31", "arena_ids": [5], "field_groups": ["flow_margin", "event"]},
        {"id": 70831, "source": "llm", "discovery_end_date": "2024-12-31", "arena_ids": [5], "field_groups": ["ohlcv", "industry"]},
    ]
    parts = A5.partition_arena5_all_ex_ante(meta_rows)
    assert parts["fund"] == [70828, 70829]
    assert parts["intraday"] == [70824]
    assert parts["flow_event"] == [70830, 70831]
    assert parts["all"] == [70824, 70828, 70829, 70830, 70831]

    # Rejects Arena 4, manual, ownership/etf, and post-2024 dates
    for bad in [
        {"id": 70900, "source": "llm", "discovery_end_date": "2024-12-31", "arena_ids": [4], "field_groups": ["ohlcv"]},
        {"id": 70901, "source": "manual", "discovery_end_date": "2024-12-31", "arena_ids": [5], "field_groups": ["ohlcv"]},
        {"id": 70902, "source": "llm", "discovery_end_date": "2024-12-31", "arena_ids": [5], "field_groups": ["ownership"]},
        {"id": 70903, "source": "llm", "discovery_end_date": "2025-01-02", "arena_ids": [5], "field_groups": ["ohlcv"]},  # whitelist: blind cutoff test >= 2025-01-01
    ]:
        with pytest.raises(ValueError):
            A5.partition_arena5_all_ex_ante([bad])

    spec = A5.build_arena5_causal5d_spec(115, max_factors=20)
    assert spec["parent_set_id"] == 115
    assert spec["accepted_only"] is False
    assert spec["exact_orthogonal"] is True
    assert spec["include_ids"] == []
    assert spec["exclude_sources"] == ["manual"]
    assert spec["exclude_field_groups"] == ["ownership", "etf"]
    assert spec["max_discovery_end_date"] == "2024-12-31"
    assert spec["rolling"]["auto_import_global"] is False
    assert spec["rolling"]["window_bars"] == 484
    assert spec["rolling"]["step_bars"] == 242
    assert spec["rolling"]["eval_horizon"] == 5
    assert "round_trip_cost_bps" not in spec
    assert "neutralize" not in spec

    ok_fs = {
        "id": 116,
        "name": "csi800_w1_causal5d_intraday_v1",
        "parent_set_id": 115,
        "status": "ready",
        "factor_ids": [70824],
        "round_trip_cost_bps": None,
        "neutralize": None,
        "slices": [
            {"slice_seq": 0, "window_start": "2015-12-31", "window_end": "2017-12-22", "effective_date": "2018-01-02", "factor_ids": [70824], "replaced_count": 0, "jaccard_prev": None}
        ],
    }
    res_ok = A5.verify_causal5d_factor_set(ok_fs, {70824})
    assert res_ok["pure_and_causal"] is True
    assert res_ok["causal_violation_count"] == 0

    bad_causal = copy.deepcopy(ok_fs)
    bad_causal["slices"][0]["window_end"] = "2018-01-02"
    with pytest.raises(AssertionError, match="Causal violation"):
        A5.verify_causal5d_factor_set(bad_causal, {70824})

    bad_contam = copy.deepcopy(ok_fs)
    bad_contam["factor_ids"] = [70824, 66308]
    with pytest.raises(AssertionError, match="Purity violation"):
        A5.verify_causal5d_factor_set(bad_contam, {70824})

    bad_cost = copy.deepcopy(ok_fs)
    bad_cost["round_trip_cost_bps"] = 35.0
    with pytest.raises(AssertionError, match="PR #255 violation"):
        A5.verify_causal5d_factor_set(bad_cost, {70824})


def test_committed_csi800_snapshot_and_factor_set_configs_if_present() -> None:
    snap_path = DATA_DIR / "csi800_arena5_w1_pr256_snapshot.json"
    if snap_path.exists():
        snap = json.loads(snap_path.read_text(encoding="utf-8"))
        assert A5.find_forbidden_keys_recursive(snap) == []
        assert all(snap["p1_checks"].values())
        assert all(snap["p2_checks"].values())
        assert snap["watermark_reconciliation"]["manual_expr_count"] == 116
        assert snap["watermark_reconciliation"]["manual_all_count"] == 116
        assert snap["watermark_reconciliation"]["rehit_historical_count"] == 0
        assert snap["watermark_reconciliation"]["closure_exact"] is True
        assert snap["study24_seg2_locked"] is True

    fs_paths = sorted(FACTOR_SETS_DIR.glob("csi800_w1_*.json"))
    for path in fs_paths:
        cfg = json.loads(path.read_text(encoding="utf-8"))
        assert cfg["exact_orthogonal"] is True
        assert cfg["max_discovery_end_date"] == "2024-12-31"
        assert "manual" in cfg["exclude_sources"]
        assert "ownership" in cfg["exclude_field_groups"]
        assert "etf" in cfg["exclude_field_groups"]
        assert "round_trip_cost_bps" not in cfg
        assert "neutralize" not in cfg
        if path.name.startswith("csi800_w1_causal5d_"):
            assert cfg["accepted_only"] is False
            assert cfg["include_ids"] == []
            assert int(cfg["parent_set_id"]) > 0
            assert cfg["rolling"]["auto_import_global"] is False
        else:
            assert cfg["accepted_only"] is True
            assert cfg["min_ir"] == 999.0
            assert len(cfg["include_ids"]) >= 1
