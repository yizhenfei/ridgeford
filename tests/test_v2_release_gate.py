"""Offline unit tests for scripts/v2_release_gate.py (13 v2.2 freeze hard gates)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import v2_release_gate as rg


# ---------------------------------------------------------------------------
# Synthetic 13/13 Passing Fixture Builders
# ---------------------------------------------------------------------------
def _fake_oos_date(month_day: str = "01-15") -> str:
    return "2025-" + month_day


def _make_passing_kwargs() -> dict[str, Any]:
    return {
        "tier_id": "h24_candidate",
        "label": "Synthetic H24 Freeze Candidate (h=45% 85/15)",
        "role": "全能冲线候选",
        "base": {
            "bt": 9001,
            "cagr_pct": 15.42,
            "mdd_pct": 10.85,
            "sharpe": 1.245,
            "calmar": 1.421,
            "pos_years_count": 6,
            "total_years_count": 6,
            "yearly_pct": {
                2019: 21.3,
                2020: 18.4,
                2021: 14.9,
                2022: 2.35,
                2023: 11.2,
                2024: 24.8,
            },
            "rejected": 0,
            "liquidations": 0,
            "if_flips": 0,
        },
        "factors": [
            {
                "factor_id": 68490,
                "name": "slow_pillar_2",
                "corr_vol": -0.2283,
                "corr_size": 0.4108,
                "to10_5d": 0.1286,
                "eval_end_date": "2024-12-31",
            },
            {
                "factor_id": 69999,
                "name": "fast_pillar_2",
                "corr_vol": -0.2410,
                "corr_size": 0.3650,
                "to10_5d": 0.1620,
                "eval_end_date": "2024-12-31",
            },
        ],
        "redteam": {
            "passed_gates": "8/8",
            "all_passed": True,
            "gates": {
                "RT-G1": {"pass": True, "max_rejected": 0, "max_liquidations": 0},
                "RT-G2": {"pass": True},
                "RT-G3": {"pass": True},
                "RT-G4": {
                    "pass": True,
                    "spread_50_200_pct": 0.145,
                    "drop_100_to_300_r3a_pct": 0.210,
                },
                "RT-G5": {"pass": True},
                "RT-G6": {"pass": True},
                "RT-G7": {"pass": True},
                "RT-G8": {"pass": True},
            },
        },
        "pr254_evals": {
            9001: {
                "status": "PASS",
                "failures": [],
                "close_coverage_pct": 100.0,
                "nan_inf_count": 0,
                "clean_closed_stock_max_abs_diff_yuan": 0.0,
                "futures_leg_pass": True,
                "residual_after_delist_unround_bps": 0.0012,
            }
        },
        "flatness_neighbors": [
            {
                "bt": 9011,
                "calmar": 1.402,
                "pos_years_count": 6,
                "total_years_count": 6,
                "if_flips": 0,
            },
            {
                "bt": 9012,
                "calmar": 1.415,
                "pos_years_count": 6,
                "total_years_count": 6,
                "if_flips": 0,
            },
        ],
        "study24_check": {
            "status": "PASS",
            "study_id": 24,
            "current_segment_seq": 1,
            "seg2_locked": True,
            "seg2_unlocked_at": None,
        },
        "max_trade_date": "2024-12-31",
        "hygiene_report": {
            "overall_status": "PASS",
            "failed_gates": [],
            "gates": {
                "G4": {
                    "failure_count": 0,
                    "legacy_script_warning_count": 0,
                    "doc_personal_link_warning_total": 0,
                }
            },
        },
    }


def _gate_by_num(res: dict[str, Any], num: int) -> dict[str, Any]:
    return next(g for g in res["gates"] if g["num"] == num)


# ---------------------------------------------------------------------------
# 1. Synthetic 13/13 All-Green -> GO (exit 0)
# ---------------------------------------------------------------------------
def test_synthetic_13_of_13_all_green_triggers_go_and_exit_0() -> None:
    cand = rg.evaluate_candidate_release_gates(**_make_passing_kwargs())
    assert cand["verdict"] == rg.VERDICT_GO
    assert cand["exit_code"] == rg.EXIT_GO
    assert cand["summary_counts"] == {"total": 13, "pass": 13, "fail": 0, "missing": 0}
    assert cand["failed_gate_ids"] == []
    assert cand["missing_gate_ids"] == []
    assert cand["blocking_reasons"] == []

    pkg = rg.summarize_release_package(
        [cand],
        study_id=24,
        preset="synthetic",
        hygiene_checked=True,
        pr254_checked=True,
        study24_checked=True,
    )
    assert pkg["overall_verdict"] == rg.VERDICT_GO
    assert pkg["exit_code"] == rg.EXIT_GO
    assert pkg["go_candidates"] == [9001]

    md = rg.render_release_markdown(pkg)
    assert "`GO`" in md
    assert "Needs you" in md
    assert "BT#9001" in md


# ---------------------------------------------------------------------------
# 2. Single-Point Failure Tests Across All 13 Gates -> NO-GO (exit 2)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("mutator_name", "expected_gate", "expected_status"),
    [
        ("corr_vol_over", 1, rg.GATE_FAIL),
        ("corr_size_low", 1, rg.GATE_FAIL),
        ("to10_5d_over", 1, rg.GATE_FAIL),
        ("factors_missing", 1, rg.GATE_MISSING),
        ("cagr_14_99", 2, rg.GATE_FAIL),
        ("mdd_12_01", 3, rg.GATE_FAIL),
        ("sharpe_1_199", 4, rg.GATE_FAIL),
        ("calmar_1_299", 5, rg.GATE_FAIL),
        ("yearly_2022_neg", 6, rg.GATE_FAIL),
        ("scale_spread_over", 7, rg.GATE_FAIL),
        ("scale_drop_300m_over", 7, rg.GATE_FAIL),
        ("exec_rejected", 8, rg.GATE_FAIL),
        ("exec_liquidation", 8, rg.GATE_FAIL),
        ("rt_7_of_8", 9, rg.GATE_FAIL),
        ("rt_missing", 9, rg.GATE_MISSING),
        ("pr254_resid_over", 10, rg.GATE_FAIL),
        ("pr254_clean_diff_nonzero", 10, rg.GATE_FAIL),
        ("pr254_missing", 10, rg.GATE_MISSING),
        ("flatness_missing", 11, rg.GATE_MISSING),
        ("flatness_dcal_over", 11, rg.GATE_FAIL),
        ("flatness_if_flip", 11, rg.GATE_FAIL),
        ("seg2_unlocked", 12, rg.GATE_FAIL),
        ("oos_trade_date_leak", 12, rg.GATE_FAIL),
        ("hygiene_warning_nonzero", 13, rg.GATE_FAIL),
        ("hygiene_failed_gate", 13, rg.GATE_FAIL),
        ("hygiene_missing", 13, rg.GATE_MISSING),
    ],
)
def test_single_point_gate_failure_triggers_no_go_exit_2(
    mutator_name: str,
    expected_gate: int,
    expected_status: str,
) -> None:
    kw = _make_passing_kwargs()

    if mutator_name == "corr_vol_over":
        kw["factors"][1]["corr_vol"] = -0.251
    elif mutator_name == "corr_size_low":
        kw["factors"][1]["corr_size"] = 0.319
    elif mutator_name == "to10_5d_over":
        kw["factors"][1]["to10_5d"] = 0.181
    elif mutator_name == "factors_missing":
        kw["factors"] = []
    elif mutator_name == "cagr_14_99":
        kw["base"]["cagr_pct"] = 14.99
    elif mutator_name == "mdd_12_01":
        kw["base"]["mdd_pct"] = 12.01
    elif mutator_name == "sharpe_1_199":
        kw["base"]["sharpe"] = 1.199
    elif mutator_name == "calmar_1_299":
        kw["base"]["calmar"] = 1.299
    elif mutator_name == "yearly_2022_neg":
        kw["base"]["yearly_pct"][2022] = -0.05
        kw["base"]["pos_years_count"] = 5
    elif mutator_name == "scale_spread_over":
        kw["redteam"]["gates"]["RT-G4"]["spread_50_200_pct"] = 0.305
    elif mutator_name == "scale_drop_300m_over":
        kw["redteam"]["gates"]["RT-G4"]["drop_100_to_300_r3a_pct"] = 0.405
    elif mutator_name == "exec_rejected":
        kw["base"]["rejected"] = 1
    elif mutator_name == "exec_liquidation":
        kw["redteam"]["gates"]["RT-G1"]["max_liquidations"] = 1
    elif mutator_name == "rt_7_of_8":
        kw["redteam"]["gates"]["RT-G7"]["pass"] = False
    elif mutator_name == "rt_missing":
        kw["redteam"] = None
        kw["present_rt_cells"] = ["100m_r1"]
    elif mutator_name == "pr254_resid_over":
        kw["pr254_evals"][9001]["residual_after_delist_unround_bps"] = 0.055
    elif mutator_name == "pr254_clean_diff_nonzero":
        kw["pr254_evals"][9001]["clean_closed_stock_max_abs_diff_yuan"] = 0.0005
    elif mutator_name == "pr254_missing":
        kw["pr254_evals"] = None
    elif mutator_name == "flatness_missing":
        kw["flatness_neighbors"] = []
    elif mutator_name == "flatness_dcal_over":
        kw["flatness_neighbors"][0]["calmar"] = 1.385  # |1.385 - 1.421| = 0.036 > 0.03
    elif mutator_name == "flatness_if_flip":
        kw["flatness_neighbors"][1]["if_flips"] = 1
    elif mutator_name == "seg2_unlocked":
        kw["study24_check"]["seg2_locked"] = False
        kw["study24_check"]["status"] = "FAIL"
        kw["study24_check"]["seg2_unlocked_at"] = "2026-12-27T19:00:00Z"
    elif mutator_name == "oos_trade_date_leak":
        kw["max_trade_date"] = _fake_oos_date("01-15")
    elif mutator_name == "hygiene_warning_nonzero":
        kw["hygiene_report"]["gates"]["G4"]["doc_personal_link_warning_total"] = 1
    elif mutator_name == "hygiene_failed_gate":
        kw["hygiene_report"]["overall_status"] = "FAIL"
        kw["hygiene_report"]["failed_gates"] = ["G3"]
    elif mutator_name == "hygiene_missing":
        kw["hygiene_report"] = None

    res = rg.evaluate_candidate_release_gates(**kw)
    assert res["verdict"] == rg.VERDICT_NO_GO
    assert res["exit_code"] == rg.EXIT_NO_GO
    gate = _gate_by_num(res, expected_gate)
    assert gate["status"] == expected_status

    if mutator_name == "flatness_missing":
        assert "MISSING/NEEDS_FLATNESS" in gate["actual"]
        assert gate["metrics"]["needs_flatness"] is True
    if mutator_name == "cagr_14_99":
        assert gate["delta"] == pytest.approx(-0.01, abs=1e-6)
    if mutator_name == "sharpe_1_199":
        assert gate["delta"] == pytest.approx(-0.001, abs=1e-6)


# ---------------------------------------------------------------------------
# 3. Preset Structure, CLI Argument Helpers & End-to-End Exit Codes
# ---------------------------------------------------------------------------
def test_champions_preset_structure_and_flatness_wiring() -> None:
    specs = rg.build_champions_candidate_specs()
    assert [s["base_bt"] for s in specs] == [2255, 2332, 2331]
    by_bt = {s["base_bt"]: s for s in specs}

    # All 3 champions carry full 8-cell Red-Team grids
    for bt in (2255, 2332, 2331):
        assert len(by_bt[bt]["grid"]) == 8
        assert len(by_bt[bt]["pr254_bt_ids"]) == 4
        assert len(by_bt[bt]["factor_ids"]) == 2

    # All 3 champions carry verified non-tuning FG-11 flatness neighbors (H22 + H27)
    assert by_bt[2255]["flatness_bts"] == [2355, 2357]
    assert by_bt[2332]["flatness_bts"] == [2342, 2341]
    assert by_bt[2331]["flatness_bts"] == [2356, 2358, 2354]


def test_parse_rt_map_formats_and_cli_exit_codes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Comma pairs
    m1 = rg._parse_rt_map("50m_r1=2337, 100m_r1=2332")
    assert m1 == {"50m_r1": 2337, "100m_r1": 2332}

    # 2. Inline JSON
    m2 = rg._parse_rt_map('{"50m_r1": 2337, "100m_r1": 2332}')
    assert m2 == m1

    # 3. @file.json
    rt_file = tmp_path / "rt.json"
    rt_file.write_text(json.dumps(m1), encoding="utf-8")
    assert rg._parse_rt_map(f"@{rt_file}") == m1

    # 4. End-to-end main() returns 0 on GO and 2 on NO-GO and writes artifacts
    go_cand = rg.evaluate_candidate_release_gates(**_make_passing_kwargs())
    go_pkg = rg.summarize_release_package(
        [go_cand], hygiene_checked=True, pr254_checked=True, study24_checked=True
    )
    monkeypatch.setattr(rg, "run_live_release_gate", lambda **_kw: go_pkg)
    out_json = tmp_path / "go.json"
    out_md = tmp_path / "go.md"
    rc_go = rg.main(
        [
            "--bt-id",
            "9001",
            "--check-pr254",
            "--check-hygiene",
            "--check-study24",
            "--out-json",
            str(out_json),
            "--out-md",
            str(out_md),
        ]
    )
    assert rc_go == 0
    assert json.loads(out_json.read_text(encoding="utf-8"))["overall_verdict"] == "GO"
    assert "审批摘要" in out_md.read_text(encoding="utf-8")

    # NO-GO via --candidate-json
    kw_fail = _make_passing_kwargs()
    kw_fail["base"]["cagr_pct"] = 14.48
    nogo_cand = rg.evaluate_candidate_release_gates(**kw_fail)
    nogo_pkg = rg.summarize_release_package(
        [nogo_cand], hygiene_checked=True, pr254_checked=True, study24_checked=True
    )
    monkeypatch.setattr(rg, "run_live_release_gate", lambda **_kw: nogo_pkg)
    cand_json = tmp_path / "cand.json"
    cand_json.write_text(json.dumps({"base_bt": 2331, "factor_ids": [68490, 66308]}), encoding="utf-8")
    rc_nogo = rg.main(["--candidate-json", str(cand_json), "--json"])
    assert rc_nogo == 2


def test_zero_env_release_gate_and_eod_helpers_never_write_inside_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tempfile

    import v2_eod_reconcile as eod

    for var in ("RIDGEFORD_EXPORT_BASE", "RIDGEFORD_IDX_CSV", "RIDGEFORD_LIQ_CSV"):
        monkeypatch.delenv(var, raising=False)

    fake_tmp = tmp_path / "os_tmp"
    fake_tmp.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(fake_tmp))

    # CLI defaults defer to runtime out-of-repo resolution
    rg_args = rg.build_arg_parser().parse_args(["--preset", "champions"])
    assert rg_args.export_base is None
    assert rg_args.idx_csv is None
    assert rg_args.liq_csv is None

    eod_args = eod.build_arg_parser().parse_args(["--preset", "champions"])
    assert eod_args.export_base is None

    # Release gate helper resolves export_base strictly outside repo root
    seen_export_bases: list[Path] = []

    def _fake_run_audit(**kwargs: Any) -> dict[str, Any]:
        seen_export_bases.append(Path(kwargs["export_base"]))
        return {
            "tiers": [{"redteam": None}],
            "pr254_audits": {},
        }

    monkeypatch.setattr(rg, "run_audit", _fake_run_audit)
    monkeypatch.setattr(rg, "fetch_combines_by_factor_id", lambda _s: {})
    monkeypatch.setattr(
        rg,
        "extract_run_record",
        lambda rid, _s: {
            "id": rid,
            "cagr": 0.14,
            "max_dd": 0.10,
            "sharpe": 1.10,
            "calmar": 1.35,
            "pos_years": 6,
            "total_years": 6,
            "yearly": [{"year": y, "ret": 0.10} for y in range(2019, 2025)],
            "rejected": 0,
            "liquidations": 0,
            "telemetry": {"if_flips": 0},
        },
    )
    monkeypatch.setattr(rg, "_extract_factor_ids_from_backtest", lambda _bt, _s: [])
    monkeypatch.setattr(rg, "_extract_max_trade_date", lambda _bt, _s: "2024-12-31")

    had_scratch_before = (ROOT / "scratch").exists()
    pkg = rg.run_live_release_gate(
        candidates_spec=[
            {
                "tier_id": "t1",
                "label": "BT#9001",
                "role": "BT#9001",
                "track": "track1",
                "base_bt": 9001,
                "grid": {},
                "pr254_bt_ids": [9001],
                "factor_ids": [],
                "flatness_bts": [],
            }
        ],
        study=24,
        repo_root=ROOT,
        check_pr254=False,
        check_hygiene=False,
        check_study24=False,
    )
    assert pkg["overall_verdict"] == rg.VERDICT_NO_GO
    assert len(seen_export_bases) == 1
    assert seen_export_bases[0] == fake_tmp / "ridgeford_v2_cache" / "exports"
    assert not seen_export_bases[0].resolve().is_relative_to(ROOT.resolve())

    # EOD patrol helper resolves export_base strictly outside repo root
    eod_seen_bases: list[Path] = []
    monkeypatch.setattr(eod, "_hydrate_cached_exports", lambda _ids, base: eod_seen_bases.append(base))
    monkeypatch.setattr(eod, "run_pr254_with_delist", lambda _ids, _s, _b: {})
    monkeypatch.setattr(eod, "load_export_bundle", lambda _id, _s, _b: ({}, None))

    eod_res = eod.run_eod_patrol(
        study=24,
        targets=[],
        export_base=None,
        study_guard_override={"study_id": 24, "seg2_status": "LOCKED", "seg2_unlocked_at": None},
    )
    assert eod_res["exit_code"] == eod.EXIT_OK
    assert eod_seen_bases == [fake_tmp / "ridgeford_v2_cache" / "exports"]
    assert not eod_seen_bases[0].resolve().is_relative_to(ROOT.resolve())
    assert (ROOT / "scratch").exists() == had_scratch_before
