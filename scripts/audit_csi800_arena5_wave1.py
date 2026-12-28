"""Read-only monitoring, 8-route scorecard, PR #256 8-stage watermark closure, and Phase 2 helpers for CSI 800 Arena 5 Wave 1.

Covers QSuite CSI 800 dedicated mining arena (`arena_id = 5`, `cn_a_csi800_sector_size_2018_2024`,
universe `000906.SH`, `H00300.CSI`, `sector_size`, `open`, `min_list_days = 60`, `fee_bps = 15.0`,
`min_margin_bps = 15.0`, `max_two_sided_turnover = 0.25`, `min_rank_autocorr_1d = 0.80`,
strictly `2018-01-02..2024-12-31`):
1. `--watch` / `--watch-then-audit`: polls `qsuite llm-mine list --json` until all target
   `--proposal-ids` (`60..67`) reach terminal status, logging round-by-round deltas to JSONL.
2. `--audit` (default) & `--dry-run-fixture <json>` offline smoke mode:
   - Strictly locks Wave 5r2 baseline (`WAVE5R2_MAX_FACTOR_ID = 70795`,
     7-stage progression `20,547 -> 20,554 -> 21,117 -> 21,981 -> 22,715 -> 23,829 -> 24,999`).
   - Computes 8-route (`60..67`) scorecard strictly filtered to `source == "llm"` and
     `origin == "llm"` on `arena_id == 5`, including:
     * generated / evaluated / Accepted / RejF / RejA (incl. `too_correlated`) / yield%
     * auto-flip rate (`Eval` and `Acc`), raw 5-gate pass rate `(Acc + corr_dedup_RejF)`
     * intra-wave Arena 5 `corr_dedup` collision rate
     * forbidden-field violations (`ownership`, `etf`, route-forbidden groups)
     * `min_margin_bps = 15.0` vs Arena 4 legacy `10.0` rejection quantification
     * `1d`-gate vs `5d`-gate (`ic5>=0.009, icir5>=0.22, mb>=15, 2sTO<=0.25, ac1d>=0.80`) contrast
     * top Arena 5 Accepted stars and high-5d Arena 5 RejF gems
     * `2022` resilience fetched strictly via `factor show <id>` from temp dir (no `.qsuite.toml`)
       ONLY after hard-asserting `arena_ids == [5]` and `1 not in arena_ids` (Arena 1 blind guard!).
   - Executes PR #256 8-stage global watermark closure reconciling any concurrent non-Arena-5
     `expr` factors, verifying `rehit_historical_count == 0`, constant `manual == 116`,
     `10/10` Arena 1 metadata sentinels intact (blind guard), Arena 1/2/3/4 zero drift,
     and enforcing a mandatory recursive ZERO `"eval"` AND ZERO `"evals"` key guard BEFORE
     writing any snapshot to disk.
3. Phase 2 pure helpers (100% offline unit-testable):
   - `partition_arena5_accepted_into_3_legs`: strictly disjoint Leg A / Leg B / Leg C partition.
   - `build_arena5_whitelist_spec`: PR #272 + PR #255 pure whitelist config (no `round_trip_cost_bps`,
     no `neutralize`, `accepted_only=true`, `min_ir=999.0`, `include_ids`).
   - `verify_factor_set_arena5_purity`: hard assertions on `round_trip_cost_bps is None`,
     `neutralize is None`, and 100% membership in Arena 5 Accepted.
   - `compute_tail250_overlap_and_calibrated_spearman`: `Top-200` Jaccard, `Tail250_cos`,
     and `fc_3322` quadratic calibration with `<= 2024-12-31` blind-cutoff enforcement.

Strict safety & blind-state guardrails:
- ZERO `qsuite factor corr` calls (PR #279 P0 workaround).
- ZERO `--segment 2`, `holdout-eval`, `llm-mine propose`, `gp start`, or `factor-set accept`.
- NEVER calls `factor show` on any factor whose `arena_ids` contains `1` (Arena 1 blind guard).
- ZERO CLI / network calls in `--dry-run-fixture` mode.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import re
import subprocess
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Reuse pure helpers from sibling audit scripts without modifying them.
_W4_PATH = Path(__file__).resolve().with_name("audit_v2_m2_wave4.py")
_W4_SPEC = importlib.util.spec_from_file_location("_audit_w4_shared_csi800", _W4_PATH)
assert _W4_SPEC is not None and _W4_SPEC.loader is not None
_W4 = importlib.util.module_from_spec(_W4_SPEC)
_W4_SPEC.loader.exec_module(_W4)

_W5_PATH = Path(__file__).resolve().with_name("audit_v2_m2_wave5r2.py")
_W5_SPEC = importlib.util.spec_from_file_location("_audit_w5_shared_csi800", _W5_PATH)
assert _W5_SPEC is not None and _W5_SPEC.loader is not None
_W5 = importlib.util.module_from_spec(_W5_SPEC)
_W5_SPEC.loader.exec_module(_W5)

run_cli_json = _W4.run_cli_json
extract_meta = _W4.extract_meta
parse_ts = _W4.parse_ts
parse_proposal_ids_arg = _W4.parse_proposal_ids_arg
detect_fields_and_groups = _W4.detect_fields_and_groups
is_auto_negated = _W4.is_auto_negated
has_strict_additive_cap_vol_tail = _W4.has_strict_additive_cap_vol_tail
has_linear_cap_bolton = _W4.has_linear_cap_bolton
has_linear_vol_bolton = _W4.has_linear_vol_bolton
analyze_vol_control_compliance = _W4.analyze_vol_control_compliance
detect_t1_t2_native_primitives = _W4.detect_t1_t2_native_primitives
fetch_paged = _W4.fetch_paged
fetch_new_expr_factors_meta = _W4.fetch_new_expr_factors_meta
fetch_sentinel_metadata = _W4.fetch_sentinel_metadata
stats_block = _W4.stats_block
_safe_rate = _W4._safe_rate
score_vol_control_and_primitives = _W4.score_vol_control_and_primitives
analyze_wave5r2_antiflip_compliance = _W5.analyze_wave5r2_antiflip_compliance
analyze_calibrated_f4_lag_structure = _W5.analyze_calibrated_f4_lag_structure
analyze_wave5r2_vol_compliance = _W5.analyze_wave5r2_vol_compliance

# Arena & cutoff constants
OFFICIAL_ARENA_ID = 5
OFFICIAL_ARENA_NAME = "cn_a_csi800_sector_size_2018_2024"
OFFICIAL_UNIVERSE = "000906.SH"
IN_SAMPLE_CUTOFF = "2024-12-31"
BASELINE_MAX_FACTOR_ID = 66236
WAVE5R2_MAX_FACTOR_ID = 70795

EXPECTED_PRE_ARENA5_WATERMARKS: tuple[int, ...] = (
    20547,
    20554,
    21117,
    21981,
    22715,
    23829,
    24999,
)
EXPECTED_MANUAL_COUNT = 116
VALID_SOURCES = frozenset({"llm", "gp"})
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "stopped", "error"})
FORBIDDEN_SNAPSHOT_KEYS = frozenset({"eval", "evals"})
REQUIRED_EXCLUDED_GROUPS: tuple[str, ...] = ("ownership", "etf")

# Live Arena 5 (1d-gate) thresholds & Arena 4 legacy margin contrast
GATE_IR = 0.80
GATE_FITNESS = 0.30
GATE_RANK_IC_1D = 0.015
GATE_COVERAGE = 0.50
ARENA5_GATE_MARGIN_BPS = 15.0
ARENA4_LEGACY_MARGIN_BPS = 10.0
ARENA5_MAX_TURNOVER = 0.25
ARENA5_MIN_AUTOCORR_1D = 0.80

# Future PR #271 / b9279fc 5d-gate thresholds for offline contrast on 000906.SH
FIVE_D_GATE_IC5 = 0.009
FIVE_D_GATE_ICIR5 = 0.22

# Golden turnover window
GOLDEN_TO_LOW = 0.035
GOLDEN_TO_HIGH = 0.085
FEE_CLIFF_TO = 0.10

# Default paths (Wave 5r2 actual filename on disk is v2_m2_wave5r2_pr256_audit_snapshot.json)
DEFAULT_PRERUN_SNAPSHOT = Path("docs/experiments/data/wave2b_pr256_prerun_snapshot.json")
DEFAULT_STAGE2_SNAPSHOT = Path("docs/experiments/data/wave2b_pr256_postrun_snapshot.json")
DEFAULT_WAVE1_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave1_pr256_audit_snapshot.json")
DEFAULT_WAVE2_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave2_pr256_audit_snapshot.json")
DEFAULT_WAVE3_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave3_pr256_audit_snapshot.json")
DEFAULT_WAVE4_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave4_pr256_audit_snapshot.json")
DEFAULT_WAVE5R2_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave5r2_pr256_audit_snapshot.json")
DEFAULT_OUTPUT_SNAPSHOT = Path("docs/experiments/data/csi800_arena5_w1_pr256_snapshot.json")
DEFAULT_TIMELINE_PATH = Path("scratch/csi800_arena5_w1_watch_timeline.jsonl")

# Exact fc_3322 quadratic calibration coefficients (c2, c1, c0) mapping Tail250_cos -> Spearman.
# Confirmed by coordinator (n=15 pairs, MAE=0.0140, MaxErr=0.0357).
FC3322_QUAD_COEFFS: tuple[float, float, float] = (
    -1.2054177509158677,
    2.319831220204366,
    -0.11150281375378593,
)
FC3322_TAIL_COS_MODE: str = "signed_indicator"

# Field signatures for 8-route attribution on CSI 800 Wave 1
_DUP_NOTE_RE = re.compile(r"dup of #(\d+)\s*\(corr=([+-]?\d+(?:\.\d+)?)\)")
_FCF_DEBT_FIELDS = {"fin_ocf_ttm", "fin_money_cap", "fin_cur_liab", "fin_total_assets"}
_MARGIN_WC_FIELDS = {
    "fin_gross_margin",
    "fin_op_profit_ttm",
    "fin_cur_assets",
    "fin_revenue_ttm",
    "fin_accounts_receiv",
    "fin_inventories",
}
_PEAD_FIELDS = {
    "fin_net_profit_dedt_ttm",
    "fin_profit_dedt_ttm",
    "fin_revenue_yoy",
    "fin_roe",
    "evt_forecast_pchg",
    "evt_forecast_net_profit",
    "evt_forecast_is_loss",
    "evt_express_revenue",
    "evt_express_net_profit",
    "evt_express_roe",
}
_ELG_FLOW_FIELDS = {
    "mf_buy_elg_amount",
    "mf_sell_elg_amount",
    "mf_buy_lg_amount",
    "mf_sell_lg_amount",
    "mf_main_net_amount",
    "mf_main_net_vol",
    "mf_net_amount",
    "mf_net_vol",
}
_BENCH_FIELDS = {"bench_close", "bench_open", "bench_amount"}
_DIV_HOLDER_FIELDS = {"dv_ttm", "dv_ratio", "holder_num", "evt_holder_num_chg", "evt_repurchase_amount_90d", "evt_pledge_ratio"}
_VWAP_SMART_FIELDS = {"id_smart_vwap_ratio", "id_vwap_dev", "vwap", "id_skew", "id_kurt"}
_PATH_ASYM_FIELDS = {"id_path_efficiency", "id_down_vol_share", "id_up_vol_share", "id_corr_ret_vol", "id_corr_ret_vol_lag1"}

CSI800_W1_SLOT_SPECS: dict[str, dict[str, Any]] = {
    "C8-01": {
        "proposal_id": 60,
        "title": "csi800_w1_01_fcf_yield_debt_shield",
        "leg": "Leg_A_fundamental",
        "preferred_groups": {"fundamental", "cap_valuation", "ohlcv"},
        "forbidden_groups": {"intraday", "ownership", "etf"},
        "max_turnover": 0.15,
    },
    "C8-02": {
        "proposal_id": 61,
        "title": "csi800_w1_02_margin_power_wc_release",
        "leg": "Leg_A_fundamental",
        "preferred_groups": {"fundamental", "cap_valuation", "ohlcv"},
        "forbidden_groups": {"intraday", "ownership", "etf"},
        "max_turnover": 0.15,
    },
    "C8-03": {
        "proposal_id": 62,
        "title": "csi800_w1_03_earn_accel_pead_reprice",
        "leg": "Leg_A_fundamental",
        "preferred_groups": {"fundamental", "event", "cap_valuation", "ohlcv"},
        "forbidden_groups": {"intraday", "ownership", "etf"},
        "max_turnover": 0.15,
    },
    "C8-04": {
        "proposal_id": 63,
        "title": "csi800_w1_04_elg_net_accum_pullback",
        "leg": "Leg_B_flow_event",
        "preferred_groups": {"flow_margin", "ohlcv", "cap_valuation"},
        "forbidden_groups": {"fundamental", "intraday", "ownership", "etf"},
        "max_turnover": 0.15,
    },
    "C8-05": {
        "proposal_id": 64,
        "title": "csi800_w1_05_relhigh_anchor_chip_lock",
        "leg": "Leg_B_flow_event",
        "preferred_groups": {"benchmark", "flow_margin", "ohlcv", "cap_valuation"},
        "forbidden_groups": {"fundamental", "intraday", "ownership", "etf"},
        "max_turnover": 0.16,
    },
    "C8-06": {
        "proposal_id": 65,
        "title": "csi800_w1_06_div_holder_event_repair",
        "leg": "Leg_B_flow_event",
        "preferred_groups": {"event", "cap_valuation", "flow_margin", "ohlcv"},
        "forbidden_groups": {"fundamental", "intraday", "ownership", "etf"},
        "max_turnover": 0.15,
    },
    "C8-07": {
        "proposal_id": 66,
        "title": "csi800_w1_07_id_smart_vwap_vov",
        "leg": "Leg_C_intraday",
        "preferred_groups": {"intraday", "ohlcv", "cap_valuation"},
        "forbidden_groups": {"fundamental", "ownership", "etf"},
        "max_turnover": 0.16,
    },
    "C8-08": {
        "proposal_id": 67,
        "title": "csi800_w1_08_id_asym_downside_path_vov",
        "leg": "Leg_C_intraday",
        "preferred_groups": {"intraday", "ohlcv", "cap_valuation"},
        "forbidden_groups": {"fundamental", "ownership", "etf"},
        "max_turnover": 0.16,
    },
}

TITLE_TO_SLOT: dict[str, str] = {spec["title"]: slot for slot, spec in CSI800_W1_SLOT_SPECS.items()}

SLEEVE_NAMES: dict[str, str] = {
    "Leg_A_fundamental": "csi800_w1_sleeve_fund_v1",
    "Leg_B_flow_event": "csi800_w1_sleeve_flow_event_v1",
    "Leg_C_intraday": "csi800_w1_sleeve_intraday_v1",
}


# ---------------------------------------------------------------------------
# Strict Blind-State Guards (ZERO "eval" AND ZERO "evals" keys recursively)
# ---------------------------------------------------------------------------


def find_forbidden_keys_recursive(
    obj: Any,
    forbidden: frozenset[str] = FORBIDDEN_SNAPSHOT_KEYS,
    path: str = "$",
) -> list[str]:
    """Recursively return JSON paths of any dict keys in `forbidden`."""
    hits: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            child = f"{path}.{k}"
            if str(k) in forbidden:
                hits.append(child)
            hits.extend(find_forbidden_keys_recursive(v, forbidden, child))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hits.extend(find_forbidden_keys_recursive(item, forbidden, f"{path}[{idx}]"))
    return hits


def assert_snapshot_zero_eval_or_evals_keys(snapshot: dict[str, Any]) -> None:
    """Fail closed if any nested dictionary contains `"eval"` or `"evals"`."""
    hits = find_forbidden_keys_recursive(snapshot, FORBIDDEN_SNAPSHOT_KEYS)
    if hits:
        sample = ", ".join(hits[:10])
        raise RuntimeError(
            f"Blind-state guard violation: found {len(hits)} forbidden eval/evals key(s): {sample}"
        )


def write_snapshot_checked(snapshot: dict[str, Any], out_path: Path) -> None:
    """Assert zero `"eval"`/`"evals"` keys recursively before writing snapshot to disk."""
    assert_snapshot_zero_eval_or_evals_keys(snapshot)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Slot Resolution & Gate Classifiers
# ---------------------------------------------------------------------------


def resolve_csi800_slot(proposal: dict[str, Any]) -> str:
    """Resolve canonical CSI 800 Wave 1 slot (`C8-01..C8-08`) from proposal title."""
    title = str(proposal.get("title") or "").strip()
    if title in TITLE_TO_SLOT:
        return TITLE_TO_SLOT[title]
    m = re.search(r"csi800_w1_0?([1-8])(?:_|$)", title.lower())
    if m:
        return f"C8-0{m.group(1)}"
    pid = proposal.get("id")
    for slot, spec in CSI800_W1_SLOT_SPECS.items():
        if pid == spec["proposal_id"]:
            return slot
    raise ValueError(f"Cannot resolve CSI 800 Wave 1 slot for proposal title={title!r} id={pid!r}")


def parse_dup_status_note(status_note: str | None) -> tuple[int, float] | None:
    """Parse `dup of #<anchor_id> (corr=<val>)` from factor `status_note`."""
    if not status_note:
        return None
    m = _DUP_NOTE_RE.search(status_note)
    if not m:
        return None
    return int(m.group(1)), float(m.group(2))


def evaluate_gate_flags(metrics: dict[str, Any]) -> dict[str, bool]:
    """Classify a factor's metrics under Arena 5 (1d), Arena 4 legacy margin, and PR #271 (5d)."""
    ir = float(metrics.get("ir") or 0.0)
    fit = float(metrics.get("fitness") or 0.0)
    ic1 = float(metrics.get("rank_ic_1d") or 0.0)
    ic5 = float(metrics.get("rank_ic_5d") or 0.0)
    icir5 = float(metrics.get("rank_ic_ir_5d") or 0.0)
    mbps = float(metrics.get("margin_bps") or 0.0)
    tso = float(metrics.get("two_sided_turnover") or 0.0)
    ac1d = float(metrics.get("rank_autocorr_1d") or 0.0)
    cov = float(metrics.get("coverage") if metrics.get("coverage") is not None else 0.0)

    base_ok = ir >= GATE_IR and fit >= GATE_FITNESS and cov >= GATE_COVERAGE
    margin_10_ok = mbps >= ARENA4_LEGACY_MARGIN_BPS
    margin_15_ok = mbps >= ARENA5_GATE_MARGIN_BPS
    to_ac_ok = tso <= ARENA5_MAX_TURNOVER and ac1d >= ARENA5_MIN_AUTOCORR_1D
    ic1_ok = ic1 >= GATE_RANK_IC_1D
    ic5_ok = ic5 >= FIVE_D_GATE_IC5 and icir5 >= FIVE_D_GATE_ICIR5

    pass_1d_mb15 = base_ok and ic1_ok and margin_15_ok and to_ac_ok
    pass_1d_mb10 = base_ok and ic1_ok and margin_10_ok and to_ac_ok
    pass_5d_strict = ic5_ok and margin_15_ok and to_ac_ok
    pass_5d_with_ir_fit = base_ok and pass_5d_strict
    blocked_only_by_margin_15_vs_10 = pass_1d_mb10 and not pass_1d_mb15
    blocked_1d_but_pass_5d = (not pass_1d_mb15) and pass_5d_strict

    return {
        "base_ir_fit_cov_ok": base_ok,
        "ic1_ok": ic1_ok,
        "ic5_icir5_ok": ic5_ok,
        "margin_10_ok": margin_10_ok,
        "margin_15_ok": margin_15_ok,
        "to_ac_ok": to_ac_ok,
        "pass_1d_arena5_mb15": pass_1d_mb15,
        "pass_1d_arena4_mb10": pass_1d_mb10,
        "pass_5d_b9279fc": pass_5d_strict,
        "pass_5d_with_ir_fit": pass_5d_with_ir_fit,
        "blocked_only_by_margin_15_vs_10": blocked_only_by_margin_15_vs_10,
        "blocked_1d_but_pass_5d": blocked_1d_but_pass_5d,
    }


