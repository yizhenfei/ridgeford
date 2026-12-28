"""100% offline AST dissection of the 96 high-liquidity near-zero-vol RejF hidden gems.

Reads strictly in-sample (`discovery_end_date <= 2024-12-31`) local Arena 4 dumps:
- `scratch/wave2_raw_dump.json`
- `scratch/wave3_raw_dump.json`

Performs full TOML + DSL expression AST parsing (zero regex guesswork on nested calls):
1. Resolves `[params]` into every `ts_*` operator call and quantifies window-length
   distributions across `<=20d / 21-40d / 41-60d / 61-120d / >120d` (per call, per factor
   max window, and output smoothing stage) plus step-DAG `ts_*` stacking depth.
2. Enforces strict in-sample `<= 2024-12-31` and field-group zero-overlap purity guards
   across Leg A (`fundamental`), Leg B (zero-overlap `alpha_c`), and Leg C (`intraday`).
3. Extracts exact structural skeletons for:
   - Leg C (5 intraday diffusion gems: F#67127, F#67183, F#67126, F#67638, F#67109)
   - Leg B (14 zero-overlap `alpha_c` gems clustered into 3 economic mechanism archetypes
     and contrasted against the 57 dedup-rejected slow-window collision cluster)
   - Leg A (77 fundamental gems, with Top 15 field-combination & 2022 defensive dissection)

ZERO `qworker` calls, ZERO `qsuite` CLI invocations, ZERO access to Arena 1/3 or `> 2024-12-31`.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/dissect_96_gems_ast.py \\
        --out scratch/m2_96gems_ast_dissection.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, median
from typing import Any

# Allow importing shared corpus loader from sibling script when invoked as script or module
_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from analyze_m2_3wave_forensics import load_three_wave_corpus

IN_SAMPLE_CUTOFF = "2024-12-31"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

WINDOW_BUCKETS: list[tuple[str, int, int | None]] = [
    ("<=20d", 1, 20),
    ("21-40d", 21, 40),
    ("41-60d", 41, 60),
    ("61-120d", 61, 120),
    (">120d", 121, None),
]

# Exact `ts_*` operator window argument positions (0-indexed) verified from capabilities.json
TS_WINDOW_ARG_INDEX: dict[str, int] = {
    "ts_delay": 1,
    "ts_delta": 1,
    "ts_mean": 1,
    "ts_std": 1,
    "ts_max": 1,
    "ts_min": 1,
    "ts_decay_linear": 1,
    "ts_ret": 1,
    "ts_rank": 1,
    "ts_argmax": 1,
    "ts_argmin": 1,
    "ts_product": 1,
    "ts_wma": 1,
    "ts_sumac_max": 1,
    "ts_sumac_min": 1,
    "ts_corr": 2,
    "ts_sma": 1,
    "ts_regbeta_if": 3,
}

SMOOTHING_TS_OPS: frozenset[str] = frozenset(
    {"ts_mean", "ts_decay_linear", "ts_wma", "ts_sma", "ts_min", "ts_max"}
)

DAILY_HELPER_TS_OPS: frozenset[str] = frozenset({"ts_ret", "ts_delay", "ts_delta"})

# Complete cn_a builtin field -> field_group map (verified against scratch/capabilities.json)
CN_A_FIELD_TO_GROUP: dict[str, str] = {
    # ohlcv
    "open": "ohlcv",
    "high": "ohlcv",
    "low": "ohlcv",
    "close": "ohlcv",
    "vwap": "ohlcv",
    "volume": "ohlcv",
    "amount": "ohlcv",
    "raw_close": "ohlcv",
    "pre_close": "ohlcv",
    "limit_up": "ohlcv",
    "limit_down": "ohlcv",
    "has_price_limit": "ohlcv",
    "list_days": "ohlcv",
    "turnover_rate": "ohlcv",
    # benchmark
    "bench_open": "benchmark",
    "bench_close": "benchmark",
    "bench_amount": "benchmark",
    # cap_valuation
    "is_st": "cap_valuation",
    "cap": "cap_valuation",
    "circ_cap": "cap_valuation",
    "free_cap": "cap_valuation",
    "turnover_rate_f": "cap_valuation",
    "pe": "cap_valuation",
    "pe_ttm": "cap_valuation",
    "pb": "cap_valuation",
    "ps": "cap_valuation",
    "ps_ttm": "cap_valuation",
    "dv_ratio": "cap_valuation",
    "dv_ttm": "cap_valuation",
    # flow_margin
    "margin_balance": "flow_margin",
    "margin_buy": "flow_margin",
    "margin_repay": "flow_margin",
    "short_balance": "flow_margin",
    "short_volume": "flow_margin",
    "short_sell_volume": "flow_margin",
    "short_repay_volume": "flow_margin",
    "mf_buy_elg_amount": "flow_margin",
    "mf_sell_elg_amount": "flow_margin",
    "mf_buy_lg_amount": "flow_margin",
    "mf_sell_lg_amount": "flow_margin",
    "mf_net_amount": "flow_margin",
    "mf_main_net_amount": "flow_margin",
    "mf_net_vol": "flow_margin",
    "mf_main_net_vol": "flow_margin",
    # fundamental
    "fin_total_assets": "fundamental",
    "fin_total_liab": "fundamental",
    "fin_equity": "fundamental",
    "fin_cur_assets": "fundamental",
    "fin_cur_liab": "fundamental",
    "fin_money_cap": "fundamental",
    "fin_revenue_ttm": "fundamental",
    "fin_net_profit_ttm": "fundamental",
    "fin_profit_dedt_ttm": "fundamental",
    "fin_ocf_ttm": "fundamental",
    "fin_rd_exp_ttm": "fundamental",
    "fin_capex_ttm": "fundamental",
    "fin_revenue_sq": "fundamental",
    "fin_net_profit_sq": "fundamental",
    "fin_ocf_sq": "fundamental",
    "fin_revenue_yoy": "fundamental",
    "fin_net_profit_yoy": "fundamental",
    "fin_roe": "fundamental",
    "fin_roe_dt": "fundamental",
    "fin_roa": "fundamental",
    "fin_gross_margin": "fundamental",
    # event
    "evt_forecast_pchg": "event",
    "evt_forecast_net_profit": "event",
    "evt_forecast_is_loss": "event",
    "evt_express_revenue": "event",
    "evt_express_net_profit": "event",
    "evt_express_roe": "event",
    "evt_float_ratio_30d": "event",
    "evt_float_ratio_90d": "event",
    "evt_holder_net_ratio_60d": "event",
    "evt_repurchase_amount_90d": "event",
    "evt_pledge_ratio": "event",
    "evt_holder_num": "event",
    "evt_holder_num_chg": "event",
    # intraday
    "id_ret_first30m": "intraday",
    "id_ret_last30m": "intraday",
    "id_vol_share_first30m": "intraday",
    "id_vol_share_last30m": "intraday",
    "id_vol": "intraday",
    "id_skew": "intraday",
    "id_kurt": "intraday",
    "id_down_vol_share": "intraday",
    "id_corr_close_vol": "intraday",
    "id_corr_ret_vol": "intraday",
    "id_corr_ret_vol_lag1": "intraday",
    "id_smart_vwap_ratio": "intraday",
    "id_smart_q_vwap_ratio": "intraday",
    "id_up_vol_share": "intraday",
    "id_amihud": "intraday",
    "id_path_efficiency": "intraday",
    # unavailable / banned groups in cn_a Arena 4
    "etf_share": "etf",
    "is_soe": "ownership",
    "is_central_soe": "ownership",
    "is_local_soe": "ownership",
    "is_private": "ownership",
    "own_change_days": "ownership",
}

BANNED_UNAVAILABLE_GROUPS: frozenset[str] = frozenset({"ownership", "etf"})
CAP_FIELDS: frozenset[str] = frozenset({"cap", "circ_cap", "free_cap"})


# ---------------------------------------------------------------------------
# Lightweight recursive-descent AST parser for QSuite Factor DSL expressions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NumberNode:
    value: float
    is_int: bool


@dataclass(frozen=True)
class IdentNode:
    name: str


@dataclass(frozen=True)
class UnaryNode:
    op: str
    operand: Any


@dataclass(frozen=True)
class CallNode:
    func: str
    args: tuple[Any, ...]


_TOKEN_SPEC = re.compile(
    r"\s*(?:"
    r"(?P<NUMBER>(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?)"
    r"|(?P<IDENT>[A-Za-z_][A-Za-z0-9_]*)"
    r"|(?P<OP>\|\||&&|>=|<=|>|<|\+|-|\*|/|!)"
    r"|(?P<LPAREN>\()"
    r"|(?P<RPAREN>\))"
    r"|(?P<COMMA>,)"
    r"|(?P<MISMATCH>.)"
    r")"
)

_INFIX_TO_FUNC = {
    "||": "or",
    "&&": "and",
    ">": "gt",
    ">=": "ge",
    "<": "lt",
    "<=": "le",
    "+": "add",
    "-": "sub",
    "*": "mul",
    "/": "safe_div",
}


class _DSLParser:
    def __init__(self, text: str) -> None:
        self.tokens: list[tuple[str, str]] = []
        for m in _TOKEN_SPEC.finditer(text):
            kind = m.lastgroup
            val = m.group()
            if kind is None:
                continue
            val = val.strip()
            if not val:
                continue
            if kind == "MISMATCH":
                raise ValueError(f"Unexpected token {val!r} in DSL expression: {text!r}")
            self.tokens.append((kind, val))
        self.pos = 0

    def _peek(self) -> tuple[str, str] | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _consume(self, expected_kind: str | None = None) -> tuple[str, str]:
        tok = self._peek()
        if tok is None:
            raise ValueError("Unexpected end of DSL expression")
        if expected_kind is not None and tok[0] != expected_kind:
            raise ValueError(f"Expected {expected_kind}, got {tok}")
        self.pos += 1
        return tok

    def parse(self) -> Any:
        node = self._parse_or()
        if self._peek() is not None:
            raise ValueError(f"Trailing tokens in DSL expression: {self.tokens[self.pos:]}")
        return node

    def _parse_or(self) -> Any:
        node = self._parse_and()
        while (tok := self._peek()) is not None and tok == ("OP", "||"):
            self._consume()
            node = CallNode("or", (node, self._parse_and()))
        return node

    def _parse_and(self) -> Any:
        node = self._parse_cmp()
        while (tok := self._peek()) is not None and tok == ("OP", "&&"):
            self._consume()
            node = CallNode("and", (node, self._parse_cmp()))
        return node

    def _parse_cmp(self) -> Any:
        node = self._parse_add()
        while (tok := self._peek()) is not None and tok[0] == "OP" and tok[1] in (">", ">=", "<", "<="):
            _, op = self._consume()
            node = CallNode(_INFIX_TO_FUNC[op], (node, self._parse_add()))
        return node

    def _parse_add(self) -> Any:
        node = self._parse_mul()
        while (tok := self._peek()) is not None and tok[0] == "OP" and tok[1] in ("+", "-"):
            _, op = self._consume()
            node = CallNode(_INFIX_TO_FUNC[op], (node, self._parse_mul()))
        return node

    def _parse_mul(self) -> Any:
        node = self._parse_unary()
        while (tok := self._peek()) is not None and tok[0] == "OP" and tok[1] in ("*", "/"):
            _, op = self._consume()
            node = CallNode(_INFIX_TO_FUNC[op], (node, self._parse_unary()))
        return node

    def _parse_unary(self) -> Any:
        tok = self._peek()
        if tok is not None and tok[0] == "OP" and tok[1] in ("+", "-", "!"):
            _, op = self._consume()
            return UnaryNode(op, self._parse_unary())
        return self._parse_primary()

    def _parse_primary(self) -> Any:
        tok = self._peek()
        if tok is None:
            raise ValueError("Unexpected end of expression in primary")
        kind, val = tok
        if kind == "NUMBER":
            self._consume()
            is_int = "." not in val and "e" not in val.lower()
            return NumberNode(int(val) if is_int else float(val), is_int=is_int)
        if kind == "IDENT":
            self._consume()
            if self._peek() is not None and self._peek()[0] == "LPAREN":
                self._consume("LPAREN")
                args: list[Any] = []
                if self._peek() is not None and self._peek()[0] != "RPAREN":
                    args.append(self._parse_or())
                    while self._peek() is not None and self._peek()[0] == "COMMA":
                        self._consume("COMMA")
                        args.append(self._parse_or())
                self._consume("RPAREN")
                return CallNode(val, tuple(args))
            return IdentNode(val)
        if kind == "LPAREN":
            self._consume("LPAREN")
            node = self._parse_or()
            self._consume("RPAREN")
            return node
        raise ValueError(f"Unexpected token {tok}")


def parse_dsl_expr(expr: str) -> Any:
    return _DSLParser(expr).parse()


def parse_expr_toml(expr_toml: str) -> dict[str, Any]:
    """Parse `expr_toml` into typed `[params]` and step AST dictionary."""
    data = tomllib.loads(expr_toml)
    params_raw = data.get("params") or {}
    params: dict[str, int | float] = {}
    for k, v in params_raw.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise TypeError(f"Non-numeric param {k}={v!r}")
        params[str(k)] = v

    steps_raw = data.get("steps") or {}
    if not steps_raw and "output" in data and isinstance(data["output"], str):
        # Support flat TOML snippets in tests where steps are top-level strings
        steps_raw = {k: v for k, v in data.items() if k != "params" and isinstance(v, str)}

    steps_ast: dict[str, Any] = {}
    steps_src: dict[str, str] = {}
    for step_name, expr_str in steps_raw.items():
        if not isinstance(expr_str, str):
            raise TypeError(f"Step {step_name!r} is not a string expression")
        steps_src[str(step_name)] = expr_str
        steps_ast[str(step_name)] = parse_dsl_expr(expr_str)

    return {"params": params, "steps_src": steps_src, "steps_ast": steps_ast}


# ---------------------------------------------------------------------------
# AST traversal & extraction utilities
# ---------------------------------------------------------------------------


def _walk_nodes(node: Any) -> list[Any]:
    out = [node]
    if isinstance(node, CallNode):
        for a in node.args:
            out.extend(_walk_nodes(a))
    elif isinstance(node, UnaryNode):
        out.extend(_walk_nodes(node.operand))
    return out


def _resolve_int_arg(node: Any, params: dict[str, int | float]) -> tuple[int | None, str | None]:
    if isinstance(node, NumberNode) and node.is_int:
        return int(node.value), None
    if isinstance(node, IdentNode) and node.name in params:
        val = params[node.name]
        if isinstance(val, int) or (isinstance(val, float) and val.is_integer()):
            return int(val), node.name
    return None, None


def assign_window_bucket(window: int) -> str:
    """Bucket a positive integer day window into `<=20d / 21-40d / 41-60d / 61-120d / >120d`."""
    if window <= 0:
        raise ValueError(f"Window must be positive integer, got {window}")
    for label, lo, hi in WINDOW_BUCKETS:
        if hi is None:
            if window >= lo:
                return label
        elif lo <= window <= hi:
            return label
    raise ValueError(f"Unbucketable window: {window}")


def extract_ts_window_calls(expr_toml: str) -> list[dict[str, Any]]:
    """Extract every `ts_*` call across all `[steps]` with resolved integer window length."""
    parsed = parse_expr_toml(expr_toml)
    params = parsed["params"]
    calls: list[dict[str, Any]] = []
    for step_name, ast_root in parsed["steps_ast"].items():
        for node in _walk_nodes(ast_root):
            if isinstance(node, CallNode) and node.func in TS_WINDOW_ARG_INDEX:
                arg_idx = TS_WINDOW_ARG_INDEX[node.func]
                if arg_idx < len(node.args):
                    win, param_name = _resolve_int_arg(node.args[arg_idx], params)
                    if win is not None and win > 0:
                        calls.append(
                            {
                                "step": step_name,
                                "op": node.func,
                                "window": win,
                                "param_name": param_name,
                                "bucket": assign_window_bucket(win),
                                "is_daily_helper": node.func in DAILY_HELPER_TS_OPS and win == 1,
                                "is_smoothing_op": node.func in SMOOTHING_TS_OPS,
                            }
                        )
    return calls


def extract_ast_fields_and_groups(expr_toml: str) -> dict[str, Any]:
    """Extract referenced builtin fields, operators, and derived field groups from AST."""
    parsed = parse_expr_toml(expr_toml)
    step_names = set(parsed["steps_ast"].keys())
    param_names = set(parsed["params"].keys())

    fields: set[str] = set()
    unknown_idents: set[str] = set()
    ops: Counter[str] = Counter()
    uses_industry_neutralize = False

    for ast_root in parsed["steps_ast"].values():
        for node in _walk_nodes(ast_root):
            if isinstance(node, CallNode):
                ops[node.func] += 1
                if node.func.startswith("cs_ind_neutralize_"):
                    uses_industry_neutralize = True
            elif isinstance(node, IdentNode):
                name = node.name
                if name in step_names or name in param_names:
                    continue
                if name in CN_A_FIELD_TO_GROUP:
                    fields.add(name)
                else:
                    unknown_idents.add(name)

    groups = {CN_A_FIELD_TO_GROUP[f] for f in fields}
    if uses_industry_neutralize:
        groups.add("industry")

    return {
        "fields": sorted(fields),
        "field_groups": sorted(groups),
        "operators": dict(ops.most_common()),
        "unknown_idents": sorted(unknown_idents),
    }


def _compute_ts_dag_depth_and_lag(parsed: dict[str, Any]) -> dict[str, Any]:
    """Compute max chained `ts_*` depth and effective stacked smoothing lag across the step DAG."""
    params = parsed["params"]
    steps_ast = parsed["steps_ast"]
    step_names = set(steps_ast.keys())
    memo_depth: dict[str, int] = {}
    memo_smooth_lag: dict[str, int] = {}
    memo_smooth_stages: dict[str, int] = {}

    def eval_node(node: Any, visiting: frozenset[str]) -> tuple[int, int, int]:
        # Returns (ts_depth, stacked_smoothing_lag_days, smoothing_stage_count)
        if isinstance(node, NumberNode):
            return (0, 0, 0)
        if isinstance(node, UnaryNode):
            return eval_node(node.operand, visiting)
        if isinstance(node, IdentNode):
            if node.name in step_names and node.name not in visiting:
                return eval_step(node.name, visiting)
            return (0, 0, 0)
        if isinstance(node, CallNode):
            child_res = [eval_node(a, visiting) for a in node.args]
            max_d = max((r[0] for r in child_res), default=0)
            max_lag = max((r[1] for r in child_res), default=0)
            max_stg = max((r[2] for r in child_res), default=0)

            if node.func in TS_WINDOW_ARG_INDEX:
                arg_idx = TS_WINDOW_ARG_INDEX[node.func]
                win, _ = _resolve_int_arg(node.args[arg_idx], params) if arg_idx < len(node.args) else (None, None)
                if win is not None and win > 0:
                    is_daily_helper = node.func in DAILY_HELPER_TS_OPS and win == 1
                    add_d = 0 if is_daily_helper else 1
                    if node.func in SMOOTHING_TS_OPS:
                        return (max_d + add_d, max_lag + win, max_stg + 1)
                    return (max_d + add_d, max_lag, max_stg)
            return (max_d, max_lag, max_stg)
        return (0, 0, 0)

    def eval_step(step: str, visiting: frozenset[str]) -> tuple[int, int, int]:
        if step in memo_depth:
            return (memo_depth[step], memo_smooth_lag[step], memo_smooth_stages[step])
        d, lag, stg = eval_node(steps_ast[step], visiting | {step})
        memo_depth[step] = d
        memo_smooth_lag[step] = lag
        memo_smooth_stages[step] = stg
        return (d, lag, stg)

    target = "output" if "output" in steps_ast else (list(steps_ast.keys())[-1] if steps_ast else None)
    if target is None:
        return {"ts_chain_depth": 0, "stacked_smooth_lag": 0, "smoothing_stages": 0}
    d, lag, stg = eval_step(target, frozenset())
    return {"ts_chain_depth": d, "stacked_smooth_lag": lag, "smoothing_stages": stg}


def _node_depends_on_fields(node: Any, steps_ast: dict[str, Any], target_fields: frozenset[str], seen: frozenset[str] = frozenset()) -> bool:
    if isinstance(node, IdentNode):
        if node.name in target_fields:
            return True
        if node.name in steps_ast and node.name not in seen:
            return _node_depends_on_fields(steps_ast[node.name], steps_ast, target_fields, seen | {node.name})
        return False
    if isinstance(node, UnaryNode):
        return _node_depends_on_fields(node.operand, steps_ast, target_fields, seen)
    if isinstance(node, CallNode):
        return any(_node_depends_on_fields(a, steps_ast, target_fields, seen) for a in node.args)
    return False


def _node_is_pure_cap_term(node: Any, steps_ast: dict[str, Any], seen: frozenset[str] = frozenset()) -> bool:
    """Return True if expression computes a rank/smooth function solely of cap/circ_cap/free_cap."""
    fields_used: set[str] = set()

    def collect(n: Any, s: frozenset[str]) -> None:
        if isinstance(n, IdentNode):
            if n.name in CN_A_FIELD_TO_GROUP:
                fields_used.add(n.name)
            elif n.name in steps_ast and n.name not in s:
                collect(steps_ast[n.name], s | {n.name})
        elif isinstance(n, UnaryNode):
            collect(n.operand, s)
        elif isinstance(n, CallNode):
            for a in n.args:
                collect(a, s)

    collect(node, seen)
    return bool(fields_used) and fields_used.issubset(CAP_FIELDS)


def _node_is_pure_vol_term(node: Any, steps_ast: dict[str, Any], seen: frozenset[str] = frozenset()) -> bool:
    """Return True if expression computes a `ts_std(...)` volatility term without non-OHLCV alpha fields."""
    has_std = False
    fields_used: set[str] = set()

    def collect(n: Any, s: frozenset[str]) -> None:
        nonlocal has_std
        if isinstance(n, IdentNode):
            if n.name in CN_A_FIELD_TO_GROUP:
                fields_used.add(n.name)
            elif n.name in steps_ast and n.name not in s:
                collect(steps_ast[n.name], s | {n.name})
        elif isinstance(n, UnaryNode):
            collect(n.operand, s)
        elif isinstance(n, CallNode):
            if n.func == "ts_std":
                has_std = True
            for a in n.args:
                collect(a, s)

    collect(node, seen)
    return has_std and bool(fields_used) and fields_used.issubset({"close", "open", "high", "low", "vwap", "id_vol"})


def detect_cap_and_vol_pattern(expr_toml: str) -> dict[str, bool]:
    """Detect whether cap-weighting is linear additive tail-appending vs multiplicative, plus VoV / regbeta."""
    parsed = parse_expr_toml(expr_toml)
    steps_ast = parsed["steps_ast"]

    linear_cap_tail = False
    mult_cap_scale = False
    linear_vol_control = False
    vov_mean_std_sub = False
    has_ts_regbeta_if = False
    double_ts_regbeta_if = False
    has_conjunctive_min = False
    has_fine_ind_neutralize = False
    has_sector_neutralize = False
    has_ts_decay_linear = False
    has_log1p = False
    has_where = False

    regbeta_count = 0
    for ast_root in steps_ast.values():
        for node in _walk_nodes(ast_root):
            if not isinstance(node, CallNode):
                continue
            if node.func == "ts_regbeta_if":
                regbeta_count += 1
                has_ts_regbeta_if = True
            elif node.func == "min":
                has_conjunctive_min = True
            elif node.func in ("cs_ind_neutralize_industry", "cs_ind_neutralize_subindustry"):
                has_fine_ind_neutralize = True
            elif node.func == "cs_ind_neutralize_sector":
                has_sector_neutralize = True
            elif node.func == "ts_decay_linear":
                has_ts_decay_linear = True
            elif node.func == "log1p":
                has_log1p = True
            elif node.func == "where":
                has_where = True
            elif node.func in ("add", "sub") and len(node.args) == 2:
                a, b = node.args
                if _node_is_pure_cap_term(a, steps_ast) ^ _node_is_pure_cap_term(b, steps_ast):
                    linear_cap_tail = True
                if _node_is_pure_vol_term(a, steps_ast) ^ _node_is_pure_vol_term(b, steps_ast):
                    # Distinguish VoV cancellation (mean - std of same signal) vs linear vol bolt-on
                    other = b if _node_is_pure_vol_term(a, steps_ast) else a
                    if node.func == "sub" and _node_is_pure_vol_term(b, steps_ast) and not _node_is_pure_cap_term(other, steps_ast):
                        # Check if `other` contains ts_mean or ts_min
                        if _step_subtree_has_op(other, steps_ast, {"ts_mean", "ts_min", "ts_decay_linear"}):
                            vov_mean_std_sub = True
                        else:
                            linear_vol_control = True
                    else:
                        linear_vol_control = True
            elif node.func == "mul" and len(node.args) == 2:
                a, b = node.args
                if _node_is_pure_cap_term(a, steps_ast) ^ _node_is_pure_cap_term(b, steps_ast):
                    # Multiplicative cap scaling only if cap term is multiplied by a non-scalar signal
                    other = b if _node_is_pure_cap_term(a, steps_ast) else a
                    if not isinstance(other, NumberNode):
                        mult_cap_scale = True

    # Also detect VoV mean-std subtraction when std is computed on a derived step (e.g. `logged = log1p(id_vol)`)
    if not vov_mean_std_sub:
        for ast_root in steps_ast.values():
            for node in _walk_nodes(ast_root):
                if isinstance(node, CallNode) and node.func == "sub" and len(node.args) == 2:
                    a, b = node.args
                    if _step_subtree_has_op(a, steps_ast, {"ts_mean", "ts_min", "ts_decay_linear"}) and _step_subtree_has_op(
                        b, steps_ast, {"ts_std"}
                    ):
                        vov_mean_std_sub = True

    double_ts_regbeta_if = regbeta_count >= 2

    return {
        "linear_cap_tail_append": linear_cap_tail,
        "mult_cap_scale": mult_cap_scale,
        "linear_vol_control_tail": linear_vol_control,
        "vov_mean_std_cancel": vov_mean_std_sub,
        "has_ts_regbeta_if": has_ts_regbeta_if,
        "double_ts_regbeta_if": double_ts_regbeta_if,
        "has_conjunctive_min": has_conjunctive_min,
        "has_fine_ind_neutralize": has_fine_ind_neutralize,
        "has_sector_neutralize": has_sector_neutralize,
        "dual_ind_then_sector_neutralize": has_fine_ind_neutralize and has_sector_neutralize,
        "has_ts_decay_linear": has_ts_decay_linear,
        "has_log1p": has_log1p,
        "has_where": has_where,
    }


def _step_subtree_has_op(node: Any, steps_ast: dict[str, Any], target_ops: set[str], seen: frozenset[str] = frozenset()) -> bool:
    if isinstance(node, CallNode):
        if node.func in target_ops:
            return True
        return any(_step_subtree_has_op(a, steps_ast, target_ops, seen) for a in node.args)
    if isinstance(node, UnaryNode):
        return _step_subtree_has_op(node.operand, steps_ast, target_ops, seen)
    if isinstance(node, IdentNode) and node.name in steps_ast and node.name not in seen:
        return _step_subtree_has_op(steps_ast[node.name], steps_ast, target_ops, seen | {node.name})
    return False


# ---------------------------------------------------------------------------
# Strict Guards: In-Sample <= 2024-12-31 & Field-Group Zero-Overlap Purity
# ---------------------------------------------------------------------------


def assert_strict_in_sample_guard(rows: list[dict[str, Any]], cutoff: str = IN_SAMPLE_CUTOFF) -> dict[str, Any]:
    """Fail closed if any record has missing/malformed date or `discovery_end_date > cutoff`."""
    if not rows:
        raise ValueError("Empty dataset passed to strict in-sample guard")
    violations: list[dict[str, Any]] = []
    dates: set[str] = set()
    for r in rows:
        d = r.get("discovery_end_date")
        if not isinstance(d, str) or not _DATE_RE.match(d) or d > cutoff:
            violations.append({"id": r.get("id"), "discovery_end_date": d})
        else:
            dates.add(d)
    if violations:
        raise ValueError(
            f"Strict in-sample guard violated (cutoff={cutoff}): {len(violations)} rows out of bounds, "
            f"first={violations[0]}"
        )
    return {
        "passed": True,
        "cutoff": cutoff,
        "checked_rows": len(rows),
        "max_discovery_end_date": max(dates),
    }


def check_field_group_zero_overlap(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Verify strict 3-leg field-group purity and zero unavailable-group leakage via AST fields.

    Rules:
    - All legs: ZERO `ownership` and ZERO `etf` fields.
    - `Leg_A_fundamental`: MUST contain `fundamental` (`fin_*`) and MUST NOT contain `intraday` (`id_*`).
    - `Leg_B_zero_overlap_alpha_c`: MUST NOT contain `fundamental` (`fin_*`) AND MUST NOT contain `intraday` (`id_*`).
    - `Leg_C_intraday`: MUST contain `intraday` (`id_*`) and MUST NOT contain `fundamental` (`fin_*`).
    """
    violations: list[dict[str, Any]] = []
    leg_counts: Counter[str] = Counter()
    for r in records:
        leg = r["leg"]
        leg_counts[leg] += 1
        ast_info = extract_ast_fields_and_groups(r["expr_toml"])
        groups = set(ast_info["field_groups"])
        fid = r.get("id")

        if groups & BANNED_UNAVAILABLE_GROUPS:
            violations.append(
                {
                    "id": fid,
                    "leg": leg,
                    "reason": f"banned_unavailable_groups:{sorted(groups & BANNED_UNAVAILABLE_GROUPS)}",
                }
            )
        if leg == "Leg_A_fundamental":
            if "fundamental" not in groups:
                violations.append({"id": fid, "leg": leg, "reason": "missing_fundamental"})
            if "intraday" in groups:
                violations.append({"id": fid, "leg": leg, "reason": "intraday_overlap_in_leg_a"})
        elif leg == "Leg_B_zero_overlap_alpha_c":
            if "fundamental" in groups:
                violations.append({"id": fid, "leg": leg, "reason": "fundamental_overlap_in_leg_b"})
            if "intraday" in groups:
                violations.append({"id": fid, "leg": leg, "reason": "intraday_overlap_in_leg_b"})
        elif leg == "Leg_C_intraday":
            if "intraday" not in groups:
                violations.append({"id": fid, "leg": leg, "reason": "missing_intraday"})
            if "fundamental" in groups:
                violations.append({"id": fid, "leg": leg, "reason": "fundamental_overlap_in_leg_c"})
        else:
            violations.append({"id": fid, "leg": leg, "reason": f"unknown_leg:{leg}"})

    return {
        "passed": len(violations) == 0,
        "checked": len(records),
        "leg_counts": dict(sorted(leg_counts.items())),
        "violations": violations,
    }


