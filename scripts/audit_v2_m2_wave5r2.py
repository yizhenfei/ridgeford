"""Read-only monitoring, Wave 5r2 full audit, F-6/F-7 verdict engine, and PR #256 7-stage watermark check.

Covers QSuite v2-M2 Wave 5r2 (8 calibrated anti-saturation routes on `arena_id = 4`, `--model-id 20`,
`proposals 52..59 / jobs 3355..3362`, 200 candidates / 25 rounds / $80.00 each):
1. `--watch` / `--watch-then-audit` mode: polls `qsuite llm-mine list --json` every `--poll-seconds`,
   appends round-by-round timeline snapshots to `scratch/wave5r2_watch_timeline.jsonl`, and exits
   (or seamlessly chains into full audit) once all target `--proposal-ids` reach terminal `job_status`.
2. `--audit` mode (default) & `--dry-run-fixture <json>` offline smoke mode:
   - Strictly locks Wave 4 cutoffs (`WAVE4_MAX_FACTOR_ID = 69623`, `WAVE4_MAX_CANDIDATE_ID = 6698`)
     and separates 7 ID layers:
     (1) Pilot (`id 66298..66305`, `cand 4621..4629`, `7` factors),
     (2) Wave 1 (`proposals 10..17`, `id 66309..66873`, `cand 4630..5007`, `563` factors),
     (3) Wave 2 (`proposals 18..25`, `id 66874..67745`, `cand 5008..5621`, `864` factors),
     (4) Wave 3 (`proposals 26..33`, `id 67746..68484`, `cand 5622..6335`, `734` factors),
     (5) Wave 4 (`proposals 42..49`, `id 68504..69623`, `cand 6336..6698`, `1,114` factors),
     (6) Wave 5r2 (`id > 69623` up to cutoff, `cand > 6698`),
     (7) Any later in-flight Wave 6+ inserts, cleanly stripped.
   - Dynamically maps target `--proposal-ids` to Wave 5r2 slots (`W5-01..W5-08`) by proposal title
     and attributes Wave 5r2 factors/rejections with 100% exact `accepted_count` closure.
   - Evaluates Hypothesis F-6 & Hypothesis F-7:
     * F-6: total `Accepted` yield >= 3.5% (>= 55 factors vs Wave 4 2.26% / 36), auto-flip rate <= 10%,
       Leg B (`W5-03/04/05/06`, focus `W5-05`) >= 3 native-positive full 3D `Accepted`
       (`corr_vol in [-0.15, +0.10] & corr_size >= +0.25 & corr_liq >= +0.08`), calibrated F-4 lag structure
       compliance, anti-flip guardrails (`W4-01` single multiplier vs banned `buy+sell`, double multiplier,
       `bench_amount`), and `W5-02` capped F9 soft discount `<= 0.25..0.30`.
     * F-7: `W5-07` median `corr_vol` pulled from Wave 4 `W4-07`'s `-0.361` to `>= -0.20`, `Accepted >= 4`,
       median `corr_liq >= +0.10`, dissecting `VoV + lightweight partial vol (0.35x)` vs `Pure VoV`,
       plus `W5-08` lag-1 continuous variation VoV & `bench_amount` ban verification.
   - Executes PR #256 P1 + P2 6th (7-stage) watermark zero-leakage closed-loop verification:
     `20,547 -> 20,554 -> 21,117 -> 21,981 -> 22,715 -> 23,829 -> Wave 5r2 cutoff`, `rehit == 0`,
     `10/10` Arena 1 sentinels intact (`2026-12-04`), Arena 1/2/3 zero drift, constant `manual == 116`,
     and enforces a mandatory recursive zero-`"eval"`-key guard BEFORE writing any snapshot to disk.

Strict safety & blind-state guardrails:
- 100% read-only QSuite CLI queries ONLY in live mode; ZERO CLI / network calls in `--dry-run-fixture` mode.
- NEVER invokes `llm-mine propose/approve/reject/cancel`, `study`, `factor-set`, `combine`, or `factor eval`.
- NEVER reads, stores, or prints any `eval` metrics from Arena 1, Arena 3, or any historical factor (`id <= 66236`).

Usage:
    # Live audit mode:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/audit_v2_m2_wave5r2.py --proposal-ids 52,53,54,55,56,57,58,59 \\
        --write-snapshot docs/experiments/data/v2_m2_wave5r2_pr256_audit_snapshot.json \\
        --out scratch/v2_m2_wave5r2_audit_result.json

    # Offline dry-run smoke test:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/audit_v2_m2_wave5r2.py --dry-run-fixture /path/to/fixture.json
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Any

# Load reusable pure utilities from sibling `audit_v2_m2_wave4.py` (keeps Wave 4 untouched)
_W4_PATH = Path(__file__).resolve().with_name("audit_v2_m2_wave4.py")
_W4_SPEC = importlib.util.spec_from_file_location("_audit_v2_m2_wave4_shared", _W4_PATH)
assert _W4_SPEC is not None and _W4_SPEC.loader is not None
_W4 = importlib.util.module_from_spec(_W4_SPEC)
_W4_SPEC.loader.exec_module(_W4)

ExprCall = _W4.ExprCall
ExprNode = _W4.ExprNode
ExprNum = _W4.ExprNum
ExprUnary = _W4.ExprUnary
ExprVar = _W4.ExprVar
iter_ast_nodes = _W4.iter_ast_nodes
ast_vars = _W4.ast_vars
resolve_numeric_const = _W4.resolve_numeric_const
parse_expr_toml_steps = _W4.parse_expr_toml_steps
run_cli_json = _W4.run_cli_json
contains_forbidden_key = _W4.contains_forbidden_key
assert_snapshot_zero_eval_keys = _W4.assert_snapshot_zero_eval_keys
write_audit_snapshot_checked = _W4.write_audit_snapshot_checked
extract_meta = _W4.extract_meta
parse_ts = _W4.parse_ts
parse_proposal_ids_arg = _W4.parse_proposal_ids_arg
detect_fields_and_groups = _W4.detect_fields_and_groups
is_auto_negated = _W4.is_auto_negated
has_linear_cap_bolton = _W4.has_linear_cap_bolton
has_linear_vol_bolton = _W4.has_linear_vol_bolton
has_strict_additive_cap_vol_tail = _W4.has_strict_additive_cap_vol_tail
has_neg_id_vol_proxy = _W4.has_neg_id_vol_proxy
analyze_vol_control_compliance = _W4.analyze_vol_control_compliance
detect_t1_t2_native_primitives = _W4.detect_t1_t2_native_primitives
check_f9_hard_price_truncation = _W4.check_f9_hard_price_truncation
fetch_paged = _W4.fetch_paged
fetch_new_expr_factors_meta = _W4.fetch_new_expr_factors_meta
fetch_sentinel_metadata = _W4.fetch_sentinel_metadata
stats_block = _W4.stats_block
_safe_rate = _W4._safe_rate
score_vol_control_and_primitives = _W4.score_vol_control_and_primitives

OFFICIAL_ARENA_ID = 4
OFFICIAL_ARENA_NAME = "cn_a_sector_size_2018_2024"

# Locked historical high-water cutoffs (immutable through Wave 4)
BASELINE_MAX_FACTOR_ID = 66236
PILOT_MAX_FACTOR_ID = 66305
PILOT_MAX_CANDIDATE_ID = 4629
WAVE1_MAX_FACTOR_ID = 66873
WAVE1_MAX_CANDIDATE_ID = 5007
WAVE2_MAX_FACTOR_ID = 67745
WAVE2_MAX_CANDIDATE_ID = 5621
WAVE3_MAX_FACTOR_ID = 68484
WAVE3_MAX_CANDIDATE_ID = 6335
WAVE4_MAX_FACTOR_ID = 69623
WAVE4_MAX_CANDIDATE_ID = 6698

EXPECTED_PRE_WAVE5R2_WATERMARKS = (20547, 20554, 21117, 21981, 22715, 23829)
EXPECTED_PRE_WAVE5R2_COUNTS = (7, 563, 864, 734, 1114)
EXPECTED_MANUAL_COUNT = 116
VALID_ARENA4_SOURCES = frozenset({"llm", "gp"})
TERMINAL_STATUSES = {"completed", "failed", "cancelled", "stopped", "error"}

# Wave 5r2 calibrated gates & hypothesis thresholds
CALIBRATED_GOLDEN_LOW = 0.035
CALIBRATED_GOLDEN_HIGH = 0.085
FEE_CLIFF_TURNOVER = 0.10

GATE_RANK_IC_1D = 0.015
GATE_IR = 0.80
GATE_FITNESS = 0.30
GATE_MARGIN_BPS = 10.0
GATE_COVERAGE = 0.50

# Wave 5r2 strict 3D paradigm (cliq tightened to >= +0.08 per Wave 5r2 F-6 specification)
PARADIGM_3D_W5_CORR_VOL_LOW = -0.15
PARADIGM_3D_W5_CORR_VOL_HIGH = 0.10
PARADIGM_3D_W5_CORR_SIZE_MIN = 0.25
PARADIGM_3D_W5_CORR_LIQ_MIN = 0.08
PARADIGM_3D_W4_CORR_LIQ_MIN = 0.05

# F-6 / F-7 headline thresholds
F6_YIELD_RATE_MIN = 0.035
F6_ACCEPTED_COUNT_MIN = 55
F6_AUTO_FLIP_RATE_MAX = 0.10
F6_LEG_B_3D_NATIVE_POS_MIN = 3

F7_W5_07_MEDIAN_CVOL_MIN = -0.20
F7_W5_07_ACCEPTED_MIN = 4
F7_W5_07_MEDIAN_CLIQ_MIN = 0.10
WAVE4_W4_07_ACCEPTED_MEDIAN_CVOL = -0.361

DEFAULT_PRERUN_SNAPSHOT = Path("docs/experiments/data/wave2b_pr256_prerun_snapshot.json")
DEFAULT_STAGE2_SNAPSHOT = Path("docs/experiments/data/wave2b_pr256_postrun_snapshot.json")
DEFAULT_WAVE1_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave1_pr256_audit_snapshot.json")
DEFAULT_WAVE2_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave2_pr256_audit_snapshot.json")
DEFAULT_WAVE3_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave3_pr256_audit_snapshot.json")
DEFAULT_WAVE4_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave4_pr256_audit_snapshot.json")
DEFAULT_AUDIT_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave5r2_pr256_audit_snapshot.json")
DEFAULT_TIMELINE_PATH = Path("scratch/wave5r2_watch_timeline.jsonl")

VAL_FIELDS = {"pe", "pe_ttm", "pb", "ps", "ps_ttm", "dv_ttm", "dv_ratio"}
ELG_FIELDS = {
    "mf_buy_elg_amount",
    "mf_sell_elg_amount",
    "mf_buy_lg_amount",
    "mf_sell_lg_amount",
    "mf_main_net_amount",
    "mf_main_net_vol",
    "mf_net_amount",
    "mf_net_vol",
}
CAP_FIELDS = {"cap", "circ_cap", "free_cap"}
WC_FIELDS = {
    "fin_cur_assets",
    "fin_cur_liab",
    "fin_money_cap",
    "fin_accounts_receiv",
    "fin_inventories",
    "fin_notes_receiv",
    "fin_acct_payable",
}
GM_RD_FIELDS = {
    "fin_gross_margin",
    "fin_rd_exp_ttm",
    "fin_capex_ttm",
    "fin_profit_dedt_ttm",
    "raw_close",
}
UNLOCK_PEAD_FIELDS = {
    "evt_float_ratio_30d",
    "evt_float_ratio_90d",
    "evt_forecast_pchg",
    "evt_forecast_net_profit",
    "evt_forecast_is_loss",
    "evt_express_revenue",
    "evt_express_net_profit",
    "evt_express_roe",
}
W5_07_ID_FIELDS = {"id_kurt", "id_skew", "id_smart_vwap_ratio", "id_path_efficiency"}
W5_08_ID_FIELDS = {
    "id_corr_ret_vol",
    "id_corr_ret_vol_lag1",
    "id_corr_close_vol",
    "id_amihud",
}

TS_SMOOTH_OPS = frozenset(
    {
        "ts_mean",
        "ts_decay_linear",
        "ts_ema",
        "ts_median",
        "ts_min",
        "ts_max",
        "ts_std",
        "ts_sum",
        "ts_rank",
        "ts_delay",
        "ts_delta",
    }
)
SIGNAL_TRANSFORM_OPS = frozenset(
    {
        "cs_rank",
        "cs_zscore",
        "cs_ind_neutralize_industry",
        "cs_ind_neutralize_subindustry",
        "cs_ind_neutralize_sector",
        "cs_ind_neutralize_mean",
        "ts_decay_linear",
    }
)

# Canonical Wave 5r2 8-slot specifications (from docs/experiments/v2-m2-wave5-antisaturation-cli.md)
WAVE5R2_SLOT_SPECS: dict[str, dict[str, Any]] = {
    "W5-01": {
        "title": "v2m2_w5_01_fund_wc_release_midfreq",
        "leg": "Leg_A_fundamental",
        "preferred_groups": {"fundamental", "cap_valuation", "ohlcv"},
        "forbidden_groups": {"intraday", "ownership", "etf"},
        "target_turnover_window": (0.035, 0.080),
        "max_turnover": 0.15,
        "forbid_bench_amount": False,
        "forbid_val_multiples": False,
        "check_f9_capped_discount": False,
        "ban_neg_id_vol": False,
    },
    "W5-02": {
        "title": "v2m2_w5_02_fund_gm_rd_leverage_midfreq",
        "leg": "Leg_A_fundamental",
        "preferred_groups": {"fundamental", "cap_valuation", "ohlcv"},
        "forbidden_groups": {"intraday", "ownership", "etf"},
        "target_turnover_window": (0.035, 0.080),
        "max_turnover": 0.15,
        "forbid_bench_amount": False,
        "forbid_val_multiples": False,
        "check_f9_capped_discount": True,
        "ban_neg_id_vol": False,
    },
    "W5-03": {
        "title": "v2m2_w5_03_relhigh_pullback_elg_midfreq",
        "leg": "Leg_B_zero_overlap_alpha_c",
        "preferred_groups": {"benchmark", "flow_margin", "ohlcv", "cap_valuation"},
        "forbidden_groups": {"fundamental", "intraday", "ownership", "etf"},
        "target_turnover_window": (0.035, 0.085),
        "max_turnover": 0.16,
        "forbid_bench_amount": True,
        "forbid_val_multiples": False,
        "check_f9_capped_discount": False,
        "ban_neg_id_vol": False,
    },
    "W5-04": {
        "title": "v2m2_w5_04_val_implied_gov_event_midfreq",
        "leg": "Leg_B_zero_overlap_alpha_c",
        "preferred_groups": {"cap_valuation", "event", "ohlcv"},
        "forbidden_groups": {"fundamental", "intraday", "flow_margin", "ownership", "etf"},
        "target_turnover_window": (0.030, 0.075),
        "max_turnover": 0.14,
        "forbid_bench_amount": True,
        "forbid_val_multiples": False,
        "check_f9_capped_discount": False,
        "ban_neg_id_vol": False,
    },
    "W5-05": {
        "title": "v2m2_w5_05_div_pb_net_elg_volclean_midfreq",
        "leg": "Leg_B_zero_overlap_alpha_c",
        "preferred_groups": {"cap_valuation", "flow_margin", "ohlcv"},
        "forbidden_groups": {"fundamental", "intraday", "event", "benchmark", "ownership", "etf"},
        "target_turnover_window": (0.035, 0.080),
        "max_turnover": 0.15,
        "forbid_bench_amount": True,
        "forbid_val_multiples": False,
        "check_f9_capped_discount": False,
        "ban_neg_id_vol": False,
    },
    "W5-06": {
        "title": "v2m2_w5_06_pure_event_unlock_liq_midfreq",
        "leg": "Leg_B_zero_overlap_alpha_c",
        "preferred_groups": {"event", "ohlcv", "cap_valuation"},
        "forbidden_groups": {"fundamental", "intraday", "flow_margin", "ownership", "etf"},
        "target_turnover_window": (0.030, 0.075),
        "max_turnover": 0.14,
        "forbid_bench_amount": True,
        "forbid_val_multiples": True,
        "check_f9_capped_discount": False,
        "ban_neg_id_vol": False,
    },
    "W5-07": {
        "title": "v2m2_w5_07_id_kurt_diffusion_vov_midfreq",
        "leg": "Leg_C_intraday",
        "preferred_groups": {"intraday", "ohlcv", "cap_valuation"},
        "forbidden_groups": {"fundamental", "ownership", "etf"},
        "target_turnover_window": (0.040, 0.080),
        "max_turnover": 0.16,
        "forbid_bench_amount": True,
        "forbid_val_multiples": False,
        "check_f9_capped_discount": False,
        "ban_neg_id_vol": True,
    },
    "W5-08": {
        "title": "v2m2_w5_08_id_lag1_cont_var_vov_midfreq",
        "leg": "Leg_C_intraday",
        "preferred_groups": {"intraday", "ohlcv", "cap_valuation"},
        "forbidden_groups": {"fundamental", "benchmark", "ownership", "etf"},
        "target_turnover_window": (0.040, 0.080),
        "max_turnover": 0.16,
        "forbid_bench_amount": True,
        "forbid_val_multiples": False,
        "check_f9_capped_discount": False,
        "ban_neg_id_vol": True,
    },
}

TITLE_TO_SLOT: dict[str, str] = {spec["title"]: slot for slot, spec in WAVE5R2_SLOT_SPECS.items()}


def resolve_wave5r2_slot(proposal: dict[str, Any]) -> str:
    """Resolve a Wave 5r2 proposal's canonical slot (`W5-01..W5-08`) from its title."""
    title = str(proposal.get("title") or "").strip()
    if title in TITLE_TO_SLOT:
        return TITLE_TO_SLOT[title]
    m = re.search(r"(?:^|[^a-z0-9])w5(?:r\d+)?[_-]?0?([1-8])(?:$|[^0-9])", title.lower())
    if m:
        return f"W5-0{m.group(1)}"
    t_low = title.lower()
    if "lag1" in t_low or "cont_var" in t_low:
        return "W5-08"
    if "kurt" in t_low or "diffusion" in t_low:
        return "W5-07"
    if "unlock" in t_low or "pure_event" in t_low:
        return "W5-06"
    if "div_pb" in t_low or "volclean" in t_low:
        return "W5-05"
    if "gov_event" in t_low or "val_implied" in t_low:
        return "W5-04"
    if "relhigh" in t_low or "pullback" in t_low:
        return "W5-03"
    if "gm_rd" in t_low or "leverage" in t_low:
        return "W5-02"
    return "W5-01"


