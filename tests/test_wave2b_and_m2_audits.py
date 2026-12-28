"""100% offline regression test suite for Wave 2B & v2-M2 PR #256 audits and helpers.

Zero network / zero `qsuite` / zero `qworker` dependencies.
Validates:
1. Blind-state zero-`"eval"`-key recursive guard across all 5 committed PR #256 snapshots.
2. Five-stage watermark conservation (`20,547 -> 20,554 -> 21,117 -> 21,981 -> 22,715`),
   constant `manual = 116`, `10/10` Arena 1 (`2026-12-04`) sentinels, Arena 1/2/3 zero drift,
   and `rehit_historical_count == 0`.
3. Classifier & attribution utilities across `audit_v2_m2_wave1.py`, `wave2.py`, `wave3.py`:
   auto-negation detection, strict linear additive tail-appending vs multiplicative capacity
   scaling vs OLS vol stripping, forbidden field group detection (`ownership`, `etf`, `fin_*`,
   `id_*`), attribution scoring, plus adversarial negative tests ensuring guards catch leaks.
"""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "docs" / "experiments" / "data"
SCRIPTS_DIR = REPO_ROOT / "scripts"

SNAPSHOT_NAMES = (
    "wave2b_pr256_prerun_snapshot.json",
    "wave2b_pr256_postrun_snapshot.json",
    "v2_m2_wave1_pr256_audit_snapshot.json",
    "v2_m2_wave2_pr256_audit_snapshot.json",
    "v2_m2_wave3_pr256_audit_snapshot.json",
    "v2_m2_wave4_pr256_audit_snapshot.json",
    "v2_m2_wave5r2_pr256_audit_snapshot.json",
)

EXPECTED_SENTINEL_IDS = [
    45808,
    45793,
    45756,
    45713,
    45706,
    45926,
    45925,
    45924,
    45923,
    45922,
]

EXPECTED_IMMUTABLE_ARENAS = {
    1: (3378, 42548, 45926),
    2: (2076, 18469, 20545),
    3: (0, 186, 186),
}


def _load_script_module(module_name: str, script_filename: str) -> ModuleType:
    path = SCRIPTS_DIR / script_filename
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


W1 = _load_script_module("audit_v2_m2_wave1", "audit_v2_m2_wave1.py")
W2 = _load_script_module("audit_v2_m2_wave2", "audit_v2_m2_wave2.py")
W3 = _load_script_module("audit_v2_m2_wave3", "audit_v2_m2_wave3.py")
FORENSICS = _load_script_module("analyze_m2_3wave_forensics", "analyze_m2_3wave_forensics.py")


def count_key_recursive(obj: Any, target_key: str = "eval") -> int:
    """Count every occurrence of `target_key` anywhere in a nested JSON object."""
    if isinstance(obj, dict):
        total = 0
        for k, v in obj.items():
            if k == target_key:
                total += 1
            total += count_key_recursive(v, target_key)
        return total
    if isinstance(obj, list):
        return sum(count_key_recursive(item, target_key) for item in obj)
    return 0


def _wm_total(watermark_counts: dict[str, Any], key: str) -> int:
    val = watermark_counts[key]
    return int(val["total"]) if isinstance(val, dict) else int(val)