# ---------------------------------------------------------------------------
# Archetype classification for Leg B (14 gems) & Leg A (77 gems)
# ---------------------------------------------------------------------------


def classify_leg_b_archetype(fields: list[str], patterns: dict[str, bool]) -> str:
    fs = set(fields)
    if "bench_close" in fs or "bench_open" in fs:
        if "dv_ratio" in fs or "dv_ttm" in fs:
            return "B1_bench_relative_and_dividend_floor"
        if "pe_ttm" in fs or "ps_ttm" in fs:
            return "B2_valuation_revision_vs_quiet_attention"
        return "B1_bench_relative_occupancy_and_breadth"
    if any(f.startswith("mf_") for f in fs) and ({"ps_ttm", "pe_ttm", "dv_ttm", "dv_ratio"} & fs):
        return "B3_sales_dividend_discount_x_regbeta_flow"
    if "ps_ttm" in fs or "pe_ttm" in fs:
        return "B2_valuation_revision_vs_quiet_attention"
    return "B_other"


def classify_leg_a_theme(fields: list[str], name: str) -> str:
    fs = set(fields)
    lname = name.lower()
    if ("fin_cur_assets" in fs and "fin_cur_liab" in fs) or "working_capital" in lname:
        return "A1_working_capital_release_x_cash_yield"
    if "fin_gross_margin" in fs or "pricing" in lname or "margin" in lname:
        return "A2_gross_margin_pricing_power_operating_leverage"
    if "fin_rd_exp_ttm" in fs or "fin_capex_ttm" in fs:
        return "A3_cash_backed_rd_or_capex_option"
    if "fin_ocf_ttm" in fs or "fin_ocf_sq" in fs:
        return "A4_cash_conversion_accrual_resilience"
    return "A5_other_fundamental_quality"