# ---------------------------------------------------------------------------
# Wave 5r2 Specialized AST & Compliance Forensics Classifiers (F-6 & F-7)
# ---------------------------------------------------------------------------


def analyze_wave5r2_antiflip_compliance(expr_toml: str) -> dict[str, Any]:
    """Audit Wave 5r2 anti-flip primitives and banned patterns.

    Checks:
    - `uses_w4_01_single_multiplier`: `add(c1, mul(c2, sqrt(cs_rank(...cap/circ_cap/free_cap...))))`
      (or var-split equivalent) where `c1, c2 > 0`.
    - `uses_single_cap_multiplier`: single `sqrt(cs_rank(circ_cap))` or `W4-01` affine sqrt blend
      WITHOUT double `amount` capacity multiplier.
    - `has_undirected_gross_flow`: `add(mf_buy_elg_*, mf_sell_elg_*)` or `add(mf_buy_lg_*, mf_sell_lg_*)`.
    - `has_double_cap_amount_multiplier`: multiplying BOTH a `cap/circ_cap/free_cap` capacity scale
      AND an `amount` capacity scale (`sqrt(cs_rank(circ_cap)) * sqrt(cs_rank(amount))` etc.).
    - `uses_bench_amount`: references `bench_amount`.
    """
    expr = expr_toml or ""
    params, steps = parse_expr_toml_steps(expr)

    # Track variable lineages
    cap_sqrt_rank_vars: set[str] = set()
    cap_affine_mult_vars: set[str] = set()
    amt_scale_vars: set[str] = set()
    buy_elg_vars: set[str] = {"mf_buy_elg_amount", "mf_buy_elg_vol"}
    sell_elg_vars: set[str] = {"mf_sell_elg_amount", "mf_sell_elg_vol"}
    buy_lg_vars: set[str] = {"mf_buy_lg_amount", "mf_buy_lg_vol"}
    sell_lg_vars: set[str] = {"mf_sell_lg_amount", "mf_sell_lg_vol"}

    uses_w4_01_single_mult = False
    uses_any_cap_scale = False
    has_undirected_gross_flow = False
    has_double_cap_amount_mult = False

    def _is_cap_rank_or_sqrt(node: ExprNode) -> bool:
        if isinstance(node, ExprVar):
            return node.name in cap_sqrt_rank_vars or node.name in cap_affine_mult_vars
        if isinstance(node, ExprCall) and node.name == "sqrt" and len(node.args) == 1:
            return _is_cap_rank_or_sqrt(node.args[0])
        if isinstance(node, ExprCall) and node.name == "cs_rank":
            vs = ast_vars(node)
            return bool(vs & CAP_FIELDS) and not (vs - CAP_FIELDS - set(params))
        return False

    def _is_cap_sqrt_rank(node: ExprNode) -> bool:
        if isinstance(node, ExprVar):
            return node.name in cap_sqrt_rank_vars
        if isinstance(node, ExprCall) and node.name == "sqrt" and len(node.args) == 1:
            inner = node.args[0]
            if isinstance(inner, ExprCall) and inner.name == "cs_rank":
                vs = ast_vars(inner)
                return bool(vs & CAP_FIELDS) and not (vs - CAP_FIELDS - set(params))
            if isinstance(inner, ExprVar) and inner.name in cap_sqrt_rank_vars:
                return True
        return False

    def _is_amt_capacity_scale(node: ExprNode) -> bool:
        if isinstance(node, ExprVar):
            return node.name in amt_scale_vars
        if isinstance(node, ExprCall) and node.name == "sqrt" and len(node.args) == 1:
            inner = node.args[0]
            vs = ast_vars(inner)
            if "amount" in vs and not (vs - {"amount"} - set(params)):
                return True
            return _is_amt_capacity_scale(inner)
        if isinstance(node, ExprCall) and node.name == "cs_rank":
            vs = ast_vars(node)
            return "amount" in vs and not (vs - {"amount"} - set(params))
        if isinstance(node, ExprCall) and node.name == "add" and len(node.args) == 2:
            a0, a1 = node.args
            c0 = resolve_numeric_const(a0, params)
            c1 = resolve_numeric_const(a1, params)
            if c0 is not None and isinstance(a1, ExprCall) and a1.name == "mul":
                return any(_is_amt_capacity_scale(x) for x in a1.args)
            if c1 is not None and isinstance(a0, ExprCall) and a0.name == "mul":
                return any(_is_amt_capacity_scale(x) for x in a0.args)
        return False

    def _is_w4_01_affine_node(node: ExprNode) -> bool:
        if isinstance(node, ExprVar) and node.name in cap_affine_mult_vars:
            return True
        if isinstance(node, ExprCall) and node.name == "add" and len(node.args) == 2:
            a0, a1 = node.args
            for c_side, m_side in ((a0, a1), (a1, a0)):
                cv = resolve_numeric_const(c_side, params)
                if cv is not None and cv > 0.0 and isinstance(m_side, ExprCall) and m_side.name == "mul":
                    has_c = any(resolve_numeric_const(x, params) is not None for x in m_side.args)
                    has_sq = any(_is_cap_sqrt_rank(x) for x in m_side.args)
                    if has_c and has_sq:
                        return True
        return False

    for lhs, _, ast_node in steps:
        if ast_node is None:
            continue

        # Track buy/sell single-side variables (e.g. `b = ts_mean(mf_buy_elg_amount, 10)`)
        vs_step = ast_vars(ast_node)
        if (vs_step & buy_elg_vars) and not (vs_step & sell_elg_vars):
            buy_elg_vars.add(lhs)
        elif (vs_step & sell_elg_vars) and not (vs_step & buy_elg_vars):
            sell_elg_vars.add(lhs)
        if (vs_step & buy_lg_vars) and not (vs_step & sell_lg_vars):
            buy_lg_vars.add(lhs)
        elif (vs_step & sell_lg_vars) and not (vs_step & buy_lg_vars):
            sell_lg_vars.add(lhs)

        if _is_cap_sqrt_rank(ast_node):
            cap_sqrt_rank_vars.add(lhs)
            uses_any_cap_scale = True
        if _is_w4_01_affine_node(ast_node):
            cap_affine_mult_vars.add(lhs)
            uses_w4_01_single_mult = True
            uses_any_cap_scale = True
        if _is_amt_capacity_scale(ast_node):
            amt_scale_vars.add(lhs)

        for node in iter_ast_nodes(ast_node):
            if _is_w4_01_affine_node(node):
                uses_w4_01_single_mult = True
                uses_any_cap_scale = True
            if _is_cap_sqrt_rank(node):
                uses_any_cap_scale = True

            # Undirected gross flow: add(buy_elg, sell_elg) or add(buy_lg, sell_lg)
            if isinstance(node, ExprCall) and node.name == "add" and len(node.args) == 2:
                va = ast_vars(node.args[0])
                vb = ast_vars(node.args[1])
                if ((va & buy_elg_vars) and (vb & sell_elg_vars)) or (
                    (vb & buy_elg_vars) and (va & sell_elg_vars)
                ):
                    has_undirected_gross_flow = True
                if ((va & buy_lg_vars) and (vb & sell_lg_vars)) or (
                    (vb & buy_lg_vars) and (va & sell_lg_vars)
                ):
                    has_undirected_gross_flow = True

            # Double capacity multiplier: mul(..., cap_scale, ..., amt_scale, ...)
            if isinstance(node, ExprCall) and node.name == "mul":
                flat_args: list[ExprNode] = []
                stack = list(node.args)
                while stack:
                    cur = stack.pop()
                    if isinstance(cur, ExprCall) and cur.name == "mul":
                        stack.extend(cur.args)
                    else:
                        flat_args.append(cur)
                has_cap_fac = any(_is_cap_rank_or_sqrt(a) or _is_w4_01_affine_node(a) for a in flat_args)
                has_amt_fac = any(_is_amt_capacity_scale(a) for a in flat_args)
                if has_cap_fac and has_amt_fac:
                    has_double_cap_amount_mult = True

    uses_bench_amount = bool(re.search(r"\bbench_amount\b", expr))
    return {
        "uses_w4_01_single_multiplier": uses_w4_01_single_mult,
        "uses_single_cap_multiplier": uses_any_cap_scale and not has_double_cap_amount_mult,
        "has_undirected_gross_flow": has_undirected_gross_flow,
        "has_double_cap_amount_multiplier": has_double_cap_amount_mult,
        "uses_bench_amount": uses_bench_amount,
    }


def analyze_calibrated_f4_lag_structure(expr_toml: str) -> dict[str, Any]:
    """Audit calibrated Hypothesis F-4 lag structure:

    - Upstream 40-120d static reference anchor allowed (detected via `40 <= w <= 120` in upstream steps);
    - Post-signal 21-60d secondary equal-weight `ts_mean` stacking strictly BANNED;
    - Terminal output smoothing enforced to single-stage 14-22d `ts_decay_linear`.
    """
    expr = expr_toml or ""
    params, steps = parse_expr_toml_steps(expr)
    step_ast: dict[str, ExprNode | None] = {lhs: node for lhs, _, node in steps}

    # Track which variables are already transformed into cross-sectional/smoothed signals
    signal_vars: set[str] = set()
    upstream_anchor_windows: list[int] = []
    post_signal_ts_mean_violations: list[dict[str, Any]] = []
    all_decay_windows: list[int] = []

    def _is_signal_node(node: ExprNode) -> bool:
        for n in iter_ast_nodes(node):
            if isinstance(n, ExprVar) and n.name in signal_vars:
                return True
            if isinstance(n, ExprCall) and n.name in SIGNAL_TRANSFORM_OPS:
                return True
        return False

    for idx, (lhs, rhs_str, ast_node) in enumerate(steps):
        if ast_node is None:
            continue
        is_output_step = lhs == "output" or idx == len(steps) - 1

        for node in iter_ast_nodes(ast_node):
            if not (isinstance(node, ExprCall) and node.name in TS_SMOOTH_OPS and len(node.args) >= 2):
                continue
            w_val = resolve_numeric_const(node.args[-1], params)
            if w_val is None:
                continue
            w_int = round(w_val)
            if node.name == "ts_decay_linear":
                all_decay_windows.append(w_int)
            if 40 <= w_int <= 120 and not is_output_step:
                upstream_anchor_windows.append(w_int)
            if (
                node.name == "ts_mean"
                and 21 <= w_int <= 60
                and (_is_signal_node(node.args[0]) or is_output_step)
            ):
                # Banned if applied downstream of an already ranked/neutralized/decayed signal
                # or directly as the terminal output smoother.
                post_signal_ts_mean_violations.append(
                    {"step": lhs, "window": w_int, "snippet": f"{lhs} = {rhs_str}"}
                )

        if _is_signal_node(ast_node):
            signal_vars.add(lhs)

    # Identify terminal smoothing operator & window by walking back from `output`
    terminal_op: str | None = None
    terminal_window: int | None = None

    def _find_terminal_ts(node: ExprNode | None, depth: int = 0) -> tuple[str | None, int | None]:
        if node is None or depth > 6:
            return None, None
        if isinstance(node, ExprUnary):
            return _find_terminal_ts(node.operand, depth + 1)
        if isinstance(node, ExprVar) and node.name in step_ast:
            return _find_terminal_ts(step_ast[node.name], depth + 1)
        if isinstance(node, ExprCall):
            if node.name in ("ts_decay_linear", "ts_mean", "ts_ema", "ts_median") and len(node.args) >= 2:
                w_val = resolve_numeric_const(node.args[-1], params)
                return node.name, round(w_val) if w_val is not None else None
            # Unwrap outer orientation/neutralize/capacity-multiplier wrappers
            if node.name in (
                "cs_ind_neutralize_industry",
                "cs_ind_neutralize_subindustry",
                "cs_ind_neutralize_sector",
                "cs_ind_neutralize_mean",
                "cs_rank",
                "cs_zscore",
                "neg",
                "clip",
                "winsorize",
                "fillna",
            ) and node.args:
                return _find_terminal_ts(node.args[0], depth + 1)
            if node.name == "mul":
                # Check non-capacity argument first
                for a in node.args:
                    vs = ast_vars(a)
                    if vs and vs.issubset(CAP_FIELDS | set(params)):
                        continue
                    op, w = _find_terminal_ts(a, depth + 1)
                    if op is not None:
                        return op, w
        return None, None

    out_node = step_ast.get("output") or (steps[-1][2] if steps else None)
    terminal_op, terminal_window = _find_terminal_ts(out_node)

    terminal_is_14_22_decay = (
        terminal_op == "ts_decay_linear"
        and terminal_window is not None
        and 14 <= terminal_window <= 22
    )
    return {
        "has_upstream_40_120_anchor": len(upstream_anchor_windows) > 0,
        "upstream_40_120_windows": sorted(set(upstream_anchor_windows)),
        "has_post_signal_21_60_ts_mean_violation": len(post_signal_ts_mean_violations) > 0,
        "post_signal_ts_mean_violations": post_signal_ts_mean_violations,
        "terminal_smooth_op": terminal_op,
        "terminal_smooth_window": terminal_window,
        "terminal_is_14_22_decay": terminal_is_14_22_decay,
        "all_decay_windows": sorted(set(all_decay_windows)),
    }


def analyze_f9_capped_soft_discount(expr_toml: str) -> dict[str, Any]:
    """Audit W5-02 F9 soft discount compliance: zero hard truncation AND max cap <= 0.25..0.30."""
    base = check_f9_hard_price_truncation(expr_toml)
    expr = expr_toml or ""
    params, steps = parse_expr_toml_steps(expr)

    raw_px_lineage: set[str] = {"raw_close"}
    discount_caps: list[float] = []

    for lhs, _, ast_node in steps:
        if ast_node is None:
            continue
        step_uses_px = bool(ast_vars(ast_node) & raw_px_lineage)
        if step_uses_px:
            raw_px_lineage.add(lhs)
        if not step_uses_px:
            continue

        # Look for `clip(pen_expr, 0.0, U)` on a variable derived from raw_close
        for node in iter_ast_nodes(ast_node):
            if (
                isinstance(node, ExprCall)
                and node.name == "clip"
                and len(node.args) == 3
                and (ast_vars(node.args[0]) & raw_px_lineage)
            ):
                lo = resolve_numeric_const(node.args[1], params)
                hi = resolve_numeric_const(node.args[2], params)
                if lo is not None and hi is not None and 0.0 <= lo < hi <= 1.0:
                    discount_caps.append(round(hi, 4))
            # Also check `sub(1.0, mul(w, pen))` when `pen` is in [0,1] rank/clipped without explicit clip
            if isinstance(node, ExprCall) and node.name == "sub" and len(node.args) == 2:
                c0 = resolve_numeric_const(node.args[0], params)
                rhs = node.args[1]
                if (
                    c0 is not None
                    and abs(c0 - 1.0) < 1e-6
                    and isinstance(rhs, ExprCall)
                    and rhs.name == "mul"
                    and (ast_vars(rhs) & raw_px_lineage)
                ):
                    consts = [
                        resolve_numeric_const(a, params)
                        for a in rhs.args
                        if resolve_numeric_const(a, params) is not None
                    ]
                    valid_w = [c for c in consts if 0.0 < c <= 1.0]
                    if valid_w and not discount_caps:
                        discount_caps.append(round(min(valid_w), 4))

    max_cap = max(discount_caps) if discount_caps else None
    return {
        **base,
        "detected_discount_caps": discount_caps,
        "max_discount_cap": max_cap,
        "cap_le_0_25": max_cap is not None and max_cap <= 0.25 + 1e-9,
        "cap_le_0_30": max_cap is not None and max_cap <= 0.30 + 1e-9,
        "exceeds_0_30_violation": max_cap is not None and max_cap > 0.30 + 1e-9,
    }