def _extract_sentinels(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    sent = snapshot.get("arena1_only_watermark_sentinels")
    if sent is None:
        sent = snapshot.get("arena1_only_watermark_sentinels_postrun")
    assert isinstance(sent, list), "Snapshot missing Arena 1 sentinel list"
    return sent


def assert_blind_snapshot_no_eval(snapshot: dict[str, Any], label: str = "snapshot") -> None:
    """Strict blind-state guard: fail if any `"eval"` key exists anywhere in the snapshot."""
    eval_hits = count_key_recursive(snapshot, "eval")
    assert eval_hits == 0, f"{label} leaked {eval_hits} forbidden 'eval' key(s)"
    assert not W1.contains_forbidden_key(snapshot, "eval"), f"{label} failed W1 eval guard"
    assert not W2.contains_forbidden_key(snapshot, "eval"), f"{label} failed W2 eval guard"
    assert not W3.contains_forbidden_key(snapshot, "eval"), f"{label} failed W3 eval guard"


def assert_five_stage_watermark_conservation(snapshots: dict[str, dict[str, Any]]) -> None:
    """Assert exact 5-stage PR #256 watermark closure, zero drift, and zero re-hit leakage."""
    pre = snapshots["wave2b_pr256_prerun_snapshot.json"]
    post = snapshots["wave2b_pr256_postrun_snapshot.json"]
    w1 = snapshots["v2_m2_wave1_pr256_audit_snapshot.json"]
    w2 = snapshots["v2_m2_wave2_pr256_audit_snapshot.json"]
    w3 = snapshots["v2_m2_wave3_pr256_audit_snapshot.json"]

    # 1. Five-stage isolated compliant watermark progression:
    #    20,547 -> 20,554 (+7) -> 21,117 (+563) -> 21,981 (+864) -> 22,715 (+734)
    c_pre = _wm_total(pre["watermark_counts"], "cn_a_le_2024_12_31_exclude_manual_expr")
    c_post = _wm_total(post["watermark_counts"], "cn_a_le_2024_12_31_exclude_manual_expr")
    c_w1 = _wm_total(w1["watermark_counts"], "cn_a_le_2024_12_31_exclude_manual_expr")
    c_w2_isolated = int(w2["watermark_reconciliation"]["wave2_isolated_compliant_expr"])
    c_w2_live = _wm_total(w2["watermark_counts"], "cn_a_le_2024_12_31_exclude_manual_expr")
    c_w2_inflight = int(w2["watermark_reconciliation"]["new_arena4_inflight_wave3_plus_expr"])
    c_w3_isolated = int(w3["watermark_reconciliation"]["wave3_isolated_compliant_expr"])
    c_w3_live = _wm_total(w3["watermark_counts"], "cn_a_le_2024_12_31_exclude_manual_expr")
    c_w3_inflight = int(w3["watermark_reconciliation"]["new_arena4_inflight_wave4_plus_expr"])

    assert (c_pre, c_post, c_w1, c_w2_isolated, c_w3_isolated) == (
        20547,
        20554,
        21117,
        21981,
        22715,
    )
    assert c_post - c_pre == 7
    assert c_w1 - c_post == 563
    assert c_w2_isolated - c_w1 == 864
    assert c_w2_isolated + c_w2_inflight == c_w2_live == 22093
    assert c_w3_isolated - c_w2_isolated == 734
    assert c_w3_inflight == 0
    assert c_w3_isolated == c_w3_live == 22715
    assert c_w3_isolated - c_pre == 7 + 563 + 864 + 734 == 2168

    # 2. All-kinds vs expr-only compliant equality + constant manual == 116 across all 5 stages
    for name, snap in snapshots.items():
        wm = snap["watermark_counts"]
        assert _wm_total(wm, "cn_a_le_2024_12_31_exclude_manual_all") == _wm_total(
            wm, "cn_a_le_2024_12_31_exclude_manual_expr"
        ), f"{name}: compliant all-kinds != expr"
        manual_expr = _wm_total(wm, "cn_a_all_sources_expr") - _wm_total(wm, "cn_a_exclude_manual_expr")
        manual_all = _wm_total(wm, "cn_a_all_sources_all") - _wm_total(wm, "cn_a_exclude_manual_all")
        assert manual_expr == 116, f"{name}: manual_expr drifted to {manual_expr}"
        assert manual_all == 116, f"{name}: manual_all drifted to {manual_all}"

        # 3. 10/10 Arena 1 sentinels steady at 2026-12-04
        sentinels = _extract_sentinels(snap)
        assert len(sentinels) == 10, f"{name}: expected 10 sentinels, got {len(sentinels)}"
        assert [s["id"] for s in sentinels] == EXPECTED_SENTINEL_IDS, f"{name}: sentinel IDs changed"
        assert all(s["discovery_end_date"] == "2026-12-04" for s in sentinels), (
            f"{name}: Arena 1 sentinel watermark drifted from 2026-12-04"
        )

        # 4. Arena 1 / 2 / 3 zero drift
        arena_map = {a["arena_id"]: a for a in snap["arenas"]}
        for aid, expected_tuple in EXPECTED_IMMUTABLE_ARENAS.items():
            a = arena_map[aid]
            actual_tuple = (
                a["accepted_factor_count"],
                a["rejected_factor_count"],
                a["factor_list_total"],
            )
            assert actual_tuple == expected_tuple, f"{name}: Arena {aid} drifted {actual_tuple} != {expected_tuple}"

    # 5. Re-hit count == 0 and reconciliation closure across post-run & Waves 1..3
    for name in SNAPSHOT_NAMES[1:]:
        snap = snapshots[name]
        rec = snap["watermark_reconciliation"]
        assert rec["rehit_historical_count"] == 0, f"{name}: non-zero historical re-hit"
        assert rec["rehit_over_watermark_rejected_tightened"] == 0, f"{name}: rejected watermark tightened"
        assert rec["closure_exact"] is True, f"{name}: reconciliation closure_exact is not True"
        if "rehit_historical_factors_le_66236" in snap:
            assert snap["rehit_historical_factors_le_66236"] == [], f"{name}: non-empty rehit list"
        for check_block in ("p1_checks", "p2_checks"):
            if check_block in snap:
                assert all(snap[check_block].values()), f"{name}: failed {check_block}: {snap[check_block]}"

    # 6. Arena 4 final Wave 3 closure (2 pilot + 60 W1 + 21 W2 + 9 W3 = 92 acc, 2076 rej, 2168 total)
    a4_w3 = {a["arena_id"]: a for a in w3["arenas"]}[4]
    assert (
        a4_w3["accepted_factor_count"],
        a4_w3["rejected_factor_count"],
        a4_w3["factor_list_total"],
    ) == (92, 2076, 2168)


@pytest.fixture(scope="module")
def all_snapshots() -> dict[str, dict[str, Any]]:
    loaded: dict[str, dict[str, Any]] = {}
    for name in SNAPSHOT_NAMES:
        path = DATA_DIR / name
        assert path.exists(), f"Missing PR #256 snapshot: {path}"
        loaded[name] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


# ---------------------------------------------------------------------------
# 1. Blind-State Zero "eval" Key Recursive Guard
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("snapshot_name", SNAPSHOT_NAMES)
def test_committed_pr256_snapshots_have_zero_eval_keys(
    all_snapshots: dict[str, dict[str, Any]], snapshot_name: str
) -> None:
    assert_blind_snapshot_no_eval(all_snapshots[snapshot_name], label=snapshot_name)


def test_extract_meta_strips_eval_payload_across_all_audit_scripts() -> None:
    contaminated_item = {
        "factor": {
            "id": 45808,
            "name": "legacy_sentinel",
            "kind": "expr",
            "source": "llm",
            "source_model": "gpt-6.3-astra",
            "status": "accepted",
            "discovery_end_date": "2026-12-04",
            "arena_ids": [1],
            "field_groups": ["ohlcv"],
            "created_at": "2026-12-01T00:00:00Z",
            "updated_at": "2026-12-01T00:00:00Z",
            "eval": {"rank_ic_1d": 0.99},
        },
        "eval": {"ir": 9.99, "end_date": "2026-12-04"},
        "arena_ids": [1],
    }
    for mod in (W1, W2, W3):
        meta = mod.extract_meta(contaminated_item)
        assert not mod.contains_forbidden_key(meta, "eval")
        assert meta["id"] == 45808
        assert meta["discovery_end_date"] == "2026-12-04"
        assert set(meta.keys()) == set(mod.META_KEYS)


@pytest.mark.parametrize(
    "injector",
    [
        lambda d: d.__setitem__("eval", {"rank_ic_1d": 0.02}),
        lambda d: d["arenas"][0].__setitem__("eval", {"ir": 1.5}),
        lambda d: d["arena1_only_watermark_sentinels_postrun"][4].__setitem__("eval", None),
        lambda d: d["id_high_water"]["latest_5_factors_expr"][0].__setitem__("nested", [{"eval": {}}]),
    ],
    ids=["top_level", "nested_arena", "nested_sentinel", "deeply_nested_list"],
)
def test_blind_guard_catches_injected_eval_key(
    all_snapshots: dict[str, dict[str, Any]], injector: Any
) -> None:
    mutated = copy.deepcopy(all_snapshots["v2_m2_wave3_pr256_audit_snapshot.json"])
    injector(mutated)
    assert count_key_recursive(mutated, "eval") >= 1
    assert W1.contains_forbidden_key(mutated, "eval") is True
    assert W2.contains_forbidden_key(mutated, "eval") is True
    assert W3.contains_forbidden_key(mutated, "eval") is True
    with pytest.raises(AssertionError, match="eval"):
        assert_blind_snapshot_no_eval(mutated, label="injected_wave3")


# ---------------------------------------------------------------------------
# 2. Five-Stage Watermark Conservation & Zero-Leakage Assertions
# ---------------------------------------------------------------------------


def test_five_stage_watermark_conservation_exact(all_snapshots: dict[str, dict[str, Any]]) -> None:
    assert_five_stage_watermark_conservation(all_snapshots)


def test_six_stage_watermark_conservation_exact_wave4(all_snapshots: dict[str, dict[str, Any]]) -> None:
    """Assert 6-stage PR #256 closure including Wave 4 (20,547 -> ... -> 22,715 -> 23,829)."""
    assert_five_stage_watermark_conservation(all_snapshots)
    w4 = all_snapshots["v2_m2_wave4_pr256_audit_snapshot.json"]
    assert_blind_snapshot_no_eval(w4, label="v2_m2_wave4_pr256_audit_snapshot.json")

    rec = w4["watermark_reconciliation"]
    assert rec["six_stage_progression"] == [20547, 20554, 21117, 21981, 22715, 23829]
    assert rec["wave4_isolated_compliant_expr"] == 23829
    assert rec["post_snapshot_compliant_expr"] == 23829
    assert rec["delta_compliant_vs_wave3"] == 1114
    assert rec["delta_compliant_vs_prerun"] == 3282 == 7 + 563 + 864 + 734 + 1114
    assert rec["new_arena4_inflight_wave5_plus_expr"] == 0
    assert rec["rehit_historical_count"] == 0
    assert rec["rehit_over_watermark_rejected_tightened"] == 0
    assert rec["closure_exact"] is True
    assert w4["rehit_historical_factors_le_66236"] == []
    assert all(w4["p1_checks"].values())
    assert all(w4["p2_checks"].values())

    a4_w4 = {a["arena_id"]: a for a in w4["arenas"]}[4]
    assert (
        a4_w4["accepted_factor_count"],
        a4_w4["rejected_factor_count"],
        a4_w4["factor_list_total"],
    ) == (128, 3154, 3282)
    assert w4["arena4_rejections_summary"]["total_all"] == 2078
    assert w4["arena4_rejections_summary"]["wave4_count"] == 363
    assert w4["arena4_rejections_summary"]["anomaly_errors"] == []


def test_seven_stage_watermark_conservation_exact_wave5r2(all_snapshots: dict[str, dict[str, Any]]) -> None:
    """Assert 7-stage PR #256 closure including Wave 5r2 (20,547 -> ... -> 23,829 -> 24,999)."""
    assert_five_stage_watermark_conservation(all_snapshots)
    w5 = all_snapshots["v2_m2_wave5r2_pr256_audit_snapshot.json"]
    assert_blind_snapshot_no_eval(w5, label="v2_m2_wave5r2_pr256_audit_snapshot.json")

    rec = w5["watermark_reconciliation"]
    assert rec["seven_stage_progression"] == [20547, 20554, 21117, 21981, 22715, 23829, 24999]
    assert rec["wave5r2_isolated_compliant_expr"] == 24999
    assert rec["post_snapshot_compliant_expr"] == 24999
    assert rec["delta_compliant_vs_wave4"] == 1170 == rec["llm_new_expr"] + rec["gp_new_expr"]
    assert rec["llm_new_expr"] == 1170
    assert rec["gp_new_expr"] == 0
    assert rec["delta_compliant_vs_prerun"] == 4452 == 7 + 563 + 864 + 734 + 1114 + 1170
    assert rec["new_arena4_inflight_wave6_plus_expr"] == 0
    assert rec["rehit_historical_count"] == 0
    assert rec["rehit_over_watermark_rejected_tightened"] == 0
    assert rec["closure_exact"] is True
    assert w5["rehit_historical_factors_le_66236"] == []
    assert all(w5["p1_checks"].values())
    assert all(w5["p2_checks"].values())

    a4_w5 = {a["arena_id"]: a for a in w5["arenas"]}[4]
    assert (
        a4_w5["accepted_factor_count"],
        a4_w5["rejected_factor_count"],
        a4_w5["factor_list_total"],
    ) == (164, 4288, 4452)
    rej = w5["arena4_rejections_summary"]
    assert rej["total_all"] == 2321
    assert rej["wave5r2_count"] == 243 == rej["wave5r2_llm_count"] + rej["wave5r2_gp_count"]
    assert rej["wave5r2_llm_count"] == 208
    assert rej["wave5r2_gp_count"] == 35
    assert rej["wave5r2_other_origin_count"] == 0
    assert rej["anomaly_errors"] == []


@pytest.mark.parametrize(
    ("mutation_name", "mutator"),
    [
        (
            "wave3_watermark_delta_mismatch",
            lambda s: s["v2_m2_wave3_pr256_audit_snapshot.json"]["watermark_reconciliation"].__setitem__(
                "wave3_isolated_compliant_expr", 22716
            ),
        ),
        (
            "manual_count_drift",
            lambda s: s["v2_m2_wave3_pr256_audit_snapshot.json"]["watermark_counts"].__setitem__(
                "cn_a_all_sources_expr", 68314
            ),
        ),
        (
            "arena1_sentinel_tightened",
            lambda s: s["v2_m2_wave3_pr256_audit_snapshot.json"]["arena1_only_watermark_sentinels_postrun"][
                0
            ].__setitem__("discovery_end_date", "2024-12-31"),
        ),
        (
            "arena2_count_drift",
            lambda s: s["v2_m2_wave2_pr256_audit_snapshot.json"]["arenas"][1].__setitem__(
                "accepted_factor_count", 2077
            ),
        ),
        (
            "rehit_count_nonzero",
            lambda s: s["v2_m2_wave3_pr256_audit_snapshot.json"]["watermark_reconciliation"].__setitem__(
                "rehit_historical_count", 1
            ),
        ),
    ],
)
def test_watermark_guard_rejects_corrupted_snapshots(
    all_snapshots: dict[str, dict[str, Any]], mutation_name: str, mutator: Any
) -> None:
    corrupted = copy.deepcopy(all_snapshots)
    mutator(corrupted)
    with pytest.raises(AssertionError):
        assert_five_stage_watermark_conservation(corrupted)


# ---------------------------------------------------------------------------
# 3. Classifier & Attribution Utility Unit Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expr_toml", "expected"),
    [
        ('a = "cs_rank(close)"\noutput = "-(a)"', True),
        ("a = 'cs_rank(close)'\noutput = '-(add(a, b))'", True),
        ('output = "-(cs_zscore(div(mf_buy_elg_amount, amount)))"', True),
        ('a = "cs_rank(close)"\noutput = "a"', False),
        ('output = "sub(cs_rank(close), cs_rank(open))"', False),
        ('output = "mul(quality, add(0.5, mul(0.5, cs_rank(circ_cap))))"', False),
        ("", False),
    ],
)
def test_is_auto_negated_wave2_and_wave3(expr_toml: str, expected: bool) -> None:
    assert W2.is_auto_negated(expr_toml) is expected
    assert W3.is_auto_negated(expr_toml) is expected


