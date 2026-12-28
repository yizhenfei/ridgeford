"""100% offline deterministic unit tests for Offline-6 deliverables:
1. Static compliance & Hypothesis F-4 anti-saturation checks on all 8 Wave 5 CLI
   commands in `docs/experiments/v2-m2-wave5-antisaturation-cli.md`.
2. Unit & regression tests for `scripts/check_alpha_branch_hygiene.py` (positive cases
   + negative tampering interception for `"eval"` keys, hardcoded personal paths,
   plaintext tokens, missing `"manual"` exclusion, FS#78+ double-deduction, OOS dates,
   and `.qsuite.toml` modifications) plus read-only verification on the two Alpha branches.

Zero `qworker` calls, zero `qsuite` invocations, zero network access, zero writes to
any other branch or worktree.
"""

from __future__ import annotations

import importlib.util
import re
import shlex
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
WAVE4_CLI_DOC = REPO_ROOT / "docs" / "experiments" / "v2-m2-wave4-calibrated-cli.md"
WAVE5_CLI_DOC = REPO_ROOT / "docs" / "experiments" / "v2-m2-wave5-antisaturation-cli.md"
HYGIENE_REPORT_DOC = (
    REPO_ROOT / "docs" / "experiments" / "v2-alpha-branch-hygiene-report.md"
)


def _load_module(name: str, filename: str) -> ModuleType:
    path = SCRIPTS_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


HYGIENE = _load_module("check_alpha_branch_hygiene_unit", "check_alpha_branch_hygiene.py")
DISSECT = _load_module("dissect_96_gems_ast_for_w5", "dissect_96_gems_ast.py")
VALID_CN_A_FIELDS: frozenset[str] = frozenset(DISSECT.CN_A_FIELD_TO_GROUP.keys())


# ---------------------------------------------------------------------------
# Helpers for parsing & validating Wave 5 anti-saturation CLI commands
# ---------------------------------------------------------------------------


def extract_propose_cli_commands(md_text: str) -> list[dict[str, Any]]:
    """Parse all `qsuite llm-mine propose ...` commands from bash blocks in a doc."""
    bash_blocks = re.findall(r"```bash\n(.*?)```", md_text, flags=re.DOTALL)
    commands: list[dict[str, Any]] = []
    for block in bash_blocks:
        logical_lines: list[str] = []
        buf = ""
        for raw_line in block.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                if buf:
                    logical_lines.append(buf)
                    buf = ""
                continue
            if stripped.endswith("\\"):
                buf += stripped[:-1].rstrip() + " "
            else:
                buf += stripped
                logical_lines.append(buf)
                buf = ""
        if buf:
            logical_lines.append(buf)

        for cmd in logical_lines:
            if not cmd.startswith("qsuite llm-mine propose"):
                continue
            tokens = shlex.split(cmd)
            flags: dict[str, Any] = {}
            i = 3  # skip: qsuite llm-mine propose
            while i < len(tokens):
                tok = tokens[i]
                if tok == "--json":
                    flags["json"] = True
                    i += 1
                elif tok.startswith("--"):
                    assert i + 1 < len(tokens), f"Missing value for flag {tok}"
                    flags[tok[2:]] = tokens[i + 1]
                    i += 2
                else:
                    raise AssertionError(
                        f"Unexpected positional token in CLI command: {tok}"
                    )
            commands.append({"raw": cmd, "flags": flags})
    return commands


EXPECTED_W5_ROUTES: list[tuple[str, bool, bool, str, bool]] = [
    ("v2m2_w5_01_fund_wc_release_midfreq", True, False, "F#67232", False),
    ("v2m2_w5_02_fund_gm_rd_leverage_midfreq", True, False, "F#67122", False),
    ("v2m2_w5_03_relhigh_pullback_elg_midfreq", False, False, "F#67511", False),
    ("v2m2_w5_04_val_implied_gov_event_midfreq", False, False, "F#67520", True),
    ("v2m2_w5_05_div_pb_net_elg_volclean_midfreq", False, False, "W4-03", False),
    ("v2m2_w5_06_pure_event_unlock_liq_midfreq", False, False, "0%", True),
    ("v2m2_w5_07_id_kurt_diffusion_vov_midfreq", False, True, "F#67127", False),
    ("v2m2_w5_08_id_lag1_cont_var_vov_midfreq", False, True, "F#67638", False),
]