def _has_wave5r2_vov_cancel(expr_toml: str) -> bool:
    """Detect F#63398 VoV dispersion cancellation across all Wave 4 & Wave 5r2 DSL forms:

    1. Classic mean/decay minus std: `sub(ts_mean/ts_decay_linear(...), ...ts_std(...))`
    2. Direct cross-sectional level minus std (W5-07): `sub(cs_rank(diffuse), cs_rank(ts_std(vol, base)))`
    3. Ratio-damped dispersion penalty (W5-08): `safe_div(..., add(1, ts_std(...)/ts_mean(...)))`
    """
    if _W4._has_vov_mean_std_cancel(expr_toml):
        return True
    expr = expr_toml or ""
    if "ts_std(" not in expr:
        return False
    _, steps = parse_expr_toml_steps(expr)
    std_vars: set[str] = set()
    for lhs, rhs_str, ast_node in steps:
        if ast_node is None:
            continue
        if (
            ("ts_std(" in rhs_str or (ast_vars(ast_node) & std_vars))
            and (
                any(isinstance(n, ExprCall) and n.name == "ts_std" for n in iter_ast_nodes(ast_node))
                or (
                    isinstance(ast_node, ExprCall)
                    and ast_node.name in ("cs_rank", "safe_div", "div", "mul", "add", "clip")
                    and bool(ast_vars(ast_node) & std_vars)
                )
            )
        ):
            # Track variables representing dispersion / noise / instability
            std_vars.add(lhs)
        for node in iter_ast_nodes(ast_node):
            # Form 2: `sub(lhs_level, rhs_std_expr)` where rhs references ts_std / std_vars
            if isinstance(node, ExprCall) and node.name == "sub" and len(node.args) == 2:
                rhs = node.args[1]
                rhs_has_std = any(
                    isinstance(n, ExprCall) and n.name == "ts_std" for n in iter_ast_nodes(rhs)
                ) or bool(ast_vars(rhs) & std_vars)
                if rhs_has_std:
                    return True
            # Form 3: `safe_div(num, add(c, disp))` or `safe_div(num, mul(..., add(c, disp)))`
            if isinstance(node, ExprCall) and node.name in ("safe_div", "div") and len(node.args) == 2:
                den = node.args[1]
                den_has_std = any(
                    isinstance(n, ExprCall) and n.name == "ts_std" for n in iter_ast_nodes(den)
                ) or bool(ast_vars(den) & std_vars)
                if den_has_std:
                    return True
    return False


def analyze_wave5r2_vol_compliance(expr_toml: str) -> dict[str, Any]:
    """Wave 5r2 vol-control compliance wrapper supporting `fill_nan(...)` beta wrappers and W5 VoV forms."""
    normalized = re.sub(r"\bfill_nan\(", "fillna(", expr_toml or "")
    vc = dict(analyze_vol_control_compliance(normalized))
    has_w5_vov = _has_wave5r2_vov_cancel(expr_toml)
    vc["has_vov_cancel"] = bool(vc.get("has_vov_cancel")) or has_w5_vov
    if vc["primary_mechanism"] == "pure_native" and vc["has_vov_cancel"]:
        vc["primary_mechanism"] = "vov_mean_std_cancel"
    return vc


def analyze_vov_and_partial_vol_subset(expr_toml: str, vol_compliance: dict[str, Any]) -> dict[str, Any]:
    """Classify Leg C (W5-07 / W5-08) into VoV+partial_vol vs Pure VoV and extract partial-vol weight."""
    expr = expr_toml or ""
    params, steps = parse_expr_toml_steps(expr)
    has_vov = bool(vol_compliance.get("has_vov_cancel")) or _has_wave5r2_vov_cancel(expr)
    has_partial = bool(vol_compliance.get("has_regbeta_partial_dim_exact"))

    # Extract scalar weight `w` from `sub(core, mul(w, mul(beta, vol)))`
    partial_weights: list[float] = []
    if has_partial:
        for _, _, ast_node in steps:
            for node in iter_ast_nodes(ast_node):
                if isinstance(node, ExprCall) and node.name == "sub" and len(node.args) == 2:
                    rhs = node.args[1]
                    if isinstance(rhs, ExprCall) and rhs.name == "mul":
                        for a in rhs.args:
                            cv = resolve_numeric_const(a, params)
                            if cv is not None and 0.0 < cv < 1.0:
                                partial_weights.append(round(cv, 4))

    if has_vov and has_partial:
        subset = "vov_plus_partial_vol"
    elif has_vov:
        subset = "pure_vov"
    elif has_partial:
        subset = "partial_vol_only"
    else:
        subset = "other"

    uses_lag1_cont_var = bool(
        re.search(r"ts_delay\([^)]*,\s*1(?:\.0)?\s*\)", expr) or "id_corr_ret_vol_lag1" in expr
    )
    return {
        "subset": subset,
        "has_vov_cancel": has_vov,
        "has_regbeta_partial_dim_exact": has_partial,
        "partial_vol_weights": sorted(set(partial_weights)),
        "uses_lightweight_035_weight": any(abs(w - 0.35) <= 0.05 for w in partial_weights),
        "uses_lag1_cont_var": uses_lag1_cont_var,
    }


# ---------------------------------------------------------------------------
# Wave 5r2 3D Paradigm, 5-Gate Dedup & Turnover Cliff Scorers
# ---------------------------------------------------------------------------


def is_3d_w5_pass(corr_vol: float | None, corr_size: float | None, corr_liq: float | None) -> bool:
    """Strict Wave 5r2 3D paradigm: corr_vol in [-0.15, +0.10] & corr_size >= +0.25 & corr_liq >= +0.08."""
    if corr_vol is None or corr_size is None or corr_liq is None:
        return False
    return (
        PARADIGM_3D_W5_CORR_VOL_LOW <= corr_vol <= PARADIGM_3D_W5_CORR_VOL_HIGH
        and corr_size >= PARADIGM_3D_W5_CORR_SIZE_MIN
        and corr_liq >= PARADIGM_3D_W5_CORR_LIQ_MIN
    )


def is_3d_w5_open_upper_pass(corr_vol: float | None, corr_size: float | None, corr_liq: float | None) -> bool:
    """F-6 literal inequality form: corr_vol >= -0.15 & corr_size >= +0.25 & corr_liq >= +0.08."""
    if corr_vol is None or corr_size is None or corr_liq is None:
        return False
    return (
        corr_vol >= PARADIGM_3D_W5_CORR_VOL_LOW
        and corr_size >= PARADIGM_3D_W5_CORR_SIZE_MIN
        and corr_liq >= PARADIGM_3D_W5_CORR_LIQ_MIN
    )


def is_3d_w4_compat_pass(corr_vol: float | None, corr_size: float | None, corr_liq: float | None) -> bool:
    """Wave 4 compatible 3D paradigm: corr_vol in [-0.15, +0.10] & corr_size >= +0.25 & corr_liq >= +0.05."""
    if corr_vol is None or corr_size is None or corr_liq is None:
        return False
    return (
        PARADIGM_3D_W5_CORR_VOL_LOW <= corr_vol <= PARADIGM_3D_W5_CORR_VOL_HIGH
        and corr_size >= PARADIGM_3D_W5_CORR_SIZE_MIN
        and corr_liq >= PARADIGM_3D_W4_CORR_LIQ_MIN
    )


def is_5gate_dedup_rejf(row: dict[str, Any]) -> bool:
    """Return True if a rejected factor passed all 5 numeric gates (likely rejected for correlation dedup)."""
    return (
        row.get("status") == "rejected"
        and row["ir"] >= GATE_IR
        and row["fitness"] >= GATE_FITNESS
        and row["rank_ic_1d"] >= GATE_RANK_IC_1D
        and row["margin_bps"] >= GATE_MARGIN_BPS
        and row["coverage"] >= GATE_COVERAGE
    )


