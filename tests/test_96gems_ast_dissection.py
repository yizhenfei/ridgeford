"""100% offline deterministic unit tests for `scripts/dissect_96_gems_ast.py` and
`docs/experiments/v2-m2-96gems-ast-playbook.md`.

Covers:
1. Full DSL AST `ts_*` window extractor, bucket boundaries, `[params]` resolution,
   step-DAG stacked smoothing lag, and infix syntax support (with negative tests).
2. Cap-weighting (`linear_cap_tail_append` vs `mult_cap_scale`) & VoV / `ts_regbeta_if`
   structural pattern classification.
3. Three-leg field-group zero-overlap purity guard (positive + all cross-leg &
   unavailable-group negative cases).
4. Strict in-sample `discovery_end_date <= 2024-12-31` guard (positive + OOS / missing /
   malformed / empty negative cases).
5. Playbook document integrity & no-handcrafted-submission compliance checks.

Zero `qworker` calls, zero `qsuite` invocations, zero network access, zero dependency on
untracked `scratch/` files.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
PLAYBOOK_DOC = REPO_ROOT / "docs" / "experiments" / "v2-m2-96gems-ast-playbook.md"


def _load_module(name: str, filename: str) -> ModuleType:
    path = SCRIPTS_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


DISSECT = _load_module("dissect_96_gems_ast_unit", "dissect_96_gems_ast.py")


# ---------------------------------------------------------------------------
# 1. Window Bucket & AST `ts_*` Window Extractor Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("window", "expected"),
    [
        (1, "<=20d"),
        (10, "<=20d"),
        (20, "<=20d"),
        (21, "21-40d"),
        (40, "21-40d"),
        (41, "41-60d"),
        (60, "41-60d"),
        (61, "61-120d"),
        (120, "61-120d"),
        (121, ">120d"),
        (180, ">120d"),
    ],
)
def test_assign_window_bucket_exact_boundaries(window: int, expected: str) -> None:
    assert DISSECT.assign_window_bucket(window) == expected


@pytest.mark.parametrize("bad_window", [0, -1, -20])
def test_assign_window_bucket_rejects_non_positive(bad_window: int) -> None:
    with pytest.raises(ValueError, match="positive integer"):
        DISSECT.assign_window_bucket(bad_window)


def test_extract_ts_window_calls_resolves_params_and_multi_arity_ops() -> None:
    expr_toml = """
[params]
fast = 15
mid = 30
long = 90
corr_w = 50
reg_w = 120
smooth = 45

[steps]
ret = 'ts_ret(close, 1)'
prev = 'ts_delay(close, 1)'
ma = 'ts_mean(ret, fast)'
sd = 'ts_std(ret, mid)'
cm = 'ts_corr(ma, volume, corr_w)'
sma_v = 'ts_sma(cm, long, 2)'
beta = 'ts_regbeta_if(sma_v, sd, gt(amount, 0), reg_w)'
output = 'ts_decay_linear(sub(sma_v, mul(0.45, mul(beta, sd))), smooth)'
"""
    calls = DISSECT.extract_ts_window_calls(expr_toml)
    by_op = {c["op"]: c for c in calls}

    assert by_op["ts_ret"]["window"] == 1
    assert by_op["ts_ret"]["is_daily_helper"] is True
    assert by_op["ts_delay"]["is_daily_helper"] is True

    assert by_op["ts_mean"]["window"] == 15
    assert by_op["ts_mean"]["param_name"] == "fast"
    assert by_op["ts_mean"]["bucket"] == "<=20d"

    assert by_op["ts_std"]["window"] == 30
    assert by_op["ts_std"]["bucket"] == "21-40d"

    assert by_op["ts_corr"]["window"] == 50
    assert by_op["ts_corr"]["bucket"] == "41-60d"

    assert by_op["ts_sma"]["window"] == 90
    assert by_op["ts_sma"]["bucket"] == "61-120d"

    assert by_op["ts_regbeta_if"]["window"] == 120
    assert by_op["ts_regbeta_if"]["bucket"] == "61-120d"

    assert by_op["ts_decay_linear"]["window"] == 45
    assert by_op["ts_decay_linear"]["is_smoothing_op"] is True


def test_dissect_factor_ast_stacked_smoothing_lag_and_infix_syntax() -> None:
    # Mirrors F#67183 3-stage stacking: ts_mean(20) -> ts_min(100) -> ts_mean(35) = 155d lag
    expr_toml = """