BANNED_NONSTANDARD_IDENTIFIERS = ("circ_mv", "ts_regresid", "cs_resid")
REQUIRED_T1_T2_PRIMITIVES = (
    "add(0.5, mul(0.5, sqrt(cs_rank(circ_cap))))",
    "where",
    "log1p",
    "cs_ind_neutralize_industry",
)
PREFIXED_FIELD_RE = re.compile(r"\b(?:fin|id|evt|mf)_[a-z0-9_]+\b")
MARGIN_FIELD_RE = re.compile(r"\b(?:margin_balance|margin_buy|margin_repay|short_balance|short_volume)\b")


def assert_wave5_cli_suite_compliant(commands: list[dict[str, Any]]) -> None:
    """Validate Wave 5r2 calibrated F-4 & all Wave 4 incremental guardrails across all 8 CLIs."""
    assert len(commands) == 8, f"Expected exactly 8 Wave 5 CLI commands, got {len(commands)}"

    titles = [c["flags"].get("title") for c in commands]
    expected_titles = [t for t, _, _, _, _ in EXPECTED_W5_ROUTES]
    assert titles == expected_titles, f"Wave 5 titles mismatch: {titles}"

    for entry, (
        expected_title,
        allow_fund,
        allow_intraday,
        lineage_anchor,
        is_leg_b_event,
    ) in zip(commands, EXPECTED_W5_ROUTES, strict=True):
        raw = entry["raw"]
        flags = entry["flags"]
        guidance = flags.get("guidance", "")
        topic = flags.get("topic", "")
        prefer_groups = {
            g.strip() for g in flags.get("prefer-groups", "").split(",") if g.strip()
        }

        # 1) Required arena, model, budget & calibrated Wave 5r2 turnover cap [0.14, 0.16]
        assert flags.get("arena") == "4", f"{expected_title}: must pin --arena 4"
        assert flags.get("model-id") == "20", f"{expected_title}: must pin --model-id 20"
        assert flags.get("max-candidates") == "200", f"{expected_title}: max-candidates != 200"
        assert flags.get("max-rounds") == "25", f"{expected_title}: max-rounds != 25"
        assert flags.get("max-total-cost") == "80.00", f"{expected_title}: max-total-cost != 80.00"
        assert flags.get("json") is True, f"{expected_title}: missing --json"
        max_to = float(flags["max-turnover"])
        assert 0.14 <= max_to <= 0.16, (
            f"{expected_title}: max-turnover {max_to} must be calibrated in [0.14, 0.16]"
        )

        # 2) Wave 4 calibrated Hypothesis F-4 & golden turnover window:
        #    - Allow single upstream 40d-120d static reference anchor
        #    - Ban post-signal 21d-60d secondary equal-weight ts_mean stacking
        #    - Enforce single-stage 14d-22d ts_decay_linear terminal smoothing
        #    - Target calibrated 2sTO in [0.035, 0.085] (Leg B event routes [0.03, 0.075])
        #      and avoid >= 0.10 fee cliff
        low_guidance = guidance.lower()
        assert "40d-120d" in guidance and "static reference anchor" in low_guidance, (
            f"{expected_title}: must allow single upstream 40d-120d static reference anchor"
        )
        assert "21d-60d" in guidance and "secondary equal-weight ts_mean" in low_guidance, (
            f"{expected_title}: must ban post-signal 21d-60d secondary equal-weight ts_mean"
        )
        assert "single-stage" in low_guidance and "14d-22d" in guidance, (
            f"{expected_title}: must enforce single-stage 14d-22d terminal smoothing"
        )
        assert "ts_decay_linear" in guidance, f"{expected_title}: missing ts_decay_linear"
        assert "2sTO in [0.035, 0.085]" in guidance, (
            f"{expected_title}: missing calibrated golden window 2sTO in [0.035, 0.085]"
        )
        assert "2sTO >= 0.10" in guidance, (
            f"{expected_title}: must explicitly warn against the 2sTO >= 0.10 fee cliff"
        )
        assert "2sTO in [0.05, 0.12]" not in guidance, (
            f"{expected_title}: stale uncalibrated [0.05, 0.12] window must be removed"
        )
        if is_leg_b_event:
            assert "2sTO in [0.03, 0.075]" in guidance, (
                f"{expected_title}: Leg B event route must lock 2sTO in [0.03, 0.075]"
            )

        # 3) Anti-flip & single-multiplier capacity primitives (Wave 4 calibration #3)
        assert "linear additive tail-appending" in low_guidance, (
            f"{expected_title}: must explicitly ban linear additive tail-appending"
        )
        assert "buy + sell" in low_guidance, (
            f"{expected_title}: must explicitly ban undirected gross flow 'buy + sell'"
        )
        assert "sqrt(circ_cap) * sqrt(amount)" in guidance, (
            f"{expected_title}: must explicitly ban double capacity multipliers"
        )
        for prim in REQUIRED_T1_T2_PRIMITIVES:
            assert prim in guidance, f"{expected_title}: missing required primitive `{prim}`"

        # 4) Dimensionally exact vol-control formula & hard bans
        assert "100% industry ols vol-stripping" in low_guidance, (
            f"{expected_title}: must ban 100% industry OLS vol-stripping"
        )
        assert "double-stage chained ts_regbeta_if" in low_guidance, (
            f"{expected_title}: must ban double-stage chained ts_regbeta_if"
        )
        assert "sub(core, w*beta)" in guidance, (
            f"{expected_title}: must explicitly ban dimension-mismatched sub(core, w*beta)"
        )
        assert "sub(core, mul(0.45, mul(beta, vol)))" in guidance, (
            f"{expected_title}: missing exact partial vol formula"
        )

        # 5) Family purity, zero standalone margin route & zero-overlap bans
        assert "ownership" in guidance and "etf" in guidance, (
            f"{expected_title}: must ban ownership and etf"
        )
        assert not MARGIN_FIELD_RE.search(raw), (
            f"{expected_title}: Wave 5 must contain zero standalone margin fields"
        )
        if not allow_fund:
            assert "fundamental" not in prefer_groups, (
                f"{expected_title}: non-fundamental route must not list fundamental prefer-group"
            )
            assert "fin_*" in guidance and "EXCLUDE" in guidance, (
                f"{expected_title}: non-fundamental route must explicitly exclude fin_*"
            )
        else:
            assert "fundamental" in prefer_groups, (
                f"{expected_title}: Leg A route must include fundamental prefer-group"
            )

        if not allow_intraday:
            assert "intraday" not in prefer_groups, (
                f"{expected_title}: non-intraday route must not list intraday prefer-group"
            )
            assert "id_*" in guidance and "EXCLUDE" in guidance, (
                f"{expected_title}: non-intraday route must explicitly exclude id_*"
            )
        else:
            assert "intraday" in prefer_groups, (
                f"{expected_title}: Leg C route must include intraday prefer-group"
            )
            assert "-id_vol" in guidance, (
                f"{expected_title}: Leg C route must explicitly ban -id_vol"
            )
            assert "F#63398" in guidance and "VoV" in guidance, (
                f"{expected_title}: Leg C route must require F#63398 VoV cancellation"
            )

        # Route-specific Wave 4 incremental calibrations
        if expected_title == "v2m2_w5_02_fund_gm_rd_leverage_midfreq":
            assert "hard truncation" in low_guidance, (
                "W5-02 must ban hard truncation for F9 soft-penalty compatibility"
            )
            assert "log1p(to_raw_number(raw_close))" in guidance, (
                "W5-02 missing smooth raw_close expression"
            )
            assert "clip(..., 0.0, 0.25)" in guidance and "0.25..0.30" in guidance, (
                "W5-02 must cap F9 soft discount at clip(..., 0.0, 0.25) (<= 0.25..0.30)"
            )

        if expected_title == "v2m2_w5_05_div_pb_net_elg_volclean_midfreq":
            assert "dv_ratio" in guidance and "1/pb" in guidance, (
                "W5-05 upgrade must anchor on dv_ratio and 1/pb floor"
            )
            assert "mf_buy_elg_amount - mf_sell_elg_amount" in guidance, (
                "W5-05 upgrade must enforce directional net ELG absorption"
            )
            assert "benchmark" not in prefer_groups, (
                "W5-05 upgraded W4-03 slot must not include benchmark prefer-group"
            )

        if expected_title == "v2m2_w5_07_id_kurt_diffusion_vov_midfreq":
            assert "sub(core, mul(0.35, mul(beta, vol)))" in guidance, (
                "W5-07 must allow lightweight post-VoV partial vol control 0.35*beta*vol"
            )
            assert "corr_vol in [-0.20, +0.05]" in guidance, (
                "W5-07 must target corr_vol in [-0.20, +0.05]"
            )

        if expected_title == "v2m2_w5_08_id_lag1_cont_var_vov_midfreq":
            assert "STRICTLY BAN bench_amount" in guidance, (
                "W5-08 must explicitly ban bench_amount to prevent W4-08 flip mode"
            )

        # Lineage anchor check
        assert lineage_anchor in guidance or lineage_anchor in topic, (
            f"{expected_title}: missing lineage anchor `{lineage_anchor}`"
        )

        # 6) Zero banned nonstandard identifiers & 100% verified whitelisted prefixed fields
        for bad in BANNED_NONSTANDARD_IDENTIFIERS:
            assert not re.search(rf"\b{re.escape(bad)}\b", raw), (
                f"{expected_title}: contains banned nonstandard identifier `{bad}`"
            )
        for field_tok in PREFIXED_FIELD_RE.findall(raw):
            assert field_tok in VALID_CN_A_FIELDS, (
                f"{expected_title}: unverified/non-whitelisted field `{field_tok}`"
            )


