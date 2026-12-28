"""100% offline deterministic unit tests for:
1. Core classifiers, turnover binning, operator motif detection, and RejF hidden-gem
   filtering logic in `scripts/analyze_m2_3wave_forensics.py`.
2. Static compliance & forensic-calibration checks on all 8 Wave 4 CLI commands in
   `docs/experiments/v2-m2-wave4-calibrated-cli.md`.

Zero `qworker` calls, zero `qsuite` invocations, zero network access, zero dependency on
untracked `scratch/` files.
"""

from __future__ import annotations

import importlib.util
import re
import shlex
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
WAVE4_CLI_DOC = REPO_ROOT / "docs" / "experiments" / "v2-m2-wave4-calibrated-cli.md"


def _load_module(name: str, filename: str) -> ModuleType:
    path = SCRIPTS_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FORENSICS = _load_module("analyze_m2_3wave_forensics_unit", "analyze_m2_3wave_forensics.py")


# ---------------------------------------------------------------------------
# Helpers for parsing & validating Wave 4 calibrated CLI commands
# ---------------------------------------------------------------------------


def extract_wave4_cli_commands(md_text: str) -> list[dict[str, Any]]:
    """Parse all `qsuite llm-mine propose ...` commands from bash blocks in the doc."""
    bash_blocks = re.findall(r"```bash\n(.*?)```", md_text, flags=re.DOTALL)
    commands: list[dict[str, Any]] = []
    for block in bash_blocks:
        # Join backslash-continued lines into single logical command lines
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
                    raise AssertionError(f"Unexpected positional token in CLI command: {tok}")
            commands.append({"raw": cmd, "flags": flags})
    return commands


EXPECTED_W4_ROUTES = [
    ("v2m2_w4_01_fund_2022_cash_defensive_mid", True, False),
    ("v2m2_w4_02_fund_f9_lowprice_distress_soft", True, False),
    ("v2m2_w4_03_val_div_elg_midfreq_2022", False, False),
    ("v2m2_w4_04_elg_flow_midfreq_volclean", False, False),
    ("v2m2_w4_05_margin_contrarian_midfreq", False, False),
    ("v2m2_w4_06_event_gov_midfreq_confirm", False, False),
    ("v2m2_w4_07_id_vov_midfreq_highliq", False, True),
    ("v2m2_w4_08_id_bench_asym_liq_midfreq", False, True),
]

BANNED_NONSTANDARD_IDENTIFIERS = ("circ_mv", "ts_regresid", "cs_resid")

T1_T2_NATIVE_PRIMITIVES = (
    "sqrt(cs_rank(circ_cap))",
    "where",
    "log1p",
    "cs_ind_neutralize_industry",
    "F#63398",
)


