"""Offline unit tests for scripts/analyze_v2_h31a_csi800_fastleg.py (zero network I/O)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import analyze_v2_h31a_csi800_fastleg as h31a


def _param_dict_from_cmd(cmd: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for i, tok in enumerate(cmd):
        if tok == "--param":
            k, v = cmd[i + 1].split("=", 1)
            out[k] = v
    return out


def _oos_date(month_day: str = "01-02") -> str:
    return "2025-" + month_day


def test_part_a_and_option2_command_contracts() -> None:
    part_a_jobs = h31a.build_part_a_jobs(24)
    assert len(part_a_jobs) == 7
    part_b_jobs = h31a.build_part_b_option2_jobs(24)
    assert len(part_b_jobs) == 7
    assert len({j["key"] for j in [*part_a_jobs, *part_b_jobs]}) == 14

    for job in [*part_a_jobs, *part_b_jobs]:
        cmd = job["cmd"]
        assert cmd[cmd.index("--study") + 1] == "24"
        assert cmd[cmd.index("--build-id") + 1] == "58"
        assert cmd[cmd.index("--start") + 1] == "2019-01-02"
        assert cmd[cmd.index("--end") + 1] == "2024-12-31"
        assert cmd[cmd.index("--cash") + 1] == "100000000"
        assert "stock:85000000" in cmd
        assert "index_futures:15000000" in cmd
        assert cmd[cmd.index("--slippage-bps") + 1] == "15"
        assert cmd[cmd.index("--future-slippage-ticks") + 1] == "1"
        assert cmd[cmd.index("--risk-free-rate") + 1] == "0.02"
        assert "--holdings-attribution" in cmd
        p = _param_dict_from_cmd(cmd)
        assert p["vol_ortho_lambda_pct"] == "0"
        assert p["fut_min_share_bps"] == "1250"
        assert p["beta_window_days"] == "120"
        assert p["beta_prior_shrink_pct"] == "25"
        assert int(p["hold_buffer_k"]) >= int(p["top_k"])

    by_key_b = {j["key"]: _param_dict_from_cmd(j["cmd"]) for j in part_b_jobs}
    assert by_key_b["B2_cur__m_u0_h80_k80"]["satellite_max_pct"] == "0"
    assert by_key_b["B2_cur__m_u0_h80_k80"]["top_k"] == "80"
    assert by_key_b["B2_cur__m_u0_h80_k80"]["hold_buffer_k"] == "250"
    assert by_key_b["B2_cur__m_u0_h80_k120"]["satellite_max_pct"] == "0"
    assert by_key_b["B2_cur__m_u0_h80_k120"]["top_k"] == "120"
    assert by_key_b["B2_cur__m_u0_h80_k120"]["hold_buffer_k"] == "350"
    assert by_key_b["B2_cur__m_u20_h80_k80"]["satellite_max_pct"] == "20"
    assert by_key_b["B2_csi800__m_u0_h80_k80"]["satellite_max_pct"] == "0"
    assert by_key_b["B2_csi800__m_u0_h80_k80"]["top_k"] == "80"

    # Confirm B2_csi800 binds alpha_b=72079 while B2_cur binds 66308
    csi_cmd = next(j["cmd"] for j in part_b_jobs if j["key"] == "B2_csi800__m_u0_h80_k80")
    cur_cmd = next(j["cmd"] for j in part_b_jobs if j["key"] == "B2_cur__m_u0_h80_k80")
    assert "alpha_b=72079" in csi_cmd
    assert "alpha_b=66308" in cur_cmd


def test_combine_contract_fee_alert_and_corr_vol_calibration() -> None:
    spec = h31a.COMBINE_SPECS["F_fast_cap50"]
    name = h31a.combine_target_name(spec["name_prefix"], 0.35)
    assert name == "csi800_w1_c5d_id_cap50_eqrank_pn_ss_lb60_s35"
    cmd = h31a.build_combine_command(
        study=24,
        factor_set=spec["factor_set"],
        model_type=spec["model_type"],
        target_name=name,
        overrides=spec["overrides"],
    )
    assert "--factor-set" in cmd and cmd[cmd.index("--factor-set") + 1] == "116"
    assert cmd[cmd.index("--model-type") + 1] == "equal_rank"
    assert h31a.extract_combine_ids_from_payload({"id": 4768, "result_factor_id": 72080}) == (
        4768,
        72080,
    )

    ok_gate = h31a.evaluate_combine_factor_gate(
        {"factor_id": 1, "fee_bps": 15.0, "corr_vol": -0.25}
    )
    assert ok_gate["fee_bps_ok"] is True
    assert ok_gate["fee_bps_alert"] is False
    assert ok_gate["needs_calibration"] is False

    bad_gate = h31a.evaluate_combine_factor_gate(
        {"factor_id": 72080, "fee_bps": 0.0, "corr_vol": -0.258}
    )
    assert bad_gate["fee_bps_alert"] is True
    assert bad_gate["needs_calibration"] is True


def test_h31a_breakthrough_triggers_exact_boundaries() -> None:
    assert (
        h31a.evaluate_h31a_breakthrough_triggers(
            {
                "mode": "CONSTITUENT_MATCHED",
                "cagr_pct": 12.41,
                "if_share_of_short_pct": 30.0,
                "mdd_pct": 10.50,
                "pos_years": "6/6",
            }
        )["beats_cm"]
        is True
    )
    assert (
        h31a.evaluate_h31a_breakthrough_triggers(
            {
                "mode": "CONSTITUENT_MATCHED",
                "cagr_pct": 12.40,
                "if_share_of_short_pct": 38.0,
                "mdd_pct": 8.0,
                "pos_years": "6/6",
            }
        )["beats_cm"]
        is False
    )
    assert (
        h31a.evaluate_h31a_breakthrough_triggers(
            {
                "mode": "CONSTITUENT_MATCHED",
                "cagr_pct": 13.0,
                "if_share_of_short_pct": 29.99,
                "mdd_pct": 8.0,
                "pos_years": "6/6",
            }
        )["beats_cm"]
        is False
    )
    assert (
        h31a.evaluate_h31a_breakthrough_triggers(
            {
                "mode": "SHRUNK_MINVAR",
                "cagr_pct": 13.66,
                "sharpe": 1.136,
            }
        )["beats_mv"]
        is True
    )
    assert (
        h31a.evaluate_h31a_breakthrough_triggers(
            {
                "mode": "SHRUNK_MINVAR",
                "cagr_pct": 13.65,
                "sharpe": 1.20,
            }
        )["beats_mv"]
        is False
    )
    assert (
        h31a.evaluate_h31a_breakthrough_triggers(
            {
                "mode": "SHRUNK_MINVAR",
                "cagr_pct": 14.0,
                "sharpe": 1.135,
            }
        )["beats_mv"]
        is False
    )


def test_evaluate_h_csi800_2_verdict_logic() -> None:
    def _mk(bt: int, c300: float, c500: float, c800: float) -> dict[str, Any]:
        return {
            "bt": bt,
            "buckets": [
                {"bucket": "300", "standalone_cagr_pct": c300},
                {"bucket": "500", "standalone_cagr_pct": c500},
            ],
            "csi800_core": {"standalone_cagr_pct": c800},
        }

    spec_by_key = {
        "B2_cur__m_u0_h80_k80": {"base_bt": 2365},
        "B2_csi800__m_u0_h80_k80": {"base_bt": 2365},
    }
    fail_map = {
        "baseline__bt2365": _mk(2365, 16.0, 20.0, 19.0),
        "B2_cur__m_u0_h80_k80": _mk(2406, 15.9, 19.1, 18.2),
        "B2_csi800__m_u0_h80_k80": _mk(2411, 14.4, 18.0, 17.2),
    }
    assert h31a.evaluate_h_csi800_2_verdict(fail_map, spec_by_key)["overall_status"] == "FAIL"

    partial_map = {
        **fail_map,
        "B2_csi800__m_u0_h80_k80": _mk(2411, 16.7, 19.1, 18.5),  # +0.80 on 300, +0.30 on 800
    }
    assert h31a.evaluate_h_csi800_2_verdict(partial_map, spec_by_key)["overall_status"] == "PARTIAL"

    pass_map = {
        **fail_map,
        "B2_csi800__m_u0_h80_k80": _mk(2411, 16.8, 20.0, 18.95),  # +0.75 on 800_core
    }
    assert h31a.evaluate_h_csi800_2_verdict(pass_map, spec_by_key)["overall_status"] == "PASS"


def test_three_bucket_attribution_ext_zero_non_constituent_and_oos_guard(tmp_path: Path) -> None:
    bt_id = 9901
    exp_dir = tmp_path / f"bt_{bt_id}"
    exp_dir.mkdir(parents=True)

    # Pure CSI300 + CSI500 basket (U_sat = 0: zero 'other' holdings, active_days['other'] == 0)
    ec = [
        {"trade_date": "2024-01-02", "total_equity": 100000.0, "market_value": 0.0},
        {"trade_date": "2024-01-03", "total_equity": 99990.0, "market_value": 20000.0},
        {"trade_date": "2024-01-04", "total_equity": 101990.0, "market_value": 22000.0},
    ]
    trades = [
        {"trade_date": "2024-01-03", "security_id": "600001.SH", "side": "Buy", "qty": 1000, "price": 10.0, "amount": 10000.0, "commission": 5.0, "stamp_duty": 0.0, "transfer_fee": 0.0},
        {"trade_date": "2024-01-03", "security_id": "000500.SZ", "side": "Buy", "qty": 1000, "price": 10.0, "amount": 10000.0, "commission": 5.0, "stamp_duty": 0.0, "transfer_fee": 0.0},
    ]
    pos_rows = [
        ("2024-01-03", "600001.SH", 1000, 10.005, 10.0, 10000.0),
        ("2024-01-03", "000500.SZ", 1000, 10.005, 10.0, 10000.0),
        ("2024-01-04", "600001.SH", 1000, 10.005, 11.0, 11000.0),
        ("2024-01-04", "000500.SZ", 1000, 10.005, 11.0, 11000.0),
    ]
    (exp_dir / "export.json").write_text(
        json.dumps({"equity_curve": ec, "trades": trades}), encoding="utf-8"
    )
    (exp_dir / "logs.txt").write_text("", encoding="utf-8")
    pd.DataFrame(
        pos_rows,
        columns=["trade_date", "security_id", "qty", "avg_cost", "close_price", "market_value"],
    ).to_csv(exp_dir / "positions.csv", index=False)

    pit_df = pd.DataFrame(
        [
            ("2023-12-29", "000300.SH", "600001.SH"),
            ("2023-12-29", "000905.SH", "000500.SZ"),
        ],
        columns=["update_date", "index_code", "security_id"],
    )
    rec = {
        "telemetry": {
            "stock_net_wan": 0.1990,
            "w_300_pct": 50.0,
            "w_500_pct": 50.0,
            "w_other_pct": 0.0,
        }
    }
    res = h31a.compute_three_bucket_attribution_ext(bt_id, 24, tmp_path, rec, pit_df, "synthetic")
    assert abs(res["closure"]["closure_err_wan"]) <= 0.05
    by_b = {b["bucket"]: b for b in res["buckets"]}
    assert by_b["other"]["active_days"] == 0
    assert by_b["other"]["cum_pnl_wan"] == 0.0
    assert by_b["other"]["standalone_cagr_pct"] == 0.0
    assert res["csi800_core"]["active_days"] == 2
    assert res["csi800_core"]["cum_pnl_wan"] == pytest.approx(0.1990, abs=0.01)

    leaked_pit = pd.concat(
        [
            pit_df,
            pd.DataFrame([(_oos_date("01-02"), "000300.SH", "600001.SH")], columns=pit_df.columns),
        ],
        ignore_index=True,
    )
    with pytest.raises(AssertionError, match="OOS FIREWALL VIOLATION"):
        h31a.compute_three_bucket_attribution_ext(bt_id, 24, tmp_path, rec, leaked_pit, "leaked")