# ---------------------------------------------------------------------------
# Part 1: Wave 5 Anti-Saturation 8-Route CLI Tests
# ---------------------------------------------------------------------------


def test_wave5_antisaturation_cli_doc_exists_and_passes_full_compliance() -> None:
    assert WAVE5_CLI_DOC.exists(), f"Missing Wave 5 CLI doc: {WAVE5_CLI_DOC}"
    w5_commands = extract_propose_cli_commands(WAVE5_CLI_DOC.read_text(encoding="utf-8"))
    assert_wave5_cli_suite_compliant(w5_commands)

    # Confirm zero title overlap against Wave 4 calibrated CLI doc
    w4_commands = extract_propose_cli_commands(WAVE4_CLI_DOC.read_text(encoding="utf-8"))
    w4_titles = {c["flags"]["title"] for c in w4_commands}
    w5_titles = {c["flags"]["title"] for c in w5_commands}
    assert w4_titles.isdisjoint(w5_titles), f"Overlap between W4 and W5 titles: {w4_titles & w5_titles}"


@pytest.mark.parametrize(
    ("mutation_id", "mutator"),
    [
        ("wrong_model_id", lambda cmds: cmds[0]["flags"].__setitem__("model-id", "19")),
        ("wrong_arena", lambda cmds: cmds[3]["flags"].__setitem__("arena", "1")),
        ("max_turnover_too_high", lambda cmds: cmds[2]["flags"].__setitem__("max-turnover", "0.20")),
        (
            "missing_static_anchor_allowance",
            lambda cmds: cmds[0]["flags"].__setitem__(
                "guidance",
                cmds[0]["flags"]["guidance"].replace("40d-120d", "10d-15d"),
            ),
        ),
        (
            "missing_21d_60d_secondary_ts_mean_ban",
            lambda cmds: cmds[1]["flags"].__setitem__(
                "guidance",
                cmds[1]["flags"]["guidance"].replace("secondary equal-weight ts_mean", "smoothing"),
            ),
        ),
        (
            "missing_14d_22d_terminal_window",
            lambda cmds: cmds[4]["flags"].__setitem__(
                "guidance",
                cmds[4]["flags"]["guidance"].replace("14d-22d", "60d-90d"),
            ),
        ),
        (
            "missing_calibrated_golden_turnover_window",
            lambda cmds: cmds[5]["flags"].__setitem__(
                "guidance",
                cmds[5]["flags"]["guidance"].replace("2sTO in [0.035, 0.085]", "2sTO in [0.05, 0.12]"),
            ),
        ),
        (
            "missing_event_route_003_0075_window",
            lambda cmds: cmds[3]["flags"].__setitem__(
                "guidance",
                cmds[3]["flags"]["guidance"].replace("2sTO in [0.03, 0.075]", "2sTO in [0.05, 0.12]"),
            ),
        ),
        (
            "missing_gross_buy_plus_sell_ban",
            lambda cmds: cmds[2]["flags"].__setitem__(
                "guidance",
                cmds[2]["flags"]["guidance"].replace("buy + sell", "gross"),
            ),
        ),
        (
            "missing_double_multiplier_ban",
            lambda cmds: cmds[4]["flags"].__setitem__(
                "guidance",
                cmds[4]["flags"]["guidance"].replace("sqrt(circ_cap) * sqrt(amount)", "multipliers"),
            ),
        ),
        (
            "missing_w4_01_single_multiplier",
            lambda cmds: cmds[0]["flags"].__setitem__(
                "guidance",
                cmds[0]["flags"]["guidance"].replace(
                    "add(0.5, mul(0.5, sqrt(cs_rank(circ_cap))))", "sqrt(circ_cap)"
                ),
            ),
        ),
        (
            "missing_w5_02_f9_cap",
            lambda cmds: cmds[1]["flags"].__setitem__(
                "guidance",
                cmds[1]["flags"]["guidance"].replace("clip(..., 0.0, 0.25)", "clip(..., 0.0, 0.85)"),
            ),
        ),
        (
            "missing_w5_07_lightweight_partial_vol",
            lambda cmds: cmds[6]["flags"].__setitem__(
                "guidance",
                cmds[6]["flags"]["guidance"].replace("sub(core, mul(0.35, mul(beta, vol)))", "vov_only"),
            ),
        ),
        (
            "missing_w5_08_bench_amount_ban",
            lambda cmds: cmds[7]["flags"].__setitem__(
                "guidance",
                cmds[7]["flags"]["guidance"].replace("STRICTLY BAN bench_amount", "allow bench"),
            ),
        ),
        (
            "standalone_margin_field_leaked",
            lambda cmds: cmds[4].__setitem__("raw", cmds[4]["raw"] + " margin_balance"),
        ),
        (
            "missing_ts_decay_linear",
            lambda cmds: cmds[6]["flags"].__setitem__(
                "guidance",
                cmds[6]["flags"]["guidance"].replace("ts_decay_linear", "ts_mean"),
            ),
        ),
        (
            "missing_exact_partial_vol_formula",
            lambda cmds: cmds[3]["flags"].__setitem__(
                "guidance",
                cmds[3]["flags"]["guidance"].replace("sub(core, mul(0.45, mul(beta, vol)))", "partial"),
            ),
        ),
        (
            "missing_double_stage_regbeta_ban",
            lambda cmds: cmds[2]["flags"].__setitem__(
                "guidance",
                cmds[2]["flags"]["guidance"].replace("double-stage chained ts_regbeta_if", "chained"),
            ),
        ),
        (
            "missing_linear_tail_ban",
            lambda cmds: cmds[0]["flags"].__setitem__(
                "guidance",
                cmds[0]["flags"]["guidance"].replace("linear additive tail-appending", "tailing"),
            ),
        ),
        (
            "non_fund_missing_fin_ban",
            lambda cmds: cmds[2]["flags"].__setitem__(
                "guidance",
                cmds[2]["flags"]["guidance"].replace("fin_*", "none"),
            ),
        ),
        (
            "non_intraday_missing_id_ban",
            lambda cmds: cmds[0]["flags"].__setitem__(
                "guidance",
                cmds[0]["flags"]["guidance"].replace("id_*", "none"),
            ),
        ),
        (
            "intraday_missing_neg_id_vol_ban",
            lambda cmds: cmds[6]["flags"].__setitem__(
                "guidance",
                cmds[6]["flags"]["guidance"].replace("-id_vol", "neg_vol"),
            ),
        ),
        (
            "intraday_missing_vov",
            lambda cmds: cmds[7]["flags"].__setitem__(
                "guidance",
                cmds[7]["flags"]["guidance"].replace("F#63398", "F#00000"),
            ),
        ),
        (
            "nonstandard_circ_mv",
            lambda cmds: cmds[4].__setitem__("raw", cmds[4]["raw"] + " circ_mv"),
        ),
        (
            "nonexistent_ts_regresid",
            lambda cmds: cmds[2].__setitem__("raw", cmds[2]["raw"] + " ts_regresid"),
        ),
        (
            "nonexistent_cs_resid",
            lambda cmds: cmds[5].__setitem__("raw", cmds[5]["raw"] + " cs_resid"),
        ),
        (
            "unknown_fin_field_hallucination",
            lambda cmds: cmds[0].__setitem__("raw", cmds[0]["raw"] + " fin_fake_metric_ttm"),
        ),
    ],
)
def test_wave5_cli_compliance_guard_catches_regressions(
    mutation_id: str, mutator: Any
) -> None:
    commands = extract_propose_cli_commands(WAVE5_CLI_DOC.read_text(encoding="utf-8"))
    mutator(commands)
    with pytest.raises(AssertionError):
        assert_wave5_cli_suite_compliant(commands)