# ---------------------------------------------------------------------------
# Full AST Dissection Pipeline
# ---------------------------------------------------------------------------


def dissect_factor_ast(row: dict[str, Any]) -> dict[str, Any]:
    expr = row["expr_toml"]
    parsed = parse_expr_toml(expr)
    ts_calls = extract_ts_window_calls(expr)
    non_daily_calls = [c for c in ts_calls if not c["is_daily_helper"]]
    smoothing_calls = [c for c in non_daily_calls if c["is_smoothing_op"]]
    ast_fg = extract_ast_fields_and_groups(expr)
    dag = _compute_ts_dag_depth_and_lag(parsed)
    patterns = detect_cap_and_vol_pattern(expr)

    # Identify output smoothing window (any smoothing op in `output` or final `smooth` param)
    output_smooth_wins = [c["window"] for c in smoothing_calls if c["step"] == "output"]
    if not output_smooth_wins and "smooth" in parsed["params"]:
        sv = parsed["params"]["smooth"]
        if isinstance(sv, int) or (isinstance(sv, float) and sv.is_integer()):
            output_smooth_wins = [int(sv)]
    if not output_smooth_wins and smoothing_calls:
        output_smooth_wins = [smoothing_calls[-1]["window"]]

    max_win = max((c["window"] for c in non_daily_calls), default=None)
    min_win = min((c["window"] for c in non_daily_calls), default=None)
    out_smooth = max(output_smooth_wins) if output_smooth_wins else None

    return {
        "id": row["id"],
        "wave": row["wave"],
        "name": row["name"],
        "status": row["status"],
        "leg": row["leg"],
        "two_sided_turnover": round(row["two_sided_turnover"], 4),
        "rank_ic_1d": round(row["rank_ic_1d"], 4),
        "rank_ic_5d": round(row["rank_ic_5d"], 4),
        "rank_ic_20d": round(row["rank_ic_20d"], 4),
        "ir": round(row["ir"], 3),
        "fitness": round(row["fitness"], 3),
        "corr_vol": round(row["corr_vol"], 4),
        "corr_size": round(row["corr_size"], 4),
        "corr_liq": round(row["corr_liq"], 4),
        "top5_ann_excess_5d": round(row["top5_ann_excess_5d"], 4) if row["top5_ann_excess_5d"] is not None else None,
        "margin_bps": round(row["margin_bps"], 1) if row["margin_bps"] is not None else None,
        "params": parsed["params"],
        "step_count": len(parsed["steps_ast"]),
        "fields": ast_fg["fields"],
        "field_groups_ast": ast_fg["field_groups"],
        "operators": ast_fg["operators"],
        "ts_calls_total": len(ts_calls),
        "ts_calls_non_daily": non_daily_calls,
        "max_ts_window": max_win,
        "max_ts_window_bucket": assign_window_bucket(max_win) if max_win is not None else None,
        "min_ts_window": min_win,
        "output_smooth_window": out_smooth,
        "output_smooth_bucket": assign_window_bucket(out_smooth) if out_smooth is not None else None,
        "ts_chain_depth": dag["ts_chain_depth"],
        "stacked_smooth_lag": dag["stacked_smooth_lag"],
        "smoothing_stages": dag["smoothing_stages"],
        "patterns": patterns,
    }


