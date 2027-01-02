"""100% offline deterministic unit tests for `scripts/check_alpha_branch_hygiene.py`.

Covers positive cases and negative tampering interception for `"eval"` keys,
hardcoded personal paths, plaintext tokens, missing `"manual"` exclusion,
FS#78+ double-deduction, OOS dates, and `.qsuite.toml` modifications, plus
self-hygiene and read-only verification on Alpha branch refs when available.

Zero `qworker` calls, zero `qsuite` invocations, zero network access.
"""

from __future__ import annotations

import importlib.util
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


HYGIENE = _load_module("check_alpha_branch_hygiene_unit", "check_alpha_branch_hygiene.py")


def test_snapshot_zero_eval_key_guard_positive_and_negative() -> None:
    clean = {
        "stage": "wave3",
        "arena1_sentinels": [
            {"id": 45808, "discovery_end_date": "2026-12-04", "arena_ids": [1]}
        ],
        "p1_checks": {"zero_eval_keys": True},
    }
    res_ok = HYGIENE.check_snapshot_json("docs/experiments/data/clean.json", clean)
    assert res_ok["status"] == "PASS"
    assert res_ok["eval_key_count"] == 0

    tampered_nested = {
        "stage": "wave3",
        "arena1_sentinels": [
            {
                "id": 45808,
                "nested": [{"eval": {"ir": 2.5, "end_date": "2026-12-04"}}],
            }
        ],
    }
    res_bad = HYGIENE.check_snapshot_json(
        "docs/experiments/data/tampered.json", tampered_nested
    )
    assert res_bad["status"] == "FAIL"
    assert res_bad["eval_key_count"] == 1
    assert res_bad["eval_key_paths"] == ["$.arena1_sentinels[0].nested[0].eval"]


def _valid_factor_set_payload(*, include_rt_cost: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "accepted_only": False,
        "exclude_sources": ["manual"],
        "exclude_field_groups": ["ownership", "etf"],
        "max_discovery_end_date": "2024-12-31",
        "exact_orthogonal": True,
        "max_factors": 42,
    }
    if include_rt_cost:
        payload["round_trip_cost_bps"] = 35.0
    return payload


def test_factor_set_config_compliance_positive_pre_and_post_wave2a() -> None:
    pre = HYGIENE.check_factor_set_config(
        "configs/factor_sets/v2_m1_quota_v1.json",
        _valid_factor_set_payload(include_rt_cost=True),
    )
    assert pre["status"] == "PASS"
    assert pre["post_wave2a"] is False
    assert pre["issues"] == []

    post = HYGIENE.check_factor_set_config(
        "configs/factor_sets/v2_m2_w2_cross_balanced_v2.json",
        _valid_factor_set_payload(include_rt_cost=False),
    )
    assert post["status"] == "PASS"
    assert post["post_wave2a"] is True
    assert post["issues"] == []


@pytest.mark.parametrize(
    ("case_id", "path", "override"),
    [
        (
            "missing_manual_exclusion",
            "configs/factor_sets/v2_m2_w2_cross_balanced_v2.json",
            {"exclude_sources": []},
        ),
        (
            "missing_ownership_exclusion",
            "configs/factor_sets/v2_m2_w2_cross_balanced_v2.json",
            {"exclude_field_groups": ["etf"]},
        ),
        (
            "missing_etf_exclusion",
            "configs/factor_sets/v2_m2_w2_cross_balanced_v2.json",
            {"exclude_field_groups": ["ownership"]},
        ),
        (
            "wrong_discovery_cutoff",
            "configs/factor_sets/v2_m2_w2_cross_balanced_v2.json",
            {"max_discovery_end_date": "2025-06-30"},
        ),
        (
            "fs78_plus_double_deduction_rt_cost",
            "configs/factor_sets/v2_bl3_cross_20d_v1.json",
            {"round_trip_cost_bps": 35.0},
        ),
        (
            "w2_double_deduction_rt_cost",
            "configs/factor_sets/v2_m2_w2_cross_balanced_v2.json",
            {"round_trip_cost_bps": 15.0},
        ),
    ],
)
def test_factor_set_config_compliance_rejects_violations(
    case_id: str, path: str, override: dict[str, Any]
) -> None:
    payload = _valid_factor_set_payload(include_rt_cost=False)
    payload.update(override)
    res = HYGIENE.check_factor_set_config(path, payload)
    assert res["status"] == "FAIL", f"{case_id} should have failed"
    assert len(res["issues"]) >= 1