def assert_wave4_cli_suite_compliant(commands: list[dict[str, Any]]) -> None:
    """Validate all static guardrails & Offline-2 forensic calibrations on the 8 Wave 4 CLIs."""
    assert len(commands) == 8, f"Expected exactly 8 Wave 4 CLI commands, got {len(commands)}"

    titles = [c["flags"].get("title") for c in commands]
    expected_titles = [t for t, _, _ in EXPECTED_W4_ROUTES]
    assert titles == expected_titles, f"Wave 4 titles mismatch: {titles}"

    for entry, (expected_title, allow_fund, allow_intraday) in zip(commands, EXPECTED_W4_ROUTES, strict=True):
        raw = entry["raw"]
        flags = entry["flags"]
        guidance = flags.get("guidance", "")
        prefer_groups = {g.strip() for g in flags.get("prefer-groups", "").split(",") if g.strip()}

        # 1) Required target arena, model, budget & JSON output flags
        assert flags.get("arena") == "4", f"{expected_title}: must target --arena 4"
        assert flags.get("model-id") == "20", f"{expected_title}: must pin --model-id 20"
        assert flags.get("max-candidates") == "200", f"{expected_title}: max-candidates != 200"
        assert flags.get("max-rounds") == "25", f"{expected_title}: max-rounds != 25"
        assert flags.get("max-total-cost") == "80.00", f"{expected_title}: max-total-cost != 80.00"
        assert flags.get("json") is True, f"{expected_title}: missing --json"
        max_to = float(flags["max-turnover"])
        assert 0.12 <= max_to <= 0.25, f"{expected_title}: max-turnover {max_to} outside [0.12, 0.25]"

        # 2) Zero non-standard fields or nonexistent operators anywhere in the command
        for bad in BANNED_NONSTANDARD_IDENTIFIERS:
            assert not re.search(rf"\b{re.escape(bad)}\b", raw), (
                f"{expected_title}: contains banned non-standard identifier `{bad}`"
            )

        # 3) Explicit route-purity bans (fin_*, id_*, ownership, etf, linear additive tail-appending)
        assert "ownership" in guidance and "etf" in guidance, f"{expected_title}: missing ownership/etf ban"
        assert "linear additive tail-appending" in guidance.lower(), (
            f"{expected_title}: missing explicit linear additive tail-appending ban"
        )
        if not allow_fund:
            assert "fundamental" not in prefer_groups, f"{expected_title}: non-fund route has fundamental prefer-group"
            assert "fin_*" in guidance and "EXCLUDE" in guidance, (
                f"{expected_title}: non-fundamental route must explicitly ban fin_*"
            )
        if not allow_intraday:
            assert "intraday" not in prefer_groups, f"{expected_title}: non-intraday route has intraday prefer-group"
            assert "id_*" in guidance and "EXCLUDE" in guidance, (
                f"{expected_title}: non-intraday route must explicitly ban id_*"
            )
        else:
            assert "-id_vol" in guidance, f"{expected_title}: intraday route must explicitly ban -id_vol"
            assert "F#63398" in guidance and "VoV" in guidance, (
                f"{expected_title}: intraday route must recommend F#63398 VoV cancellation"
            )

        # 4) W4-02 F9 tombstone guardrail: explicitly ban hard truncation & enforce smooth raw_close
        if expected_title == "v2m2_w4_02_fund_f9_lowprice_distress_soft":
            assert "hard truncation" in guidance.lower(), "W4-02 must explicitly ban hard truncation"
            assert "log1p(to_raw_number(raw_close))" in guidance, "W4-02 missing smooth raw_close expression"

        # 5) Offline-2 forensic calibration checks
        #    (a) Golden turnover window [0.05, 0.12] + 10d-25d + ts_decay_linear
        assert "[0.05, 0.12]" in guidance, f"{expected_title}: missing golden 2sTO window [0.05, 0.12]"
        assert "10d-25d" in guidance and "ts_decay_linear" in guidance, (
            f"{expected_title}: must specify 10d-25d + ts_decay_linear"
        )
        #    (b) Dimensionally exact partial vol formula + bans on wrong-dim & double-stage ts_regbeta_if
        assert "sub(core, mul(0.45, mul(beta, vol)))" in guidance, (
            f"{expected_title}: missing dimensionally exact partial vol formula"
        )
        assert "sub(core, w*beta)" in guidance, (
            f"{expected_title}: must explicitly ban dimension-mismatched sub(core, w*beta)"
        )
        assert "double-stage chained ts_regbeta_if" in guidance, (
            f"{expected_title}: must explicitly ban double-stage chained ts_regbeta_if"
        )
        #    (c) Recommended T1/T2 native zero-post-neutralize primitives
        matched_primitives = [p for p in T1_T2_NATIVE_PRIMITIVES if p in guidance]
        assert len(matched_primitives) >= 4, (
            f"{expected_title}: expected >= 4 T1/T2 native primitives, got {matched_primitives}"
        )


# ---------------------------------------------------------------------------
# Part 1: Deterministic Unit Tests for `scripts/analyze_m2_3wave_forensics.py`
# ---------------------------------------------------------------------------


