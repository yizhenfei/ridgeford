"""Offline unit tests for scripts/v2_m2_intake_pipeline.py (zero live backtests)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import v2_m2_intake_pipeline as pipe
from v2_redteam_stress_suite import assert_oos_clean


# ---------------------------------------------------------------------------
# Helpers for synthetic payloads
# ---------------------------------------------------------------------------
def _make_study_payload(
    study_id: int = 24,
    *,
    seg2_unlocked_at: str | None = None,
    current_segment_seq: int = 1,
    fee_bps: float = 15.0,
) -> dict[str, Any]:
    return {
        "study": {
            "id": study_id,
            "name": "ridgeford_abs_v2",
            "fee_bps": fee_bps,
            "current_segment_seq": current_segment_seq,
            "segments": [
                {"seq": 1, "start_date": "2018-01-02", "end_date": "2024-12-31", "unlocked_at": "2026-12-26T13:40:44Z"},
                {"seq": 2, "start_date": "2025-01-02", "end_date": None, "unlocked_at": seg2_unlocked_at},
            ],
        }
    }


def _make_factor_payload(
    fid: int,
    name: str,
    *,
    corr_vol: float = -0.24,
    corr_size: float = 0.34,
    to10_5d: float = 0.13,
    fee_bps: float = 15.0,
    end_date: str = "2024-12-31",
) -> dict[str, Any]:
    return {
        "factor": {"id": fid, "name": name, "kind": "linear", "status": "evaluated"},
        "eval": {
            "corr_vol": corr_vol,
            "corr_size": corr_size,
            "top10_one_sided_turnover_5d": to10_5d,
            "fee_bps": fee_bps,
            "end_date": end_date,
        },
    }


def _make_combine_entry(fid: int, *, post_neutralize: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "id": 3000 + fid,
        "result_factor_id": fid,
        "combine_config": {"post_neutralize": post_neutralize},
    }


def _baseline_rt_kwargs() -> dict[str, Any]:
    """All-green baseline metrics sitting comfortably inside RT-G1..RT-G8."""
    return {
        "max_rejected": 0,
        "max_liquidations": 0,
        "slip_slope_per_5bps_pct": -0.320,
        "stress25_mdd_pct": 9.91,
        "stress25_pos_years": 6,
        "fut_drag_slope_per_tick_pct": -0.0385,
        "spread_50_200_pct": 0.052,
        "drop_100_to_300_r3a_pct": 0.037,
        "ic_vol_share_200m_r1_pct": 0.918,
        "ic_vol_share_300m_r3a_pct": 0.395,
        "max_d0_pct": 1.39,
        "max_fallbacks": 0,
        "worst_pos_years": 6,
        "worst_mdd_pct": 9.75,
        "worst_loss_vs_base_pct": 0.620,
        "p10_amt_wan": 4723.0,
        "p5_amt_wan": 4017.0,
        "vr_p95_200m_pct": 1.562,
        "recovery_tdays_200m": 24,
        "max_open_mu_pct": 44.19,
        "max_eod_mu_924_pct": 49.82,
        "min_maint_cov_x": 3.01,
    }


# ---------------------------------------------------------------------------
# 1. 3-Slot Weight Normalization
# ---------------------------------------------------------------------------
def test_resolve_slot_weights_standard_and_boundaries() -> None:
    assert pipe.resolve_slot_weights(0, 0) == pytest.approx((1.0, 0.0, 0.0))
    assert pipe.resolve_slot_weights(40, 0) == pytest.approx((0.60, 0.40, 0.0))
    assert pipe.resolve_slot_weights(33, 33) == pytest.approx((0.34, 0.33, 0.33))
    assert pipe.resolve_slot_weights(40, 60) == pytest.approx((0.0, 0.40, 0.60))


def test_resolve_slot_weights_overflow_and_negative() -> None:
    wa, wb, wc = pipe.resolve_slot_weights(80, 40)
    assert wa == 0.0
    assert wb == pytest.approx(2.0 / 3.0)
    assert wc == pytest.approx(1.0 / 3.0)
    assert wa + wb + wc == pytest.approx(1.0)

    with pytest.raises(ValueError):
        pipe.resolve_slot_weights(-5, 20)
    with pytest.raises(ValueError):
        pipe.resolve_slot_weights(20, -1)


# ---------------------------------------------------------------------------
# 2. 3-Tier Capital Split, Safety Band & >=200M R3a Iron Rules
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("h", [30, 40, 45, 50])
def test_capital_policy_h_le_50_locks_85_15_fmin_1250(h: int) -> None:
    pol, viols = pipe.resolve_capital_policy(h, 100)
    assert viols == []
    assert pol.stock_share == pytest.approx(0.85)
    assert pol.fut_share == pytest.approx(0.15)
    assert (pol.fut_target_share_bps, pol.fut_min_share_bps, pol.fut_max_share_bps) == (1500, 1250, 1900)
    assert pol.roll_policy == "FIXED_D_MINUS"
    assert pol.roll_lead_days == 5


@pytest.mark.parametrize("h", [60, 70])
def test_capital_policy_h_ge_60_locks_80_20_fmin_1600(h: int) -> None:
    pol, viols = pipe.resolve_capital_policy(h, 100)
    assert viols == []
    assert pol.stock_share == pytest.approx(0.80)
    assert pol.fut_share == pytest.approx(0.20)
    assert (pol.fut_target_share_bps, pol.fut_min_share_bps, pol.fut_max_share_bps) == (2000, 1600, 2500)


def test_capital_policy_rejects_fmin_1150_trap_and_85_15_at_h60() -> None:
    # Rejects 1150 trap on h=50%
    _, viols_1150 = pipe.resolve_capital_policy(50, 100, fut_min_share_bps=1150)
    assert any("1250" in v for v in viols_1150)

    # Rejects 85/15 on h=60% (BT#2218 924 EOD 77.52% breach)
    _, viols_h60 = pipe.resolve_capital_policy(60, 100, stock_share=0.85, fut_min_share_bps=1250)
    assert len(viols_h60) == 2
    assert any("80/20" in v for v in viols_h60)
    assert any("1600" in v for v in viols_h60)


def test_capital_policy_ge_200m_forces_r3a_except_rt_probe() -> None:
    pol200, viols200 = pipe.resolve_capital_policy(50, 200)
    assert viols200 == []
    assert pol200.roll_policy == "STAGGERED"
    assert (pol200.roll_lead_days, pol200.roll_split_days) == (4, 3)

    # Rejects FIXED_D_MINUS at 200M/300M for production
    _, viols_bad = pipe.resolve_capital_policy(50, 200, roll_policy="FIXED_D_MINUS")
    assert any("R3a" in v for v in viols_bad)

    # Allows R1 probe explicitly when flagged for RT-G5 200m_r1 diagnostic cell
    pol_probe, viols_probe = pipe.resolve_capital_policy(
        50, 200, roll_policy="FIXED_D_MINUS", is_redteam_r1_probe=True
    )
    assert viols_probe == []
    assert pol_probe.roll_policy == "FIXED_D_MINUS"


# ---------------------------------------------------------------------------
# 3. Dual-Track Factor Admission & Anti-Double-Ortho
# ---------------------------------------------------------------------------
def test_factor_preflight_track1_pass_and_boundaries() -> None:
    f_ok = _make_factor_payload(
        70001, "v2_m2_leg_pn_ss_lb60", corr_vol=-0.2500, corr_size=0.3200, to10_5d=0.1800, fee_bps=15.0
    )
    rep = pipe.evaluate_factor_preflight(f_ok, _make_combine_entry(70001, post_neutralize={"style": "vol"}))
    assert rep["passed"] is True
    assert rep["assigned_track"] == "track1"
    assert rep["has_native_post_neutralize"] is True
    assert rep["errors"] == []


def test_factor_preflight_track1_rejects_corr_vol_over_025_and_allows_track2_flag() -> None:
    f_bad = _make_factor_payload(
        70002, "v2_bl1_s20_pn_ss", corr_vol=-0.2501, corr_size=0.33, to10_5d=0.15, fee_bps=15.0
    )
    rep_strict = pipe.evaluate_factor_preflight(f_bad, allow_track2_reference=False)
    assert rep_strict["passed"] is False
    assert rep_strict["assigned_track"] == "track1_rejected"
    assert any("TRACK 1 HARD GATE FAIL" in e for e in rep_strict["errors"])

    rep_t2 = pipe.evaluate_factor_preflight(f_bad, allow_track2_reference=True)
    assert rep_t2["passed"] is True
    assert rep_t2["assigned_track"] == "track2_reference"
    assert any("TRACK 2 REFERENCE" in w for w in rep_t2["warnings"])


def test_factor_preflight_rejects_corr_size_turnover_fee_and_grandfathers_66259() -> None:
    f_low_size = _make_factor_payload(70003, "low_size", corr_size=0.3199)
    assert pipe.evaluate_factor_preflight(f_low_size)["passed"] is False

    f_high_to = _make_factor_payload(70004, "high_to", to10_5d=0.1801)
    assert pipe.evaluate_factor_preflight(f_high_to)["passed"] is False

    f_zero_fee = _make_factor_payload(70005, "zero_fee", fee_bps=0.0)
    assert pipe.evaluate_factor_preflight(f_zero_fee)["passed"] is False

    # Grandfathered Wave-1 anchor F#66259 passes Track 1 with transparent legacy warnings
    f_66259 = _make_factor_payload(
        66259,
        "v2_wave1_fs73_eqrank_pn_vol50",
        corr_vol=-0.2499,
        corr_size=0.3335,
        to10_5d=0.1915,
        fee_bps=0.0,
    )
    rep_exempt = pipe.evaluate_factor_preflight(f_66259)
    assert rep_exempt["passed"] is True
    assert rep_exempt["assigned_track"] == "track1"
    assert len(rep_exempt["warnings"]) == 2

    # Disabling legacy exemption enforces strict 15bps/0.18 on F#66259 as well
    rep_no_exempt = pipe.evaluate_factor_preflight(f_66259, legacy_exempt_ids=set())
    assert rep_no_exempt["passed"] is False
    assert len(rep_no_exempt["errors"]) == 2


def test_anti_double_orthogonalization_guard() -> None:
    f_pn = pipe.evaluate_factor_preflight(
        _make_factor_payload(70010, "cand_clean"),
        _make_combine_entry(70010, post_neutralize={"style": "vol", "controls": "sector_size"}),
    )
    assert pipe.validate_anti_double_ortho([f_pn], 0) == []
    errs = pipe.validate_anti_double_ortho([f_pn], 50)
    assert len(errs) == 1
    assert "DOUBLE-ORTHO" in errs[0]

    # Non-PN factor allows strategy-level vol_ortho fallback
    f_raw = pipe.evaluate_factor_preflight(
        _make_factor_payload(70011, "raw_factor"),
        _make_combine_entry(70011, post_neutralize=None),
    )
    assert pipe.validate_anti_double_ortho([f_raw], 50) == []


# ---------------------------------------------------------------------------
# 4. OOS Firewall & PnL Identity Closure Assertions
# ---------------------------------------------------------------------------
def test_oos_firewall_blocks_unlocked_seg2_and_2025_dates() -> None:
    ok_guard = pipe.validate_study_guard_payload(_make_study_payload(24), 24)
    assert ok_guard["seg2_status"] == "LOCKED"

    with pytest.raises(AssertionError, match="Seg2 is UNLOCKED"):
        pipe.validate_study_guard_payload(
            _make_study_payload(24, seg2_unlocked_at="2026-12-28T00:00:00Z"), 24
        )

    with pytest.raises(AssertionError, match="current_segment_seq"):
        pipe.validate_study_guard_payload(_make_study_payload(24, current_segment_seq=2), 24)

    with pytest.raises(AssertionError, match="OOS FIREWALL VIOLATION"):
        pipe.evaluate_factor_preflight(
            _make_factor_payload(70099, "leaked_oos", end_date="2025-01-02")
        )

    assert_oos_clean(["2019-01-02", "2024-12-31"], "clean_is")
    with pytest.raises(AssertionError, match="OOS FIREWALL VIOLATION"):
        assert_oos_clean(["2024-12-31", "2025-01-02"], "leaked_curve")


def test_pnl_identity_closure_assertion() -> None:
    assert pipe.assert_pnl_identity_closed({"identity_err_wan": 0.008}, 2167) == pytest.approx(0.008)
    assert pipe.assert_pnl_identity_closed({"identity_err_wan": -0.05}, 2167) == pytest.approx(-0.05)
    with pytest.raises(AssertionError, match="PNL IDENTITY CLOSURE VIOLATION"):
        pipe.assert_pnl_identity_closed({"identity_err_wan": 0.051}, 9999)


# ---------------------------------------------------------------------------
# 5. RT-G1..RT-G8 Boundary Threshold Logic
# ---------------------------------------------------------------------------
def test_rt_gates_all_pass_baseline() -> None:
    res = pipe.evaluate_rt_gates_pure(**_baseline_rt_kwargs())
    assert res["passed_gates"] == "8/8"
    assert res["all_passed"] is True


@pytest.mark.parametrize(
    ("gate_id", "override"),
    [
        ("RT-G1", {"max_rejected": 1}),
        ("RT-G1", {"max_liquidations": 1}),
        ("RT-G2", {"slip_slope_per_5bps_pct": -0.401}),
        ("RT-G2", {"stress25_mdd_pct": 12.01}),
        ("RT-G2", {"stress25_pos_years": 5}),
        ("RT-G3", {"fut_drag_slope_per_tick_pct": -0.0601}),
        ("RT-G4", {"spread_50_200_pct": 0.301}),
        ("RT-G4", {"drop_100_to_300_r3a_pct": 0.401}),
        ("RT-G5", {"ic_vol_share_200m_r1_pct": 1.001}),
        ("RT-G5", {"ic_vol_share_300m_r3a_pct": 0.501}),
        ("RT-G5", {"max_d0_pct": 2.01}),
        ("RT-G5", {"max_fallbacks": 1}),
        ("RT-G6", {"worst_pos_years": 5}),
        ("RT-G6", {"worst_mdd_pct": 12.01}),
        ("RT-G6", {"worst_loss_vs_base_pct": 1.001}),
        ("RT-G7", {"p10_amt_wan": 2499.9}),
        ("RT-G7", {"p5_amt_wan": 1799.9}),
        ("RT-G7", {"vr_p95_200m_pct": 3.01}),
        ("RT-G7", {"recovery_tdays_200m": 46}),
        ("RT-G7", {"recovery_tdays_200m": None}),
        ("RT-G8", {"max_open_mu_pct": 60.01}),
        ("RT-G8", {"max_eod_mu_924_pct": 75.01}),
        ("RT-G8", {"min_maint_cov_x": 1.99}),
    ],
)
def test_rt_gates_individual_failure_boundaries(gate_id: str, override: dict[str, Any]) -> None:
    kw = _baseline_rt_kwargs()
    kw.update(override)
    res = pipe.evaluate_rt_gates_pure(**kw)
    assert res["gates"][gate_id]["pass"] is False
    assert res["passed_gates"] == "7/8"
    assert res["all_passed"] is False


# ---------------------------------------------------------------------------
# 6. CLI Parsing, Dry-Run Command Generation & Run-Mode Circuit Breaker
# ---------------------------------------------------------------------------
def test_build_suite_commands_3slot_and_redteam_8cell() -> None:
    # Single-run 3-slot at 200M h=60% -> auto-enforces 80/20 fmin=1600 + R3a
    specs, viols = pipe.build_suite_commands(
        study=24,
        build_id=58,
        name_prefix="v2m2_3leg",
        alpha_id=66283,
        alpha_b_id=66285,
        alpha_c_id=66999,
        wb_pct=35,
        wc_pct=30,
        hedge_ratio_pct=60,
        capital_m=200,
        include_redteam_suite=False,
    )
    assert viols == []
    assert len(specs) == 1
    cmd = specs[0]["cmd"]
    assert "--build-id" in cmd and cmd[cmd.index("--build-id") + 1] == "58"
    assert "alpha=66283" in cmd
    assert "alpha_b=66285" in cmd
    assert "alpha_c=66999" in cmd
    assert "stock:160000000" in cmd
    assert "index_futures:40000000" in cmd
    assert "fut_min_share_bps=1600" in cmd
    assert "roll_policy=STAGGERED" in cmd
    assert "roll_lead_days=4" in cmd
    assert "vol_ortho_lambda_pct=0" in cmd
    assert "weight_mode=EQUAL" in cmd
    assert "dd_guard_enabled=false" in cmd

    # 8-cell Red-Team suite at h=40% -> all 8 cells enforce 85/15 fmin=1250
    rt_specs, rt_viols = pipe.build_suite_commands(
        study=24,
        build_id=58,
        name_prefix="v2m2_h40",
        alpha_id=66259,
        alpha_b_id=66283,
        alpha_c_id=None,
        wb_pct=40,
        wc_pct=0,
        hedge_ratio_pct=40,
        capital_m=100,
        include_redteam_suite=True,
    )
    assert rt_viols == []
    assert len(rt_specs) == 8
    cells = {s["cell"]: s for s in rt_specs}
    assert set(cells.keys()) == {
        "50m_r1",
        "100m_r1",
        "200m_r1",
        "200m_r3a",
        "300m_r3a",
        "100m_25bps_r1",
        "100m_3t_r1",
        "worst_200m_25bps_3t_r3a",
    }
    assert "fut_min_share_bps=1250" in cells["100m_r1"]["cmd"]
    assert "roll_policy=STAGGERED" in cells["300m_r3a"]["cmd"]
    assert "roll_policy=FIXED_D_MINUS" in cells["200m_r1"]["cmd"]
    assert "25" == cells["worst_200m_25bps_3t_r3a"]["cmd"][
        cells["worst_200m_25bps_3t_r3a"]["cmd"].index("--slippage-bps") + 1
    ]


def test_run_mode_trips_circuit_breaker_on_preflight_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(pipe, "fetch_study_json", lambda _s: _make_study_payload(24))
    monkeypatch.setattr(
        pipe,
        "fetch_factor_json",
        lambda fid, _s: _make_factor_payload(fid, "bad_vol", corr_vol=-0.3635, fee_bps=15.0),
    )
    monkeypatch.setattr(pipe, "fetch_combines_by_factor_id", lambda _s: {})

    submit_called = False

    def _never_submit(_cmd: list[str]) -> int:
        nonlocal submit_called
        submit_called = True
        return 9999

    with pytest.raises(RuntimeError, match="PREFLIGHT CIRCUIT BREAKER TRIPPED"):
        pipe.run_end_to_end(
            preflight_kwargs={
                "study": 24,
                "build_id": 58,
                "alpha_id": 66268,
                "alpha_b_id": None,
                "alpha_c_id": None,
                "wb_pct": 0,
                "wc_pct": 0,
                "hedge_ratio_pct": 50,
                "capital_m": 100,
                "top_k": 120,
                "hold_buffer_k": 350,
                "vol_ortho_lambda_pct": 0,
                "name_prefix": "blocked_test",
                "include_redteam_suite": False,
                "allow_track2_reference": False,
                "no_legacy_exempt": False,
            },
            export_base=tmp_path,
            idx_csv=tmp_path / "idx.csv",
            liq_csv=None,
            check_pr254=False,
            submit_fn=_never_submit,
        )
    assert submit_called is False


def test_cli_preflight_mocked_pass_and_fail_exit_codes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(pipe, "fetch_study_json", lambda _s: _make_study_payload(24))
    monkeypatch.setattr(
        pipe,
        "fetch_combines_by_factor_id",
        lambda _s: {
            66283: _make_combine_entry(66283, post_neutralize={"style": "vol"}),
            66285: _make_combine_entry(66285, post_neutralize={"style": "vol"}),
            66268: _make_combine_entry(66268, post_neutralize={"style": "vol"}),
        },
    )

    def _fake_factor(fid: int, _s: int) -> dict[str, Any]:
        if fid == 66268:
            return _make_factor_payload(fid, "f66268_pn", corr_vol=-0.3635, corr_size=0.3239, to10_5d=0.1775, fee_bps=15.0)
        return _make_factor_payload(fid, f"f{fid}_pn", corr_vol=-0.24, corr_size=0.34, to10_5d=0.13, fee_bps=15.0)

    monkeypatch.setattr(pipe, "fetch_factor_json", _fake_factor)

    out_json = tmp_path / "pre_ok.json"
    out_md = tmp_path / "pre_ok.md"
    rc_ok = pipe.main(
        [
            "--mode",
            "preflight",
            "--alpha",
            "66283",
            "--alpha-b",
            "66285",
            "--wb",
            "60",
            "--hedge-ratio",
            "50",
            "--out-json",
            str(out_json),
            "--out-md",
            str(out_md),
        ]
    )
    assert rc_ok == 0
    saved = json.loads(out_json.read_text(encoding="utf-8"))
    assert saved["passed"] is True
    assert saved["freeze_eligible"] is True
    assert "v2-M2 Preflight Admission Report (PASS)" in out_md.read_text(encoding="utf-8")

    # Track 1 rejection returns exit code 2
    rc_fail = pipe.main(
        ["--mode", "preflight", "--alpha", "66268", "--hedge-ratio", "50"]
    )
    assert rc_fail == 2


def test_render_audit_markdown_dual_track_separation() -> None:
    sample = {
        "mode": "audit",
        "study_guard": {
            "study_id": 24,
            "name": "ridgeford_abs_v2",
            "seg2_status": "LOCKED",
            "seg2_unlocked_at": None,
        },
        "oos_cutoff": "2025-01-01",
        "pnl_identity_max_err_wan": 0.05,
        "tiers": [
            {
                "tier_id": "t1",
                "label": "Track1 Champ",
                "track": "track1",
                "base_summary": {
                    "bt": 2167,
                    "label": "Track1 Champ",
                    "cagr_pct": 12.16,
                    "mdd_pct": 9.64,
                    "sharpe": 0.984,
                    "calmar": 1.262,
                    "pos_years": "6/6",
                    "yearly_pct": {2022: 4.04},
                    "stress": {
                        k: {"ret_pct": -1.0, "mdd_pct": 8.0} for k in pipe.CANONICAL_STRESS_KEYS
                    },
                    "pnl_identity": {
                        "stock_net_wan": 13213.0,
                        "spot_hedge_wan": -1846.0,
                        "basis_drag_wan": -1956.0,
                        "tot_pnl_wan": 9410.0,
                        "identity_err_wan": 0.008,
                    },
                    "v22_gaps": {
                        "cagr_gap_to_15pct": -2.84,
                        "mdd_margin_to_12pct": 2.36,
                        "sharpe_gap_to_1p20": -0.216,
                        "calmar_gap_to_1p30": -0.038,
                        "pos_years_ok": True,
                        "core_gates_passed": 2,
                    },
                    "squeeze_924": {"eod_peak_mu_924_pct": 49.55, "min_maint_cov_x": 3.03},
                },
                "redteam": None,
            },
            {
                "tier_id": "t2",
                "label": "Track2 Ref",
                "track": "track2_reference",
                "base_summary": {
                    "bt": 2110,
                    "label": "Track2 Ref",
                    "cagr_pct": 12.52,
                    "mdd_pct": 11.74,
                    "sharpe": 0.970,
                    "calmar": 1.066,
                    "pos_years": "6/6",
                    "yearly_pct": {2022: 2.29},
                    "stress": {
                        k: {"ret_pct": -2.0, "mdd_pct": 11.0} for k in pipe.CANONICAL_STRESS_KEYS
                    },
                    "pnl_identity": {
                        "stock_net_wan": 13505.0,
                        "spot_hedge_wan": -1793.0,
                        "basis_drag_wan": -1944.0,
                        "tot_pnl_wan": 9768.0,
                        "identity_err_wan": 0.005,
                    },
                    "v22_gaps": {
                        "cagr_gap_to_15pct": -2.48,
                        "mdd_margin_to_12pct": 0.26,
                        "sharpe_gap_to_1p20": -0.230,
                        "calmar_gap_to_1p30": -0.234,
                        "pos_years_ok": True,
                        "core_gates_passed": 2,
                    },
                    "squeeze_924": {"eod_peak_mu_924_pct": 69.66, "min_maint_cov_x": 2.15},
                },
                "redteam": None,
            },
        ],
        "pr254_audits": {},
    }
    md = pipe.render_audit_markdown(sample)
    assert "Track 1｜严格合规主轨" in md
    assert "Track 2｜宽松去波参考轨" in md
    assert "Track1 Champ" in md and "Track2 Ref" in md
    assert md.index("Track 1｜严格合规主轨") < md.index("Track 2｜宽松去波参考轨")


# ---------------------------------------------------------------------------
# 7. Refreshed P1* Champion Presets, Partial Red-Team & 3-Slot Hot-Standby
# ---------------------------------------------------------------------------
def test_canonical_and_legacy_presets_structure() -> None:
    champ_bts = [t["base_bt"] for t in pipe.CANONICAL_CHAMPION_TIERS]
    assert champ_bts == [2255, 2332, 2331]
    assert len(pipe.CANONICAL_CHAMPION_TIERS[0]["grid"]) == 8
    assert pipe.CANONICAL_CHAMPION_TIERS[0]["grid"] == {
        "50m_r1": 2261,
        "100m_r1": 2255,
        "200m_r1": 2264,
        "200m_r3a": 2262,
        "300m_r3a": 2263,
        "100m_25bps_r1": 2266,
        "100m_3t_r1": 2265,
        "worst_200m_25bps_3t_r3a": 2267,
    }
    assert len(pipe.CANONICAL_CHAMPION_TIERS[1]["grid"]) == 8
    assert pipe.CANONICAL_CHAMPION_TIERS[1]["grid"] == {
        "50m_r1": 2337,
        "100m_r1": 2332,
        "200m_r1": 2338,
        "200m_r3a": 2335,
        "300m_r3a": 2339,
        "100m_25bps_r1": 2343,
        "100m_3t_r1": 2340,
        "worst_200m_25bps_3t_r3a": 2333,
    }
    assert len(pipe.CANONICAL_CHAMPION_TIERS[2]["grid"]) == 8
    assert pipe.CANONICAL_CHAMPION_TIERS[2]["grid"] == {
        "50m_r1": 2347,
        "100m_r1": 2331,
        "200m_r1": 2344,
        "200m_r3a": 2348,
        "300m_r3a": 2346,
        "100m_25bps_r1": 2334,
        "100m_3t_r1": 2345,
        "worst_200m_25bps_3t_r3a": 2336,
    }
    assert pipe.CANONICAL_CHAMPION_TIERS[0]["flatness_bts"] == [2355, 2357]
    assert pipe.CANONICAL_CHAMPION_TIERS[1]["flatness_bts"] == [2342, 2341]
    assert pipe.CANONICAL_CHAMPION_TIERS[2]["flatness_bts"] == [2356, 2358, 2354]

    legacy_p1ss_bts = [t["base_bt"] for t in pipe.LEGACY_P1SS_CHAMPION_TIERS]
    assert legacy_p1ss_bts == [2255, 2282, 2287]
    assert pipe.LEGACY_P1SS_CHAMPION_TIERS[1]["grid"] == {
        "50m_r1": 2289,
        "100m_r1": 2282,
        "200m_r1": 2293,
        "200m_r3a": 2291,
        "300m_r3a": 2290,
        "100m_25bps_r1": 2296,
        "100m_3t_r1": 2292,
        "worst_200m_25bps_3t_r3a": 2294,
    }
    assert pipe.LEGACY_P1SS_CHAMPION_TIERS[2]["grid"] == {
        "50m_r1": 2309,
        "100m_r1": 2287,
        "200m_r1": 2307,
        "200m_r3a": 2308,
        "300m_r3a": 2306,
        "100m_25bps_r1": 2311,
        "100m_3t_r1": 2310,
        "worst_200m_25bps_3t_r3a": 2302,
    }

    legacy_p1star_bts = [t["base_bt"] for t in pipe.LEGACY_P1STAR_CHAMPION_TIERS]
    assert legacy_p1star_bts == [2255, 2242, 2244]
    assert all(len(t["grid"]) == 8 for t in pipe.LEGACY_P1STAR_CHAMPION_TIERS)

    legacy_bts = [t["base_bt"] for t in pipe.LEGACY_P2_CHAMPION_TIERS]
    assert legacy_bts == [2221, 2167, 2193]
    assert all(len(t["grid"]) == 8 for t in pipe.LEGACY_P2_CHAMPION_TIERS)


def test_evaluate_partial_rt_pure_and_markdown_render() -> None:
    ok_prt = pipe.evaluate_partial_rt_pure(
        present_cells=["100m_r1", "worst_200m_25bps_3t_r3a"],
        max_rejected=0,
        max_liquidations=0,
        worst_pos_years=6,
        worst_mdd_pct=11.44,
        worst_loss_vs_base_pct=0.520,
        p10_amt_wan=4373.0,
        p5_amt_wan=3832.0,
        vr_p95_pct=1.96,
        recovery_tdays=33,
        max_open_mu_pct=34.24,
        max_eod_mu_924_pct=42.69,
        min_maint_cov_x=3.51,
    )
    assert ok_prt["is_partial"] is True
    assert ok_prt["checked_gates"] == "4/4"
    assert ok_prt["all_checked_passed"] is True
    assert len(ok_prt["missing_cells"]) == 6

    bad_prt = pipe.evaluate_partial_rt_pure(
        present_cells=["100m_r1", "worst_200m_25bps_3t_r3a"],
        max_rejected=0,
        max_liquidations=0,
        worst_pos_years=5,
        worst_mdd_pct=12.40,
        worst_loss_vs_base_pct=1.15,
        p10_amt_wan=4373.0,
        p5_amt_wan=3832.0,
        vr_p95_pct=1.96,
        recovery_tdays=33,
        max_open_mu_pct=34.24,
        max_eod_mu_924_pct=42.69,
        min_maint_cov_x=3.51,
    )
    assert bad_prt["gates"]["RT-G6"]["pass"] is False
    assert bad_prt["checked_gates"] == "3/4"
    assert bad_prt["all_checked_passed"] is False

    # Verify Markdown renderer handles partial_redteam cleanly
    ok_prt["worst_summary"] = {"bt": 2248, "cagr_pct": 13.07, "mdd_pct": 11.44}
    payload = {
        "mode": "audit",
        "study_guard": {
            "study_id": 24,
            "name": "ridgeford_abs_v2",
            "seg2_status": "LOCKED",
            "seg2_unlocked_at": None,
        },
        "oos_cutoff": "2025-01-01",
        "pnl_identity_max_err_wan": 0.05,
        "tiers": [
            {
                "tier_id": "balanced_cagr_bt2244",
                "label": "新合规 CAGR 总冠 (P1* h=40%)",
                "track": "track1",
                "base_summary": {
                    "bt": 2244,
                    "label": "新合规 CAGR 总冠 (P1* h=40%)",
                    "cagr_pct": 13.59,
                    "mdd_pct": 11.58,
                    "sharpe": 1.030,
                    "calmar": 1.174,
                    "pos_years": "6/6",
                    "yearly_pct": {2022: 0.57},
                    "stress": {
                        k: {"ret_pct": -1.0, "mdd_pct": 9.0} for k in pipe.CANONICAL_STRESS_KEYS
                    },
                    "pnl_identity": {
                        "stock_net_wan": 14088.0,
                        "spot_hedge_wan": -1576.0,
                        "basis_drag_wan": -1633.0,
                        "tot_pnl_wan": 10879.0,
                        "identity_err_wan": -0.007,
                    },
                    "v22_gaps": {
                        "cagr_gap_to_15pct": -1.41,
                        "mdd_margin_to_12pct": 0.42,
                        "sharpe_gap_to_1p20": -0.170,
                        "calmar_gap_to_1p30": -0.126,
                        "pos_years_ok": True,
                        "core_gates_passed": 2,
                    },
                    "squeeze_924": {"eod_peak_mu_924_pct": 34.24, "min_maint_cov_x": 4.38},
                },
                "redteam": None,
                "partial_redteam": ok_prt,
            }
        ],
        "pr254_audits": {},
    }
    md = pipe.render_audit_markdown(payload)
    assert "Partial PASS" in md
    assert "Partial / Worst-Case Red-Team Verification" in md
    assert "`2248`" in md


def test_recommend_third_leg_grid_profiles_and_auto_classification() -> None:
    s1 = pipe.recommend_third_leg_grid(rho=0.25, net_ir=2.0)
    assert s1["profile"] == "strong_ortho"
    assert [(p["wa_pct"], p["wb_pct"], p["wc_pct"]) for p in s1["grid_points"]] == [
        (34, 33, 33),
        (30, 40, 30),
        (25, 35, 40),
    ]
    assert s1["h11_circuit_breaker_alert"] is False

    s2_rho = pipe.recommend_third_leg_grid(rho=0.35, net_ir=2.4)
    assert s2_rho["profile"] == "moderate_ortho"
    assert [(p["wa_pct"], p["wb_pct"], p["wc_pct"]) for p in s2_rho["grid_points"]] == [
        (35, 45, 20),
        (30, 45, 25),
        (30, 40, 30),
    ]
    s2_ir = pipe.recommend_third_leg_grid(rho=0.20, net_ir=1.7)
    assert s2_ir["profile"] == "moderate_ortho"

    s3_rho = pipe.recommend_third_leg_grid(rho=0.45, net_ir=2.5)
    assert s3_rho["profile"] == "weak_or_corr"
    assert [(p["wa_pct"], p["wb_pct"], p["wc_pct"]) for p in s3_rho["grid_points"]] == [
        (35, 50, 15),
        (35, 55, 10),
    ]
    assert s3_rho["h11_circuit_breaker_alert"] is True

    s3_ir = pipe.recommend_third_leg_grid(rho=0.15, net_ir=1.4)
    assert s3_ir["profile"] == "weak_or_corr"
    assert s3_ir["h11_circuit_breaker_alert"] is True

    with pytest.raises(ValueError):
        pipe.recommend_third_leg_grid()
    with pytest.raises(ValueError):
        pipe.recommend_third_leg_grid(profile="unknown_profile")


def test_cli_preflight_third_leg_hot_standby_grid_generation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(pipe, "fetch_study_json", lambda _s: _make_study_payload(24))
    monkeypatch.setattr(
        pipe,
        "fetch_combines_by_factor_id",
        lambda _s: {
            66283: _make_combine_entry(66283, post_neutralize={"style": "vol"}),
            66308: _make_combine_entry(66308, post_neutralize={"style": "vol"}),
            70081: _make_combine_entry(70081, post_neutralize={"style": "vol"}),
        },
    )
    monkeypatch.setattr(
        pipe,
        "fetch_factor_json",
        lambda fid, _s: _make_factor_payload(fid, f"f{fid}_pn", corr_vol=-0.24, corr_size=0.35, to10_5d=0.14),
    )

    out_json = tmp_path / "h15_strong.json"
    out_md = tmp_path / "h15_strong.md"
    rc = pipe.main(
        [
            "--mode",
            "preflight",
            "--alpha",
            "66283",
            "--alpha-b",
            "66308",
            "--alpha-c",
            "70081",
            "--third-leg-rho",
            "0.20",
            "--third-leg-ir",
            "2.3",
            "--hedge-ratio",
            "50",
            "--name-prefix",
            "v2m2_h15",
            "--out-json",
            str(out_json),
            "--out-md",
            str(out_md),
        ]
    )
    assert rc == 0
    saved = json.loads(out_json.read_text(encoding="utf-8"))
    assert saved["third_leg_recommendation"]["profile"] == "strong_ortho"
    assert len(saved["dry_run_commands"]) == 3
    tags = [c["slot_grid_point"] for c in saved["dry_run_commands"]]
    assert tags == ["34_33_33", "30_40_30", "25_35_40"]
    assert "alpha_b_weight_pct=40" in saved["dry_run_commands"][1]["cmd"]
    assert "alpha_c_weight_pct=30" in saved["dry_run_commands"][1]["cmd"]
    assert "3-Slot `alpha_c` Hot-Standby Discrete Grid Recommendation" in out_md.read_text(encoding="utf-8")

    # Weak profile emits 2 satellite probe commands + H11 dilution circuit-breaker alert
    out_weak = tmp_path / "h15_weak.json"
    rc_w = pipe.main(
        [
            "--mode",
            "preflight",
            "--alpha",
            "66283",
            "--alpha-b",
            "66308",
            "--alpha-c",
            "70081",
            "--third-leg-profile",
            "weak_or_corr",
            "--hedge-ratio",
            "50",
            "--out-json",
            str(out_weak),
        ]
    )
    assert rc_w == 0
    saved_w = json.loads(out_weak.read_text(encoding="utf-8"))
    assert len(saved_w["dry_run_commands"]) == 2
    assert any("H11 DILUTION CIRCUIT BREAKER ALERT" in w for w in saved_w["warnings"])


# ---------------------------------------------------------------------------
# 8. Telemetry Log Dual-Prefix Compatibility (`v2_pre_*:` == `v2_*:`)
# ---------------------------------------------------------------------------
def test_parse_v2_logs_dual_prefix_exact_field_parity() -> None:
    from dataclasses import asdict

    from analyze_v2_stage1bc import parse_v2_logs, v2_telemetry_prefix_pattern

    body_buckets = "days=1455, w_300=22.14%, w_500=34.18%, w_other=43.68%"
    body_hedge = (
        "mode=SHRUNK_MINVAR, roll=STAGGERED, days=1455, mean_if=6.30%, mean_ic=43.70%, "
        "if_share_of_short=12.60%, if_days=100.0%, if_flips=0, mean_b_if=0.145, mean_b_ic=0.812, "
        "mean_net_exp=48.10%, mean_mu=29.40%, peak_mu=41.42%, dd_act=0, dd_days=0, "
        "xfer_fut=35, xfer_stk=11"
    )
    body_rolls = (
        "if_rolls=72, if_d0=1, if_mean_td=3.12, if_vol_share=0.084%, "
        "ic_rolls=72, ic_d0=1, ic_mean_td=3.11, ic_vol_share=0.268%, non_dom_fallbacks=0"
    )
    body_pnl = (
        "stock_net_wan=14776.12, fut_net_wan=-3916.84, exact_spot_if_wan=-312.45, "
        "exact_spot_ic_wan=-1573.21, exact_spot_tot_wan=-1885.66, exact_basis_drag_wan=-2031.18, "
        "ann_drag_on_eq_pct=-2.347%, fut_comm_wan=28.44, stock_ann_to=4.45x, fut_ann_to=6.12x"
    )

    old_logs = "\n".join(
        [
            "2024-12-31 [INFO] ridgeford_abs_v2_pre v2.2.0-pre init: tier=CUSTOM",
            f"2024-12-31 [INFO] v2_pre_buckets: {body_buckets}",
            f"2024-12-31 [INFO] v2_pre_hedge: {body_hedge}",
            f"2024-12-31 [INFO] v2_pre_rolls: {body_rolls}",
            f"2024-12-31 [INFO] v2_pre_pnl_exact: {body_pnl}",
        ]
    )
    new_logs = "\n".join(
        [
            "2024-12-31 [INFO] ridgeford_abs_v2 v2.2.0 init: tier=CUSTOM",
            f"2024-12-31 [INFO] v2_buckets: {body_buckets}",
            f"2024-12-31 [INFO] v2_hedge: {body_hedge}",
            f"2024-12-31 [INFO] v2_rolls: {body_rolls}",
            f"2024-12-31 [INFO] v2_pnl_exact: {body_pnl}",
        ]
    )
    mixed_logs = "\n".join(
        [
            f"v2_buckets: {body_buckets}",
            f"v2_pre_hedge: {body_hedge}",
            f"v2_rolls: {body_rolls}",
            f"v2_pre_pnl_exact: {body_pnl}",
        ]
    )

    tel_old = parse_v2_logs(old_logs)
    tel_new = parse_v2_logs(new_logs)
    tel_mixed = parse_v2_logs(mixed_logs)

    old_dict = asdict(tel_old)
    new_dict = asdict(tel_new)
    assert all(v is not None for v in old_dict.values())
    assert new_dict == old_dict
    assert asdict(tel_mixed) == old_dict

    # Verify shared dual-prefix regex helper across current & future migration tags
    for tag in ("buckets", "hedge", "rolls", "pnl_exact", "daily", "roll", "summary", "transfer"):
        pat = v2_telemetry_prefix_pattern(tag)
        assert pat.search(f"[INFO] v2_pre_{tag}: k=1") is not None
        assert pat.search(f"[INFO] v2_{tag}: k=1") is not None
        assert pat.search(f"other_v2_{tag}: k=1") is None
        assert pat.search(f"v2_pre_{tag}_extra: k=1") is None


# ---------------------------------------------------------------------------
# 9. Out-of-Repo Cache Resolution, 4-Tier Discovery & OOS Bootstrap Firewall
# ---------------------------------------------------------------------------
def _fake_oos_date(month_day: str = "01-02") -> str:
    return "2025-" + month_day


def test_default_cache_and_export_paths_strictly_outside_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tempfile

    for var in ("RIDGEFORD_EXPORT_BASE", "RIDGEFORD_IDX_CSV", "RIDGEFORD_LIQ_CSV"):
        monkeypatch.delenv(var, raising=False)

    exp_default = pipe.resolve_export_base()
    assert exp_default == Path(tempfile.gettempdir()) / "ridgeford_v2_cache" / "exports"
    assert not exp_default.resolve().is_relative_to(ROOT.resolve())

    # CLI > env > temp cache precedence for export_base
    env_exp = tmp_path / "env_exports"
    cli_exp = tmp_path / "cli_exports"
    assert pipe.resolve_export_base(env={"RIDGEFORD_EXPORT_BASE": str(env_exp)}) == env_exp
    assert (
        pipe.resolve_export_base(cli_exp, env={"RIDGEFORD_EXPORT_BASE": str(env_exp)}) == cli_exp
    )

    # Default idx & liq cache paths with clean cache/repo are strictly outside repo root
    empty_cache = tmp_path / "empty_cache"
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    idx_p, idx_src = pipe.resolve_cache_csv_path(
        pipe.IDX_CACHE_FILENAME,
        "RIDGEFORD_IDX_CSV",
        env={},
        cache_root=empty_cache,
        repo_root=empty_repo,
    )
    liq_p, liq_src = pipe.resolve_cache_csv_path(
        pipe.LIQ_CACHE_FILENAME,
        "RIDGEFORD_LIQ_CSV",
        env={},
        cache_root=empty_cache,
        repo_root=empty_repo,
    )
    assert idx_src == "bootstrap" and liq_src == "bootstrap"
    assert idx_p == empty_cache / pipe.IDX_CACHE_FILENAME
    assert liq_p == empty_cache / pipe.LIQ_CACHE_FILENAME
    assert not idx_p.resolve().is_relative_to(ROOT.resolve())
    assert not idx_p.resolve().is_relative_to(empty_repo.resolve())
    assert not liq_p.resolve().is_relative_to(ROOT.resolve())
    assert not liq_p.resolve().is_relative_to(empty_repo.resolve())
    assert not (empty_repo / "scratch").exists()


def test_cache_csv_four_tier_priority_and_readonly_scratch(tmp_path: Path) -> None:
    cache_root = tmp_path / "out_cache"
    repo_root = tmp_path / "fake_repo"
    cli_file = tmp_path / "cli_liq.csv"
    env_file = tmp_path / "env_liq.csv"
    cache_file = cache_root / pipe.LIQ_CACHE_FILENAME
    scratch_file = repo_root / "scratch" / pipe.LIQ_CACHE_FILENAME

    # Tier (d): none exist -> bootstrap target in out-of-repo cache
    p, src = pipe.resolve_cache_csv_path(
        pipe.LIQ_CACHE_FILENAME,
        "RIDGEFORD_LIQ_CSV",
        env={},
        cache_root=cache_root,
        repo_root=repo_root,
    )
    assert (p, src) == (cache_file, "bootstrap")
    assert not (repo_root / "scratch").exists()

    # Tier (c): repo scratch exists -> read-only reuse
    scratch_file.parent.mkdir(parents=True)
    scratch_file.write_text("trade_date,security_id,volume,amount\n", encoding="utf-8")
    p, src = pipe.resolve_cache_csv_path(
        pipe.LIQ_CACHE_FILENAME,
        "RIDGEFORD_LIQ_CSV",
        env={},
        cache_root=cache_root,
        repo_root=repo_root,
    )
    assert (p, src) == (scratch_file, "repo_scratch_readonly")

    # Tier (b): out-of-repo cache beats repo scratch
    cache_file.parent.mkdir(parents=True)
    cache_file.write_text("trade_date,security_id,volume,amount\n", encoding="utf-8")
    p, src = pipe.resolve_cache_csv_path(
        pipe.LIQ_CACHE_FILENAME,
        "RIDGEFORD_LIQ_CSV",
        env={},
        cache_root=cache_root,
        repo_root=repo_root,
    )
    assert (p, src) == (cache_file, "out_of_repo_cache")

    # Tier (a'): env var beats out-of-repo cache
    p, src = pipe.resolve_cache_csv_path(
        pipe.LIQ_CACHE_FILENAME,
        "RIDGEFORD_LIQ_CSV",
        env={"RIDGEFORD_LIQ_CSV": str(env_file)},
        cache_root=cache_root,
        repo_root=repo_root,
    )
    assert (p, src) == (env_file, "env")

    # Tier (a): explicit CLI beats env var
    p, src = pipe.resolve_cache_csv_path(
        pipe.LIQ_CACHE_FILENAME,
        "RIDGEFORD_LIQ_CSV",
        cli_file,
        env={"RIDGEFORD_LIQ_CSV": str(env_file)},
        cache_root=cache_root,
        repo_root=repo_root,
    )
    assert (p, src) == (cli_file, "cli")


def test_idx_and_liq_auto_bootstrap_oos_firewall_and_error_handling(tmp_path: Path) -> None:
    import pandas as pd

    cache_root = tmp_path / "cache"
    repo_root = tmp_path / "repo"
    repo_root.mkdir()

    # 1. Index CSV bootstrap: OOS date (>= 2025-01-01) raises and refuses to persist
    def _fetch_idx_oos(_study: int, out_tmp: Path) -> None:
        out_tmp.write_text(
            "index_id,trade_date,pre_close,open,close\n"
            f"000300.SH,{_fake_oos_date('01-02')},3900.0,3910.0,3920.0\n",
            encoding="utf-8",
        )

    with pytest.raises(AssertionError, match="OOS FIREWALL VIOLATION"):
        pipe.ensure_index_bars_csv(
            24, env={}, cache_root=cache_root, repo_root=repo_root, fetch_fn=_fetch_idx_oos
        )
    assert not (cache_root / pipe.IDX_CACHE_FILENAME).exists()
    assert list(cache_root.glob("*.tmp")) == []
    assert not (repo_root / "scratch").exists()

    # 2. Index CSV bootstrap: clean in-sample persists atomically and caches subsequent reads
    idx_calls = 0

    def _fetch_idx_clean(_study: int, out_tmp: Path) -> None:
        nonlocal idx_calls
        idx_calls += 1
        out_tmp.write_text(
            "index_id,trade_date,pre_close,open,close\n"
            "000300.SH,2024-12-31,3900.0,3910.0,3920.0\n",
            encoding="utf-8",
        )

    df_idx1 = pipe.ensure_index_bars_csv(
        24, env={}, cache_root=cache_root, repo_root=repo_root, fetch_fn=_fetch_idx_clean
    )
    df_idx2 = pipe.ensure_index_bars_csv(
        24, env={}, cache_root=cache_root, repo_root=repo_root, fetch_fn=_fetch_idx_clean
    )
    assert idx_calls == 1
    assert len(df_idx1) == 1 and len(df_idx2) == 1
    assert (cache_root / pipe.IDX_CACHE_FILENAME).is_file()
    assert not (repo_root / "scratch").exists()

    # 3. Liquidity CSV bootstrap: OOS date raises and refuses to persist
    def _fetch_liq_oos(_syms: Any, _start: str, _end: str) -> pd.DataFrame:
        return pd.DataFrame(
            [
                {
                    "trade_date": _fake_oos_date("01-03"),
                    "security_id": "600519.SH",
                    "volume": 1000.0,
                    "amount": 50_000_000.0,
                    "turn": 0.5,
                }
            ]
        )

    with pytest.raises(AssertionError, match="OOS FIREWALL VIOLATION"):
        pipe.ensure_microcap_liq_csv(
            symbols=["600519.SH"],
            env={},
            cache_root=cache_root,
            repo_root=repo_root,
            fetch_fn=_fetch_liq_oos,
        )
    assert not (cache_root / pipe.LIQ_CACHE_FILENAME).exists()
    assert list(cache_root.glob("*.tmp")) == []

    # 4. Liquidity CSV bootstrap: clean in-sample persists to out-of-repo cache and caches reads
    liq_calls = 0

    def _fetch_liq_clean(_syms: Any, _start: str, _end: str) -> pd.DataFrame:
        nonlocal liq_calls
        liq_calls += 1
        return pd.DataFrame(
            [
                {
                    "trade_date": "2024-02-29",
                    "security_id": "600519.SH",
                    "volume": 1000000.0,
                    "amount": 50_000_000.0,
                    "turn": 0.5,
                }
            ]
        )

    df_liq1 = pipe.ensure_microcap_liq_csv(
        symbols=["600519.SH"],
        env={},
        cache_root=cache_root,
        repo_root=repo_root,
        fetch_fn=_fetch_liq_clean,
    )
    df_liq2 = pipe.ensure_microcap_liq_csv(
        symbols=["600519.SH"],
        env={},
        cache_root=cache_root,
        repo_root=repo_root,
        fetch_fn=_fetch_liq_clean,
    )
    assert liq_calls == 1
    assert len(df_liq1) == 1 and len(df_liq2) == 1
    assert (cache_root / pipe.LIQ_CACHE_FILENAME).is_file()
    assert not (repo_root / "scratch").exists()

    # 5. Missing explicit CLI/env path or offline failure raises clear actionable errors
    missing_explicit = tmp_path / "does_not_exist.csv"
    with pytest.raises(FileNotFoundError, match="Explicit micro-cap liquidity CSV"):
        pipe.ensure_microcap_liq_csv(
            missing_explicit, env={}, cache_root=cache_root, repo_root=repo_root
        )

    empty_cache2 = tmp_path / "empty_cache2"
    with pytest.raises(RuntimeError, match="no target backtests or symbols"):
        pipe.ensure_microcap_liq_csv(env={}, cache_root=empty_cache2, repo_root=repo_root)

    with pytest.raises(FileNotFoundError, match="refusing to create cache files inside"):
        pipe.ensure_index_bars_csv(
            24,
            repo_root / "scratch" / pipe.IDX_CACHE_FILENAME,
            env={},
            cache_root=empty_cache2,
            repo_root=repo_root,
        )
    assert not (repo_root / "scratch").exists()


# ---------------------------------------------------------------------------
# 10. `qsuite data daily` Capability Probe & Priority Auto-Bootstrap Branch
# ---------------------------------------------------------------------------
def test_probe_qsuite_data_daily_supported_caching_and_safe_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess

    import v2_redteam_stress_suite as rt

    rt.clear_qsuite_data_daily_probe_cache()

    # 1. Pre-launch `qsuite data --help` (mentions "daily" in descriptions, NOT as subcommand)
    help_without_daily = (
        "Usage: qsuite data [OPTIONS] <COMMAND>\n\n"
        "Commands:\n"
        "  index         Export Study-firewalled index daily bars\n"
        "  market-stats  Export Study-firewalled daily whole-market stats\n"
        "  help          Print this message\n"
    )
    calls = 0

    def _run_no_daily(cmd: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        nonlocal calls
        calls += 1
        assert cmd == ["qsuite", "data", "--help"]
        return subprocess.CompletedProcess(cmd, 0, stdout=help_without_daily, stderr="")

    monkeypatch.setattr(rt.subprocess, "run", _run_no_daily)
    assert pipe.probe_qsuite_data_daily_supported() is False
    # Second call hits process cache (no extra subprocess invocation)
    assert pipe.probe_qsuite_data_daily_supported() is False
    assert calls == 1

    # 2. Post-launch `qsuite data --help` listing `daily` subcommand -> True (cached)
    help_with_daily = (
        "Usage: qsuite data [OPTIONS] <COMMAND>\n\n"
        "Commands:\n"
        "  index         Export Study-firewalled index daily bars\n"
        "  daily         Export Study-firewalled stock daily bars\n"
        "  market-stats  Export Study-firewalled daily whole-market stats\n"
    )

    def _run_with_daily(cmd: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        nonlocal calls
        calls += 1
        return subprocess.CompletedProcess(cmd, 0, stdout=help_with_daily, stderr="")

    monkeypatch.setattr(rt.subprocess, "run", _run_with_daily)
    assert pipe.probe_qsuite_data_daily_supported(force_refresh=True) is True
    assert pipe.probe_qsuite_data_daily_supported() is True
    assert calls == 2

    # 3. Missing binary / timeout safely returns False without raising
    def _run_missing(_cmd: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("qsuite not found")

    monkeypatch.setattr(rt.subprocess, "run", _run_missing)
    assert pipe.probe_qsuite_data_daily_supported(force_refresh=True) is False
    rt.clear_qsuite_data_daily_probe_cache()


def test_liq_bootstrap_falls_back_to_baostock_when_daily_unsupported(tmp_path: Path) -> None:
    import pandas as pd

    cache_root = tmp_path / "cache"
    repo_root = tmp_path / "repo"
    repo_root.mkdir()

    daily_called = False
    bs_called = False

    def _daily_should_not_run(*_a: Any, **_kw: Any) -> pd.DataFrame:
        nonlocal daily_called
        daily_called = True
        raise AssertionError("daily fetcher must not run when probe returns False")

    def _baostock_ok(syms: Any, start: str, end: str) -> pd.DataFrame:
        nonlocal bs_called
        bs_called = True
        assert list(syms) == ["600519.SH"]
        assert (start, end) == ("2023-11-01", "2024-02-29")
        return pd.DataFrame(
            [
                {
                    "trade_date": "2024-02-29",
                    "security_id": "600519.SH",
                    "volume": 1_200_000.0,
                    "amount": 2_000_000_000.0,
                    "turn": 0.42,
                }
            ]
        )

    df = pipe.ensure_microcap_liq_csv(
        study=24,
        symbols=["600519.SH"],
        env={},
        cache_root=cache_root,
        repo_root=repo_root,
        probe_daily_fn=lambda: False,
        daily_fetch_fn=_daily_should_not_run,
        baostock_fetch_fn=_baostock_ok,
    )
    assert daily_called is False
    assert bs_called is True
    assert list(df.columns) == ["trade_date", "security_id", "volume", "amount", "turn"]
    out_file = cache_root / pipe.LIQ_CACHE_FILENAME
    assert out_file.is_file()
    assert not out_file.resolve().is_relative_to(ROOT.resolve())
    assert not (repo_root / "scratch").exists()


def test_liq_bootstrap_prefers_qsuite_daily_maps_5_cols_and_skips_baostock(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import subprocess

    import pandas as pd
    import v2_redteam_stress_suite as rt

    cache_root = tmp_path / "cache"
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    captured_cmds: list[list[str]] = []
    bs_called = False

    def _fake_daily_subprocess(cmd: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        captured_cmds.append(list(cmd))
        out_path = Path(cmd[cmd.index("--out") + 1])
        syms_file = Path(cmd[cmd.index("--symbols-file") + 1])
        syms = [s.strip() for s in syms_file.read_text(encoding="utf-8").splitlines() if s.strip()]
        assert syms == ["000001.SZ", "600519.SH"]
        out_path.write_text(
            "trade_date,symbol,volume,amount,turnover_rate\n"
            "2023-11-15,000001.SZ,85000000,900000000.5,0.88\n"
            "2024-02-29,600519.SH,2100000,3500000000.0,0.17\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(cmd, 0, stdout='{"status":"ok"}', stderr="")

    def _baostock_must_not_run(*_a: Any, **_kw: Any) -> pd.DataFrame:
        nonlocal bs_called
        bs_called = True
        raise AssertionError("baostock must be skipped when qsuite data daily succeeds")

    monkeypatch.setattr(rt.subprocess, "run", _fake_daily_subprocess)
    df = pipe.ensure_microcap_liq_csv(
        study=24,
        symbols=["600519.SH", "000001.SZ"],
        env={},
        cache_root=cache_root,
        repo_root=repo_root,
        probe_daily_fn=lambda: True,
        baostock_fetch_fn=_baostock_must_not_run,
    )
    assert bs_called is False
    assert len(captured_cmds) == 1
    cmd = captured_cmds[0]
    assert cmd[:3] == ["qsuite", "data", "daily"]
    assert cmd[cmd.index("--study") + 1] == "24"
    assert cmd[cmd.index("--start") + 1] == "2023-11-01"
    assert cmd[cmd.index("--end") + 1] == "2024-02-29"
    assert cmd[cmd.index("--fields") + 1] == "trade_date,symbol,volume,amount,turnover_rate"
    assert cmd[cmd.index("--format") + 1] == "csv"

    assert list(df.columns) == ["trade_date", "security_id", "volume", "amount", "turn"]
    assert len(df) == 2
    assert set(df["security_id"]) == {"000001.SZ", "600519.SH"}

    out_file = cache_root / pipe.LIQ_CACHE_FILENAME
    assert out_file.is_file()
    assert not out_file.resolve().is_relative_to(ROOT.resolve())
    assert not out_file.resolve().is_relative_to(repo_root.resolve())
    assert list(cache_root.glob("*.tmp")) == []
    assert not (repo_root / "scratch").exists()


def test_liq_bootstrap_daily_oos_leak_aborts_without_tmp_or_baostock_fallback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import subprocess

    import pandas as pd
    import v2_redteam_stress_suite as rt

    cache_root = tmp_path / "cache"
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    bs_called = False

    def _fake_daily_oos_subprocess(cmd: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        out_path = Path(cmd[cmd.index("--out") + 1])
        out_path.write_text(
            "trade_date,symbol,volume,amount,turnover_rate\n"
            f"{_fake_oos_date('01-06')},600519.SH,2100000,3500000000.0,0.17\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(cmd, 0, stdout='{"status":"ok"}', stderr="")

    def _baostock_must_not_run(*_a: Any, **_kw: Any) -> pd.DataFrame:
        nonlocal bs_called
        bs_called = True
        return pd.DataFrame()

    monkeypatch.setattr(rt.subprocess, "run", _fake_daily_oos_subprocess)
    with pytest.raises(AssertionError, match="OOS FIREWALL VIOLATION"):
        pipe.ensure_microcap_liq_csv(
            study=24,
            symbols=["600519.SH"],
            env={},
            cache_root=cache_root,
            repo_root=repo_root,
            probe_daily_fn=lambda: True,
            baostock_fetch_fn=_baostock_must_not_run,
        )

    assert bs_called is False
    assert not (cache_root / pipe.LIQ_CACHE_FILENAME).exists()
    assert list(cache_root.glob("*.tmp")) == []
    assert list(cache_root.glob(".*tmp")) == []
    assert not (repo_root / "scratch").exists()


def test_liq_bootstrap_falls_back_to_baostock_on_explicit_unsupported_daily_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import subprocess

    import pandas as pd
    import v2_redteam_stress_suite as rt

    cache_root = tmp_path / "cache"
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    bs_called = False

    def _fake_unsupported(cmd: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            cmd, 2, stdout="", stderr="error: unrecognized subcommand 'daily'"
        )

    def _baostock_fallback(syms: Any, start: str, end: str) -> pd.DataFrame:
        nonlocal bs_called
        bs_called = True
        assert list(syms) == ["600519.SH"]
        assert (start, end) == ("2023-11-01", "2024-02-29")
        return pd.DataFrame(
            [
                {
                    "trade_date": "2024-02-29",
                    "security_id": "600519.SH",
                    "volume": 1_500_000.0,
                    "amount": 2_500_000_000.0,
                    "turn": 0.35,
                }
            ]
        )

    monkeypatch.setattr(rt.subprocess, "run", _fake_unsupported)
    df = pipe.ensure_microcap_liq_csv(
        study=24,
        symbols=["600519.SH"],
        env={},
        cache_root=cache_root,
        repo_root=repo_root,
        probe_daily_fn=lambda: True,
        baostock_fetch_fn=_baostock_fallback,
    )
    assert bs_called is True
    assert len(df) == 1
    assert (cache_root / pipe.LIQ_CACHE_FILENAME).is_file()
    assert not (repo_root / "scratch").exists()
