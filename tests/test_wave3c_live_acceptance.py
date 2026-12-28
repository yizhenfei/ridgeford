"""100% offline deterministic pytest suite verifying QSuite Wave 3C live acceptance artifacts.

Validates:
1. `docs/experiments/data/qsuite_wave3c_acceptance_snapshot.json` integrity, recursive
   zero-`"eval"`/`"evals"` keys, zero credentials, zero personal paths, and OOS date guard.
2. Pre-flight and post-flight blind-state lock invariants on Study 24 & Study 26
   (`current_segment_seq == 1`, `Segment 2 unlocked_at is None`).
3. All five Wave 3C gate verdicts & numerical invariants (Gate 1 Arena 6 id=6 + 5d gates +
   10/10 sentinels, Gate 2 sealed zero-rebill + 9 CLI flags + 4/4 neg probes, Gate 3 Arena 5
   8-job 1235/277 closure + RBAC zero-oracle probes, Gate 4 exact 10 cols + 100% stock coverage
   + 0.0 reconciliation + 0/1065 & 3824 upstream PIT finding, Gate 5 3-tier task 6218/6227/6245
   failures=0 + diag/sym/range + bit-exact cross-tier diffs).
4. Backward-compatible PR #271 live Arena 6 validation in `scripts/accept_qsuite_wave3c_scaffold.py`.
5. Branch hygiene sanitization & OOS-leakage checks across report, snapshot, test, and scaffold.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_PATH = REPO_ROOT / "docs" / "experiments" / "data" / "qsuite_wave3c_acceptance_snapshot.json"
REPORT_PATH = REPO_ROOT / "docs" / "experiments" / "qsuite-wave3c-acceptance-report.md"
SCAFFOLD_PATH = REPO_ROOT / "scripts" / "accept_qsuite_wave3c_scaffold.py"
THIS_TEST_PATH = Path(__file__).resolve()


def _load_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


W3C = _load_module("accept_qsuite_wave3c_scaffold_live_test", SCAFFOLD_PATH)
HYGIENE = _load_module(
    "check_alpha_branch_hygiene_live_test",
    REPO_ROOT / "scripts" / "check_alpha_branch_hygiene.py",
)


def _load_snapshot() -> dict:
    assert SNAPSHOT_PATH.exists(), f"Missing snapshot: {SNAPSHOT_PATH}"
    return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))


def test_snapshot_sanitization_and_zero_eval_keys() -> None:
    snap = _load_snapshot()
    assert W3C.find_eval_keys_recursive(snap) == []
    assert W3C.find_credential_leaks_recursive(snap) == []
    assert W3C.find_personal_paths_recursive(snap) == []
    assert snap["environment"]["server_build_id"] == "6f959fbfc248-linux-x86_64"
    assert snap["environment"]["protocol_version"] == 50
    assert snap["environment"]["cli_path"] == "~/.local/bin/qsuite"


def test_study24_and_study26_seg2_locked_pre_and_post() -> None:
    snap = _load_snapshot()
    for phase in ("seg2_lock_pre", "seg2_lock_post"):
        for key, sid in (("study_24", 24), ("study_26", 26)):
            entry = snap[phase][key]
            assert entry["study_id"] == sid
            assert entry["current_segment_seq"] == 1
            assert entry["seg1_end_date"] == "2024-12-31"
            assert entry["seg2_unlocked_at"] is None
            assert entry["locked"] is True


def test_gate1_pr271_arena6_and_scaffold_compat() -> None:
    snap = _load_snapshot()
    assert snap["scorecard"]["gate1_pr271_5d_horizon"]["verdict"] == "PASS"
    g1 = snap["gate1_pr271"]
    assert g1["arena6_id"] == 6
    assert len(g1["negative_probes"]) == 3
    assert all(p["rejected"] is True and p["rc"] != 0 for p in g1["negative_probes"])
    assert g1["arena_count_after_neg_probes"] == 5
    assert len(g1["arena1_sentinels"]) == 10
    assert all(s["pass"] is True for s in g1["arena1_sentinels"])
    for a in g1["arenas_pre_summary"]:
        assert a["ic_horizon"] == 1

    arena6 = g1["arena6_persisted"]
    assert arena6["id"] == 6
    assert arena6["name"] == "cn_a_csi800_sector_size_5d_2018_2024"
    assert arena6["ic_horizon"] == 5
    assert arena6["min_rank_ic"] == 0.009
    assert arena6["min_rank_ic_ann_ir"] == 1.531
    assert arena6["min_margin_bps"] == 15.0
    assert arena6["max_two_sided_turnover"] == 0.1
    assert arena6["min_rank_autocorr_1d"] == 0.8

    # Live PR #271 Arena 6 payload must pass updated backward-compatible scaffold check
    res = W3C.verify_arena_5d_profile(arena6, profile="csi800_5d")
    assert res["status"] == "PASS", res
    assert W3C._has_5d_gate_fields(arena6) is True


def test_gate2_pr274_guardrails_and_sealed_forensics() -> None:
    snap = _load_snapshot()
    sc = snap["scorecard"]["gate2_pr274_llm_guardrails"]
    assert sc["cli_and_guardrail_status"] == "PASS"
    assert sc["llm_generation_forensics_status"] == "PASS"
    assert sc["scoring_persistence_status"] == "SEALED_NO_REBILL_AFTER_TRANSIENT_LOCK"

    g2 = snap["gate2_pr274"]
    assert len(g2["cli_help_flags_present"]) == 9
    assert all(g2["cli_help_flags_present"].values())
    assert len(g2["negative_probes"]) == 4
    assert all(p["rejected"] is True and p["rc"] != 0 for p in g2["negative_probes"])
    assert g2["pre_proposal_count"] == g2["post_neg_proposal_count"] == 67

    prop = g2["sealed_smoke_proposal"]
    assert prop["id"] == 68
    assert prop["job_id"] == 6212
    assert prop["auto_flip_sign"] is False
    assert prop["effective_auto_flip_sign"] is False
    assert prop["effective_min_corr_vol"] == -0.25
    assert prop["effective_min_corr_size"] == 0.0
    assert prop["effective_max_two_sided_turnover"] == 0.048

    forensics = g2["sealed_task_forensics"]
    assert forensics["retries_submitted"] == 0
    assert forensics["llm_returned_nonempty_response"] is True
    assert forensics["llm_input_tokens"] == 11004
    assert forensics["llm_output_tokens"] == 820


def test_gate3_pr275_arena5_closure_and_rbac() -> None:
    snap = _load_snapshot()
    assert snap["scorecard"]["gate3_pr275_lineage_rbac"]["verdict"] == "PASS"
    g3 = snap["gate3_pr275"]
    jobs = g3["arena5_wave1_jobs"]
    assert len(jobs) == 8
    assert all(r["proposal_job_ids_exact_match"] and r["fk_100pct_exact"] for r in jobs)
    assert sum(r["factor_list_total"] for r in jobs) == 1235
    assert sum(r["factor_accepted"] for r in jobs) == 4
    assert sum(r["factor_rejected"] for r in jobs) == 1231
    assert sum(r["rejections_total"] for r in jobs) == 277
    assert g3["arena5_totals"] == {
        "factor_list_total": 1235,
        "factor_accepted": 4,
        "factor_rejected": 1231,
        "rejections_total": 277,
    }
    probes = g3["rbac_and_zero_oracle_probes"]
    for k in (
        "nonexist_a5_prop_999999_factors",
        "nonexist_a5_prop_999999_rejs",
        "nonexist_a5_job_999999_factors",
        "nonexist_a5_job_999999_rejs",
        "cross_arena_a5_prop_1_factors",
        "cross_arena_a5_prop_1_rejs",
        "cross_arena_a5_job_3078_factors",
        "cross_arena_a5_job_3078_rejs",
        "admin_legacy_a2_job_1_factors",
        "admin_legacy_a2_job_1_rejs",
    ):
        assert probes[k]["rc"] == 0 and probes[k]["total"] == 0 and probes[k]["items_len"] == 0
    assert probes["admin_legacy_a2_sample_factors"]["proposal_ids_dist"] == {"None": 20}
    assert probes["admin_legacy_a2_sample_rejs"]["job_ids_dist"] == {"None": 20}
    assert probes["self_model1_tasks_show_3078"]["error"]["status"] == 404
    assert all(v["rc"] == 0 and v["total"] == 0 for v in g3["arena6_empty_and_zero_oracle_probes"].values())


def test_gate4_pr273_schema_reconciliation_and_pit_finding() -> None:
    snap = _load_snapshot()
    assert snap["scorecard"]["gate4_pr273_positions_sector"]["verdict"] == "PASS_WITH_UPSTREAM_PIT_FINDING"
    g4 = snap["gate4_pr273"]
    assert g4["columns"] == [
        "trade_date",
        "security_id",
        "qty",
        "sellable_qty",
        "avg_cost",
        "close_price",
        "market_value",
        "weight",
        "sector_code",
        "sector_name",
    ]
    assert g4["date_range"]["max"] == "2024-12-31"
    assert g4["stock_rows"] == 138642 and g4["stock_unmapped_rows"] == 0
    assert g4["futures_rows"] == 2910 and g4["futures_non_empty_rows"] == 0
    assert g4["unique_sw_l1_sectors"] == 31
    for metric in ("mean_sector_count", "mean_top3_sector_weight", "peak_sector_weight"):
        assert g4["reconciliation"][metric]["abs_diff"] == 0.0
    assert g4["pit_transitions"]["unique_stocks_held"] == 1065
    assert g4["pit_transitions"]["stocks_with_sector_switch"] == 0
    assert g4["bt2536_cross_check"]["stocks_with_sector_switch"] == 0
    assert g4["bt2536_cross_check"]["sw2021_new_rows_before_2021_12_13"] == 3824


def test_gate5_pr279_three_tier_corr_and_cross_tier_consistency() -> None:
    snap = _load_snapshot()
    assert snap["scorecard"]["gate5_pr279_factor_corr"]["verdict"] == "PASS"
    g5 = snap["gate5_pr279"]
    assert g5["residual_running_factor_corr_tasks"] == 0
    tiers = {t["tier"]: t for t in g5["tiers"]}
    assert set(tiers) == {"tier_a_2x2", "tier_b_6x6", "tier_c_15x15"}
    expected_ids = {"tier_a_2x2": 6218, "tier_b_6x6": 6227, "tier_c_15x15": 6245}
    for name, tid in expected_ids.items():
        t = tiers[name]
        assert t["task"]["task_id"] == tid
        assert t["task"]["status"] == "completed"
        assert t["task"]["failures"] == 0
        assert t["task"]["resource_rejections"] == 0
        assert t["task"]["snapshot_bound_count"] == 1
        assert t["date_range"] == ["2018-01-02", "2024-12-31"]
        mc = t["matrix_checks"]
        assert mc["diag_max_err"] < 1e-6
        assert mc["sym_max_err"] < 1e-9
        assert mc["all_finite"] is True
        assert mc["in_range_neg1_pos1"] is True
    ct = g5["cross_tier_consistency"]
    assert ct["diff_2x2_vs_6x6"] < 1e-9
    assert ct["diff_2x2_vs_15x15"] < 1e-9
    assert ct["submatrix_6x6_vs_15x15_max_abs_diff"] < 1e-9


def test_report_and_deliverables_pass_hygiene_and_oos_guards() -> None:
    assert REPORT_PATH.exists(), f"Missing report: {REPORT_PATH}"
    report_text = REPORT_PATH.read_text(encoding="utf-8")
    for token in (
        "6f959fbfc248",
        "Arena 6",
        "Gate 1",
        "Gate 2",
        "Gate 3",
        "Gate 4",
        "Gate 5",
        "SEALED_NO_REBILL_AFTER_TRANSIENT_LOCK",
        "PASS_WITH_UPSTREAM_PIT_FINDING",
        "6218",
        "6227",
        "6245",
        "3,824",
    ):
        assert token in report_text, f"Missing expected token in report: {token}"

    for path in (SNAPSHOT_PATH, REPORT_PATH, SCAFFOLD_PATH, THIS_TEST_PATH):
        rel = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        san = HYGIENE.check_sanitization(rel, text, strict_personal_paths=True)
        assert san["status"] == "PASS", f"{rel} failed sanitization: {san}"
        oos = HYGIENE.check_oos_date_leakage(rel, text)
        assert oos["status"] == "PASS", f"{rel} failed OOS date guard: {oos}"
