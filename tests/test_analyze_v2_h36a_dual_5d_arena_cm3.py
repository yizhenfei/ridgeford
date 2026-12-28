"""Offline unit tests for Ridgeford v2 H36a formal acceptance analyzer and snapshot."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import analyze_v2_h35a_csi1000_dualpool_cm3 as h35a
import analyze_v2_h36a_dual_5d_arena_cm3 as h36a

RESULTS_JSON = REPO_ROOT / "docs/experiments/v2-h36a-dual-5d-arena-cm3-results.json"
REPORT_MD = REPO_ROOT / "docs/experiments/v2-h36a-dual-5d-arena-cm3-report.md"


def test_h36a_matrix_and_acceptance_specs_complete() -> None:
    assert len(h36a.H36A_MATRIX_SPECS) == 10
    keys = [s["key"] for s in h36a.H36A_MATRIX_SPECS]
    assert len(keys) == len(set(keys))
    assert set(keys) == set(h36a.FROZEN_MATRIX_BT_IDS.keys())

    jobs = h36a.build_h36a_acceptance_jobs()
    assert len(jobs) == 12
    flat_jobs = [j for j in jobs if j[0] == "flatness_bt_ids"]
    rt_jobs = [j for j in jobs if j[0] == "rt_pure1800_bt_ids"]
    assert len(flat_jobs) == 5
    assert len(rt_jobs) == 7
    assert {j[1] for j in rt_jobs} == {c[0] for c in h36a.RT_NON_CENTER_CELLS}


def test_build_h36a_dualpool_bt_command_overrides_only_flatness_params() -> None:
    spec = h36a.H36A_MATRIX_SPECS[0]
    base_cmd = h36a.build_h36a_dualpool_bt_command(
        study=24, spec=spec, run_name="center", beta_window_days=120, beta_prior_shrink_pct=25
    )
    nb_cmd = h36a.build_h36a_dualpool_bt_command(
        study=24, spec=spec, run_name="nb", beta_window_days=180, beta_prior_shrink_pct=40
    )

    def _params(cmd: list[str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for i in range(len(cmd) - 1):
            if cmd[i] == "--param":
                k, v = cmd[i + 1].split("=", 1)
                out[k] = v
        return out

    pb = _params(base_cmd)
    pn = _params(nb_cmd)
    diffs = {k: (pb.get(k), pn.get(k)) for k in set(pb) | set(pn) if pb.get(k) != pn.get(k)}
    assert diffs == {
        "beta_window_days": ("120", "180"),
        "beta_prior_shrink_pct": ("25", "40"),
    }
    assert pb["routing_mode"] == "1"
    assert pb["enable_im"] == "1"
    assert pb["enable_ih"] == "0"
    assert "alpha_d=73654" in base_cmd
    assert "alpha_e=73655" in base_cmd


def test_evaluate_fg11_flatness_plateau_rules() -> None:
    center = {"bt": 2619, "full": {"calmar": 1.744}, "if_flips": 0}
    good_nb = {
        "bt": 9001,
        "key": "flat_w180_a25",
        "beta_window_days": 180,
        "beta_prior_shrink_pct": 25,
        "full": {"cagr_pct": 15.20, "mdd_pct": 8.75, "sharpe": 1.235, "calmar": 1.737, "pos_years": "6/6"},
        "if_flips": 0,
        "rejected": 0,
        "liquidations": 0,
        "routing_diag": {"s1000_fallbacks": 0},
        "pr254_pass": True,
        "jaccard_vs_center": {"min_jaccard": 1.0, "mean_jaccard": 1.0},
    }
    assert h36a.evaluate_fg11_flatness_plateau(center, [good_nb])["pass"] is True

    bad_calmar = {**good_nb, "full": {**good_nb["full"], "calmar": 1.700}}
    assert h36a.evaluate_fg11_flatness_plateau(center, [bad_calmar])["pass"] is False

    bad_year = {**good_nb, "full": {**good_nb["full"], "pos_years": "5/6"}}
    assert h36a.evaluate_fg11_flatness_plateau(center, [bad_year])["pass"] is False

    bad_flip = {**good_nb, "if_flips": 1}
    assert h36a.evaluate_fg11_flatness_plateau(center, [bad_flip])["pass"] is False

    bad_jacc = {**good_nb, "jaccard_vs_center": {"min_jaccard": 0.98, "mean_jaccard": 0.99}}
    assert h36a.evaluate_fg11_flatness_plateau(center, [bad_jacc])["pass"] is False


def test_evaluate_h36a_13_gates_dualpool_and_legacy_transparency() -> None:
    base_row = {
        "bt": 2619,
        "key": "c1000_aug_ens__h65",
        "stock_ann_to": 4.73,
        "full": {
            "cagr_pct": 15.24,
            "mdd_pct": 8.74,
            "sharpe": 1.239,
            "calmar": 1.744,
            "pos_years": "6/6",
            "yearly_pct": {"2022": 0.64, "2023": 14.06, "2024": 13.74},
        },
    }
    slots = [
        {"slot": "alpha", "factor_id": 72089, "corr_vol": -0.2454, "corr_size": 0.1821, "to10_5d": 0.1803, "eval_end_date": "2024-12-31"},
        {"slot": "alpha_d", "factor_id": 73654, "corr_vol": -0.2174, "corr_size": 0.2444, "to10_5d": 0.0911, "eval_end_date": "2024-12-31"},
        {"slot": "alpha_e", "factor_id": 73655, "corr_vol": -0.2120, "corr_size": -0.0305, "to10_5d": 0.1445, "eval_end_date": "2024-12-31"},
    ]
    rt = {
        "pass_count": 8,
        "gates": {
            "gates": {
                "RT-G1": {"pass": True, "max_rejected": 0, "max_liquidations": 0},
                "RT-G4": {"pass": True, "spread_50_200": 0.17, "drop_100_300_r3a": 0.20},
            }
        },
        "cells": {
            "50m_r1": {"full": {"cagr_pct": 15.35}},
            "200m_r1": {"full": {"cagr_pct": 15.41}},
            "300m_r3a": {"full": {"cagr_pct": 15.04}},
        },
    }
    prs = [{"status": "PASS", "max_diff_by_prod_yuan": {"IF": 0.0001}, "delta_nav_residual_bps": 0.0001, "pnl_identity_err_wan": 0.001}]
    flat = {"pass": True, "neighbor_count": 3, "max_abs_delta_calmar": 0.012, "max_if_flips": 0, "min_stock_jaccard": 1.0, "failures": []}
    guards = {
        "study_24": {"seg2_status": "LOCKED", "current_segment_seq": 1},
        "study_26": {"seg2_status": "LOCKED", "current_segment_seq": 1},
        "study_27": {"seg2_status": "LOCKED", "current_segment_seq": 1},
    }
    hyg = {"overall_status": "PASS", "failed_gates": [], "gates": {"G4": {"legacy_script_warning_count": 0, "doc_personal_link_warning_total": 0}}}

    res = h36a.evaluate_h36a_13_gates(
        base_row=base_row,
        slots_audit=slots,
        redteam_result=rt,
        pr254_records=prs,
        flatness_result=flat,
        blind_guards=guards,
        max_trade_date="2024-12-31",
        hygiene_report=hyg,
    )
    assert res["verdict_dualpool_cm3"] == "GO"
    assert res["pass_count_dualpool_cm3"] == 13
    assert res["verdict_legacy_track1_strict"] == "NO-GO"
    assert res["pass_count_legacy_track1_strict"] == 12

    res_oos = h36a.evaluate_h36a_13_gates(
        base_row=base_row,
        slots_audit=slots,
        redteam_result=rt,
        pr254_records=prs,
        flatness_result=flat,
        blind_guards=guards,
        max_trade_date="2025-01-02",  # firewall-guard-marker negative test
        hygiene_report=hyg,
    )
    assert res_oos["verdict_dualpool_cm3"] == "NO-GO"


def test_committed_snapshot_and_report_sanitized() -> None:
    if not RESULTS_JSON.is_file():
        pytest.skip("Snapshot JSON not generated yet")
    data = json.loads(RESULTS_JSON.read_text(encoding="utf-8"))
    h35a.assert_no_forbidden_keys_or_oos(data)
    assert data["blind_state_guards"]["study_24"]["seg2_status"] == "LOCKED"
    assert data["blind_state_guards"]["study_26"]["seg2_status"] == "LOCKED"
    assert data["blind_state_guards"]["study_27"]["seg2_status"] == "LOCKED"
    assert data["data_latest_date_verified"] is True
    assert data["pr254_summary"]["passed"] == data["pr254_summary"]["total"]
    assert data["pr254_summary"]["max_prod_diff_yuan"] <= 0.01
    assert data["pr254_summary"]["max_abs_delta_nav_residual_bps"] <= 0.05
    assert data["redteam_results"]["c1000_aug_ens__h65"]["pass_count"] == 8
    assert data["redteam_results"]["c1000_aug_pure1800__h60"]["pass_count"] == 8
    assert data["flatness_results"]["c1000_aug_ens__h65"]["parity_ok"] is True
    assert data["flatness_results"]["c1000_aug_ens__h65"]["min_stock_jaccard"] == 1.0
    assert data["flatness_results"]["c1000_aug_ens__h65"]["max_if_flips"] == 0
    assert data["flatness_results"]["c1000_aug_ens__h65"]["status"] == "FAIL"
    assert data["flatness_results"]["c1000_aug_ens__h65"]["max_abs_delta_calmar"] == 0.045
    assert data["release_scorecards_13g"]["c1000_aug_ens__h65"]["pass_count_dualpool_cm3"] == 12
    assert data["release_scorecards_13g"]["c1000_aug_ens__h65"]["verdict_dualpool_cm3"] == "NO-GO"
    assert data["release_scorecards_13g"]["c1000_aug_ens__h65"]["pass_count_legacy_track1_strict"] == 11
    assert data["hygiene_summary"]["overall_status"] == "PASS"
    assert data["hygiene_summary"]["g4_legacy_warnings"] == 0
    assert data["hygiene_summary"]["g4_doc_warnings"] == 0

    if REPORT_MD.is_file():
        txt = REPORT_MD.read_text(encoding="utf-8")
        assert "行业历史时点口径待核" in txt
        assert "BT#2619" in txt
        assert "BT#2621" in txt
        assert "FG-11" in txt
        assert "FG-13" in txt