def summarize_window_distribution(dissected: list[dict[str, Any]]) -> dict[str, Any]:
    bucket_labels = [b[0] for b in WINDOW_BUCKETS]
    all_calls_counts = Counter()
    max_win_counts = Counter()
    out_smooth_counts = Counter()
    all_non_daily_wins: list[int] = []
    max_wins: list[int] = []
    out_wins: list[int] = []
    stacked_lags: list[int] = []
    chain_depths: list[int] = []

    for d in dissected:
        for c in d["ts_calls_non_daily"]:
            all_calls_counts[c["bucket"]] += 1
            all_non_daily_wins.append(c["window"])
        if d["max_ts_window_bucket"] is not None:
            max_win_counts[d["max_ts_window_bucket"]] += 1
            max_wins.append(d["max_ts_window"])
        if d["output_smooth_bucket"] is not None:
            out_smooth_counts[d["output_smooth_bucket"]] += 1
            out_wins.append(d["output_smooth_window"])
        stacked_lags.append(d["stacked_smooth_lag"])
        chain_depths.append(d["ts_chain_depth"])

    n = len(dissected)
    total_calls = len(all_non_daily_wins)

    def _dist_table(counter: Counter[str], denom: int) -> list[dict[str, Any]]:
        return [
            {
                "bucket": lbl,
                "count": counter[lbl],
                "pct": round(100.0 * counter[lbl] / denom, 2) if denom else 0.0,
            }
            for lbl in bucket_labels
        ]

    pattern_keys = [
        "linear_cap_tail_append",
        "mult_cap_scale",
        "linear_vol_control_tail",
        "vov_mean_std_cancel",
        "has_ts_regbeta_if",
        "double_ts_regbeta_if",
        "has_conjunctive_min",
        "dual_ind_then_sector_neutralize",
        "has_ts_decay_linear",
        "has_log1p",
        "has_where",
    ]
    pattern_rates = {
        k: {
            "count": sum(1 for d in dissected if d["patterns"][k]),
            "pct": round(100.0 * sum(1 for d in dissected if d["patterns"][k]) / n, 2) if n else 0.0,
        }
        for k in pattern_keys
    }

    return {
        "n_factors": n,
        "total_non_daily_ts_calls": total_calls,
        "all_ts_calls_distribution": _dist_table(all_calls_counts, total_calls),
        "per_factor_max_window_distribution": _dist_table(max_win_counts, n),
        "output_smooth_window_distribution": _dist_table(out_smooth_counts, len(out_wins)),
        "median_max_ts_window": round(median(max_wins), 1) if max_wins else None,
        "mean_max_ts_window": round(mean(max_wins), 1) if max_wins else None,
        "median_output_smooth_window": round(median(out_wins), 1) if out_wins else None,
        "median_stacked_smooth_lag": round(median(stacked_lags), 1) if stacked_lags else None,
        "mean_stacked_smooth_lag": round(mean(stacked_lags), 1) if stacked_lags else None,
        "pct_ge_61d_max_window": round(
            100.0 * sum(1 for w in max_wins if w >= 61) / len(max_wins), 2
        )
        if max_wins
        else 0.0,
        "pct_double_smoothing_stages": round(
            100.0 * sum(1 for d in dissected if d["smoothing_stages"] >= 2) / n, 2
        )
        if n
        else 0.0,
        "median_ts_chain_depth": round(median(chain_depths), 1) if chain_depths else None,
        "median_2sto": round(median([d["two_sided_turnover"] for d in dissected]), 4) if n else None,
        "median_rank_ic_1d": round(median([d["rank_ic_1d"] for d in dissected]), 4) if n else None,
        "median_ir": round(median([d["ir"] for d in dissected]), 3) if n else None,
        "pattern_prevalence": pattern_rates,
    }


