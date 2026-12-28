"""Offline unit tests for scripts/accept_qsuite_req3_req5_scaffold.py (Req 3/3, Req 5 & Req 6)."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import accept_qsuite_req3_req5_scaffold as sc


def _fake_oos_date(month_day: str = "02-01") -> str:
    return "2025-" + month_day


# ---------------------------------------------------------------------------
# Req 3-1: fixed_weights vs build_id=58 Multi-Slot Alignment
# ---------------------------------------------------------------------------
def test_r3_1_exact_parity_expected_cs_variance_and_drift_failures() -> None:
    fx = sc.build_mock_fixtures()

    # 1. Exact parity -> PASS (EXACT_PARITY)
    exact = sc.evaluate_r3_1_nav_and_holdings_alignment(
        fixed_exp=fx["fixed_exp"],
        fixed_pos=fx["fixed_pos"],
        multislot_exp=fx["multislot_exp"],
        multislot_pos=fx["multislot_pos"],
    )
    assert exact["status"] == sc.CHECK_PASS
    assert exact["alignment_tier"] == "EXACT_PARITY"
    assert exact["aligned_days"] == 15
    assert exact["mean_daily_holdings_jaccard"] == pytest.approx(1.0)

    # 2. Expected cross-section standardization order variance -> PASS (EXPECTED_CS_ORDER_VARIANCE)
    cs_exp = copy.deepcopy(fx["fixed_exp"])
    for row in cs_exp["equity_curve"][1:]:
        row["total_equity"] = f"{float(row['total_equity']) + 120_000.0:.4f}"  # +12 bps
    cs_exp["summary"]["metrics"]["cagr"] = 0.1365  # +0.08%
    cs_exp["summary"]["metrics"]["sharpe"] = 1.139  # +0.008
    cs_exp["summary"]["metrics"]["total_fills"] = 16600  # +0.80%
    cs_pos = fx["fixed_pos"].copy()
    # Swap 2 out of 125 stocks -> Jaccard = 123/127 = 0.9685 >= 0.95
    cs_pos.loc[cs_pos["security_id"] == "600124.SH", "security_id"] = "600998.SH"
    cs_pos.loc[cs_pos["security_id"] == "600125.SH", "security_id"] = "600999.SH"

    cs_res = sc.evaluate_r3_1_nav_and_holdings_alignment(
        fixed_exp=cs_exp,
        fixed_pos=cs_pos,
        multislot_exp=fx["multislot_exp"],
        multislot_pos=fx["multislot_pos"],
    )
    assert cs_res["status"] == sc.CHECK_PASS
    assert cs_res["alignment_tier"] == "EXPECTED_CS_ORDER_VARIANCE"

    # 3. Large NAV & Jaccard drift -> FAIL (DRIFT_EXCEEDED)
    bad_exp = copy.deepcopy(fx["fixed_exp"])
    bad_exp["equity_curve"][-1]["total_equity"] = f"{float(bad_exp['equity_curve'][-1]['total_equity']) + 800_000.0:.4f}"  # +80 bps
    bad_exp["summary"]["metrics"]["cagr"] = 0.1410  # +0.53%
    bad_res = sc.evaluate_r3_1_nav_and_holdings_alignment(
        fixed_exp=bad_exp,
        fixed_pos=fx["fixed_pos"],
        multislot_exp=fx["multislot_exp"],
        multislot_pos=fx["multislot_pos"],
    )
    assert bad_res["status"] == sc.CHECK_FAIL
    assert bad_res["alignment_tier"] == "DRIFT_EXCEEDED"
    assert any("最大逐日净值差" in i for i in bad_res["issues"])
    assert any("ΔCAGR" in i for i in bad_res["issues"])

    # 4. OOS date leak -> FAIL (OOS_VIOLATION)
    oos_exp = copy.deepcopy(fx["fixed_exp"])
    oos_exp["equity_curve"][-1]["trade_date"] = _fake_oos_date("01-03")
    oos_res = sc.evaluate_r3_1_nav_and_holdings_alignment(
        fixed_exp=oos_exp,
        fixed_pos=fx["fixed_pos"],
        multislot_exp=fx["multislot_exp"],
        multislot_pos=fx["multislot_pos"],
    )
    assert oos_res["status"] == sc.CHECK_FAIL
    assert oos_res["alignment_tier"] == "OOS_VIOLATION"


# ---------------------------------------------------------------------------
# Req 3-2: discovery_end_date Watermark Inheritance & OOS Firewall
# ---------------------------------------------------------------------------
def test_r3_2_watermark_pass_and_fault_injections() -> None:
    fx = sc.build_mock_fixtures()

    # 1. Exact max(member) < 2025-01-01 -> PASS
    ok = sc.evaluate_r3_2_watermark_inheritance(
        meta_factor_payload=fx["meta_factor"],
        member_factor_payloads=fx["member_factors"],
    )
    assert ok["status"] == sc.CHECK_PASS
    assert ok["expected_max_discovery_end_date"] == "2024-12-31"

    # 2. Watermark regression (< max(member)) -> FAIL
    reg_meta = copy.deepcopy(fx["meta_factor"])
    reg_meta["factor"]["discovery_end_date"] = "2024-06-30"
    reg = sc.evaluate_r3_2_watermark_inheritance(
        meta_factor_payload=reg_meta,
        member_factor_payloads=fx["member_factors"],
    )
    assert reg["status"] == sc.CHECK_FAIL
    assert reg["reason_code"] == "WATERMARK_REGRESSION"

    # 3. Missing watermark (None) -> FAIL
    null_meta = copy.deepcopy(fx["meta_factor"])
    null_meta["factor"]["discovery_end_date"] = None
    null_r = sc.evaluate_r3_2_watermark_inheritance(
        meta_factor_payload=null_meta,
        member_factor_payloads=fx["member_factors"],
    )
    assert null_r["status"] == sc.CHECK_FAIL
    assert null_r["reason_code"] == "WATERMARK_MISSING"

    # 4. Member OOS contamination (>= 2025-01-01) -> HARD FAIL
    oos_members = copy.deepcopy(fx["member_factors"])
    oos_members[1]["factor"]["discovery_end_date"] = _fake_oos_date("03-15")
    oos_meta = copy.deepcopy(fx["meta_factor"])
    oos_meta["factor"]["discovery_end_date"] = _fake_oos_date("03-15")
    oos_r = sc.evaluate_r3_2_watermark_inheritance(
        meta_factor_payload=oos_meta,
        member_factor_payloads=oos_members,
    )
    assert oos_r["status"] == sc.CHECK_FAIL
    assert "OOS" in oos_r["reason_code"]


# ---------------------------------------------------------------------------
# Req 3-3: Terminal Voided Study HTTP 409 Lock & Parser Branches
# ---------------------------------------------------------------------------
def test_r3_3_voided_409_lock_and_error_branches() -> None:
    fx = sc.build_mock_fixtures()

    # 1. HTTP 409 conflict + zero side effects -> PASS
    ok = sc.evaluate_r3_3_voided_study_409_lock(
        study_id=25,
        pre_study_snapshot=fx["voided_pre_snap"],
        probe_response=fx["voided_probe_resp"],
        post_study_snapshot=fx["voided_post_snap"],
        pre_combine_count=0,
        post_combine_count=0,
    )
    assert ok["status"] == sc.CHECK_PASS
    assert ok["zero_side_effects"] is True

    # 2. Voided study mistakenly returns 200 OK -> HARD FAIL
    resp_200 = sc.parse_qsuite_cli_error(0, '{"combine_id": 999}', "")
    fail_200 = sc.evaluate_r3_3_voided_study_409_lock(
        study_id=25,
        pre_study_snapshot=fx["voided_pre_snap"],
        probe_response=resp_200,
        post_study_snapshot=fx["voided_post_snap"],
        pre_combine_count=0,
        post_combine_count=1,
    )
    assert fail_200["status"] == sc.CHECK_FAIL
    assert fail_200["probe_http_status"] == 200
    assert fail_200["zero_side_effects"] is False

    # 3. Returns HTTP 403 instead of 409 -> FAIL
    resp_403 = sc.parse_qsuite_cli_error(
        1, json.dumps({"error": {"status": 403, "code": "forbidden_role", "message": "denied"}}), ""
    )
    fail_403 = sc.evaluate_r3_3_voided_study_409_lock(
        study_id=25,
        pre_study_snapshot=fx["voided_pre_snap"],
        probe_response=resp_403,
        post_study_snapshot=fx["voided_post_snap"],
    )
    assert fail_403["status"] == sc.CHECK_FAIL
    assert fail_403["reason_code"] == "UNEXPECTED_HTTP_403"

    # 4. Protected study guard (Study 24) -> FAIL + live raises ValueError
    fail_prot = sc.evaluate_r3_3_voided_study_409_lock(
        study_id=24,
        pre_study_snapshot=fx["voided_pre_snap"],
        probe_response=fx["voided_probe_resp"],
        post_study_snapshot=fx["voided_post_snap"],
    )
    assert fail_prot["status"] == sc.CHECK_FAIL
    assert any("受保护课题" in i for i in fail_prot["issues"])

    with pytest.raises(ValueError, match="protected studies"):
        sc.run_live_acceptance(
            study=24,
            only="req3",
            fixed_bt=None,
            multislot_bt=None,
            meta_factor_id=None,
            member_factor_ids=None,
            voided_study=24,
            voided_factor_set=1,
            req5_bt=None,
            export_base=Path("scratch/exports"),
        )


# ---------------------------------------------------------------------------
# Req 5-1: positions.csv Column Order Backward Compatibility
# ---------------------------------------------------------------------------
def test_r5_1_column_order_pass_and_breakages() -> None:
    ok = sc.evaluate_r5_1_positions_schema(sc.EXPECTED_POSITIONS_FULL_COLUMNS)
    assert ok["status"] == sc.CHECK_PASS

    # Inserted in the middle -> breaks backward compatibility -> FAIL
    mid_insert = [
        "trade_date",
        "security_id",
        "sector_code",
        "qty",
        "sellable_qty",
        "avg_cost",
        "close_price",
        "market_value",
        "weight",
        "sector_name",
    ]
    bad_mid = sc.evaluate_r5_1_positions_schema(mid_insert)
    assert bad_mid["status"] == sc.CHECK_FAIL
    assert bad_mid["prefix_8_exact_match"] is False

    # Missing sector_name -> FAIL
    bad_missing = sc.evaluate_r5_1_positions_schema(list(sc.EXPECTED_POSITIONS_BASE_COLUMNS) + ["sector_code"])
    assert bad_missing["status"] == sc.CHECK_FAIL
    assert bad_missing["suffix_sector_exact_match"] is False


# ---------------------------------------------------------------------------
# Req 5-2: Daily Sector Weight Sum 100% & Null / Suspended Coverage
# ---------------------------------------------------------------------------
def test_r5_2_daily_weight_sum_pass_and_unmapped_drift() -> None:
    fx = sc.build_mock_fixtures()

    ok = sc.evaluate_r5_2_daily_sector_weights(fx["req5_pos"])
    assert ok["status"] == sc.CHECK_PASS
    assert ok["min_daily_sector_weight_sum_pct"] == pytest.approx(100.0, abs=1e-4)
    assert ok["null_sector_rate_pct"] == 0.0
    assert ok["suspended_stock_rows"] > 0
    assert ok["suspended_sector_coverage_pct"] == 100.0

    # Inject unmapped sector rows on 1 day -> drops daily weight sum below 99.95% -> FAIL
    bad_pos = fx["req5_pos"].copy()
    mask = (bad_pos["trade_date"] == "2024-11-05") & (
        bad_pos["security_id"].isin(["600001.SH", "600002.SH"])
    )
    bad_pos.loc[mask, "sector_code"] = ""
    bad_res = sc.evaluate_r5_2_daily_sector_weights(bad_pos)
    assert bad_res["status"] == sc.CHECK_FAIL
    assert bad_res["out_of_band_day_count"] == 1


# ---------------------------------------------------------------------------
# Req 5-3: Reconciliation Against export.json["summary"]["holdings_attribution"]
# ---------------------------------------------------------------------------
def test_r5_3_holdings_attribution_reconcile_pass_and_drift() -> None:
    fx = sc.build_mock_fixtures()

    ok = sc.evaluate_r5_3_holdings_attribution_reconcile(fx["req5_pos"], fx["req5_exp"])
    assert ok["status"] == sc.CHECK_PASS
    assert ok["diffs"]["top3_sector_weight_diff_pct"] == pytest.approx(0.0, abs=1e-4)
    assert ok["diffs"]["max_single_sector_weight_diff_pct"] == pytest.approx(0.0, abs=1e-4)

    # Inject 0.15% drift in peak_sector_weight (> 0.05%) -> FAIL
    bad_exp = copy.deepcopy(fx["req5_exp"])
    bad_exp["summary"]["holdings_attribution"]["peak_sector_weight"] += 0.0015
    bad_res = sc.evaluate_r5_3_holdings_attribution_reconcile(fx["req5_pos"], bad_exp)
    assert bad_res["status"] == sc.CHECK_FAIL
    assert any("max_single_sector_weight" in i for i in bad_res["issues"])


# ---------------------------------------------------------------------------
# Req 5-4: Direct RL5 <= 20% Sector Cap Patrol (OK / WARNING / CRITICAL)
# ---------------------------------------------------------------------------
def _make_sector_cap_df(day_sw01_pcts: list[float]) -> pd.DataFrame:
    """Build minimal 120-stock daily positions where SW01 has exact target daily weight pcts."""
    rows: list[dict[str, object]] = []
    tot_mv = 100_000_000.0
    for d_idx, sw01_pct in enumerate(day_sw01_pcts):
        dt_str = f"2024-10-{d_idx + 8:02d}"
        sw01_mv_each = (tot_mv * (sw01_pct / 100.0)) / 24.0  # 24 stocks in SW01 (<1% each)
        other_mv_each = (tot_mv * ((100.0 - sw01_pct) / 100.0)) / 96.0  # 96 stocks in 24 sectors
        for i in range(24):
            rows.append(
                {
                    "trade_date": dt_str,
                    "security_id": f"{600001 + i:06d}.SH",
                    "qty": 10000,
                    "sellable_qty": 10000,
                    "avg_cost": 10.0,
                    "close_price": 10.0,
                    "market_value": sw01_mv_each,
                    "weight": sw01_mv_each / tot_mv,
                    "sector_code": "SW01",
                    "sector_name": "电子",
                }
            )
        for j in range(96):
            sec_i = 2 + (j % 24)
            rows.append(
                {
                    "trade_date": dt_str,
                    "security_id": f"{600201 + j:06d}.SH",
                    "qty": 10000,
                    "sellable_qty": 10000,
                    "avg_cost": 10.0,
                    "close_price": 10.0,
                    "market_value": other_mv_each,
                    "weight": other_mv_each / tot_mv,
                    "sector_code": f"SW{sec_i:02d}",
                    "sector_name": f"行业{sec_i:02d}",
                }
            )
    return pd.DataFrame(rows, columns=list(sc.EXPECTED_POSITIONS_FULL_COLUMNS))


def test_r5_4_rl5_ok_warning_and_3day_over_20_critical() -> None:
    # 1. Clean <= 18% -> OK / PASS
    df_ok = _make_sector_cap_df([15.0, 16.0, 17.0, 16.5])
    r_ok = sc.evaluate_r5_4_rl5_sector_cap(df_ok)
    assert r_ok["status"] == sc.CHECK_PASS
    assert r_ok["rl5_status"] == "OK"

    # 2. Transient > 20% for 2 days (<= 2d limit) -> WARNING / PASS
    df_warn = _make_sector_cap_df([18.5, 20.3, 20.2, 18.8])
    r_warn = sc.evaluate_r5_4_rl5_sector_cap(df_warn)
    assert r_warn["status"] == sc.CHECK_PASS
    assert r_warn["rl5_status"] == sc.STATUS_WARNING
    assert r_warn["max_consec_days_over_20"] == 2

    # 3. Single sector > 20% for 3 consecutive days (> 2d) -> CRITICAL / FAIL
    df_crit = _make_sector_cap_df([18.5, 20.4, 20.6, 20.3, 18.8])
    r_crit = sc.evaluate_r5_4_rl5_sector_cap(df_crit)
    assert r_crit["status"] == sc.CHECK_FAIL
    assert r_crit["rl5_status"] == sc.STATUS_CRITICAL
    assert r_crit["max_consec_days_over_20"] == 3


# ---------------------------------------------------------------------------
# Req 6-1..6-4: `qsuite data daily` Schema, Guards, Anti-Truncation & Cross-Source
# ---------------------------------------------------------------------------
def test_r6_1_schema_basis_params_prewarm_and_fault_injections() -> None:
    fx = sc.build_mock_fixtures()

    # 1. Clean prewarm + 9+3 cols + AdjPrice/RawPrice + CLI flags -> PASS
    ok = sc.evaluate_r6_1_schema_basis_params_and_prewarm(
        prewarm_response=fx["r6_prewarm_resp"],
        prewarm_df=fx["r6_prewarm_df"],
        cli_help_text=fx["r6_cli_help"],
        price_basis_metadata=fx["r6_price_basis_meta"],
    )
    assert ok["status"] == sc.CHECK_PASS
    assert ok["row_count"] == 10
    assert ok["max_trade_date"] <= "2017-12-29"
    assert set(ok["price_basis_tokens_found"]) == {"AdjPrice", "RawPrice"}

    # 2. Missing required column (`vwap`) -> FAIL
    bad_req_df = fx["r6_prewarm_df"].drop(columns=["vwap"])
    bad_req = sc.evaluate_r6_1_schema_basis_params_and_prewarm(
        prewarm_response=fx["r6_prewarm_resp"],
        prewarm_df=bad_req_df,
        cli_help_text=fx["r6_cli_help"],
        price_basis_metadata=fx["r6_price_basis_meta"],
    )
    assert bad_req["status"] == sc.CHECK_FAIL
    assert "vwap" in bad_req["missing_required_columns"]

    # 3. Missing AdjPrice / RawPrice price-basis marking -> FAIL
    no_basis_help = fx["r6_cli_help"].replace("AdjPrice", "Price").replace("RawPrice", "Price")
    no_basis_resp = sc.parse_qsuite_cli_error(0, '{"status": "ok", "rows": 10}', "")
    bad_basis = sc.evaluate_r6_1_schema_basis_params_and_prewarm(
        prewarm_response=no_basis_resp,
        prewarm_df=fx["r6_prewarm_df"],
        cli_help_text=no_basis_help,
        price_basis_metadata=None,
    )
    assert bad_basis["status"] == sc.CHECK_FAIL
    assert set(bad_basis["missing_price_basis_tokens"]) == {"AdjPrice", "RawPrice"}

    # 4. Missing CLI flag (`--symbols-file`) -> FAIL
    bad_help = fx["r6_cli_help"].replace("--symbols-file", "--sym-list")
    bad_flag = sc.evaluate_r6_1_schema_basis_params_and_prewarm(
        prewarm_response=fx["r6_prewarm_resp"],
        prewarm_df=fx["r6_prewarm_df"],
        cli_help_text=bad_help,
        price_basis_metadata=fx["r6_price_basis_meta"],
    )
    assert bad_flag["status"] == sc.CHECK_FAIL
    assert "--symbols-file" in bad_flag["missing_cli_flags"]

    # 5. OOS date leak (> 2024-12-31) -> HARD FAIL
    oos_df = fx["r6_prewarm_df"].copy()
    oos_df.loc[0, "trade_date"] = _fake_oos_date("01-05")
    bad_oos = sc.evaluate_r6_1_schema_basis_params_and_prewarm(
        prewarm_response=fx["r6_prewarm_resp"],
        prewarm_df=oos_df,
        cli_help_text=fx["r6_cli_help"],
        price_basis_metadata=fx["r6_price_basis_meta"],
    )
    assert bad_oos["status"] == sc.CHECK_FAIL
    assert any("OOS FIREWALL VIOLATION" in i for i in bad_oos["issues"])


def test_r6_2_missing_study_rejection_and_200_leak_fail() -> None:
    fx = sc.build_mock_fixtures()

    # 1. HTTP 400 + zero output file -> PASS
    ok_400 = sc.evaluate_r6_2_missing_study_rejection(
        probe_response=fx["r6_no_study_resp"],
        out_file_exists=False,
        cwd_has_qsuite_toml=False,
    )
    assert ok_400["status"] == sc.CHECK_PASS

    # 2. HTTP 403 + zero output file -> PASS
    resp_403 = sc.parse_qsuite_cli_error(
        1, json.dumps({"error": {"status": 403, "code": "forbidden", "message": "study required"}}), ""
    )
    ok_403 = sc.evaluate_r6_2_missing_study_rejection(
        probe_response=resp_403,
        out_file_exists=False,
    )
    assert ok_403["status"] == sc.CHECK_PASS

    # 3. Mistakenly returns HTTP 200 -> HARD FAIL
    resp_200 = sc.parse_qsuite_cli_error(0, '{"status": "ok", "rows": 5}', "")
    fail_200 = sc.evaluate_r6_2_missing_study_rejection(
        probe_response=resp_200,
        out_file_exists=True,
    )
    assert fail_200["status"] == sc.CHECK_FAIL
    assert fail_200["reason_code"] == "MISSING_STUDY_LEAK_200"

    # 4. Returns HTTP 400 but still creates output file -> FAIL
    fail_file = sc.evaluate_r6_2_missing_study_rejection(
        probe_response=fx["r6_no_study_resp"],
        out_file_exists=True,
    )
    assert fail_file["status"] == sc.CHECK_FAIL
    assert fail_file["reason_code"] == "UNEXPECTED_OUTPUT_FILE"


def test_r6_3_oos_boundary_hard_reject_and_silent_truncation_fail() -> None:
    fx = sc.build_mock_fixtures()
    probe_end = _fake_oos_date("01-10")

    # 1. HTTP 403 + zero output -> PASS
    ok_403 = sc.evaluate_r6_3_oos_boundary_hard_reject(
        study_id=24,
        unlocked_end_date="2024-12-31",
        requested_end_date=probe_end,
        probe_response=fx["r6_oos_reject_resp"],
        out_file_exists=False,
        out_row_count=0,
    )
    assert ok_403["status"] == sc.CHECK_PASS
    assert ok_403["zero_output_enforced"] is True

    # 2. HTTP 409 + zero output -> PASS
    resp_409 = sc.parse_qsuite_cli_error(
        1, json.dumps({"error": {"status": 409, "code": "conflict", "message": "end > unlocked"}}), ""
    )
    ok_409 = sc.evaluate_r6_3_oos_boundary_hard_reject(
        study_id=24,
        unlocked_end_date="2024-12-31",
        requested_end_date=probe_end,
        probe_response=resp_409,
        out_file_exists=False,
        out_row_count=0,
    )
    assert ok_409["status"] == sc.CHECK_PASS

    # 3. Silent truncation returning HTTP 200 with <= 2024-12-31 rows -> STRICT FAIL
    resp_200 = sc.parse_qsuite_cli_error(0, '{"status": "ok", "rows": 8}', "")
    fail_trunc = sc.evaluate_r6_3_oos_boundary_hard_reject(
        study_id=24,
        unlocked_end_date="2024-12-31",
        requested_end_date=probe_end,
        probe_response=resp_200,
        out_file_exists=True,
        out_row_count=8,
        out_max_trade_date="2024-12-31",
    )
    assert fail_trunc["status"] == sc.CHECK_FAIL
    assert fail_trunc["reason_code"] == "SILENT_TRUNCATION_200"
    assert fail_trunc["zero_output_enforced"] is False


def test_r6_4_cross_source_consistency_unit_handling_drift_and_oos_guard() -> None:
    fx = sc.build_mock_fixtures()

    # 1. Clean 1x parity -> PASS
    ok = sc.evaluate_r6_4_cross_source_liq_consistency(
        daily_df=fx["r6_daily_liq_df"],
        ref_liq_df=fx["r6_ref_liq_df"],
    )
    assert ok["status"] == sc.CHECK_PASS
    assert ok["key_coverage_pct"] == pytest.approx(100.0)
    assert ok["unit_conversion"]["amount_scale"] == pytest.approx(1.0)
    assert ok["unit_conversion"]["volume_scale"] == pytest.approx(1.0)

    # 2. Canonical unit conversion (volume in lots /100, amount in kCNY /1000) -> recorded & PASS
    scaled_df = fx["r6_daily_liq_df"].copy()
    scaled_df["volume"] = scaled_df["volume"] / 100.0
    scaled_df["amount"] = scaled_df["amount"] / 1000.0
    ok_scaled = sc.evaluate_r6_4_cross_source_liq_consistency(
        daily_df=scaled_df,
        ref_liq_df=fx["r6_ref_liq_df"],
    )
    assert ok_scaled["status"] == sc.CHECK_PASS
    assert ok_scaled["unit_conversion"]["volume_scale"] == pytest.approx(100.0)
    assert ok_scaled["unit_conversion"]["amount_scale"] == pytest.approx(1000.0)

    # 3. Cross-source amount drift exceeding tolerance (+4.5%) -> FAIL
    drift_df = fx["r6_daily_liq_df"].copy()
    drift_df["amount"] = drift_df["amount"] * 1.045
    fail_drift = sc.evaluate_r6_4_cross_source_liq_consistency(
        daily_df=drift_df,
        ref_liq_df=fx["r6_ref_liq_df"],
    )
    assert fail_drift["status"] == sc.CHECK_FAIL
    assert fail_drift["reason_code"] == "AMOUNT_DRIFT_EXCEEDED"
    assert any("amount 跨源漂移超限" in i for i in fail_drift["issues"])

    # 4. Hard OOS firewall (> 2024-12-31) -> FAIL
    oos_daily = fx["r6_daily_liq_df"].copy()
    oos_daily.loc[0, "trade_date"] = _fake_oos_date("01-03")
    fail_oos = sc.evaluate_r6_4_cross_source_liq_consistency(
        daily_df=oos_daily,
        ref_liq_df=fx["r6_ref_liq_df"],
    )
    assert fail_oos["status"] == sc.CHECK_FAIL
    assert fail_oos["reason_code"] == "OOS_VIOLATION"


# ---------------------------------------------------------------------------
# End-to-End CLI Mock Mode (11/11 PASS + Legacy `--only both` 7/7 PASS)
# ---------------------------------------------------------------------------
def test_cli_mock_mode_passes_all_11_checks_and_legacy_7_checks(tmp_path: Path) -> None:
    out_json = tmp_path / "mock.json"
    out_md = tmp_path / "mock.md"
    rc = sc.main(
        [
            "--mode",
            "mock",
            "--out-json",
            str(out_json),
            "--out-md",
            str(out_md),
        ]
    )
    assert rc == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["overall_status"] == sc.CHECK_PASS
    assert payload["counts"] == {"total": 11, "pass": 11, "fail": 0, "skipped": 0}
    assert [c["id"] for c in payload["checks"]] == [
        "R3-1",
        "R3-2",
        "R3-3",
        "R5-1",
        "R5-2",
        "R5-3",
        "R5-4",
        "R6-1",
        "R6-2",
        "R6-3",
        "R6-4",
    ]
    md = out_md.read_text(encoding="utf-8")
    assert "R3-1" in md and "R5-4" in md and "R6-1" in md and "R6-4" in md and "PASS" in md

    # Backward compatibility: `--only both` still executes exact legacy 7 checks (R3 + R5)
    legacy_json = tmp_path / "legacy.json"
    rc_legacy = sc.main(["--mode", "mock", "--only", "both", "--out-json", str(legacy_json)])
    assert rc_legacy == 0
    legacy_payload = json.loads(legacy_json.read_text(encoding="utf-8"))
    assert legacy_payload["counts"] == {"total": 7, "pass": 7, "fail": 0, "skipped": 0}
    assert [c["id"] for c in legacy_payload["checks"]] == [
        "R3-1",
        "R3-2",
        "R3-3",
        "R5-1",
        "R5-2",
        "R5-3",
        "R5-4",
    ]
