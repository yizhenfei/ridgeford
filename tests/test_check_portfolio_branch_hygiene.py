"""Offline unit tests for scripts/check_portfolio_branch_hygiene.py (G1-G7)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_portfolio_branch_hygiene as hy


# ---------------------------------------------------------------------------
# Helpers to build synthetic strings without triggering self-hygiene rules
# ---------------------------------------------------------------------------
def _fake_user_path(user: str = "alice", tail: str = "exports/bt_1.json") -> str:
    return "/" + "Users" + f"/{user}/{tail}"


def _fake_home_path(user: str = "bob", tail: str = "cache.csv") -> str:
    return "/" + "home" + f"/{user}/{tail}"


def _fake_oos_date(ym_day: str = "03-15") -> str:
    return "2025-" + ym_day


def _make_study24_payload(
    *,
    study_id: int = 24,
    current_seq: int = 1,
    fee_bps: float = 15.0,
    seg2_unlocked_at: str | None = None,
) -> dict[str, Any]:
    return {
        "study": {
            "id": study_id,
            "name": "ridgeford_abs_v2",
            "fee_bps": fee_bps,
            "current_segment_seq": current_seq,
            "segments": [
                {
                    "seq": 1,
                    "start_date": "2018-01-02",
                    "end_date": "2024-12-31",
                    "unlocked_at": "2026-12-26T13:40:44Z",
                },
                {
                    "seq": 2,
                    "start_date": "2025-01-02",
                    "end_date": None,
                    "unlocked_at": seg2_unlocked_at,
                },
            ],
        }
    }


def _seed_minimal_g5_repo(base_dir: Path) -> None:
    """Create minimal valid G5 code + 3 design manuals inside a temp directory."""
    (base_dir / "scripts").mkdir(parents=True, exist_ok=True)
    (base_dir / "docs" / "design").mkdir(parents=True, exist_ok=True)

    (base_dir / "scripts" / "v2_m2_intake_pipeline.py").write_text(
        """
CANONICAL_CHAMPION_TIERS = [
    {"tier_id": "c", "base_bt": 2255, "hedge_ratio_pct": 60, "split": "80/20"},
    {"tier_id": "b", "base_bt": 2332, "hedge_ratio_pct": 50, "split": "85/15"},
    {"tier_id": "g", "base_bt": 2331, "hedge_ratio_pct": 40, "split": "85/15"},
]
""".lstrip(),
        encoding="utf-8",
    )
    (base_dir / "scripts" / "v2_eod_reconcile.py").write_text(
        """