def run_96_gems_dissection(repo_root: Path) -> dict[str, Any]:
    rows, corpus_meta = load_three_wave_corpus(repo_root)
    in_sample_guard = assert_strict_in_sample_guard(rows, cutoff=IN_SAMPLE_CUTOFF)

    rejf_rows = [r for r in rows if r["status"] == "rejected"]
    gems = [
        r
        for r in rejf_rows
        if r["corr_vol"] >= -0.15 and r["corr_size"] >= 0.20 and r["corr_liq"] >= 0.05 and r["ir"] >= 0.90
    ]
    gems.sort(key=lambda r: (-r["ir"], -r["corr_liq"]))
    assert len(gems) == 96, f"Expected 96 strict RejF gems, got {len(gems)}"

    dedup_57 = [r for r in rejf_rows if r["passed_all_numeric_gates"]]
    dedup_57.sort(key=lambda r: (-r["ir"], -r["rank_ic_1d"]))
    assert len(dedup_57) == 57, f"Expected 57 dedup-rejected factors, got {len(dedup_57)}"

    accepted_90 = [r for r in rows if r["status"] == "accepted"]
    accepted_midfreq = [r for r in accepted_90 if 0.06 <= r["two_sided_turnover"] < 0.10]

    # Strict 3-leg zero-overlap purity check on all 96 gems
    purity_guard = check_field_group_zero_overlap(gems)
    assert purity_guard["passed"], f"Zero-overlap purity failed: {purity_guard['violations']}"

    dissected_gems = [dissect_factor_ast(r) for r in gems]
    dissected_dedup = [dissect_factor_ast(r) for r in dedup_57]
    dissected_acc = [dissect_factor_ast(r) for r in accepted_90]
    dissected_acc_mid = [dissect_factor_ast(r) for r in accepted_midfreq]

    leg_a_gems = [d for d in dissected_gems if d["leg"] == "Leg_A_fundamental"]
    leg_b_gems = [d for d in dissected_gems if d["leg"] == "Leg_B_zero_overlap_alpha_c"]
    leg_c_gems = [d for d in dissected_gems if d["leg"] == "Leg_C_intraday"]
    assert len(leg_a_gems) == 77 and len(leg_b_gems) == 14 and len(leg_c_gems) == 5

    # Leg B archetype clustering + comparison vs Leg B dedup-rejected slow cluster
    leg_b_archetypes: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for d in leg_b_gems:
        arch = classify_leg_b_archetype(d["fields"], d["patterns"])
        d["archetype"] = arch
        leg_b_archetypes[arch].append(d)

    leg_b_dedup_slow = [d for d in dissected_dedup if d["leg"] == "Leg_B_zero_overlap_alpha_c" and d["two_sided_turnover"] < 0.04]
    dedup_slow_all = [d for d in dissected_dedup if d["two_sided_turnover"] < 0.04]

    # Leg A field frequency & theme aggregation
    leg_a_field_counts = Counter(f for d in leg_a_gems for f in d["fields"])
    leg_a_fin_pair_counts: Counter[str] = Counter()
    leg_a_themes: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for d in leg_a_gems:
        theme = classify_leg_a_theme(d["fields"], d["name"])
        d["theme"] = theme
        leg_a_themes[theme].append(d)
        fin_fields = sorted(f for f in d["fields"] if f.startswith("fin_"))
        for i in range(len(fin_fields)):
            for j in range(i + 1, len(fin_fields)):
                leg_a_fin_pair_counts[f"{fin_fields[i]} + {fin_fields[j]}"] += 1

    # Operator frequency across all 96 gems
    op_counts_96 = Counter()
    for d in dissected_gems:
        op_counts_96.update(d["operators"])

    return {
        "guards": {
            "in_sample_guard": in_sample_guard,
            "zero_overlap_purity_guard": purity_guard,
            "corpus_evaluated": corpus_meta["evaluated_total"],
            "gems_count": len(dissected_gems),
            "dedup_rejected_count": len(dissected_dedup),
            "dedup_slow_lt_004_count": len(dedup_slow_all),
        },
        "window_distributions": {
            "all_96_gems": summarize_window_distribution(dissected_gems),
            "leg_a_77": summarize_window_distribution(leg_a_gems),
            "leg_b_14": summarize_window_distribution(leg_b_gems),
            "leg_c_5": summarize_window_distribution(leg_c_gems),
            "dedup_57_all": summarize_window_distribution(dissected_dedup),
            "dedup_slow_49": summarize_window_distribution(dedup_slow_all),
            "accepted_90_all": summarize_window_distribution(dissected_acc),
            "accepted_midfreq_006_010": summarize_window_distribution(dissected_acc_mid),
        },
        "top_operators_96_gems": dict(op_counts_96.most_common(25)),
        "leg_c_5_intraday_anatomy": leg_c_gems,
        "leg_b_14_alpha_c_anatomy": {
            "archetype_summary": {
                arch: {
                    "count": len(items),
                    "factor_ids": [x["id"] for x in items],
                    "median_ir": round(median([x["ir"] for x in items]), 3),
                    "median_top5_5d": round(
                        median([x["top5_ann_excess_5d"] for x in items if x["top5_ann_excess_5d"] is not None]), 4
                    ),
                    "median_corr_vol": round(median([x["corr_vol"] for x in items]), 4),
                    "median_corr_liq": round(median([x["corr_liq"] for x in items]), 4),
                    "median_2sto": round(median([x["two_sided_turnover"] for x in items]), 4),
                    "median_max_window": round(median([x["max_ts_window"] for x in items if x["max_ts_window"]]), 1),
                    "median_stacked_lag": round(median([x["stacked_smooth_lag"] for x in items]), 1),
                    "top_fields": [k for k, _ in Counter(f for x in items for f in x["fields"]).most_common(8)],
                }
                for arch, items in sorted(leg_b_archetypes.items())
            },
            "factors": leg_b_gems,
            "comparison_vs_dedup_slow": {
                "leg_b_gems_14": summarize_window_distribution(leg_b_gems),
                "leg_b_dedup_slow": summarize_window_distribution(leg_b_dedup_slow),
                "leg_b_dedup_slow_top_fields": dict(
                    Counter(f for x in leg_b_dedup_slow for f in x["fields"]).most_common(12)
                ),
                "leg_b_gems_top_fields": dict(
                    Counter(f for x in leg_b_gems for f in x["fields"]).most_common(12)
                ),
            },
        },
        "leg_a_77_fundamental_anatomy": {
            "theme_summary": {
                theme: {
                    "count": len(items),
                    "top_ids": [x["id"] for x in items[:5]],
                    "median_ir": round(median([x["ir"] for x in items]), 3),
                    "median_top5_5d": round(
                        median([x["top5_ann_excess_5d"] for x in items if x["top5_ann_excess_5d"] is not None]), 4
                    ),
                    "median_corr_vol": round(median([x["corr_vol"] for x in items]), 4),
                    "median_corr_liq": round(median([x["corr_liq"] for x in items]), 4),
                    "median_2sto": round(median([x["two_sided_turnover"] for x in items]), 4),
                }
                for theme, items in sorted(leg_a_themes.items(), key=lambda kv: -len(kv[1]))
            },
            "top_fields_all_77": dict(leg_a_field_counts.most_common(25)),
            "top_fin_field_pairs_all_77": dict(leg_a_fin_pair_counts.most_common(15)),
            "top_15_factors": leg_a_gems[:15],
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Offline AST dissection of 96 RejF hidden gems (zero qworker).")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("scratch/m2_96gems_ast_dissection.json"),
        help="Path to write structured JSON dissection output.",
    )
    args = parser.parse_args()
    repo_root = Path(__file__).resolve().parents[1]
    result = run_96_gems_dissection(repo_root)

    out_path = args.out if args.out.is_absolute() else repo_root / args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    w96 = result["window_distributions"]["all_96_gems"]
    wacc = result["window_distributions"]["accepted_midfreq_006_010"]
    wded = result["window_distributions"]["dedup_57_all"]
    print(f"GUARDS: in_sample={result['guards']['in_sample_guard']['passed']} purity={result['guards']['zero_overlap_purity_guard']['passed']}")
    print(f"96 GEMS: median_2sTO={w96['median_2sto']} median_max_win={w96['median_max_ts_window']}d pct>=61d={w96['pct_ge_61d_max_window']}% median_out_smooth={w96['median_output_smooth_window']}d stacked_lag={w96['median_stacked_smooth_lag']}d")
    print("  96 gems all ts_* call buckets:", [(b["bucket"], b["count"], f"{b['pct']}%") for b in w96["all_ts_calls_distribution"]])
    print("  96 gems max window buckets:   ", [(b["bucket"], b["count"], f"{b['pct']}%") for b in w96["per_factor_max_window_distribution"]])
    print("  96 gems out-smooth buckets:   ", [(b["bucket"], b["count"], f"{b['pct']}%") for b in w96["output_smooth_window_distribution"]])
    print(f"  96 gems linear_cap_tail={w96['pattern_prevalence']['linear_cap_tail_append']} mult_cap={w96['pattern_prevalence']['mult_cap_scale']} decay_linear={w96['pattern_prevalence']['has_ts_decay_linear']}")
    print(f"57 DEDUP: median_2sTO={wded['median_2sto']} median_max_win={wded['median_max_ts_window']}d pct>=61d={wded['pct_ge_61d_max_window']}% stacked_lag={wded['median_stacked_smooth_lag']}d")
    print(f"ACC [0.06,0.10) (n={wacc['n_factors']}): median_2sTO={wacc['median_2sto']} median_max_win={wacc['median_max_ts_window']}d stacked_lag={wacc['median_stacked_smooth_lag']}d")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