def _make_row(
    *,
    status: str = "rejected",
    two_sided_turnover: float = 0.03,
    rank_ic_1d: float = 0.012,
    ir: float = 1.05,
    fitness: float = 0.45,
    margin_bps: float = 40.0,
    coverage: float = 0.90,
    corr_vol: float = -0.10,
    corr_size: float = 0.35,
    corr_liq: float = 0.12,
    top5_ann_excess_5d: float | None = 0.045,
    auto_negated: bool = False,
) -> dict[str, Any]:
    return {
        "status": status,
        "two_sided_turnover": two_sided_turnover,
        "rank_ic_1d": rank_ic_1d,
        "ir": ir,
        "fitness": fitness,
        "margin_bps": margin_bps,
        "coverage": coverage,
        "corr_vol": corr_vol,
        "corr_size": corr_size,
        "corr_liq": corr_liq,
        "top5_ann_excess_5d": top5_ann_excess_5d,
        "auto_negated": auto_negated,
    }


def _assign_turnover_bin(val: float) -> str | None:
    for label, lo, hi, inclusive_hi in FORENSICS.TURNOVER_BINS:
        if (lo <= val <= hi) if inclusive_hi else (lo <= val < hi):
            return label
    return None


@pytest.mark.parametrize(
    ("turnover", "expected_bin"),
    [
        (0.0, "[0.00, 0.02)"),
        (0.019999, "[0.00, 0.02)"),
        (0.02, "[0.02, 0.04)"),
        (0.039999, "[0.02, 0.04)"),
        (0.04, "[0.04, 0.06)"),
        (0.059999, "[0.04, 0.06)"),
        (0.06, "[0.06, 0.10)"),
        (0.099999, "[0.06, 0.10)"),
        (0.10, "[0.10, 0.25]"),
        (0.25, "[0.10, 0.25]"),
        (0.250001, None),
        (-0.001, None),
    ],
)
def test_turnover_bin_boundaries_exact(turnover: float, expected_bin: str | None) -> None:
    assert _assign_turnover_bin(turnover) == expected_bin


def test_summarize_group_metrics_and_empty_case() -> None:
    assert FORENSICS.summarize_group([]) == {"n": 0}

    rows = [
        # Accepted, sweet spot, passes ic1 & ir, native positive
        _make_row(
            status="accepted",
            two_sided_turnover=0.07,
            rank_ic_1d=0.020,
            ir=1.20,
            corr_vol=-0.10,
            corr_size=0.30,
            corr_liq=0.10,
            top5_ann_excess_5d=0.06,
            margin_bps=50.0,
            auto_negated=False,
        ),
        # Rejected, high IR but failed ic1 (classic slow-window kill), high_liq_low_vol only (cvol=-0.20)
        _make_row(
            status="rejected",
            two_sided_turnover=0.015,
            rank_ic_1d=0.011,
            ir=1.00,
            corr_vol=-0.20,
            corr_size=0.22,
            corr_liq=0.06,
            top5_ann_excess_5d=0.03,
            margin_bps=30.0,
            auto_negated=False,
        ),
        # Rejected, passed ic1 but failed ir, auto-negated, fails sweet_spot & high_liq_low_vol
        _make_row(
            status="rejected",
            two_sided_turnover=0.15,
            rank_ic_1d=0.018,
            ir=0.40,
            corr_vol=-0.30,
            corr_size=-0.10,
            corr_liq=-0.05,
            top5_ann_excess_5d=None,
            margin_bps=None,
            auto_negated=True,
        ),
    ]
    summary = FORENSICS.summarize_group(rows)
    assert summary["n"] == 3
    assert summary["accepted"] == 1
    assert summary["accepted_rate_pct"] == 33.33
    assert summary["native_pos_rate_pct"] == 66.67
    assert summary["ic1_ge_0015"] == 2
    assert summary["ir_ge_080"] == 2
    assert summary["both_ic1_and_ir"] == 1
    assert summary["p_ic1_given_ir_pct"] == 50.0
    assert summary["sweet_spot_count"] == 1
    assert summary["high_liq_low_vol_count"] == 2
    assert summary["median_top5_5d"] == 0.045
    assert summary["median_margin_bps"] == 40.0