def test_strict_linear_additive_vs_multiplicative_capacity_vs_ols_vol() -> None:
    # (A) True linear additive tail-appending: MUST trigger strict detector
    additive_cap_inline = (
        'sig = "cs_zscore(div(mf_main_net_amount, amount))"\n'
        'output = "add(sig, mul(0.35, cs_rank(circ_cap)))"'
    )
    additive_cap_var = (
        'sig = "cs_zscore(div(mf_main_net_amount, amount))"\n'
        'cap_r = "cs_rank(ts_mean(circ_cap, 20))"\n'
        'output = "add(sig, cap_r)"'
    )
    additive_vol_inline = (
        'sig = "cs_zscore(div(1.0, pb))"\n'
        'output = "sub(sig, cs_rank(ts_std(ret, 20)))"'
    )
    assert W3.has_strict_additive_cap_vol_tail(additive_cap_inline) is True
    assert W3.has_strict_additive_cap_vol_tail(additive_cap_var) is True
    assert W3.has_strict_additive_cap_vol_tail(additive_vol_inline) is True
    assert W3.has_linear_vol_bolton(additive_vol_inline) is True
    assert W2.has_linear_vol_bolton(additive_vol_inline) is True

    # (B) Healthy multiplicative capacity weighting: NOT strict additive, YES broad cap bolton
    mult_cap_linear_blend = (
        'quality = "cs_zscore(div(mf_buy_elg_amount, amount))"\n'
        'output = "mul(quality, add(0.5, mul(0.5, cs_rank(circ_cap))))"'
    )
    mult_cap_sqrt = (
        'quality = "cs_zscore(div(close, vwap))"\n'
        'output = "mul(quality, sqrt(cs_rank(circ_cap)))"'
    )
    assert W3.has_strict_additive_cap_vol_tail(mult_cap_linear_blend) is False
    assert W3.has_strict_additive_cap_vol_tail(mult_cap_sqrt) is False
    assert W3.has_linear_cap_bolton(mult_cap_linear_blend) is True
    assert W3.has_linear_cap_bolton(mult_cap_sqrt) is True

    # (C) Cross-sectional industry OLS volatility residualization: NOT strict additive
    ols_vol_strip = (
        'y = "cs_ind_neutralize_mean(cs_rank(div(1.0, pb)))"\n'
        'x = "cs_ind_neutralize_mean(cs_rank(ts_std(ret, 20)))"\n'
        'covariance = "cs_ind_mean(mul(y, x))"\n'
        'slope = "div(covariance, add(cs_ind_mean(mul(x, x)), 0.0001))"\n'
        'output = "sub(y, mul(slope, x))"'
    )
    assert W3.has_strict_additive_cap_vol_tail(ols_vol_strip) is False

    # (D) ts_regbeta_if vol residualization detector
    regbeta_expr = (
        'vol = "ts_std(ret, 20)"\n'
        'beta = "ts_regbeta_if(sig, vol, gt(amount, 0), 40)"\n'
        'output = "sub(sig, mul(0.5, mul(beta, vol)))"'
    )
    assert W3.uses_regbeta_vol_resid(regbeta_expr) is True
    assert W3.uses_regbeta_vol_resid(mult_cap_sqrt) is False