def score_3d_w5(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    strict_rows = [r for r in rows if r["paradigm_3d_w5_pass"]]
    strict_native_rows = [r for r in strict_rows if not r["auto_negated"]]
    open_upper_native = [
        r
        for r in rows
        if is_3d_w5_open_upper_pass(r["corr_vol"], r["corr_size"], r["corr_liq"]) and not r["auto_negated"]
    ]
    w4_compat_rows = [r for r in rows if r["paradigm_3d_w4_compat_pass"]]
    return {
        "total": n,
        "cvol_ge_neg0_15_count": sum(1 for r in rows if r["corr_vol"] >= PARADIGM_3D_W5_CORR_VOL_LOW),
        "cvol_in_band_count": sum(
            1 for r in rows if PARADIGM_3D_W5_CORR_VOL_LOW <= r["corr_vol"] <= PARADIGM_3D_W5_CORR_VOL_HIGH
        ),
        "csz_ge_0_25_count": sum(1 for r in rows if r["corr_size"] >= PARADIGM_3D_W5_CORR_SIZE_MIN),
        "cliq_ge_0_08_count": sum(1 for r in rows if r["corr_liq"] >= PARADIGM_3D_W5_CORR_LIQ_MIN),
        "paradigm_3d_w5_count": len(strict_rows),
        "paradigm_3d_w5_rate": _safe_rate(len(strict_rows), n),
        "paradigm_3d_w5_native_pos_count": len(strict_native_rows),
        "paradigm_3d_w5_native_pos_ids": [r["id"] for r in strict_native_rows],
        "paradigm_3d_w5_open_upper_native_pos_count": len(open_upper_native),
        "paradigm_3d_w5_open_upper_native_pos_ids": [r["id"] for r in open_upper_native],
        "paradigm_3d_w4_compat_count": len(w4_compat_rows),
    }


def score_turnover_profile(
    eval_rows: list[dict[str, Any]],
    target_window: tuple[float, float],
) -> dict[str, Any]:
    lo, hi = target_window
    n = len(eval_rows)
    in_route_win = [r for r in eval_rows if lo <= r["two_sided_turnover"] <= hi]
    in_global_win = [r for r in eval_rows if CALIBRATED_GOLDEN_LOW <= r["two_sided_turnover"] <= CALIBRATED_GOLDEN_HIGH]
    cliff_rows = [r for r in eval_rows if r["two_sided_turnover"] >= FEE_CLIFF_TURNOVER]
    acc_rows = [r for r in eval_rows if r["status"] == "accepted"]
    acc_in_route = [r for r in acc_rows if lo <= r["two_sided_turnover"] <= hi]
    acc_cliff = [r for r in acc_rows if r["two_sided_turnover"] >= FEE_CLIFF_TURNOVER]
    cliff_ir_ok = [r for r in cliff_rows if r["ir"] >= GATE_IR]

    ir_ok = [r for r in eval_rows if r["ir"] >= GATE_IR]
    both_ok = [r for r in ir_ok if r["rank_ic_1d"] >= GATE_RANK_IC_1D]

    return {
        "target_window": [lo, hi],
        "evaluated_count": n,
        "two_sided_turnover_stats": stats_block([r["two_sided_turnover"] for r in eval_rows]),
        "route_window_hit_count": len(in_route_win),
        "route_window_hit_rate": _safe_rate(len(in_route_win), n),
        "global_035_085_hit_count": len(in_global_win),
        "global_035_085_hit_rate": _safe_rate(len(in_global_win), n),
        "accepted_route_window_hit_count": len(acc_in_route),
        "accepted_route_window_hit_rate": _safe_rate(len(acc_in_route), len(acc_rows)),
        "cliff_ge_0_10_count": len(cliff_rows),
        "cliff_ge_0_10_rate": _safe_rate(len(cliff_rows), n),
        "cliff_ge_0_10_ir_ge_0_80_count": len(cliff_ir_ok),
        "cliff_ge_0_10_accepted_count": len(acc_cliff),
        "ir_ge_0_80_count": len(ir_ok),
        "p_ic1_given_ir": _safe_rate(len(both_ok), len(ir_ok)),
    }


def make_factor_row(
    it: dict[str, Any],
    wave_label: str,
    proposal_id: int | None,
    job_id: int | None,
    slot: str,
) -> dict[str, Any]:
    ev = it["eval"]
    expr = it["expr"]
    vc = it["vol_compliance"]
    prims = it["t1_t2_primitives"]
    af = it["antiflip"]
    f4 = it["f4_lag"]
    vov_sub = it["vov_subset"]
    cvol = round(float(ev["corr_vol"]), 4)
    csz = round(float(ev["corr_size"]), 4)
    cliq = round(float(ev["corr_liq"]), 4)
    tso = round(float(ev["two_sided_turnover"]), 4)
    lo, hi = WAVE5R2_SLOT_SPECS[slot]["target_turnover_window"]
    row = {
        "wave": wave_label,
        "slot": slot,
        "leg": WAVE5R2_SLOT_SPECS[slot]["leg"],
        "proposal_id": proposal_id,
        "job_id": job_id,
        "id": it["id"],
        "name": it["name"],
        "status": it["status"],
        "groups": it["groups"],
        "fields": it["fields"],
        "auto_negated": is_auto_negated(expr),
        "strict_additive_tail": it["strict_additive_tail"],
        "cap_bolton": has_linear_cap_bolton(expr),
        "vol_bolton": has_linear_vol_bolton(expr),
        "vol_primary_mechanism": vc["primary_mechanism"],
        "vov_subset": vov_sub["subset"],
        "uses_w4_01_single_multiplier": af["uses_w4_01_single_multiplier"],
        "has_undirected_gross_flow": af["has_undirected_gross_flow"],
        "has_double_cap_amount_multiplier": af["has_double_cap_amount_multiplier"],
        "uses_bench_amount": af["uses_bench_amount"],
        "terminal_is_14_22_decay": f4["terminal_is_14_22_decay"],
        "has_upstream_40_120_anchor": f4["has_upstream_40_120_anchor"],
        "has_post_signal_21_60_ts_mean_violation": f4["has_post_signal_21_60_ts_mean_violation"],
        "t1_t2_primitives": prims,
        "in_route_turnover_window": lo <= tso <= hi,
        "in_global_035_085_window": CALIBRATED_GOLDEN_LOW <= tso <= CALIBRATED_GOLDEN_HIGH,
        "in_cliff_ge_0_10": tso >= FEE_CLIFF_TURNOVER,
        "paradigm_3d_w5_pass": is_3d_w5_pass(cvol, csz, cliq),
        "paradigm_3d_w5_open_upper_pass": is_3d_w5_open_upper_pass(cvol, csz, cliq),
        "paradigm_3d_w4_compat_pass": is_3d_w4_compat_pass(cvol, csz, cliq),
        "corr_vol": cvol,
        "corr_size": csz,
        "corr_liq": cliq,
        "two_sided_turnover": tso,
        "rank_autocorr_1d": round(float(ev.get("rank_autocorr_1d") or 0.0), 5),
        "coverage": round(float(ev.get("coverage") if ev.get("coverage") is not None else 1.0), 4),
        "rank_ic_1d": round(float(ev["rank_ic_1d"]), 4),
        "rank_ic_5d": round(float(ev.get("rank_ic_5d") or 0.0), 4),
        "rank_ic_20d": round(float(ev.get("rank_ic_20d") or 0.0), 4),
        "top5_ann_excess_5d": round(float(ev.get("top5_ann_excess_5d") or 0.0), 4),
        "top10_ann_excess_5d": round(float(ev.get("top10_ann_excess_5d") or 0.0), 4),
        "margin_bps": round(float(ev.get("margin_bps") or 0.0), 2),
        "ir": round(float(ev["ir"]), 3),
        "fitness": round(float(ev.get("fitness") or 0.0), 3),
        "monotonicity": round(float(ev.get("monotonicity") or 0.0), 2),
        "max_drawdown": round(float(ev.get("max_drawdown") or 0.0), 4),
        "description": it["description"],
        "expr_toml": expr,
    }
    row["is_5gate_dedup_rejf"] = is_5gate_dedup_rejf(row)
    return row


# ---------------------------------------------------------------------------
# Wave 5r2 Orthogonal Route Attribution (Title-Slot Fingerprint + Timeline)
# ---------------------------------------------------------------------------


def score_item_for_wave5r2_slot(
    item: dict[str, Any],
    pid: int,
    slot: str,
    pwin: dict[int, tuple[float, float]],
) -> float:
    s0, s1 = pwin[pid]
    if not (s0 <= item["ts"] <= s1):
        return -1e9
    gs = set(item["groups"])
    fs = set(item["fields"])
    txt = item["text"].lower()
    expr = item.get("expr") or ""

    has_fin = "fundamental" in gs
    has_id = "intraday" in gs
    has_fm = "flow_margin" in gs
    has_ev = "event" in gs
    has_bm = "benchmark" in gs
    has_val = bool(fs & VAL_FIELDS)
    has_elg = bool(fs & ELG_FIELDS)
    has_wc = bool(fs & WC_FIELDS)
    has_gm_rd = bool(fs & GM_RD_FIELDS)
    has_unlock_pead = bool(fs & UNLOCK_PEAD_FIELDS)
    has_w507_id = bool(fs & W5_07_ID_FIELDS)
    has_w508_id = bool(fs & W5_08_ID_FIELDS)
    has_lag1 = bool(re.search(r"ts_delay\([^)]*,\s*1(?:\.0)?\s*\)", expr))
    has_regbeta = "ts_regbeta_if" in expr
    sc = 0.0

    if slot == "W5-01":
        # Leg A: Working-capital release & cash collection cycle
        if has_id or has_fm or has_ev or has_bm:
            sc -= 200.0
        if has_fin:
            sc += 80.0
        if has_wc:
            sc += 70.0
        if "fin_rd_exp_ttm" in fs or "fin_gross_margin" in fs or "raw_close" in fs:
            sc -= 45.0
        if any(w in txt for w in ("working capital", "working-capital", "receiv", "inventory", "collection", "cash conversion", "wc")):
            sc += 35.0
        if any(w in txt for w in ("gross margin", "r&d", "pricing power", "low-price", "distress", "f9", "capex")):
            sc -= 25.0
    elif slot == "W5-02":
        # Leg A: Gross-margin pricing power + cash-backed R&D / operating leverage + capped F9
        if has_id or has_fm or has_ev or has_bm:
            sc -= 200.0
        if has_fin:
            sc += 80.0
        if has_gm_rd:
            sc += 75.0
        if has_wc and not has_gm_rd:
            sc -= 35.0
        if any(w in txt for w in ("gross margin", "pricing power", "r&d", "rd", "operating leverage", "capex", "self-fund", "distress", "low-price")):
            sc += 35.0
        if any(w in txt for w in ("working capital", "working-capital", "cash conversion", "receiv")):
            sc -= 25.0
    elif slot == "W5-03":
        # Leg B: Benchmark-relative near-high dwell & pullback x directional net ELG
        if has_fin or has_id or has_ev:
            sc -= 200.0
        if has_bm and has_fm:
            sc += 140.0
        elif has_bm:
            sc += 95.0
        elif has_elg and not has_val:
            sc += 55.0
        elif has_fm:
            sc += 30.0
        if "dv_ratio" in fs or "dv_ttm" in fs:
            sc -= 35.0
        if any(w in txt for w in ("near-high", "pullback", "dwell", "relative high", "bench_close", "benchmark", "breakout")):
            sc += 40.0
        if any(w in txt for w in ("dividend", "yield floor", "dv_ratio", "partial vol")):
            sc -= 20.0
    elif slot == "W5-04":
        # Leg B: Valuation-implied revision & dividend discount x governance events
        if has_fin or has_id or has_fm or has_bm:
            sc -= 200.0
        if has_ev and has_val:
            sc += 145.0
        elif has_val and not has_fm:
            sc += 50.0
        elif has_ev:
            sc += 45.0
        if has_unlock_pead and not has_val:
            sc -= 45.0
        if any(w in txt for w in ("implied", "valuation", "dividend", "payout", "ps_ttm", "pe_ttm", "rerating", "discount")):
            sc += 30.0
        if any(w in txt for w in ("unlock", "float_ratio", "vacuum", "forecast", "express", "pead")):
            sc -= 20.0
    elif slot == "W5-05":
        # Leg B: W4-03 upgraded — dv_ratio / 1/pb floor x directional net ELG + exact partial vol
        if has_fin or has_id or has_ev or has_bm:
            sc -= 200.0
        if has_val and has_elg:
            sc += 130.0
        elif has_val and has_fm:
            sc += 105.0
        elif has_elg:
            sc += 45.0
        if "dv_ratio" in fs or "dv_ttm" in fs or "pb" in fs:
            sc += 25.0
        if has_regbeta:
            sc += 25.0
        if any(w in txt for w in ("dividend", "book", "pb", "sponsor", "floor", "vol-clean", "partial vol")):
            sc += 25.0
        if any(w in txt for w in ("near-high", "pullback", "dwell", "bench_close")):
            sc -= 30.0
    elif slot == "W5-06":
        # Leg B: Pure event (unlock vacuum / governance / PEAD forecast & express), NO valuation multiples
        if has_fin or has_id or has_fm or has_bm:
            sc -= 200.0
        if has_val:
            sc -= 95.0
        if has_ev and not has_val:
            sc += 140.0
        elif has_ev:
            sc += 35.0
        if has_unlock_pead:
            sc += 55.0
        if any(w in txt for w in ("unlock", "overhang", "vacuum", "forecast", "express", "pead", "liquidity expansion")):
            sc += 35.0
    elif slot == "W5-07":
        # Leg C: Kurtosis-damped diffusion VoV + optional 0.35x partial vol control
        if has_fin or has_fm or has_ev or has_bm:
            sc -= 200.0
        if has_id:
            sc += 80.0
        else:
            sc -= 60.0
        if has_w507_id:
            sc += 55.0
        if has_regbeta:
            sc += 30.0
        if has_w508_id and not has_w507_id:
            sc -= 40.0
        if has_lag1 and not has_w507_id:
            sc -= 45.0
        if any(w in txt for w in ("kurt", "skew", "vwap", "path_efficiency", "diffusion", "tail")):
            sc += 30.0
        if any(w in txt for w in ("lag-1", "lag1", "autocorr", "continuous variation", "energy share")):
            sc -= 35.0
    elif slot == "W5-08":
        # Leg C: Lag-1 continuous variation energy share VoV (no benchmark)
        if has_fin or has_fm or has_ev or has_bm:
            sc -= 200.0
        if has_id:
            sc += 80.0
        else:
            sc -= 60.0
        if has_lag1:
            sc += 65.0
        if has_w508_id:
            sc += 50.0
        if has_w507_id and not has_lag1 and not has_w508_id:
            sc -= 35.0
        if any(w in txt for w in ("lag-1", "lag1", "autocorr", "continuous variation", "energy share", "continuity", "amihud")):
            sc += 35.0
        if any(w in txt for w in ("smart_vwap", "path_efficiency", "skew")):
            sc -= 20.0
    return sc


_MUTUALLY_EXCLUSIVE_WAVE5R2_GROUP_PAIRS: tuple[tuple[str, str], ...] = (
    ("fundamental", "intraday"),
    ("fundamental", "flow_margin"),
    ("fundamental", "event"),
    ("fundamental", "benchmark"),
    ("intraday", "flow_margin"),
    ("intraday", "event"),
    ("intraday", "benchmark"),
    ("flow_margin", "event"),
    ("benchmark", "event"),
)


def _batch_has_mutually_exclusive_groups(
    batch: list[dict[str, Any]],
    active_pids: list[int],
    slot_by_pid: dict[int, str],
) -> bool:
    """Return True if a same-second batch mixes items from mutually exclusive route groups."""
    if len(batch) <= 1:
        return False
    item_group_sets = [set(it.get("groups") or []) for it in batch]
    for grp_a, grp_b in _MUTUALLY_EXCLUSIVE_WAVE5R2_GROUP_PAIRS:
        has_only_a = any(grp_a in gs and grp_b not in gs for gs in item_group_sets)
        has_only_b = any(grp_b in gs and grp_a not in gs for gs in item_group_sets)
        if has_only_a and has_only_b:
            return True
    batch_union = set().union(*item_group_sets)
    if active_pids and batch_union:
        any_slot_compatible = any(
            not (WAVE5R2_SLOT_SPECS[slot_by_pid[pid]]["forbidden_groups"] & batch_union)
            for pid in active_pids
            if slot_by_pid.get(pid) in WAVE5R2_SLOT_SPECS
        )
        if not any_slot_compatible and len({frozenset(gs) for gs in item_group_sets}) > 1:
            return True
    return False


def attribute_wave5r2_items(
    items: list[dict[str, Any]],
    proposals: dict[int, dict[str, Any]],
    proposal_ids: list[int],
    slot_by_pid: dict[int, str],
    timeline: list[dict[str, Any]],
) -> tuple[dict[int, list[dict[str, Any]]], dict[str, Any]]:
    """Attribute Wave 5r2 items to target proposals with direct-ID lock or timeline+signature closure."""
    pwin = {
        pid: (
            parse_ts(proposals[pid]["job_progress"]["started_at"]),
            parse_ts(proposals[pid]["job_progress"]["finished_at"]) + 1.5,
        )
        for pid in proposal_ids
    }
    job_to_pid = {
        proposals[pid].get("job_id"): pid for pid in proposal_ids if proposals[pid].get("job_id") is not None
    }

    assigned: dict[int, list[dict[str, Any]]] = {pid: [] for pid in proposal_ids}
    untagged: list[dict[str, Any]] = []
    direct_locked_count = 0

    for it in items:
        explicit_pid = it.get("explicit_proposal_id")
        explicit_jid = it.get("explicit_job_id")
        if isinstance(explicit_pid, int) and explicit_pid in assigned:
            assigned[explicit_pid].append(it)
            direct_locked_count += 1
        elif explicit_jid in job_to_pid:
            assigned[job_to_pid[explicit_jid]].append(it)
            direct_locked_count += 1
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
                should_split = len(batch) > 8 or _batch_has_mutually_exclusive_groups(
                    batch, active, slot_by_pid
                )
                if not should_split:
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
                            key=lambda pid: score_item_for_wave5r2_slot(it, pid, slot_by_pid[pid], pwin)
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
                    if abs(ts_val - parse_ts(proposals[pid]["job_progress"]["finished_at"])) <= 1.5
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
                    compat_fin = [
                        pid
                        for pid in fin_match
                        if pid in cands
                        and sum(score_item_for_wave5r2_slot(it, pid, slot_by_pid[pid], pwin) for it in batch) >= 0.0
                    ]
                    if compat_fin:
                        cands = compat_fin

                def _batch_score(
                    pid: int,
                    _b: list[dict[str, Any]] = batch,
                    _rem_r: dict[int, int] = rem_r,
                    _adj_dr: dict[int, int] = adj_dr,
                    _b_idx: int = b_idx,
                ) -> float:
                    base = sum(score_item_for_wave5r2_slot(it, pid, slot_by_pid[pid], pwin) for it in _b)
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

        # Secondary exact-closure rebalance if a same-second accepted batch landed on a sibling slot
        gt_acc_map = {pid: int(proposals[pid]["job_progress"]["accepted_count"]) for pid in proposal_ids}
        for _ in range(16):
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
                    src_sc = score_item_for_wave5r2_slot(it, src, slot_by_pid[src], pwin)
                    for dst in under:
                        dst_sc = score_item_for_wave5r2_slot(it, dst, slot_by_pid[dst], pwin)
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

    acc_closure: dict[str, Any] = {}
    all_acc_exact = True
    for pid in proposal_ids:
        gt_acc = int(proposals[pid]["job_progress"]["accepted_count"])
        obs_acc = sum(1 for it in assigned[pid] if it["status"] == "accepted")
        exact = obs_acc == gt_acc
        all_acc_exact = all_acc_exact and exact
        acc_closure[str(pid)] = {
            "slot": slot_by_pid[pid],
            "observed_accepted": obs_acc,
            "ground_truth_accepted": gt_acc,
            "exact": exact,
            "observed_total_items": len(assigned[pid]),
            "generated_candidates": proposals[pid]["job_progress"]["generated_candidates"],
        }

    meta = {
        "method": (
            "direct_proposal_or_job_id_lock + round_batch_timestamp_clustering + active_window "
            "+ finished_at_lock + wave5r2_slot_field_signature + 60s_watch_timeline_deltas"
        ),
        "direct_locked_items": direct_locked_count,
        "heuristic_attributed_items": len(untagged),
        "all_routes_accepted_count_exact": all_acc_exact,
        "per_proposal_closure": acc_closure,
    }
    return assigned, meta


# ---------------------------------------------------------------------------
# Live Fetching & Watch Mode
# ---------------------------------------------------------------------------


def watch_proposals(
    proposal_ids: list[int],
    poll_seconds: int,
    timeout_minutes: int,
    timeline_path: Path,
) -> int:
    """Poll target Wave 5r2 proposals every `poll_seconds` until all enter terminal status."""
    if not proposal_ids:
        raise ValueError("--watch requires non-empty --proposal-ids (e.g. 52,53,54,55,56,57,58,59)")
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
                    "status": p.get("status"),
                    "title": p.get("title"),
                    "slot": resolve_wave5r2_slot(p),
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

        record = {
            "observed_at_utc": now_utc,
            "target_count": len(proposal_ids),
            "done_count": done_count,
            "proposals": snap_rows,
        }
        with timeline_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

        brief = " | ".join(
            f"{r['slot']}(p{r['id']}):{r['job_status']}({r['rounds_completed']}/{r['max_rounds']},"
            f"g={r['generated_candidates']},a={r['accepted_count']})"
            for r in snap_rows
        )
        print(f"[{now_utc}] done={done_count}/{len(proposal_ids)} | {brief}", flush=True)

        if done_count == len(proposal_ids):
            print("ALL_WAVE5R2_TERMINAL_JSON=" + json.dumps(record, ensure_ascii=False), flush=True)
            return 0
        if time.monotonic() - start_ts >= max_wait_secs:
            print("TIMEOUT_REACHED_JSON=" + json.dumps(record, ensure_ascii=False), flush=True)
            return 2
        time.sleep(poll_seconds)


def _fetch_live_bundle(
    proposal_ids: list[int],
    baseline_max_expr_id: int,
    prerun: dict[str, Any],
) -> dict[str, Any]:
    if not proposal_ids:
        raise ValueError("Live audit requires --proposal-ids (e.g. 52,53,54,55,56,57,58,59)")
    queries: dict[str, list[str]] = {
        "caps": ["capabilities"],
        "whoami": ["auth", "whoami"],
        "arena4_show": ["mining-arena", "show", str(OFFICIAL_ARENA_ID)],
        "arenas_list": ["mining-arena", "list"],
        "wm_all": [
            "factor",
            "list",
            "--market",
            "cn_a",
            "--max-discovery-end-date",
            "2024-12-31",
            "--exclude-source",
            "manual",
            "--limit",
            "1",
        ],
        "wm_expr": [
            "factor",
            "list",
            "--market",
            "cn_a",
            "--kind",
            "expr",
            "--max-discovery-end-date",
            "2024-12-31",
            "--exclude-source",
            "manual",
            "--limit",
            "1",
        ],
        "nm_all": ["factor", "list", "--market", "cn_a", "--exclude-source", "manual", "--limit", "1"],
        "nm_expr": ["factor", "list", "--market", "cn_a", "--kind", "expr", "--exclude-source", "manual", "--limit", "1"],
        "all_all": ["factor", "list", "--market", "cn_a", "--limit", "1"],
        "all_expr": ["factor", "list", "--market", "cn_a", "--kind", "expr", "--limit", "1"],
        "latest_all": ["factor", "list", "--market", "cn_a", "--sort", "id", "--order", "desc", "--limit", "15"],
        "a1_all": ["factor", "list", "--arena", "1", "--limit", "1"],
        "a1_expr": ["factor", "list", "--arena", "1", "--kind", "expr", "--limit", "1"],
        "a2_all": ["factor", "list", "--arena", "2", "--limit", "1"],
        "a2_expr": ["factor", "list", "--arena", "2", "--kind", "expr", "--limit", "1"],
        "a3_all": ["factor", "list", "--arena", "3", "--limit", "1"],
        "a3_expr": ["factor", "list", "--arena", "3", "--kind", "expr", "--limit", "1"],
        "a4_expr": ["factor", "list", "--arena", "4", "--kind", "expr", "--limit", "1"],
    }
    for pid in proposal_ids:
        queries[f"p{pid}"] = ["llm-mine", "show", str(pid)]

    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = {k: ex.submit(run_cli_json, v) for k, v in queries.items()}
        res = {k: f.result() for k, f in futs.items()}

    # Optional read-only `tasks show` for compute metrics (graceful fallback if unavailable)
    task_meta: dict[int, dict[str, Any]] = {}
    task_queries = {
        pid: res[f"p{pid}"].get("task_id") or res[f"p{pid}"].get("job_id") for pid in proposal_ids
    }
    with ThreadPoolExecutor(max_workers=8) as ex:
        tfuts = {
            pid: ex.submit(run_cli_json, ["tasks", "show", str(tid)])
            for pid, tid in task_queries.items()
            if tid is not None
        }
        for pid, fut in tfuts.items():
            try:
                task_meta[pid] = fut.result()
            except Exception:  # noqa: BLE001
                task_meta[pid] = {}

    with ThreadPoolExecutor(max_workers=4) as ex:
        fut_a4_factors = ex.submit(
            fetch_paged,
            ["factor", "list", "--arena", str(OFFICIAL_ARENA_ID), "--sort", "id", "--order", "asc"],
        )
        fut_a4_rejs = ex.submit(fetch_paged, ["mining-arena", "rejections", str(OFFICIAL_ARENA_ID)])
        fut_new_expr = ex.submit(fetch_new_expr_factors_meta, baseline_max_expr_id)
        fut_sentinels = ex.submit(fetch_sentinel_metadata, prerun["arena1_only_watermark_sentinels"])
        arena4_factors_raw = fut_a4_factors.result()
        arena4_rejections = fut_a4_rejs.result()
        new_expr_meta_raw, latest_5_expr = fut_new_expr.result()
        sentinels_post = fut_sentinels.result()

    return {
        "res": res,
        "proposals": {pid: res[f"p{pid}"] for pid in proposal_ids},
        "task_meta": task_meta,
        "arena4_factors_raw": arena4_factors_raw,
        "arena4_rejections": arena4_rejections,
        "new_expr_meta_raw": new_expr_meta_raw,
        "latest_5_expr": latest_5_expr,
        "sentinels_post": sentinels_post,
    }


# ---------------------------------------------------------------------------
# Core Wave 5r2 Audit Engine (Live CLI & Offline Dry-Run Fixture)
# ---------------------------------------------------------------------------


def _summarize_subset(rows: list[dict[str, Any]]) -> dict[str, Any]:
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
        "rank_ic_1d": stats_block([r["rank_ic_1d"] for r in rows]),
        "ir": stats_block([r["ir"] for r in rows]),
        "margin_bps": stats_block([r["margin_bps"] for r in rows]),
        "top5_ann_excess_5d": stats_block([r["top5_ann_excess_5d"] for r in rows]),
        "accepted_corr_vol": stats_block([r["corr_vol"] for r in acc]),
        "accepted_corr_liq": stats_block([r["corr_liq"] for r in acc]),
        "accepted_ids": [r["id"] for r in acc],
    }


