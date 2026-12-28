"""100% offline deterministic pytest suite for Wave 3C (PR #279 / #281 / #271) scaffold.

Covers:
1. End-to-end `--dry-run-fixture` (default bare invocation, built-in flag, and JSON file path)
   with ZERO subprocess calls, `ALL PASS`, and recursive zero-`"eval"` / zero-credential /
   zero-personal-path checks.
2. Gate C1 (`PR #279` composite `qsuite factor corr` nested-slot deadlock fix):
   timeout (`>= 300s`), retry overflow (`attempts > 2`), failures/status error,
   `worker_elapsed_ms == 0` deadlock signature, missing tier (`n=15`), wrong `n=2` anchors,
   wrong `study_id`, `fc_3322` Spearman drift (`>= 1e-6`), `export-scores` MAE drift (`>= 0.025`),
   and OOS date leak (`> 2024-12-31`).
3. Gate C2 (`PR #281` GP `ExactDedup >110d` dynamic warmup & `auto_flip_sign=false`):
   `ExactDedup` error counter & log detection, `max_lookback_days <= 110`, `status != completed`,
   `worker disconnected` counter & log detection, `auto_flip_sign == True`, negative HoF elite
   crowding `> 0%` (via flag, negative ICIR, and negated TOML), wasted `gate1` negative-failed
   `window_probe`, cross-leg `field_groups` leaks, and non-blocking `CONDITIONAL` advisory when
   canonical `capabilities.factor_dsl` enums are rejected.
4. Gate C3 (`PR #271` `Arena 5 (5d)` + optional `F-9` `allow_replace` + blind-state guards):
   all Arena 5 threshold mismatches (including `min_margin_bps = None`), `allow_replace`
   scope / `delta_ir` / sign-flip replacement / `corr_vol` & `corr_liq` degradation /
   deleted anchor / malformed optional structured fields, optional omission passing,
   `Seg2 LOCKED` violations, recursive `"eval"` key leakage, and synthetic credential /
   personal-path pre-write blocking.
5. Mocked `--live` safety guardrails: read-only CLI allowlist enforcement and graceful
   `NOT_DEPLOYED / SKIPPED` degradation (non-strict `rc == 0`, strict `rc == 1`).
6. Self-hygiene & sanitization regression checks via `scripts/check_alpha_branch_hygiene.py`.

ZERO `qworker`, ZERO live `qsuite` calls, ZERO network access.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_module(name: str, filename: str) -> ModuleType:
    path = SCRIPTS_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


W3C = _load_module("accept_qsuite_wave3c_scaffold_unit", "accept_qsuite_wave3c_scaffold.py")
HYGIENE = _load_module("check_alpha_branch_hygiene_for_w3c", "check_alpha_branch_hygiene.py")


# ---------------------------------------------------------------------------
# 1. End-to-End Offline Dry-Run (Default, Built-in Flag, File Fixture)
# ---------------------------------------------------------------------------


def test_dry_run_fixture_default_and_builtin_zero_subprocess(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def _forbid_subprocess(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"subprocess.run must never be called in dry-run mode: {args}")

    monkeypatch.setattr(subprocess, "run", _forbid_subprocess)

    # Default bare invocation (no flags)
    assert W3C.main([]) == 0
    bare_summary = json.loads(capsys.readouterr().out)
    assert bare_summary["overall_status"] == "PASS"
    assert bare_summary["overall_pass"] is True

    # Built-in --dry-run-fixture with checked output
    out_builtin = tmp_path / "w3c_builtin.json"
    assert W3C.main(["--dry-run-fixture", "--out", str(out_builtin)]) == 0
    capsys.readouterr()
    written = json.loads(out_builtin.read_text(encoding="utf-8"))
    assert written["summary"]["C1_pr279_factor_corr"] == "PASS"
    assert written["summary"]["C2_pr281_gp_dedup_hof"] == "PASS"
    assert written["summary"]["C3_pr271_arena5_allow_replace"] == "PASS"
    assert written["summary"]["C3_profile"] == "both"
    assert written["summary"]["C4_pr275_foreign_keys"] == "PASS"
    assert written["summary"]["global_guards_pass"] is True
    assert written["summary"]["overall_status"] == "PASS"
    assert W3C.find_eval_keys_recursive(written) == []
    assert W3C.find_credential_leaks_recursive(written) == []
    assert W3C.find_personal_paths_recursive(written) == []

    # File-backed --dry-run-fixture PATH
    fx_path = tmp_path / "w3c_fx.json"
    out_file = tmp_path / "w3c_file_report.json"
    fx_path.write_text(json.dumps(W3C.build_wave3c_dry_run_fixture()), encoding="utf-8")
    assert W3C.main(["--dry-run-fixture", str(fx_path), "--out", str(out_file)]) == 0
    capsys.readouterr()
    written_file = json.loads(out_file.read_text(encoding="utf-8"))
    assert written_file["summary"]["overall_status"] == "PASS"
    assert W3C.find_eval_keys_recursive(written_file) == []


# ---------------------------------------------------------------------------
# 2. Gate C1 — PR #279 Composite `factor corr` Negative Interceptions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case_id", "mutator", "expected_failed_check"),
    [
        (
            "timeout_exact_300s",
            lambda fx: fx["gate_c1"]["runs"][2].__setitem__("wall_elapsed_s", 300.0),
            "all_runs_under_300s",
        ),
        (
            "timeout_over_300s",
            lambda fx: fx["gate_c1"]["runs"][2].__setitem__("wall_elapsed_s", 345.0),
            "all_runs_under_300s",
        ),
        (
            "attempts_exceed_2",
            lambda fx: fx["gate_c1"]["runs"][1].__setitem__("attempts", 3),
            "all_runs_attempts_le_2",
        ),
        (
            "nonzero_failures",
            lambda fx: fx["gate_c1"]["runs"][0].__setitem__("failures", 1),
            "all_runs_completed_zero_failures",
        ),
        (
            "failed_status",
            lambda fx: fx["gate_c1"]["runs"][1].__setitem__("status", "failed"),
            "all_runs_completed_zero_failures",
        ),
        (
            "worker_elapsed_ms_zero_deadlock",
            lambda fx: fx["gate_c1"]["runs"][0].__setitem__("worker_elapsed_ms", 0),
            "all_runs_worker_elapsed_ms_positive",
        ),
        (
            "missing_n15_tier",
            lambda fx: fx["gate_c1"]["runs"].pop(2),
            "all_required_tiers_present",
        ),
        (
            "wrong_n2_anchor_factors",
            lambda fx: fx["gate_c1"]["runs"][0].__setitem__("factor_ids", [68490, 68742]),
            "n2_anchor_factors_exact",
        ),
        (
            "wrong_study_id",
            lambda fx: fx["gate_c1"]["runs"][0].__setitem__("study_id", 22),
            "all_runs_study_24",
        ),
        (
            "fc_3322_spearman_drift",
            lambda fx: fx["gate_c1"]["fc_3322_anchors"][0].__setitem__(
                "observed_corr", 0.2810470
            ),
            "fc_3322_max_abs_diff_lt_1e6",
        ),
        (
            "export_scores_mae_drift",
            lambda fx: fx["gate_c1"]["export_scores_calibration"]["pairs"][0].__setitem__(
                "export_scores_corr", 0.45
            ),
            "export_scores_mae_lt_0_025",
        ),
        (
            "oos_end_date_leak",
            lambda fx: fx["gate_c1"]["runs"][2].__setitem__(
                "end_date", "2025-" + "02-01"
            ),
            "all_dates_in_sample_le_2024_12_31",
        ),
    ],
)
def test_gate_c1_negative_interceptions(
    case_id: str, mutator: Any, expected_failed_check: str
) -> None:
    fx = copy.deepcopy(W3C.build_wave3c_dry_run_fixture())
    mutator(fx)
    report = W3C.run_wave3c_acceptance(fx)
    assert report["summary"]["C1_pr279_factor_corr"] == "FAIL", case_id
    assert report["C1"]["checks"][expected_failed_check] is False, case_id
    assert report["summary"]["overall_status"] == "FAIL"
    assert report["summary"]["overall_pass"] is False


# ---------------------------------------------------------------------------
# 3. Gate C2 — PR #281 GP ExactDedup / HoF Negatives & CONDITIONAL Advisory
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case_id", "mutator", "expected_failed_check"),
    [
        (
            "exact_dedup_counter_nonzero",
            lambda fx: fx["gate_c2"]["gp_run"].__setitem__("exact_dedup_warmup_errors", 1),
            "zero_exact_dedup_warmup_errors",
        ),
        (
            "exact_dedup_crash_in_logs",
            lambda fx: fx["gate_c2"]["gp_run"]["events"].append(
                {"event_id": 9, "message": "ExactDedup warmup error: 110d limit exceeded"}
            ),
            "zero_exact_dedup_warmup_errors",
        ),
        (
            "lookback_not_gt_110d",
            lambda fx: fx["gate_c2"]["gp_run"].__setitem__("max_lookback_days", 110),
            "exact_dedup_warmup_gt_110d_exercised",
        ),
        (
            "gp_status_not_completed",
            lambda fx: fx["gate_c2"]["gp_run"].__setitem__("status", "failed"),
            "status_is_completed",
        ),
        (
            "worker_disconnected_counter",
            lambda fx: fx["gate_c2"]["gp_run"].__setitem__("worker_disconnected_errors", 2),
            "zero_worker_disconnected_errors",
        ),
        (
            "worker_disconnected_log_message",
            lambda fx: fx["gate_c2"]["gp_run"]["events"].append(
                {"event_id": 10, "message": "fatal: worker disconnected during eval"}
            ),
            "zero_worker_disconnected_errors",
        ),
        (
            "auto_flip_sign_true",
            lambda fx: fx["gate_c2"]["gp_run"].__setitem__("auto_flip_sign", True),
            "auto_flip_sign_is_false",
        ),
        (
            "negative_hof_flag",
            lambda fx: fx["gate_c2"]["hof_elites"][0].__setitem__("sign_flipped", True),
            "neg_hof_crowding_rate_zero",
        ),
        (
            "negative_hof_raw_icir",
            lambda fx: fx["gate_c2"]["hof_elites"][1].__setitem__("raw_rank_ic_ir", -0.25),
            "neg_hof_crowding_rate_zero",
        ),
        (
            "negative_hof_auto_negated_toml",
            lambda fx: fx["gate_c2"]["hof_elites"][2].__setitem__(
                "expr_toml", 'output = "-(cs_rank(ocf_ttm))"'
            ),
            "neg_hof_crowding_rate_zero",
        ),
        (
            "wasted_window_probe_candidate",
            lambda fx: fx["gate_c2"]["candidates"][1].update(
                {"window_probe_executed": True, "window_probe_calls": 1}
            ),
            "gate1_neg_failed_window_probe_waste_zero",
        ),
        (
            "wasted_window_probe_stats_counter",
            lambda fx: fx["gate_c2"]["window_probe_stats"].__setitem__(
                "gate1_neg_failed_window_probe_waste", 3
            ),
            "gate1_neg_failed_window_probe_waste_zero",
        ),
        (
            "cross_leg_leak_in_hof_elite",
            lambda fx: fx["gate_c2"]["hof_elites"][0].__setitem__(
                "field_groups", ["fundamental", "intraday"]
            ),
            "zero_cross_leg_field_group_leaks",
        ),
        (
            "cross_leg_leak_in_candidate",
            lambda fx: fx["gate_c2"]["candidates"][0].__setitem__(
                "field_groups", ["cap_valuation", "ownership"]
            ),
            "zero_cross_leg_field_group_leaks",
        ),
    ],
)
def test_gate_c2_negative_interceptions(
    case_id: str, mutator: Any, expected_failed_check: str
) -> None:
    fx = copy.deepcopy(W3C.build_wave3c_dry_run_fixture())
    mutator(fx)
    report = W3C.run_wave3c_acceptance(fx)
    assert report["summary"]["C2_pr281_gp_dedup_hof"] == "FAIL", case_id
    assert report["C2"]["checks"][expected_failed_check] is False, case_id
    assert report["summary"]["overall_status"] == "FAIL"


def test_gate_c2_canonical_enum_mismatch_is_nonblocking_conditional(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fx = copy.deepcopy(W3C.build_wave3c_dry_run_fixture())
    fx["gate_c2"]["field_groups_compat_probe"] = {
        "requested_field_groups": ["fundamental", "cap_valuation", "ohlcv"],
        "accepted": False,
        "http_status": 400,
        "error": "unknown field_group: cap_valuation",
    }
    fx_path = tmp_path / "w3c_conditional.json"
    fx_path.write_text(json.dumps(fx), encoding="utf-8")

    rc = W3C.main(["--dry-run-fixture", str(fx_path)])
    summary = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert summary["C1_pr279_factor_corr"] == "PASS"
    assert summary["C2_pr281_gp_dedup_hof"] == "CONDITIONAL_PASS"
    assert summary["C3_pr271_arena5_allow_replace"] == "PASS"
    assert summary["overall_status"] == "CONDITIONAL_PASS"
    assert summary["overall_pass"] is True

    report = W3C.run_wave3c_acceptance(fx)
    assert report["C2"]["pass"] is True
    assert report["C2"]["advisories"]["field_groups_canonical_enum_compat"]["advisory_status"] == "CONDITIONAL"


# ---------------------------------------------------------------------------
# 4. Gate C3 — PR #271 Arena 5, F-9 allow_replace, Seg2 LOCKED & Blind Guards
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case_id", "mutator", "expected_failed_check"),
    [
        (
            "min_margin_bps_null",
            lambda fx: fx["gate_c3"]["arena"].__setitem__("min_margin_bps", None),
            "arena_min_margin_bps_is_15",
        ),
        (
            "min_margin_bps_10",
            lambda fx: fx["gate_c3"]["arena"].__setitem__("min_margin_bps", 10.0),
            "arena_min_margin_bps_is_15",
        ),
        (
            "min_rank_ic_5d_null",
            lambda fx: fx["gate_c3"]["arena"].__setitem__("min_rank_ic_5d", None),
            "arena_min_rank_ic_5d_is_0_009",
        ),
        (
            "min_rank_ic_5d_wrong",
            lambda fx: fx["gate_c3"]["arena"].__setitem__("min_rank_ic_5d", 0.015),
            "arena_min_rank_ic_5d_is_0_009",
        ),
        (
            "min_rank_ic_ir_5d_wrong",
            lambda fx: fx["gate_c3"]["arena"].__setitem__("min_rank_ic_ir_5d", 0.18),
            "arena_min_rank_ic_ir_5d_is_0_22",
        ),
        (
            "max_turnover_035",
            lambda fx: fx["gate_c3"]["arena"].__setitem__("max_two_sided_turnover", 0.35),
            "arena_max_two_sided_turnover_is_0_25",
        ),
        (
            "min_autocorr_075",
            lambda fx: fx["gate_c3"]["arena"].__setitem__("min_rank_autocorr_1d", 0.75),
            "arena_min_rank_autocorr_1d_is_0_80",
        ),
        (
            "fee_bps_zero",
            lambda fx: fx["gate_c3"]["arena"].__setitem__("fee_bps", 0.0),
            "arena_fee_bps_is_15",
        ),
        (
            "neutralize_wrong",
            lambda fx: fx["gate_c3"]["arena"].__setitem__("neutralize", "sector"),
            "arena_neutralize_is_sector_size",
        ),
        (
            "arena_end_date_oos",
            lambda fx: fx["gate_c3"]["arena"].__setitem__("end_date", "2025-" + "06-30"),
            "arena_end_date_is_2024_12_31",
        ),
        (
            "arena_name_wrong",
            lambda fx: fx["gate_c3"]["arena"].__setitem__("name", "cn_a_sector_size_2018_2024"),
            "arena_name_matches",
        ),
        (
            "allow_replace_default_scope_cross_wave",
            lambda fx: fx["gate_c3"]["allow_replace"].__setitem__("default_scope", "cross_wave"),
            "allow_replace_default_scope_intra_wave",
        ),
        (
            "allow_replace_min_delta_ir_too_low",
            lambda fx: fx["gate_c3"]["allow_replace"].__setitem__("min_delta_ir", 0.05),
            "allow_replace_min_delta_ir_ge_0_15",
        ),
        (
            "allow_replace_event_delta_ir_below_015",
            lambda fx: fx["gate_c3"]["allow_replace"]["events"][0].__setitem__(
                "candidate_ir", 1.00
            ),
            "allow_replace_delta_ir_ge_0_15",
        ),
        (
            "allow_replace_sign_flip_replaces_native_pos",
            lambda fx: fx["gate_c3"]["allow_replace"]["events"][0].__setitem__(
                "candidate_auto_negated", True
            ),
            "allow_replace_zero_flip_replace_native_pos",
        ),
        (
            "allow_replace_corr_vol_drop_exceeded",
            lambda fx: fx["gate_c3"]["allow_replace"]["events"][0].update(
                {"anchor_corr_vol": -0.241, "candidate_corr_vol": -0.339}
            ),
            "allow_replace_style_non_degradation",
        ),
        (
            "allow_replace_corr_liq_flipped_negative",
            lambda fx: fx["gate_c3"]["allow_replace"]["events"][0].update(
                {"anchor_corr_liq": 0.101, "candidate_corr_liq": -0.096}
            ),
            "allow_replace_style_non_degradation",
        ),
        (
            "allow_replace_anchor_deleted",
            lambda fx: fx["gate_c3"]["allow_replace"]["events"][0].__setitem__(
                "anchor_post_status", "deleted"
            ),
            "allow_replace_anchor_superseded_not_deleted",
        ),
        (
            "allow_replace_invalid_dup_corr",
            lambda fx: fx["gate_c3"]["allow_replace"]["events"][0].__setitem__(
                "dup_corr", 1.5
            ),
            "allow_replace_structured_fields_valid",
        ),
        (
            "allow_replace_mismatched_replaced_by_id",
            lambda fx: fx["gate_c3"]["allow_replace"]["events"][0].__setitem__(
                "replaced_by_factor_id", 99999
            ),
            "allow_replace_structured_fields_valid",
        ),
        (
            "seg2_unlocked_timestamp",
            lambda fx: fx["study_24"]["study"]["segments"][1].__setitem__(
                "unlocked_at", "2026-12-27T14:00:00Z"
            ),
            "study24_seg2_locked",
        ),
        (
            "seg2_active_segment_seq_2",
            lambda fx: fx["study_24"]["study"].__setitem__("current_segment_seq", 2),
            "study24_current_segment_seq_is_1",
        ),
        (
            "seg2_status_unlocked",
            lambda fx: fx["study_24"]["study"]["segments"][1].__setitem__("status", "unlocked"),
            "study24_seg2_locked",
        ),
    ],
)
def test_gate_c3_negative_interceptions(
    case_id: str, mutator: Any, expected_failed_check: str
) -> None:
    fx = copy.deepcopy(W3C.build_wave3c_dry_run_fixture())
    mutator(fx)
    report = W3C.run_wave3c_acceptance(fx)
    assert report["summary"]["C3_pr271_arena5_allow_replace"] == "FAIL", case_id
    assert report["C3"]["checks"][expected_failed_check] is False, case_id
    assert report["summary"]["overall_status"] == "FAIL"


def test_gate_c3_optional_allow_replace_and_structured_fields_omitted() -> None:
    # Optional allow_replace not deployed yet -> Gate C3 still PASS
    fx1 = copy.deepcopy(W3C.build_wave3c_dry_run_fixture())
    fx1["gate_c3"]["allow_replace"] = {"deployed": False}
    r1 = W3C.run_wave3c_acceptance(fx1)
    assert r1["summary"]["C3_pr271_arena5_allow_replace"] == "PASS"
    assert r1["C3"]["observed"]["allow_replace"]["status"] == "NOT_DEPLOYED"

    # Optional structured fields absent on events -> Gate C3 still PASS
    fx2 = copy.deepcopy(W3C.build_wave3c_dry_run_fixture())
    for ev in fx2["gate_c3"]["allow_replace"]["events"]:
        for key in ("dup_of_factor_id", "dup_corr", "replaced_by_factor_id"):
            ev.pop(key, None)
    r2 = W3C.run_wave3c_acceptance(fx2)
    assert r2["summary"]["C3_pr271_arena5_allow_replace"] == "PASS"
    assert r2["C3"]["observed"]["allow_replace"]["structured_fields_status"] == "NOT_PRESENT_OPTIONAL"


@pytest.mark.parametrize(
    ("case_id", "mutator"),
    [
        (
            "eval_key_in_c1",
            lambda fx: fx["gate_c1"]["runs"][0].__setitem__("eval", {"ir": 1.2}),
        ),
        (
            "eval_key_in_c2",
            lambda fx: fx["gate_c2"]["hof_elites"][0].__setitem__("eval", {"rank_ic_5d": 0.02}),
        ),
        (
            "eval_key_in_c3",
            lambda fx: fx["gate_c3"]["arena"].__setitem__("eval", {"end_date": "2024-12-31"}),
        ),
        (
            "eval_key_top_level",
            lambda fx: fx.__setitem__("nested", [{"eval": {"ir": 2.0}}]),
        ),
    ],
)
def test_recursive_eval_key_hard_guard_and_prewrite_block(
    tmp_path: Path, case_id: str, mutator: Any
) -> None:
    fx = copy.deepcopy(W3C.build_wave3c_dry_run_fixture())
    mutator(fx)
    report = W3C.run_wave3c_acceptance(fx)
    assert report["global_guards"]["zero_eval_keys"] is False, case_id
    assert report["summary"]["global_guards_pass"] is False, case_id
    assert report["summary"]["overall_status"] == "FAIL", case_id

    blocked = tmp_path / f"blocked_{case_id}.json"
    with pytest.raises(RuntimeError, match="eval"):
        W3C.write_json_checked(fx, blocked)
    assert not blocked.exists()


def test_prewrite_guard_blocks_credentials_and_personal_paths(tmp_path: Path) -> None:
    # Construct synthetic sensitive strings dynamically so this test file stays 100% clean
    sk_val = "sk-" + "proj-AbCdEf1234567890XyZ9876"
    personal_dir = "/" + "Users" + "/demo_researcher/work"

    fx_cred = copy.deepcopy(W3C.build_wave3c_dry_run_fixture())
    fx_cred["gate_c2"]["gp_run"]["events"].append({"message": f"leaked={sk_val}"})
    out_cred = tmp_path / "blocked_cred.json"
    with pytest.raises(RuntimeError, match="credential"):
        W3C.write_json_checked(fx_cred, out_cred)
    assert not out_cred.exists()

    fx_path = copy.deepcopy(W3C.build_wave3c_dry_run_fixture())
    fx_path["gate_c1"]["note"] = personal_dir
    out_path = tmp_path / "blocked_path.json"
    with pytest.raises(RuntimeError, match="personal path"):
        W3C.write_json_checked(fx_path, out_path)
    assert not out_path.exists()


# ---------------------------------------------------------------------------
# 5. Mocked `--live` Read-Only Allowlist & Graceful Degradation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "forbidden_args",
    [
        ["factor", "corr", "--study", "24", "--factors", "68490,69596"],
        ["gp", "start", "--arena", "4"],
        ["mining-arena", "create", "--name", "cn_a_sector_size_5d_2018_2024"],
        ["llm-mine", "propose", "--arena", "4"],
        ["combine", "run", "--study", "24"],
        ["factor-set", "create", "--name", "test"],
        ["study", "seed", "--study", "24"],
        ["backtest", "run"],
        ["factor", "show", "13856", "--study", "24"],
    ],
)
def test_live_readonly_allowlist_blocks_write_or_heavy_commands(
    forbidden_args: list[str],
) -> None:
    with pytest.raises(RuntimeError, match="Read-only safety guard blocked"):
        W3C._run_readonly_cli(forbidden_args)


def test_live_mode_graceful_not_deployed_and_skipped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def _mock_readonly_json(args: list[str]) -> Any:
        if args[:1] == ["capabilities"]:
            return {"build_id": "pre-wave3c", "protocol_version": 50}
        if args[:2] == ["study", "show"]:
            return W3C.build_wave3c_dry_run_fixture()["study_24"]
        if args[:2] == ["mining-arena", "list"]:
            return {"items": [{"id": 4, "name": "cn_a_sector_size_2018_2024"}]}
        if args[:2] == ["factor", "list"]:
            return {
                "total": 1,
                "items": [{"factor": {"id": 71716}, "arena_ids": [5]}],
            }
        if args[:2] == ["mining-arena", "rejections"]:
            return {
                "total": 1,
                "items": [{"candidate_id": 7011, "reason": "quality_failed"}],
            }
        raise AssertionError(f"Unexpected live command in mock: {args}")

    monkeypatch.setattr(W3C, "_run_readonly_cli_json", _mock_readonly_json)

    # Non-strict --live returns 0 with graceful NOT_DEPLOYED / PENDING / SKIPPED
    out_live = tmp_path / "live_pre_deploy.json"
    assert W3C.main(["--live", "--out", str(out_live)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["C1_pr279_factor_corr"] == "SKIPPED"
    assert summary["C2_pr281_gp_dedup_hof"] == "SKIPPED"
    assert summary["C3_pr271_arena5_allow_replace"] == "NOT_DEPLOYED"
    assert summary["C4_pr275_foreign_keys"] == "PENDING"
    assert summary["overall_status"] == "NOT_DEPLOYED"
    assert summary["global_guards_pass"] is True

    # Strict --live returns 1 when gates are not yet deployed / missing PR #275 fields
    out_strict = tmp_path / "live_strict.json"
    assert W3C.main(["--live", "--strict", "--out", str(out_strict)]) == 1
    strict_summary = json.loads(capsys.readouterr().out)
    assert strict_summary["C4_pr275_foreign_keys"] == "FAIL"

    # Arena 5 present without 5d fields still returns NOT_DEPLOYED
    def _mock_partial_arena(args: list[str]) -> Any:
        if args[:2] == ["mining-arena", "list"]:
            return {"items": [{"id": 5, "name": "cn_a_sector_size_5d_2018_2024", "fee_bps": 15.0}]}
        return _mock_readonly_json(args)

    monkeypatch.setattr(W3C, "_run_readonly_cli_json", _mock_partial_arena)
    bundle = W3C.collect_live_bundle()
    assert bundle["gate_c3"]["status"] == "NOT_DEPLOYED"


# ---------------------------------------------------------------------------
# 5b. Gate C3 Dual Frozen 5d Reference Profiles (`all_stock_5d` + `csi800_5d`)
# ---------------------------------------------------------------------------


def test_gate_c3_dual_profiles_positive_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    fx = W3C.build_wave3c_dry_run_fixture()
    dual = W3C.verify_dual_arena_5d_profiles(fx["gate_c3"]["arena"], fx["gate_c3"]["arena_csi800"])
    assert dual["pass"] is True
    assert dual["profiles"]["all_stock_5d"]["status"] == "PASS"
    assert dual["profiles"]["csi800_5d"]["status"] == "PASS"

    for prof in ("both", "all_stock_5d", "csi800_5d"):
        assert W3C.main(["--dry-run-fixture", "--profile", prof]) == 0
        summary = json.loads(capsys.readouterr().out)
        assert summary["C3_pr271_arena5_allow_replace"] == "PASS", prof
        assert summary["C3_profile"] == prof
        assert summary["overall_status"] == "PASS"

    # Backward compatibility: legacy fixture without arena_csi800 still passes in profile="both"
    legacy = copy.deepcopy(fx)
    legacy["gate_c3"].pop("arena_csi800")
    legacy_rep = W3C.run_wave3c_acceptance(legacy, profile="both")
    assert legacy_rep["C3"]["status"] == "PASS"
    assert legacy_rep["C3"]["observed"]["profiles"]["csi800_5d"]["status"] == "NOT_PRESENT_OPTIONAL"


@pytest.mark.parametrize(
    ("case_id", "mutator", "expected_failed_check"),
    [
        (
            "csi800_turnover_025_too_loose",
            lambda a: a.__setitem__("max_two_sided_turnover", 0.25),
            "arena_max_two_sided_turnover_is_0_10",
        ),
        (
            "csi800_wrong_universe",
            lambda a: a.__setitem__("universe", "all-stock"),
            "arena_universe_is_000906_sh",
        ),
        (
            "csi800_wrong_benchmark",
            lambda a: a.__setitem__("benchmark", "000906.SH"),
            "arena_benchmark_is_h00300_csi",
        ),
        (
            "csi800_wrong_fee_bps",
            lambda a: a.__setitem__("fee_bps", 0.0),
            "arena_fee_bps_is_15",
        ),
        (
            "csi800_oos_discovery_end_date",
            lambda a: a.__setitem__("discovery_end_date", "2025-" + "01-15"),
            "arena_discovery_end_date_is_2024_12_31",
        ),
        (
            "csi800_null_discovery_end_date",
            lambda a: a.__setitem__("discovery_end_date", None),
            "arena_discovery_end_date_is_2024_12_31",
        ),
        (
            "csi800_wrong_min_rank_ic_5d",
            lambda a: a.__setitem__("min_rank_ic_5d", 0.015),
            "arena_min_rank_ic_5d_is_0_009",
        ),
        (
            "csi800_wrong_min_rank_ic_ir_5d",
            lambda a: a.__setitem__("min_rank_ic_ir_5d", 0.18),
            "arena_min_rank_ic_ir_5d_is_0_22",
        ),
        (
            "csi800_wrong_min_margin_bps",
            lambda a: a.__setitem__("min_margin_bps", 10.0),
            "arena_min_margin_bps_is_15",
        ),
        (
            "csi800_wrong_min_rank_autocorr_1d",
            lambda a: a.__setitem__("min_rank_autocorr_1d", 0.75),
            "arena_min_rank_autocorr_1d_is_0_80",
        ),
        (
            "csi800_wrong_name",
            lambda a: a.__setitem__("name", "cn_a_csi800_sector_size_2018_2024"),
            "arena_name_matches",
        ),
    ],
)
def test_gate_c3_csi800_profile_negative_interceptions(
    case_id: str, mutator: Any, expected_failed_check: str
) -> None:
    fx = copy.deepcopy(W3C.build_wave3c_dry_run_fixture())
    mutator(fx["gate_c3"]["arena_csi800"])

    rep_single = W3C.run_wave3c_acceptance(fx, profile="csi800_5d")
    assert rep_single["C3"]["status"] == "FAIL", case_id
    assert rep_single["C3"]["checks"][expected_failed_check] is False, case_id

    rep_both = W3C.run_wave3c_acceptance(fx, profile="both")
    assert rep_both["C3"]["status"] == "FAIL", case_id
    assert rep_both["C3"]["checks"][f"csi800_{expected_failed_check}"] is False, case_id


# ---------------------------------------------------------------------------
# 5c. Gate C4 (`PR #275` Structured Foreign Keys) & Plural `"evals"` Guard
# ---------------------------------------------------------------------------


def test_gate_c4_full_coverage_nested_and_edge_cases() -> None:
    # Full coverage from built-in fixture
    fx = copy.deepcopy(W3C.build_wave3c_dry_run_fixture())
    rep = W3C.run_wave3c_acceptance(fx)
    assert rep["C4"]["status"] == "PASS"
    assert rep["C4"]["observed"]["factor_list"]["state"] == "FULL_COVERAGE"
    assert rep["C4"]["observed"]["rejections"]["state"] == "FULL_COVERAGE"

    # Nested factor.proposal_id / factor.job_id extraction also passes
    nested_bundle = {
        "arena_id": 6,
        "factor_list": {
            "items": [
                {"factor": {"id": 80001, "proposal_id": 70, "job_id": 3600}},
            ]
        },
        "rejections": {
            "items": [
                {"candidate": {"id": 9001, "proposal_id": 70, "job_id": 3600}},
            ]
        },
    }
    res_nested = W3C.verify_gate_c4_pr275_foreign_keys(nested_bundle, expected_arena_id=6)
    assert res_nested["status"] == "PASS"

    # Missing fields: default FAIL, PENDING only when allow_pending_on_missing_fields=True
    missing_bundle = {
        "arena_id": 5,
        "factor_list": {"items": [{"factor": {"id": 71716}}]},
        "rejections": {"items": [{"candidate_id": 7011, "reason": "quality_failed"}]},
    }
    res_missing_fail = W3C.verify_gate_c4_pr275_foreign_keys(missing_bundle)
    assert res_missing_fail["status"] == "FAIL"
    assert "MISSING_FIELDS" in res_missing_fail["diagnosis"]

    res_missing_pending = W3C.verify_gate_c4_pr275_foreign_keys(
        missing_bundle, allow_pending_on_missing_fields=True
    )
    assert res_missing_pending["status"] == "PENDING"
    assert "PENDING" in res_missing_pending["diagnosis"]

    # Partial missing field (job_id missing on rejections) -> ALWAYS FAIL
    partial_bundle = copy.deepcopy(fx["gate_c4"])
    partial_bundle["rejections"]["items"][0].pop("job_id")
    res_partial = W3C.verify_gate_c4_pr275_foreign_keys(
        partial_bundle, allow_pending_on_missing_fields=True
    )
    assert res_partial["status"] == "FAIL"
    assert res_partial["observed"]["rejections"]["state"] == "PARTIAL_FIELDS_MISSING"

    # Null / empty / invalid values -> ALWAYS FAIL even when allow_pending=True
    for bad_key, bad_val in (
        ("proposal_id", None),
        ("job_id", 0),
        ("job_id", ""),
        ("proposal_id", False),
    ):
        bad_bundle = copy.deepcopy(fx["gate_c4"])
        bad_bundle["factor_list"]["items"][0][bad_key] = bad_val
        res_bad = W3C.verify_gate_c4_pr275_foreign_keys(
            bad_bundle, allow_pending_on_missing_fields=True
        )
        assert res_bad["status"] == "FAIL", (bad_key, bad_val)
        assert res_bad["observed"]["factor_list"]["state"] == "NULL_OR_INVALID_VALUES"

    # Uncovered expected_proposal_ids / expected_job_ids -> FAIL
    uncovered = copy.deepcopy(fx["gate_c4"])
    uncovered["expected_proposal_ids"] = [60, 65, 66, 99]
    assert W3C.verify_gate_c4_pr275_foreign_keys(uncovered)["status"] == "FAIL"

    # Empty factor_list or rejections -> FAIL
    empty_factors = copy.deepcopy(fx["gate_c4"])
    empty_factors["factor_list"]["items"] = []
    assert W3C.verify_gate_c4_pr275_foreign_keys(empty_factors)["status"] == "FAIL"

    empty_rejs = copy.deepcopy(fx["gate_c4"])
    empty_rejs["rejections"]["items"] = []
    assert W3C.verify_gate_c4_pr275_foreign_keys(empty_rejs)["status"] == "FAIL"


def test_gate_c4_live_arena_id_and_eval_stripping(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[list[str]] = []

    def _mock_live(args: list[str]) -> Any:
        calls.append(list(args))
        if args[:1] == ["capabilities"]:
            return {"build_id": "wave3c-live", "protocol_version": 52}
        if args[:2] == ["study", "show"]:
            return W3C.build_wave3c_dry_run_fixture()["study_24"]
        if args[:2] == ["mining-arena", "list"]:
            fx_c3 = W3C.build_wave3c_dry_run_fixture()["gate_c3"]
            return {"items": [fx_c3["arena"], fx_c3["arena_csi800"]]}
        if args[:2] == ["factor", "list"]:
            return {
                "total": 1,
                "items": [
                    {
                        "factor": {"id": 80100, "eval": {"ir": 1.1}},
                        "evals": [{"ir": 1.1}],
                        "proposal_id": 71,
                        "job_id": 3610,
                    }
                ],
            }
        if args[:2] == ["mining-arena", "rejections"]:
            return {
                "total": 1,
                "items": [
                    {
                        "candidate_id": 9100,
                        "reason": "quality_failed",
                        "eval": {"ir": -0.2},
                        "proposal_id": 71,
                        "job_id": 3610,
                    }
                ],
            }
        raise AssertionError(f"Unexpected live command: {args}")

    monkeypatch.setattr(W3C, "_run_readonly_cli_json", _mock_live)
    out_file = tmp_path / "live_arena6.json"
    rc = W3C.main(["--live", "--arena-id", "6", "--out", str(out_file)])
    assert rc == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["C3_pr271_arena5_allow_replace"] == "PASS"
    assert summary["C4_pr275_foreign_keys"] == "PASS"
    assert summary["global_guards_pass"] is True

    assert ["factor", "list", "--arena", "6", "--limit", "200"] in calls
    assert ["mining-arena", "rejections", "6"] in calls

    written = json.loads(out_file.read_text(encoding="utf-8"))
    assert W3C.find_eval_keys_recursive(written) == []


def test_plural_evals_key_blocked_by_global_and_prewrite_guards(tmp_path: Path) -> None:
    fx = copy.deepcopy(W3C.build_wave3c_dry_run_fixture())
    fx["gate_c4"]["factor_list"]["items"][0]["factor"]["evals"] = [{"ir": 0.9}]
    report = W3C.run_wave3c_acceptance(fx)
    assert report["global_guards"]["zero_eval_keys"] is False
    assert report["summary"]["global_guards_pass"] is False
    assert report["summary"]["overall_status"] == "FAIL"

    blocked = tmp_path / "blocked_evals.json"
    with pytest.raises(RuntimeError, match="eval"):
        W3C.write_json_checked(fx, blocked)
    assert not blocked.exists()


# ---------------------------------------------------------------------------
# 6. Self-Hygiene & Sanitization Check
# ---------------------------------------------------------------------------


def test_wave3c_deliverables_pass_hygiene_and_sanitization() -> None:
    for path in (
        REPO_ROOT / "scripts" / "accept_qsuite_wave3c_scaffold.py",
        REPO_ROOT / "tests" / "test_wave3c_scaffold.py",
    ):
        assert path.exists(), f"Missing deliverable: {path}"
        rel = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        san = HYGIENE.check_sanitization(rel, text, strict_personal_paths=True)
        assert san["status"] == "PASS", f"{rel} failed sanitization: {san}"
        if rel.startswith("scripts/"):
            oos = HYGIENE.check_oos_date_leakage(rel, text)
            assert oos["status"] == "PASS", f"{rel} failed OOS date guard: {oos}"