def test_qsuite_toml_diff_guard_positive_and_negative() -> None:
    ok = HYGIENE.check_qsuite_toml_diff("yizhenfei/alpha-wave2b-stage1", "")
    assert ok["status"] == "PASS"
    assert ok["diff_bytes"] == 0

    bad = HYGIENE.check_qsuite_toml_diff(
        "yizhenfei/alpha-wave2b-stage1",
        "--- a/.qsuite.toml\n+++ b/.qsuite.toml\n-study = 22\n+study = 24\n",
    )
    assert bad["status"] == "FAIL"
    assert bad["diff_bytes"] > 0


def test_oos_date_leakage_whitelists_and_negative_interception() -> None:
    whitelisted_doc = (
        "- **交付日期**：2026-12-27\n"
        "- Segment 2（`2025-01-02..null`）全程严格 LOCKED（`unlocked_at = null`）\n"
        "- Arena 1 哨兵 `discovery_end_date == 2026-12-04` 零漂移\n"
        "| 3 | `A股_2025_01_2025_06` | `2025-01-01..2025-06-30` | 0 |\n"
        "--segment '2025-01-02:' \\\n"
        '"captured_at_utc": "2026-12-27T06:21:07Z"\n'
    )
    ok = HYGIENE.check_oos_date_leakage("docs/experiments/sample.md", whitelisted_doc)
    assert ok["status"] == "PASS"
    assert ok["leak_count"] == 0

    # Combine config must NEVER contain >= 2025-01-01
    bad_combine = HYGIENE.check_oos_date_leakage(
        "configs/combines/v2_leaked.json",
        '{"label_horizon": 5, "end_date": "2025-06-30"}',
    )
    assert bad_combine["status"] == "FAIL"
    assert bad_combine["leak_count"] == 1

    # Unwhitelisted empirical OOS result in report
    bad_doc = HYGIENE.check_oos_date_leakage(
        "docs/experiments/leaked_report.md",
        "| 2025-01-02..2025-12-31 | Sharpe = 2.10 | CAGR = +18.4% |",
    )
    assert bad_doc["status"] == "FAIL"
    assert bad_doc["leak_count"] == 2

    # Unwhitelisted date in script
    bad_script = HYGIENE.check_oos_date_leakage(
        "scripts/leaked_script.py",
        'BACKTEST_END = "2025-09-30"\n',
    )
    assert bad_script["status"] == "FAIL"
    assert bad_script["leak_count"] == 1