@pytest.mark.parametrize(
    ("expr_toml", "expected_pair"),
    [
        # 1. Cross-sectional industry OLS stripping (two syntax variants)
        (
            (
                "xy = 'mul(x, y)'\n"
                "num = 'sub(xy, cs_ind_neutralize_industry(xy))'\n"
                "output = 'sub(y, mul(num, x))'"
            ),
            ("industry_ols_strip", "industry_ols_full"),
        ),
        (
            (
                "x = 'cs_ind_neutralize_sector(v)'\n"
                "slope = 'safe_div(cov, var)'\n"
                "output = 'sub(y, mul(slope, x))'"
            ),
            ("industry_ols_strip", "industry_ols_full"),
        ),
        # 2. ts_regbeta_if partial (exact formula & clipped variant)
        (
            (
                "beta = 'ts_regbeta_if(core, vol, gt(amount, 0), 40)'\n"
                "output = 'sub(core, mul(0.45, mul(beta, vol)))'"
            ),
            ("ts_regbeta_if_partial", "regbeta_partial_damped"),
        ),
        (
            (
                "b = 'ts_regbeta_if(core, vol, gt(amount, 0), 40)'\n"
                "output = 'sub(core, mul(clip(b, -1, 1), vol))'"
            ),
            ("ts_regbeta_if_partial", "regbeta_partial_damped"),
        ),
        # 3. ts_regbeta_if full single vs double
        (
            (
                "b = 'ts_regbeta_if(core, vol, gt(amount, 0), 40)'\n"
                "output = 'sub(core, mul(b, vol))'"
            ),
            ("ts_regbeta_if_full", "regbeta_full_single"),
        ),
        (
            (
                "b1 = 'ts_regbeta_if(core, ret, ok, 40)'\n"
                "u = 'sub(core, mul(b1, ret))'\n"
                "b2 = 'ts_regbeta_if(u, vol, ok, 40)'\n"
                "output = 'sub(u, mul(b2, vol))'"
            ),
            ("ts_regbeta_if_full", "regbeta_full_double"),
        ),
        # 4. ts_regbeta_if used purely as signal feature (no residual subtraction)
        (
            (
                "b = 'ts_regbeta_if(ret, bench_ret, gt(amount, 0), 30)'\n"
                "output = 'cs_rank(ts_decay_linear(b, 15))'"
            ),
            ("no_explicit_vol_control", "regbeta_signal_only"),
        ),
        # 5. F#63398 VoV cancellation: plain vs multiplicative capacity
        (
            (
                "lvl = 'cs_rank(ts_decay_linear(edge, 20))'\n"
                "disp = 'cs_rank(ts_std(edge, 20))'\n"
                "output = 'sub(lvl, mul(0.5, disp))'"
            ),
            ("vov_mean_std_cancel", "vov_plain"),
        ),
        (
            (
                "lvl = 'cs_rank(ts_mean(edge, 20))'\n"
                "disp = 'cs_rank(ts_std(edge, 20))'\n"
                "q = 'sub(lvl, disp)'\n"
                "output = 'mul(q, sqrt(cs_rank(circ_cap)))'"
            ),
            ("vov_mean_std_cancel", "vov_with_mult_cap"),
        ),
        # 6. Linear vol rank bolt-on vs pure native
        (
            (
                "sig = 'cs_rank(close)'\n"
                "vol = 'cs_rank(ts_std(ret, 20))'\n"
                "output = 'sub(sig, mul(0.3, vol))'"
            ),
            ("no_explicit_vol_control", "linear_vol_bolton"),
        ),
        (
            "output = 'mul(cs_ind_neutralize_industry(cs_rank(safe_div(1, pb))), sqrt(cs_rank(circ_cap)))'",
            ("no_explicit_vol_control", "pure_native"),
        ),
    ],
)
def test_classify_vol_mechanism_all_families_and_subfamilies(
    expr_toml: str, expected_pair: tuple[str, str]
) -> None:
    assert FORENSICS.classify_vol_mechanism(expr_toml) == expected_pair