def test_forbidden_field_groups_detection_and_policy_tables() -> None:
    field_to_group = {
        "close": "ohlcv",
        "amount": "ohlcv",
        "circ_cap": "cap_valuation",
        "pb": "cap_valuation",
        "mf_buy_elg_amount": "flow_margin",
        "margin_balance": "flow_margin",
        "evt_pledge_ratio": "event",
        "fin_ocf_ttm": "fundamental",
        "fin_roe_dt": "fundamental",
        "id_vol": "intraday",
        "id_down_vol_share": "intraday",
        "inst_hold_ratio": "ownership",
        "etf_share": "etf",
    }

    # Every Wave 3 route must explicitly forbid ownership and etf
    assert set(W3.EXPLICIT_FORBIDDEN_BY_PROPOSAL.keys()) == set(range(26, 34))
    for pid, forbidden in W3.EXPLICIT_FORBIDDEN_BY_PROPOSAL.items():
        assert {"ownership", "etf"}.issubset(forbidden), f"proposal {pid} missing ownership/etf ban"
        if pid in W3.INTENDED_NON_FUNDAMENTAL_ROUTES:
            assert "fundamental" in forbidden
        if pid in W3.INTENDED_NON_INTRADAY_ROUTES:
            assert "intraday" in forbidden

    # Wave 3 #28 (pure ELG flow) forbids fundamental, intraday, ownership, etf
    clean_elg = 'output = "cs_zscore(div(mf_buy_elg_amount, amount))"'
    leaked_expr = (
        'a = "div(mf_buy_elg_amount, amount)"\n'
        'b = "add(fin_ocf_ttm, id_vol)"\n'
        'c = "add(inst_hold_ratio, etf_share)"\n'
        'output = "add(a, add(b, c))"'
    )
    for mod in (W1, W2, W3):
        f_clean, g_clean = mod.detect_fields_and_groups(clean_elg, field_to_group)
        assert f_clean == ["amount", "mf_buy_elg_amount"]
        assert g_clean == ["flow_margin", "ohlcv"]
        assert not (set(g_clean) & W3.EXPLICIT_FORBIDDEN_BY_PROPOSAL[28])

        f_leak, g_leak = mod.detect_fields_and_groups(leaked_expr, field_to_group)
        assert set(f_leak) == {
            "amount",
            "etf_share",
            "fin_ocf_ttm",
            "id_vol",
            "inst_hold_ratio",
            "mf_buy_elg_amount",
        }
        violated = set(g_leak) & W3.EXPLICIT_FORBIDDEN_BY_PROPOSAL[28]
        assert violated == {"etf", "fundamental", "intraday", "ownership"}


