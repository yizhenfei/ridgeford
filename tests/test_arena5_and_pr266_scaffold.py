"""100% offline deterministic pytest regression suite for Offline-7 deliverables:

Part 1 — Module A (`scripts/calibrate_arena5_5d_gates.py` & `v2-arena5-5d-gate-calibration.md`):
- Verifies exact local Arena 4 2,168-factor corpus closure (Pilot 7 + W1 563 + W2 864 + W3 734),
  100% `discovery_end_date == "2024-12-31"` in-sample purity, and 11/11 required metric completeness.
- Asserts the unique recommended Arena 5 5d gate package achieves `96` gem recall `>= 85%`
  (`88/96 = 91.67%`, Leg A 72/77, Leg B 13/14, Leg C 3/5) and 7-year negative-IR noise
  interception `>= 95%` (`929/929 = 100.00%`) both without and with baseline `IR >= 0.80`.
- Verifies single-dimension monotonicity, inclusive boundary semantics, FS#84 IC-only ablation,
  and ±1-step flat-plateau stability (all 10 single-dim perturbations + both 5D joint corners).

Part 2 — Module B (`scripts/accept_qsuite_pr266_scaffold.py`):
- Full deterministic offline mock fixtures testing S1..S4 all-green path (including CLI
  `--dry-run-fixture` invocation and pre-write guard verification).
- Negative regression interception for:
  * S1: missing/invalid `requires_approval` contract, wrong role/protocol, non-404 tasks contract
  * S2: `requires_approval=true` erroneously auto-enqueued (non-pending / assigned `job_id`),
        `requires_approval=false` stuck in `pending`, research self-approve not returning `403`
  * S3: credential/token/API-key/Bearer/JWT/PEM leaks, `research`-role billing/cost-privacy leaks,
        non-monotonic event timelines, missing task in list
  * S4: restricted task returning `200`/`403` instead of `404`, existence/cost hints inside `404`,
        restricted task appearing in `tasks list`, and nested `"eval"` key injection pre-write block.

Part 3 — Offline-7 self-hygiene & sanitization check via `scripts/check_alpha_branch_hygiene.py`.

ZERO `qworker` calls, ZERO `qsuite` CLI invocations, ZERO network access.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
CALIBRATION_DOC = REPO_ROOT / "docs" / "experiments" / "v2-arena5-5d-gate-calibration.md"


def _load_module(name: str, filename: str) -> ModuleType:
    path = SCRIPTS_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


CAL = _load_module("calibrate_arena5_5d_gates_unit", "calibrate_arena5_5d_gates.py")
PR266 = _load_module("accept_qsuite_pr266_scaffold_unit", "accept_qsuite_pr266_scaffold.py")
HYGIENE = _load_module("check_alpha_branch_hygiene_for_o7", "check_alpha_branch_hygiene.py")


@pytest.fixture(scope="module")
def arena4_corpus_and_cohorts() -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, list[dict[str, Any]]]]:
    if not (
        (REPO_ROOT / "scratch" / "wave2_raw_dump.json").exists()
        and (REPO_ROOT / "scratch" / "wave3_raw_dump.json").exists()
    ):
        pytest.skip("Local untracked scratch/ Arena 4 raw dumps not present in clean checkout")
    rows, meta = CAL.load_arena4_full_corpus(REPO_ROOT)
    cohorts = CAL.partition_cohorts(rows)
    return rows, meta, cohorts


# ---------------------------------------------------------------------------
# Part 1: Module A — Arena 5 (`5d` Primary Admission Gate) Calibration Tests
# ---------------------------------------------------------------------------


def test_arena4_corpus_exact_counts_completeness_and_in_sample_guard(
    arena4_corpus_and_cohorts: tuple[list[dict[str, Any]], dict[str, Any], dict[str, list[dict[str, Any]]]],
) -> None:
    rows, meta, cohorts = arena4_corpus_and_cohorts
    assert len(rows) == 2168
    assert meta["total_factors"] == 2168
    assert meta["accepted_total"] == 92
    assert meta["rejected_total"] == 2076
    assert meta["all_in_sample_2024_12_31"] is True
    assert meta["all_required_metrics_complete"] is True
    assert meta["wave_breakdown"] == {
        "pilot": {"total": 7, "accepted": 2, "rejected": 5},
        "wave1": {"total": 563, "accepted": 60, "rejected": 503},
        "wave2": {"total": 864, "accepted": 21, "rejected": 843},
        "wave3": {"total": 734, "accepted": 9, "rejected": 725},
    }
    assert len(cohorts["gems_96"]) == 96
    assert len(cohorts["gems_leg_a"]) == 77
    assert len(cohorts["gems_leg_b"]) == 14
    assert len(cohorts["gems_leg_c"]) == 5
    assert len(cohorts["accepted_all"]) == 92
    assert len(cohorts["accepted_native_pos"]) == 32
    assert len(cohorts["neg_ir_noise"]) == 929
    assert len(cohorts["low_qual_rejf"]) == 1839


def test_arena5_recommended_gates_meet_pm_hard_targets_without_and_with_base_ir(
    arena4_corpus_and_cohorts: tuple[list[dict[str, Any]], dict[str, Any], dict[str, list[dict[str, Any]]]],
) -> None:
    rows, _, cohorts = arena4_corpus_and_cohorts

    ev_pure = CAL.evaluate_gate_config(rows, cohorts, CAL.RECOMMENDED_ARENA5_GATES)
    assert ev_pure["meets_hard_targets"] is True
    assert ev_pure["gems_96_recall"] >= 0.85
    assert ev_pure["gems_96_hits"] == 88
    assert ev_pure["gems_leg_a_hits"] == 72
    assert ev_pure["gems_leg_b_hits"] == 13
    assert ev_pure["gems_leg_c_hits"] == 3
    assert ev_pure["neg_ir_interception"] >= 0.95
    assert ev_pure["neg_ir_leaks"] == 0
    assert ev_pure["accepted_all_hits"] == 88
    assert ev_pure["accepted_native_pos_hits"] == 32
    assert ev_pure["low_qual_rejf_interception"] >= 0.70

    ev_stacked = CAL.evaluate_gate_config(
        rows, cohorts, CAL.RECOMMENDED_ARENA5_GATES_WITH_BASE_IR
    )
    assert ev_stacked["meets_hard_targets"] is True
    assert ev_stacked["gems_96_hits"] == 88
    assert ev_stacked["gems_96_recall"] >= 0.85
    assert ev_stacked["neg_ir_interception"] == 1.0
    assert ev_stacked["low_qual_rejf_interception"] == 1.0
    assert ev_stacked["accepted_all_retention"] >= 0.94


@pytest.mark.parametrize(
    ("dim", "ordered_tighter_values"),
    [
        ("min_rank_ic_5d", [0.005, 0.008, 0.009, 0.010, 0.012, 0.015]),
        ("min_rank_ic_ir_5d", [0.15, 0.20, 0.22, 0.25, 0.30, 0.35]),
        ("min_margin_bps", [-10.0, 0.0, 10.0, 15.0, 20.0, 30.0]),
        ("max_two_sided_turnover", [0.35, 0.25, 0.20, 0.15, 0.10, 0.05]),
        ("min_rank_autocorr_1d", [0.75, 0.80, 0.85, 0.90, 0.95, 0.99]),
    ],
)
def test_arena5_gate_monotonicity_across_all_5_dimensions(
    arena4_corpus_and_cohorts: tuple[list[dict[str, Any]], dict[str, Any], dict[str, list[dict[str, Any]]]],
    dim: str,
    ordered_tighter_values: list[float],
) -> None:
    rows, _, cohorts = arena4_corpus_and_cohorts
    base = {
        "min_rank_ic_5d": CAL.RECOMMENDED_ARENA5_GATES.min_rank_ic_5d,
        "min_rank_ic_ir_5d": CAL.RECOMMENDED_ARENA5_GATES.min_rank_ic_ir_5d,
        "min_margin_bps": CAL.RECOMMENDED_ARENA5_GATES.min_margin_bps,
        "max_two_sided_turnover": CAL.RECOMMENDED_ARENA5_GATES.max_two_sided_turnover,
        "min_rank_autocorr_1d": CAL.RECOMMENDED_ARENA5_GATES.min_rank_autocorr_1d,
    }
    prev_admitted = len(rows) + 1
    prev_gems = 97
    prev_neg_block = -1.0

    for val in ordered_tighter_values:
        kwargs = dict(base)
        kwargs[dim] = val
        ev = CAL.evaluate_gate_config(rows, cohorts, CAL.Arena5GateConfig(**kwargs))
        assert ev["total_admitted"] <= prev_admitted
        assert ev["gems_96_hits"] <= prev_gems
        assert ev["neg_ir_interception"] >= prev_neg_block
        prev_admitted = ev["total_admitted"]
        prev_gems = ev["gems_96_hits"]
        prev_neg_block = ev["neg_ir_interception"]


def test_arena5_boundary_equality_semantics() -> None:
    cfg = CAL.RECOMMENDED_ARENA5_GATES
    exact_boundary = {
        "rank_ic_5d": cfg.min_rank_ic_5d,
        "rank_ic_ir_5d": cfg.min_rank_ic_ir_5d,
        "margin_bps": cfg.min_margin_bps,
        "two_sided_turnover": cfg.max_two_sided_turnover,
        "rank_autocorr_1d": cfg.min_rank_autocorr_1d,
        "ir": 0.80,
        "fitness": 0.30,
        "coverage": 0.50,
    }
    assert CAL.passes_gate(exact_boundary, cfg) is True

    # Perturbing each dimension just past its boundary must fail
    eps = 1e-6
    for field, delta in (
        ("rank_ic_5d", -eps),
        ("rank_ic_ir_5d", -eps),
        ("margin_bps", -eps),
        ("two_sided_turnover", +eps),
        ("rank_autocorr_1d", -eps),
    ):
        broken = dict(exact_boundary)
        broken[field] = broken[field] + delta
        assert CAL.passes_gate(broken, cfg) is False, f"{field} boundary failed to reject"


def test_arena5_ic_only_ablation_proves_margin_bps_necessity(
    arena4_corpus_and_cohorts: tuple[list[dict[str, Any]], dict[str, Any], dict[str, list[dict[str, Any]]]],
) -> None:
    rows, _, cohorts = arena4_corpus_and_cohorts
    ablation = CAL.run_ic_only_ablation(rows, cohorts)
    assert len(ablation) >= 20
    # Without min_margin_bps (or IR), ZERO points achieve both gems >= 85% and neg_ir >= 95%
    assert all(not pt["meets_hard_targets"] for pt in ablation)
    # Specifically at (0.009, 0.22), negative-IR leakage exceeds 250 factors!
    center_ab = [
        pt
        for pt in ablation
        if pt["min_rank_ic_5d"] == 0.009 and pt["min_rank_ic_ir_5d"] == 0.22
    ]
    assert len(center_ab) == 1
    assert center_ab[0]["neg_ir_leaks"] > 250
    assert center_ab[0]["neg_ir_interception"] < 0.75


def test_arena5_plateau_sensitivity_all_10_perturbations_and_joint_corners_pass(
    arena4_corpus_and_cohorts: tuple[list[dict[str, Any]], dict[str, Any], dict[str, list[dict[str, Any]]]],
) -> None:
    rows, _, cohorts = arena4_corpus_and_cohorts
    plat = CAL.run_plateau_sensitivity(rows, cohorts, CAL.RECOMMENDED_ARENA5_GATES)
    assert plat["all_10_single_dim_perturbations_pass"] is True
    assert plat["all_including_joint_corners_pass"] is True
    assert len(plat["perturbations"]) == 13  # center + 10 single-dim + 2 joint corners
    for p in plat["perturbations"]:
        assert p["without_base_ir"]["gems_96_recall"] >= 0.85
        assert p["without_base_ir"]["neg_ir_interception"] == 1.0
        assert p["with_base_ir"]["gems_96_recall"] >= 0.85
        assert p["with_base_ir"]["neg_ir_interception"] == 1.0
        assert p["with_base_ir"]["low_qual_rejf_interception"] == 1.0


def test_arena5_calibration_report_doc_exists_and_matches_recommended_package() -> None:
    assert CALIBRATION_DOC.exists(), f"Missing report doc: {CALIBRATION_DOC}"
    text = CALIBRATION_DOC.read_text(encoding="utf-8")
    for token in (
        "cn_a_sector_size_5d_2018_2024",
        "0.009",
        "0.22",
        "15.0",
        "0.25",
        "0.80",
        "91.67%",
        "100.00%",
        "仅文档参考，绝不执行创建",
    ):
        assert token in text, f"Missing expected calibration token {token!r} in report"


# ---------------------------------------------------------------------------
# Part 2: Module B — PR #264 / PR #266 Acceptance Scaffold Tests
# ---------------------------------------------------------------------------


def test_pr266_scaffold_all_green_cli_dry_run_fixture(tmp_path: Path) -> None:
    fixture_data = PR266.build_sample_dry_run_fixture()
    fixture_path = tmp_path / "pr266_fixture.json"
    out_path = tmp_path / "pr266_report.json"
    fixture_path.write_text(json.dumps(fixture_data, indent=2), encoding="utf-8")

    rc = PR266.main(
        [
            "--dry-run-fixture",
            str(fixture_path),
            "--expected-min-protocol",
            "51",
            "--out",
            str(out_path),
        ]
    )
    assert rc == 0
    assert out_path.exists()
    written = json.loads(out_path.read_text(encoding="utf-8"))
    assert written["summary"]["S1_capabilities_contract"] is True
    assert written["summary"]["S2_approval_state_machine"] is True
    assert written["summary"]["S3_tasks_redaction_and_timeline"] is True
    assert written["summary"]["S4_restricted_404_and_blind_guard"] is True
    assert written["summary"]["overall_pass"] is True
    assert PR266.find_eval_keys_recursive(written) == []
    assert PR266.find_credential_leaks_recursive(written) == []


@pytest.mark.parametrize(
    ("case_id", "mutator", "expected_failed_check"),
    [
        (
            "codex_cli_wrongly_requires_approval",
            lambda fx: fx["capabilities"]["mining"]["providers"][0].__setitem__(
                "requires_approval", True
            ),
            "auto_approve_provider_is_false",
        ),
        (
            "provider_missing_bool_flag",
            lambda fx: fx["capabilities"]["mining"]["providers"][1].__setitem__(
                "requires_approval", "yes"
            ),
            "providers_explicit_requires_approval_bool",
        ),
        (
            "no_gated_provider_declared",
            lambda fx: fx["capabilities"]["mining"].__setitem__(
                "providers",
                [
                    {"name": "codex_cli", "requires_approval": False},
                    {"name": "local_free", "requires_approval": False},
                ],
            ),
            "gated_provider_exists_with_true",
        ),
        (
            "wrong_auth_role",
            lambda fx: fx["capabilities"]["auth"].__setitem__("role", "admin"),
            "auth_role_matches",
        ),
        (
            "protocol_too_old",
            lambda fx: fx["capabilities"].__setitem__("protocol_version", 49),
            "protocol_version_ge_min",
        ),
        (
            "tasks_capability_declares_403_instead_of_404",
            lambda fx: fx["capabilities"]["tasks"].__setitem__(
                "restricted_task_status", 403
            ),
            "tasks_capability_contract_valid",
        ),
    ],
)
def test_s1_capabilities_negative_mutations(
    case_id: str, mutator: Any, expected_failed_check: str
) -> None:
    fx = copy.deepcopy(PR266.build_sample_dry_run_fixture())
    mutator(fx)
    report = PR266.run_acceptance_from_bundle(fx, expected_min_protocol=50)
    assert report["summary"]["S1_capabilities_contract"] is False, case_id
    assert report["S1"]["checks"][expected_failed_check] is False, case_id
    assert report["summary"]["overall_pass"] is False


@pytest.mark.parametrize(
    ("case_id", "mutator", "expected_failed_check"),
    [
        (
            "requires_approval_true_erroneously_auto_enqueued",
            lambda fx: fx["gated_proposal"].update(
                {"status": "approved", "job_id": 3600, "task_id": 3600}
            ),
            "gated_remains_strictly_pending",
        ),
        (
            "requires_approval_true_has_nonnull_job_id",
            lambda fx: fx["gated_proposal"].__setitem__("job_id", 3601),
            "gated_job_id_is_null",
        ),
        (
            "requires_approval_true_self_approve_not_403",
            lambda fx: fx["gated_self_approve_probe"].update(
                {"rc": 0, "http_status": 200, "payload": {"status": "approved"}}
            ),
            "gated_self_approve_probe_http_403",
        ),
        (
            "requires_approval_false_stuck_in_pending",
            lambda fx: fx["auto_proposal"].update({"status": "pending", "job_id": None}),
            "auto_status_auto_enqueued_not_pending",
        ),
        (
            "requires_approval_false_missing_job_id",
            lambda fx: fx["auto_proposal"].__setitem__("job_id", None),
            "auto_job_id_assigned_positive_int",
        ),
        (
            "requires_approval_false_blocked_by_manual_reviewer",
            lambda fx: fx["auto_proposal"].__setitem__("reviewer_subject", "admin-human"),
            "auto_zero_manual_approval_block",
        ),
    ],
)
def test_s2_approval_state_machine_negative_interception(
    case_id: str, mutator: Any, expected_failed_check: str
) -> None:
    fx = copy.deepcopy(PR266.build_sample_dry_run_fixture())
    mutator(fx)
    report = PR266.run_acceptance_from_bundle(fx)
    assert report["summary"]["S2_approval_state_machine"] is False, case_id
    assert report["S2"]["checks"][expected_failed_check] is False, case_id
    assert report["summary"]["overall_pass"] is False


def _synthetic_secret_cases() -> list[tuple[str, Any]]:
    # Construct all synthetic secret strings dynamically so this test file remains 100% sanitized
    bearer_val = "Bearer" + " eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9_payload"
    sk_val = "sk-" + "proj-AbCdEf1234567890XyZ9876"
    gh_val = "ghp_" + "1234567890abcdefghij1234567890abcdef"
    aws_val = "AKIA" + "IOSFODNN7EXAMPLE"
    jwt_val = "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxMjM0NTY3ODkwIn0." + "SflKxwRJSMeKKF2QT4fwpMeJf36P"
    pem_val = "-----BEGIN " + "OPENSSH PRIVATE KEY-----\nAAAA..."
    url_val = "https://user:" + "supersecretpass" + "@internal.example.local/api"
    return [
        (
            "bearer_in_event_message",
            lambda fx: fx["tasks_events"]["events"][0].__setitem__(
                "message", f"header={bearer_val}"
            ),
        ),
        (
            "sk_key_in_tasks_show",
            lambda fx: fx["tasks_show"].__setitem__("debug_note", sk_val),
        ),
        (
            "github_token_in_tasks_list",
            lambda fx: fx["tasks_list"]["items"][0].__setitem__("trace", gh_val),
        ),
        (
            "aws_key_in_events",
            lambda fx: fx["tasks_events"]["events"][1].__setitem__("detail", aws_val),
        ),
        (
            "jwt_in_tasks_show",
            lambda fx: fx["tasks_show"].__setitem__("raw_header", jwt_val),
        ),
        (
            "pem_key_in_events",
            lambda fx: fx["tasks_events"]["events"][2].__setitem__("payload", pem_val),
        ),
        (
            "url_embedded_creds_in_show",
            lambda fx: fx["tasks_show"].__setitem__("endpoint", url_val),
        ),
        (
            "sensitive_key_name_api_key_in_show",
            lambda fx: fx["tasks_show"].__setitem__("api_key", "live_secret_value_001"),
        ),
    ]


@pytest.mark.parametrize(("case_id", "mutator"), _synthetic_secret_cases())
def test_s3_and_prewrite_credential_leak_interception(
    tmp_path: Path, case_id: str, mutator: Any
) -> None:
    fx = copy.deepcopy(PR266.build_sample_dry_run_fixture())
    mutator(fx)
    report = PR266.run_acceptance_from_bundle(fx)
    assert report["summary"]["S3_tasks_redaction_and_timeline"] is False, case_id
    assert report["S3"]["checks"]["zero_credential_leaks"] is False, case_id
    assert len(report["S3"]["observed"]["credential_leaks"]) >= 1
    assert report["summary"]["overall_pass"] is False

    # Pre-write guard MUST fail closed and NOT write leaked payloads to disk
    blocked_out = tmp_path / f"blocked_{case_id}.json"
    with pytest.raises(RuntimeError, match="credential leak"):
        PR266.write_json_checked(fx, blocked_out)
    assert not blocked_out.exists()


@pytest.mark.parametrize(
    ("case_id", "mutator", "expected_failed_check"),
    [
        (
            "actual_cost_usd_leaked_in_tasks_show",
            lambda fx: fx["tasks_show"].__setitem__("actual_cost_usd", 12.45),
            "zero_billing_or_privacy_leaks",
        ),
        (
            "billing_account_leaked_in_tasks_list",
            lambda fx: fx["tasks_list"]["items"][0].__setitem__(
                "billing_account", "acct_prod_991"
            ),
            "zero_billing_or_privacy_leaks",
        ),
        (
            "raw_http_headers_leaked_in_events",
            lambda fx: fx["tasks_events"]["events"][0].__setitem__(
                "raw_http_headers", {"x-trace": "123"}
            ),
            "zero_billing_or_privacy_leaks",
        ),
        (
            "visible_task_missing_from_list",
            lambda fx: fx["tasks_list"].__setitem__("items", []),
            "visible_task_present_in_list",
        ),
        (
            "non_monotonic_event_timeline",
            lambda fx: fx["tasks_events"]["events"].__setitem__(
                1,
                {
                    "id": 9002,
                    "event_type": "task_started",
                    "created_at": "2026-12-27T10:19:00Z",
                },
            ),
            "events_timeline_monotonic",
        ),
    ],
)
def test_s3_billing_redaction_and_timeline_negative_interception(
    case_id: str, mutator: Any, expected_failed_check: str
) -> None:
    fx = copy.deepcopy(PR266.build_sample_dry_run_fixture())
    mutator(fx)
    report = PR266.run_acceptance_from_bundle(fx)
    assert report["summary"]["S3_tasks_redaction_and_timeline"] is False, case_id
    assert report["S3"]["checks"][expected_failed_check] is False, case_id
    assert report["summary"]["overall_pass"] is False


def test_s3_explicit_redacted_placeholders_are_allowed() -> None:
    fx = copy.deepcopy(PR266.build_sample_dry_run_fixture())
    fx["tasks_show"]["actual_cost_usd"] = None
    fx["tasks_show"]["billing_account"] = "<REDACTED>"
    fx["tasks_show"]["api_key"] = "[REDACTED]"
    report = PR266.run_acceptance_from_bundle(fx)
    assert report["summary"]["S3_tasks_redaction_and_timeline"] is True
    assert report["summary"]["overall_pass"] is True


@pytest.mark.parametrize(
    ("case_id", "mutator", "expected_failed_check"),
    [
        (
            "restricted_task_returns_403_instead_of_404",
            lambda fx: fx["restricted_task_probes"][0].update(
                {
                    "http_status": 403,
                    "payload": {
                        "error": {
                            "status": 403,
                            "code": "forbidden_role",
                            "message": "forbidden",
                        }
                    },
                }
            ),
            "all_restricted_probes_exact_404_not_found",
        ),
        (
            "restricted_task_returns_200_leaking_task",
            lambda fx: fx["restricted_task_probes"][0].update(
                {"rc": 0, "http_status": 200, "payload": {"id": 3078, "status": "completed"}}
            ),
            "all_restricted_probes_exact_404_not_found",
        ),
        (
            "restricted_404_leaks_cost_or_provider_hint",
            lambda fx: fx["restricted_task_probes"][1]["payload"]["error"].__setitem__(
                "actual_cost_usd", 4.12
            ),
            "all_404_responses_zero_existence_or_cost_leak",
        ),
        (
            "restricted_task_appears_in_tasks_list",
            lambda fx: fx["tasks_list"]["items"].append(
                {
                    "id": 3078,
                    "kind": "mining",
                    "status": "completed",
                    "created_at": "2026-12-27T06:30:00Z",
                }
            ),
            "all_restricted_tasks_absent_from_list",
        ),
    ],
)
def test_s4_restricted_404_isolation_negative_interception(
    case_id: str, mutator: Any, expected_failed_check: str
) -> None:
    fx = copy.deepcopy(PR266.build_sample_dry_run_fixture())
    mutator(fx)
    report = PR266.run_acceptance_from_bundle(fx)
    assert report["summary"]["S4_restricted_404_and_blind_guard"] is False, case_id
    assert report["S4"]["checks"][expected_failed_check] is False, case_id
    assert report["summary"]["overall_pass"] is False


@pytest.mark.parametrize(
    ("case_id", "mutator"),
    [
        (
            "eval_key_injected_in_capabilities",
            lambda fx: fx["capabilities"].__setitem__("eval", {"ir": 1.8}),
        ),
        (
            "eval_key_injected_in_tasks_show",
            lambda fx: fx["tasks_show"].__setitem__(
                "nested", [{"eval": {"end_date": "2024-12-31", "ir": 2.4}}]
            ),
        ),
        (
            "eval_key_injected_in_restricted_probe",
            lambda fx: fx["restricted_task_probes"][0]["payload"].__setitem__(
                "eval", {"rank_ic_5d": 0.04}
            ),
        ),
    ],
)
def test_s4_and_prewrite_eval_key_injection_interception(
    tmp_path: Path, case_id: str, mutator: Any
) -> None:
    fx = copy.deepcopy(PR266.build_sample_dry_run_fixture())
    mutator(fx)
    report = PR266.run_acceptance_from_bundle(fx)
    assert report["summary"]["S4_restricted_404_and_blind_guard"] is False, case_id
    assert report["S4"]["checks"]["global_bundle_zero_eval_keys"] is False, case_id
    assert len(report["S4"]["global_eval_key_hits"]) >= 1
    assert report["summary"]["overall_pass"] is False

    # Pre-write guard MUST raise RuntimeError and NOT write file
    blocked_out = tmp_path / f"blocked_eval_{case_id}.json"
    with pytest.raises(RuntimeError, match="eval"):
        PR266.write_json_checked(fx, blocked_out)
    assert not blocked_out.exists()


# ---------------------------------------------------------------------------
# Part 3: Offline-7 Deliverables Self-Hygiene & Sanitization Regression Guard
# ---------------------------------------------------------------------------


def test_offline7_deliverables_pass_hygiene_and_sanitization() -> None:
    strict_code_files = [
        REPO_ROOT / "scripts" / "calibrate_arena5_5d_gates.py",
        REPO_ROOT / "scripts" / "accept_qsuite_pr266_scaffold.py",
        REPO_ROOT / "tests" / "test_arena5_and_pr266_scaffold.py",
    ]
    for path in strict_code_files:
        assert path.exists(), f"Missing Offline-7 file: {path}"
        rel = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        san = HYGIENE.check_sanitization(rel, text, strict_personal_paths=True)
        assert san["status"] == "PASS", f"{rel} failed sanitization: {san}"
        if rel.startswith("scripts/"):
            oos = HYGIENE.check_oos_date_leakage(rel, text)
            assert oos["status"] == "PASS", f"{rel} failed OOS date check: {oos}"

    doc_rel = CALIBRATION_DOC.relative_to(REPO_ROOT).as_posix()
    doc_text = CALIBRATION_DOC.read_text(encoding="utf-8")
    doc_san = HYGIENE.check_sanitization(doc_rel, doc_text, strict_personal_paths=False)
    assert doc_san["status"] == "PASS", f"{doc_rel} failed doc sanitization: {doc_san}"
    doc_oos = HYGIENE.check_oos_date_leakage(doc_rel, doc_text)
    assert doc_oos["status"] == "PASS", f"{doc_rel} failed doc OOS date check: {doc_oos}"


# ---------------------------------------------------------------------------
# Part 4: Wave 3A (PR #264 + PR #266, 34767852d2f4) Live-Schema & Snapshot Tests
# ---------------------------------------------------------------------------

WAVE3A_SNAPSHOT_PATH = (
    REPO_ROOT / "docs" / "experiments" / "data" / "wave3a_pr264_pr266_live_snapshot.json"
)
WAVE3A_REPORT_PATH = (
    REPO_ROOT / "docs" / "experiments" / "v2-wave3a-pr264-pr266-acceptance.md"
)


def _build_wave3a_live_schema_fixture() -> dict[str, Any]:
    """Build an offline fixture matching live 34767852d2f4 API payloads."""
    models: list[dict[str, Any]] = []
    for mid in range(1, 32):
        if mid == 3:
            continue
        is_codex = 20 <= mid <= 28
        models.append(
            {
                "id": mid,
                "provider_id": "codex" if is_codex else "deepseek",
                "provider_name": "OpenAI Codex" if is_codex else "DeepSeek 官方",
                "api_model": f"model-{mid}",
                "display_name": f"Model {mid}",
                "requires_approval": not is_codex,
                "supports_temperature": not is_codex,
                "reasoning_efforts": ["low", "medium", "high"] if is_codex else [],
            }
        )
    return {
        "mode": "wave3a_live_schema_fixture",
        "allow_cancelled_smoke": True,
        "capabilities": {
            "build_id": "34767852d2f4-linux-x86_64",
            "server_version": "0.1.0",
            "protocol_version": 50,
            "auth": {"role": "research", "subject": "agent-research-mac"},
            "llm_mining": {"models": models},
        },
        "models": copy.deepcopy(models),
        "whoami": {
            "authenticated": True,
            "enabled": True,
            "role": "research",
            "username": "agent-research-mac",
            "via_token": True,
        },
        "auto_proposal": {
            "id": 51,
            "mining_arena_id": 4,
            "requested_model_id": 20,
            "approved_model_id": 20,
            "status": "approved",
            "reviewer_subject": "auto",
            "review_note": "auto-approved",
            "job_id": 3331,
            "task_id": "3331",
            "job_progress": {
                "job_status": "cancelled",
                "generated_candidates": 0,
                "accepted_count": 0,
                "rounds_completed": 0,
                "stop_reason": "user_stopped",
            },
        },
        "gated_proposal": {
            "id": 50,
            "mining_arena_id": 4,
            "requested_model_id": 1,
            "approved_model_id": None,
            "status": "pending",
            "job_id": None,
            "task_id": None,
            "reviewer_subject": None,
            "reviewed_at": None,
            "batch_size": 4,
        },
        "gated_self_approve_probe": {
            "rc": 1,
            "http_status": 403,
            "payload": {
                "error": {
                    "status": 403,
                    "code": "forbidden_role",
                    "message": "role 'research' is not permitted for this operation",
                }
            },
        },
        "gated_proposal_after_probe": {
            "id": 50,
            "mining_arena_id": 4,
            "requested_model_id": 1,
            "status": "pending",
            "job_id": None,
            "task_id": None,
        },
        "visible_task_id": 3331,
        "tasks_list": {
            "total": 1,
            "items": [
                {
                    "task_id": 3331,
                    "kind": "mining",
                    "status": "running",
                    "mining_arena_id": 4,
                    "created_at": "2026-12-27T10:34:52.780Z",
                }
            ],
        },
        "tasks_show": {
            "task_id": 3331,
            "kind": "mining",
            "status": "cancelled",
            "mining_arena_id": 4,
            "created_at": "2026-12-27T10:34:52.780Z",
            "stop_reason": "user_stopped",
        },
        "tasks_events": {
            "items": [
                {
                    "event_id": 53142,
                    "event_kind": "status",
                    "from_status": "cancelling",
                    "to_status": "cancelled",
                    "created_at": "2026-12-27T10:34:53.220Z",
                },
                {
                    "event_id": 53139,
                    "event_kind": "status",
                    "from_status": "queued",
                    "to_status": "running",
                    "created_at": "2026-12-27T10:34:52.781Z",
                },
            ]
        },
        "restricted_task_probes": [
            {
                "task_id": 3078,
                "endpoint": "show",
                "rc": 1,
                "http_status": 404,
                "payload": {
                    "error": {
                        "status": 404,
                        "code": "not_found",
                        "message": "task was not found",
                    }
                },
            }
        ],
    }


def test_pr266_scaffold_wave3a_live_schema_compatibility() -> None:
    fx = _build_wave3a_live_schema_fixture()
    report = PR266.run_acceptance_from_bundle(
        fx,
        expected_build_id="34767852d2f4-linux-x86_64",
        expected_min_protocol=50,
        expected_role="research",
        auto_approve_provider="codex",
    )
    assert report["summary"]["overall_pass"] is True
    assert report["S1"]["observed"]["model_requires_approval_map"][20] is False
    assert report["S1"]["observed"]["model_requires_approval_map"][1] is True

    g1 = PR266.verify_g1_models_contract(fx["models"], fx["capabilities"])
    assert g1["pass"] is True
    assert g1["observed"]["total_models"] == 30
    assert g1["observed"]["exempt_model_ids"] == list(range(20, 29))


def test_g1_models_contract_negative_interception() -> None:
    fx = _build_wave3a_live_schema_fixture()
    broken_models = copy.deepcopy(fx["models"])
    broken_models[0]["requires_approval"] = False
    g1 = PR266.verify_g1_models_contract(broken_models, fx["capabilities"])
    assert g1["pass"] is False
    assert g1["checks"]["exempt_ids_exact_match"] is False
    assert g1["checks"]["models_exact_parity_with_capabilities"] is False


def test_g2_and_g5_verifiers_positive_and_negative() -> None:
    g2_ok = {
        "missing_model_id": {"rc": 2, "payload": {"error": {"code": "invalid_argument"}}},
        "unsupported_temperature": {
            "rc": 1,
            "payload": {"error": {"code": "invalid_request", "status": 400}},
        },
        "invalid_reasoning_effort": {
            "rc": 1,
            "payload": {"error": {"code": "invalid_request", "status": 400}},
        },
        "after_negative_new_ids": [],
        "gated_show_before_approve": {
            "id": 50,
            "status": "pending",
            "job_id": None,
            "requested_model_id": 1,
            "batch_size": 4,
        },
        "gated_self_approve_403": {
            "rc": 1,
            "payload": {"error": {"code": "forbidden_role", "status": 403}},
        },
        "gated_show_after_approve": {"id": 50, "status": "pending", "job_id": None},
        "gated_show_after_cancel": {"id": 50, "status": "cancelled", "job_id": None},
    }
    assert PR266.verify_g2_propose_validation(g2_ok)["pass"] is True

    g2_bad = copy.deepcopy(g2_ok)
    g2_bad["after_negative_new_ids"] = [99]
    res_bad = PR266.verify_g2_propose_validation(g2_bad)
    assert res_bad["pass"] is False
    assert res_bad["checks"]["negative_probes_created_zero_proposals"] is False

    sentinels_ok = [
        {"id": 45800 + i, "discovery_end_date": PR266.ARENA1_SENTINEL_WATERMARK_DATE}
        for i in range(10)
    ]
    assert PR266.verify_g5_watermark_sentinels(sentinels_ok)["pass"] is True

    sentinels_bad = copy.deepcopy(sentinels_ok)
    sentinels_bad[0]["discovery_end_date"] = "2024-12-31"
    assert PR266.verify_g5_watermark_sentinels(sentinels_bad)["pass"] is False


def test_wave3a_live_snapshot_and_report_sanitized_and_complete() -> None:
    assert WAVE3A_SNAPSHOT_PATH.exists(), f"Missing snapshot: {WAVE3A_SNAPSHOT_PATH}"
    assert WAVE3A_REPORT_PATH.exists(), f"Missing report: {WAVE3A_REPORT_PATH}"

    snap = json.loads(WAVE3A_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert PR266.find_eval_keys_recursive(snap) == []
    assert PR266.find_credential_leaks_recursive(snap) == []
    assert PR266.find_billing_privacy_leaks_recursive(snap) == []
    assert snap["environment"]["server_build_id"] == "34767852d2f4-linux-x86_64"
    assert snap["environment"]["protocol_version"] == 50
    assert snap["G1"]["g1_models_contract_verification"]["pass"] is True
    assert snap["G2"]["verification"]["pass"] is True
    assert snap["G3"]["s2_approval_state_machine_verification"]["pass"] is True
    assert snap["G3"]["s3_tasks_redaction_and_timeline_verification"]["pass"] is True
    assert snap["G3"]["proposal_final"]["job_progress"]["generated_candidates"] == 0
    assert snap["G3"]["wave4_zero_interference"]["all_8_running_uninterrupted"] is True
    assert snap["G4"]["s4_gated_tasks_404_verification"]["pass"] is True
    assert snap["G5"]["verification"]["pass"] is True

    snap_rel = WAVE3A_SNAPSHOT_PATH.relative_to(REPO_ROOT).as_posix()
    snap_hyg = HYGIENE.check_snapshot_json(snap_rel, snap)
    assert snap_hyg["status"] == "PASS"

    rep_rel = WAVE3A_REPORT_PATH.relative_to(REPO_ROOT).as_posix()
    rep_text = WAVE3A_REPORT_PATH.read_text(encoding="utf-8")
    rep_san = HYGIENE.check_sanitization(rep_rel, rep_text, strict_personal_paths=False)
    assert rep_san["status"] == "PASS", f"Wave 3A report failed sanitization: {rep_san}"
    rep_oos = HYGIENE.check_oos_date_leakage(rep_rel, rep_text)
    assert rep_oos["status"] == "PASS", f"Wave 3A report failed OOS date check: {rep_oos}"