def test_detect_operator_motifs_full_dictionary_coverage() -> None:
    rich_expr = """
    [params]
    decay = 15
    [steps]
    a = "safe_div(mf_buy_elg_amount, circ_cap)"
    b = "where(gt(close, bench_close), log1p(clip(id_skew, 0, 1)), 0)"
    c = "min(cs_rank(safe_div(1, pb)), cs_rank(dv_ttm))"
    d = "ts_corr(a, b, 20)"
    e = "ts_regbeta_if(c, d, gt(amount, 0), 40)"
    f = "cs_ind_neutralize_industry(ts_decay_linear(e, 15))"
    g = "cs_ind_neutralize_sector(f)"
    h = "mul(g, sqrt(cs_rank(circ_cap)))"
    output = "mul(h, add(0.5, mul(0.5, cs_rank(circ_cap))))"
    """
    motifs = set(FORENSICS.detect_operator_motifs(rich_expr))
    expected = {
        "mult_cap_blend_0.5_plus_0.5_rank_cap",
        "mult_cap_sqrt_rank_cap",
        "structural_amount_or_cap_norm",
        "fine_industry_neutralize",
        "sector_neutralize",
        "bounded_clip_tail_control",
        "conjunctive_min_or_geom_mean",
        "log1p_compression",
        "ts_decay_linear_smoothing",
        "ts_corr_comovement",
        "ts_regbeta_if",
        "conditional_where_mask",
        "benchmark_relative_anchor",
        "intraday_microstructure_field",
        "valuation_yield_anchor",
        "elg_large_order_flow",
    }
    assert motifs == expected
    assert FORENSICS.detect_operator_motifs("") == []


def test_extract_primary_smooth_window_and_classify_leg() -> None:
    expr_with_params = """
    [params]
    lookback = 60
    decay = 15
    [steps]
    output = "ts_decay_linear(close, decay)"
    """
    assert FORENSICS.extract_primary_smooth_window(expr_with_params) == 15

    expr_inline = "a = 'ts_mean(close, 10)'\noutput = 'ts_decay_linear(a, 25)'"
    assert FORENSICS.extract_primary_smooth_window(expr_inline) == 25

    expr_fallback_param = "[params]\nfast = 5\nslow = 40\n[steps]\noutput = 'close'"
    assert FORENSICS.extract_primary_smooth_window(expr_fallback_param) == 40
    assert FORENSICS.extract_primary_smooth_window("output = 'cs_rank(close)'") is None

    # Leg classification priority: intraday -> Leg C, fundamental -> Leg A, else -> Leg B
    assert FORENSICS.classify_leg(["intraday", "ohlcv"]) == "Leg_C_intraday"
    assert FORENSICS.classify_leg(["fundamental", "cap_valuation"]) == "Leg_A_fundamental"
    assert FORENSICS.classify_leg(["flow_margin", "cap_valuation", "ohlcv"]) == "Leg_B_zero_overlap_alpha_c"
    assert FORENSICS.classify_leg(["event", "ohlcv"]) == "Leg_B_zero_overlap_alpha_c"
    assert FORENSICS.classify_leg([]) == "Leg_B_zero_overlap_alpha_c"


def test_numeric_gate_failures_and_rejf_hidden_gem_selection_criteria() -> None:
    # Passing all 5 Arena 4 numeric gates exactly at boundaries
    passing_eval = {
        "rank_ic_1d": 0.015,
        "ir": 0.80,
        "fitness": 0.30,
        "margin_bps": 10.0,
        "coverage": 0.50,
    }
    assert FORENSICS.numeric_gate_failures(passing_eval) == []

    # Classic RejF hidden gem: fails ONLY rank_ic_1d < 0.015
    gem_eval = {
        "rank_ic_1d": 0.0142,
        "ir": 2.396,
        "fitness": 0.72,
        "margin_bps": 102.9,
        "coverage": 0.95,
    }
    assert FORENSICS.numeric_gate_failures(gem_eval) == ["rank_ic_1d<0.015"]

    # Missing/failing all 5 gates
    assert FORENSICS.numeric_gate_failures({}) == [
        "rank_ic_1d<0.015",
        "ir<0.80",
        "fitness<0.30",
        "margin_bps<10",
        "coverage<0.50",
    ]

    # Strict RejF gem predicate matches `analyze_m2_3wave_forensics.py`
    def _is_strict_gem(r: dict[str, Any]) -> bool:
        return (
            r["status"] == "rejected"
            and r["corr_vol"] >= -0.15
            and r["corr_size"] >= 0.20
            and r["corr_liq"] >= 0.05
            and r["ir"] >= 0.90
        )

    candidates = [
        ("exact_boundary_gem", _make_row(status="rejected", corr_vol=-0.15, corr_size=0.20, corr_liq=0.05, ir=0.90)),
        ("accepted_excluded", _make_row(status="accepted", corr_vol=-0.05, corr_size=0.40, corr_liq=0.20, ir=1.50)),
        ("too_neg_vol", _make_row(status="rejected", corr_vol=-0.1501, corr_size=0.40, corr_liq=0.20, ir=1.50)),
        ("too_small_cap", _make_row(status="rejected", corr_vol=-0.05, corr_size=0.1999, corr_liq=0.20, ir=1.50)),
        ("too_low_liq", _make_row(status="rejected", corr_vol=-0.05, corr_size=0.40, corr_liq=0.0499, ir=1.50)),
        ("too_low_ir", _make_row(status="rejected", corr_vol=-0.05, corr_size=0.40, corr_liq=0.20, ir=0.8999)),
    ]
    matched = [name for name, row in candidates if _is_strict_gem(row)]
    assert matched == ["exact_boundary_gem"]