def is_corr_dedup_rejf(row: dict[str, Any]) -> bool:
    """Return True if a rejected factor passed all Arena 5 numeric gates or carries a dup note."""
    if row.get("status") != "rejected":
        return False
    return bool(row.get("dup_anchor_id") is not None or row["gate_flags"]["pass_1d_arena5_mb15"])


# ---------------------------------------------------------------------------
# 8-Route Attribution (CSI 800 Wave 1)
# ---------------------------------------------------------------------------


def score_item_for_csi800_slot(
    item: dict[str, Any],
    pid: int,
    slot: str,
    pwin: dict[int, tuple[float, float]],
) -> float:
    """Score an untagged item's affinity to a CSI 800 Wave 1 slot using field & keyword signatures."""
    s0, s1 = pwin[pid]
    if not (s0 <= item["ts"] <= s1):
        return -1e9
    gs = set(item["groups"])
    fs = set(item["fields"])
    txt = item["text"].lower()

    has_fin = "fundamental" in gs
    has_id = "intraday" in gs
    has_fm = "flow_margin" in gs
    has_ev = "event" in gs
    has_bm = "benchmark" in gs
    sc = 0.0

    if slot == "C8-01":
        if has_id or has_fm or has_ev or has_bm:
            sc -= 200.0
        if has_fin:
            sc += 80.0
        if fs & _FCF_DEBT_FIELDS:
            sc += 75.0
        if fs & _MARGIN_WC_FIELDS:
            sc -= 30.0
        if any(w in txt for w in ("fcf", "free cash", "ocf", "short debt", "cash-to-short", "cur_liab", "debt shield")):
            sc += 35.0
    elif slot == "C8-02":
        if has_id or has_fm or has_ev or has_bm:
            sc -= 200.0
        if has_fin:
            sc += 80.0
        if fs & _MARGIN_WC_FIELDS:
            sc += 75.0
        if fs & _FCF_DEBT_FIELDS and not (fs & _MARGIN_WC_FIELDS):
            sc -= 30.0
        if any(w in txt for w in ("gross margin", "pricing power", "working capital", "working-capital", "wc", "receiv", "inventory")):
            sc += 35.0
    elif slot == "C8-03":
        if has_id or has_fm or has_bm:
            sc -= 200.0
        if has_fin and has_ev:
            sc += 150.0
        elif has_fin:
            sc += 50.0
        elif has_ev:
            sc += 45.0
        if fs & _PEAD_FIELDS:
            sc += 70.0
        if any(w in txt for w in ("pead", "forecast", "express", "earnings acceleration", "surprise", "dedt", "roe")):
            sc += 40.0
    elif slot == "C8-04":
        if has_fin or has_id or has_ev or has_bm:
            sc -= 200.0
        if has_fm:
            sc += 95.0
        if fs & _ELG_FLOW_FIELDS:
            sc += 65.0
        if fs & {"dv_ttm", "dv_ratio"}:
            sc -= 40.0
        if any(w in txt for w in ("extra-large", "elg", "pullback", "stealth", "net buying", "institutional")):
            sc += 35.0
    elif slot == "C8-05":
        if has_fin or has_id or has_ev:
            sc -= 200.0
        if has_bm and has_fm:
            sc += 155.0
        elif has_bm:
            sc += 110.0
        elif has_fm:
            sc += 25.0
        if fs & _BENCH_FIELDS:
            sc += 60.0
        if any(w in txt for w in ("benchmark", "near-high", "relative high", "chip", "resilience", "high proximity", "contraction")):
            sc += 40.0
    elif slot == "C8-06":
        if has_fin or has_id or has_bm:
            sc -= 200.0
        if has_ev:
            sc += 110.0
        if fs & _DIV_HOLDER_FIELDS:
            sc += 65.0
        if has_fm and not has_ev and not (fs & {"dv_ttm", "dv_ratio"}):
            sc -= 35.0
        if any(w in txt for w in ("dividend", "shareholder", "holder", "concentration", "post-event", "repurchase", "pledge")):
            sc += 40.0
    elif slot == "C8-07":
        if has_fin or has_fm or has_ev or has_bm:
            sc -= 200.0
        if has_id:
            sc += 80.0
        else:
            sc -= 60.0
        if fs & _VWAP_SMART_FIELDS:
            sc += 65.0
        if fs & _PATH_ASYM_FIELDS and not (fs & _VWAP_SMART_FIELDS):
            sc -= 35.0
        if any(w in txt for w in ("vwap", "smart", "execution", "displacement", "skew", "kurt")):
            sc += 35.0
    elif slot == "C8-08":
        if has_fin or has_fm or has_ev or has_bm:
            sc -= 200.0
        if has_id:
            sc += 80.0
        else:
            sc -= 60.0
        if fs & _PATH_ASYM_FIELDS:
            sc += 65.0
        if fs & _VWAP_SMART_FIELDS and not (fs & _PATH_ASYM_FIELDS):
            sc -= 35.0
        if any(w in txt for w in ("path efficiency", "asymmetry", "downside", "upside", "jump", "closing", "range")):
            sc += 35.0
    return sc


_MUTUALLY_EXCLUSIVE_GROUP_PAIRS: tuple[tuple[str, str], ...] = (
    ("fundamental", "intraday"),
    ("fundamental", "flow_margin"),
    ("fundamental", "benchmark"),
    ("intraday", "flow_margin"),
    ("intraday", "event"),
    ("intraday", "benchmark"),
    ("event", "benchmark"),
)


def _batch_has_mixed_groups(batch: list[dict[str, Any]]) -> bool:
    if len(batch) <= 1:
        return False
    item_gs = [set(it.get("groups") or []) for it in batch]
    for ga, gb in _MUTUALLY_EXCLUSIVE_GROUP_PAIRS:
        only_a = any(ga in gs and gb not in gs for gs in item_gs)
        only_b = any(gb in gs and ga not in gs for gs in item_gs)
        if only_a and only_b:
            return True
    return False