def test_wave3_attribution_scoring_and_window_bounds() -> None:
    pwin = {pid: (1000.0, 2000.0) for pid in range(26, 34)}

    # Out-of-window timestamp is hard-rejected (-1e9)
    out_of_win_item = {
        "ts": 2500.0,
        "groups": ["intraday", "ohlcv"],
        "fields": ["id_down_vol_share", "close"],
        "text": "intraday skew absorption",
    }
    assert W3.score_item_for_wave3_proposal(out_of_win_item, 27, pwin) == -1e9

    # Intraday-only candidate routes uniquely to #27
    intraday_item = {
        "ts": 1500.0,
        "groups": ["intraday", "ohlcv"],
        "fields": ["id_down_vol_share", "close"],
        "text": "intraday midday skew absorption",
    }
    scores_id = {pid: W3.score_item_for_wave3_proposal(intraday_item, pid, pwin) for pid in range(26, 34)}
    assert max(scores_id, key=scores_id.__getitem__) == 27
    assert scores_id[27] > 100.0
    assert scores_id[28] < -100.0

    # Pure ELG flow candidate routes uniquely to #28
    elg_item = {
        "ts": 1500.0,
        "groups": ["flow_margin", "ohlcv"],
        "fields": ["mf_buy_elg_amount", "amount"],
        "text": "extra-large institutional stealth absorption",
    }
    scores_elg = {pid: W3.score_item_for_wave3_proposal(elg_item, pid, pwin) for pid in range(26, 34)}
    assert max(scores_elg, key=scores_elg.__getitem__) == 28

    # Pure margin/short candidate routes uniquely to #29
    margin_item = {
        "ts": 1500.0,
        "groups": ["flow_margin", "cap_valuation"],
        "fields": ["margin_balance", "short_balance", "circ_cap"],
        "text": "margin financing short borrow leverage float",
    }
    scores_margin = {pid: W3.score_item_for_wave3_proposal(margin_item, pid, pwin) for pid in range(26, 34)}
    assert max(scores_margin, key=scores_margin.__getitem__) == 29

    # Non-fundamental event candidate routes uniquely to #30
    event_item = {
        "ts": 1500.0,
        "groups": ["event", "ohlcv", "cap_valuation"],
        "fields": ["evt_pledge_ratio", "close", "circ_cap"],
        "text": "shareholder pledge buyback announcement catalyst",
    }
    scores_event = {pid: W3.score_item_for_wave3_proposal(event_item, pid, pwin) for pid in range(26, 34)}
    assert max(scores_event, key=scores_event.__getitem__) == 30