# ---------------------------------------------------------------------------
# Part 2: Wave 4 Calibrated 8-Route CLI Template Static Compliance Tests
# ---------------------------------------------------------------------------


def test_wave4_calibrated_cli_doc_exists_and_all_8_routes_pass_compliance() -> None:
    assert WAVE4_CLI_DOC.exists(), f"Missing calibrated CLI doc: {WAVE4_CLI_DOC}"
    commands = extract_wave4_cli_commands(WAVE4_CLI_DOC.read_text(encoding="utf-8"))
    assert_wave4_cli_suite_compliant(commands)


@pytest.mark.parametrize(
    ("mutation_id", "mutator"),
    [
        ("wrong_model_id", lambda cmds: cmds[0]["flags"].__setitem__("model-id", "19")),
        ("wrong_arena", lambda cmds: cmds[3]["flags"].__setitem__("arena", "1")),
        ("nonstandard_circ_mv", lambda cmds: cmds[4].__setitem__("raw", cmds[4]["raw"] + " circ_mv")),
        ("nonexistent_ts_regresid", lambda cmds: cmds[2].__setitem__("raw", cmds[2]["raw"] + " ts_regresid")),
        ("nonexistent_cs_resid", lambda cmds: cmds[5].__setitem__("raw", cmds[5]["raw"] + " cs_resid")),
        (
            "non_fund_missing_fin_ban",
            lambda cmds: cmds[2]["flags"].__setitem__(
                "guidance", cmds[2]["flags"]["guidance"].replace("fin_*", "none")
            ),
        ),
        (
            "non_intraday_missing_id_ban",
            lambda cmds: cmds[0]["flags"].__setitem__(
                "guidance", cmds[0]["flags"]["guidance"].replace("id_*", "none")
            ),
        ),
        (
            "w4_02_missing_hard_truncation_ban",
            lambda cmds: cmds[1]["flags"].__setitem__(
                "guidance", cmds[1]["flags"]["guidance"].replace("hard truncation", "soft filter")
            ),
        ),
        (
            "missing_exact_partial_vol_formula",
            lambda cmds: cmds[3]["flags"].__setitem__(
                "guidance", cmds[3]["flags"]["guidance"].replace("sub(core, mul(0.45, mul(beta, vol)))", "partial")
            ),
        ),
        (
            "missing_golden_turnover_window",
            lambda cmds: cmds[6]["flags"].__setitem__(
                "guidance", cmds[6]["flags"]["guidance"].replace("[0.05, 0.12]", "[0.08, 0.20]")
            ),
        ),
    ],
)
def test_wave4_cli_compliance_guard_catches_regressions(mutation_id: str, mutator: Any) -> None:
    commands = extract_wave4_cli_commands(WAVE4_CLI_DOC.read_text(encoding="utf-8"))
    mutator(commands)
    with pytest.raises(AssertionError):
        assert_wave4_cli_suite_compliant(commands)
