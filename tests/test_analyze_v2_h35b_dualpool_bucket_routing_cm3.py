"""Offline unit tests for Ridgeford v2 H35b dualpool bucket-routing analyzer and snapshot."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import analyze_v2_h35a_csi1000_dualpool_cm3 as h35a
import analyze_v2_h35b_dualpool_bucket_routing_cm3 as h35b

RESULTS_JSON = REPO_ROOT / "docs/experiments/v2-h35b-dualpool-bucket-routing-cm3-results.json"
REPORT_MD = REPO_ROOT / "docs/experiments/v2-h35b-dualpool-bucket-routing-cm3-report.md"


def test_h35b_matrix_spec_counts_and_blocks() -> None:
    specs = h35b.build_h35b_matrix_specs(99999)
    assert len(specs) == 17
    keys = [s["key"] for s in specs]
    assert len(keys) == len(set(keys))

    assert sum(1 for s in specs if s["block"] == "M1_Q48_B180") == 6
    assert sum(1 for s in specs if s["block"] == "M1_Q48_B220") == 2
    assert sum(1 for s in specs if s["block"] == "M1_Q52_B180") == 2
    assert sum(1 for s in specs if s["block"] == "M1_PURE1800") == 4
    assert sum(1 for s in specs if s["routing_mode"] == 2) == 3
    assert sum(1 for s in specs if s["u_sat"] == 0) == 5

    # Ensure pure 1800 runs have quota_sat_k == 0 or u_sat == 0
    for s in specs:
        if s["block"] == "M1_PURE1800":
            assert s["quota_sat_k"] == 0
            assert s["u_sat"] == 0


def test_dualpool_bt_command_builder_modes() -> None:
    g0 = h35b.build_g0_spec()
    cmd_g0 = h35b.build_dualpool_bt_command(study=24, spec=g0, run_name="g0", build_id=60)
    assert "routing_mode=0" in cmd_g0
    assert "alpha=72089" in cmd_g0
    assert "alpha_b=72079" in cmd_g0
    assert "alpha_c=72090" in cmd_g0
    assert not any(tok.startswith("alpha_d=") for tok in cmd_g0)
    assert not any(tok.startswith("alpha_e=") for tok in cmd_g0)
    assert not any(tok.startswith("quota_800_k=") for tok in cmd_g0)
    assert "enable_im=1" in cmd_g0
    assert "enable_ih=0" in cmd_g0

    specs = h35b.build_h35b_matrix_specs(72200)
    cmd_m1_ens = h35b.build_dualpool_bt_command(study=24, spec=specs[0], run_name="m1", build_id=60)
    assert "routing_mode=1" in cmd_m1_ens
    assert "alpha_d=72116" in cmd_m1_ens
    assert "alpha_e=72200" in cmd_m1_ens
    assert "csi1000_slot_e_weight_pct=50" in cmd_m1_ens
    assert "quota_800_k=48" in cmd_m1_ens
    assert "quota_1000_k=20" in cmd_m1_ens
    assert "hold_buffer_800_k=180" in cmd_m1_ens
    assert "hold_buffer_1000_k=220" in cmd_m1_ens

    cmd_m2 = h35b.build_dualpool_bt_command(study=24, spec=specs[-1], run_name="m2", build_id=60)
    assert "routing_mode=2" in cmd_m2
    assert "csi1000_tilt_bps=0" in cmd_m2
    assert "sat_tilt_bps=-250" in cmd_m2
    assert "satellite_max_pct=0" in cmd_m2


def test_g0_strict_zero_parity_checker() -> None:
    def _mk(cagr: float, mdd: float, eq: float, cash: float, fills: int) -> dict:
        return {
            "summary": {
                "id": 1,
                "final_equity": str(eq),
                "metrics": {"cagr": cagr, "max_drawdown": mdd, "total_fills": fills},
            },
            "equity_curve": [
                {"trade_date": "2019-01-02", "total_equity": str(eq), "cash": str(cash)},
            ],
        }

    base = _mk(0.1411317, 0.0778395, 214424020.9406, 15000000.0, 19624)
    assert h35b.check_g0_strict_zero_parity(base, base)["passed"] is True

    bad_cash = _mk(0.1411317, 0.0778395, 214424020.9406, 15000000.01, 19624)
    assert h35b.check_g0_strict_zero_parity(bad_cash, base)["passed"] is False

    bad_cagr = _mk(0.1411320, 0.0778395, 214424020.9406, 15000000.0, 19624)
    assert h35b.check_g0_strict_zero_parity(bad_cagr, base)["passed"] is False


def test_redteam_trigger_all_five_rules() -> None:
    def _row(cagr: float, mdd: float, shp: float, stk_to: float, u_sat: int = 35, pos: str = "6/6") -> dict:
        return {
            "is_baseline": False,
            "block": "M1_Q48_B180",
            "u_sat": u_sat,
            "stock_ann_to": stk_to,
            "full": {"cagr_pct": cagr, "mdd_pct": mdd, "sharpe": shp, "pos_years": pos},
        }

    assert h35b.evaluate_h35b_redteam_trigger(_row(13.5, 8.5, 1.15, 6.0))["triggered"] is False
    assert "cagr_gt_1411_mdd_le_800" in h35b.evaluate_h35b_redteam_trigger(_row(14.12, 8.00, 1.19, 6.2))["reasons"]
    assert "cagr_ge_1495_mdd_le_930" in h35b.evaluate_h35b_redteam_trigger(_row(14.95, 9.30, 1.18, 6.2))["reasons"]
    assert "sharpe_ge_121" in h35b.evaluate_h35b_redteam_trigger(_row(13.9, 8.5, 1.21, 6.2))["reasons"]
    assert "low_to_le_55x_cagr_ge_1385" in h35b.evaluate_h35b_redteam_trigger(_row(13.85, 8.5, 1.15, 5.5))["reasons"]
    assert "pure1800_ge_1050_6of6" in h35b.evaluate_h35b_redteam_trigger(_row(10.50, 6.2, 1.02, 5.8, u_sat=0))["reasons"]
    assert not h35b.evaluate_h35b_redteam_trigger(_row(10.50, 6.2, 1.02, 5.8, u_sat=0, pos="5/6"))["triggered"]


def test_parse_dualpool_routing_log() -> None:
    txt = "info: v2_dualpool_routing: mode=1, days=1455, s1000_fallbacks=0, mean_sel_800=48.00, mean_sel_1000=20.00, mean_sel_sat=12.00"
    p = h35b.parse_dualpool_routing_log(txt)
    assert p == {
        "mode": 1,
        "days": 1455,
        "s1000_fallbacks": 0,
        "mean_sel_800": 48.0,
        "mean_sel_1000": 20.0,
        "mean_sel_sat": 12.0,
    }
    assert h35b.parse_dualpool_routing_log("no routing line here") is None


def test_committed_snapshot_and_report_sanitized() -> None:
    if not RESULTS_JSON.is_file():
        pytest.skip("Snapshot JSON not generated yet")
    data = json.loads(RESULTS_JSON.read_text(encoding="utf-8"))
    h35a.assert_no_forbidden_keys_or_oos(data)
    assert data["blind_state_guards"]["study_24"]["seg2_status"] == "LOCKED"
    assert data["blind_state_guards"]["study_26"]["seg2_status"] == "LOCKED"
    assert data["blind_state_guards"]["study_27"]["seg2_status"] == "LOCKED"
    assert data["g0_parity"]["passed"] is True
    assert data["g0_parity"]["cagr_diff_bps"] == 0.0
    assert data["g0_parity"]["final_eq_diff_yuan"] == 0.0
    assert len(data["matrix_runs"]) == 17
    assert data["pr254_summary"]["passed"] == data["pr254_summary"]["total"]
    assert data["pr254_summary"]["max_prod_diff_yuan"] <= 0.01
    assert data["data_latest_date_verified"] is True

    if REPORT_MD.is_file():
        txt = REPORT_MD.read_text(encoding="utf-8")
        assert "行业历史时点口径待核" in txt
        assert "ridgeford_abs_v2_dualpool" in txt
        assert "BT#2509" in txt