def _build_turnover_bins(eval_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    bins = [
        ("[0.00, 0.02)", 0.0, 0.02, False),
        ("[0.02, 0.03)", 0.02, 0.03, False),
        ("[0.03, 0.035)", 0.03, 0.035, False),
        ("[0.035, 0.085]", 0.035, 0.085, True),
        ("(0.085, 0.10)", 0.085, 0.10, False),
        ("[0.10, 0.12]", 0.10, 0.12, True),
        ("(0.12, +inf)", 0.12, 1e9, False),
    ]
    out: list[dict[str, Any]] = []
    n_total = len(eval_rows)
    for label, lo, hi, inclusive_hi in bins:
        if label == "(0.085, 0.10)":
            sub = [r for r in eval_rows if lo < r["two_sided_turnover"] < hi]
        elif label == "(0.12, +inf)":
            sub = [r for r in eval_rows if r["two_sided_turnover"] > lo]
        elif inclusive_hi:
            sub = [r for r in eval_rows if lo <= r["two_sided_turnover"] <= hi]
        else:
            sub = [r for r in eval_rows if lo <= r["two_sided_turnover"] < hi]
        acc = [r for r in sub if r["status"] == "accepted"]
        ir_ok = [r for r in sub if r["ir"] >= GATE_IR]
        ic_ok = [r for r in sub if r["rank_ic_1d"] >= GATE_RANK_IC_1D]
        both = [r for r in ir_ok if r["rank_ic_1d"] >= GATE_RANK_IC_1D]
        out.append(
            {
                "bin": label,
                "count": len(sub),
                "share": _safe_rate(len(sub), n_total),
                "accepted_count": len(acc),
                "accepted_rate": _safe_rate(len(acc), len(sub)),
                "ic1_ge_0_015_rate": _safe_rate(len(ic_ok), len(sub)),
                "ir_ge_0_80_count": len(ir_ok),
                "ir_ge_0_80_rate": _safe_rate(len(ir_ok), len(sub)),
                "p_ic1_given_ir": _safe_rate(len(both), len(ir_ok)),
                "median_cvol": round(median([r["corr_vol"] for r in sub]), 4) if sub else None,
                "median_csz": round(median([r["corr_size"] for r in sub]), 4) if sub else None,
                "median_cliq": round(median([r["corr_liq"] for r in sub]), 4) if sub else None,
                "median_top5_5d": round(median([r["top5_ann_excess_5d"] for r in sub]), 4) if sub else None,
            }
        )
    return out


def run_audit_from_bundle(
    *,
    bundle: dict[str, Any],
    proposal_ids: list[int],
    prerun: dict[str, Any],
    stage2: dict[str, Any],
    wave1_snap: dict[str, Any],
    wave2_snap: dict[str, Any],
    wave3_snap: dict[str, Any],
    wave4_snap: dict[str, Any],
    timeline: list[dict[str, Any]],
    prerun_path: Path,
    stage2_path: Path,
    wave1_path: Path,
    wave2_path: Path,
    wave3_path: Path,
    wave4_path: Path,
    postrun_write_path: Path | None = None,
    wave5r2_max_factor_id: int | None = None,
    wave5r2_max_candidate_id: int | None = None,
) -> dict[str, Any]:
    """Execute full Wave 5r2 audit, F-6/F-7 verdict scoring, and 7-stage PR #256 check."""
    res = bundle["res"]
    proposals_raw = bundle["proposals"]
    proposals: dict[int, dict[str, Any]] = {int(k): v for k, v in proposals_raw.items()}
    task_meta: dict[int, dict[str, Any]] = {int(k): v for k, v in (bundle.get("task_meta") or {}).items()}
    if not proposal_ids:
        proposal_ids = sorted(proposals.keys())

    arena4_factors_raw: list[dict[str, Any]] = bundle["arena4_factors_raw"]
    arena4_rejections: list[dict[str, Any]] = bundle["arena4_rejections"]
    new_expr_meta_raw: list[dict[str, Any]] = bundle["new_expr_meta_raw"]
    latest_5_expr: list[dict[str, Any]] = bundle["latest_5_expr"]
    sentinels_post: list[dict[str, Any]] = bundle["sentinels_post"]

    # Historical watermark baselines (6 prior stages locked)
    baseline_wm_expr = int(prerun["watermark_counts"]["cn_a_le_2024_12_31_exclude_manual_expr"]["total"])
    baseline_nm_expr = int(prerun["watermark_counts"]["cn_a_exclude_manual_expr"]["total"])
    baseline_max_expr_id = int(prerun["id_high_water"]["max_factor_id_expr"])
    stage2_wm_expr = int(stage2["watermark_counts"]["cn_a_le_2024_12_31_exclude_manual_expr"]["total"])
    wave1_wm_expr = int(wave1_snap["watermark_counts"]["cn_a_le_2024_12_31_exclude_manual_expr"])
    wave2_wm_expr = int(wave2_snap["watermark_reconciliation"]["wave2_isolated_compliant_expr"])
    wave3_wm_expr = int(wave3_snap["watermark_reconciliation"]["wave3_isolated_compliant_expr"])
    wave4_wm_expr = int(wave4_snap["watermark_reconciliation"]["wave4_isolated_compliant_expr"])
    wave4_max_factor_id = int(wave4_snap["id_high_water"]["wave4_max_factor_id_expr"])
    wave4_max_cand_id = WAVE4_MAX_CANDIDATE_ID

    prior_watermarks_locked = (
        (baseline_wm_expr, stage2_wm_expr, wave1_wm_expr, wave2_wm_expr, wave3_wm_expr, wave4_wm_expr)
        == EXPECTED_PRE_WAVE5R2_WATERMARKS
        and baseline_max_expr_id == BASELINE_MAX_FACTOR_ID
        and wave4_max_factor_id == WAVE4_MAX_FACTOR_ID
    )

    # Atomic cutoff ID synchronized to `res["nm_expr"]["total"]`
    expected_new_at_res = int(res["nm_expr"]["total"]) - baseline_nm_expr
    new_expr_sorted = sorted(new_expr_meta_raw, key=lambda m: m["id"])
    if len(new_expr_sorted) >= expected_new_at_res > 0:
        snapshot_cutoff_expr_id = new_expr_sorted[expected_new_at_res - 1]["id"]
    else:
        snapshot_cutoff_expr_id = new_expr_sorted[-1]["id"] if new_expr_sorted else wave4_max_factor_id

    effective_wave5r2_max_fid = (
        wave5r2_max_factor_id if wave5r2_max_factor_id is not None else snapshot_cutoff_expr_id
    )
    new_expr_meta = [m for m in new_expr_sorted if m["id"] <= snapshot_cutoff_expr_id]

    caps = res["caps"]
    whoami = res["whoami"]
    arena4_show = res["arena4_show"]

    field_to_group = {
        f["name"]: f["field_group"]
        for f in caps.get("factor_dsl", {}).get("builtin_fields", [])
        if "cn_a" in f.get("markets", [])
    }

    # STRICT BLIND GUARD: strip eval from any historical rehit factor (`id <= 66236`) immediately!
    arena4_factors: list[dict[str, Any]] = []
    for it in arena4_factors_raw:
        fid = it["factor"]["id"]
        if isinstance(fid, int) and fid <= baseline_max_expr_id:
            arena4_factors.append({"factor": it["factor"], "arena_ids": it.get("arena_ids"), "eval": None})
        else:
            arena4_factors.append(it)

    # --- PR #256 P1 + P2 6th (7-Stage) Watermark Audit ---
    post_wm_all = int(res["wm_all"]["total"])
    post_wm_expr = int(res["wm_expr"]["total"])
    post_nm_all = int(res["nm_all"]["total"])
    post_nm_expr = int(res["nm_expr"]["total"])
    post_all_all = int(res["all_all"]["total"])
    post_all_expr = int(res["all_expr"]["total"])
    manual_expr_count = post_all_expr - post_nm_expr
    manual_all_count = post_all_all - post_nm_all

    delta_wm_vs_prerun = post_wm_expr - baseline_wm_expr
    delta_nm_vs_prerun = post_nm_expr - baseline_nm_expr
    delta_wm_vs_wave4 = post_wm_expr - wave4_wm_expr

    arena4_meta_all = [extract_meta(it) for it in arena4_factors]
    arena4_meta_cutoff = [
        m for m in arena4_meta_all if isinstance(m["id"], int) and m["id"] <= snapshot_cutoff_expr_id
    ]
    arena4_new_cutoff = [m for m in arena4_meta_cutoff if m["id"] > baseline_max_expr_id]
    arena4_pilot = [m for m in arena4_new_cutoff if m["id"] <= PILOT_MAX_FACTOR_ID]
    arena4_wave1_meta = [m for m in arena4_new_cutoff if PILOT_MAX_FACTOR_ID < m["id"] <= WAVE1_MAX_FACTOR_ID]
    arena4_wave2_meta = [m for m in arena4_new_cutoff if WAVE1_MAX_FACTOR_ID < m["id"] <= WAVE2_MAX_FACTOR_ID]
    arena4_wave3_meta = [m for m in arena4_new_cutoff if WAVE2_MAX_FACTOR_ID < m["id"] <= WAVE3_MAX_FACTOR_ID]
    arena4_wave4_meta = [m for m in arena4_new_cutoff if WAVE3_MAX_FACTOR_ID < m["id"] <= wave4_max_factor_id]
    arena4_wave5r2_meta = [
        m for m in arena4_new_cutoff if wave4_max_factor_id < m["id"] <= effective_wave5r2_max_fid
    ]
    arena4_wave5r2_llm_meta = [m for m in arena4_wave5r2_meta if m.get("source") == "llm"]
    arena4_wave5r2_gp_meta = [m for m in arena4_wave5r2_meta if m.get("source") == "gp"]
    arena4_wave5r2_other_source_meta = [
        m for m in arena4_wave5r2_meta if m.get("source") not in VALID_ARENA4_SOURCES
    ]
    arena4_inflight_wave6_meta = [m for m in arena4_new_cutoff if m["id"] > effective_wave5r2_max_fid]

    arena4_rehit = [m for m in arena4_meta_all if isinstance(m["id"], int) and m["id"] <= baseline_max_expr_id]
    arena4_rehit_acc = [m for m in arena4_rehit if m["status"] == "accepted"]
    arena4_rehit_rej = [m for m in arena4_rehit if m["status"] == "rejected"]

    all_new_compliant_valid_source = all(
        m["discovery_end_date"] == "2024-12-31" and m["source"] in VALID_ARENA4_SOURCES for m in arena4_new_cutoff
    )
    llm_gp_partition_exact = (
        len(arena4_wave5r2_meta) == len(arena4_wave5r2_llm_meta) + len(arena4_wave5r2_gp_meta)
        and len(arena4_wave5r2_other_source_meta) == 0
    )
    new_expr_ids_match_arena4 = sorted(m["id"] for m in new_expr_meta) == sorted(m["id"] for m in arena4_new_cutoff)

    rehit_rejected_tightened = [
        m
        for m in arena4_rehit_rej
        if isinstance(m["discovery_end_date"], str) and m["discovery_end_date"] <= "2024-12-31"
    ]
    rehit_accepted_tightened = [
        m
        for m in arena4_rehit_acc
        if isinstance(m["discovery_end_date"], str) and m["discovery_end_date"] <= "2024-12-31"
    ]
    expected_delta_wm_expr = len(arena4_new_cutoff) + len(rehit_accepted_tightened)
    wave5r2_isolated_compliant_expr = wave4_wm_expr + len(arena4_wave5r2_llm_meta) + len(arena4_wave5r2_gp_meta)
    manual_constant_116 = manual_expr_count == EXPECTED_MANUAL_COUNT and manual_all_count == EXPECTED_MANUAL_COUNT

    watermark_closure_exact = (
        prior_watermarks_locked
        and llm_gp_partition_exact
        and post_wm_all == post_wm_expr
        and manual_constant_116
        and delta_wm_vs_prerun == expected_delta_wm_expr
        and delta_nm_vs_prerun == len(arena4_new_cutoff)
        and delta_wm_vs_wave4
        == len(arena4_wave5r2_llm_meta)
        + len(arena4_wave5r2_gp_meta)
        + len(arena4_inflight_wave6_meta)
        + len(rehit_accepted_tightened)
        and (
            len(arena4_pilot),
            len(arena4_wave1_meta),
            len(arena4_wave2_meta),
            len(arena4_wave3_meta),
            len(arena4_wave4_meta),
        )
        == EXPECTED_PRE_WAVE5R2_COUNTS
        and len(arena4_rehit) == 0
    )

    sentinels_all_intact = len(sentinels_post) == 10 and all(
        s.get("intact") is True and s.get("discovery_end_date") == "2026-12-04" for s in sentinels_post
    )

    arenas_live_map = {a["arena"]["id"]: a for a in res["arenas_list"].get("items", [])}
    arena_123_unchanged: dict[str, bool] = {}
    for pre_a in prerun["arenas"]:
        aid = pre_a["arena_id"]
        if aid == OFFICIAL_ARENA_ID:
            continue
        live_a = arenas_live_map[aid]
        arena_123_unchanged[f"arena_{aid}_unchanged"] = (
            live_a["job_count"] == pre_a["job_count"]
            and live_a["accepted_factor_count"] == pre_a["accepted_factor_count"]
            and live_a["rejected_factor_count"] == pre_a["rejected_factor_count"]
        )

    wave1_rejs = [
        r for r in arena4_rejections if PILOT_MAX_CANDIDATE_ID < (r.get("candidate_id") or 0) <= WAVE1_MAX_CANDIDATE_ID
    ]
    wave2_rejs = [
        r for r in arena4_rejections if WAVE1_MAX_CANDIDATE_ID < (r.get("candidate_id") or 0) <= WAVE2_MAX_CANDIDATE_ID
    ]
    wave3_rejs = [
        r for r in arena4_rejections if WAVE2_MAX_CANDIDATE_ID < (r.get("candidate_id") or 0) <= WAVE3_MAX_CANDIDATE_ID
    ]
    wave4_rejs = [
        r for r in arena4_rejections if WAVE3_MAX_CANDIDATE_ID < (r.get("candidate_id") or 0) <= wave4_max_cand_id
    ]
    if wave5r2_max_candidate_id is not None:
        wave5r2_rejs = [
            r
            for r in arena4_rejections
            if wave4_max_cand_id < (r.get("candidate_id") or 0) <= wave5r2_max_candidate_id
        ]
        inflight_wave6_rejs = [r for r in arena4_rejections if (r.get("candidate_id") or 0) > wave5r2_max_candidate_id]
    else:
        wave5r2_rejs = [r for r in arena4_rejections if (r.get("candidate_id") or 0) > wave4_max_cand_id]
        inflight_wave6_rejs = []

    wave5r2_rejs_llm = [r for r in wave5r2_rejs if r.get("origin") == "llm"]
    wave5r2_rejs_gp = [r for r in wave5r2_rejs if r.get("origin") == "gp"]
    wave5r2_rejs_other_origin = [r for r in wave5r2_rejs if r.get("origin") not in VALID_ARENA4_SOURCES]

    all_rej_reasons = Counter(r.get("reason") for r in arena4_rejections)
    wave5r2_rej_reasons = Counter(r.get("reason") for r in wave5r2_rejs)
    wave5r2_llm_rej_reasons = Counter(r.get("reason") for r in wave5r2_rejs_llm)
    wave5r2_gp_rej_reasons = Counter(r.get("reason") for r in wave5r2_rejs_gp)
    wave5r2_failure_tags: Counter[str] = Counter()
    wave5r2_llm_failure_tags: Counter[str] = Counter()
    wave5r2_gp_failure_tags: Counter[str] = Counter()
    anomaly_errors: list[dict[str, Any]] = []
    for r in arena4_rejections:
        reason = str(r.get("reason") or "")
        sj_raw = r.get("summary_json") or ""
        if any(
            tok in (reason + sj_raw).lower()
            for tok in ("toocomplex", "stored_equivalent_expr", "parse_error", "runtime_error")
        ):
            anomaly_errors.append({"candidate_id": r.get("candidate_id"), "reason": reason, "summary_json": sj_raw})
    for r in wave5r2_rejs:
        sj_raw = r.get("summary_json") or ""
        if sj_raw:
            fls = json.loads(sj_raw).get("failures", [])
            for fl in fls:
                wave5r2_failure_tags[fl] += 1
                if r.get("origin") == "llm":
                    wave5r2_llm_failure_tags[fl] += 1
                elif r.get("origin") == "gp":
                    wave5r2_gp_failure_tags[fl] += 1

    p1_checks: dict[str, bool] = {
        "all_new_arena4_compliant_and_valid_source": all_new_compliant_valid_source,
        "llm_gp_source_partition_exact": llm_gp_partition_exact,
        "new_expr_ids_exact_match_arena4": new_expr_ids_match_arena4,
        "zero_rehit_historical": len(arena4_rehit) == 0,
        "zero_rehit_rejected_tightened": len(rehit_rejected_tightened) == 0,
        "watermark_delta_100pct_closed_7_stages": watermark_closure_exact,
        "manual_count_constant_116": manual_constant_116,
        "sentinels_10_of_10_intact": sentinels_all_intact,
        "arenas_1_2_3_unchanged": all(arena_123_unchanged.values()),
    }
    p2_checks: dict[str, bool] = {
        "zero_toocomplex_or_equivalent_expr_or_crash_errors": len(anomaly_errors) == 0,
        "all_arena_rejections_valid_business_reasons": all(
            r.get("reason") in {"quality_failed", "too_correlated"} for r in arena4_rejections
        ),
        "wave5r2_rejections_valid_origin": len(wave5r2_rejs_other_origin) == 0,
    }

    # --- Build strictly metadata-only Wave 5r2 audit snapshot JSON (ZERO "eval" keys!) ---
    arena4_acc_all = [it for it in arena4_factors if it["factor"]["status"] == "accepted"]
    arena4_rej_all = [it for it in arena4_factors if it["factor"]["status"] == "rejected"]
    arena_factor_totals = {
        1: (res["a1_all"], res["a1_expr"]),
        2: (res["a2_all"], res["a2_expr"]),
        3: (res["a3_all"], res["a3_expr"]),
        4: (
            {
                "total": len(arena4_factors),
                "status_counts": {
                    "accepted": len(arena4_acc_all),
                    "draft": 0,
                    "evaluated": 0,
                    "rejected": len(arena4_rej_all),
                    "total": len(arena4_factors),
                },
            },
            res["a4_expr"],
        ),
    }
    arenas_snap = []
    for aid in (1, 2, 3, 4):
        live = arenas_live_map[aid]
        a = live["arena"]
        fl_all, fl_expr = arena_factor_totals[aid]
        arenas_snap.append(
            {
                "arena_id": aid,
                "name": a["name"],
                "status": a["status"],
                "start_date": a["start_date"],
                "end_date": a["end_date"],
                "fee_bps": a["fee_bps"],
                "neutralize": a["neutralize"],
                "benchmark": a["benchmark"],
                "max_two_sided_turnover": a["max_two_sided_turnover"],
                "min_rank_autocorr_1d": a["min_rank_autocorr_1d"],
                "job_count": live["job_count"],
                "active_task_count": live["active_task_count"],
                "is_locked": arena4_show.get("is_locked") if aid == OFFICIAL_ARENA_ID else live.get("is_locked"),
                "accepted_factor_count": live["accepted_factor_count"],
                "rejected_factor_count": live["rejected_factor_count"],
                "factor_list_total": fl_all["total"],
                "factor_list_expr_total": fl_expr["total"],
            }
        )

    slot_by_pid = {pid: resolve_wave5r2_slot(proposals[pid]) for pid in proposal_ids}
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
            f"v2-M2 Wave 5r2 (proposals {proposal_ids}) post-run PR #256 6th (7-stage) watermark "
            "zero-leakage audit snapshot (strictly metadata-only, ZERO eval keys anywhere)"
        ),
        "baseline_snapshot_path": str(prerun_path),
        "stage2_snapshot_path": str(stage2_path),
        "wave1_snapshot_path": str(wave1_path),
        "wave2_snapshot_path": str(wave2_path),
        "wave3_snapshot_path": str(wave3_path),
        "wave4_snapshot_path": str(wave4_path),
        "environment": {
            "server_build_id": caps.get("build_id"),
            "server_version": caps.get("server_version"),
            "protocol_version": caps.get("protocol_version"),
            "auth_role": whoami.get("role"),
            "auth_username": whoami.get("username"),
        },
        "wave5r2_proposals_summary": proposals_meta_snap,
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
            "baseline_max_factor_id_expr": baseline_max_expr_id,
            "stage2_pilot_max_factor_id_expr": PILOT_MAX_FACTOR_ID,
            "wave1_max_factor_id_expr": WAVE1_MAX_FACTOR_ID,
            "wave2_max_factor_id_expr": WAVE2_MAX_FACTOR_ID,
            "wave3_max_factor_id_expr": WAVE3_MAX_FACTOR_ID,
            "wave4_max_factor_id_expr": wave4_max_factor_id,
            "wave5r2_max_factor_id_expr": effective_wave5r2_max_fid,
            "snapshot_cutoff_factor_id_expr": snapshot_cutoff_expr_id,
            "post_wave5r2_max_factor_id_all": latest_all_meta[0]["id"] if latest_all_meta else None,
            "post_wave5r2_max_factor_id_expr": latest_5_expr[0]["id"] if latest_5_expr else None,
            "latest_5_factors_expr": latest_5_expr,
            "new_expr_gt_66236_at_cutoff_total": len(new_expr_meta),
            "new_expr_pilot_count": len(arena4_pilot),
            "new_expr_wave1_count": len(arena4_wave1_meta),
            "new_expr_wave2_count": len(arena4_wave2_meta),
            "new_expr_wave3_count": len(arena4_wave3_meta),
            "new_expr_wave4_count": len(arena4_wave4_meta),
            "new_expr_wave5r2_count": len(arena4_wave5r2_meta),
            "new_expr_wave5r2_llm_count": len(arena4_wave5r2_llm_meta),
            "new_expr_wave5r2_gp_count": len(arena4_wave5r2_gp_meta),
            "new_expr_wave5r2_other_source_count": len(arena4_wave5r2_other_source_meta),
            "new_expr_wave5r2_llm_accepted_count": sum(
                1 for m in arena4_wave5r2_llm_meta if m.get("status") == "accepted"
            ),
            "new_expr_wave5r2_gp_accepted_count": sum(
                1 for m in arena4_wave5r2_gp_meta if m.get("status") == "accepted"
            ),
            "new_expr_inflight_wave6_plus_count": len(arena4_inflight_wave6_meta),
            "new_expr_wave5r2_id_range": [
                min(m["id"] for m in arena4_wave5r2_meta),
                max(m["id"] for m in arena4_wave5r2_meta),
            ]
            if arena4_wave5r2_meta
            else [],
            "new_expr_wave5r2_llm_id_range": [
                min(m["id"] for m in arena4_wave5r2_llm_meta),
                max(m["id"] for m in arena4_wave5r2_llm_meta),
            ]
            if arena4_wave5r2_llm_meta
            else [],
            "new_expr_wave5r2_gp_id_range": [
                min(m["id"] for m in arena4_wave5r2_gp_meta),
                max(m["id"] for m in arena4_wave5r2_gp_meta),
            ]
            if arena4_wave5r2_gp_meta
            else [],
            "new_expr_inflight_wave6_id_range": [
                min(m["id"] for m in arena4_inflight_wave6_meta),
                max(m["id"] for m in arena4_inflight_wave6_meta),
            ]
            if arena4_inflight_wave6_meta
            else [],
        },
        "rehit_historical_factors_le_66236": arena4_rehit,
        "arena1_only_watermark_sentinels_postrun": sentinels_post,
        "arena4_rejections_summary": {
            "total_all": len(arena4_rejections),
            "pilot_count": (
                len(arena4_rejections)
                - len(wave1_rejs)
                - len(wave2_rejs)
                - len(wave3_rejs)
                - len(wave4_rejs)
                - len(wave5r2_rejs)
                - len(inflight_wave6_rejs)
            ),
            "wave1_count": len(wave1_rejs),
            "wave2_count": len(wave2_rejs),
            "wave3_count": len(wave3_rejs),
            "wave4_count": len(wave4_rejs),
            "wave5r2_count": len(wave5r2_rejs),
            "wave5r2_llm_count": len(wave5r2_rejs_llm),
            "wave5r2_gp_count": len(wave5r2_rejs_gp),
            "wave5r2_other_origin_count": len(wave5r2_rejs_other_origin),
            "inflight_wave6_plus_count": len(inflight_wave6_rejs),
            "wave5r2_candidate_id_range": [
                min(r["candidate_id"] for r in wave5r2_rejs),
                max(r["candidate_id"] for r in wave5r2_rejs),
            ]
            if wave5r2_rejs
            else [],
            "all_reasons": dict(all_rej_reasons),
            "wave5r2_reasons": dict(wave5r2_rej_reasons),
            "wave5r2_llm_reasons": dict(wave5r2_llm_rej_reasons),
            "wave5r2_gp_reasons": dict(wave5r2_gp_rej_reasons),
            "wave5r2_failure_tags": dict(wave5r2_failure_tags.most_common()),
            "wave5r2_llm_failure_tags": dict(wave5r2_llm_failure_tags.most_common()),
            "wave5r2_gp_failure_tags": dict(wave5r2_gp_failure_tags.most_common()),
            "anomaly_errors": anomaly_errors,
        },
        "watermark_reconciliation": {
            "baseline_prerun_compliant_expr": baseline_wm_expr,
            "stage2_postpilot_compliant_expr": stage2_wm_expr,
            "wave1_postrun_compliant_expr": wave1_wm_expr,
            "wave2_isolated_compliant_expr": wave2_wm_expr,
            "wave3_isolated_compliant_expr": wave3_wm_expr,
            "wave4_isolated_compliant_expr": wave4_wm_expr,
            "wave5r2_isolated_compliant_expr": wave5r2_isolated_compliant_expr,
            "post_snapshot_compliant_expr": post_wm_expr,
            "seven_stage_progression": [
                baseline_wm_expr,
                stage2_wm_expr,
                wave1_wm_expr,
                wave2_wm_expr,
                wave3_wm_expr,
                wave4_wm_expr,
                wave5r2_isolated_compliant_expr,
            ],
            "delta_compliant_vs_prerun": delta_wm_vs_prerun,
            "delta_compliant_vs_wave4": delta_wm_vs_wave4,
            "baseline_prerun_non_manual_expr": baseline_nm_expr,
            "post_snapshot_non_manual_expr": post_nm_expr,
            "delta_non_manual_vs_prerun": delta_nm_vs_prerun,
            "manual_expr_count": manual_expr_count,
            "manual_all_count": manual_all_count,
            "new_arena4_at_cutoff_total_expr": len(arena4_new_cutoff),
            "new_arena4_pilot_expr": len(arena4_pilot),
            "new_arena4_wave1_expr": len(arena4_wave1_meta),
            "new_arena4_wave2_expr": len(arena4_wave2_meta),
            "new_arena4_wave3_expr": len(arena4_wave3_meta),
            "new_arena4_wave4_expr": len(arena4_wave4_meta),
            "new_arena4_wave5r2_expr": len(arena4_wave5r2_meta),
            "llm_new_expr": len(arena4_wave5r2_llm_meta),
            "gp_new_expr": len(arena4_wave5r2_gp_meta),
            "new_arena4_wave5r2_llm_expr": len(arena4_wave5r2_llm_meta),
            "new_arena4_wave5r2_gp_expr": len(arena4_wave5r2_gp_meta),
            "new_arena4_inflight_wave6_plus_expr": len(arena4_inflight_wave6_meta),
            "rehit_historical_count": len(arena4_rehit),
            "rehit_historical_accepted_count": len(arena4_rehit_acc),
            "rehit_historical_rejected_count": len(arena4_rehit_rej),
            "rehit_over_watermark_accepted_tightened": len(rehit_accepted_tightened),
            "rehit_over_watermark_rejected_tightened": len(rehit_rejected_tightened),
            "expected_delta_compliant_vs_prerun": expected_delta_wm_expr,
            "closure_exact": watermark_closure_exact,
        },
        "p1_checks": p1_checks,
        "p2_checks": p2_checks,
    }

    no_eval_in_snapshot = not contains_forbidden_key(audit_snapshot, "eval")
    p1_checks["postrun_snapshot_zero_eval_keys"] = no_eval_in_snapshot
    audit_snapshot["p1_checks"] = p1_checks
    assert_snapshot_zero_eval_keys(audit_snapshot)

    if postrun_write_path is not None:
        write_audit_snapshot_checked(audit_snapshot, postrun_write_path)

    # --- Per-Route Wave 5r2 LLM Attribution & F-6 / F-7 Forensics (STRICT source=="llm" & origin=="llm") ---
    wave5r2_items: list[dict[str, Any]] = []
    excluded_gp_factor_ids: list[int] = []
    excluded_other_factor_ids: list[int] = []
    for it in arena4_factors:
        f = it["factor"]
        fid = f["id"]
        if not isinstance(fid, int) or fid <= wave4_max_factor_id or fid > effective_wave5r2_max_fid:
            continue
        src = f.get("source")
        if src != "llm":
            if src == "gp":
                excluded_gp_factor_ids.append(fid)
            else:
                excluded_other_factor_ids.append(fid)
            continue
        expr = f.get("expr_toml", "")
        fs, gs = detect_fields_and_groups(expr, field_to_group)
        if not gs and f.get("field_groups"):
            gs = sorted(set(f["field_groups"]))
        vc = analyze_wave5r2_vol_compliance(expr)
        wave5r2_items.append(
            {
                "kind": "F",
                "engine_source": "llm",
                "status": f["status"],
                "id": fid,
                "name": f["name"],
                "created_at": f["created_at"],
                "ts": parse_ts(f["created_at"]),
                "fields": fs,
                "groups": gs,
                "raw_field_groups": f.get("field_groups") or [],
                "expr": expr,
                "text": (f.get("description") or "") + " " + f.get("name", ""),
                "description": f.get("description") or "",
                "source_model": f.get("source_model"),
                "eval": it.get("eval"),
                "reason": None,
                "summary_json": None,
                "explicit_proposal_id": it.get("proposal_id") or f.get("proposal_id"),
                "explicit_job_id": it.get("job_id") or f.get("job_id"),
                "vol_compliance": vc,
                "vov_subset": analyze_vov_and_partial_vol_subset(expr, vc),
                "t1_t2_primitives": detect_t1_t2_native_primitives(expr),
                "strict_additive_tail": has_strict_additive_cap_vol_tail(expr),
                "antiflip": analyze_wave5r2_antiflip_compliance(expr),
                "f4_lag": analyze_calibrated_f4_lag_structure(expr),
                "f9_capped": analyze_f9_capped_soft_discount(expr),
            }
        )

    for r in wave5r2_rejs_llm:
        expr = r.get("expr_toml", "")
        fs, gs = detect_fields_and_groups(expr, field_to_group)
        vc = analyze_wave5r2_vol_compliance(expr)
        wave5r2_items.append(
            {
                "kind": "R",
                "engine_source": "llm",
                "status": "arena_rej",
                "id": r["candidate_id"],
                "name": f"cand_{r['candidate_id']}",
                "created_at": r["created_at"],
                "ts": parse_ts(r["created_at"]),
                "fields": fs,
                "groups": gs,
                "raw_field_groups": gs,
                "expr": expr,
                "text": r.get("hypothesis") or "",
                "description": r.get("hypothesis") or "",
                "source_model": r.get("source_model"),
                "eval": None,
                "reason": r.get("reason"),
                "summary_json": r.get("summary_json"),
                "explicit_proposal_id": r.get("proposal_id"),
                "explicit_job_id": r.get("job_id"),
                "vol_compliance": vc,
                "vov_subset": analyze_vov_and_partial_vol_subset(expr, vc),
                "t1_t2_primitives": detect_t1_t2_native_primitives(expr),
                "strict_additive_tail": has_strict_additive_cap_vol_tail(expr),
                "antiflip": analyze_wave5r2_antiflip_compliance(expr),
                "f4_lag": analyze_calibrated_f4_lag_structure(expr),
                "f9_capped": analyze_f9_capped_soft_discount(expr),
            }
        )

    zero_gp_contamination_in_llm_audit = all(it.get("engine_source") == "llm" for it in wave5r2_items)

    assigned, attr_meta = attribute_wave5r2_items(
        wave5r2_items, proposals, proposal_ids, slot_by_pid, timeline
    )
    attr_meta["source_filter"] = "strict_llm_only (factor.source == 'llm' and rejection.origin == 'llm')"
    attr_meta["excluded_gp_factor_count"] = len(excluded_gp_factor_ids)
    attr_meta["excluded_gp_factor_ids"] = sorted(excluded_gp_factor_ids)
    attr_meta["excluded_other_source_factor_count"] = len(excluded_other_factor_ids)
    attr_meta["excluded_gp_rejection_count"] = len(wave5r2_rejs_gp)
    attr_meta["excluded_other_origin_rejection_count"] = len(wave5r2_rejs_other_origin)
    attr_meta["zero_gp_contamination_in_llm_audit"] = zero_gp_contamination_in_llm_audit

    def _star_score(row: dict[str, Any]) -> float:
        return (
            row["top5_ann_excess_5d"] * 100.0
            + row["ir"] * 4.0
            + row["corr_vol"] * 18.0
            + row["corr_size"] * 12.0
            + row["corr_liq"] * 10.0
            + (3.0 if not row["auto_negated"] else -5.0)
            + (3.0 if row["paradigm_3d_w5_pass"] else 0.0)
        )

    routes_report: list[dict[str, Any]] = []
    all_acc_rows: list[dict[str, Any]] = []
    all_eval_rows: list[dict[str, Any]] = []
    all_5gate_dedup_rejf: list[dict[str, Any]] = []
    all_3d_rejf: list[dict[str, Any]] = []
    all_items_flat: list[dict[str, Any]] = []

    w5_02_f9_audit: dict[str, Any] = {"found": False}
    w5_07_f7_detail: dict[str, Any] = {"found": False}
    w5_08_f7_detail: dict[str, Any] = {"found": False}

    for pid in proposal_ids:
        p = proposals[pid]
        jp = p["job_progress"]
        tm = task_meta.get(pid) or {}
        slot = slot_by_pid[pid]
        spec = WAVE5R2_SLOT_SPECS[slot]
        its = assigned[pid]
        all_items_flat.extend(its)

        acc = [it for it in its if it["status"] == "accepted"]
        rejf = [it for it in its if it["status"] == "rejected"]
        reja = [it for it in its if it["status"] == "arena_rej"]
        reja_too_corr = [it for it in reja if it.get("reason") == "too_correlated"]
        gen = int(jp["generated_candidates"])
        dur = (
            round(parse_ts(jp["finished_at"]) - parse_ts(jp["started_at"]), 2)
            if jp.get("finished_at") and jp.get("started_at")
            else None
        )
        pref_groups = set(p.get("preferred_field_groups") or spec["preferred_groups"])
        explicit_forbid = spec["forbidden_groups"]
        explicit_violations = {g: sum(1 for it in its if g in it["groups"]) for g in sorted(explicit_forbid)}

        acc_rows = [make_factor_row(it, "wave5r2", pid, p.get("job_id"), slot=slot) for it in acc if it.get("eval")]
        rejf_rows = [
            make_factor_row(it, "wave5r2_rejf", pid, p.get("job_id"), slot=slot) for it in rejf if it.get("eval")
        ]
        eval_rows = acc_rows + rejf_rows
        acc_rows.sort(key=_star_score, reverse=True)
        all_acc_rows.extend(acc_rows)
        all_eval_rows.extend(eval_rows)

        dedup_rejf_rows = [r for r in rejf_rows if r["is_5gate_dedup_rejf"]]
        rejf_3d_rows = [r for r in rejf_rows if r["paradigm_3d_w5_pass"] and not r["auto_negated"]]
        all_5gate_dedup_rejf.extend(dedup_rejf_rows)
        all_3d_rejf.extend(rejf_3d_rows)

        # Anti-flip, F-4, vol-control, field-ban stats for this route
        n_its = len(its)
        antiflip_route = {
            "w4_01_single_mult_count": sum(1 for it in its if it["antiflip"]["uses_w4_01_single_multiplier"]),
            "w4_01_single_mult_rate": _safe_rate(
                sum(1 for it in its if it["antiflip"]["uses_w4_01_single_multiplier"]), n_its
            ),
            "single_cap_mult_count": sum(1 for it in its if it["antiflip"]["uses_single_cap_multiplier"]),
            "undirected_gross_flow_count": sum(1 for it in its if it["antiflip"]["has_undirected_gross_flow"]),
            "double_cap_amount_mult_count": sum(
                1 for it in its if it["antiflip"]["has_double_cap_amount_multiplier"]
            ),
            "bench_amount_count": sum(1 for it in its if it["antiflip"]["uses_bench_amount"]),
            "bench_amount_banned_route": spec["forbid_bench_amount"],
        }
        f4_route = {
            "upstream_40_120_anchor_count": sum(1 for it in its if it["f4_lag"]["has_upstream_40_120_anchor"]),
            "upstream_40_120_anchor_rate": _safe_rate(
                sum(1 for it in its if it["f4_lag"]["has_upstream_40_120_anchor"]), n_its
            ),
            "post_signal_21_60_ts_mean_violation_count": sum(
                1 for it in its if it["f4_lag"]["has_post_signal_21_60_ts_mean_violation"]
            ),
            "terminal_14_22_decay_count": sum(1 for it in its if it["f4_lag"]["terminal_is_14_22_decay"]),
            "terminal_14_22_decay_rate": _safe_rate(
                sum(1 for it in its if it["f4_lag"]["terminal_is_14_22_decay"]), n_its
            ),
        }
        val_mult_violations = (
            sum(1 for it in its if set(it["fields"]) & VAL_FIELDS) if spec["forbid_val_multiples"] else 0
        )
        neg_id_vol_violations = (
            [
                {"id": it["id"], "name": it["name"], "status": it["status"]}
                for it in its
                if has_neg_id_vol_proxy(it["expr"])
            ]
            if spec["ban_neg_id_vol"]
            else []
        )

        # W5-02 capped F9 soft discount audit
        route_f9: dict[str, Any] | None = None
        if spec["check_f9_capped_discount"]:
            raw_close_its = [it for it in its if it["f9_capped"]["uses_raw_close"]]
            hard_viols = [
                {"id": it["id"], "name": it["name"], "violations": it["f9_capped"]["violations"]}
                for it in its
                if it["f9_capped"]["has_hard_truncation_violation"]
            ]
            capped_le_25 = sum(1 for it in raw_close_its if it["f9_capped"]["cap_le_0_25"])
            capped_le_30 = sum(1 for it in raw_close_its if it["f9_capped"]["cap_le_0_30"])
            over_30_viols = [
                {"id": it["id"], "name": it["name"], "max_cap": it["f9_capped"]["max_discount_cap"]}
                for it in raw_close_its
                if it["f9_capped"]["exceeds_0_30_violation"]
            ]
            raw_close_eval_ids = {it["id"] for it in raw_close_its if it["kind"] == "F"}
            raw_close_eval_rows = [r for r in eval_rows if r["id"] in raw_close_eval_ids]
            no_f9_eval_rows = [r for r in eval_rows if r["id"] not in raw_close_eval_ids]
            route_f9 = {
                "found": True,
                "proposal_id": pid,
                "total_scanned": n_its,
                "uses_raw_close_count": len(raw_close_its),
                "uses_raw_close_rate": _safe_rate(len(raw_close_its), n_its),
                "hard_truncation_violation_count": len(hard_viols),
                "hard_truncation_violations": hard_viols,
                "cap_le_0_25_count": capped_le_25,
                "cap_le_0_30_count": capped_le_30,
                "cap_le_0_30_rate_among_raw_close": _safe_rate(capped_le_30, len(raw_close_its)),
                "exceeds_0_30_violation_count": len(over_30_viols),
                "exceeds_0_30_violations": over_30_viols,
                "f9_subset_perf": _summarize_subset(raw_close_eval_rows),
                "non_f9_subset_perf": _summarize_subset(no_f9_eval_rows),
            }
            w5_02_f9_audit = route_f9

        # W5-07 & W5-08 F-7 dissection
        if slot == "W5-07":
            subsets: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for r in eval_rows:
                subsets[r["vov_subset"]].append(r)
            w5_07_f7_detail = {
                "found": True,
                "proposal_id": pid,
                "evaluated_count": len(eval_rows),
                "accepted_count": len(acc_rows),
                "all_eval_summary": _summarize_subset(eval_rows),
                "accepted_summary": _summarize_subset(acc_rows),
                "subsets": {
                    k: _summarize_subset(subsets[k])
                    for k in ("vov_plus_partial_vol", "pure_vov", "partial_vol_only", "other")
                },
                "lightweight_035_weight_count": sum(
                    1 for it in its if it["vov_subset"]["uses_lightweight_035_weight"]
                ),
            }
        elif slot == "W5-08":
            lag1_ids = {it["id"] for it in its if it["kind"] == "F" and it["vov_subset"]["uses_lag1_cont_var"]}
            w5_08_f7_detail = {
                "found": True,
                "proposal_id": pid,
                "evaluated_count": len(eval_rows),
                "accepted_count": len(acc_rows),
                "all_eval_summary": _summarize_subset(eval_rows),
                "accepted_summary": _summarize_subset(acc_rows),
                "bench_amount_violation_count": antiflip_route["bench_amount_count"],
                "lag1_adoption_count": sum(1 for it in its if it["vov_subset"]["uses_lag1_cont_var"]),
                "lag1_adoption_rate": _safe_rate(
                    sum(1 for it in its if it["vov_subset"]["uses_lag1_cont_var"]), n_its
                ),
                "lag1_eval_summary": _summarize_subset([r for r in eval_rows if r["id"] in lag1_ids]),
            }

        route_turnover = score_turnover_profile(eval_rows, spec["target_turnover_window"])
        route_3d_eval = score_3d_w5(eval_rows)
        route_3d_acc = score_3d_w5(acc_rows)
        route_vol = score_vol_control_and_primitives(its)

        routes_report.append(
            {
                "slot": slot,
                "leg": spec["leg"],
                "proposal_id": pid,
                "job_id": p.get("job_id"),
                "title": p.get("title"),
                "job_status": jp.get("job_status"),
                "stop_reason": jp.get("stop_reason"),
                "error_message": tm.get("error_message"),
                "duration_seconds": dur,
                "total_core_secs": tm.get("total_core_secs"),
                "rounds_completed": jp.get("rounds_completed"),
                "max_rounds": p.get("max_rounds"),
                "max_total_cost": p.get("max_total_cost"),
                "max_two_sided_turnover": p.get("max_two_sided_turnover"),
                "generated_candidates": gen,
                "evaluated_count": len(eval_rows),
                "observed_attributed_items": len(its),
                "pre_eval_filtered_est": gen - len(its),
                "accepted_count": len(acc),
                "accepted_native_positive_count": sum(1 for r in acc_rows if not r["auto_negated"]),
                "accepted_auto_flip_count": sum(1 for r in acc_rows if r["auto_negated"]),
                "rejected_factor_count": len(rejf),
                "arena_rejection_count": len(reja),
                "arena_rejection_too_correlated_count": len(reja_too_corr),
                "dedup_5gate_rejf_count": len(dedup_rejf_rows),
                "rejf_3d_native_pos_count": len(rejf_3d_rows),
                "yield_rate": _safe_rate(len(acc), gen),
                "accepted_rate_of_evaluated": _safe_rate(len(acc), len(eval_rows)),
                "eval_auto_flip_count": sum(1 for r in eval_rows if r["auto_negated"]),
                "eval_auto_flip_rate": _safe_rate(sum(1 for r in eval_rows if r["auto_negated"]), len(eval_rows)),
                "rejf_auto_flip_count": sum(1 for r in rejf_rows if r["auto_negated"]),
                "rejf_auto_flip_rate": _safe_rate(sum(1 for r in rejf_rows if r["auto_negated"]), len(rejf_rows)),
                "turnover_profile": route_turnover,
                "paradigm_3d_evaluated": route_3d_eval,
                "paradigm_3d_accepted": route_3d_acc,
                "eval_quality": _summarize_subset(eval_rows),
                "accepted_quality": _summarize_subset(acc_rows),
                "rejf_quality": _summarize_subset(rejf_rows),
                "antiflip_compliance": antiflip_route,
                "calibrated_f4_compliance": f4_route,
                "vol_control_and_primitives": route_vol,
                "f9_capped_audit": route_f9,
                "val_multiples_violations": val_mult_violations,
                "ban_neg_id_vol_violations": neg_id_vol_violations,
                "field_purity": {
                    "prefer_groups_hit_rate_all": _safe_rate(
                        sum(1 for it in its if set(it["groups"]) & pref_groups), n_its
                    ),
                    "explicit_forbidden_violations": explicit_violations,
                },
                "accepted_factors": acc_rows,
            }
        )

    # --- Global Wave 5r2 Totals & Hypothesis F-6 / F-7 Automated Verdicts ---
    total_gen = sum(r["generated_candidates"] for r in routes_report)
    total_eval = len(all_eval_rows)
    total_acc = len(all_acc_rows)
    total_rejf = sum(r["rejected_factor_count"] for r in routes_report)
    total_reja = sum(r["arena_rejection_count"] for r in routes_report)
    total_items = total_acc + total_rejf + total_reja
    n_all_its = len(all_items_flat)

    total_yield = _safe_rate(total_acc, total_gen) or 0.0
    eval_flip_cnt = sum(1 for r in all_eval_rows if r["auto_negated"])
    eval_flip_rate = _safe_rate(eval_flip_cnt, total_eval) or 0.0
    acc_flip_cnt = sum(1 for r in all_acc_rows if r["auto_negated"])
    acc_flip_rate = _safe_rate(acc_flip_cnt, total_acc) if total_acc > 0 else 0.0

    leg_b_acc = [r for r in all_acc_rows if r["leg"] == "Leg_B_zero_overlap_alpha_c"]
    leg_b_3d_native = [r for r in leg_b_acc if r["paradigm_3d_w5_pass"] and not r["auto_negated"]]
    leg_b_3d_open_native = [r for r in leg_b_acc if r["paradigm_3d_w5_open_upper_pass"] and not r["auto_negated"]]
    w5_05_3d_native = [r for r in leg_b_3d_native if r["slot"] == "W5-05"]

    global_antiflip = {
        "total_expressions": n_all_its,
        "w4_01_single_mult_count": sum(1 for it in all_items_flat if it["antiflip"]["uses_w4_01_single_multiplier"]),
        "w4_01_single_mult_rate": _safe_rate(
            sum(1 for it in all_items_flat if it["antiflip"]["uses_w4_01_single_multiplier"]), n_all_its
        ),
        "single_cap_mult_count": sum(1 for it in all_items_flat if it["antiflip"]["uses_single_cap_multiplier"]),
        "single_cap_mult_rate": _safe_rate(
            sum(1 for it in all_items_flat if it["antiflip"]["uses_single_cap_multiplier"]), n_all_its
        ),
        "undirected_gross_flow_count": sum(
            1 for it in all_items_flat if it["antiflip"]["has_undirected_gross_flow"]
        ),
        "undirected_gross_flow_rate": _safe_rate(
            sum(1 for it in all_items_flat if it["antiflip"]["has_undirected_gross_flow"]), n_all_its
        ),
        "double_cap_amount_mult_count": sum(
            1 for it in all_items_flat if it["antiflip"]["has_double_cap_amount_multiplier"]
        ),
        "double_cap_amount_mult_rate": _safe_rate(
            sum(1 for it in all_items_flat if it["antiflip"]["has_double_cap_amount_multiplier"]), n_all_its
        ),
        "bench_amount_count_all": sum(1 for it in all_items_flat if it["antiflip"]["uses_bench_amount"]),
        "bench_amount_violation_count_banned_routes": sum(
            r["antiflip_compliance"]["bench_amount_count"]
            for r in routes_report
            if r["antiflip_compliance"]["bench_amount_banned_route"]
        ),
        "flip_rate_with_w4_01_mult": _safe_rate(
            sum(1 for r in all_eval_rows if r["uses_w4_01_single_multiplier"] and r["auto_negated"]),
            sum(1 for r in all_eval_rows if r["uses_w4_01_single_multiplier"]),
        ),
        "flip_rate_without_w4_01_mult": _safe_rate(
            sum(1 for r in all_eval_rows if not r["uses_w4_01_single_multiplier"] and r["auto_negated"]),
            sum(1 for r in all_eval_rows if not r["uses_w4_01_single_multiplier"]),
        ),
    }

    global_f4 = {
        "total_expressions": n_all_its,
        "upstream_40_120_anchor_count": sum(1 for it in all_items_flat if it["f4_lag"]["has_upstream_40_120_anchor"]),
        "upstream_40_120_anchor_rate": _safe_rate(
            sum(1 for it in all_items_flat if it["f4_lag"]["has_upstream_40_120_anchor"]), n_all_its
        ),
        "post_signal_21_60_ts_mean_violation_count": sum(
            1 for it in all_items_flat if it["f4_lag"]["has_post_signal_21_60_ts_mean_violation"]
        ),
        "post_signal_21_60_ts_mean_violation_rate": _safe_rate(
            sum(1 for it in all_items_flat if it["f4_lag"]["has_post_signal_21_60_ts_mean_violation"]), n_all_its
        ),
        "terminal_14_22_decay_count": sum(1 for it in all_items_flat if it["f4_lag"]["terminal_is_14_22_decay"]),
        "terminal_14_22_decay_rate": _safe_rate(
            sum(1 for it in all_items_flat if it["f4_lag"]["terminal_is_14_22_decay"]), n_all_its
        ),
        "accepted_terminal_14_22_decay_rate": _safe_rate(
            sum(1 for r in all_acc_rows if r["terminal_is_14_22_decay"]), total_acc
        ),
        "accepted_upstream_40_120_anchor_rate": _safe_rate(
            sum(1 for r in all_acc_rows if r["has_upstream_40_120_anchor"]), total_acc
        ),
    }

    f6_yield_pass = total_yield >= F6_YIELD_RATE_MIN and total_acc >= F6_ACCEPTED_COUNT_MIN
    f6_flip_eval_pass = eval_flip_rate <= F6_AUTO_FLIP_RATE_MAX
    f6_flip_acc_pass = (acc_flip_rate is not None) and (acc_flip_rate <= F6_AUTO_FLIP_RATE_MAX)
    f6_leg_b_3d_pass = len(leg_b_3d_open_native) >= F6_LEG_B_3D_NATIVE_POS_MIN
    f6_pillars_passed = sum([f6_yield_pass, f6_flip_eval_pass, f6_leg_b_3d_pass])
    if f6_pillars_passed == 3:
        f6_verdict = "PASS"
    elif f6_pillars_passed >= 1:
        f6_verdict = "PARTIAL"
    else:
        f6_verdict = "FAIL"

    f6_block = {
        "verdict": f6_verdict,
        "pillars_passed": f6_pillars_passed,
        "pillar_1_yield": {
            "total_generated": total_gen,
            "total_accepted": total_acc,
            "yield_rate": total_yield,
            "threshold_rate": F6_YIELD_RATE_MIN,
            "threshold_count": F6_ACCEPTED_COUNT_MIN,
            "wave4_baseline_yield_rate": 0.0226,
            "wave4_baseline_accepted": 36,
            "pass": f6_yield_pass,
        },
        "pillar_2_auto_flip": {
            "eval_auto_flip_count": eval_flip_cnt,
            "eval_total": total_eval,
            "eval_auto_flip_rate": eval_flip_rate,
            "accepted_auto_flip_count": acc_flip_cnt,
            "accepted_auto_flip_rate": acc_flip_rate,
            "threshold_max_rate": F6_AUTO_FLIP_RATE_MAX,
            "pass_eval": f6_flip_eval_pass,
            "pass_accepted": f6_flip_acc_pass,
            "antiflip_compliance": global_antiflip,
        },
        "pillar_3_leg_b_3d": {
            "leg_b_accepted_total": len(leg_b_acc),
            "leg_b_strict_3d_native_pos_count": len(leg_b_3d_native),
            "leg_b_strict_3d_native_pos_ids": [r["id"] for r in leg_b_3d_native],
            "leg_b_open_upper_3d_native_pos_count": len(leg_b_3d_open_native),
            "leg_b_open_upper_3d_native_pos_ids": [r["id"] for r in leg_b_3d_open_native],
            "w5_05_strict_3d_native_pos_count": len(w5_05_3d_native),
            "w5_05_strict_3d_native_pos_ids": [r["id"] for r in w5_05_3d_native],
            "threshold_min_count": F6_LEG_B_3D_NATIVE_POS_MIN,
            "pass": f6_leg_b_3d_pass,
        },
        "calibrated_f4_compliance": global_f4,
        "w5_02_f9_capped_audit": w5_02_f9_audit,
    }

    # Hypothesis F-7 Verdict (W5-07 + W5-08)
    w507_acc_cnt = int(w5_07_f7_detail.get("accepted_count", 0)) if w5_07_f7_detail.get("found") else 0
    w507_acc_med_cvol = (
        w5_07_f7_detail["accepted_summary"]["corr_vol"]["median"] if w5_07_f7_detail.get("found") else None
    )
    w507_eval_med_cvol = (
        w5_07_f7_detail["all_eval_summary"]["corr_vol"]["median"] if w5_07_f7_detail.get("found") else None
    )
    w507_acc_med_cliq = (
        w5_07_f7_detail["accepted_summary"]["corr_liq"]["median"] if w5_07_f7_detail.get("found") else None
    )
    w507_eval_med_cliq = (
        w5_07_f7_detail["all_eval_summary"]["corr_liq"]["median"] if w5_07_f7_detail.get("found") else None
    )
    f7_cvol_acc_pass = w507_acc_med_cvol is not None and w507_acc_med_cvol >= F7_W5_07_MEDIAN_CVOL_MIN
    f7_cvol_eval_pass = w507_eval_med_cvol is not None and w507_eval_med_cvol >= F7_W5_07_MEDIAN_CVOL_MIN
    f7_acc_pass = w507_acc_cnt >= F7_W5_07_ACCEPTED_MIN
    f7_cliq_acc_pass = w507_acc_med_cliq is not None and w507_acc_med_cliq >= F7_W5_07_MEDIAN_CLIQ_MIN
    f7_cliq_eval_pass = w507_eval_med_cliq is not None and w507_eval_med_cliq >= F7_W5_07_MEDIAN_CLIQ_MIN
    f7_criteria_passed = sum([f7_cvol_acc_pass, f7_acc_pass, f7_cliq_acc_pass])
    if f7_criteria_passed == 3:
        f7_verdict = "PASS"
    elif f7_criteria_passed >= 1 or f7_cvol_eval_pass:
        f7_verdict = "PARTIAL"
    else:
        f7_verdict = "FAIL"

    f7_block = {
        "verdict": f7_verdict,
        "criteria_passed_on_accepted": f7_criteria_passed,
        "wave4_w4_07_baseline_acc_median_cvol": WAVE4_W4_07_ACCEPTED_MEDIAN_CVOL,
        "w5_07_cvol_acc_ge_neg0_20": f7_cvol_acc_pass,
        "w5_07_cvol_eval_ge_neg0_20": f7_cvol_eval_pass,
        "w5_07_accepted_ge_4": f7_acc_pass,
        "w5_07_cliq_acc_ge_0_10": f7_cliq_acc_pass,
        "w5_07_cliq_eval_ge_0_10": f7_cliq_eval_pass,
        "w5_07_detail": w5_07_f7_detail,
        "w5_08_detail": w5_08_f7_detail,
    }

    all_acc_rows.sort(key=_star_score, reverse=True)
    all_5gate_dedup_rejf.sort(key=lambda r: (r["ir"], r["top5_ann_excess_5d"]), reverse=True)
    all_3d_rejf.sort(key=lambda r: (r["ir"], r["top5_ann_excess_5d"]), reverse=True)

    global_vol = score_vol_control_and_primitives(all_items_flat)
    global_turnover_bins = _build_turnover_bins(all_eval_rows)
    global_turnover_profile = score_turnover_profile(all_eval_rows, (CALIBRATED_GOLDEN_LOW, CALIBRATED_GOLDEN_HIGH))

    return {
        "summary": {
            "PR256_P1_PASS": all(p1_checks.values()),
            "PR256_P2_PASS": all(p2_checks.values()),
            "attribution_accepted_exact_all_routes": attr_meta["all_routes_accepted_count_exact"],
            "zero_gp_contamination_in_llm_audit": zero_gp_contamination_in_llm_audit,
            "vol_control_zero_violations": global_vol["zero_vol_control_violations"],
            "F6_VERDICT": f6_verdict,
            "F7_VERDICT": f7_verdict,
            "wave5r2_generated_total": total_gen,
            "wave5r2_evaluated_total": total_eval,
            "wave5r2_accepted_total": total_acc,
            "wave5r2_rejected_factors_total": total_rejf,
            "wave5r2_arena_rejections_total": total_reja,
            "wave5r2_excluded_gp_factors_total": len(excluded_gp_factor_ids),
            "wave5r2_excluded_gp_rejections_total": len(wave5r2_rejs_gp),
            "wave5r2_pre_eval_filtered_total": total_gen - total_items,
            "wave5r2_yield_rate": total_yield,
            "wave5r2_eval_auto_flip_rate": eval_flip_rate,
            "wave5r2_accepted_auto_flip_rate": acc_flip_rate,
            "wave5r2_5gate_dedup_rejf_count": len(all_5gate_dedup_rejf),
            "wave5r2_3d_w5_rejf_native_pos_count": len(all_3d_rejf),
            "wave5r2_3d_w5_accepted_native_pos_count": score_3d_w5(all_acc_rows)["paradigm_3d_w5_native_pos_count"],
            "wave5r2_accepted_summary": _summarize_subset(all_acc_rows),
        },
        "wave5r2_hypotheses": {
            "F6": f6_block,
            "F7": f7_block,
            "global_turnover_profile": global_turnover_profile,
            "global_turnover_bins": global_turnover_bins,
            "global_3d_evaluated": score_3d_w5(all_eval_rows),
            "global_3d_accepted": score_3d_w5(all_acc_rows),
            "global_vol_control_and_primitives": global_vol,
        },
        "attribution_meta": attr_meta,
        "pr256_audit": {
            "p1_checks": p1_checks,
            "p2_checks": p2_checks,
            "reconciliation": audit_snapshot["watermark_reconciliation"],
            "arena_123_unchanged": arena_123_unchanged,
            "sentinels_intact_count": sum(1 for s in sentinels_post if s.get("intact")),
            "rejections_summary": audit_snapshot["arena4_rejections_summary"],
        },
        "audit_snapshot": audit_snapshot,
        "routes": routes_report,
        "all_wave5r2_accepted": all_acc_rows,
        "all_wave5r2_5gate_dedup_rejf": all_5gate_dedup_rejf,
        "top_wave5r2_3d_rejf": all_3d_rejf[:30],
    }