def attribute_csi800_items(
    items: list[dict[str, Any]],
    proposals: dict[int, dict[str, Any]],
    proposal_ids: list[int],
    slot_by_pid: dict[int, str],
    timeline: list[dict[str, Any]],
) -> tuple[dict[int, list[dict[str, Any]]], dict[str, Any]]:
    """Attribute Arena 5 LLM items to proposals `60..67` with exact accepted-count closure."""
    pwin = {
        pid: (
            parse_ts(proposals[pid]["job_progress"]["started_at"]),
            parse_ts(proposals[pid]["job_progress"]["finished_at"]) + 2.0,
        )
        for pid in proposal_ids
    }
    job_to_pid = {
        proposals[pid].get("job_id"): pid for pid in proposal_ids if proposals[pid].get("job_id") is not None
    }

    assigned: dict[int, list[dict[str, Any]]] = {pid: [] for pid in proposal_ids}
    untagged: list[dict[str, Any]] = []
    direct_locked = 0

    for it in items:
        epid = it.get("explicit_proposal_id")
        ejid = it.get("explicit_job_id")
        if isinstance(epid, int) and epid in assigned:
            assigned[epid].append(it)
            direct_locked += 1
        elif ejid in job_to_pid:
            assigned[job_to_pid[ejid]].append(it)
            direct_locked += 1
        else:
            untagged.append(it)

    if untagged:
        t_obs = [parse_ts(t["observed_at_utc"]) for t in timeline]

        def get_bucket(ts_val: float) -> int:
            for i, t in enumerate(t_obs):
                if ts_val <= t:
                    return i
            return max(len(t_obs) - 1, 0)

        bucket_dr: list[dict[int, int]] = []
        bucket_da: list[dict[int, int]] = []
        prev_r = {pid: 0 for pid in proposal_ids}
        prev_a = {pid: 0 for pid in proposal_ids}
        for row in timeline:
            dr: dict[int, int] = {}
            da: dict[int, int] = {}
            for p in row.get("proposals", []):
                pid = p.get("id")
                if pid not in prev_r:
                    continue
                rc = p.get("rounds_completed") or 0
                ac = p.get("accepted_count") or 0
                dr[pid] = rc - prev_r[pid]
                da[pid] = ac - prev_a[pid]
                prev_r[pid] = rc
                prev_a[pid] = ac
            bucket_dr.append(dr)
            bucket_da.append(da)

        by_ts: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for it in untagged:
            by_ts[it["created_at"]].append(it)

        batches_by_bucket: dict[int, list[tuple[str, float, list[dict[str, Any]]]]] = defaultdict(list)
        for ts_str, batch in sorted(by_ts.items()):
            ts_val = parse_ts(ts_str)
            b_idx = get_bucket(ts_val) if t_obs else 0
            batches_by_bucket[b_idx].append((ts_str, ts_val, batch))

        n_buckets = max(len(timeline), 1)
        for b_idx in range(n_buckets):
            dr = dict(bucket_dr[b_idx]) if timeline else {pid: 25 for pid in proposal_ids}
            da = dict(bucket_da[b_idx]) if timeline else {pid: 10 for pid in proposal_ids}
            adj_dr = {
                pid: dr.get(pid, 0)
                + (bucket_dr[b_idx - 1].get(pid, 0) if b_idx > 0 and timeline else 0)
                + (bucket_dr[b_idx + 1].get(pid, 0) if b_idx + 1 < len(timeline) else 0)
                for pid in proposal_ids
            }

            units: list[tuple[str, float, list[dict[str, Any]]]] = []
            for ts_str, ts_val, batch in batches_by_bucket.get(b_idx, []):
                active = [pid for pid in proposal_ids if pwin[pid][0] <= ts_val <= pwin[pid][1]] or proposal_ids
                if len(batch) <= 8 and not _batch_has_mixed_groups(batch):
                    units.append((ts_str, ts_val, batch))
                else:
                    sub: dict[int, list[dict[str, Any]]] = defaultdict(list)
                    for it in batch:
                        cands = active
                        if it["status"] == "accepted" and timeline:
                            ac_cands = [pid for pid in active if da.get(pid, 0) > 0]
                            if ac_cands:
                                cands = ac_cands
                        best = max(
                            cands,
                            key=lambda pid: score_item_for_csi800_slot(it, pid, slot_by_pid[pid], pwin)
                            + (12.0 if dr.get(pid, 0) > 0 else 0.0),
                        )
                        sub[best].append(it)
                    for sb in sub.values():
                        units.append((ts_str, ts_val, sb))

            units.sort(key=lambda u: (-sum(1 for it in u[2] if it["status"] == "accepted"), u[0]))
            rem_r = dict(dr)
            rem_a = dict(da)

            for _, ts_val, batch in units:
                n_acc = sum(1 for it in batch if it["status"] == "accepted")
                active = [pid for pid in proposal_ids if pwin[pid][0] <= ts_val <= pwin[pid][1]] or proposal_ids
                fin_match = [
                    pid
                    for pid in active
                    if abs(ts_val - parse_ts(proposals[pid]["job_progress"]["finished_at"])) <= 2.0
                ]
                if n_acc > 0 and timeline:
                    cands = [pid for pid in active if rem_a.get(pid, 0) >= n_acc]
                    if not cands:
                        nxt_da = bucket_da[b_idx + 1] if b_idx + 1 < len(timeline) else {}
                        cands = [pid for pid in active if (rem_a.get(pid, 0) + nxt_da.get(pid, 0)) >= n_acc]
                    if not cands:
                        cands = active
                else:
                    cands = active

                if fin_match:
                    compat = [
                        pid
                        for pid in fin_match
                        if pid in cands
                        and sum(score_item_for_csi800_slot(it, pid, slot_by_pid[pid], pwin) for it in batch) >= 0.0
                    ]
                    if compat:
                        cands = compat

                def _batch_score(
                    pid: int,
                    _b: list[dict[str, Any]] = batch,
                    _rem_r: dict[int, int] = rem_r,
                    _adj_dr: dict[int, int] = adj_dr,
                    _b_idx: int = b_idx,
                ) -> float:
                    base = sum(score_item_for_csi800_slot(it, pid, slot_by_pid[pid], pwin) for it in _b)
                    if timeline and _b_idx > 0:
                        if _rem_r.get(pid, 0) > 0:
                            base += 28.0
                        elif _adj_dr.get(pid, 0) > 0:
                            base += 8.0
                        else:
                            base -= 45.0
                    if len(assigned[pid]) + len(_b) > 200:
                        base -= 60.0
                    return base

                best_pid = max(cands, key=_batch_score)
                for it in batch:
                    assigned[best_pid].append(it)
                if rem_r.get(best_pid, 0) > 0:
                    rem_r[best_pid] -= 1
                if n_acc > 0 and rem_a.get(best_pid, 0) >= n_acc:
                    rem_a[best_pid] -= n_acc

        gt_acc_map = {pid: int(proposals[pid]["job_progress"]["accepted_count"]) for pid in proposal_ids}
        for _ in range(32):
            over = [
                pid
                for pid in proposal_ids
                if sum(1 for it in assigned[pid] if it["status"] == "accepted") > gt_acc_map[pid]
            ]
            under = [
                pid
                for pid in proposal_ids
                if sum(1 for it in assigned[pid] if it["status"] == "accepted") < gt_acc_map[pid]
            ]
            if not over or not under:
                break
            best_move: tuple[float, int, int, dict[str, Any]] | None = None
            for src in over:
                for it in assigned[src]:
                    if it["status"] != "accepted":
                        continue
                    src_sc = score_item_for_csi800_slot(it, src, slot_by_pid[src], pwin)
                    for dst in under:
                        dst_sc = score_item_for_csi800_slot(it, dst, slot_by_pid[dst], pwin)
                        if dst_sc <= -1e8:
                            continue
                        gain = dst_sc - src_sc
                        if best_move is None or gain > best_move[0]:
                            best_move = (gain, src, dst, it)
            if best_move is None:
                break
            _, src_pid, dst_pid, moved_it = best_move
            assigned[src_pid].remove(moved_it)
            assigned[dst_pid].append(moved_it)

    per_prop: dict[str, Any] = {}
    all_exact = True
    for pid in proposal_ids:
        gt = int(proposals[pid]["job_progress"]["accepted_count"])
        obs = sum(1 for it in assigned[pid] if it["status"] == "accepted")
        exact = obs == gt
        all_exact = all_exact and exact
        per_prop[str(pid)] = {
            "slot": slot_by_pid[pid],
            "observed_accepted": obs,
            "ground_truth_accepted": gt,
            "exact": exact,
            "observed_total_items": len(assigned[pid]),
            "generated_candidates": proposals[pid]["job_progress"]["generated_candidates"],
        }

    return assigned, {
        "method": (
            "direct_proposal_or_job_id_lock + round_batch_timestamp_clustering + active_window "
            "+ finished_at_lock + csi800_slot_signature + watch_timeline_deltas"
        ),
        "direct_locked_items": direct_locked,
        "heuristic_attributed_items": len(untagged),
        "all_routes_accepted_count_exact": all_exact,
        "per_proposal_closure": per_prop,
    }


# ---------------------------------------------------------------------------
# Phase 2 Pure Helpers (3-Leg Partition, Pure-Arena 5 Whitelist, Overlap)
# ---------------------------------------------------------------------------