def test_forensics_vol_mechanism_classifier_covers_all_families() -> None:
    ols_expr = (
        "xy = 'mul(x, y)'\n"
        "xx = 'mul(x, x)'\n"
        "beta = 'safe_div(sub(xy, cs_ind_neutralize_sector(xy)), sub(xx, cs_ind_neutralize_sector(xx)))'\n"
        "output = 'sub(y, mul(beta, x))'"
    )
    assert FORENSICS.classify_vol_mechanism(ols_expr) == ("industry_ols_strip", "industry_ols_full")

    regbeta_partial = (
        "b = 'ts_regbeta_if(core, vol, gt(amount, 0), 60)'\n"
        "output = 'sub(core, mul(0.45, mul(b, vol)))'"
    )
    assert FORENSICS.classify_vol_mechanism(regbeta_partial) == ("ts_regbeta_if_partial", "regbeta_partial_damped")

    regbeta_double = (
        "b1 = 'ts_regbeta_if(f, r, ok, 60)'\n"
        "u = 'sub(f, mul(b1, r))'\n"
        "b2 = 'ts_regbeta_if(u, v, ok, 60)'\n"
        "output = 'sub(u, mul(b2, v))'"
    )
    assert FORENSICS.classify_vol_mechanism(regbeta_double) == ("ts_regbeta_if_full", "regbeta_full_double")

    vov_mult_cap = (
        "level = 'cs_rank(ts_mean(edge, 90))'\n"
        "noise = 'cs_rank(ts_std(edge, 90))'\n"
        "quality = 'cs_rank(sub(level, mul(0.6, noise)))'\n"
        "capacity = 'add(0.5, mul(0.5, cs_rank(circ_cap)))'\n"
        "output = 'ts_mean(mul(quality, capacity), 20)'"
    )
    assert FORENSICS.classify_vol_mechanism(vov_mult_cap) == ("vov_mean_std_cancel", "vov_with_mult_cap")

    pure_native = "output = 'cs_ind_neutralize_industry(ts_decay_linear(cs_rank(div(1, pb)), 20))'"
    assert FORENSICS.classify_vol_mechanism(pure_native) == ("no_explicit_vol_control", "pure_native")