def test_sanitization_personal_paths_tokens_and_ti600_whitelist() -> None:
    clean_script = (
        '"""Usage: uv run --project /Volumes/TI600/environments/quant python foo.py"""\n'
        'API_KEY = "<REDACTED>"\n'
        "x = 42\n"
    )
    res_clean = HYGIENE.check_sanitization(
        "scripts/clean.py", clean_script, strict_personal_paths=True
    )
    assert res_clean["status"] == "PASS"
    assert res_clean["failures"] == []
    assert res_clean["warnings"] == []
    assert res_clean["ti600_whitelist_lines"] == [1]

    mac_personal = "/" + "Users" + "/alice/workspace/secret.csv"
    linux_personal = "/" + "home" + "/bob/data/out.json"
    win_personal = "C:\\" + "Users" + "\\alice\\repo\\cfg.json"

    for bad_path in (mac_personal, linux_personal, win_personal):
        res_strict = HYGIENE.check_sanitization(
            "scripts/bad.py", f'DATA = "{bad_path}"\n', strict_personal_paths=True
        )
        assert res_strict["status"] == "FAIL"
        assert res_strict["failures"][0]["kind"] == "hardcoded_personal_path"

        res_doc = HYGIENE.check_sanitization(
            "docs/experiments/note.md", f"path: {bad_path}\n", strict_personal_paths=False
        )
        assert res_doc["status"] == "WARN"
        assert res_doc["warnings"][0]["kind"] == "doc_personal_path"

    fake_bearer = "Authorization: " + "Bearer" + " eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    fake_sk = "KEY = '" + "sk-" + "proj-AbCdEf1234567890XyZ'"
    fake_gh = "GH = '" + "ghp_" + "1234567890abcdefghij1234567890abcdef'"
    fake_aws = "AWS = '" + "AKIA" + "IOSFODNN7EXAMPLE'"
    fake_assign = 'api_key = "' + "real_secret_value_998877" + '"'
    fake_priv = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"

    for secret_line in (fake_bearer, fake_sk, fake_gh, fake_aws, fake_assign, fake_priv):
        res_code = HYGIENE.check_sanitization(
            "scripts/leak.py", secret_line + "\n", strict_personal_paths=True
        )
        assert res_code["status"] == "FAIL", f"Failed to catch secret: {secret_line}"
        assert res_code["failures"][0]["kind"].startswith("credential:")

        res_doc = HYGIENE.check_sanitization(
            "docs/experiments/leak.md", secret_line + "\n", strict_personal_paths=False
        )
        assert res_doc["status"] == "FAIL", f"Doc mode must still FAIL on secret: {secret_line}"

    other_vol = "/" + "Volumes" + "/ExternalBackup/raw.parquet"
    res_vol = HYGIENE.check_sanitization(
        "scripts/other_vol.py",
        f'P = "{other_vol}"\n',
        strict_personal_paths=True,
    )
    assert res_vol["status"] == "WARN"
    assert res_vol["warnings"][0]["kind"] == "non_ti600_volume_path"


def test_alpha_hygiene_modules_pass_self_sanitization() -> None:
    strict_targets = [
        REPO_ROOT / "scripts" / "check_alpha_branch_hygiene.py",
        REPO_ROOT / "tests" / "test_alpha_branch_hygiene.py",
    ]
    for path in strict_targets:
        rel = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        san = HYGIENE.check_sanitization(rel, text, strict_personal_paths=True)
        assert san["status"] == "PASS", f"{rel} failed sanitization: {san}"
        if rel.startswith("scripts/"):
            oos = HYGIENE.check_oos_date_leakage(rel, text)
            assert oos["status"] == "PASS", f"{rel} failed OOS date check: {oos}"


def test_live_alpha_two_branch_hygiene_audit_passes_all_hard_gates() -> None:
    for ref in (HYGIENE.DEFAULT_BASE_REF, *HYGIENE.DEFAULT_BRANCHES):
        chk = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", ref],
            cwd=REPO_ROOT,
            capture_output=True,
            check=False,
        )
        if chk.returncode != 0:
            pytest.skip(f"Local git ref {ref!r} not present in clean checkout")
    report = HYGIENE.run_hygiene_audit(
        REPO_ROOT,
        HYGIENE.DEFAULT_BASE_REF,
        HYGIENE.DEFAULT_BRANCHES,
    )
    assert report["overall_status"] in ("PASS", "WARN")
    pw = report["merge_surface"]["pairwise"]
    assert pw["divergent_conflict_count"] == 0
    assert pw["shared_changed_count"] > 0

    assert all(c["status"] == "PASS" for c in report["qsuite_toml_checks"])
    assert len(report["snapshot_checks"]) >= 5
    assert all(
        c["status"] == "PASS" and c["eval_key_count"] == 0
        for c in report["snapshot_checks"]
    )
    assert len(report["factor_set_checks"]) >= 18
    assert all(c["status"] == "PASS" for c in report["factor_set_checks"])
    assert all(
        c["status"] == "PASS" and c["leak_count"] == 0
        for c in report["oos_date_checks"]
    )
    assert all(c["status"] == "PASS" for c in report["sanitization_hard_checks"])

    md = HYGIENE.render_markdown_report(report)
    assert "预检门禁总览" in md
    assert "双分支合入路径" in md
    assert "推荐线性合入顺序" in md