def partition_arena5_accepted_into_3_legs(
    accepted_rows: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Partition Arena 5 Accepted factors into 3 strictly disjoint family sleeves."""
    legs: dict[str, list[dict[str, Any]]] = {
        "Leg_A_fundamental": [],
        "Leg_B_flow_event": [],
        "Leg_C_intraday": [],
    }
    unassigned: list[int] = []
    for row in sorted(accepted_rows, key=lambda r: int(r["id"])):
        if row.get("status") != "accepted":
            raise ValueError(f"Non-accepted factor id={row.get('id')} passed into 3-leg partition")
        gs = set(row.get("groups") or row.get("field_groups") or [])
        if "fundamental" in gs:
            legs["Leg_A_fundamental"].append(row)
        elif gs & {"flow_margin", "event", "benchmark"}:
            legs["Leg_B_flow_event"].append(row)
        elif "intraday" in gs:
            legs["Leg_C_intraday"].append(row)
        else:
            unassigned.append(int(row["id"]))

    if unassigned:
        raise ValueError(f"Accepted factors did not match Leg A/B/C family rules: {unassigned}")

    seen: set[int] = set()
    for leg_name, rows in legs.items():
        ids = {int(r["id"]) for r in rows}
        overlap = seen & ids
        if overlap:
            raise AssertionError(f"Cross-leg overlap detected in {leg_name}: {sorted(overlap)}")
        seen |= ids
    return legs


def build_arena5_whitelist_spec(include_ids: list[int]) -> dict[str, Any]:
    """Build PR #272 + PR #255 pure Arena 5 whitelist factor-set spec (no rt_cost / neutralize)."""
    uniq_ids = sorted({int(fid) for fid in include_ids})
    if not uniq_ids:
        raise ValueError("include_ids must be non-empty for pure Arena 5 factor-set spec")
    spec: dict[str, Any] = {
        "accepted_only": True,
        "exact_orthogonal": True,
        "exclude_sources": ["manual"],
        "exclude_field_groups": list(REQUIRED_EXCLUDED_GROUPS),
        "max_discovery_end_date": IN_SAMPLE_CUTOFF,
        "min_ir": 999.0,
        "include_ids": uniq_ids,
        "max_factors": max(20, len(uniq_ids)),
        "sort_by": "net_top5_excess_5d",
        "rolling": {
            "auto_import_global": True,
            "eval_horizon": 5,
            "head_quantile": 0.05,
            "window_bars": 484,
            "step_bars": 242,
            "max_replacements": 8,
            "watermark_mode": "segment_end",
        },
    }
    assert "round_trip_cost_bps" not in spec
    assert "neutralize" not in spec
    return spec


def verify_factor_set_arena5_purity(
    fs_show_json: dict[str, Any],
    expected_arena5_acc_ids: set[int],
) -> dict[str, Any]:
    """Hard-assert 100% Arena 5 Accepted purity and PR #255 null cost/neutralize contracts."""
    if fs_show_json.get("round_trip_cost_bps") is not None:
        raise AssertionError(
            f"PR #255 violation: FS#{fs_show_json.get('id')} has round_trip_cost_bps={fs_show_json.get('round_trip_cost_bps')!r}"
        )
    if fs_show_json.get("neutralize") is not None:
        raise AssertionError(
            f"PR #255 violation: FS#{fs_show_json.get('id')} has neutralize={fs_show_json.get('neutralize')!r}"
        )
    member_ids = [int(x) for x in (fs_show_json.get("factor_ids") or [])]
    contaminated = sorted(set(member_ids) - expected_arena5_acc_ids)
    if contaminated:
        raise AssertionError(
            f"Purity violation: FS#{fs_show_json.get('id')} admitted non-Arena-5/non-accepted IDs: {contaminated}"
        )
    missing = sorted(expected_arena5_acc_ids - set(member_ids))
    return {
        "factor_set_id": fs_show_json.get("id"),
        "factor_set_name": fs_show_json.get("name"),
        "status": fs_show_json.get("status"),
        "member_count": len(member_ids),
        "member_ids": sorted(member_ids),
        "missing_from_study24": missing,
        "contaminated_ids": contaminated,
        "round_trip_cost_bps": fs_show_json.get("round_trip_cost_bps"),
        "neutralize": fs_show_json.get("neutralize"),
        "pure_arena5_accepted": len(contaminated) == 0,
    }


def partition_arena5_all_ex_ante(
    meta_rows: list[dict[str, Any]],
) -> dict[str, list[int]]:
    """Pure ex-ante metadata/AST partition of ALL compliant Arena 5 factors (ZERO eval access).

    Rules (mutually exclusive & collectively exhaustive):
    - `fund` (`Parent A`): `"fundamental" in field_groups`
    - `intraday` (`Parent C`): `"fundamental" not in field_groups` and `"intraday" in field_groups`
    - `flow_event` (`Parent B`): all remaining non-`fundamental`, non-`intraday` factors
    - `all` (`Parent All`): `sorted(A | B | C)`
    """
    parent_a: list[int] = []
    parent_b: list[int] = []
    parent_c: list[int] = []
    seen_ids: set[int] = set()

    for row in sorted(meta_rows, key=lambda r: int(r["id"])):
        fid = int(row["id"])
        if fid in seen_ids:
            continue
        seen_ids.add(fid)

        src = str(row.get("source") or "")
        if src == "manual":
            raise ValueError(f"Ex-ante purity violation: manual factor id={fid}")
        end_dt = str(row.get("discovery_end_date") or "")
        if not end_dt or end_dt > IN_SAMPLE_CUTOFF:
            raise ValueError(
                f"Blind-state violation: factor id={fid} discovery_end_date={end_dt!r} > {IN_SAMPLE_CUTOFF!r}"
            )
        aids = list(row.get("arena_ids") or [])
        if aids != [OFFICIAL_ARENA_ID]:
            raise ValueError(f"Non-exclusive Arena 5 factor id={fid}: arena_ids={aids}")
        gs = set(row.get("field_groups") or row.get("groups") or [])
        bad_gs = gs & set(REQUIRED_EXCLUDED_GROUPS)
        if bad_gs:
            raise ValueError(f"Forbidden field group(s) {sorted(bad_gs)} on factor id={fid}")

        if "fundamental" in gs:
            parent_a.append(fid)
        elif "intraday" in gs:
            parent_c.append(fid)
        else:
            parent_b.append(fid)

    sa, sb, sc = set(parent_a), set(parent_b), set(parent_c)
    assert not (sa & sb), f"A & B overlap: {sorted(sa & sb)}"
    assert not (sa & sc), f"A & C overlap: {sorted(sa & sc)}"
    assert not (sb & sc), f"B & C overlap: {sorted(sb & sc)}"
    all_ids = sorted(sa | sb | sc)
    assert len(all_ids) == len(parent_a) + len(parent_b) + len(parent_c)
    return {
        "fund": sorted(parent_a),
        "flow_event": sorted(parent_b),
        "intraday": sorted(parent_c),
        "all": all_ids,
    }


def build_arena5_causal5d_spec(parent_set_id: int, max_factors: int) -> dict[str, Any]:
    """Build strict zero-lookahead 2-year rolling 5d causal factor-set spec (Phase 2B)."""
    if int(parent_set_id) <= 0:
        raise ValueError(f"Invalid parent_set_id: {parent_set_id!r}")
    if int(max_factors) <= 0:
        raise ValueError(f"Invalid max_factors: {max_factors!r}")
    spec: dict[str, Any] = {
        "parent_set_id": int(parent_set_id),
        "accepted_only": False,
        "exact_orthogonal": True,
        "exclude_sources": ["manual"],
        "exclude_field_groups": list(REQUIRED_EXCLUDED_GROUPS),
        "max_discovery_end_date": IN_SAMPLE_CUTOFF,
        "include_ids": [],
        "sort_by": "net_top5_excess5d",
        "min_coverage": 0.75,
        "max_tie_ratio": 0.20,
        "max_abs_rank_corr": 0.55,
        "min_net_top5_excess_5d": 0.001,
        "min_top5_ir_5d": 0.40,
        "min_corr_vol": -0.25,
        "max_corr_vol": 0.25,
        "max_abs_corr_vol": 0.25,
        "max_two_sided_turnover": 0.20,
        "max_factors": int(max_factors),
        "rolling": {
            "auto_import_global": False,
            "window_bars": 484,
            "step_bars": 242,
            "eval_horizon": 5,
            "head_quantile": 0.05,
            "max_replacements": 8,
            "watermark_mode": "segment_end",
        },
    }
    assert "round_trip_cost_bps" not in spec
    assert "neutralize" not in spec
    assert spec["include_ids"] == []
    assert spec["rolling"]["auto_import_global"] is False
    return spec


def verify_causal5d_factor_set(
    fs_show_json: dict[str, Any],
    expected_parent_ids: set[int],
) -> dict[str, Any]:
    """Hard-assert Phase 2B purity, PR #255 null cost/neutralize, and 0/8 causal violations."""
    if fs_show_json.get("round_trip_cost_bps") is not None:
        raise AssertionError(
            f"PR #255 violation: FS#{fs_show_json.get('id')} has round_trip_cost_bps={fs_show_json.get('round_trip_cost_bps')!r}"
        )
    if fs_show_json.get("neutralize") is not None:
        raise AssertionError(
            f"PR #255 violation: FS#{fs_show_json.get('id')} has neutralize={fs_show_json.get('neutralize')!r}"
        )

    member_ids = sorted({int(x) for x in (fs_show_json.get("factor_ids") or [])})
    contaminated = sorted(set(member_ids) - expected_parent_ids)
    if contaminated:
        raise AssertionError(
            f"Purity violation: FS#{fs_show_json.get('id')} admitted non-parent IDs: {contaminated}"
        )

    slices = fs_show_json.get("slices") or []
    causal_violations: list[dict[str, Any]] = []
    slice_contaminated: list[dict[str, Any]] = []
    slice_fill_summary: list[dict[str, Any]] = []
    for sl in slices:
        seq = sl.get("slice_seq")
        w_end = str(sl.get("window_end") or "")
        eff = str(sl.get("effective_date") or "")
        if not w_end or not eff or w_end >= eff:
            causal_violations.append({"slice_seq": seq, "window_end": w_end, "effective_date": eff})
        sl_fids = [int(x) for x in (sl.get("factor_ids") or [])]
        bad_sl = sorted(set(sl_fids) - expected_parent_ids)
        if bad_sl:
            slice_contaminated.append({"slice_seq": seq, "contaminated_ids": bad_sl})
        slice_fill_summary.append(
            {
                "slice_seq": seq,
                "effective_date": eff,
                "window_start": sl.get("window_start"),
                "window_end": w_end,
                "count": len(sl_fids),
                "replaced_count": sl.get("replaced_count"),
                "jaccard_prev": sl.get("jaccard_prev"),
            }
        )

    if causal_violations:
        raise AssertionError(
            f"Causal violation in FS#{fs_show_json.get('id')}: {causal_violations}"
        )
    if slice_contaminated:
        raise AssertionError(
            f"Slice contamination in FS#{fs_show_json.get('id')}: {slice_contaminated}"
        )

    return {
        "factor_set_id": fs_show_json.get("id"),
        "factor_set_name": fs_show_json.get("name"),
        "parent_set_id": fs_show_json.get("parent_set_id"),
        "status": fs_show_json.get("status"),
        "slice_count": len(slices),
        "member_count": len(member_ids),
        "member_ids": member_ids,
        "contaminated_ids": contaminated,
        "causal_violation_count": len(causal_violations),
        "round_trip_cost_bps": fs_show_json.get("round_trip_cost_bps"),
        "neutralize": fs_show_json.get("neutralize"),
        "slices": slice_fill_summary,
        "pure_and_causal": True,
    }


def apply_fc3322_quadratic_calibration(
    tail250_cos: float,
    quad_coeffs: tuple[float, float, float] | None = None,
) -> float:
    """Apply `fc_3322` quadratic calibration `c2 * x^2 + c1 * x + c0`, clamped to `[-1, 1]`."""
    coeffs = quad_coeffs if quad_coeffs is not None else FC3322_QUAD_COEFFS
    if coeffs is None:
        raise ValueError("fc_3322 quadratic calibration coefficients (c2, c1, c0) are required")
    c2, c1, c0 = coeffs
    x = float(tail250_cos)
    y = c2 * x * x + c1 * x + c0
    return max(-1.0, min(1.0, y))


def compute_tail250_overlap_and_calibrated_spearman(
    records_a: list[dict[str, Any]],
    records_b: list[dict[str, Any]],
    *,
    quad_coeffs: tuple[float, float, float] | None = None,
    tail_cos_mode: str = FC3322_TAIL_COS_MODE,
    top_k: int = 200,
    tail_k: int = 250,
) -> dict[str, Any]:
    """Compute Top-200 overlap/Jaccard, exact Tail250_cos, and fc_3322-calibrated Spearman.

    Expects rows with keys `date`, `symbol` (or `code` / `ts_code`), and `score`.
    In exact `signed_indicator` mode (matching `fc_3322` fit, `MAE = 0.0140`):
    within each date, rank score descending (`method="ordinal"`, 1-indexed `r_desc`),
    assign `+1.0` if `r_desc <= tail_k` else `-1.0`, inner-join on `(date, sym)`,
    sum `sa * sb` (filled with `0.0` on common dates with empty intersection), and
    average `dot / (2.0 * tail_k)` across `common_dates`.
    Enforces strict blind-state cutoff `max(date) <= "2024-12-31"`.
    """
    if tail_cos_mode not in {"score", "signed_indicator"}:
        raise ValueError(f"Unsupported tail_cos_mode: {tail_cos_mode!r}")

    def _index_by_date(rows: list[dict[str, Any]]) -> dict[str, list[tuple[str, float]]]:
        by_date: dict[str, list[tuple[str, float]]] = defaultdict(list)
        for r in rows:
            dt = str(r.get("date") or r.get("trade_date") or "")[:10]
            if not dt:
                continue
            if dt > IN_SAMPLE_CUTOFF:
                raise ValueError(
                    f"Blind-state guard violation in export-scores: date={dt!r} > {IN_SAMPLE_CUTOFF!r}"
                )
            sym = str(
                r.get("security_id") or r.get("symbol") or r.get("code") or r.get("ts_code") or ""
            )
            if not sym:
                continue
            sc = r.get("score")
            if sc is None or (isinstance(sc, float) and not math.isfinite(sc)):
                continue
            by_date[dt].append((sym, float(sc)))
        return by_date

    idx_a = _index_by_date(records_a)
    idx_b = _index_by_date(records_b)
    common_dates = sorted(set(idx_a) & set(idx_b))
    if not common_dates:
        raise ValueError("No overlapping in-sample dates between score exports")

    jaccards: list[float] = []
    overlaps: list[float] = []
    tail_cos_vals: list[float] = []

    for dt in common_dates:
        ord_a = sorted(idx_a[dt], key=lambda kv: (-kv[1], kv[0]))
        ord_b = sorted(idx_b[dt], key=lambda kv: (-kv[1], kv[0]))

        top_a = {sym for sym, _ in ord_a[:top_k]}
        top_b = {sym for sym, _ in ord_b[:top_k]}
        union_len = len(top_a | top_b)
        inter_len = len(top_a & top_b)
        jaccards.append(inter_len / union_len if union_len > 0 else 0.0)
        overlaps.append(inter_len / float(top_k) if top_k > 0 else 0.0)

        if tail_cos_mode == "signed_indicator":
            # Ordinal 1-indexed descending rank: +1.0 if r_desc <= tail_k else -1.0
            va = {sym: (1.0 if i < tail_k else -1.0) for i, (sym, _) in enumerate(ord_a)}
            vb = {sym: (1.0 if i < tail_k else -1.0) for i, (sym, _) in enumerate(ord_b)}
            common_syms = set(va) & set(vb)
            dot = sum(va[sym] * vb[sym] for sym in common_syms)
            tail_cos_vals.append(dot / (2.0 * float(tail_k)) if tail_k > 0 else 0.0)
        else:
            ma = sum(v for _, v in ord_a) / len(ord_a)
            mb = sum(v for _, v in ord_b) / len(ord_b)
            va = {sym: val - ma for sym, val in ord_a}
            vb = {sym: val - mb for sym, val in ord_b}
            keys = set(va) | set(vb)
            dot = sum(va.get(k, 0.0) * vb.get(k, 0.0) for k in keys)
            na = math.sqrt(sum(v * v for v in va.values()))
            nb = math.sqrt(sum(v * v for v in vb.values()))
            if na > 0.0 and nb > 0.0:
                tail_cos_vals.append(dot / (na * nb))

    mean_jaccard = sum(jaccards) / len(jaccards)
    mean_overlap = sum(overlaps) / len(overlaps)
    mean_cos = sum(tail_cos_vals) / len(tail_cos_vals) if tail_cos_vals else 0.0
    coeffs = quad_coeffs if quad_coeffs is not None else FC3322_QUAD_COEFFS
    rho_cal = apply_fc3322_quadratic_calibration(mean_cos, coeffs) if coeffs is not None else None

    return {
        "common_dates": len(common_dates),
        "start_date": common_dates[0],
        "end_date": common_dates[-1],
        "top_k": top_k,
        "tail_k": tail_k,
        "tail_cos_mode": tail_cos_mode,
        "top200_overlap_mean": round(mean_overlap, 6),
        "top200_jaccard_mean": round(mean_jaccard, 6),
        "tail250_cos_mean": round(mean_cos, 6),
        "calibrated_spearman": round(rho_cal, 6) if rho_cal is not None else None,
        "quad_coeffs": list(coeffs) if coeffs is not None else None,
    }


def compute_parquet_pair_overlap(
    path_a: Path,
    path_b: Path,
    *,
    tail_k: int = 250,
    top_k: int = 200,
    quad_coeffs: tuple[float, float, float] = FC3322_QUAD_COEFFS,
) -> dict[str, Any]:
    """Vectorized Parquet overlap & exact fc_3322 quadratic calibration (`MAE = 0.0140`).

    Strictly enforces `max(date) <= "2024-12-31"` on both Parquet inputs.
    """
    import pandas as pd

    def _load(p: Path) -> pd.DataFrame:
        df = pd.read_parquet(p)
        date_col = "date" if "date" in df.columns else "trade_date"
        sym_col = next((c for c in ("security_id", "symbol", "code", "ts_code") if c in df.columns), None)
        if sym_col is None or "score" not in df.columns:
            raise ValueError(f"Unexpected export-scores parquet schema in {p}: {list(df.columns)}")
        out = pd.DataFrame(
            {
                "date": df[date_col].astype(str).str.slice(0, 10),
                "sym": df[sym_col].astype(str),
                "score": pd.to_numeric(df["score"], errors="coerce"),
            }
        ).dropna(subset=["score"])
        max_dt = str(out["date"].max()) if len(out) else ""
        if max_dt > IN_SAMPLE_CUTOFF:
            raise ValueError(
                f"Blind-state guard violation in {p}: max date={max_dt!r} > {IN_SAMPLE_CUTOFF!r}"
            )
        # Deterministic ordinal 1-indexed descending rank inside each date
        out = out.sort_values(["date", "score", "sym"], ascending=[True, False, True])
        out["r_desc"] = out.groupby("date").cumcount() + 1
        out["sgn"] = 1.0
        out.loc[out["r_desc"] > tail_k, "sgn"] = -1.0
        return out[["date", "sym", "r_desc", "sgn"]]

    da = _load(path_a)
    db = _load(path_b)
    dates_a = set(da["date"].unique())
    dates_b = set(db["date"].unique())
    common_dates = sorted(dates_a & dates_b)
    if not common_dates:
        raise ValueError(f"No overlapping in-sample dates between {path_a} and {path_b}")

    da_c = da[da["date"].isin(common_dates)]
    db_c = db[db["date"].isin(common_dates)]
    base_idx = pd.Index(common_dates, name="date")

    # Exact Tail250_cos: inner-join on (date, sym), sum(sa * sb), left-join onto common_dates with 0.0 fill
    merged_tail = da_c[["date", "sym", "sgn"]].merge(
        db_c[["date", "sym", "sgn"]],
        on=["date", "sym"],
        how="inner",
        suffixes=("_a", "_b"),
    )
    daily_dot = (
        (merged_tail["sgn_a"] * merged_tail["sgn_b"])
        .groupby(merged_tail["date"])
        .sum()
        .reindex(base_idx, fill_value=0.0)
    )
    mean_cos = float((daily_dot / (2.0 * float(tail_k))).mean())

    # Top-200 overlap & Jaccard across common dates
    ta = da_c[da_c["r_desc"] <= top_k][["date", "sym"]]
    tb = db_c[db_c["r_desc"] <= top_k][["date", "sym"]]
    merged_top = ta.merge(tb, on=["date", "sym"], how="inner")
    inter = merged_top.groupby("date").size().reindex(base_idx, fill_value=0)
    cnt_a = ta.groupby("date").size().reindex(base_idx, fill_value=0)
    cnt_b = tb.groupby("date").size().reindex(base_idx, fill_value=0)
    union = cnt_a + cnt_b - inter
    mean_overlap = float((inter / float(top_k)).mean())
    mean_jaccard = float((inter / union.where(union > 0, 1)).mean())

    rho_cal = apply_fc3322_quadratic_calibration(mean_cos, quad_coeffs)
    return {
        "common_dates": len(common_dates),
        "start_date": common_dates[0],
        "end_date": common_dates[-1],
        "top_k": top_k,
        "tail_k": tail_k,
        "tail_cos_mode": "signed_indicator",
        "top200_overlap_mean": round(mean_overlap, 6),
        "top200_jaccard_mean": round(mean_jaccard, 6),
        "tail250_cos_mean": round(mean_cos, 6),
        "calibrated_spearman": round(rho_cal, 6),
        "quad_coeffs": list(quad_coeffs),
    }


# ---------------------------------------------------------------------------
# Arena 1-Safe Yearly Breakdown Fetch (temp dir, arena_ids == [5] enforced)
# ---------------------------------------------------------------------------


def fetch_arena5_yearly_breakdown(factor_id: int, arena_ids: list[int]) -> dict[str, Any] | None:
    """Safely fetch Arena 5 factor `yearly_breakdown` from a temp dir without `.qsuite.toml`.

    CRITICAL BLIND GUARD: refuses ANY factor whose `arena_ids` contains `1` or is not `[5]`.
    """
    if 1 in arena_ids:
        raise RuntimeError(f"Arena 1 blind guard blocked factor show for id={factor_id}, arena_ids={arena_ids}")
    if arena_ids != [OFFICIAL_ARENA_ID]:
        raise RuntimeError(f"Refused non-exclusive Arena 5 factor show for id={factor_id}, arena_ids={arena_ids}")
    proc = subprocess.run(
        ["qsuite", "factor", "show", str(factor_id), "--json"],
        cwd=tempfile.gettempdir(),
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    evals_list = payload.get("evals") or []
    ev0 = next(
        (
            e
            for e in evals_list
            if e.get("universe") == OFFICIAL_UNIVERSE
            and e.get("start_date") == "2018-01-02"
            and e.get("end_date") == IN_SAMPLE_CUTOFF
        ),
        None,
    )
    if ev0 is None:
        ev0 = evals_list[0] if evals_list else (payload.get("eval") or {})
    if str(ev0.get("end_date") or "") > IN_SAMPLE_CUTOFF:
        raise RuntimeError(f"Blind-state guard: factor {factor_id} end_date={ev0.get('end_date')!r} > {IN_SAMPLE_CUTOFF}")
    yearly = (ev0.get("detail") or {}).get("yearly_breakdown") or []
    by_year: dict[int, dict[str, Any]] = {}
    for row in yearly:
        yr = row.get("year")
        if yr is not None:
            by_year[int(yr)] = {
                "ann_excess_return": row.get("ann_excess_return"),
                "ir": row.get("ir"),
                "max_drawdown": row.get("max_drawdown"),
                "margin_bps": row.get("margin_bps"),
                "two_sided_turnover": row.get("two_sided_turnover"),
            }
    y22 = by_year.get(2022) or {}
    y24 = by_year.get(2024) or {}
    pos_years = sum(1 for v in by_year.values() if (v.get("ann_excess_return") or 0.0) > 0.0)
    return {
        "years_count": len(by_year),
        "positive_years": pos_years,
        "y2022_excess": y22.get("ann_excess_return"),
        "y2022_ir": y22.get("ir"),
        "y2022_max_dd": y22.get("max_drawdown"),
        "y2024_excess": y24.get("ann_excess_return"),
        "y2024_max_dd": y24.get("max_drawdown"),
        "by_year": {str(k): v for k, v in sorted(by_year.items())},
    }


# ---------------------------------------------------------------------------
# Watch Mode & Live Bundle Fetch
# ---------------------------------------------------------------------------


def watch_proposals(
    proposal_ids: list[int],
    poll_seconds: int,
    timeout_minutes: int,
    timeline_path: Path,
) -> int:
    """Poll target CSI 800 Wave 1 proposals until all reach terminal status."""
    timeline_path.parent.mkdir(parents=True, exist_ok=True)
    start_ts = time.monotonic()
    max_wait_secs = timeout_minutes * 60
    target_set = set(proposal_ids)

    while True:
        now_utc = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            all_props = run_cli_json(["llm-mine", "list"])
            props = sorted([p for p in all_props if p.get("id") in target_set], key=lambda x: x["id"])
        except Exception as exc:  # noqa: BLE001
            print(f"[{now_utc}] poll error: {exc}", flush=True)
            time.sleep(poll_seconds)
            continue

        snap_rows = []
        done_count = 0
        for p in props:
            jp = p.get("job_progress") or {}
            st = jp.get("job_status")
            if st in TERMINAL_STATUSES:
                done_count += 1
            snap_rows.append(
                {
                    "id": p["id"],
                    "job_id": p.get("job_id"),
                    "slot": resolve_csi800_slot(p),
                    "title": p.get("title"),
                    "job_status": st,
                    "rounds_completed": jp.get("rounds_completed"),
                    "max_rounds": p.get("max_rounds"),
                    "generated_candidates": jp.get("generated_candidates"),
                    "max_candidates": p.get("max_candidates"),
                    "accepted_count": jp.get("accepted_count"),
                    "stop_reason": jp.get("stop_reason"),
                    "started_at": jp.get("started_at"),
                    "finished_at": jp.get("finished_at"),
                }
            )

        rec = {
            "observed_at_utc": now_utc,
            "target_count": len(proposal_ids),
            "done_count": done_count,
            "proposals": snap_rows,
        }
        with timeline_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

        brief = " | ".join(
            f"{r['slot']}(p{r['id']}):{r['job_status']}({r['rounds_completed']}/{r['max_rounds']},"
            f"g={r['generated_candidates']},a={r['accepted_count']})"
            for r in snap_rows
        )
        print(f"[{now_utc}] done={done_count}/{len(proposal_ids)} | {brief}", flush=True)

        if done_count == len(proposal_ids):
            print("ALL_CSI800_W1_TERMINAL_JSON=" + json.dumps(rec, ensure_ascii=False), flush=True)
            return 0
        if time.monotonic() - start_ts >= max_wait_secs:
            print("TIMEOUT_REACHED_JSON=" + json.dumps(rec, ensure_ascii=False), flush=True)
            return 2
        time.sleep(poll_seconds)


def _fetch_live_bundle(
    proposal_ids: list[int],
    wave5r2_max_expr_id: int,
    prerun: dict[str, Any],
) -> dict[str, Any]:
    queries: dict[str, list[str]] = {
        "caps": ["capabilities"],
        "whoami": ["auth", "whoami"],
        "study24": ["study", "show", "24"],
        "arena5_show": ["mining-arena", "show", str(OFFICIAL_ARENA_ID)],
        "arenas_list": ["mining-arena", "list"],
        "wm_all": [
            "factor", "list", "--market", "cn_a",
            "--max-discovery-end-date", IN_SAMPLE_CUTOFF, "--exclude-source", "manual", "--limit", "1",
        ],
        "wm_expr": [
            "factor", "list", "--market", "cn_a", "--kind", "expr",
            "--max-discovery-end-date", IN_SAMPLE_CUTOFF, "--exclude-source", "manual", "--limit", "1",
        ],
        "nm_all": ["factor", "list", "--market", "cn_a", "--exclude-source", "manual", "--limit", "1"],
        "nm_expr": ["factor", "list", "--market", "cn_a", "--kind", "expr", "--exclude-source", "manual", "--limit", "1"],
        "all_all": ["factor", "list", "--market", "cn_a", "--limit", "1"],
        "all_expr": ["factor", "list", "--market", "cn_a", "--kind", "expr", "--limit", "1"],
        "latest_all": ["factor", "list", "--market", "cn_a", "--sort", "id", "--order", "desc", "--limit", "10"],
        "a1_all": ["factor", "list", "--arena", "1", "--limit", "1"],
        "a1_expr": ["factor", "list", "--arena", "1", "--kind", "expr", "--limit", "1"],
        "a2_all": ["factor", "list", "--arena", "2", "--limit", "1"],
        "a2_expr": ["factor", "list", "--arena", "2", "--kind", "expr", "--limit", "1"],
        "a3_all": ["factor", "list", "--arena", "3", "--limit", "1"],
        "a3_expr": ["factor", "list", "--arena", "3", "--kind", "expr", "--limit", "1"],
        "a4_all": ["factor", "list", "--arena", "4", "--limit", "1"],
        "a4_expr": ["factor", "list", "--arena", "4", "--kind", "expr", "--limit", "1"],
        "a5_expr": ["factor", "list", "--arena", str(OFFICIAL_ARENA_ID), "--kind", "expr", "--limit", "1"],
    }
    for pid in proposal_ids:
        queries[f"p{pid}"] = ["llm-mine", "show", str(pid)]

    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = {k: ex.submit(run_cli_json, v) for k, v in queries.items()}
        res = {k: f.result() for k, f in futs.items()}

    task_meta: dict[int, dict[str, Any]] = {}
    tids = {pid: res[f"p{pid}"].get("task_id") or res[f"p{pid}"].get("job_id") for pid in proposal_ids}
    with ThreadPoolExecutor(max_workers=8) as ex:
        tfuts = {pid: ex.submit(run_cli_json, ["tasks", "show", str(tid)]) for pid, tid in tids.items() if tid is not None}
        for pid, fut in tfuts.items():
            try:
                task_meta[pid] = fut.result()
            except Exception:  # noqa: BLE001
                task_meta[pid] = {}

    with ThreadPoolExecutor(max_workers=4) as ex:
        fut_a5_factors = ex.submit(fetch_paged, ["factor", "list", "--arena", str(OFFICIAL_ARENA_ID), "--sort", "id", "--order", "asc"])
        fut_a5_rejs = ex.submit(fetch_paged, ["mining-arena", "rejections", str(OFFICIAL_ARENA_ID)])
        fut_new_expr = ex.submit(fetch_new_expr_factors_meta, wave5r2_max_expr_id)
        fut_sentinels = ex.submit(fetch_sentinel_metadata, prerun["arena1_only_watermark_sentinels"])
        arena5_factors_raw = fut_a5_factors.result()
        arena5_rejections = fut_a5_rejs.result()
        new_expr_meta_raw, latest_5_expr = fut_new_expr.result()
        sentinels_post = fut_sentinels.result()

    return {
        "res": res,
        "proposals": {pid: res[f"p{pid}"] for pid in proposal_ids},
        "task_meta": task_meta,
        "arena5_factors_raw": arena5_factors_raw,
        "arena5_rejections": arena5_rejections,
        "new_expr_meta_raw": new_expr_meta_raw,
        "latest_5_expr": latest_5_expr,
        "sentinels_post": sentinels_post,
    }


# ---------------------------------------------------------------------------
# Core Audit Engine (Live & Offline Dry-Run Fixture)
# ---------------------------------------------------------------------------


def _summarize_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    acc = [r for r in rows if r["status"] == "accepted"]
    return {
        "evaluated_count": len(rows),
        "accepted_count": len(acc),
        "accepted_rate_of_evaluated": _safe_rate(len(acc), len(rows)),
        "auto_flip_count": sum(1 for r in rows if r["auto_negated"]),
        "auto_flip_rate": _safe_rate(sum(1 for r in rows if r["auto_negated"]), len(rows)),
        "corr_vol": stats_block([r["corr_vol"] for r in rows]),
        "corr_size": stats_block([r["corr_size"] for r in rows]),
        "corr_liq": stats_block([r["corr_liq"] for r in rows]),
        "two_sided_turnover": stats_block([r["two_sided_turnover"] for r in rows]),
        "rank_autocorr_1d": stats_block([r["rank_autocorr_1d"] for r in rows]),
        "rank_ic_1d": stats_block([r["rank_ic_1d"] for r in rows]),
        "rank_ic_5d": stats_block([r["rank_ic_5d"] for r in rows]),
        "rank_ic_ir_5d": stats_block([r["rank_ic_ir_5d"] for r in rows]),
        "margin_bps": stats_block([r["margin_bps"] for r in rows]),
        "ir": stats_block([r["ir"] for r in rows]),
        "fitness": stats_block([r["fitness"] for r in rows]),
        "top5_ann_excess_5d": stats_block([r["top5_ann_excess_5d"] for r in rows]),
        "top10_ann_excess_5d": stats_block([r["top10_ann_excess_5d"] for r in rows]),
    }


def _make_factor_row(
    it: dict[str, Any],
    proposal_id: int,
    job_id: int | None,
    slot: str,
    arena5_ids: set[int],
) -> dict[str, Any]:
    ev = it["eval"]
    dup_info = parse_dup_status_note(it.get("status_note"))
    dup_anchor_id = dup_info[0] if dup_info else None
    dup_corr = dup_info[1] if dup_info else None
    metrics = {
        "corr_vol": round(float(ev.get("corr_vol") or 0.0), 4),
        "corr_size": round(float(ev.get("corr_size") or 0.0), 4),
        "corr_liq": round(float(ev.get("corr_liq") or 0.0), 4),
        "two_sided_turnover": round(float(ev.get("two_sided_turnover") or 0.0), 4),
        "rank_autocorr_1d": round(float(ev.get("rank_autocorr_1d") or 0.0), 5),
        "coverage": round(float(ev.get("coverage") if ev.get("coverage") is not None else 0.0), 4),
        "rank_ic_1d": round(float(ev.get("rank_ic_1d") or 0.0), 4),
        "rank_ic_5d": round(float(ev.get("rank_ic_5d") or 0.0), 4),
        "rank_ic_ir_5d": round(float(ev.get("rank_ic_ir_5d") or 0.0), 4),
        "rank_ic_20d": round(float(ev.get("rank_ic_20d") or 0.0), 4),
        "top5_ann_excess_5d": round(float(ev.get("top5_ann_excess_5d") or 0.0), 4),
        "top10_ann_excess_5d": round(float(ev.get("top10_ann_excess_5d") or 0.0), 4),
        "top10_ann_excess_20d": round(float(ev.get("top10_ann_excess_20d") or 0.0), 4),
        "margin_bps": round(float(ev.get("margin_bps") or 0.0), 2),
        "ir": round(float(ev.get("ir") or 0.0), 3),
        "fitness": round(float(ev.get("fitness") or 0.0), 3),
        "monotonicity": round(float(ev.get("monotonicity") or 0.0), 2),
        "max_drawdown": round(float(ev.get("max_drawdown") or 0.0), 4),
        "fee_bps": float(ev.get("fee_bps") or 0.0),
        "end_date": str(ev.get("end_date") or ""),
    }
    row = {
        "slot": slot,
        "leg": CSI800_W1_SLOT_SPECS[slot]["leg"],
        "proposal_id": proposal_id,
        "job_id": job_id,
        "id": it["id"],
        "name": it["name"],
        "status": it["status"],
        "status_note": it.get("status_note"),
        "dup_anchor_id": dup_anchor_id,
        "dup_corr": dup_corr,
        "dup_intra_arena5": bool(dup_anchor_id is not None and dup_anchor_id in arena5_ids),
        "arena_ids": it.get("arena_ids") or [],
        "groups": it["groups"],
        "fields": it["fields"],
        "auto_negated": is_auto_negated(it["expr"]),
        "strict_additive_tail": it["strict_additive_tail"],
        "vol_primary_mechanism": it["vol_compliance"]["primary_mechanism"],
        "terminal_is_14_22_decay": it["f4_lag"]["terminal_is_14_22_decay"],
        "has_post_signal_21_60_ts_mean_violation": it["f4_lag"]["has_post_signal_21_60_ts_mean_violation"],
        "uses_bench_amount": it["antiflip"]["uses_bench_amount"],
        "has_undirected_gross_flow": it["antiflip"]["has_undirected_gross_flow"],
        "has_double_cap_amount_multiplier": it["antiflip"]["has_double_cap_amount_multiplier"],
        "in_golden_035_085": GOLDEN_TO_LOW <= metrics["two_sided_turnover"] <= GOLDEN_TO_HIGH,
        "in_cliff_ge_0_10": metrics["two_sided_turnover"] >= FEE_CLIFF_TO,
        "gate_flags": evaluate_gate_flags(metrics),
        "yearly": it.get("yearly"),
        "description": it["description"],
        "expr_toml": it["expr"],
        **metrics,
    }
    row["is_corr_dedup_rejf"] = is_corr_dedup_rejf(row)
    return row


def run_audit_from_bundle(
    *,
    bundle: dict[str, Any],
    proposal_ids: list[int],
    prerun: dict[str, Any],
    wave5r2_snap: dict[str, Any],
    timeline: list[dict[str, Any]],
    prior_snaps: dict[str, dict[str, Any]],
    write_snapshot_path: Path | None = None,
    fetch_yearly_top_n: int = 0,
    live_mode: bool = False,
) -> dict[str, Any]:
    """Run full Arena 5 Wave 1 audit, 8-stage PR #256 closure, and optional Arena 1-safe yearly enrichment."""
    res = bundle["res"]
    proposals: dict[int, dict[str, Any]] = {int(k): v for k, v in bundle["proposals"].items()}
    task_meta: dict[int, dict[str, Any]] = {int(k): v for k, v in (bundle.get("task_meta") or {}).items()}
    arena5_factors_raw: list[dict[str, Any]] = bundle["arena5_factors_raw"]
    arena5_rejections: list[dict[str, Any]] = bundle["arena5_rejections"]
    new_expr_meta_raw: list[dict[str, Any]] = bundle["new_expr_meta_raw"]
    latest_5_expr: list[dict[str, Any]] = bundle["latest_5_expr"]
    sentinels_post: list[dict[str, Any]] = bundle["sentinels_post"]

    caps = res["caps"]
    whoami = res["whoami"]
    arena5_show = res["arena5_show"]
    study24 = res.get("study24") or {}

    # 1. Verify prior 7-stage baseline locked at 24,999
    w5_rec = wave5r2_snap["watermark_reconciliation"]
    w5_progression = tuple(int(x) for x in w5_rec["seven_stage_progression"])
    wave5r2_wm_expr = int(w5_rec["wave5r2_isolated_compliant_expr"])
    wave5r2_nm_expr = int(w5_rec["post_snapshot_non_manual_expr"])
    wave5r2_max_expr_id = int(wave5r2_snap["id_high_water"]["wave5r2_max_factor_id_expr"])
    prior_7_locked = (
        w5_progression == EXPECTED_PRE_ARENA5_WATERMARKS
        and wave5r2_wm_expr == 24999
        and wave5r2_max_expr_id == WAVE5R2_MAX_FACTOR_ID
    )

    # 2. Global watermark counts (strictly kind == "expr" isolates Study 24 linear combines)
    post_wm_all = int(res["wm_all"]["total"])
    post_wm_expr = int(res["wm_expr"]["total"])
    post_nm_all = int(res["nm_all"]["total"])
    post_nm_expr = int(res["nm_expr"]["total"])
    post_all_all = int(res["all_all"]["total"])
    post_all_expr = int(res["all_expr"]["total"])
    manual_expr_count = post_all_expr - post_nm_expr
    manual_all_count = post_all_all - post_nm_all

    # Blind guard: immediately strip eval/evals from any historical factor (id <= 66236) or Arena 1 factor
    arena5_factors: list[dict[str, Any]] = []
    arena5_ids_set: set[int] = set()
    for it in arena5_factors_raw:
        f = it["factor"]
        fid = int(f["id"])
        aids = list(it.get("arena_ids") or f.get("arena_ids") or [])
        arena5_ids_set.add(fid)
        if fid <= BASELINE_MAX_FACTOR_ID or 1 in aids:
            arena5_factors.append({"factor": f, "arena_ids": aids, "eval": None})
        else:
            arena5_factors.append({"factor": f, "arena_ids": aids, "eval": it.get("eval")})

    arena5_meta_all = [extract_meta(it) for it in arena5_factors]
    arena5_new_meta = [m for m in arena5_meta_all if m["id"] > wave5r2_max_expr_id]
    arena5_rehit = [m for m in arena5_meta_all if m["id"] <= BASELINE_MAX_FACTOR_ID]
    arena5_rehit_w1_5 = [m for m in arena5_meta_all if BASELINE_MAX_FACTOR_ID < m["id"] <= wave5r2_max_expr_id]

    arena5_llm_meta = [m for m in arena5_new_meta if m.get("source") == "llm"]
    arena5_gp_meta = [m for m in arena5_new_meta if m.get("source") == "gp"]
    arena5_other_meta = [m for m in arena5_new_meta if m.get("source") not in VALID_SOURCES]

    # Reconcile any concurrent non-Arena-5 expr factors created after id 70795
    new_expr_sorted = sorted(new_expr_meta_raw, key=lambda m: m["id"])
    new_expr_ids = {int(m["id"]) for m in new_expr_sorted}
    arena5_new_ids = {int(m["id"]) for m in arena5_new_meta}
    concurrent_non_a5_expr = [m for m in new_expr_sorted if int(m["id"]) not in arena5_new_ids]
    concurrent_non_a5_compliant = [
        m for m in concurrent_non_a5_expr if str(m.get("discovery_end_date") or "") <= IN_SAMPLE_CUTOFF and m.get("source") != "manual"
    ]
    a5_new_not_in_global_expr = sorted(arena5_new_ids - new_expr_ids)

    delta_wm_expr_vs_w5 = post_wm_expr - wave5r2_wm_expr
    delta_nm_expr_vs_w5 = post_nm_expr - wave5r2_nm_expr
    all_a5_new_compliant = all(
        m.get("discovery_end_date") == IN_SAMPLE_CUTOFF and m.get("source") in VALID_SOURCES
        for m in arena5_new_meta
    )
    manual_constant_116 = manual_expr_count == EXPECTED_MANUAL_COUNT and manual_all_count == EXPECTED_MANUAL_COUNT
    rehit_zero = len(arena5_rehit) == 0
    rehit_w1_5_zero = len(arena5_rehit_w1_5) == 0
    expected_delta_wm_expr = len(arena5_new_meta) + len(concurrent_non_a5_compliant)
    expected_delta_nm_expr = len(arena5_new_meta) + len(concurrent_non_a5_expr)

    # Note: post_wm_all == post_wm_expr only when no linear combines sit in <= 2024-12-31
    # Check Study 24 linear combines separately via `all_expr - nm_expr` and `all_all - nm_all`
    watermark_closure_exact = (
        prior_7_locked
        and all_a5_new_compliant
        and len(arena5_other_meta) == 0
        and len(a5_new_not_in_global_expr) == 0
        and manual_constant_116
        and rehit_zero
        and delta_wm_expr_vs_w5 == expected_delta_wm_expr
        and delta_nm_expr_vs_w5 == expected_delta_nm_expr
    )

    sentinels_all_intact = len(sentinels_post) == 10 and all(
        s.get("intact") is True and s.get("discovery_end_date") == "2026-12-04" for s in sentinels_post
    )  # whitelist: Arena 1 metadata sentinel

    # Verify Arenas 1..4 unchanged vs Wave 5r2 snapshot
    arenas_live_map = {a["arena"]["id"]: a for a in res["arenas_list"].get("items", [])}
    arena_1234_unchanged: dict[str, bool] = {}
    for w5_a in wave5r2_snap["arenas"]:
        aid = int(w5_a["arena_id"])
        live_a = arenas_live_map[aid]
        arena_1234_unchanged[f"arena_{aid}_unchanged"] = (
            live_a["job_count"] == w5_a["job_count"]
            and live_a["accepted_factor_count"] == w5_a["accepted_factor_count"]
            and live_a["rejected_factor_count"] == w5_a["rejected_factor_count"]
        )

    # Rejection audit on Arena 5
    a5_rejs_llm = [r for r in arena5_rejections if r.get("origin") == "llm"]
    a5_rejs_other = [r for r in arena5_rejections if r.get("origin") != "llm"]
    rej_reasons = Counter(r.get("reason") for r in arena5_rejections)
    rej_failure_tags: Counter[str] = Counter()
    anomaly_errors: list[dict[str, Any]] = []
    for r in arena5_rejections:
        reason = str(r.get("reason") or "")
        sj_raw = str(r.get("summary_json") or "")
        if any(tok in (reason + sj_raw).lower() for tok in ("toocomplex", "stored_equivalent_expr", "parse_error", "runtime_error")):
            anomaly_errors.append({"candidate_id": r.get("candidate_id"), "reason": reason})
        if sj_raw:
            for fl in json.loads(sj_raw).get("failures", []):
                rej_failure_tags[fl] += 1

    seg2_locked = False
    for seg in (study24.get("study") or {}).get("segments") or []:
        if seg.get("seq") == 2:
            seg2_locked = seg.get("unlocked_at") is None  # whitelist: Seg2 LOCKED blind check

    p1_checks = {
        "prior_7_stage_watermarks_locked": prior_7_locked,
        "all_new_arena5_compliant_and_valid_source": all_a5_new_compliant and len(arena5_other_meta) == 0,
        "arena5_new_expr_subset_of_global_expr": len(a5_new_not_in_global_expr) == 0,
        "zero_rehit_historical_le_66236": rehit_zero,
        "zero_rehit_wave1_5_66237_70795": rehit_w1_5_zero,
        "watermark_delta_8stage_closed": watermark_closure_exact,
        "manual_count_constant_116": manual_constant_116,
        "sentinels_10_of_10_intact": sentinels_all_intact,
        "arenas_1_2_3_4_unchanged": all(arena_1234_unchanged.values()),
        "study24_seg2_locked": seg2_locked if study24 else True,
    }
    p2_checks = {
        "zero_toocomplex_or_equivalent_expr_or_crash_errors": len(anomaly_errors) == 0,
        "all_arena5_rejections_valid_reasons": all(
            r.get("reason") in {"quality_failed", "too_correlated"} for r in arena5_rejections
        ),
        "all_arena5_rejections_llm_origin": len(a5_rejs_other) == 0,
    }

    # Metadata-only snapshot (STRICTLY ZERO "eval" AND ZERO "evals" keys anywhere!)
    arenas_snap = []
    for aid in (1, 2, 3, 4, 5):
        live = arenas_live_map[aid]
        a = live["arena"]
        arenas_snap.append(
            {
                "arena_id": aid,
                "name": a["name"],
                "status": a["status"],
                "universe": a.get("universe"),
                "start_date": a["start_date"],
                "end_date": a["end_date"],
                "fee_bps": a["fee_bps"],
                "neutralize": a["neutralize"],
                "benchmark": a["benchmark"],
                "min_margin_bps": a.get("min_margin_bps"),
                "max_two_sided_turnover": a["max_two_sided_turnover"],
                "min_rank_autocorr_1d": a["min_rank_autocorr_1d"],
                "job_count": live["job_count"],
                "active_task_count": live["active_task_count"],
                "is_locked": arena5_show.get("is_locked") if aid == OFFICIAL_ARENA_ID else live.get("is_locked"),
                "accepted_factor_count": live["accepted_factor_count"],
                "rejected_factor_count": live["rejected_factor_count"],
                "factor_list_expr_total": int(res[f"a{aid}_expr"]["total"]),
            }
        )

    slot_by_pid = {pid: resolve_csi800_slot(proposals[pid]) for pid in proposal_ids}
    proposals_meta_snap = []
    for pid in proposal_ids:
        p = proposals[pid]
        jp = p.get("job_progress") or {}
        tm = task_meta.get(pid) or {}
        dur = round(parse_ts(jp["finished_at"]) - parse_ts(jp["started_at"]), 2) if jp.get("finished_at") else None
        proposals_meta_snap.append(
            {
                "slot": slot_by_pid[pid],
                "proposal_id": pid,
                "job_id": p.get("job_id"),
                "title": p.get("title"),
                "mining_arena_id": p.get("mining_arena_id"),
                "approved_model_id": p.get("approved_model_id"),
                "preferred_field_groups": p.get("preferred_field_groups"),
                "max_candidates": p.get("max_candidates"),
                "max_rounds": p.get("max_rounds"),
                "max_two_sided_turnover": p.get("max_two_sided_turnover"),
                "max_total_cost": p.get("max_total_cost"),
                "job_status": jp.get("job_status"),
                "stop_reason": jp.get("stop_reason"),
                "error_message": tm.get("error_message"),
                "rounds_completed": jp.get("rounds_completed"),
                "generated_candidates": jp.get("generated_candidates"),
                "accepted_count": jp.get("accepted_count"),
                "total_core_secs": tm.get("total_core_secs"),
                "started_at": jp.get("started_at"),
                "finished_at": jp.get("finished_at"),
                "duration_seconds": dur,
            }
        )

    latest_all_meta = [extract_meta(it) for it in res["latest_all"].get("items", [])]
    audit_snapshot: dict[str, Any] = {
        "captured_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "purpose": (
            f"CSI 800 Arena 5 Wave 1 (proposals {proposal_ids}) post-run PR #256 8-stage watermark "
            "zero-leakage audit snapshot (strictly metadata-only, ZERO eval or evals keys anywhere)"
        ),
        "baseline_wave5r2_snapshot_path": str(DEFAULT_WAVE5R2_SNAPSHOT),
        "environment": {
            "server_build_id": caps.get("build_id"),
            "server_version": caps.get("server_version"),
            "protocol_version": caps.get("protocol_version"),
            "auth_role": whoami.get("role"),
            "auth_subject": whoami.get("subject") or whoami.get("username"),
        },
        "study24_seg2_locked": seg2_locked,  # whitelist: Seg2 LOCKED blind check
        "csi800_w1_proposals_summary": proposals_meta_snap,
        "watermark_counts": {
            "cn_a_le_2024_12_31_exclude_manual_all": post_wm_all,
            "cn_a_le_2024_12_31_exclude_manual_expr": post_wm_expr,
            "cn_a_exclude_manual_all": post_nm_all,
            "cn_a_exclude_manual_expr": post_nm_expr,
            "cn_a_all_sources_all": post_all_all,
            "cn_a_all_sources_expr": post_all_expr,
        },
        "arenas": arenas_snap,
        "id_high_water": {
            "baseline_max_factor_id_expr": BASELINE_MAX_FACTOR_ID,
            "wave5r2_max_factor_id_expr": wave5r2_max_expr_id,
            "arena5_w1_new_id_range": [
                min(m["id"] for m in arena5_new_meta),
                max(m["id"] for m in arena5_new_meta),
            ]
            if arena5_new_meta
            else [],
            "post_arena5_w1_max_factor_id_all": latest_all_meta[0]["id"] if latest_all_meta else None,
            "post_arena5_w1_max_factor_id_expr": latest_5_expr[0]["id"] if latest_5_expr else None,
            "latest_5_factors_expr": latest_5_expr,
            "new_arena5_expr_count": len(arena5_new_meta),
            "new_arena5_llm_expr_count": len(arena5_llm_meta),
            "new_arena5_gp_expr_count": len(arena5_gp_meta),
            "concurrent_non_arena5_expr_count": len(concurrent_non_a5_expr),
            "concurrent_non_arena5_compliant_expr_count": len(concurrent_non_a5_compliant),
            "concurrent_non_arena5_expr_ids": [m["id"] for m in concurrent_non_a5_expr],
        },
        "rehit_historical_factors_le_66236": arena5_rehit,
        "rehit_wave1_5_factors_66237_70795": arena5_rehit_w1_5,
        "arena1_only_watermark_sentinels_postrun": sentinels_post,
        "arena5_rejections_summary": {
            "total_all": len(arena5_rejections),
            "llm_count": len(a5_rejs_llm),
            "other_origin_count": len(a5_rejs_other),
            "candidate_id_range": [
                min(r["candidate_id"] for r in arena5_rejections),
                max(r["candidate_id"] for r in arena5_rejections),
            ]
            if arena5_rejections
            else [],
            "reasons": dict(rej_reasons),
            "failure_tags": dict(rej_failure_tags.most_common()),
            "anomaly_errors": anomaly_errors,
        },
        "watermark_reconciliation": {
            "baseline_prerun_compliant_expr": 20547,
            "stage2_postpilot_compliant_expr": 20554,
            "wave1_postrun_compliant_expr": 21117,
            "wave2_isolated_compliant_expr": 21981,
            "wave3_isolated_compliant_expr": 22715,
            "wave4_isolated_compliant_expr": 23829,
            "wave5r2_isolated_compliant_expr": wave5r2_wm_expr,
            "arena5_w1_isolated_compliant_expr": wave5r2_wm_expr + len(arena5_new_meta),
            "post_snapshot_compliant_expr": post_wm_expr,
            "eight_stage_progression": [
                *list(EXPECTED_PRE_ARENA5_WATERMARKS),
                wave5r2_wm_expr + len(arena5_new_meta),
            ],
            "delta_compliant_vs_wave5r2": delta_wm_expr_vs_w5,
            "delta_non_manual_expr_vs_wave5r2": delta_nm_expr_vs_w5,
            "arena5_evaluated_expr": len(arena5_new_meta),
            "concurrent_non_arena5_expr": len(concurrent_non_a5_expr),
            "concurrent_non_arena5_compliant_expr": len(concurrent_non_a5_compliant),
            "manual_expr_count": manual_expr_count,
            "manual_all_count": manual_all_count,
            "rehit_historical_count": len(arena5_rehit),
            "rehit_wave1_5_count": len(arena5_rehit_w1_5),
            "expected_delta_compliant_vs_wave5r2": expected_delta_wm_expr,
            "closure_exact": watermark_closure_exact,
        },
        "p1_checks": p1_checks,
        "p2_checks": p2_checks,
    }

    zero_keys_ok = not find_forbidden_keys_recursive(audit_snapshot, FORBIDDEN_SNAPSHOT_KEYS)
    p1_checks["postrun_snapshot_zero_eval_and_evals_keys"] = zero_keys_ok
    audit_snapshot["p1_checks"] = p1_checks
    assert_snapshot_zero_eval_or_evals_keys(audit_snapshot)
    if write_snapshot_path is not None:
        write_snapshot_checked(audit_snapshot, write_snapshot_path)

    # 3. Attribution & 8-Route Scorecard (STRICT source=="llm" & origin=="llm")
    field_to_group = {
        f["name"]: f["field_group"]
        for f in caps.get("factor_dsl", {}).get("builtin_fields", [])
        if "cn_a" in f.get("markets", [])
    }

    a5_items: list[dict[str, Any]] = []
    for it in arena5_factors:
        f = it["factor"]
        fid = int(f["id"])
        if fid <= wave5r2_max_expr_id or f.get("source") != "llm":
            continue
        expr = f.get("expr_toml", "")
        fs, gs = detect_fields_and_groups(expr, field_to_group)
        if not gs and f.get("field_groups"):
            gs = sorted(set(f["field_groups"]))
        a5_items.append(
            {
                "kind": "F",
                "status": f["status"],
                "status_note": f.get("status_note"),
                "id": fid,
                "name": f["name"],
                "created_at": f["created_at"],
                "ts": parse_ts(f["created_at"]),
                "arena_ids": it.get("arena_ids") or [],
                "fields": fs,
                "groups": gs,
                "expr": expr,
                "text": (f.get("description") or "") + " " + f.get("name", ""),
                "description": f.get("description") or "",
                "eval": it.get("eval"),
                "yearly": it.get("yearly"),
                "reason": None,
                "summary_json": None,
                "explicit_proposal_id": it.get("proposal_id") or f.get("proposal_id"),
                "explicit_job_id": it.get("job_id") or f.get("job_id"),
                "vol_compliance": analyze_wave5r2_vol_compliance(expr),
                "t1_t2_primitives": detect_t1_t2_native_primitives(expr),
                "strict_additive_tail": has_strict_additive_cap_vol_tail(expr),
                "antiflip": analyze_wave5r2_antiflip_compliance(expr),
                "f4_lag": analyze_calibrated_f4_lag_structure(expr),
            }
        )

    for r in a5_rejs_llm:
        expr = r.get("expr_toml", "")
        fs, gs = detect_fields_and_groups(expr, field_to_group)
        a5_items.append(
            {
                "kind": "R",
                "status": "arena_rej",
                "status_note": None,
                "id": r["candidate_id"],
                "name": f"cand_{r['candidate_id']}",
                "created_at": r["created_at"],
                "ts": parse_ts(r["created_at"]),
                "arena_ids": [OFFICIAL_ARENA_ID],
                "fields": fs,
                "groups": gs,
                "expr": expr,
                "text": r.get("hypothesis") or "",
                "description": r.get("hypothesis") or "",
                "eval": None,
                "yearly": None,
                "reason": r.get("reason"),
                "summary_json": r.get("summary_json"),
                "explicit_proposal_id": r.get("proposal_id"),
                "explicit_job_id": r.get("job_id"),
                "vol_compliance": analyze_wave5r2_vol_compliance(expr),
                "t1_t2_primitives": detect_t1_t2_native_primitives(expr),
                "strict_additive_tail": has_strict_additive_cap_vol_tail(expr),
                "antiflip": analyze_wave5r2_antiflip_compliance(expr),
                "f4_lag": analyze_calibrated_f4_lag_structure(expr),
            }
        )

    assigned, attr_meta = attribute_csi800_items(a5_items, proposals, proposal_ids, slot_by_pid, timeline)

    # Optionally fetch Arena 1-safe yearly breakdowns for Accepted + top 5d RejF gems
    yearly_map: dict[int, dict[str, Any]] = {}
    if live_mode and fetch_yearly_top_n > 0:
        acc_cands = [
            it for it in a5_items
            if it["kind"] == "F" and it["status"] == "accepted" and it.get("arena_ids") == [OFFICIAL_ARENA_ID]
        ]
        rejf_cands = sorted(
            [
                it for it in a5_items
                if it["kind"] == "F" and it["status"] == "rejected" and it.get("eval") and it.get("arena_ids") == [OFFICIAL_ARENA_ID]
            ],
            key=lambda x: (
                float(x["eval"].get("rank_ic_ir_5d") or 0.0),
                float(x["eval"].get("top5_ann_excess_5d") or 0.0),
            ),
            reverse=True,
        )[:fetch_yearly_top_n]
        targets = {int(it["id"]): it["arena_ids"] for it in acc_cands + rejf_cands}
        with ThreadPoolExecutor(max_workers=8) as ex:
            yfuts = {
                fid: ex.submit(fetch_arena5_yearly_breakdown, fid, aids)
                for fid, aids in targets.items()
            }
            for fid, fut in yfuts.items():
                yearly_map[fid] = fut.result() or {}
        for it in a5_items:
            if it["kind"] == "F" and it["id"] in yearly_map:
                it["yearly"] = yearly_map[it["id"]]

    routes_report: list[dict[str, Any]] = []
    all_acc_rows: list[dict[str, Any]] = []
    all_eval_rows: list[dict[str, Any]] = []
    all_dedup_rejf: list[dict[str, Any]] = []
    all_5d_gems_rejf: list[dict[str, Any]] = []
    all_margin_15_vs_10_rejf: list[dict[str, Any]] = []

    for pid in proposal_ids:
        p = proposals[pid]
        jp = p["job_progress"]
        tm = task_meta.get(pid) or {}
        slot = slot_by_pid[pid]
        spec = CSI800_W1_SLOT_SPECS[slot]
        its = assigned[pid]

        acc = [it for it in its if it["status"] == "accepted"]
        rejf = [it for it in its if it["status"] == "rejected"]
        reja = [it for it in its if it["status"] == "arena_rej"]
        reja_corr = [it for it in reja if it.get("reason") == "too_correlated"]
        gen = int(jp["generated_candidates"])
        dur = (
            round(parse_ts(jp["finished_at"]) - parse_ts(jp["started_at"]), 2)
            if jp.get("finished_at") and jp.get("started_at")
            else None
        )

        acc_rows = [_make_factor_row(it, pid, p.get("job_id"), slot, arena5_ids_set) for it in acc if it.get("eval")]
        rejf_rows = [_make_factor_row(it, pid, p.get("job_id"), slot, arena5_ids_set) for it in rejf if it.get("eval")]
        eval_rows = acc_rows + rejf_rows
        acc_rows.sort(key=lambda r: (r["ir"], r["top5_ann_excess_5d"]), reverse=True)

        dedup_rejf = [r for r in rejf_rows if r["is_corr_dedup_rejf"]]
        intra_dup = [r for r in dedup_rejf if r["dup_intra_arena5"]]
        margin_blocked = [r for r in rejf_rows if r["gate_flags"]["blocked_only_by_margin_15_vs_10"]]
        pass_5d_rows = [r for r in eval_rows if r["gate_flags"]["pass_5d_b9279fc"]]
        gems_5d = [r for r in rejf_rows if r["gate_flags"]["blocked_1d_but_pass_5d"]]
        gems_5d.sort(key=lambda r: (r["ir"], r["rank_ic_ir_5d"], r["top5_ann_excess_5d"]), reverse=True)

        all_acc_rows.extend(acc_rows)
        all_eval_rows.extend(eval_rows)
        all_dedup_rejf.extend(dedup_rejf)
        all_5d_gems_rejf.extend(gems_5d)
        all_margin_15_vs_10_rejf.extend(margin_blocked)

        explicit_forbid = spec["forbidden_groups"]
        forbid_viols = {g: sum(1 for it in its if g in it["groups"]) for g in sorted(explicit_forbid)}
        raw_5gate_count = len(acc_rows) + len(dedup_rejf)
        y22_vals = [
            float(r["yearly"]["y2022_excess"])
            for r in eval_rows
            if isinstance(r.get("yearly"), dict) and r["yearly"].get("y2022_excess") is not None
        ]
        acc_y22_vals = [
            float(r["yearly"]["y2022_excess"])
            for r in acc_rows
            if isinstance(r.get("yearly"), dict) and r["yearly"].get("y2022_excess") is not None
        ]

        routes_report.append(
            {
                "slot": slot,
                "leg": spec["leg"],
                "proposal_id": pid,
                "job_id": p.get("job_id"),
                "title": p.get("title"),
                "job_status": jp.get("job_status"),
                "stop_reason": jp.get("stop_reason"),
                "duration_seconds": dur,
                "total_core_secs": tm.get("total_core_secs"),
                "rounds_completed": jp.get("rounds_completed"),
                "generated_candidates": gen,
                "evaluated_count": len(eval_rows),
                "pre_eval_filtered_est": gen - len(its),
                "accepted_count": len(acc_rows),
                "rejected_factor_count": len(rejf_rows),
                "arena_rejection_count": len(reja),
                "arena_rejection_too_correlated_count": len(reja_corr),
                "yield_rate": _safe_rate(len(acc_rows), gen),
                "accepted_rate_of_evaluated": _safe_rate(len(acc_rows), len(eval_rows)),
                "eval_auto_flip_count": sum(1 for r in eval_rows if r["auto_negated"]),
                "eval_auto_flip_rate": _safe_rate(sum(1 for r in eval_rows if r["auto_negated"]), len(eval_rows)),
                "acc_auto_flip_count": sum(1 for r in acc_rows if r["auto_negated"]),
                "acc_auto_flip_rate": _safe_rate(sum(1 for r in acc_rows if r["auto_negated"]), len(acc_rows)),
                "corr_dedup_rejf_count": len(dedup_rejf),
                "intra_wave_arena5_dup_count": len(intra_dup),
                "intra_wave_arena5_dup_rate_of_dedup": _safe_rate(len(intra_dup), len(dedup_rejf)),
                "raw_5gate_pass_count": raw_5gate_count,
                "raw_5gate_pass_rate_of_gen": _safe_rate(raw_5gate_count, gen),
                "raw_5gate_pass_rate_of_eval": _safe_rate(raw_5gate_count, len(eval_rows)),
                "blocked_only_by_margin_15_vs_10_count": len(margin_blocked),
                "pass_5d_b9279fc_count": len(pass_5d_rows),
                "pass_5d_b9279fc_rate_of_eval": _safe_rate(len(pass_5d_rows), len(eval_rows)),
                "blocked_1d_but_pass_5d_count": len(gems_5d),
                "forbidden_group_violations": forbid_viols,
                "eval_y2022_stats": stats_block(y22_vals),
                "accepted_y2022_stats": stats_block(acc_y22_vals),
                "eval_quality": _summarize_metrics(eval_rows),
                "accepted_quality": _summarize_metrics(acc_rows),
                "vol_control_and_primitives": score_vol_control_and_primitives(its),
                "accepted_factors": acc_rows,
                "top_5d_rejf_gems": gems_5d[:5],
            }
        )

    all_acc_rows.sort(key=lambda r: (r["ir"], r["top5_ann_excess_5d"]), reverse=True)
    all_5d_gems_rejf.sort(key=lambda r: (r["ir"], r["rank_ic_ir_5d"], r["top5_ann_excess_5d"]), reverse=True)

    total_gen = sum(r["generated_candidates"] for r in routes_report)
    total_eval = len(all_eval_rows)
    total_acc = len(all_acc_rows)
    total_rejf = sum(r["rejected_factor_count"] for r in routes_report)
    total_reja = sum(r["arena_rejection_count"] for r in routes_report)
    raw_5g_total = total_acc + len(all_dedup_rejf)
    pass_5d_total = sum(1 for r in all_eval_rows if r["gate_flags"]["pass_5d_b9279fc"])

    return {
        "summary": {
            "PR256_P1_PASS": all(p1_checks.values()),
            "PR256_P2_PASS": all(p2_checks.values()),
            "attribution_accepted_exact_all_routes": attr_meta["all_routes_accepted_count_exact"],
            "arena5_generated_total": total_gen,
            "arena5_evaluated_total": total_eval,
            "arena5_accepted_total": total_acc,
            "arena5_rejected_factors_total": total_rejf,
            "arena5_arena_rejections_total": total_reja,
            "arena5_pre_eval_filtered_total": total_gen - (total_eval + total_reja),
            "arena5_yield_rate": _safe_rate(total_acc, total_gen),
            "arena5_eval_auto_flip_rate": _safe_rate(sum(1 for r in all_eval_rows if r["auto_negated"]), total_eval),
            "arena5_accepted_auto_flip_rate": _safe_rate(sum(1 for r in all_acc_rows if r["auto_negated"]), total_acc),
            "arena5_corr_dedup_rejf_total": len(all_dedup_rejf),
            "arena5_raw_5gate_pass_total": raw_5g_total,
            "arena5_raw_5gate_rate_of_gen": _safe_rate(raw_5g_total, total_gen),
            "arena5_blocked_only_by_margin_15_vs_10_total": len(all_margin_15_vs_10_rejf),
            "arena5_pass_5d_b9279fc_total": pass_5d_total,
            "arena5_blocked_1d_but_pass_5d_total": len(all_5d_gems_rejf),
            "arena5_accepted_ids": [r["id"] for r in all_acc_rows],
            "accepted_summary": _summarize_metrics(all_acc_rows),
        },
        "attribution_meta": attr_meta,
        "pr256_audit": {
            "p1_checks": p1_checks,
            "p2_checks": p2_checks,
            "reconciliation": audit_snapshot["watermark_reconciliation"],
            "arena_1234_unchanged": arena_1234_unchanged,
            "sentinels_intact_count": sum(1 for s in sentinels_post if s.get("intact")),
            "rejections_summary": audit_snapshot["arena5_rejections_summary"],
        },
        "audit_snapshot": audit_snapshot,
        "routes": routes_report,
        "all_arena5_accepted": all_acc_rows,
        "all_margin_15_vs_10_rejf": all_margin_15_vs_10_rejf,
        "top_5d_rejf_gems": all_5d_gems_rejf[:30],
    }


def run_audit(
    *,
    proposal_ids: list[int],
    prerun_path: Path,
    wave5r2_path: Path,
    write_snapshot_path: Path | None,
    timeline_path: Path,
    dry_run_fixture: Path | None = None,
    fetch_yearly_top_n: int = 30,
) -> dict[str, Any]:
    prerun = json.loads(prerun_path.read_text(encoding="utf-8"))
    wave5r2_snap = json.loads(wave5r2_path.read_text(encoding="utf-8"))

    if dry_run_fixture is not None:
        fixture = json.loads(dry_run_fixture.read_text(encoding="utf-8"))
        bundle = fixture.get("bundle", fixture)
        timeline = fixture.get("timeline", [])
        live_mode = False
    else:
        w5_max = int(wave5r2_snap["id_high_water"]["wave5r2_max_factor_id_expr"])
        bundle = _fetch_live_bundle(proposal_ids, w5_max, prerun)
        timeline = (
            [json.loads(line) for line in timeline_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            if timeline_path.exists()
            else []
        )
        live_mode = True

    return run_audit_from_bundle(
        bundle=bundle,
        proposal_ids=proposal_ids,
        prerun=prerun,
        wave5r2_snap=wave5r2_snap,
        timeline=timeline,
        prior_snaps={},
        write_snapshot_path=write_snapshot_path,
        fetch_yearly_top_n=fetch_yearly_top_n,
        live_mode=live_mode,
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Monitor and audit CSI 800 Arena 5 Wave 1 (proposals 60..67) and PR #256 8-stage watermark closure"
    )
    parser.add_argument("--proposal-ids", type=str, default="60,61,62,63,64,65,66,67")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--watch-then-audit", action="store_true")
    parser.add_argument("--poll-seconds", type=int, default=45)
    parser.add_argument("--timeout-minutes", type=int, default=60)
    parser.add_argument("--timeline", type=Path, default=DEFAULT_TIMELINE_PATH)
    parser.add_argument("--prerun-snapshot", type=Path, default=DEFAULT_PRERUN_SNAPSHOT)
    parser.add_argument("--wave5r2-snapshot", type=Path, default=DEFAULT_WAVE5R2_SNAPSHOT)
    parser.add_argument("--write-snapshot", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--fetch-yearly-top-n", type=int, default=30)
    parser.add_argument("--dry-run-fixture", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    proposal_ids = parse_proposal_ids_arg(args.proposal_ids)

    if args.watch and not args.watch_then_audit:
        return watch_proposals(proposal_ids, args.poll_seconds, args.timeout_minutes, args.timeline)

    if args.watch_then_audit:
        rc = watch_proposals(proposal_ids, args.poll_seconds, args.timeout_minutes, args.timeline)
        if rc != 0:
            return rc

    write_snap_path = args.write_snapshot
    if write_snap_path is None and args.dry_run_fixture is None:
        write_snap_path = DEFAULT_OUTPUT_SNAPSHOT

    result = run_audit(
        proposal_ids=proposal_ids,
        prerun_path=args.prerun_snapshot,
        wave5r2_path=args.wave5r2_snapshot,
        write_snapshot_path=write_snap_path,
        timeline_path=args.timeline,
        dry_run_fixture=args.dry_run_fixture,
        fetch_yearly_top_n=args.fetch_yearly_top_n,
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        out_payload = {k: v for k, v in result.items() if k != "audit_snapshot"}
        args.out.write_text(json.dumps(out_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(json.dumps(result["summary"], indent=2, ensure_ascii=False))
    print(json.dumps(result["pr256_audit"], indent=2, ensure_ascii=False))
    ok = (
        result["summary"]["PR256_P1_PASS"]
        and result["summary"]["PR256_P2_PASS"]
        and result["summary"]["attribution_accepted_exact_all_routes"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