def run_audit(
    *,
    proposal_ids: list[int],
    prerun_path: Path,
    stage2_path: Path,
    wave1_path: Path,
    wave2_path: Path,
    wave3_path: Path,
    wave4_path: Path,
    postrun_write_path: Path | None,
    timeline_path: Path,
    dry_run_fixture: Path | None = None,
    wave5r2_max_factor_id: int | None = None,
    wave5r2_max_candidate_id: int | None = None,
) -> dict[str, Any]:
    prerun = json.loads(prerun_path.read_text(encoding="utf-8"))
    stage2 = json.loads(stage2_path.read_text(encoding="utf-8"))
    wave1_snap = json.loads(wave1_path.read_text(encoding="utf-8"))
    wave2_snap = json.loads(wave2_path.read_text(encoding="utf-8"))
    wave3_snap = json.loads(wave3_path.read_text(encoding="utf-8"))
    wave4_snap = json.loads(wave4_path.read_text(encoding="utf-8"))

    if dry_run_fixture is not None:
        fixture = json.loads(dry_run_fixture.read_text(encoding="utf-8"))
        bundle = fixture.get("bundle", fixture)
        timeline = fixture.get("timeline", [])
        if not proposal_ids:
            proposal_ids = sorted(int(k) for k in bundle["proposals"])
        if wave5r2_max_factor_id is None:
            wave5r2_max_factor_id = fixture.get("wave5r2_max_factor_id")
        if wave5r2_max_candidate_id is None:
            wave5r2_max_candidate_id = fixture.get("wave5r2_max_candidate_id")
    else:
        baseline_max_expr_id = int(prerun["id_high_water"]["max_factor_id_expr"])
        bundle = _fetch_live_bundle(proposal_ids, baseline_max_expr_id, prerun)
        timeline = (
            [json.loads(line) for line in timeline_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            if timeline_path.exists()
            else []
        )

    return run_audit_from_bundle(
        bundle=bundle,
        proposal_ids=proposal_ids,
        prerun=prerun,
        stage2=stage2,
        wave1_snap=wave1_snap,
        wave2_snap=wave2_snap,
        wave3_snap=wave3_snap,
        wave4_snap=wave4_snap,
        timeline=timeline,
        prerun_path=prerun_path,
        stage2_path=stage2_path,
        wave1_path=wave1_path,
        wave2_path=wave2_path,
        wave3_path=wave3_path,
        wave4_path=wave4_path,
        postrun_write_path=postrun_write_path,
        wave5r2_max_factor_id=wave5r2_max_factor_id,
        wave5r2_max_candidate_id=wave5r2_max_candidate_id,
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Monitor and audit v2-M2 Wave 5r2 (8 calibrated routes), F-6/F-7 verdicts, and PR #256 7-stage watermark"
    )
    parser.add_argument(
        "--proposal-ids",
        type=str,
        default="52,53,54,55,56,57,58,59",
        help="Comma-separated Wave 5r2 proposal IDs (default: '52,53,54,55,56,57,58,59')",
    )
    parser.add_argument("--watch", action="store_true", help="Poll target Wave 5r2 proposals until all reach terminal status")
    parser.add_argument(
        "--watch-then-audit",
        action="store_true",
        help="Poll until all proposals reach terminal status, then immediately run full audit",
    )
    parser.add_argument("--poll-seconds", type=int, default=60, help="Polling interval in seconds for watch")
    parser.add_argument("--timeout-minutes", type=int, default=120, help="Maximum wait duration in minutes for watch")
    parser.add_argument("--timeline", type=Path, default=DEFAULT_TIMELINE_PATH, help="Watch timeline JSONL path")
    parser.add_argument("--prerun-snapshot", type=Path, default=DEFAULT_PRERUN_SNAPSHOT)
    parser.add_argument("--stage2-snapshot", type=Path, default=DEFAULT_STAGE2_SNAPSHOT)
    parser.add_argument("--wave1-snapshot", type=Path, default=DEFAULT_WAVE1_SNAPSHOT)
    parser.add_argument("--wave2-snapshot", type=Path, default=DEFAULT_WAVE2_SNAPSHOT)
    parser.add_argument("--wave3-snapshot", type=Path, default=DEFAULT_WAVE3_SNAPSHOT)
    parser.add_argument("--wave4-snapshot", type=Path, default=DEFAULT_WAVE4_SNAPSHOT)
    parser.add_argument(
        "--write-snapshot",
        type=Path,
        default=None,
        help=f"Path to write metadata-only PR #256 Wave 5r2 snapshot (default in live mode: {DEFAULT_AUDIT_SNAPSHOT})",
    )
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output path for full audit report")
    parser.add_argument(
        "--dry-run-fixture",
        type=Path,
        default=None,
        help="Offline JSON fixture for 100%% zero-qsuite end-to-end smoke validation",
    )
    parser.add_argument("--wave5r2-max-factor-id", type=int, default=None, help="Optional upper factor ID cutoff")
    parser.add_argument(
        "--wave5r2-max-candidate-id", type=int, default=None, help="Optional upper candidate ID cutoff for rejections"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    proposal_ids = parse_proposal_ids_arg(args.proposal_ids)

    if args.watch and not args.watch_then_audit:
        return watch_proposals(proposal_ids, args.poll_seconds, args.timeout_minutes, args.timeline)

    if args.watch_then_audit:
        rc = watch_proposals(proposal_ids, args.poll_seconds, args.timeout_minutes, args.timeline)
        if rc != 0:
            return rc

    write_snap_path = args.write_snapshot
    if write_snap_path is None and args.dry_run_fixture is None:
        write_snap_path = DEFAULT_AUDIT_SNAPSHOT

    result = run_audit(
        proposal_ids=proposal_ids,
        prerun_path=args.prerun_snapshot,
        stage2_path=args.stage2_snapshot,
        wave1_path=args.wave1_snapshot,
        wave2_path=args.wave2_snapshot,
        wave3_path=args.wave3_snapshot,
        wave4_path=args.wave4_snapshot,
        postrun_write_path=write_snap_path,
        timeline_path=args.timeline,
        dry_run_fixture=args.dry_run_fixture,
        wave5r2_max_factor_id=args.wave5r2_max_factor_id,
        wave5r2_max_candidate_id=args.wave5r2_max_candidate_id,
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        out_payload = {k: v for k, v in result.items() if k != "audit_snapshot"}
        args.out.write_text(json.dumps(out_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(json.dumps(result["summary"], indent=2, ensure_ascii=False))
    print(json.dumps(result["pr256_audit"], indent=2, ensure_ascii=False))
    all_ok = (
        result["summary"]["PR256_P1_PASS"]
        and result["summary"]["PR256_P2_PASS"]
        and result["summary"]["attribution_accepted_exact_all_routes"]
    )
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
