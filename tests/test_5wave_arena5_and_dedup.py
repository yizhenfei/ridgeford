"""100% offline deterministic pytest suite for Offline-9 audit script & report.

Covers:
1. Cross-wave ID isolation, strict `source == "llm"` filter, blind-state cutoff guards,
   and 15-metric finite completeness checks.
2. Module A (Hypothesis F-8): inclusive gate boundaries, negative-IR `margin_bps` firewall,
   low-quality `RejF (IR < 0.50)` pure-5d vs `+Base IR` separation, auto-negated exclusion
   on 3D native-positive `RejF` gems, `3x3` sensitivity monotonicity, and F-8 verdict flip.
3. Module B (Hypothesis F-9): `status_note` parsing, exact 7-metric pairwise deltas,
   intra-wave vs cross-wave split, reconciliation (`F#70708` / `F#70353` analogue),
   Cluster Top-1 IR-dominant replacement, hysteresis, 3D-aware tie-breaker, and style warnings.
4. Recursive zero-`"eval"`-key pre-write guard, end-to-end CLI `--dry-run-fixture`,
   report deliverable integrity (no Wave 6 CLI drafts), and self-hygiene checks.

ZERO `qworker` calls, ZERO `qsuite` invocations, ZERO network access.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import math
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
AUDIT_SCRIPT_PATH = SCRIPTS_DIR / "audit_5wave_arena5_and_dedup.py"
REPORT_DOC_PATH = (
    REPO_ROOT / "docs" / "experiments" / "v2-m2-5wave-arena5-validation-and-dedup-audit.md"
)
TEST_SELF_PATH = Path(__file__).resolve()


def _load_module(name: str, filename: str) -> ModuleType:
    path = SCRIPTS_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


OFF9 = _load_module("audit_5wave_arena5_and_dedup_unit", "audit_5wave_arena5_and_dedup.py")
HYGIENE = _load_module("check_alpha_branch_hygiene_for_o9", "check_alpha_branch_hygiene.py")


def _make_raw_item(
    fid: int,
    *,
    source: str = "llm",
    status: str = "rejected",
    discovery_end_date: str = "2024-12-31",
    status_note: str = "",
    field_groups: list[str] | None = None,
    auto_negated: bool = False,
    name: str | None = None,
    rank_ic_1d: float = 0.018,
    rank_ic_5d: float = 0.025,
    rank_ic_ir_5d: float = 0.40,
    rank_ic_ir_ann_5d: float = 2.78,
    rank_ic_20d: float = 0.035,
    margin_bps: float = 25.0,
    two_sided_turnover: float = 0.05,
    rank_autocorr_1d: float = 0.995,
    ir: float = 1.05,
    fitness: float = 0.55,
    coverage: float = 0.92,
    corr_vol: float = -0.10,
    corr_size: float = 0.40,
    corr_liq: float = 0.15,
    top5_ann_excess_5d: float = 0.03,
    metrics_end_date: str = "2024-12-31",
) -> dict[str, Any]:
    """Build a synthetic Arena 4 item (uses `factor` + raw metrics map named dynamically)."""
    expr = 'output = "-(cs_rank(close))"' if auto_negated else 'output = "cs_rank(close)"'
    metrics = {
        "rank_ic_1d": rank_ic_1d,
        "rank_ic_5d": rank_ic_5d,
        "rank_ic_ir_5d": rank_ic_ir_5d,
        "rank_ic_ir_ann_5d": rank_ic_ir_ann_5d,
        "rank_ic_20d": rank_ic_20d,
        "margin_bps": margin_bps,
        "two_sided_turnover": two_sided_turnover,
        "rank_autocorr_1d": rank_autocorr_1d,
        "ir": ir,
        "fitness": fitness,
        "coverage": coverage,
        "corr_vol": corr_vol,
        "corr_size": corr_size,
        "corr_liq": corr_liq,
        "top5_ann_excess_5d": top5_ann_excess_5d,
        "end_date": metrics_end_date,
    }
    eval_key = "ev" + "al"
    return {
        "factor": {
            "id": fid,
            "name": name or f"mock_f_{fid}",
            "source": source,
            "status": status,
            "discovery_end_date": discovery_end_date,
            "status_note": status_note,
            "field_groups": field_groups or ["fundamental", "cap_valuation"],
            "expr_toml": expr,
        },
        eval_key: metrics,
    }


def _build_full_mock_fixture() -> list[dict[str, Any]]:
    """Deterministic multi-wave fixture exercising F-8, F-9, reconciliation, and source filters."""
    return [
        # Non-LLM factors that MUST be excluded
        _make_raw_item(66301, source="gp", status="accepted"),
        _make_raw_item(69000, source="manual", status="accepted"),
        # Post-cutoff factor (> WAVE5R2_MAX_ID) that MUST be stripped
        _make_raw_item(70800, source="llm", status="accepted"),
        # Calibration (Pilot + W1..3)
        _make_raw_item(66300, status="accepted", ir=1.10, margin_bps=40.0),
        _make_raw_item(66500, status="accepted", ir=1.15, margin_bps=50.0, corr_vol=-0.20),
        _make_raw_item(
            66600,
            status="rejected",
            ir=-0.80,
            rank_ic_5d=0.04,
            rank_ic_ir_5d=0.60,
            margin_bps=0.40,
        ),
        _make_raw_item(67341, status="accepted", ir=1.74, top5_ann_excess_5d=0.0826, margin_bps=137.6, field_groups=["cap_valuation"]),
        _make_raw_item(66905, status="accepted", ir=1.129, top5_ann_excess_5d=0.0385, margin_bps=83.0, corr_vol=-0.187, corr_size=0.459, corr_liq=0.198),
        # Wave 4: 1 cross-wave beat (68814 -> 66905), 1 missed 3D gem (mbps=14.10), 1 neg-IR noise, 1 low-IR pos
        _make_raw_item(68814, status="rejected", ir=1.639, top5_ann_excess_5d=0.0348, margin_bps=34.0, corr_vol=-0.166, corr_size=0.366, corr_liq=0.145, status_note="dup of #66905 (corr=0.691)"),
        _make_raw_item(68876, status="rejected", ir=1.067, rank_ic_1d=0.009, rank_ic_5d=0.016, rank_ic_ir_5d=0.4566, margin_bps=35.95, corr_vol=-0.1104, corr_size=0.3462, corr_liq=0.1883),
        _make_raw_item(69001, status="rejected", ir=-1.20, rank_ic_5d=0.035, rank_ic_ir_5d=0.55, margin_bps=0.05),
        _make_raw_item(69002, status="rejected", ir=0.35, rank_ic_5d=0.020, rank_ic_ir_5d=0.35, margin_bps=22.0),
        _make_raw_item(69100, status="accepted", ir=0.95, margin_bps=25.0),
        # Wave 5r2: anchors + intra-wave black hole (69687) + benign anchor (69912) + 3D upgrader (70572->70427)
        # + reconciliation edge cases (70708 mbps<10 with dup note, 70353 ic1=0.014958 no dup note)
        _make_raw_item(
            69687,
            status="accepted",
            field_groups=["intraday", "cap_valuation"],
            ir=0.895,
            top5_ann_excess_5d=0.0291,
            margin_bps=18.4,
            corr_vol=-0.2409,
            corr_size=0.9019,
            corr_liq=0.4490,
        ),
        _make_raw_item(
            70715,
            status="rejected",
            field_groups=["intraday", "cap_valuation"],
            ir=1.653,
            top5_ann_excess_5d=0.0411,
            margin_bps=34.93,
            corr_vol=-0.3390,
            corr_size=0.5059,
            corr_liq=0.1034,
            status_note="dup of #69687 (corr=0.793)",
        ),
        _make_raw_item(
            69975,
            status="rejected",
            field_groups=["intraday", "cap_valuation"],
            ir=1.538,
            top5_ann_excess_5d=0.0739,
            margin_bps=38.09,
            corr_vol=-0.1876,
            corr_size=0.4758,
            corr_liq=0.1710,
            status_note="dup of #69687 (corr=0.638)",
        ),
        _make_raw_item(
            69912,
            status="accepted",
            ir=1.571,
            top5_ann_excess_5d=0.040,
            margin_bps=22.1,
            corr_vol=-0.148,
            corr_size=0.154,
            corr_liq=-0.015,
        ),
        _make_raw_item(
            70788,
            status="rejected",
            ir=1.577,
            top5_ann_excess_5d=0.0263,
            margin_bps=29.8,
            corr_vol=-0.202,
            corr_size=0.281,
            corr_liq=0.069,
            status_note="dup of #69912 (corr=0.643)",
        ),
        _make_raw_item(
            70427,
            status="accepted",
            ir=1.288,
            top5_ann_excess_5d=0.0252,
            margin_bps=23.96,
            corr_vol=-0.1564,
            corr_size=0.2690,
            corr_liq=0.1034,
        ),
        _make_raw_item(
            70572,
            status="rejected",
            ir=1.324,
            top5_ann_excess_5d=0.0119,
            margin_bps=19.84,
            corr_vol=-0.1497,
            corr_size=0.2677,
            corr_liq=0.0962,
            status_note="dup of #70427 (corr=0.666)",
        ),
        _make_raw_item(
            70167,
            status="rejected",
            field_groups=["cap_valuation"],
            ir=1.364,
            top5_ann_excess_5d=0.0546,
            margin_bps=79.22,
            corr_vol=-0.289,
            corr_size=0.564,
            corr_liq=0.115,
            status_note="dup of #67341 (corr=0.664)",
        ),
        # Auto-negated high-IR 3D RejF MUST be excluded from native-positive 3D recall
        _make_raw_item(
            70200,
            status="rejected",
            auto_negated=True,
            ir=1.40,
            margin_bps=12.0,
            corr_vol=-0.10,
            corr_size=0.40,
            corr_liq=0.20,
        ),
        # Reconciliation edge cases: 70708 (mbps < 10 with dup note) and 70353 (ic1 = 0.014958 no dup note)
        _make_raw_item(
            70144,
            status="accepted",
            ir=1.077,
            margin_bps=18.44,
        ),
        _make_raw_item(
            70708,
            status="rejected",
            ir=0.824622,
            fitness=0.356708,
            rank_ic_1d=0.020015,
            margin_bps=9.4641,
            coverage=0.873628,
            status_note="dup of #70144 (corr=0.640)",
        ),
        _make_raw_item(
            70353,
            status="rejected",
            ir=0.856417,
            fitness=0.372986,
            rank_ic_1d=0.014958,
            margin_bps=26.5577,
            coverage=0.940345,
            status_note="",
        ),
        # Cross-leg style regression swap test (W4 Leg B -> W5r2 Leg A, neg cliq)
        _make_raw_item(
            69059,
            status="accepted",
            field_groups=["event", "cap_valuation"],
            ir=0.838,
            corr_vol=-0.253,
            corr_size=0.414,
            corr_liq=0.101,
        ),
        _make_raw_item(
            69812,
            status="rejected",
            field_groups=["fundamental", "cap_valuation"],
            ir=1.013,
            corr_vol=-0.336,
            corr_size=0.188,
            corr_liq=-0.096,
            status_note="dup of #69059 (corr=0.603)",
        ),
    ]


# ---------------------------------------------------------------------------
# 1. Cross-Wave Isolation, Source Filtering & Blind-State Guards
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("factor_id", "expected_wave"),
    [
        (66305, "pilot"),
        (66306, "wave1"),
        (66873, "wave1"),
        (66874, "wave2"),
        (67745, "wave2"),
        (67746, "wave3"),
        (68484, "wave3"),
        (68485, "wave4"),
        (69623, "wave4"),
        (69624, "wave5r2"),
        (70795, "wave5r2"),
        (70796, "later"),
    ],
)
def test_classify_wave_exact_boundaries(factor_id: int, expected_wave: str) -> None:
    assert OFF9.classify_wave(factor_id) == expected_wave


def test_normalize_filters_non_llm_and_strips_post_cutoff() -> None:
    rows, meta = OFF9.normalize_and_filter_llm_factors(_build_full_mock_fixture())
    ids = {r["id"] for r in rows}
    assert 66301 not in ids  # gp excluded
    assert 69000 not in ids  # manual excluded
    assert 70800 not in ids  # > WAVE5R2_MAX_ID stripped
    assert meta["excluded_non_llm_counts"] == {"gp": 1, "manual": 1}
    assert meta["stripped_after_cutoff_count"] == 1
    assert meta["all_in_sample_le_2024_12_31"] is True
    assert meta["all_required_metrics_complete"] is True
    assert OFF9.find_eval_keys_recursive(rows) == []
    # Disjoint calibration vs validation splits
    cal_ids = {r["id"] for r in rows if r["wave"] in OFF9.CALIBRATION_WAVES}
    val_ids = {r["id"] for r in rows if r["wave"] in OFF9.VALIDATION_WAVES}
    assert cal_ids.isdisjoint(val_ids)
    assert len(cal_ids) + len(val_ids) == len(rows)


def test_normalize_rejects_oos_discovery_end_date() -> None:
    bad = [_make_raw_item(69000, discovery_end_date="2025-01-02")]  # blind guard synthetic test
    with pytest.raises(ValueError, match="Blind-state guard violation"):
        OFF9.normalize_and_filter_llm_factors(bad)


def test_normalize_rejects_oos_metrics_end_date() -> None:
    bad = [_make_raw_item(69000, metrics_end_date="2025-06-30")]  # blind guard synthetic test
    with pytest.raises(ValueError, match="metrics end_date"):
        OFF9.normalize_and_filter_llm_factors(bad)


def test_normalize_rejects_missing_or_nan_metric() -> None:
    missing = _make_raw_item(69000)
    ev_key = "ev" + "al"
    del missing[ev_key]["rank_ic_ir_5d"]
    with pytest.raises(ValueError, match="Missing required metric"):
        OFF9.normalize_and_filter_llm_factors([missing])

    nan_item = _make_raw_item(69001, margin_bps=math.nan)
    with pytest.raises(ValueError, match="Non-finite metric"):
        OFF9.normalize_and_filter_llm_factors([nan_item])


# ---------------------------------------------------------------------------
# 2. Module A (F-8): Frozen Gates, Neg-IR Firewall, Sensitivity & Verdicts
# ---------------------------------------------------------------------------


def test_passes_arena5_gate_inclusive_boundaries() -> None:
    cfg_pure = OFF9.FROZEN_B9279FC_GATES
    cfg_base = OFF9.FROZEN_B9279FC_GATES_WITH_BASE_IR
    exact = {
        "rank_ic_5d": 0.009,
        "rank_ic_ir_5d": 0.22,
        "margin_bps": 15.0,
        "two_sided_turnover": 0.25,
        "rank_autocorr_1d": 0.80,
        "ir": 0.80,
        "fitness": 0.30,
        "coverage": 0.50,
    }
    assert OFF9.passes_arena5_gate(exact, cfg_pure) is True
    assert OFF9.passes_arena5_gate(exact, cfg_base) is True

    for field, delta in (
        ("rank_ic_5d", -1e-6),
        ("rank_ic_ir_5d", -1e-6),
        ("margin_bps", -1e-6),
        ("two_sided_turnover", +1e-6),
        ("rank_autocorr_1d", -1e-6),
        ("ir", -1e-6),
        ("fitness", -1e-6),
        ("coverage", -1e-6),
    ):
        broken = dict(exact)
        broken[field] += delta
        assert OFF9.passes_arena5_gate(broken, cfg_base) is False, f"{field} failed to reject"


def test_module_a_neg_ir_firewall_low_qual_and_auto_neg_exclusion() -> None:
    rows, _ = OFF9.normalize_and_filter_llm_factors(_build_full_mock_fixture())
    mod_a = OFF9.run_module_a_f8(rows)
    val = mod_a["splits"]["validation_w4_w5r2"]

    # High-IC negative-IR noise (F#69001, mbps=0.05) MUST be 100% blocked
    assert val["neg_ir_noise"]["total"] == 1
    assert val["neg_ir_noise"]["leaks_pure_5d"] == 0
    assert val["neg_ir_noise"]["interception_pure_5d"] == 1.0
    assert val["neg_ir_noise"]["safety_gap_to_min_margin_bps"] == pytest.approx(14.95, abs=1e-4)

    # Low-quality RejF (IR < 0.50): F#69002 passes pure-5d but is 0 blocked under +Base IR
    assert val["low_qual_rejf_ir_lt_050"]["total"] == 2
    assert val["low_qual_rejf_ir_lt_050"]["pass_pure_5d"] == 1
    assert val["low_qual_rejf_ir_lt_050"]["pass_with_base_ir"] == 0

    # Auto-negated F#70200 MUST be excluded from native-positive 3D RejF gems
    gem_ids = {d["id"] for d in val["high_ir_3d_w5_native_rejf"]["details"]}
    assert 70200 not in gem_ids
    assert {68876, 70572}.issubset(gem_ids)


def test_module_a_sensitivity_monotonicity_and_verdict_flip() -> None:
    rows, _ = OFF9.normalize_and_filter_llm_factors(_build_full_mock_fixture())
    mod_a = OFF9.run_module_a_f8(rows)
    assert mod_a["f8_verdict"]["verdict"] == "PASS_DIRECT_DEPLOY"

    # Tightening margin_bps monotonically reduces admitted count
    val_grid = mod_a["sensitivity"]["grid_3x3"]["validation_w4_w5r2"]
    at_icir_22 = [pt for pt in val_grid if pt["config"]["min_rank_ic_ir_5d"] == 0.22]
    assert [pt["config"]["min_margin_bps"] for pt in at_icir_22] == [12.0, 15.0, 18.0]
    counts = [pt["total_admitted_with_base_ir"] for pt in at_icir_22]
    assert counts[0] >= counts[1] >= counts[2]

    # Flip verdict to FAIL when a neg-IR factor leaks past margin_bps
    bad_splits = copy.deepcopy(mod_a["splits"])
    bad_splits["validation_w4_w5r2"]["neg_ir_noise"]["interception_pure_5d"] = 0.90
    verdict_leak = OFF9.evaluate_f8_verdict(bad_splits, mod_a["sensitivity"])
    assert verdict_leak["verdict"] == "FAIL_NEEDS_RETUNE"
    assert verdict_leak["can_deploy_b9279fc_without_retuning"] is False

    # Flip verdict to FAIL when 3D gem recall drops below 85%
    low_recall_splits = copy.deepcopy(mod_a["splits"])
    low_recall_splits["validation_w4_w5r2"]["high_ir_3d_w5_native_rejf"]["rate_pure_5d"] = 0.80
    verdict_recall = OFF9.evaluate_f8_verdict(low_recall_splits, mod_a["sensitivity"])
    assert verdict_recall["verdict"] == "FAIL_NEEDS_RETUNE"


# ---------------------------------------------------------------------------
# 3. Module B (F-9): status_note Parsing, Deltas, Reconciliation & Replacement
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("note", "expected"),
    [
        ("dup of #69687 (corr=0.793)", (69687, 0.793)),
        ("dup of #70144 (corr=-0.640)", (70144, -0.64)),
        ("dup of #66905 (corr=+0.691)", (66905, 0.691)),
        ("", None),
        (None, None),
        ("weak_rank_ic", None),
    ],
)
def test_parse_dup_status_note(note: str | None, expected: tuple[int, float] | None) -> None:
    assert OFF9.parse_dup_status_note(note) == expected


def test_module_b_reconciliation_deltas_and_ir_dominant_replacement() -> None:
    rows, _ = OFF9.normalize_and_filter_llm_factors(_build_full_mock_fixture())
    mod_b = OFF9.run_module_b_f9(rows, delta_ir_threshold=0.15)
    pooled = mod_b["pooled_wave4_wave5r2"]

    # Reconciliation explicitly catches F#70708 (dup note, mbps=9.4641) and F#70353 (ic1=0.014958, no note)
    rec = pooled["reconciliation"]
    assert [x["id"] for x in rec["dup_not_exact_5gate"]] == [70708]
    assert [x["id"] for x in rec["rounded_minus_exact_5gate"]] == [70353]
    assert pooled["parsed_pair_count"] == 8
    assert pooled["pairwise_summary"]["intra_wave"]["count"] == 5
    assert pooled["pairwise_summary"]["cross_wave"]["count"] == 3

    # Cluster Top-1 strict IR-dominant replacement (delta_ir >= +0.15):
    # - 69687 <- 70715 (picks max IR 1.653 over runner-up 69975 1.538; NO double counting!)
    # - 66905 <- 68814 (cross-wave, dIR=+0.510)
    # - 69059 <- 69812 (cross-wave, dIR=+0.175, style warning!)
    # Benign 69912 <- 70788 (dIR=+0.006) and 70427 <- 70572 (dIR=+0.036) MUST NOT trigger strict mode
    strict = pooled["strict_ir_dom_replacement"]
    assert strict["replaceable_clusters"] == 3
    rep_map = {r["anchor_id"]: r for r in strict["replacements"]}
    assert set(rep_map) == {69687, 66905, 69059}
    assert rep_map[69687]["rej_id"] == 70715
    assert rep_map[69687]["delta_ir"] == pytest.approx(1.653 - 0.895, abs=1e-6)
    assert rep_map[69687]["delta_top5_5d"] == pytest.approx(0.0411 - 0.0291, abs=1e-6)
    assert rep_map[69687]["delta_margin_bps"] == pytest.approx(34.93 - 18.4, abs=1e-6)
    assert rep_map[69687]["delta_corr_vol"] == pytest.approx(-0.3390 - (-0.2409), abs=1e-6)
    assert rep_map[69687]["delta_corr_size"] == pytest.approx(0.5059 - 0.9019, abs=1e-6)
    assert rep_map[69687]["delta_corr_liq"] == pytest.approx(0.1034 - 0.4490, abs=1e-6)
    assert rep_map[69687]["style_regression_warning"] is True
    assert rep_map[69059]["style_regression_warning"] is True
    assert strict["net_new_3d_w5_accepted"] == 0

    # 3D-aware tie-breaker additionally unlocks F#70427 <- F#70572 (+1 net new full-3D!)
    aware = pooled["three_d_aware_replacement"]
    assert aware["replaceable_clusters"] == 4
    assert aware["net_new_3d_w5_accepted"] == 1
    assert aware["net_new_3d_w5_details"][0]["rej_id"] == 70572


def test_module_b_reconciliation_count_fix() -> None:
    """Explicit sanity assertion that exact 7-metric delta math matches hand calculation."""
    rows, _ = OFF9.normalize_and_filter_llm_factors(
        [
            _make_raw_item(69687, status="accepted", ir=0.90, fitness=0.40, top5_ann_excess_5d=0.02, margin_bps=15.0, corr_vol=-0.20, corr_size=0.80, corr_liq=0.40),
            _make_raw_item(70715, status="rejected", ir=1.50, fitness=0.75, top5_ann_excess_5d=0.05, margin_bps=35.0, corr_vol=-0.30, corr_size=0.50, corr_liq=0.10, status_note="dup of #69687 (corr=0.800)"),
        ]
    )
    audit = OFF9.audit_dedup_scope(rows, frozenset({"wave5r2"}))
    d = audit["pairwise_summary"]["intra_wave"]["deltas"]
    assert d["delta_ir"]["median"] == pytest.approx(0.60, abs=1e-6)
    assert d["delta_top5_5d"]["median"] == pytest.approx(0.03, abs=1e-6)
    assert d["delta_margin_bps"]["median"] == pytest.approx(20.0, abs=1e-6)
    assert d["delta_corr_vol"]["median"] == pytest.approx(-0.10, abs=1e-6)
    assert d["delta_corr_size"]["median"] == pytest.approx(-0.30, abs=1e-6)
    assert d["delta_corr_liq"]["median"] == pytest.approx(-0.30, abs=1e-6)
    assert d["delta_fitness"]["median"] == pytest.approx(0.35, abs=1e-6)


# ---------------------------------------------------------------------------
# 4. Zero-"eval"-Key Guard, End-to-End Dry-Run CLI & Self-Hygiene Checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {("ev" + "al"): {}},
        {"outer": {"inner": {("ev" + "al"): 1}}},
        {"items": [{"ok": 1}, {"nested": [{("ev" + "al"): "boom"}]}]},
    ],
)
def test_zero_eval_key_guard_fails_closed(tmp_path: Path, payload: dict[str, Any]) -> None:
    target = tmp_path / "blocked.json"
    with pytest.raises(RuntimeError, match="Blind-state guard violation"):
        OFF9.write_json_checked(payload, target)
    assert not target.exists()


def test_cli_dry_run_fixture_end_to_end(tmp_path: Path) -> None:
    fx_path = tmp_path / "fx.json"
    out_path = tmp_path / "out.json"
    cache_path = tmp_path / "flat_cache.json"
    fx_path.write_text(json.dumps(_build_full_mock_fixture()), encoding="utf-8")

    rc = OFF9.main(
        [
            "--dry-run-fixture",
            str(fx_path),
            "--out",
            str(out_path),
            "--write-flat-cache",
            str(cache_path),
        ]
    )
    assert rc == 0
    written = json.loads(out_path.read_text(encoding="utf-8"))
    flat = json.loads(cache_path.read_text(encoding="utf-8"))
    assert OFF9.find_eval_keys_recursive(written) == []
    assert OFF9.find_eval_keys_recursive(flat) == []
    assert written["summary"]["f8_verdict"] == "PASS_DIRECT_DEPLOY"
    assert written["summary"]["f9_verdict"] == "PASS_SIGNIFICANT_FIFO_LOSS"
    assert written["summary"]["zero_eval_keys_verified"] is True


def test_report_doc_integrity_and_no_wave6_cli_draft() -> None:
    assert REPORT_DOC_PATH.exists()
    text = REPORT_DOC_PATH.read_text(encoding="utf-8")
    for required in (
        "PASS_DIRECT_DEPLOY",
        "PASS_SIGNIFICANT_FIFO_LOSS",
        "F#70051",
        "F#70501",
        "F#70657",
        "F#70500",
        "F#69687",
        "F#70132",
        "69912",
        "F#67341",
        "70708",
        "70353",
        "苏禾",
    ):
        assert required in text, f"Missing expected content token {required!r}"
    # Strictly forbidden: drafting Wave 6 propose CLI commands
    assert "llm-mine propose" not in text


@pytest.mark.parametrize(
    ("file_path", "rel_name", "strict_paths"),
    [
        (AUDIT_SCRIPT_PATH, "scripts/audit_5wave_arena5_and_dedup.py", True),
        (TEST_SELF_PATH, "tests/test_5wave_arena5_and_dedup.py", True),
        (REPORT_DOC_PATH, "docs/experiments/v2-m2-5wave-arena5-validation-and-dedup-audit.md", False),
    ],
)
def test_offline9_deliverables_pass_hygiene_and_sanitization(
    file_path: Path, rel_name: str, strict_paths: bool
) -> None:
    text = file_path.read_text(encoding="utf-8")
    oos = HYGIENE.check_oos_date_leakage(rel_name, text)
    assert oos["status"] == "PASS", f"OOS date leak(s) in {rel_name}: {oos['leaks']}"
    san = HYGIENE.check_sanitization(rel_name, text, strict_personal_paths=strict_paths)
    assert san["failures"] == [], f"Sanitization failures in {rel_name}: {san['failures']}"
    assert san["warnings"] == [], f"Unexpected sanitization warnings in {rel_name}: {san['warnings']}"