[params]
interval = 20
history = 100
smooth = 35

[steps]
logged = 'log1p(id_vol)'
diffuse = 'logged / (1 + log1p(abs(id_kurt)))'
local_level = 'ts_mean(diffuse, interval)'
floor_level = 'ts_min(local_level, history)'
instability = 'ts_std(logged, history)'
quality = 'cs_rank(floor_level) - cs_rank(instability) * 0.9'
relative = 'cs_ind_neutralize_industry(quality)'
persistent = 'ts_mean(relative, smooth)'
output = 'cs_ind_neutralize_sector(cs_rank(persistent) + cs_rank(cap) * 0.25)'
"""
    row: dict[str, Any] = {
        "id": 67183,
        "wave": 2,
        "name": "diffusion_rank_floor",
        "status": "rejected",
        "leg": "Leg_C_intraday",
        "two_sided_turnover": 0.0186,
        "rank_ic_1d": 0.0103,
        "rank_ic_5d": 0.0150,
        "rank_ic_20d": 0.0250,
        "ir": 1.113,
        "fitness": 0.45,
        "corr_vol": -0.1466,
        "corr_size": 0.4765,
        "corr_liq": 0.2065,
        "top5_ann_excess_5d": 0.0701,
        "margin_bps": 59.4,
        "expr_toml": expr_toml,
    }
    info = DISSECT.dissect_factor_ast(row)
    assert info["max_ts_window"] == 100
    assert info["max_ts_window_bucket"] == "61-120d"
    assert info["output_smooth_window"] == 35
    assert info["output_smooth_bucket"] == "21-40d"
    assert info["smoothing_stages"] == 3
    assert info["stacked_smooth_lag"] == 155
    assert info["fields"] == ["cap", "id_kurt", "id_vol"]
    assert info["field_groups_ast"] == ["cap_valuation", "industry", "intraday"]
    assert info["patterns"]["linear_cap_tail_append"] is True
    assert info["patterns"]["mult_cap_scale"] is False
    assert info["patterns"]["vov_mean_std_cancel"] is True
    assert info["patterns"]["dual_ind_then_sector_neutralize"] is True


def test_parse_expr_toml_rejects_non_numeric_param_and_bad_syntax() -> None:
    bad_param_toml = """
[params]
history = "120"

[steps]
output = 'cs_rank(close)'
"""
    with pytest.raises(TypeError, match="Non-numeric param"):
        DISSECT.parse_expr_toml(bad_param_toml)

    bad_syntax_toml = """
[steps]
output = 'cs_rank(close @ open)'
"""
    with pytest.raises(ValueError, match="Unexpected token"):
        DISSECT.parse_expr_toml(bad_syntax_toml)


# ---------------------------------------------------------------------------
# 2. Cap-Weighting & Structural Pattern Classification Tests
# ---------------------------------------------------------------------------


def test_detect_cap_and_vol_pattern_mult_cap_vs_linear_tail() -> None:
    mult_cap_toml = """
[params]
w = 20

[steps]
logged = 'log1p(id_vol)'
diffuse = 'safe_div(logged, add(1, log1p(abs(id_kurt))))'
vov = 'sub(cs_rank(ts_mean(diffuse, w)), mul(0.8, cs_rank(ts_std(logged, w))))'
scaled = 'mul(cs_ind_neutralize_industry(vov), sqrt(cs_rank(circ_cap)))'
output = 'ts_decay_linear(scaled, 15)'
"""
    pat = DISSECT.detect_cap_and_vol_pattern(mult_cap_toml)
    assert pat["mult_cap_scale"] is True
    assert pat["linear_cap_tail_append"] is False
    assert pat["vov_mean_std_cancel"] is True
    assert pat["has_ts_decay_linear"] is True
    assert pat["has_fine_ind_neutralize"] is True
    assert pat["dual_ind_then_sector_neutralize"] is False

    double_regbeta_toml = """