# ---------------------------------------------------------------------------
# Part 2: Unit Tests for `scripts/check_alpha_branch_hygiene.py`
# ---------------------------------------------------------------------------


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
    # Clean script referencing TI600 shared quant env -> PASS + whitelisted line recorded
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

    # Synthetic personal paths constructed dynamically so this test file stays 100% sanitized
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

    # Synthetic plaintext tokens & credentials (ALWAYS FAIL even in doc mode)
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

    # Non-TI600 volume path -> WARN
    other_vol = "/" + "Volumes" + "/ExternalBackup/raw.parquet"
    res_vol = HYGIENE.check_sanitization(
        "scripts/other_vol.py",
        f'P = "{other_vol}"\n',
        strict_personal_paths=True,
    )
    assert res_vol["status"] == "WARN"
    assert res_vol["warnings"][0]["kind"] == "non_ti600_volume_path"


def test_offline6_deliverables_pass_self_hygiene_and_sanitization() -> None:
    """Guarantee all new Offline-6 scripts, tests, and docs themselves pass hygiene checks."""
    strict_targets = [
        REPO_ROOT / "scripts" / "check_alpha_branch_hygiene.py",
        REPO_ROOT / "tests" / "test_wave5_cli_and_hygiene.py",
    ]
    for path in strict_targets:
        rel = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        san = HYGIENE.check_sanitization(rel, text, strict_personal_paths=True)
        assert san["status"] == "PASS", f"{rel} failed sanitization: {san}"
        if rel.startswith("scripts/"):
            oos = HYGIENE.check_oos_date_leakage(rel, text)
            assert oos["status"] == "PASS", f"{rel} failed OOS date check: {oos}"

    doc_targets = [WAVE5_CLI_DOC, HYGIENE_REPORT_DOC]
    for path in doc_targets:
        assert path.exists(), f"Missing deliverable doc: {path}"
        rel = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        san = HYGIENE.check_sanitization(rel, text, strict_personal_paths=False)
        assert san["status"] == "PASS", f"{rel} failed doc sanitization: {san}"
        oos = HYGIENE.check_oos_date_leakage(rel, text)
        assert oos["status"] == "PASS", f"{rel} failed doc OOS date check: {oos}"


def test_live_alpha_two_branch_hygiene_audit_passes_all_hard_gates() -> None:
    """Run read-only two-branch hygiene audit against real repo refs and assert all hard gates PASS."""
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