PRESET_DEFINITIONS = {
    "champions": [{"bt": int(t["base_bt"])} for t in CANONICAL_CHAMPION_TIERS],
}
""".lstrip(),
        encoding="utf-8",
    )

    valid_doc = (
        "# Manual\n"
        "- BT#2255: 10.56% / 7.42% / 1.423\n"
        "- BT#2332: 13.57% / 10.28% / 1.131 / 1.320\n"
        "- BT#2331: 14.48% / 11.80% / 1.091\n"
    )
    for rel in hy.DESIGN_MANUALS:
        p = base_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(valid_doc, encoding="utf-8")


def _seed_minimal_g6_strategies(base_dir: Path) -> None:
    """Seed ridgeford_abs_v2_pre and ridgeford_abs_v2 into temp repo for G6 tests."""
    pre_src = ROOT / "strategies" / "ridgeford_abs_v2_pre"
    pre_dst = base_dir / "strategies" / "ridgeford_abs_v2_pre"
    shutil.copytree(
        pre_src,
        pre_dst,
        ignore=shutil.ignore_patterns("Cargo.lock", "target", "__pycache__"),
    )

    v2_src = ROOT / "strategies" / "ridgeford_abs_v2"
    v2_dst = base_dir / "strategies" / "ridgeford_abs_v2"
    if v2_src.is_dir():
        shutil.copytree(
            v2_src,
            v2_dst,
            ignore=shutil.ignore_patterns("Cargo.lock", "target", "__pycache__"),
        )
    else:
        # Synthesize an isolated temp dry-run copy when running on the prestudy branch
        shutil.copytree(
            pre_src,
            v2_dst,
            ignore=shutil.ignore_patterns("Cargo.lock", "target", "__pycache__"),
        )
        for toml_name in ("strategy.toml", "Cargo.toml"):
            p = v2_dst / toml_name
            txt = p.read_text(encoding="utf-8")
            txt = txt.replace('name = "ridgeford_abs_v2_pre"', 'name = "ridgeford_abs_v2"')
            txt = txt.replace('name = "ridgeford-abs-v2-pre"', 'name = "ridgeford-abs-v2"')
            txt = txt.replace('version = "2.2.0-pre"', 'version = "2.2.0"')
            txt = txt.replace('version = "0.1.0"', 'version = "2.2.0"')
            p.write_text(txt, encoding="utf-8")
        tel_p = v2_dst / "src" / "telemetry.rs"
        tel_p.write_text(
            tel_p.read_text(encoding="utf-8").replace("v2_pre_", "v2_"),
            encoding="utf-8",
        )
        subprocess.run([sys.executable, str(v2_dst / "bundle.py")], check=True)


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True)


# ---------------------------------------------------------------------------
# G1: Base integrity (zero unexpected modifications/deletions)
# ---------------------------------------------------------------------------
def test_g1_passes_pure_additive_and_fails_modified_or_deleted_base() -> None:
    ok = hy.evaluate_g1_base_integrity(
        [
            hy.ChangedFile("A", "scripts/check_portfolio_branch_hygiene.py"),
            hy.ChangedFile("A", "strategies/ridgeford_abs_v2/strategy.rs"),
        ]
    )
    assert ok["status"] == "PASS"
    assert ok["added_file_count"] == 2
    assert ok["modified_or_deleted_count"] == 0

    fail_mod = hy.evaluate_g1_base_integrity(
        [
            hy.ChangedFile("A", "scripts/check_portfolio_branch_hygiene.py"),
            hy.ChangedFile("M", ".qsuite.toml"),
            hy.ChangedFile("D", "README.md"),
            hy.ChangedFile("M", "strategies/ridgeford_abs_hedged/strategy.rs"),
        ]
    )
    assert fail_mod["status"] == "FAIL"
    assert fail_mod["modified_or_deleted_count"] == 3
    assert len(fail_mod["protected_path_violations"]) == 3


# ---------------------------------------------------------------------------
# G2: OOS date leakage & Study 24 blind-state guard
# ---------------------------------------------------------------------------
def test_g2_allows_firewall_guards_and_blocks_real_oos_leakage(tmp_path: Path) -> None:
    safe_script = (
        'OOS_CUTOFF = "2025-01-01"\n'
        '# Hard OOS firewall: max(trade_date) < 2025-01-01\n'
        'if max_dt >= pd.Timestamp("2025-01-01"):\n'
        '    raise AssertionError("OOS firewall violated")\n'
    )
    safe_doc = (
        "- 编制日期：2026-12-27\n"
        "- Study 24 Seg2 (`2025-01-02:`) 保持 LOCKED (unlocked_at = null)\n"
        "- generated_at: 2026-12-27T18:00:00Z\n"
    )
    res_s = hy.scan_text_for_oos_leakage("scripts/v2_guard.py", safe_script)
    res_d = hy.scan_text_for_oos_leakage("docs/design/manual.md", safe_doc)
    assert res_s["status"] == "PASS"
    assert res_d["status"] == "PASS"

    # Real OOS date range leak in script & doc must FAIL
    leaked_script = f'BACKTEST_END = "{_fake_oos_date("06-30")}"\n'
    leaked_doc = f"| OOS 实盘结果 | 2025-01-02 ~ {_fake_oos_date('06-30')} | +8.4% |\n"
    res_ls = hy.scan_text_for_oos_leakage("scripts/v2_leak.py", leaked_script)
    res_ld = hy.scan_text_for_oos_leakage("docs/experiments/v2-leak.md", leaked_doc)
    assert res_ls["status"] == "FAIL"
    assert res_ls["leak_count"] == 1
    assert res_ld["status"] == "FAIL"
    assert res_ld["leak_count"] == 2

    # Study 24 blind-state check: LOCKED passes, UNLOCKED fails
    (tmp_path / "scripts").mkdir(parents=True)
    (tmp_path / "scripts" / "v2_ok.py").write_text(safe_script, encoding="utf-8")

    g2_ok = hy.evaluate_g2_oos_blind_state(
        tmp_path, ["scripts/v2_ok.py"], study24_payload=_make_study24_payload()
    )
    assert g2_ok["status"] == "PASS"
    assert g2_ok["study24_check"]["seg2_locked"] is True

    g2_unlocked = hy.evaluate_g2_oos_blind_state(
        tmp_path,
        ["scripts/v2_ok.py"],
        study24_payload=_make_study24_payload(
            current_seq=2, seg2_unlocked_at="2026-12-27T19:00:00Z"
        ),
    )
    assert g2_unlocked["status"] == "FAIL"
    assert g2_unlocked["study24_check"]["seg2_locked"] is False


# ---------------------------------------------------------------------------
# G3: Namespace & artifact hygiene
# ---------------------------------------------------------------------------
def test_g3_namespace_allowlist_and_forbidden_artifacts() -> None:
    good = hy.evaluate_g3_namespace_and_artifacts(
        [
            "strategies/ridgeford_abs_v2/strategy.rs",
            "scripts/check_portfolio_branch_hygiene.py",
            "scripts/v2_release_gate.py",
            "scripts/accept_qsuite_req3_req5_scaffold.py",
            "scripts/verify_wave2b_pr259_pr253.py",
            "tests/test_check_portfolio_branch_hygiene.py",
            "tests/test_v2_release_gate.py",
            "tests/test_accept_qsuite_req3_req5_scaffold.py",
            "docs/design/ridgeford-v2-production-runbook.md",
            "docs/experiments/v2-p2p-slow2-f68492-results.md",
        ]
    )
    assert good["status"] == "PASS"
    assert hy.classify_path_policy("scripts/v2_release_gate.py") == "STRICT"
    assert hy.classify_path_policy("scripts/accept_qsuite_req3_req5_scaffold.py") == "STRICT"

    bad = hy.evaluate_g3_namespace_and_artifacts(
        [
            "scripts/__pycache__/v2_eod_reconcile.cpython-313.pyc",
            "scratch/temp_dump.json",
            "strategies/ridgeford_abs_v2/target/debug/lib.rlib",
            "strategies/ridgeford_abs_v2/Cargo.lock",
            ".DS_Store",
            "configs/combines/alpha_other_branch.json",
            "factors/unapproved_alpha.py",
        ]
    )
    assert bad["status"] == "FAIL"
    assert len(bad["forbidden_hits"]) == 5
    assert bad["out_of_namespace"] == [
        "configs/combines/alpha_other_branch.json",
        "factors/unapproved_alpha.py",
    ]


# ---------------------------------------------------------------------------
# G4: Personal paths (tiered) & plaintext credentials (always hard FAIL)
# ---------------------------------------------------------------------------
def test_g4_blocks_core_personal_paths_and_credentials_while_warning_legacy() -> None:
    # 1. Production core tool with hardcoded personal path -> HARD FAIL
    core_bad = hy.scan_text_for_paths_and_secrets(
        "scripts/v2_m2_intake_pipeline.py",
        f'DEFAULT_EXPORT_BASE = Path("{_fake_user_path()}")\n',
    )
    assert core_bad["status"] == "FAIL"
    assert core_bad["failures"][0]["kind"] == "hardcoded_personal_path"

    # 2. Strategy source with hardcoded /home path -> HARD FAIL
    strat_bad = hy.scan_text_for_paths_and_secrets(
        "strategies/ridgeford_abs_v2/src/lib.rs",
        f'// debug: "{_fake_home_path()}"\n',
    )
    assert strat_bad["status"] == "FAIL"

    # 3. Historical one-off experiment script with personal path -> PASS + WARNING
    legacy_warn = hy.scan_text_for_paths_and_secrets(
        "scripts/analyze_v2_backlog1.py",
        f'CACHE_DIR = Path("{_fake_user_path()}")\n',
    )
    assert legacy_warn["status"] == "PASS"
    assert len(legacy_warn["warnings"]) == 1
    assert legacy_warn["warnings"][0]["kind"] == "legacy_experiment_script_personal_path"

    # 4. Doc with file:// personal link -> PASS + WARNING
    doc_warn = hy.scan_text_for_paths_and_secrets(
        "docs/experiments/v2-note.md",
        f"[script](file://{_fake_user_path('dev', 'repo/a.py')})\n",
    )
    assert doc_warn["status"] == "PASS"
    assert len(doc_warn["warnings"]) == 1
    assert doc_warn["warnings"][0]["kind"] == "doc_personal_file_link"

    # 5. Plaintext credentials MUST hard-FAIL everywhere (even in docs & legacy scripts!)
    gh_tok = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
    sk_tok = "sk-live-" + "AbCdEfGhIjKlMnOpQrSt"
    bearer = "Bearer " + "eyJhbGciOiJIUzI1NiJ9.payload"
    api_kv = "api_key = " + '"prod_secret_987654321"'
    for rel, payload in [
        ("docs/experiments/v2-note.md", f"token={gh_tok}\n"),
        ("scripts/analyze_v2_backlog1.py", f'KEY = "{sk_tok}"\n'),
        ("scripts/v2_eod_reconcile.py", f'HDR = "{bearer}"\n'),
        ("tests/test_v2_eod_reconcile.py", f"{api_kv}\n"),
    ]:
        res = hy.scan_text_for_paths_and_secrets(rel, payload)
        assert res["status"] == "FAIL", f"Expected credential FAIL for {rel}"
        assert res["failures"][0]["kind"].startswith("credential:")

    # 6. Placeholder secret example should NOT false-fail
    placeholder_ok = hy.scan_text_for_paths_and_secrets(
        "docs/design/manual.md", 'api_key = "<YOUR_API_KEY>"\n'
    )
    assert placeholder_ok["status"] == "PASS"


# ---------------------------------------------------------------------------
# G5: Cross-code & 3-manual champion consistency
# ---------------------------------------------------------------------------
def test_g5_champion_consistency_pass_and_mutation_failures(tmp_path: Path) -> None:
    _seed_minimal_g5_repo(tmp_path)
    ok = hy.evaluate_g5_champion_consistency(tmp_path)
    assert ok["status"] == "PASS"
    assert ok["issues"] == []

    # Mutation 1: Wrong champion ID in v2_m2_intake_pipeline.py
    intake_p = tmp_path / "scripts" / "v2_m2_intake_pipeline.py"
    orig_intake = intake_p.read_text(encoding="utf-8")
    intake_p.write_text(orig_intake.replace("2332", "2282"), encoding="utf-8")
    fail_id = hy.evaluate_g5_champion_consistency(tmp_path)
    assert fail_id["status"] == "FAIL"
    assert any("2282" in msg for msg in fail_id["issues"])
    intake_p.write_text(orig_intake, encoding="utf-8")

    # Mutation 2: Drifted metric in one design manual
    doc_p = tmp_path / hy.DESIGN_MANUALS[1]
    orig_doc = doc_p.read_text(encoding="utf-8")
    doc_p.write_text(orig_doc.replace("13.57%", "13.36%"), encoding="utf-8")
    fail_metric = hy.evaluate_g5_champion_consistency(tmp_path)
    assert fail_metric["status"] == "FAIL"
    assert any("13.57%" in msg for msg in fail_metric["issues"])
    doc_p.write_text(orig_doc, encoding="utf-8")

    # Mutation 3: Stale ghost champion preset statement in manual
    doc_p.write_text(orig_doc + "\nchampions = BT#2255/2282/2287\n", encoding="utf-8")
    fail_stale = hy.evaluate_g5_champion_consistency(tmp_path)
    assert fail_stale["status"] == "FAIL"
    assert any("stale_champions_p1ss" in msg for msg in fail_stale["issues"])


# ---------------------------------------------------------------------------
# G6: Strategy dual-version isolation & bundle.py --check drift detection
# ---------------------------------------------------------------------------
def test_g6_strategy_bundle_check_and_drift_detection(tmp_path: Path) -> None:
    _seed_minimal_g6_strategies(tmp_path)
    ok = hy.evaluate_g6_strategy_bundles(tmp_path)
    assert ok["status"] == "PASS"
    assert {s["strategy"] for s in ok["strategies"]} == {
        "ridgeford_abs_v2",
        "ridgeford_abs_v2_pre",
    }

    # Drift strategy.rs -> must FAIL
    strat_rs = tmp_path / "strategies" / "ridgeford_abs_v2" / "strategy.rs"
    orig_rs = strat_rs.read_text(encoding="utf-8")
    strat_rs.write_text(orig_rs + "// manual drift\n", encoding="utf-8")
    fail_drift = hy.evaluate_g6_strategy_bundles(tmp_path)
    assert fail_drift["status"] == "FAIL"
    assert any("bundle.py --check failed" in msg for msg in fail_drift["issues"])
    strat_rs.write_text(orig_rs, encoding="utf-8")

    # Inject legacy v2_pre_ prefix into ridgeford_abs_v2/src/telemetry.rs -> must FAIL
    tel_rs = tmp_path / "strategies" / "ridgeford_abs_v2" / "src" / "telemetry.rs"
    tel_rs.write_text(
        tel_rs.read_text(encoding="utf-8").replace("v2_buckets:", "v2_pre_buckets:"),
        encoding="utf-8",
    )
    fail_prefix = hy.evaluate_g6_strategy_bundles(tmp_path)
    assert fail_prefix["status"] == "FAIL"
    assert any("v2_pre_" in msg for msg in fail_prefix["issues"])


# ---------------------------------------------------------------------------
# G7 & Full End-to-End Temp Git Repo + CLI (--json / --markdown / live repo)
# ---------------------------------------------------------------------------
def test_end_to_end_temp_git_repo_and_cli_outputs(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@ridgeford.local")
    _git(repo, "config", "user.name", "Test User")

    # Base commit (simulating origin/main)
    (repo / ".qsuite.toml").write_text("study = 22\n", encoding="utf-8")
    (repo / "README.md").write_text("# Ridgeford\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")

    # Portfolio branch with pure additive files passing G1-G7
    _git(repo, "checkout", "-b", "portfolio/test-hygiene")
    _seed_minimal_g5_repo(repo)
    _seed_minimal_g6_strategies(repo)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "add portfolio artifacts")

    out_json = tmp_path / "out.json"
    out_md = tmp_path / "out.md"
    rc = hy.main(
        [
            "--repo",
            str(repo),
            "--base",
            "main",
            "--json",
            "--out-json",
            str(out_json),
            "--out-md",
            str(out_md),
        ]
    )
    assert rc == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["overall_status"] == "PASS"
    assert payload["failed_gates"] == []
    assert payload["gates"]["G7"]["total_files"] > 0
    md = out_md.read_text(encoding="utf-8")
    assert "G1" in md and "G7" in md and "ridgeford_abs_v2" in md

    # Now mutate .qsuite.toml -> G1 must trip and return exit code 1
    (repo / ".qsuite.toml").write_text("study = 24\n", encoding="utf-8")
    rc_fail = hy.main(["--repo", str(repo), "--base", "main", "--markdown"])
    assert rc_fail == 1


def test_live_repository_passes_all_7_hygiene_gates() -> None:
    report = hy.run_hygiene_audit(
        ROOT,
        base_ref="origin/main",
        include_worktree=True,
        study24_payload=_make_study24_payload(),
    )
    # Repo-wide invariants that must hold on main, consolidated sync branches, and feature branches
    assert report["gates"]["G3"]["forbidden_hits"] == []
    assert report["gates"]["G4"]["failure_count"] == 0, json.dumps(
        report["gates"]["G4"], ensure_ascii=False, indent=2
    )
    assert report["gates"]["G5"]["status"] == "PASS"
    assert report["gates"]["G5"]["issues"] == []
    assert report["gates"]["G6"]["status"] == "PASS"
    assert report["gates"]["G6"]["issues"] == []

    # Portfolio-feature-branch-only pre-merge diff assertions (not applicable on consolidated main)
    is_consolidated_or_main = (
        report["gates"]["G7"]["total_files"] == 0
        or (ROOT / "docs" / "archive" / "v2" / "v2-research-progress-and-next-plan.md").exists()
    )
    if not is_consolidated_or_main:
        assert report["overall_status"] == "PASS", json.dumps(
            {k: report["gates"][k] for k in report["failed_gates"]}, ensure_ascii=False, indent=2
        )
        assert report["exit_code"] == 0
        assert report["gates"]["G1"]["modified_or_deleted_count"] == 0
        assert report["gates"]["G2"]["leak_count"] == 0
        assert report["gates"]["G3"]["out_of_namespace"] == []
        has_v2_dryrun = (ROOT / "strategies" / "ridgeford_abs_v2").is_dir()
        assert report["gates"]["G7"]["total_files"] >= (70 if has_v2_dryrun else 60)