[params]
h = 120
r = 20

[steps]
flow = 'safe_div(mf_main_net_amount, amount)'
ret = 'ts_ret(close, 1)'
shock = 'ts_delta(ts_std(ret, r), r)'
valid = 'gt(amount, 0)'
br = 'ts_regbeta_if(flow, ret, valid, h)'
bv = 'ts_regbeta_if(flow, shock, valid, h)'
clean = 'sub(sub(flow, mul(br, ret)), mul(bv, shock))'
output = 'cs_ind_neutralize_sector(add(cs_rank(ts_mean(clean, 40)), mul(0.3, cs_rank(cap))))'
"""
    pat2 = DISSECT.detect_cap_and_vol_pattern(double_regbeta_toml)
    assert pat2["has_ts_regbeta_if"] is True
    assert pat2["double_ts_regbeta_if"] is True
    assert pat2["linear_cap_tail_append"] is True
    assert pat2["mult_cap_scale"] is False


# ---------------------------------------------------------------------------
# 3. Three-Leg Field-Group Zero-Overlap Purity Guard Tests (Positive + Negative)
# ---------------------------------------------------------------------------


def test_field_group_zero_overlap_passes_for_clean_three_legs() -> None:
    clean_records = [
        {
            "id": 1,
            "leg": "Leg_A_fundamental",
            "expr_toml": "[steps]\noutput = 'mul(cs_rank(safe_div(fin_ocf_ttm, cap)), sqrt(cs_rank(circ_cap)))'\n",
        },
        {
            "id": 2,
            "leg": "Leg_B_zero_overlap_alpha_c",
            "expr_toml": "[steps]\noutput = 'cs_ind_neutralize_industry(cs_rank(safe_div(close, bench_close)))'\n",
        },
        {
            "id": 3,
            "leg": "Leg_C_intraday",
            "expr_toml": "[steps]\noutput = 'mul(cs_rank(log1p(id_vol)), sqrt(cs_rank(circ_cap)))'\n",
        },
    ]
    res = DISSECT.check_field_group_zero_overlap(clean_records)
    assert res["passed"] is True
    assert res["checked"] == 3
    assert res["violations"] == []
    assert res["leg_counts"] == {
        "Leg_A_fundamental": 1,
        "Leg_B_zero_overlap_alpha_c": 1,
        "Leg_C_intraday": 1,
    }


@pytest.mark.parametrize(
    ("leg", "expr_toml", "expected_reason_substr"),
    [
        # Leg B contaminated with fundamental fin_*
        (
            "Leg_B_zero_overlap_alpha_c",
            "[steps]\noutput = 'cs_rank(safe_div(fin_ocf_ttm, cap))'\n",
            "fundamental_overlap_in_leg_b",
        ),
        # Leg B contaminated with intraday id_*
        (
            "Leg_B_zero_overlap_alpha_c",
            "[steps]\noutput = 'cs_rank(id_skew)'\n",
            "intraday_overlap_in_leg_b",
        ),
        # Leg A contaminated with intraday id_*
        (
            "Leg_A_fundamental",
            "[steps]\noutput = 'add(cs_rank(fin_roe), cs_rank(id_vol))'\n",
            "intraday_overlap_in_leg_a",
        ),
        # Leg C contaminated with fundamental fin_*
        (
            "Leg_C_intraday",
            "[steps]\noutput = 'add(cs_rank(id_vol), cs_rank(fin_gross_margin))'\n",
            "fundamental_overlap_in_leg_c",
        ),
        # Leg A missing fundamental
        (
            "Leg_A_fundamental",
            "[steps]\noutput = 'cs_rank(close)'\n",
            "missing_fundamental",
        ),
        # Leg C missing intraday
        (
            "Leg_C_intraday",
            "[steps]\noutput = 'cs_rank(amount)'\n",
            "missing_intraday",
        ),
        # Unavailable ownership field in Leg B
        (
            "Leg_B_zero_overlap_alpha_c",
            "[steps]\noutput = 'where(is_soe, cs_rank(close), 0)'\n",
            "banned_unavailable_groups:['ownership']",
        ),
        # Unavailable etf field in Leg A
        (
            "Leg_A_fundamental",
            "[steps]\noutput = 'add(cs_rank(fin_ocf_ttm), cs_rank(etf_share))'\n",
            "banned_unavailable_groups:['etf']",
        ),
        # Unknown leg label
        (
            "Leg_Z_invalid",
            "[steps]\noutput = 'cs_rank(close)'\n",
            "unknown_leg:Leg_Z_invalid",
        ),
    ],
)
def test_field_group_zero_overlap_catches_all_negative_violations(
    leg: str, expr_toml: str, expected_reason_substr: str
) -> None:
    res = DISSECT.check_field_group_zero_overlap([{"id": 999, "leg": leg, "expr_toml": expr_toml}])
    assert res["passed"] is False
    reasons = [v["reason"] for v in res["violations"]]
    assert any(expected_reason_substr in r for r in reasons), f"Got reasons={reasons}"


# ---------------------------------------------------------------------------
# 4. Strict In-Sample `<= 2024-12-31` Guard Tests (Positive + Negative)
# ---------------------------------------------------------------------------


def test_strict_in_sample_guard_passes_on_valid_in_sample_dates() -> None:
    rows = [
        {"id": 67122, "discovery_end_date": "2024-12-31"},
        {"id": 67127, "discovery_end_date": "2023-12-29"},
    ]
    res = DISSECT.assert_strict_in_sample_guard(rows)
    assert res["passed"] is True
    assert res["cutoff"] == "2024-12-31"
    assert res["checked_rows"] == 2
    assert res["max_discovery_end_date"] == "2024-12-31"


@pytest.mark.parametrize(
    "bad_rows",
    [
        [{"id": 1, "discovery_end_date": "2025-01-02"}],
        [{"id": 2, "discovery_end_date": "2026-12-18"}],
        [{"id": 3, "discovery_end_date": None}],
        [{"id": 4, "discovery_end_date": "2024/12/31"}],
        [{"id": 5}],
        [{"id": 6, "discovery_end_date": "2024-12-31"}, {"id": 7, "discovery_end_date": "2025-06-30"}],
    ],
)
def test_strict_in_sample_guard_rejects_oos_and_malformed_dates(bad_rows: list[dict[str, Any]]) -> None:
    with pytest.raises(ValueError, match="Strict in-sample guard violated"):
        DISSECT.assert_strict_in_sample_guard(bad_rows)


def test_strict_in_sample_guard_rejects_empty_dataset() -> None:
    with pytest.raises(ValueError, match="Empty dataset"):
        DISSECT.assert_strict_in_sample_guard([])


# ---------------------------------------------------------------------------
# 5. Playbook Document Integrity & Compliance Check
# ---------------------------------------------------------------------------


def test_playbook_doc_contains_required_dissections_and_guardrails() -> None:
    assert PLAYBOOK_DOC.exists(), f"Missing playbook doc: {PLAYBOOK_DOC}"
    text = PLAYBOOK_DOC.read_text(encoding="utf-8")

    # All 5 Leg C intraday gem IDs must be dissected
    for fid in ("67127", "67183", "67126", "67638", "67109"):
        assert fid in text, f"Missing Leg C gem F#{fid} in playbook"

    # Key Leg B & Leg A gem IDs must be documented
    for fid in ("67520", "67511", "67485", "67403", "67281", "67549", "67122", "67232", "67091", "67234", "66516"):
        assert fid in text, f"Missing gem F#{fid} in playbook"

    # Required guardrails & Wave 5 anti-saturation sections
    assert "2024-12-31" in text
    assert "严禁手写提交因子" in text
    assert "[0.05, 0.12]" in text
    assert "Wave 5 反饱和蓝图" in text
    assert "营运资本" in text
    assert "峰度衰减连续扩散" in text
    assert "事件" in text
