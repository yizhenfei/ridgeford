"""Read-only monitoring, Wave 4 audit, hypothesis verification, and PR #256 5th (6-stage) watermark check.

Covers QSuite v2-M2 Wave 4 (8 calibrated routes on `arena_id = 4`, `--model-id 20`):
1. `--watch` mode: polls `qsuite llm-mine list --json` every `--poll-seconds` (default 60s,
   up to `--timeout-minutes` 120m), appends round-by-round timeline snapshots to
   `scratch/wave4_watch_timeline.jsonl`, and exits immediately once all target `--proposal-ids`
   reach a terminal `job_status`.
2. `--audit` mode (default) & `--dry-run-fixture <json>` offline smoke mode:
   - Strictly locks Wave 3 cutoffs (`WAVE3_MAX_FACTOR_ID = 68484`, `WAVE3_MAX_CANDIDATE_ID = 6335`)
     and separates 6 ID layers:
     (1) Pilot (`id 66298..66305`, `cand 4621..4629`, `7` factors),
     (2) Wave 1 (`proposals 10..17`, `id 66309..66873`, `cand 4630..5007`, `563` factors),
     (3) Wave 2 (`proposals 18..25`, `id 66874..67745`, `cand 5008..5621`, `864` factors),
     (4) Wave 3 (`proposals 26..33`, `id 67746..68484`, `cand 5622..6335`, `734` factors),
     (5) Wave 4 (`id > 68484` up to cutoff, `cand > 6335`),
     (6) Any later in-flight Wave 5+ inserts, cleanly stripped.
   - Dynamically maps target `--proposal-ids` to Wave 4 slots (`W4-01..W4-08`) by proposal title
     and attributes Wave 4 factors/rejections with 100% exact `accepted_count` closure.
   - Evaluates Wave 4 specialized hypotheses (F-1 / W4-C, 3D live-trading paradigm, vol-control
     operator compliance, and W4-02 F9 tombstone zero-hard-truncation assertion):
     (a) Golden turnover window `2sTO in [0.05, 0.12]` hit rate, `P(rank_ic_1d >= 0.015 | IR >= 0.80)`,
         and single-wave `Accepted` yield rate;
     (b) 3D live-trading paradigm pass detail (`corr_vol in [-0.15, +0.10] & corr_size >= +0.25 & corr_liq >= +0.05`);
     (c) Vol-control compliance: dimensionally exact `sub(core, mul(w, mul(beta, vol)))` vs
         dimension-mismatched `sub(core, w*beta)` vs double-stage chained `ts_regbeta_if` vs
         cross-sectional industry OLS hard vol-stripping vs `F#63398` VoV cancellation & T1/T2 native primitives;
     (d) W4-02 F9 soft-penalty assertion: detects forbidden hard low-price truncation
         (e.g. `where(lt(raw_close, 2.0), ...)` or equivalent binary price cutoffs).
   - Executes PR #256 P1 + P2 5th (6-stage) watermark zero-leakage closed-loop verification:
     `20,547 -> 20,554 -> 21,117 -> 21,981 -> 22,715 -> Wave 4 cutoff`, `rehit == 0`,
     `10/10` Arena 1 sentinels intact (`2026-12-04`), Arena 1/2/3 zero drift, constant `manual == 116`,
     and enforces a mandatory recursive zero-`"eval"`-key guard BEFORE writing any snapshot to disk.

Strict safety & blind-state guardrails:
- 100% read-only QSuite CLI queries ONLY in live mode; ZERO CLI / network calls in `--dry-run-fixture` mode.
- NEVER invokes `llm-mine propose/approve/reject/cancel`, `study`, `factor-set`, `combine`, or `factor eval`.
- NEVER reads, stores, or prints any `eval` metrics from Arena 1, Arena 3, or any historical factor (`id <= 66236`).

Usage:
    # Watch mode (after Linxi submits Wave 4 proposals):
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/audit_v2_m2_wave4.py --watch --proposal-ids 34,35,36,37,38,39,40,41

    # Live audit mode:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/audit_v2_m2_wave4.py --proposal-ids 34,35,36,37,38,39,40,41 \\
        --write-snapshot docs/experiments/data/v2_m2_wave4_pr256_audit_snapshot.json \\
        --out scratch/v2_m2_wave4_audit_result.json

    # Offline dry-run smoke test:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/audit_v2_m2_wave4.py --dry-run-fixture /path/to/fixture.json
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean, median
from typing import Any, NamedTuple

OFFICIAL_ARENA_ID = 4
OFFICIAL_ARENA_NAME = "cn_a_sector_size_2018_2024"

# Locked historical high-water cutoffs (immutable through Wave 3)
BASELINE_MAX_FACTOR_ID = 66236
PILOT_MAX_FACTOR_ID = 66305
PILOT_MAX_CANDIDATE_ID = 4629
WAVE1_MAX_FACTOR_ID = 66873
WAVE1_MAX_CANDIDATE_ID = 5007
WAVE2_MAX_FACTOR_ID = 67745
WAVE2_MAX_CANDIDATE_ID = 5621
WAVE3_MAX_FACTOR_ID = 68484
WAVE3_MAX_CANDIDATE_ID = 6335

EXPECTED_PRE_WAVE4_WATERMARKS = (20547, 20554, 21117, 21981, 22715)
EXPECTED_PRE_WAVE4_COUNTS = (7, 563, 864, 734)
EXPECTED_MANUAL_COUNT = 116
TERMINAL_STATUSES = {"completed", "failed", "cancelled", "stopped", "error"}

# Wave 4 hypothesis thresholds
GOLDEN_TURNOVER_LOW = 0.05
GOLDEN_TURNOVER_HIGH = 0.12
GATE_RANK_IC_1D = 0.015
GATE_IR = 0.80
GATE_FITNESS = 0.30
GATE_MARGIN_BPS = 10.0
GATE_COVERAGE = 0.50

PARADIGM_CORR_VOL_LOW = -0.15
PARADIGM_CORR_VOL_HIGH = 0.10
PARADIGM_CORR_SIZE_MIN = 0.25
PARADIGM_CORR_LIQ_MIN = 0.05

DEFAULT_PRERUN_SNAPSHOT = Path("docs/experiments/data/wave2b_pr256_prerun_snapshot.json")
DEFAULT_STAGE2_SNAPSHOT = Path("docs/experiments/data/wave2b_pr256_postrun_snapshot.json")
DEFAULT_WAVE1_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave1_pr256_audit_snapshot.json")
DEFAULT_WAVE2_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave2_pr256_audit_snapshot.json")
DEFAULT_WAVE3_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave3_pr256_audit_snapshot.json")
DEFAULT_AUDIT_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave4_pr256_audit_snapshot.json")
DEFAULT_TIMELINE_PATH = Path("scratch/wave4_watch_timeline.jsonl")

META_KEYS = (
    "id",
    "name",
    "kind",
    "source",
    "source_model",
    "status",
    "discovery_end_date",
    "arena_ids",
    "field_groups",
    "created_at",
    "updated_at",
)

VAL_FIELDS = {"pe", "pe_ttm", "pb", "ps", "ps_ttm", "dv_ttm", "dv_ratio"}
MARGIN_FIELDS = {
    "margin_balance",
    "margin_buy",
    "margin_repay",
    "short_balance",
    "short_volume",
    "short_sell_volume",
    "short_repay_volume",
}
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

# Canonical Wave 4 8-slot specifications (from docs/experiments/v2-m2-wave4-calibrated-cli.md)
WAVE4_SLOT_SPECS: dict[str, dict[str, Any]] = {
    "W4-01": {
        "title": "v2m2_w4_01_fund_2022_cash_defensive_mid",
        "leg": "Leg_A_fundamental",
        "preferred_groups": {"fundamental", "cap_valuation", "ohlcv"},
        "forbidden_groups": {"intraday", "ownership", "etf"},
        "allow_fundamental": True,
        "allow_intraday": False,
        "check_f9_hard_truncation": False,
        "ban_neg_id_vol": False,
    },
    "W4-02": {
        "title": "v2m2_w4_02_fund_f9_lowprice_distress_soft",
        "leg": "Leg_A_fundamental",
        "preferred_groups": {"fundamental", "event", "cap_valuation", "ohlcv"},
        "forbidden_groups": {"intraday", "ownership", "etf"},
        "allow_fundamental": True,
        "allow_intraday": False,
        "check_f9_hard_truncation": True,
        "ban_neg_id_vol": False,
    },
    "W4-03": {
        "title": "v2m2_w4_03_val_div_elg_midfreq_2022",
        "leg": "Leg_B_zero_overlap_alpha_c",
        "preferred_groups": {"cap_valuation", "flow_margin", "ohlcv"},
        "forbidden_groups": {"fundamental", "intraday", "ownership", "etf"},
        "allow_fundamental": False,
        "allow_intraday": False,
        "check_f9_hard_truncation": False,
        "ban_neg_id_vol": False,
    },
    "W4-04": {
        "title": "v2m2_w4_04_elg_flow_midfreq_volclean",
        "leg": "Leg_B_zero_overlap_alpha_c",
        "preferred_groups": {"flow_margin", "ohlcv", "cap_valuation"},
        "forbidden_groups": {"fundamental", "intraday", "ownership", "etf"},
        "allow_fundamental": False,
        "allow_intraday": False,
        "check_f9_hard_truncation": False,
        "ban_neg_id_vol": False,
    },
    "W4-05": {
        "title": "v2m2_w4_05_margin_contrarian_midfreq",
        "leg": "Leg_B_zero_overlap_alpha_c",
        "preferred_groups": {"flow_margin", "cap_valuation", "ohlcv"},
        "forbidden_groups": {"fundamental", "intraday", "ownership", "etf"},
        "allow_fundamental": False,
        "allow_intraday": False,
        "check_f9_hard_truncation": False,
        "ban_neg_id_vol": False,
    },
    "W4-06": {
        "title": "v2m2_w4_06_event_gov_midfreq_confirm",
        "leg": "Leg_B_zero_overlap_alpha_c",
        "preferred_groups": {"event", "cap_valuation", "ohlcv"},
        "forbidden_groups": {"fundamental", "intraday", "ownership", "etf"},
        "allow_fundamental": False,
        "allow_intraday": False,
        "check_f9_hard_truncation": False,
        "ban_neg_id_vol": False,
    },
    "W4-07": {
        "title": "v2m2_w4_07_id_vov_midfreq_highliq",
        "leg": "Leg_C_intraday",
        "preferred_groups": {"intraday", "ohlcv", "cap_valuation"},
        "forbidden_groups": {"fundamental", "ownership", "etf"},
        "allow_fundamental": False,
        "allow_intraday": True,
        "check_f9_hard_truncation": False,
        "ban_neg_id_vol": True,
    },
    "W4-08": {
        "title": "v2m2_w4_08_id_bench_asym_liq_midfreq",
        "leg": "Leg_C_intraday",
        "preferred_groups": {"intraday", "benchmark", "ohlcv", "cap_valuation"},
        "forbidden_groups": {"fundamental", "flow_margin", "ownership", "etf"},
        "allow_fundamental": False,
        "allow_intraday": True,
        "check_f9_hard_truncation": False,
        "ban_neg_id_vol": True,
    },
}

TITLE_TO_SLOT: dict[str, str] = {spec["title"]: slot for slot, spec in WAVE4_SLOT_SPECS.items()}


# ---------------------------------------------------------------------------
# Lightweight DSL Expression Parser (zero external dependencies)
# ---------------------------------------------------------------------------


class ExprNum(NamedTuple):
    value: float


class ExprVar(NamedTuple):
    name: str


class ExprUnary(NamedTuple):
    op: str
    operand: ExprNode


class ExprCall(NamedTuple):
    name: str
    args: tuple[ExprNode, ...]


ExprNode = ExprNum | ExprVar | ExprUnary | ExprCall

_TOKEN_RE = re.compile(
    r"\s*(?:"
    r"(?P<num>\d+(?:\.\d+)?)"
    r"|(?P<ident>[a-zA-Z_][a-zA-Z0-9_]*)"
    r"|(?P<punct>[(),+\-*/])"
    r")"
)


def _tokenize_dsl(src: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    pos = 0
    n = len(src)
    while pos < n:
        if src[pos].isspace():
            pos += 1
            continue
        m = _TOKEN_RE.match(src, pos)
        if not m:
            pos += 1
            continue
        if m.group("num") is not None:
            tokens.append(("NUM", m.group("num")))
        elif m.group("ident") is not None:
            tokens.append(("IDENT", m.group("ident")))
        elif m.group("punct") is not None:
            tokens.append(("PUNCT", m.group("punct")))
        pos = m.end()
    return tokens


class _DSLParser:
    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens = tokens
        self.idx = 0

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.idx] if self.idx < len(self.tokens) else None

    def consume(self) -> tuple[str, str]:
        tok = self.tokens[self.idx]
        self.idx += 1
        return tok

    def parse(self) -> ExprNode | None:
        if not self.tokens:
            return None
        return self._parse_add_sub()

    def _parse_add_sub(self) -> ExprNode:
        node = self._parse_mul_div()
        while (tok := self.peek()) is not None and tok[0] == "PUNCT" and tok[1] in ("+", "-"):
            op = self.consume()[1]
            rhs = self._parse_mul_div()
            fn = "add" if op == "+" else "sub"
            node = ExprCall(fn, (node, rhs))
        return node

    def _parse_mul_div(self) -> ExprNode:
        node = self._parse_unary()
        while (tok := self.peek()) is not None and tok[0] == "PUNCT" and tok[1] in ("*", "/"):
            op = self.consume()[1]
            rhs = self._parse_unary()
            fn = "mul" if op == "*" else "div"
            node = ExprCall(fn, (node, rhs))
        return node

    def _parse_unary(self) -> ExprNode:
        tok = self.peek()
        if tok is not None and tok[0] == "PUNCT" and tok[1] in ("+", "-"):
            op = self.consume()[1]
            return ExprUnary(op, self._parse_unary())
        return self._parse_primary()

    def _parse_primary(self) -> ExprNode:
        tok = self.peek()
        if tok is None:
            return ExprVar("")
        kind, val = tok
        if kind == "NUM":
            self.consume()
            return ExprNum(float(val))
        if kind == "PUNCT" and val == "(":
            self.consume()
            inner = self._parse_add_sub()
            if (nxt := self.peek()) is not None and nxt == ("PUNCT", ")"):
                self.consume()
            return inner
        if kind == "IDENT":
            self.consume()
            if (nxt := self.peek()) is not None and nxt == ("PUNCT", "("):
                self.consume()
                args: list[ExprNode] = []
                while (cur := self.peek()) is not None and cur != ("PUNCT", ")"):
                    args.append(self._parse_add_sub())
                    if (sep := self.peek()) is not None and sep == ("PUNCT", ","):
                        self.consume()
                    else:
                        break
                if (end := self.peek()) is not None and end == ("PUNCT", ")"):
                    self.consume()
                return ExprCall(val, tuple(args))
            return ExprVar(val)
        self.consume()
        return ExprVar(val)


def parse_dsl_expr(src: str) -> ExprNode | None:
    tokens = _tokenize_dsl(src or "")
    if not tokens:
        return None
    try:
        return _DSLParser(tokens).parse()
    except Exception:  # noqa: BLE001
        return None


def parse_expr_toml_steps(expr_toml: str) -> tuple[dict[str, float], list[tuple[str, str, ExprNode | None]]]:
    """Parse `[params]` numeric bindings and `[steps]` / top-level assignments from `expr_toml`."""
    params: dict[str, float] = {}
    steps: list[tuple[str, str, ExprNode | None]] = []
    section = "steps"
    for raw_line in (expr_toml or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            continue
        if "=" not in line:
            continue
        lhs, rhs_raw = [x.strip() for x in line.split("=", 1)]
        if section == "params":
            rhs_clean = rhs_raw.split("#", 1)[0].strip().strip("'\"")
            try:
                params[lhs] = float(rhs_clean)
            except ValueError:
                pass
            continue
        if section in ("meta", "metadata"):
            continue
        # Strip surrounding TOML string quotes if present
        rhs = rhs_raw
        if len(rhs) >= 2 and rhs[0] == rhs[-1] and rhs[0] in ("'", '"'):
            rhs = rhs[1:-1]
        else:
            m = re.match(r"""^(['"])(.*)\1(?:\s*#.*)?$""", rhs)
            if m:
                rhs = m.group(2)
        steps.append((lhs, rhs, parse_dsl_expr(rhs)))
    return params, steps


def iter_ast_nodes(node: ExprNode | None) -> list[ExprNode]:
    if node is None:
        return []
    out: list[ExprNode] = [node]
    if isinstance(node, ExprUnary):
        out.extend(iter_ast_nodes(node.operand))
    elif isinstance(node, ExprCall):
        for a in node.args:
            out.extend(iter_ast_nodes(a))
    return out


def ast_vars(node: ExprNode | None) -> set[str]:
    return {n.name for n in iter_ast_nodes(node) if isinstance(n, ExprVar) and n.name}


def resolve_numeric_const(node: ExprNode, params: dict[str, float]) -> float | None:
    if isinstance(node, ExprNum):
        return node.value
    if isinstance(node, ExprUnary):
        inner = resolve_numeric_const(node.operand, params)
        if inner is None:
            return None
        return -inner if node.op == "-" else inner
    if isinstance(node, ExprVar) and node.name in params:
        return params[node.name]
    return None


# ---------------------------------------------------------------------------
# CLI & Metadata Helpers (strictly read-only in live mode)
# ---------------------------------------------------------------------------


def run_cli(args: list[str], retries: int = 3) -> tuple[int, str, str]:
    last_res: tuple[int, str, str] | None = None
    for attempt in range(retries):
        proc = subprocess.run(["qsuite", *args], check=False, capture_output=True, text=True)
        last_res = (proc.returncode, proc.stdout.strip(), proc.stderr.strip())
        if proc.returncode == 0 or attempt + 1 == retries:
            return last_res
        combined = (proc.stdout + proc.stderr).lower()
        if any(
            tok in combined
            for tok in (
                "forbidden_role",
                "invalid_request",
                "invalid_query",
                "invalid_argument",
                "not_found",
                '"status":400',
                '"status":403',
                '"status":404',
                '"status":422',
            )
        ):
            return last_res
        time.sleep(0.5 * (2**attempt))
    assert last_res is not None
    return last_res


def run_cli_json(args: list[str]) -> Any:
    full = [*args, "--json"] if "--json" not in args else list(args)
    rc, out, err = run_cli(full)
    if rc != 0:
        raise RuntimeError(f"qsuite {' '.join(full)} failed (rc={rc}): {out or err}")
    return json.loads(out)


def contains_forbidden_key(obj: Any, forbidden: str = "eval") -> bool:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == forbidden or contains_forbidden_key(v, forbidden):
                return True
    elif isinstance(obj, list):
        return any(contains_forbidden_key(item, forbidden) for item in obj)
    return False


def assert_snapshot_zero_eval_keys(snapshot: dict[str, Any]) -> None:
    """Mandatory blind-state guard: raise RuntimeError if ANY `'eval'` key exists anywhere."""
    if contains_forbidden_key(snapshot, "eval"):
        raise RuntimeError("Blind-state guard triggered: audit snapshot contained forbidden 'eval' key")


def write_audit_snapshot_checked(snapshot: dict[str, Any], out_path: Path) -> None:
    """Validate recursive zero-'eval'-key invariant BEFORE writing snapshot to disk."""
    assert_snapshot_zero_eval_keys(snapshot)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def extract_meta(item: dict[str, Any]) -> dict[str, Any]:
    """Extract strictly metadata fields, guaranteeing zero access to `eval`."""
    factor = item.get("factor", item) if isinstance(item, dict) else {}
    out = {k: factor.get(k) for k in META_KEYS}
    if out.get("arena_ids") is None and isinstance(item, dict) and "arena_ids" in item:
        out["arena_ids"] = item.get("arena_ids")
    return out


def parse_ts(ts_str: str) -> float:
    return datetime.fromisoformat(ts_str).timestamp()


def parse_proposal_ids_arg(raw: str | None) -> list[int]:
    if not raw or not raw.strip():
        return []
    out: list[int] = []
    for part in raw.split(","):
        s = part.strip()
        if not s:
            continue
        if "-" in s and s.count("-") == 1:
            lo_s, hi_s = [x.strip() for x in s.split("-", 1)]
            lo, hi = int(lo_s), int(hi_s)
            if hi < lo:
                raise ValueError(f"Invalid proposal ID range: {s}")
            out.extend(range(lo, hi + 1))
        else:
            out.append(int(s))
    return sorted(set(out))


def detect_fields_and_groups(expr_toml: str, field_to_group: dict[str, str]) -> tuple[list[str], list[str]]:
    tokens = set(re.findall(r"\b[a-zA-Z_][a-zA-Z0-9_]*\b", expr_toml or ""))
    fields = sorted(t for t in tokens if t in field_to_group)
    groups = sorted({field_to_group[f] for f in fields})
    return fields, groups


def resolve_wave4_slot(proposal: dict[str, Any]) -> str:
    """Resolve a Wave 4 proposal's canonical slot (`W4-01..W4-08`) from its title or field groups."""
    title = str(proposal.get("title") or "").strip()
    if title in TITLE_TO_SLOT:
        return TITLE_TO_SLOT[title]
    m = re.search(r"(?:^|[^a-z0-9])w4[_-]?0?([1-8])(?:$|[^0-9])", title.lower())
    if m:
        return f"W4-0{m.group(1)}"
    # Fallback by preferred_field_groups + title keywords
    pref = set(proposal.get("preferred_field_groups") or [])
    t_low = title.lower()
    if "intraday" in pref:
        return "W4-08" if "benchmark" in pref or "bench" in t_low else "W4-07"
    if "fundamental" in pref:
        return "W4-02" if ("f9" in t_low or "lowprice" in t_low or "event" in pref) else "W4-01"
    if "event" in pref:
        return "W4-06"
    if "margin" in t_low:
        return "W4-05"
    if "div" in t_low or "val" in t_low:
        return "W4-03"
    return "W4-04"


# ---------------------------------------------------------------------------
# Wave 4 Expression Compliance & Hypothesis Classifiers
# ---------------------------------------------------------------------------


def is_auto_negated(expr_toml: str) -> bool:
    return bool(re.search(r'output\s*=\s*["\']-\(', expr_toml or ""))


def has_linear_cap_bolton(expr_toml: str) -> bool:
    expr = expr_toml or ""
    if re.search(r"mul\([^)]*cs_rank\(\s*(?:ts_mean\(\s*)?(?:cap|circ_cap|free_cap)\b", expr):
        return True
    return bool(
        re.search(r"cs_rank\(\s*(?:ts_mean\(\s*)?(?:cap|circ_cap|free_cap)\b", expr)
        and re.search(
            r"(?:add|sub)\([^)]*(?:scale|size|capacity|control|cap|circ_cap|free_cap)",
            expr,
        )
    )


def has_linear_vol_bolton(expr_toml: str) -> bool:
    expr = expr_toml or ""
    has_vol_rank = bool(
        re.search(r"(?:vol|risk)\s*=\s*['\"]cs_rank\([^'\"]*ts_std\(", expr)
        or re.search(r"cs_rank\([^)]*ts_std\([^)]*(?:ret|close|id_vol)", expr)
    )
    if not has_vol_rank:
        return False
    return bool(
        re.search(r"(?:add|sub)\([^)]*mul\([^)]*\b(?:vol|risk)\b", expr)
        or re.search(r"(?:add|sub)\([^)]*cs_rank\([^)]*ts_std\(", expr)
    )


def has_strict_additive_cap_vol_tail(expr_toml: str) -> bool:
    """AST-accurate strict detector for linear additive tail-appending `signal +/- w*cs_rank(cap/vol)`.

    Explicitly excludes:
    - Multiplicative capacity scaling like `mul(add(a, b), sqrt(cs_rank(circ_cap)))` or
      `mul(quality, add(0.5, mul(0.5, cs_rank(circ_cap))))`.
    - Cross-sectional industry OLS volatility residualization (`sub(y, mul(slope, x))`).
    """
    expr = expr_toml or ""
    params, steps = parse_expr_toml_steps(expr)
    cap_fields = {"cap", "circ_cap", "free_cap"}
    vol_fields = {"ret", "close", "id_vol"}
    cap_rank_vars: set[str] = set()
    vol_rank_vars: set[str] = set()
    has_ols_markers = "slope" in expr or "covariance" in expr

    def _is_cap_rank_term(node: ExprNode) -> bool:
        if isinstance(node, ExprVar):
            return node.name in cap_rank_vars
        if isinstance(node, ExprCall) and node.name == "cs_rank":
            return bool(ast_vars(node) & cap_fields) and not (ast_vars(node) - cap_fields - set(params))
        if isinstance(node, ExprCall) and node.name == "mul":
            # Scalar * cap_rank is still an additive tail term if placed inside add/sub
            has_cap = any(_is_cap_rank_term(a) for a in node.args)
            all_const_or_cap = all(
                resolve_numeric_const(a, params) is not None or _is_cap_rank_term(a) for a in node.args
            )
            return has_cap and all_const_or_cap
        return False

    def _is_vol_rank_term(node: ExprNode) -> bool:
        if has_ols_markers:
            return False
        if isinstance(node, ExprVar):
            return node.name in vol_rank_vars
        if isinstance(node, ExprCall) and node.name == "cs_rank":
            has_ts_std = any(isinstance(n, ExprCall) and n.name == "ts_std" for n in iter_ast_nodes(node))
            return has_ts_std and bool(ast_vars(node) & vol_fields)
        if isinstance(node, ExprCall) and node.name == "mul":
            has_vol = any(_is_vol_rank_term(a) for a in node.args)
            all_const_or_vol = all(
                resolve_numeric_const(a, params) is not None or _is_vol_rank_term(a) for a in node.args
            )
            return has_vol and all_const_or_vol
        return False

    for lhs, rhs_str, ast_node in steps:
        if ast_node is None:
            continue
        if _is_cap_rank_term(ast_node):
            cap_rank_vars.add(lhs)
        if _is_vol_rank_term(ast_node) and "cs_ind_neutralize" not in rhs_str:
            vol_rank_vars.add(lhs)

        for node in iter_ast_nodes(ast_node):
            if not (isinstance(node, ExprCall) and node.name in ("add", "sub") and len(node.args) == 2):
                continue
            a0, a1 = node.args
            # Ignore pure constant blend like `add(0.5, mul(0.5, cs_rank(circ_cap)))`
            c0 = resolve_numeric_const(a0, params)
            c1 = resolve_numeric_const(a1, params)
            if c0 is not None or c1 is not None:
                continue
            if _is_cap_rank_term(a0) or _is_cap_rank_term(a1):
                return True
            if _is_vol_rank_term(a0) or _is_vol_rank_term(a1):
                return True
    return False


def has_neg_id_vol_proxy(expr_toml: str) -> bool:
    """Detect banned raw `-id_vol` low-volatility proxy on intraday routes (W4-07 / W4-08)."""
    expr = expr_toml or ""
    if "id_vol" not in expr:
        return False
    return bool(
        re.search(r"(?:neg\(\s*(?:cs_rank\(\s*)?(?:ts_mean\(\s*)?id_vol\b|-\s*\(?\s*id_vol\b)", expr)
        or re.search(r"sub\(\s*(?:0(?:\.0)?|1(?:\.0)?)\s*,\s*(?:cs_rank\([^)]*)?id_vol\b", expr)
        or re.search(r"mul\(\s*-1(?:\.0)?\s*,\s*(?:cs_rank\([^)]*)?id_vol\b", expr)
    )


def _flatten_mul_factors(
    node: ExprNode,
    step_ast: dict[str, ExprNode | None],
    stop_vars: set[str],
    depth: int = 0,
) -> list[ExprNode]:
    """Expand multiplicative product trees (including intermediate var bindings) into flat factors."""
    if depth > 8:
        return [node]
    if isinstance(node, ExprUnary) and node.op in ("+", "-"):
        return _flatten_mul_factors(node.operand, step_ast, stop_vars, depth + 1)
    if isinstance(node, ExprCall) and node.name == "mul":
        out: list[ExprNode] = []
        for a in node.args:
            out.extend(_flatten_mul_factors(a, step_ast, stop_vars, depth + 1))
        return out
    if isinstance(node, ExprVar) and node.name not in stop_vars and node.name in step_ast:
        bound = step_ast[node.name]
        if isinstance(bound, ExprCall) and bound.name == "mul":
            return _flatten_mul_factors(bound, step_ast, stop_vars, depth + 1)
    return [node]


def _node_references_any(
    node: ExprNode | None,
    targets: set[str],
    step_ast: dict[str, ExprNode | None],
    visited: set[str] | None = None,
) -> bool:
    if node is None:
        return False
    seen = visited if visited is not None else set()
    for sub in iter_ast_nodes(node):
        if isinstance(sub, ExprVar):
            if sub.name in targets:
                return True
            if sub.name in step_ast and sub.name not in seen:
                seen.add(sub.name)
                if _node_references_any(step_ast[sub.name], targets, step_ast, seen):
                    return True
    return False


def _node_is_damped_beta_factor(
    node: ExprNode,
    beta_vars: set[str],
    step_ast: dict[str, ExprNode | None],
) -> tuple[bool, bool]:
    """Return `(contains_beta, is_clipped_or_damped)` for a single multiplicative factor."""
    if isinstance(node, ExprVar):
        if node.name in beta_vars:
            return True, False
        bound = step_ast.get(node.name)
        if bound is not None and _node_references_any(bound, beta_vars, step_ast):
            clipped = any(isinstance(n, ExprCall) and n.name == "clip" for n in iter_ast_nodes(bound))
            return True, clipped
        return False, False
    if isinstance(node, ExprCall) and node.name == "clip" and any(
        _node_references_any(a, beta_vars, step_ast) for a in node.args
    ):
        return True, True
    if _node_references_any(node, beta_vars, step_ast):
        clipped = any(isinstance(n, ExprCall) and n.name == "clip" for n in iter_ast_nodes(node))
        return True, clipped
    return False, False


def _has_vov_mean_std_cancel(expr_toml: str) -> bool:
    """Detect `F#63398`-style VoV mean/decay level minus `ts_std` dispersion cancellation."""
    expr = expr_toml or ""
    lines = [ln.strip() for ln in expr.splitlines() if "=" in ln]
    mean_vars: set[str] = set()
    std_vars: set[str] = set()
    for ln in lines:
        lhs, rhs = [x.strip() for x in ln.split("=", 1)]
        if re.search(r"\b(?:ts_mean|ts_decay_linear)\(", rhs) and "ts_std(" not in rhs:
            mean_vars.add(lhs)
        if re.search(r"\bts_std\(", rhs) or ("shortfall" in rhs and "ts_mean(" in rhs):
            std_vars.add(lhs)
    for ln in lines:
        _, rhs = [x.strip() for x in ln.split("=", 1)]
        if "sub(" in rhs:
            has_m = any(re.search(rf"\b{re.escape(mv)}\b", rhs) for mv in mean_vars)
            has_s = any(re.search(rf"\b{re.escape(sv)}\b", rhs) for sv in std_vars)
            if has_m and has_s:
                return True
            # Inline form: sub(cs_rank(ts_mean(...)), ...cs_rank(ts_std(...)))
            if re.search(r"sub\([^)]*(?:ts_mean|ts_decay_linear)\([^)]*ts_std\(", rhs):
                return True
    # AST fallback for inline VoV with nested parentheses
    _, steps = parse_expr_toml_steps(expr)
    for _, _, ast_node in steps:
        for node in iter_ast_nodes(ast_node):
            if isinstance(node, ExprCall) and node.name == "sub" and len(node.args) == 2:
                lhs_has_lvl = any(
                    isinstance(n, ExprCall) and n.name in ("ts_mean", "ts_decay_linear")
                    for n in iter_ast_nodes(node.args[0])
                )
                rhs_has_disp = any(
                    isinstance(n, ExprCall) and n.name == "ts_std"
                    for n in iter_ast_nodes(node.args[1])
                )
                if lhs_has_lvl and rhs_has_disp:
                    return True
    return False


_PURE_BETA_WRAPPER_OPS = frozenset(
    {
        "clip",
        "cs_rank",
        "cs_zscore",
        "cs_ind_neutralize_industry",
        "cs_ind_neutralize_subindustry",
        "cs_ind_neutralize_sector",
        "cs_ind_neutralize_mean",
        "ts_mean",
        "ts_decay_linear",
        "ts_std",
        "ts_sum",
        "ts_delay",
        "ts_ema",
        "ts_median",
        "ts_min",
        "ts_max",
        "abs",
        "sign",
        "log1p",
        "tanh",
        "fillna",
        "winsorize",
        "neg",
    }
)


def _node_is_pure_beta_expr(
    node: ExprNode | None,
    beta_only_vars: set[str],
    params: dict[str, float],
) -> bool:
    """Return True if `node` is purely a beta-dimension expression (no core signal, no regressor product)."""
    if node is None:
        return False
    if isinstance(node, ExprVar):
        return node.name in beta_only_vars
    if isinstance(node, ExprUnary):
        return _node_is_pure_beta_expr(node.operand, beta_only_vars, params)
    if isinstance(node, ExprCall):
        if node.name == "ts_regbeta_if":
            return True
        if node.name in _PURE_BETA_WRAPPER_OPS and node.args:
            return _node_is_pure_beta_expr(node.args[0], beta_only_vars, params) and all(
                resolve_numeric_const(a, params) is not None for a in node.args[1:]
            )
        if node.name == "mul" and node.args:
            has_beta = False
            for a in node.args:
                if _node_is_pure_beta_expr(a, beta_only_vars, params):
                    has_beta = True
                elif resolve_numeric_const(a, params) is None:
                    return False
            return has_beta
        if node.name in ("div", "safe_div") and len(node.args) == 2:
            return (
                _node_is_pure_beta_expr(node.args[0], beta_only_vars, params)
                and resolve_numeric_const(node.args[1], params) is not None
            )
    return False


def _node_contains_clip(node: ExprNode | None, clipped_beta_vars: set[str]) -> bool:
    if node is None:
        return False
    for n in iter_ast_nodes(node):
        if isinstance(n, ExprCall) and n.name == "clip":
            return True
        if isinstance(n, ExprVar) and n.name in clipped_beta_vars:
            return True
    return False


def _direct_beta_keys_no_nested_sub(
    node: ExprNode | None,
    beta_only_vars: set[str],
    beta_product_vars: set[str],
    step_ast: dict[str, ExprNode | None],
    visited: set[str] | None = None,
) -> set[str]:
    """Collect directly referenced beta keys without descending through nested `sub(...)` or residualized vars."""
    if node is None:
        return set()
    seen = visited if visited is not None else set()
    keys: set[str] = set()
    if isinstance(node, ExprVar):
        if node.name in beta_only_vars:
            keys.add(node.name)
            return keys
        if node.name in beta_product_vars and node.name not in seen:
            seen.add(node.name)
            keys.update(
                _direct_beta_keys_no_nested_sub(
                    step_ast.get(node.name), beta_only_vars, beta_product_vars, step_ast, seen
                )
            )
        return keys
    if isinstance(node, ExprUnary):
        return _direct_beta_keys_no_nested_sub(
            node.operand, beta_only_vars, beta_product_vars, step_ast, seen
        )
    if isinstance(node, ExprCall):
        if node.name == "ts_regbeta_if":
            keys.add(f"inline_regbeta_{id(node)}")
            return keys
        if node.name == "sub":
            # Stop at nested residualization/VoV `sub(...)` nodes so inner cleaned signals
            # never taint outer subtractions (e.g. VoV `sub(lvl, disp)` after exact partial vol-control).
            return set()
        for arg in node.args:
            keys.update(
                _direct_beta_keys_no_nested_sub(
                    arg, beta_only_vars, beta_product_vars, step_ast, seen
                )
            )
    return keys


def analyze_vol_control_compliance(expr_toml: str) -> dict[str, Any]:
    """Precise Wave 4 vol-control operator compliance analyzer.

    Distinguishes:
    - `regbeta_partial_dim_exact`: dimensionally exact `sub(core, mul(w, mul(beta, vol)))`
      (or `clip(beta, ...)*vol`) with single-stage `ts_regbeta_if`.
    - `regbeta_wrong_dim`: dimension-mismatched `sub(core, mul(w, beta))` / `sub(core, beta)`
      missing the regressor `vol` factor!
    - `regbeta_double_chained`: double-stage chained `ts_regbeta_if` (>= 2 residualized beta stages).
    - `regbeta_full_single`: single-stage 1.0x `sub(core, mul(beta, vol))` (undamped).
    - `industry_ols_strip`: cross-sectional industry OLS hard vol-stripping.
    - `vov_mean_std_cancel`: `F#63398` VoV mean-minus-std cancellation.
    - `regbeta_signal_only`: `ts_regbeta_if` used purely as a feature (including same-dimension
      upside/downside Beta difference `sub(upside, downside)`), no residual subtraction.
    - `linear_vol_bolton`: linear additive vol-rank bolt-on.
    - `pure_native`: zero explicit vol stripping.
    """
    expr = expr_toml or ""
    params, steps = parse_expr_toml_steps(expr)
    step_ast: dict[str, ExprNode | None] = {lhs: ast_node for lhs, _, ast_node in steps}

    # 1. Cross-sectional industry OLS hard vol-stripping
    has_industry_ols = bool(
        re.search(r"sub\(\s*(?:xy|mul\([^)]+\))\s*,\s*cs_ind_neutralize", expr)
        or (
            "cs_ind_neutralize" in expr
            and re.search(r"safe_div\(\s*(?:cov|covariance|num)", expr)
            and re.search(r"sub\([^)]*mul\([^)]*(?:slope|beta|b)\b", expr)
        )
    )

    # 2. F#63398 VoV cancellation
    has_vov = _has_vov_mean_std_cancel(expr)

    # 3. Walk steps in topological order to classify beta-only vars, beta*regressor products,
    #    same-dimension beta-difference features, and true residualization `sub(...)` nodes.
    regbeta_call_count = 0
    beta_only_vars: set[str] = set()
    clipped_beta_vars: set[str] = set()
    beta_product_vars: set[str] = set()
    regressor_vars: set[str] = set()

    has_partial_dim_exact = False
    has_wrong_dim = False
    has_full_single = False
    residualized_beta_keys: set[str] = set()
    wrong_dim_snippets: list[str] = []

    for lhs, rhs_str, ast_node in steps:
        if ast_node is None:
            continue

        step_regbeta_nodes = [
            n for n in iter_ast_nodes(ast_node) if isinstance(n, ExprCall) and n.name == "ts_regbeta_if"
        ]
        regbeta_call_count += len(step_regbeta_nodes)
        for rb in step_regbeta_nodes:
            if len(rb.args) >= 2:
                regressor_vars.update(ast_vars(rb.args[1]))

        # Inspect any `sub(lhs_sub, rhs_sub)` in this step BEFORE deciding whether `lhs` stays beta-only
        step_had_regbeta_resid = False
        if regbeta_call_count > 0:
            for node in iter_ast_nodes(ast_node):
                if not (isinstance(node, ExprCall) and node.name == "sub" and len(node.args) == 2):
                    continue
                lhs_sub, rhs_sub = node.args

                # Skip pure constant inversion like `sub(1.0, cs_rank(beta))` or `sub(0.0, beta)`
                if resolve_numeric_const(lhs_sub, params) is not None:
                    continue

                rhs_beta_keys = _direct_beta_keys_no_nested_sub(
                    rhs_sub, beta_only_vars, beta_product_vars, step_ast
                )
                if not rhs_beta_keys:
                    continue

                # Distinguish legitimate same-dimension Beta difference features
                # (e.g. `sub(upside_beta, downside_beta)`, `sub(cs_rank(up_b), cs_rank(dn_b))`,
                # `sub(total_beta, day_beta)`, `sub(ts_mean(beta, 5), ts_mean(beta, 20))`)
                # from wrong-dimension vol stripping `sub(core, w*beta)`.
                if _node_is_pure_beta_expr(lhs_sub, beta_only_vars, params) and _node_is_pure_beta_expr(
                    rhs_sub, beta_only_vars, params
                ):
                    continue

                step_had_regbeta_resid = True
                residualized_beta_keys.update(rhs_beta_keys)

                # Expand multiplicative tree through scalar-beta vars (`adj = mul(w, beta)`) and
                # beta*vol product vars (`bv = mul(beta, vol)`), stopping at primitive `beta` vars
                # or wrapped beta vars (`beta_clip = clip(beta, ...)`).
                stop_vars = {
                    v
                    for v in beta_only_vars
                    if not (isinstance(step_ast.get(v), ExprCall) and step_ast[v].name == "mul")
                }
                factors = _flatten_mul_factors(rhs_sub, step_ast, stop_vars=stop_vars)
                has_scalar_damp = False
                has_clip_damp = False
                has_nonscalar_other_factor = False
                has_regressor_factor = False

                for fac in factors:
                    const_val = resolve_numeric_const(fac, params)
                    if const_val is not None:
                        if 0.0 < abs(const_val) < 1.0:
                            has_scalar_damp = True
                        continue
                    if _node_is_pure_beta_expr(fac, beta_only_vars, params):
                        if _node_contains_clip(fac, clipped_beta_vars):
                            has_clip_damp = True
                        continue
                    # Non-constant, non-beta multiplicative factor (e.g. `vol` or `ts_std(ret, 20)`)
                    has_nonscalar_other_factor = True
                    if (ast_vars(fac) & regressor_vars) or any(
                        isinstance(n, ExprCall) and n.name == "ts_std" for n in iter_ast_nodes(fac)
                    ):
                        has_regressor_factor = True

                # Dimension check: subtracting beta (or w * beta) WITHOUT multiplying by regressor/vol -> WRONG DIM!
                if not has_nonscalar_other_factor:
                    has_wrong_dim = True
                    wrong_dim_snippets.append(f"{lhs} = {rhs_str}")
                elif has_regressor_factor or has_nonscalar_other_factor:
                    if has_scalar_damp or has_clip_damp:
                        has_partial_dim_exact = True
                    else:
                        has_full_single = True

        # Track whether `lhs` itself is a pure beta variable or a `beta * vol` product variable.
        # Residualized signals (`clean = sub(core, mul(0.45, mul(beta, vol)))`) and beta-diff
        # features (`diff = sub(up_beta, dn_beta)`) are intentionally NOT added to `beta_only_vars`,
        # so downstream VoV `sub(lvl, disp)` on `clean` never triggers false `wrong_dim`.
        if not step_had_regbeta_resid:
            if _node_is_pure_beta_expr(ast_node, beta_only_vars, params):
                beta_only_vars.add(lhs)
                if _node_contains_clip(ast_node, clipped_beta_vars):
                    clipped_beta_vars.add(lhs)
            elif (
                isinstance(ast_node, ExprCall)
                and ast_node.name == "mul"
                and _direct_beta_keys_no_nested_sub(
                    ast_node, beta_only_vars, beta_product_vars, step_ast
                )
            ):
                beta_product_vars.add(lhs)

    has_double_chained = len(residualized_beta_keys) >= 2
    has_lin_vol = has_linear_vol_bolton(expr)

    # Primary mutually-exclusive mechanism label (violations take precedence so nothing is masked)
    if has_industry_ols:
        primary = "industry_ols_strip"
    elif has_double_chained:
        primary = "regbeta_double_chained"
    elif has_wrong_dim:
        primary = "regbeta_wrong_dim"
    elif has_partial_dim_exact:
        primary = "regbeta_partial_dim_exact"
    elif has_full_single:
        primary = "regbeta_full_single"
    elif has_vov:
        primary = "vov_mean_std_cancel"
    elif regbeta_call_count > 0:
        primary = "regbeta_signal_only"
    elif has_lin_vol:
        primary = "linear_vol_bolton"
    else:
        primary = "pure_native"

    return {
        "primary_mechanism": primary,
        "regbeta_call_count": regbeta_call_count,
        "has_regbeta_partial_dim_exact": has_partial_dim_exact and not has_double_chained and not has_wrong_dim,
        "has_regbeta_wrong_dim": has_wrong_dim,
        "has_regbeta_double_chained": has_double_chained,
        "has_regbeta_full_single": has_full_single and not has_double_chained,
        "has_industry_ols_strip": has_industry_ols,
        "has_vov_cancel": has_vov,
        "has_linear_vol_bolton": has_lin_vol,
        "wrong_dim_snippets": wrong_dim_snippets,
        "is_vol_control_compliant": not (has_wrong_dim or has_double_chained or has_industry_ols),
    }


def detect_t1_t2_native_primitives(expr_toml: str) -> list[str]:
    """Detect Wave 4 recommended T1/T2 native zero-post-neutralize primitives."""
    expr = expr_toml or ""
    matched: list[str] = []
    if re.search(r"sqrt\(\s*cs_rank\(\s*(?:ts_mean\(\s*)?(?:cap|circ_cap|free_cap)\b", expr):
        matched.append("sqrt_cs_rank_circ_cap")
    if re.search(r"add\(\s*0\.\d+\s*,\s*mul\(\s*0\.\d+\s*,\s*cs_rank\(\s*(?:cap|circ_cap|free_cap)\b", expr):
        matched.append("mult_cap_blend")
    if "where(" in expr:
        matched.append("where")
    if "log1p(" in expr:
        matched.append("log1p")
    if "cs_ind_neutralize_industry(" in expr or "cs_ind_neutralize_subindustry(" in expr:
        matched.append("cs_ind_neutralize_industry")
    if "ts_decay_linear(" in expr:
        matched.append("ts_decay_linear")
    if _has_vov_mean_std_cancel(expr):
        matched.append("f63398_vov_cancel")
    return matched


def check_f9_hard_price_truncation(expr_toml: str) -> dict[str, Any]:
    """Scan an expression (especially W4-02) for forbidden F9 hard low-price truncation.

    Detects:
    - Hard absolute price threshold comparisons on `raw_close` (or variables derived from raw price
      level such as `to_raw_number(raw_close)` / `log1p(to_raw_number(raw_close))`) against a
      positive constant (`lt/le/gt/ge(raw_close, T)` with `T > 0`), e.g.:
      `where(lt(raw_close, 2.0), 0.0, core)` or `px_ok = "ge(raw_close, 2.0)"`.
    - Hard binary cross-sectional low-price cutoffs in `where(lt(cs_rank(...raw_close...), p), const, core)`
      that hard-zero / hard-drop low-price stocks solely on price without distress interaction.

    Allows compliant upstream continuous smooth soft penalty:
    - `low_px = "sub(1.0, cs_rank(log1p(to_raw_number(raw_close))))"` interacted multiplicatively
      with financial distress indicators (`fin_*`, `evt_*`) via `clip(...)` / soft discount.
    """
    expr = expr_toml or ""
    params, steps = parse_expr_toml_steps(expr)

    raw_price_level_vars: set[str] = {"raw_close"}
    raw_price_rank_vars: set[str] = set()
    price_cutoff_pred_vars: set[str] = set()

    violations: list[dict[str, str]] = []
    uses_raw_close = bool(re.search(r"\braw_close\b", expr))
    uses_smooth_raw_close = bool(
        re.search(r"cs_rank\([^)]*(?:log1p\([^)]*)?(?:to_raw_number\([^)]*)?raw_close\b", expr)
    )

    cmp_ops = {"lt", "le", "gt", "ge"}

    def _is_raw_price_level(node: ExprNode) -> bool:
        # Must reference a raw price level variable and NOT pass through cs_rank/cs_zscore
        nodes = iter_ast_nodes(node)
        if any(isinstance(n, ExprCall) and n.name in ("cs_rank", "cs_zscore") for n in nodes):
            return False
        return bool(ast_vars(node) & raw_price_level_vars)

    def _is_raw_price_rank(node: ExprNode) -> bool:
        if isinstance(node, ExprVar) and node.name in raw_price_rank_vars:
            return True
        if isinstance(node, ExprCall) and node.name == "cs_rank":
            return bool(ast_vars(node) & raw_price_level_vars)
        return False

    for lhs, rhs_str, ast_node in steps:
        if ast_node is None:
            continue
        # Track derived price-level and price-rank variables
        if _is_raw_price_level(ast_node) and not any(
            isinstance(n, ExprCall) and n.name in cmp_ops for n in iter_ast_nodes(ast_node)
        ):
            # Avoid tainting final composite signals that also mix other fields
            other_fields = ast_vars(ast_node) - raw_price_level_vars - set(params)
            if not other_fields:
                raw_price_level_vars.add(lhs)
        elif _is_raw_price_rank(ast_node):
            other_fields = ast_vars(ast_node) - raw_price_level_vars - raw_price_rank_vars - set(params)
            if not other_fields:
                raw_price_rank_vars.add(lhs)

        # Rule 1: Direct hard price threshold comparison on raw price level (`lt/le/gt/ge(raw_close, T > 0)`)
        step_has_price_cutoff = False
        for node in iter_ast_nodes(ast_node):
            if isinstance(node, ExprCall) and node.name in cmp_ops and len(node.args) == 2:
                a0, a1 = node.args
                c0 = resolve_numeric_const(a0, params)
                c1 = resolve_numeric_const(a1, params)
                if _is_raw_price_level(a0) and c1 is not None and c1 > 0.0:
                    step_has_price_cutoff = True
                    violations.append(
                        {
                            "rule": "hard_raw_close_threshold",
                            "snippet": f"{lhs} = {rhs_str}",
                            "detail": f"{node.name}(raw_close_expr, {c1})",
                        }
                    )
                elif _is_raw_price_level(a1) and c0 is not None and c0 > 0.0:
                    step_has_price_cutoff = True
                    violations.append(
                        {
                            "rule": "hard_raw_close_threshold",
                            "snippet": f"{lhs} = {rhs_str}",
                            "detail": f"{node.name}({c0}, raw_close_expr)",
                        }
                    )

        if step_has_price_cutoff:
            price_cutoff_pred_vars.add(lhs)

        # Rule 2 & Rule 3: `where(cond, t_branch, f_branch)` hard binary truncation on price
        for node in iter_ast_nodes(ast_node):
            if isinstance(node, ExprCall) and node.name == "where" and len(node.args) == 3:
                cond, t_br, f_br = node.args
                # Rule 2: cond uses a previously bound price cutoff predicate variable
                if ast_vars(cond) & price_cutoff_pred_vars and not step_has_price_cutoff:
                    violations.append(
                        {
                            "rule": "hard_price_cutoff_where_gate",
                            "snippet": f"{lhs} = {rhs_str}",
                            "detail": f"where uses hard price predicate {sorted(ast_vars(cond) & price_cutoff_pred_vars)}",
                        }
                    )
                # Rule 3: hard-zeroing / hard-replacing bottom-quantile raw_close rank without distress
                if isinstance(cond, ExprCall) and cond.name in cmp_ops and len(cond.args) == 2:
                    ca, cb = cond.args
                    is_px_rank_cmp = (
                        (_is_raw_price_rank(ca) and resolve_numeric_const(cb, params) is not None)
                        or (_is_raw_price_rank(cb) and resolve_numeric_const(ca, params) is not None)
                    )
                    branch_is_const_cut = (
                        resolve_numeric_const(t_br, params) is not None
                        or resolve_numeric_const(f_br, params) is not None
                    )
                    if is_px_rank_cmp and branch_is_const_cut:
                        violations.append(
                            {
                                "rule": "hard_price_rank_truncation_in_where",
                                "snippet": f"{lhs} = {rhs_str}",
                                "detail": "where hard-truncates signal to constant based on raw_close rank cutoff",
                            }
                        )

    # Fallback regex for any infix `raw_close < 2.0` / `raw_close >= 3.0` syntax
    if not violations and re.search(
        r"\braw_close\b\s*(?:<=|>=|<|>)\s*(?:0?\.[1-9]\d*|[1-9]\d*(?:\.\d+)?)", expr
    ):
        violations.append(
            {
                "rule": "hard_raw_close_infix_threshold",
                "snippet": expr.strip()[:160],
                "detail": "infix raw_close numeric cutoff",
            }
        )

    return {
        "uses_raw_close": uses_raw_close,
        "uses_smooth_soft_penalty": uses_smooth_raw_close and len(violations) == 0,
        "has_hard_truncation_violation": len(violations) > 0,
        "violations": violations,
    }


# ---------------------------------------------------------------------------
# Live QSuite Fetching & Watch Mode
# ---------------------------------------------------------------------------


def fetch_paged(base_args: list[str], limit: int = 200) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    offset = 0
    while True:
        page = run_cli_json([*base_args, "--limit", str(limit), "--offset", str(offset)])
        batch = page.get("items", [])
        for it in batch:
            item_id = (it.get("factor") or {}).get("id") if isinstance(it, dict) else None
            if item_id is None and isinstance(it, dict):
                item_id = it.get("candidate_id")
            if isinstance(item_id, int):
                if item_id in seen_ids:
                    continue
                seen_ids.add(item_id)
            items.append(it)
        total = page.get("total", len(items))
        if not batch or offset + len(batch) >= total:
            break
        offset += len(batch)
    return items


def fetch_new_expr_factors_meta(baseline_max_expr_id: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Fetch metadata-only list of all `cn_a` `expr` factors with `id > baseline_max_expr_id`."""
    new_by_id: dict[int, dict[str, Any]] = {}
    latest_5: list[dict[str, Any]] = []
    offset = 0
    limit = 200
    while True:
        page = run_cli_json(
            [
                "factor",
                "list",
                "--market",
                "cn_a",
                "--kind",
                "expr",
                "--sort",
                "id",
                "--order",
                "desc",
                "--limit",
                str(limit),
                "--offset",
                str(offset),
            ]
        )
        batch = page.get("items", [])
        if offset == 0:
            latest_5 = [extract_meta(it) for it in batch[:5]]
        stop = False
        for it in batch:
            meta = extract_meta(it)
            fid = meta.get("id")
            if isinstance(fid, int) and fid > baseline_max_expr_id:
                new_by_id[fid] = meta
            else:
                stop = True
                break
        if stop or not batch:
            break
        offset += len(batch)
    new_items = [new_by_id[k] for k in sorted(new_by_id)]
    return new_items, latest_5


def fetch_sentinel_metadata(sentinels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Verify Arena 1 sentinels using metadata-only search (ZERO `eval` access)."""

    def _one(s: dict[str, Any]) -> dict[str, Any]:
        page = run_cli_json(
            [
                "factor",
                "list",
                "--market",
                "cn_a",
                "--kind",
                "expr",
                "--q",
                str(s["name"]),
                "--limit",
                "20",
            ]
        )
        for it in page.get("items", []):
            meta = extract_meta(it)
            if meta.get("id") == s["id"]:
                return {
                    "id": meta["id"],
                    "name": meta["name"],
                    "kind": meta["kind"],
                    "source": meta["source"],
                    "discovery_end_date": meta["discovery_end_date"],
                    "field_groups": meta["field_groups"],
                    "updated_at": meta["updated_at"],
                    "baseline_status": s.get("status"),
                    "baseline_discovery_end_date": s.get("discovery_end_date"),
                    "baseline_arena_ids": s.get("arena_ids"),
                    "intact": meta["discovery_end_date"] == s.get("discovery_end_date"),
                }
        return {
            "id": s["id"],
            "name": s["name"],
            "baseline_discovery_end_date": s.get("discovery_end_date"),
            "intact": False,
            "error": "not_found",
        }

    with ThreadPoolExecutor(max_workers=5) as ex:
        return list(ex.map(_one, sentinels))


def watch_proposals(
    proposal_ids: list[int],
    poll_seconds: int,
    timeout_minutes: int,
    timeline_path: Path,
) -> int:
    """Poll target Wave 4 proposals every `poll_seconds` until all enter terminal status."""
    if not proposal_ids:
        raise ValueError("--watch requires non-empty --proposal-ids (e.g. --proposal-ids 34,35,36,37,38,39,40,41)")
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
                    "slot": resolve_wave4_slot(p),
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
            print("ALL_WAVE4_TERMINAL_JSON=" + json.dumps(record, ensure_ascii=False), flush=True)
            return 0
        if time.monotonic() - start_ts >= max_wait_secs:
            print("TIMEOUT_REACHED_JSON=" + json.dumps(record, ensure_ascii=False), flush=True)
            return 2
        time.sleep(poll_seconds)


# ---------------------------------------------------------------------------
# Wave 4 Dynamic Route Attribution (Title-Slot Orthogonal Signature + Timeline)
# ---------------------------------------------------------------------------


def score_item_for_wave4_slot(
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
    has_margin = bool(fs & MARGIN_FIELDS)
    has_elg = bool(fs & ELG_FIELDS)
    has_raw_close = "raw_close" in fs or "raw_close" in expr
    sc = 0.0

    if slot == "W4-01":
        # Pure fundamental 2022 defensive cashflow/quality (fundamental, cap_valuation, ohlcv)
        if has_id:
            sc -= 200.0
        if has_fm:
            sc -= 90.0
        if has_ev or has_raw_close:
            sc -= 50.0
        if has_fin:
            sc += 90.0
        if has_val:
            sc += 20.0
        if any(w in txt for w in ("defensive", "cashflow", "bear", "balance-sheet", "dividend", "ocf", "roe")):
            sc += 10.0
    elif slot == "W4-02":
        # Fundamental + F9 low-price x distress soft penalty (fundamental, event, cap_valuation, ohlcv)
        if has_id:
            sc -= 200.0
        if has_fm:
            sc -= 90.0
        if has_raw_close:
            sc += 120.0
        if has_fin and has_ev:
            sc += 105.0
        elif has_fin:
            sc += 45.0
        elif has_ev:
            sc += 25.0
        if any(w in txt for w in ("distress", "delisting", "low-price", "lowprice", "soft penalty", "f9", "pead")):
            sc += 15.0
    elif slot == "W4-03":
        # Zero-fundamental 3rd-leg dividend/PB/PS valuation floor x ELG absorption
        if has_fin or has_id:
            sc -= 200.0
        if has_ev:
            sc -= 90.0
        if has_margin and not has_elg:
            sc -= 60.0
        if has_val and has_elg:
            sc += 110.0
        elif has_val and has_fm:
            sc += 90.0
        elif has_val:
            sc += 45.0
        if any(w in txt for w in ("dividend", "valuation", "pb", "ps", "yield", "rerating", "floor")):
            sc += 10.0
    elif slot == "W4-04":
        # Pure ELG large-order institutional flow (orthogonal to W4-03: NO valuation multiples)
        if has_fin or has_id:
            sc -= 200.0
        if has_ev:
            sc -= 90.0
        if has_val:
            sc -= 55.0
        if has_margin and not has_elg:
            sc -= 65.0
        if has_elg:
            sc += 95.0
        elif has_fm:
            sc += 25.0
        if any(w in txt for w in ("extra-large", "large order", "institutional", "absorption", "elg", "order-flow")):
            sc += 12.0
    elif slot == "W4-05":
        # Native contrarian margin / short-selling crowding relief
        if has_fin or has_id:
            sc -= 200.0
        if has_ev:
            sc -= 90.0
        if has_val:
            sc -= 40.0
        if has_margin:
            sc += 115.0
        elif has_elg:
            sc -= 45.0
        elif has_fm:
            sc += 15.0
        if any(w in txt for w in ("margin", "short", "deleverag", "repay", "crowding", "financing", "contrarian")):
            sc += 14.0
    elif slot == "W4-06":
        # Zero-fundamental governance & PEAD event catalyst
        if has_fin or has_id:
            sc -= 200.0
        if has_fm:
            sc -= 90.0
        if has_ev:
            sc += 125.0
        else:
            sc -= 40.0
        if any(
            w in txt
            for w in ("buyback", "repurchase", "holder", "pledge", "governance", "forecast", "express", "catalyst")
        ):
            sc += 12.0
    elif slot == "W4-07":
        # Fast intraday F#63398 VoV cancellation (intraday, ohlcv, cap_valuation; no benchmark)
        if has_fin:
            sc -= 200.0
        if has_fm or has_ev:
            sc -= 100.0
        if has_id and not has_bm:
            sc += 115.0
        elif has_id:
            sc += 45.0
        else:
            sc -= 50.0
        if has_bm:
            sc -= 45.0
        if any(w in txt for w in ("vov", "skew", "down_vol", "first30m", "last30m", "vwap", "path_efficiency")):
            sc += 10.0
    elif slot == "W4-08":
        # Fast intraday x benchmark asymmetric liquidity participation
        if has_fin:
            sc -= 200.0
        if has_fm or has_ev:
            sc -= 100.0
        if has_id and has_bm:
            sc += 130.0
        elif has_bm:
            sc += 65.0
        elif has_id:
            sc += 35.0
        else:
            sc -= 50.0
        if any(w in txt for w in ("benchmark", "bench_amount", "bench_close", "asymmetric", "participation", "amihud")):
            sc += 12.0
    return sc


_MUTUALLY_EXCLUSIVE_WAVE4_GROUP_PAIRS: tuple[tuple[str, str], ...] = (
    ("fundamental", "intraday"),
    ("fundamental", "flow_margin"),
    ("intraday", "flow_margin"),
    ("intraday", "event"),
    ("flow_margin", "event"),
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
    for grp_a, grp_b in _MUTUALLY_EXCLUSIVE_WAVE4_GROUP_PAIRS:
        has_only_a = any(grp_a in gs and grp_b not in gs for gs in item_group_sets)
        has_only_b = any(grp_b in gs and grp_a not in gs for gs in item_group_sets)
        if has_only_a and has_only_b:
            return True
    batch_union = set().union(*item_group_sets)
    if active_pids and batch_union:
        any_slot_compatible = any(
            not (WAVE4_SLOT_SPECS[slot_by_pid[pid]]["forbidden_groups"] & batch_union)
            for pid in active_pids
            if slot_by_pid.get(pid) in WAVE4_SLOT_SPECS
        )
        if not any_slot_compatible and len({frozenset(gs) for gs in item_group_sets}) > 1:
            return True
    return False


def attribute_wave4_items(
    items: list[dict[str, Any]],
    proposals: dict[int, dict[str, Any]],
    proposal_ids: list[int],
    slot_by_pid: dict[int, str],
    timeline: list[dict[str, Any]],
) -> tuple[dict[int, list[dict[str, Any]]], dict[str, Any]]:
    """Attribute Wave 4 items to target proposals with direct-ID lock or timeline+signature closure."""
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
                            key=lambda pid: score_item_for_wave4_slot(it, pid, slot_by_pid[pid], pwin)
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
                        and sum(score_item_for_wave4_slot(it, pid, slot_by_pid[pid], pwin) for it in batch) >= 0.0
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
                    base = sum(score_item_for_wave4_slot(it, pid, slot_by_pid[pid], pwin) for it in _b)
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

    acc_closure: dict[str, Any] = {}
    all_acc_exact = True
    for pid in proposal_ids:
        gt_acc = proposals[pid]["job_progress"]["accepted_count"]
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
            "+ finished_at_lock + wave4_slot_field_signature + 60s_watch_timeline_deltas"
        ),
        "direct_locked_items": direct_locked_count,
        "heuristic_attributed_items": len(untagged),
        "all_routes_accepted_count_exact": all_acc_exact,
        "per_proposal_closure": acc_closure,
    }
    return assigned, meta


# ---------------------------------------------------------------------------
# Wave 4 Specialized Hypothesis & 3D Paradigm Scorers
# ---------------------------------------------------------------------------


def stats_block(vals: list[float]) -> dict[str, float | None]:
    if not vals:
        return {"min": None, "median": None, "mean": None, "max": None}
    return {
        "min": round(min(vals), 5),
        "median": round(median(vals), 5),
        "mean": round(mean(vals), 5),
        "max": round(max(vals), 5),
    }


def _safe_rate(num: int, den: int) -> float | None:
    return round(num / den, 4) if den > 0 else None


def is_in_golden_turnover_window(two_sided_turnover: float | None) -> bool:
    if two_sided_turnover is None:
        return False
    return GOLDEN_TURNOVER_LOW <= two_sided_turnover <= GOLDEN_TURNOVER_HIGH


def is_3d_paradigm_pass(corr_vol: float | None, corr_size: float | None, corr_liq: float | None) -> bool:
    if corr_vol is None or corr_size is None or corr_liq is None:
        return False
    return (
        PARADIGM_CORR_VOL_LOW <= corr_vol <= PARADIGM_CORR_VOL_HIGH
        and corr_size >= PARADIGM_CORR_SIZE_MIN
        and corr_liq >= PARADIGM_CORR_LIQ_MIN
    )


def score_3d_paradigm(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Score the 3D live-trading paradigm: corr_vol in [-0.15, +0.10] & corr_size >= +0.25 & corr_liq >= +0.05."""
    n = len(rows)
    vol_ok = sum(
        1 for r in rows if PARADIGM_CORR_VOL_LOW <= r["corr_vol"] <= PARADIGM_CORR_VOL_HIGH
    )
    size_ok = sum(1 for r in rows if r["corr_size"] >= PARADIGM_CORR_SIZE_MIN)
    liq_ok = sum(1 for r in rows if r["corr_liq"] >= PARADIGM_CORR_LIQ_MIN)
    joint_rows = [
        r for r in rows if is_3d_paradigm_pass(r["corr_vol"], r["corr_size"], r["corr_liq"])
    ]
    return {
        "total": n,
        "corr_vol_in_neg0_15_to_pos0_10_count": vol_ok,
        "corr_vol_in_neg0_15_to_pos0_10_rate": _safe_rate(vol_ok, n),
        "corr_size_ge_0_25_count": size_ok,
        "corr_size_ge_0_25_rate": _safe_rate(size_ok, n),
        "corr_liq_ge_0_05_count": liq_ok,
        "corr_liq_ge_0_05_rate": _safe_rate(liq_ok, n),
        "paradigm_3d_pass_count": len(joint_rows),
        "paradigm_3d_pass_rate": _safe_rate(len(joint_rows), n),
        "paradigm_3d_pass_factor_ids": [r["id"] for r in joint_rows],
    }


def score_turnover_and_ic_ir_hypotheses(
    eval_rows: list[dict[str, Any]],
    generated_candidates: int,
) -> dict[str, Any]:
    """Score Wave 4 F-1 / W4-C hypotheses: golden 2sTO [0.05, 0.12], P(ic1|IR), and Accepted yield."""
    n_eval = len(eval_rows)
    acc_rows = [r for r in eval_rows if r["status"] == "accepted"]
    n_acc = len(acc_rows)

    golden_eval = [r for r in eval_rows if is_in_golden_turnover_window(r["two_sided_turnover"])]
    below_eval = [r for r in eval_rows if r["two_sided_turnover"] < GOLDEN_TURNOVER_LOW]
    above_eval = [r for r in eval_rows if r["two_sided_turnover"] > GOLDEN_TURNOVER_HIGH]
    golden_acc = [r for r in acc_rows if is_in_golden_turnover_window(r["two_sided_turnover"])]

    def _p_ic1_given_ir(subset: list[dict[str, Any]]) -> dict[str, Any]:
        ir_ok = [r for r in subset if r["ir"] >= GATE_IR]
        ic_ok = [r for r in subset if r["rank_ic_1d"] >= GATE_RANK_IC_1D]
        both = [r for r in ir_ok if r["rank_ic_1d"] >= GATE_RANK_IC_1D]
        acc_in = sum(1 for r in subset if r["status"] == "accepted")
        return {
            "n": len(subset),
            "accepted_count": acc_in,
            "accepted_rate_of_evaluated": _safe_rate(acc_in, len(subset)),
            "ic1_ge_0_015_count": len(ic_ok),
            "ir_ge_0_80_count": len(ir_ok),
            "both_ic1_and_ir_count": len(both),
            "p_ic1_given_ir": _safe_rate(len(both), len(ir_ok)),
        }

    overall_cond = _p_ic1_given_ir(eval_rows)
    golden_cond = _p_ic1_given_ir(golden_eval)
    below_cond = _p_ic1_given_ir(below_eval)
    above_cond = _p_ic1_given_ir(above_eval)

    return {
        "generated_candidates": generated_candidates,
        "evaluated_count": n_eval,
        "accepted_count": n_acc,
        "single_wave_yield_rate": _safe_rate(n_acc, generated_candidates),
        "accepted_rate_of_evaluated": _safe_rate(n_acc, n_eval),
        "golden_turnover_window": [GOLDEN_TURNOVER_LOW, GOLDEN_TURNOVER_HIGH],
        "golden_turnover_hit_count": len(golden_eval),
        "golden_turnover_hit_rate": _safe_rate(len(golden_eval), n_eval),
        "accepted_golden_turnover_hit_count": len(golden_acc),
        "accepted_golden_turnover_hit_rate": _safe_rate(len(golden_acc), n_acc),
        "below_0_05_count": len(below_eval),
        "above_0_12_count": len(above_eval),
        "overall_ic1_ir": overall_cond,
        "in_golden_window_ic1_ir": golden_cond,
        "below_golden_window_ic1_ir": below_cond,
        "above_golden_window_ic1_ir": above_cond,
    }


def score_vol_control_and_primitives(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Audit vol-control operator compliance and T1/T2 native primitive adoption across expressions."""
    n = len(items)
    primary_counts: Counter[str] = Counter()
    prim_counts: Counter[str] = Counter()

    regbeta_partial_dim_exact = 0
    regbeta_wrong_dim = 0
    regbeta_double_chained = 0
    regbeta_full_single = 0
    industry_ols_strip = 0
    vov_cancel = 0
    pure_native = 0
    any_t1_t2 = 0
    strict_additive_tail = 0

    wrong_dim_records: list[dict[str, Any]] = []
    double_chained_records: list[dict[str, Any]] = []
    industry_ols_records: list[dict[str, Any]] = []

    for it in items:
        vc = it["vol_compliance"]
        prims = it["t1_t2_primitives"]
        primary_counts[vc["primary_mechanism"]] += 1
        for p in prims:
            prim_counts[p] += 1
        if prims:
            any_t1_t2 += 1
        if it["strict_additive_tail"]:
            strict_additive_tail += 1
        if vc["has_regbeta_partial_dim_exact"]:
            regbeta_partial_dim_exact += 1
        if vc["has_regbeta_wrong_dim"]:
            regbeta_wrong_dim += 1
            wrong_dim_records.append(
                {
                    "id": it["id"],
                    "name": it["name"],
                    "status": it["status"],
                    "snippets": vc["wrong_dim_snippets"],
                }
            )
        if vc["has_regbeta_double_chained"]:
            regbeta_double_chained += 1
            double_chained_records.append(
                {
                    "id": it["id"],
                    "name": it["name"],
                    "status": it["status"],
                    "regbeta_call_count": vc["regbeta_call_count"],
                }
            )
        if vc["has_regbeta_full_single"]:
            regbeta_full_single += 1
        if vc["has_industry_ols_strip"]:
            industry_ols_strip += 1
            industry_ols_records.append({"id": it["id"], "name": it["name"], "status": it["status"]})
        if vc["has_vov_cancel"]:
            vov_cancel += 1
        if vc["primary_mechanism"] == "pure_native":
            pure_native += 1

    return {
        "total_expressions": n,
        "primary_mechanism_counts": dict(primary_counts.most_common()),
        "regbeta_partial_dim_exact_count": regbeta_partial_dim_exact,
        "regbeta_partial_dim_exact_rate": _safe_rate(regbeta_partial_dim_exact, n),
        "regbeta_wrong_dim_count": regbeta_wrong_dim,
        "regbeta_wrong_dim_rate": _safe_rate(regbeta_wrong_dim, n),
        "regbeta_double_chained_count": regbeta_double_chained,
        "regbeta_double_chained_rate": _safe_rate(regbeta_double_chained, n),
        "regbeta_full_single_count": regbeta_full_single,
        "industry_ols_strip_count": industry_ols_strip,
        "industry_ols_strip_rate": _safe_rate(industry_ols_strip, n),
        "f63398_vov_cancel_count": vov_cancel,
        "f63398_vov_cancel_rate": _safe_rate(vov_cancel, n),
        "pure_native_count": pure_native,
        "pure_native_rate": _safe_rate(pure_native, n),
        "strict_additive_tail_count": strict_additive_tail,
        "strict_additive_tail_rate": _safe_rate(strict_additive_tail, n),
        "any_t1_t2_native_primitive_count": any_t1_t2,
        "any_t1_t2_native_primitive_rate": _safe_rate(any_t1_t2, n),
        "t1_t2_primitive_counts": dict(prim_counts.most_common()),
        "t1_t2_primitive_rates": {k: _safe_rate(v, n) for k, v in prim_counts.most_common()},
        "zero_vol_control_violations": (
            regbeta_wrong_dim == 0 and regbeta_double_chained == 0 and industry_ols_strip == 0
        ),
        "wrong_dim_records": wrong_dim_records,
        "double_chained_records": double_chained_records,
        "industry_ols_records": industry_ols_records,
    }


def summarize_accepted_pool(rows: list[dict[str, Any]]) -> dict[str, Any]:
    cvol = [r["corr_vol"] for r in rows]
    csz = [r["corr_size"] for r in rows]
    cliq = [r["corr_liq"] for r in rows]
    paradigm = score_3d_paradigm(rows)
    return {
        "count": len(rows),
        "auto_negated": sum(1 for r in rows if r["auto_negated"]),
        "native_positive": sum(1 for r in rows if not r["auto_negated"]),
        "native_positive_rate": _safe_rate(sum(1 for r in rows if not r["auto_negated"]), len(rows)),
        "strict_additive_tail": sum(1 for r in rows if r["strict_additive_tail"]),
        "cap_bolton_broad": sum(1 for r in rows if r["cap_bolton"]),
        "vol_bolton": sum(1 for r in rows if r["vol_bolton"]),
        "golden_turnover_hit_count": sum(1 for r in rows if is_in_golden_turnover_window(r["two_sided_turnover"])),
        "golden_turnover_hit_rate": _safe_rate(
            sum(1 for r in rows if is_in_golden_turnover_window(r["two_sided_turnover"])), len(rows)
        ),
        "paradigm_3d": paradigm,
        "corr_vol": stats_block(cvol),
        "corr_size": stats_block(csz),
        "corr_liq": stats_block(cliq),
        "two_sided_turnover": stats_block([r["two_sided_turnover"] for r in rows]),
        "rank_ic_1d": stats_block([r["rank_ic_1d"] for r in rows]),
        "rank_ic_5d": stats_block([r["rank_ic_5d"] for r in rows]),
        "rank_ic_20d": stats_block([r["rank_ic_20d"] for r in rows]),
        "top5_ann_excess_5d": stats_block([r["top5_ann_excess_5d"] for r in rows]),
        "margin_bps": stats_block([r["margin_bps"] for r in rows]),
        "ir": stats_block([r["ir"] for r in rows]),
        "fitness": stats_block([r["fitness"] for r in rows]),
    }


def make_factor_row(
    it: dict[str, Any],
    wave_label: str,
    proposal_id: int | None,
    job_id: int | None,
    slot: str | None = None,
) -> dict[str, Any]:
    ev = it["eval"]
    expr = it["expr"]
    vc = it.get("vol_compliance") or analyze_vol_control_compliance(expr)
    prims = it.get("t1_t2_primitives")
    if prims is None:
        prims = detect_t1_t2_native_primitives(expr)
    cvol = round(float(ev["corr_vol"]), 4)
    csz = round(float(ev["corr_size"]), 4)
    cliq = round(float(ev["corr_liq"]), 4)
    tso = round(float(ev["two_sided_turnover"]), 4)
    return {
        "wave": wave_label,
        "slot": slot,
        "proposal_id": proposal_id,
        "job_id": job_id,
        "id": it["id"],
        "name": it["name"],
        "status": it["status"],
        "groups": it["groups"],
        "fields": it["fields"],
        "auto_negated": is_auto_negated(expr),
        "strict_additive_tail": has_strict_additive_cap_vol_tail(expr),
        "cap_bolton": has_linear_cap_bolton(expr),
        "vol_bolton": has_linear_vol_bolton(expr),
        "vol_primary_mechanism": vc["primary_mechanism"],
        "t1_t2_primitives": prims,
        "in_golden_turnover_window": is_in_golden_turnover_window(tso),
        "paradigm_3d_pass": is_3d_paradigm_pass(cvol, csz, cliq),
        "corr_vol": cvol,
        "corr_size": csz,
        "corr_liq": cliq,
        "two_sided_turnover": tso,
        "rank_autocorr_1d": round(float(ev.get("rank_autocorr_1d") or 0.0), 5),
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


# ---------------------------------------------------------------------------
# Core Audit Engine (shared identically by Live CLI & Offline Dry-Run Fixture)
# ---------------------------------------------------------------------------


def _fetch_live_bundle(
    proposal_ids: list[int],
    baseline_max_expr_id: int,
    prerun: dict[str, Any],
) -> dict[str, Any]:
    if not proposal_ids:
        raise ValueError(
            "Live audit requires --proposal-ids (comma-separated Wave 4 proposal IDs after Linxi submits)"
        )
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
        "arena4_factors_raw": arena4_factors_raw,
        "arena4_rejections": arena4_rejections,
        "new_expr_meta_raw": new_expr_meta_raw,
        "latest_5_expr": latest_5_expr,
        "sentinels_post": sentinels_post,
    }


def run_audit_from_bundle(
    *,
    bundle: dict[str, Any],
    proposal_ids: list[int],
    prerun: dict[str, Any],
    stage2: dict[str, Any],
    wave1_snap: dict[str, Any],
    wave2_snap: dict[str, Any],
    wave3_snap: dict[str, Any],
    timeline: list[dict[str, Any]],
    prerun_path: Path,
    stage2_path: Path,
    wave1_path: Path,
    wave2_path: Path,
    wave3_path: Path,
    postrun_write_path: Path | None = None,
    wave4_max_factor_id: int | None = None,
    wave4_max_candidate_id: int | None = None,
) -> dict[str, Any]:
    """Execute full Wave 4 audit, hypothesis scoring, and 6-stage PR #256 check on a fetched/mocked bundle."""
    res = bundle["res"]
    proposals_raw = bundle["proposals"]
    proposals: dict[int, dict[str, Any]] = {int(k): v for k, v in proposals_raw.items()}
    if not proposal_ids:
        proposal_ids = sorted(proposals.keys())

    arena4_factors_raw: list[dict[str, Any]] = bundle["arena4_factors_raw"]
    arena4_rejections: list[dict[str, Any]] = bundle["arena4_rejections"]
    new_expr_meta_raw: list[dict[str, Any]] = bundle["new_expr_meta_raw"]
    latest_5_expr: list[dict[str, Any]] = bundle["latest_5_expr"]
    sentinels_post: list[dict[str, Any]] = bundle["sentinels_post"]

    # Historical watermark baselines (5 prior stages locked)
    baseline_wm_expr = int(prerun["watermark_counts"]["cn_a_le_2024_12_31_exclude_manual_expr"]["total"])
    baseline_nm_expr = int(prerun["watermark_counts"]["cn_a_exclude_manual_expr"]["total"])
    baseline_max_expr_id = int(prerun["id_high_water"]["max_factor_id_expr"])
    stage2_wm_expr = int(stage2["watermark_counts"]["cn_a_le_2024_12_31_exclude_manual_expr"]["total"])
    wave1_wm_expr = int(wave1_snap["watermark_counts"]["cn_a_le_2024_12_31_exclude_manual_expr"])
    wave2_wm_expr = int(wave2_snap["watermark_reconciliation"]["wave2_isolated_compliant_expr"])
    wave3_wm_expr = int(wave3_snap["watermark_reconciliation"]["wave3_isolated_compliant_expr"])
    wave3_max_factor_id = int(wave3_snap["id_high_water"]["wave3_max_factor_id_expr"])
    wave3_max_cand_id = WAVE3_MAX_CANDIDATE_ID

    prior_watermarks_locked = (
        (baseline_wm_expr, stage2_wm_expr, wave1_wm_expr, wave2_wm_expr, wave3_wm_expr)
        == EXPECTED_PRE_WAVE4_WATERMARKS
        and baseline_max_expr_id == BASELINE_MAX_FACTOR_ID
        and wave3_max_factor_id == WAVE3_MAX_FACTOR_ID
    )

    # Atomic cutoff ID synchronized to `res["nm_expr"]["total"]`
    expected_new_at_res = int(res["nm_expr"]["total"]) - baseline_nm_expr
    new_expr_sorted = sorted(new_expr_meta_raw, key=lambda m: m["id"])
    if len(new_expr_sorted) >= expected_new_at_res > 0:
        snapshot_cutoff_expr_id = new_expr_sorted[expected_new_at_res - 1]["id"]
    else:
        snapshot_cutoff_expr_id = new_expr_sorted[-1]["id"] if new_expr_sorted else wave3_max_factor_id

    effective_wave4_max_fid = (
        wave4_max_factor_id if wave4_max_factor_id is not None else snapshot_cutoff_expr_id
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

    # --- PR #256 P1 + P2 5th (6-Stage) Watermark Audit ---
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
    delta_wm_vs_wave3 = post_wm_expr - wave3_wm_expr

    arena4_meta_all = [extract_meta(it) for it in arena4_factors]
    arena4_meta_cutoff = [
        m for m in arena4_meta_all if isinstance(m["id"], int) and m["id"] <= snapshot_cutoff_expr_id
    ]
    arena4_new_cutoff = [m for m in arena4_meta_cutoff if m["id"] > baseline_max_expr_id]
    arena4_pilot = [m for m in arena4_new_cutoff if m["id"] <= PILOT_MAX_FACTOR_ID]
    arena4_wave1_meta = [m for m in arena4_new_cutoff if PILOT_MAX_FACTOR_ID < m["id"] <= WAVE1_MAX_FACTOR_ID]
    arena4_wave2_meta = [m for m in arena4_new_cutoff if WAVE1_MAX_FACTOR_ID < m["id"] <= WAVE2_MAX_FACTOR_ID]
    arena4_wave3_meta = [m for m in arena4_new_cutoff if WAVE2_MAX_FACTOR_ID < m["id"] <= wave3_max_factor_id]
    arena4_wave4_meta = [m for m in arena4_new_cutoff if wave3_max_factor_id < m["id"] <= effective_wave4_max_fid]
    arena4_inflight_wave5_meta = [m for m in arena4_new_cutoff if m["id"] > effective_wave4_max_fid]

    arena4_rehit = [m for m in arena4_meta_all if isinstance(m["id"], int) and m["id"] <= baseline_max_expr_id]
    arena4_rehit_acc = [m for m in arena4_rehit if m["status"] == "accepted"]
    arena4_rehit_rej = [m for m in arena4_rehit if m["status"] == "rejected"]

    all_new_compliant_llm = all(
        m["discovery_end_date"] == "2024-12-31" and m["source"] == "llm" for m in arena4_new_cutoff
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
    wave4_isolated_compliant_expr = wave3_wm_expr + len(arena4_wave4_meta)
    manual_constant_116 = manual_expr_count == EXPECTED_MANUAL_COUNT and manual_all_count == EXPECTED_MANUAL_COUNT

    watermark_closure_exact = (
        prior_watermarks_locked
        and post_wm_all == post_wm_expr
        and manual_constant_116
        and delta_wm_vs_prerun == expected_delta_wm_expr
        and delta_nm_vs_prerun == len(arena4_new_cutoff)
        and delta_wm_vs_wave3
        == len(arena4_wave4_meta) + len(arena4_inflight_wave5_meta) + len(rehit_accepted_tightened)
        and (
            len(arena4_pilot),
            len(arena4_wave1_meta),
            len(arena4_wave2_meta),
            len(arena4_wave3_meta),
        )
        == EXPECTED_PRE_WAVE4_COUNTS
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
        r for r in arena4_rejections if WAVE2_MAX_CANDIDATE_ID < (r.get("candidate_id") or 0) <= wave3_max_cand_id
    ]
    if wave4_max_candidate_id is not None:
        wave4_rejs = [
            r for r in arena4_rejections if wave3_max_cand_id < (r.get("candidate_id") or 0) <= wave4_max_candidate_id
        ]
        inflight_wave5_rejs = [r for r in arena4_rejections if (r.get("candidate_id") or 0) > wave4_max_candidate_id]
    else:
        wave4_rejs = [r for r in arena4_rejections if (r.get("candidate_id") or 0) > wave3_max_cand_id]
        inflight_wave5_rejs = []

    all_rej_reasons = Counter(r.get("reason") for r in arena4_rejections)
    wave4_rej_reasons = Counter(r.get("reason") for r in wave4_rejs)
    wave4_failure_tags: Counter[str] = Counter()
    anomaly_errors: list[dict[str, Any]] = []
    for r in arena4_rejections:
        reason = str(r.get("reason") or "")
        sj_raw = r.get("summary_json") or ""
        if any(
            tok in (reason + sj_raw).lower()
            for tok in ("toocomplex", "stored_equivalent_expr", "parse_error", "runtime_error")
        ):
            anomaly_errors.append({"candidate_id": r.get("candidate_id"), "reason": reason, "summary_json": sj_raw})
    for r in wave4_rejs:
        sj_raw = r.get("summary_json") or ""
        if sj_raw:
            for fl in json.loads(sj_raw).get("failures", []):
                wave4_failure_tags[fl] += 1

    p1_checks: dict[str, bool] = {
        "all_new_arena4_compliant_and_llm": all_new_compliant_llm,
        "new_expr_ids_exact_match_arena4": new_expr_ids_match_arena4,
        "zero_rehit_historical": len(arena4_rehit) == 0,
        "zero_rehit_rejected_tightened": len(rehit_rejected_tightened) == 0,
        "watermark_delta_100pct_closed_6_stages": watermark_closure_exact,
        "manual_count_constant_116": manual_constant_116,
        "sentinels_10_of_10_intact": sentinels_all_intact,
        "arenas_1_2_3_unchanged": all(arena_123_unchanged.values()),
    }
    p2_checks: dict[str, bool] = {
        "zero_toocomplex_or_equivalent_expr_or_crash_errors": len(anomaly_errors) == 0,
        "all_arena_rejections_valid_business_reasons": all(
            r.get("reason") in {"quality_failed", "too_correlated"} for r in arena4_rejections
        ),
    }

    # --- Build strictly metadata-only Wave 4 audit snapshot JSON (ZERO "eval" keys!) ---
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

    slot_by_pid = {pid: resolve_wave4_slot(proposals[pid]) for pid in proposal_ids}
    proposals_meta_snap = []
    for pid in proposal_ids:
        p = proposals[pid]
        jp = p.get("job_progress") or {}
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
                "rounds_completed": jp.get("rounds_completed"),
                "generated_candidates": jp.get("generated_candidates"),
                "accepted_count": jp.get("accepted_count"),
                "started_at": jp.get("started_at"),
                "finished_at": jp.get("finished_at"),
                "duration_seconds": dur,
            }
        )

    latest_all_meta = [extract_meta(it) for it in res["latest_all"].get("items", [])]
    audit_snapshot: dict[str, Any] = {
        "captured_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "purpose": (
            f"v2-M2 Wave 4 (proposals {proposal_ids}) post-run PR #256 5th (6-stage) watermark "
            "zero-leakage audit snapshot (strictly metadata-only, ZERO eval keys anywhere)"
        ),
        "baseline_snapshot_path": str(prerun_path),
        "stage2_snapshot_path": str(stage2_path),
        "wave1_snapshot_path": str(wave1_path),
        "wave2_snapshot_path": str(wave2_path),
        "wave3_snapshot_path": str(wave3_path),
        "environment": {
            "server_build_id": caps.get("build_id"),
            "server_version": caps.get("server_version"),
            "protocol_version": caps.get("protocol_version"),
            "auth_role": whoami.get("role"),
            "auth_username": whoami.get("username"),
        },
        "wave4_proposals_summary": proposals_meta_snap,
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
            "wave3_max_factor_id_expr": wave3_max_factor_id,
            "wave4_max_factor_id_expr": effective_wave4_max_fid,
            "snapshot_cutoff_factor_id_expr": snapshot_cutoff_expr_id,
            "post_wave4_max_factor_id_all": latest_all_meta[0]["id"] if latest_all_meta else None,
            "post_wave4_max_factor_id_expr": latest_5_expr[0]["id"] if latest_5_expr else None,
            "latest_5_factors_expr": latest_5_expr,
            "new_expr_gt_66236_at_cutoff_total": len(new_expr_meta),
            "new_expr_pilot_count": len(arena4_pilot),
            "new_expr_wave1_count": len(arena4_wave1_meta),
            "new_expr_wave2_count": len(arena4_wave2_meta),
            "new_expr_wave3_count": len(arena4_wave3_meta),
            "new_expr_wave4_count": len(arena4_wave4_meta),
            "new_expr_inflight_wave5_plus_count": len(arena4_inflight_wave5_meta),
            "new_expr_wave4_id_range": [
                min(m["id"] for m in arena4_wave4_meta),
                max(m["id"] for m in arena4_wave4_meta),
            ]
            if arena4_wave4_meta
            else [],
            "new_expr_inflight_wave5_id_range": [
                min(m["id"] for m in arena4_inflight_wave5_meta),
                max(m["id"] for m in arena4_inflight_wave5_meta),
            ]
            if arena4_inflight_wave5_meta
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
                - len(inflight_wave5_rejs)
            ),
            "wave1_count": len(wave1_rejs),
            "wave2_count": len(wave2_rejs),
            "wave3_count": len(wave3_rejs),
            "wave4_count": len(wave4_rejs),
            "inflight_wave5_plus_count": len(inflight_wave5_rejs),
            "all_reasons": dict(all_rej_reasons),
            "wave4_reasons": dict(wave4_rej_reasons),
            "wave4_failure_tags": dict(wave4_failure_tags.most_common()),
            "anomaly_errors": anomaly_errors,
        },
        "watermark_reconciliation": {
            "baseline_prerun_compliant_expr": baseline_wm_expr,
            "stage2_postpilot_compliant_expr": stage2_wm_expr,
            "wave1_postrun_compliant_expr": wave1_wm_expr,
            "wave2_isolated_compliant_expr": wave2_wm_expr,
            "wave3_isolated_compliant_expr": wave3_wm_expr,
            "wave4_isolated_compliant_expr": wave4_isolated_compliant_expr,
            "post_snapshot_compliant_expr": post_wm_expr,
            "six_stage_progression": [
                baseline_wm_expr,
                stage2_wm_expr,
                wave1_wm_expr,
                wave2_wm_expr,
                wave3_wm_expr,
                wave4_isolated_compliant_expr,
            ],
            "delta_compliant_vs_prerun": delta_wm_vs_prerun,
            "delta_compliant_vs_wave3": delta_wm_vs_wave3,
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
            "new_arena4_inflight_wave5_plus_expr": len(arena4_inflight_wave5_meta),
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

    # --- Per-Route Wave 4 Attribution & Hypothesis Verification ---
    wave4_items: list[dict[str, Any]] = []
    for it in arena4_factors:
        f = it["factor"]
        fid = f["id"]
        if not isinstance(fid, int) or fid <= wave3_max_factor_id or fid > effective_wave4_max_fid:
            continue
        expr = f.get("expr_toml", "")
        fs, gs = detect_fields_and_groups(expr, field_to_group)
        if not gs and f.get("field_groups"):
            gs = sorted(set(f["field_groups"]))
        wave4_items.append(
            {
                "kind": "F",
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
                "summary_json": None,
                "explicit_proposal_id": it.get("proposal_id") or f.get("proposal_id"),
                "explicit_job_id": it.get("job_id") or f.get("job_id"),
                "vol_compliance": analyze_vol_control_compliance(expr),
                "t1_t2_primitives": detect_t1_t2_native_primitives(expr),
                "strict_additive_tail": has_strict_additive_cap_vol_tail(expr),
                "f9_check": check_f9_hard_price_truncation(expr),
            }
        )

    for r in wave4_rejs:
        expr = r.get("expr_toml", "")
        fs, gs = detect_fields_and_groups(expr, field_to_group)
        wave4_items.append(
            {
                "kind": "R",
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
                "summary_json": r.get("summary_json"),
                "explicit_proposal_id": r.get("proposal_id"),
                "explicit_job_id": r.get("job_id"),
                "vol_compliance": analyze_vol_control_compliance(expr),
                "t1_t2_primitives": detect_t1_t2_native_primitives(expr),
                "strict_additive_tail": has_strict_additive_cap_vol_tail(expr),
                "f9_check": check_f9_hard_price_truncation(expr),
            }
        )

    assigned, attr_meta = attribute_wave4_items(
        wave4_items, proposals, proposal_ids, slot_by_pid, timeline
    )

    def _star_score(row: dict[str, Any]) -> float:
        return (
            row["top5_ann_excess_5d"] * 100.0
            + row["ir"] * 4.0
            + row["corr_vol"] * 18.0
            + row["corr_size"] * 12.0
            + (2.5 if not row["auto_negated"] else 0.0)
            + (2.0 if row["paradigm_3d_pass"] else 0.0)
        )

    routes_report: list[dict[str, Any]] = []
    all_wave4_acc_rows: list[dict[str, Any]] = []
    all_wave4_eval_rows: list[dict[str, Any]] = []
    all_wave4_rejf_paradigm_3d: list[dict[str, Any]] = []
    all_wave4_items_flat: list[dict[str, Any]] = []

    w4_02_audit: dict[str, Any] = {
        "w4_02_found": False,
        "w4_02_proposal_id": None,
        "total_scanned": 0,
        "smooth_soft_penalty_count": 0,
        "hard_truncation_violation_count": 0,
        "hard_truncation_violations": [],
        "f9_zero_hard_truncation_pass": True,
    }

    for pid in proposal_ids:
        p = proposals[pid]
        jp = p["job_progress"]
        slot = slot_by_pid[pid]
        spec = WAVE4_SLOT_SPECS[slot]
        its = assigned[pid]
        all_wave4_items_flat.extend(its)

        acc = [it for it in its if it["status"] == "accepted"]
        rejf = [it for it in its if it["status"] == "rejected"]
        reja = [it for it in its if it["status"] == "arena_rej"]
        gen = int(jp["generated_candidates"])
        dur = round(parse_ts(jp["finished_at"]) - parse_ts(jp["started_at"]), 2)
        pref_groups = set(p.get("preferred_field_groups") or spec["preferred_groups"])
        explicit_forbid = spec["forbidden_groups"]

        pref_hit_all = sum(1 for it in its if set(it["groups"]) & pref_groups)
        pref_hit_acc = sum(1 for it in acc if set(it["groups"]) & pref_groups)
        group_counts_all = Counter(g for it in its for g in it["groups"])
        explicit_violations = {g: sum(1 for it in its if g in it["groups"]) for g in sorted(explicit_forbid)}

        neg_id_vol_violations = (
            [
                {"id": it["id"], "name": it["name"], "status": it["status"]}
                for it in its
                if has_neg_id_vol_proxy(it["expr"])
            ]
            if spec["ban_neg_id_vol"]
            else []
        )

        acc_rows = [make_factor_row(it, "wave4", pid, p.get("job_id"), slot=slot) for it in acc if it.get("eval")]
        rejf_rows = [
            make_factor_row(it, "wave4_rejf", pid, p.get("job_id"), slot=slot) for it in rejf if it.get("eval")
        ]
        eval_rows = acc_rows + rejf_rows
        acc_rows.sort(key=_star_score, reverse=True)
        all_wave4_acc_rows.extend(acc_rows)
        all_wave4_eval_rows.extend(eval_rows)

        rejf_3d = [r for r in rejf_rows if r["paradigm_3d_pass"]]
        all_wave4_rejf_paradigm_3d.extend(rejf_3d)

        route_f9_summary: dict[str, Any] | None = None
        if spec["check_f9_hard_truncation"]:
            f9_viol_records = [
                {
                    "id": it["id"],
                    "name": it["name"],
                    "status": it["status"],
                    "violations": it["f9_check"]["violations"],
                }
                for it in its
                if it["f9_check"]["has_hard_truncation_violation"]
            ]
            f9_smooth_cnt = sum(1 for it in its if it["f9_check"]["uses_smooth_soft_penalty"])
            route_f9_summary = {
                "total_scanned": len(its),
                "smooth_soft_penalty_count": f9_smooth_cnt,
                "hard_truncation_violation_count": len(f9_viol_records),
                "hard_truncation_violations": f9_viol_records,
                "f9_zero_hard_truncation_pass": len(f9_viol_records) == 0,
            }
            w4_02_audit = {
                "w4_02_found": True,
                "w4_02_proposal_id": pid,
                **route_f9_summary,
            }

        route_hyp = score_turnover_and_ic_ir_hypotheses(eval_rows, gen)
        route_3d_eval = score_3d_paradigm(eval_rows)
        route_3d_acc = score_3d_paradigm(acc_rows)
        route_vol = score_vol_control_and_primitives(its)

        routes_report.append(
            {
                "slot": slot,
                "leg": spec["leg"],
                "proposal_id": pid,
                "job_id": p.get("job_id"),
                "title": p.get("title"),
                "preferred_field_groups": p.get("preferred_field_groups"),
                "max_two_sided_turnover": p.get("max_two_sided_turnover"),
                "stop_reason": jp.get("stop_reason"),
                "duration_seconds": dur,
                "rounds_completed": jp.get("rounds_completed"),
                "generated_candidates": gen,
                "observed_attributed_items": len(its),
                "pre_eval_filtered_est": gen - len(its),
                "accepted_count": len(acc),
                "rejected_factor_count": len(rejf),
                "arena_rejection_count": len(reja),
                "yield_rate": _safe_rate(len(acc), gen),
                "turnover_and_ic_ir_hypotheses": route_hyp,
                "paradigm_3d_evaluated": route_3d_eval,
                "paradigm_3d_accepted": route_3d_acc,
                "rejf_paradigm_3d_count": len(rejf_3d),
                "vol_control_and_primitives": route_vol,
                "f9_tombstone_soft_penalty_audit": route_f9_summary,
                "ban_neg_id_vol_violations": neg_id_vol_violations,
                "accepted_quality": summarize_accepted_pool(acc_rows),
                "field_purity": {
                    "prefer_groups_hit_all": pref_hit_all,
                    "prefer_groups_hit_rate_all": _safe_rate(pref_hit_all, len(its)),
                    "prefer_groups_hit_acc": pref_hit_acc,
                    "group_counts_all": dict(group_counts_all.most_common()),
                    "explicit_forbidden_violations": explicit_violations,
                },
                "accepted_factors": acc_rows,
            }
        )

    total_gen = sum(r["generated_candidates"] for r in routes_report)
    total_acc = sum(r["accepted_count"] for r in routes_report)
    total_rejf = sum(r["rejected_factor_count"] for r in routes_report)
    total_reja = sum(r["arena_rejection_count"] for r in routes_report)
    total_items = total_acc + total_rejf + total_reja

    wave4_hyp_summary = score_turnover_and_ic_ir_hypotheses(all_wave4_eval_rows, total_gen)
    wave4_3d_eval = score_3d_paradigm(all_wave4_eval_rows)
    wave4_3d_acc = score_3d_paradigm(all_wave4_acc_rows)
    wave4_vol_summary = score_vol_control_and_primitives(all_wave4_items_flat)
    wave4_acc_pool = summarize_accepted_pool(all_wave4_acc_rows)

    all_wave4_rejf_paradigm_3d.sort(key=lambda r: (r["ir"], r["fitness"]), reverse=True)
    all_wave4_acc_rows.sort(key=_star_score, reverse=True)

    return {
        "summary": {
            "PR256_P1_PASS": all(p1_checks.values()),
            "PR256_P2_PASS": all(p2_checks.values()),
            "attribution_accepted_exact_all_routes": attr_meta["all_routes_accepted_count_exact"],
            "vol_control_zero_violations": wave4_vol_summary["zero_vol_control_violations"],
            "f9_w4_02_zero_hard_truncation_pass": w4_02_audit["f9_zero_hard_truncation_pass"],
            "wave4_generated_total": total_gen,
            "wave4_accepted_total": total_acc,
            "wave4_rejected_factors_total": total_rejf,
            "wave4_arena_rejections_total": total_reja,
            "wave4_pre_eval_filtered_total": total_gen - total_items,
            "wave4_yield_rate": _safe_rate(total_acc, total_gen),
            "wave4_rejf_paradigm_3d_count": len(all_wave4_rejf_paradigm_3d),
            "wave4_accepted_summary": wave4_acc_pool,
        },
        "wave4_hypotheses": {
            "f1_w4c_turnover_and_ic_ir": wave4_hyp_summary,
            "paradigm_3d_evaluated": wave4_3d_eval,
            "paradigm_3d_accepted": wave4_3d_acc,
            "vol_control_and_primitives": wave4_vol_summary,
            "f9_w4_02_tombstone_audit": w4_02_audit,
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
        "all_wave4_accepted": all_wave4_acc_rows,
        "top_wave4_rejf_paradigm_3d_nearmiss": all_wave4_rejf_paradigm_3d[:15],
    }


def run_audit(
    *,
    proposal_ids: list[int],
    prerun_path: Path,
    stage2_path: Path,
    wave1_path: Path,
    wave2_path: Path,
    wave3_path: Path,
    postrun_write_path: Path | None,
    timeline_path: Path,
    dry_run_fixture: Path | None = None,
    wave4_max_factor_id: int | None = None,
    wave4_max_candidate_id: int | None = None,
) -> dict[str, Any]:
    prerun = json.loads(prerun_path.read_text(encoding="utf-8"))
    stage2 = json.loads(stage2_path.read_text(encoding="utf-8"))
    wave1_snap = json.loads(wave1_path.read_text(encoding="utf-8"))
    wave2_snap = json.loads(wave2_path.read_text(encoding="utf-8"))
    wave3_snap = json.loads(wave3_path.read_text(encoding="utf-8"))

    if dry_run_fixture is not None:
        fixture = json.loads(dry_run_fixture.read_text(encoding="utf-8"))
        bundle = fixture.get("bundle", fixture)
        timeline = fixture.get("timeline", [])
        if not proposal_ids:
            proposal_ids = sorted(int(k) for k in bundle["proposals"])
        if wave4_max_factor_id is None:
            wave4_max_factor_id = fixture.get("wave4_max_factor_id")
        if wave4_max_candidate_id is None:
            wave4_max_candidate_id = fixture.get("wave4_max_candidate_id")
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
        timeline=timeline,
        prerun_path=prerun_path,
        stage2_path=stage2_path,
        wave1_path=wave1_path,
        wave2_path=wave2_path,
        wave3_path=wave3_path,
        postrun_write_path=postrun_write_path,
        wave4_max_factor_id=wave4_max_factor_id,
        wave4_max_candidate_id=wave4_max_candidate_id,
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Monitor and audit v2-M2 Wave 4 (8 calibrated routes), hypotheses, and PR #256 6-stage watermark"
    )
    parser.add_argument(
        "--proposal-ids",
        type=str,
        default=None,
        help="Comma-separated Wave 4 proposal IDs (e.g. '34,35,36,37,38,39,40,41' or '34-41')",
    )
    parser.add_argument("--watch", action="store_true", help="Poll target Wave 4 proposals until all reach terminal status")
    parser.add_argument("--poll-seconds", type=int, default=60, help="Polling interval in seconds for --watch")
    parser.add_argument("--timeout-minutes", type=int, default=120, help="Maximum wait duration in minutes for --watch")
    parser.add_argument("--timeline", type=Path, default=DEFAULT_TIMELINE_PATH, help="Watch timeline JSONL path")
    parser.add_argument("--prerun-snapshot", type=Path, default=DEFAULT_PRERUN_SNAPSHOT)
    parser.add_argument("--stage2-snapshot", type=Path, default=DEFAULT_STAGE2_SNAPSHOT)
    parser.add_argument("--wave1-snapshot", type=Path, default=DEFAULT_WAVE1_SNAPSHOT)
    parser.add_argument("--wave2-snapshot", type=Path, default=DEFAULT_WAVE2_SNAPSHOT)
    parser.add_argument("--wave3-snapshot", type=Path, default=DEFAULT_WAVE3_SNAPSHOT)
    parser.add_argument(
        "--write-snapshot",
        type=Path,
        default=None,
        help=f"Path to write metadata-only PR #256 Wave 4 snapshot (default in live mode: {DEFAULT_AUDIT_SNAPSHOT})",
    )
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output path for full audit report")
    parser.add_argument(
        "--dry-run-fixture",
        type=Path,
        default=None,
        help="Offline JSON fixture for 100%% zero-qsuite end-to-end smoke validation",
    )
    parser.add_argument("--wave4-max-factor-id", type=int, default=None, help="Optional upper factor ID cutoff for Wave 4")
    parser.add_argument(
        "--wave4-max-candidate-id", type=int, default=None, help="Optional upper candidate ID cutoff for Wave 4 rejections"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    proposal_ids = parse_proposal_ids_arg(args.proposal_ids)

    if args.watch:
        return watch_proposals(proposal_ids, args.poll_seconds, args.timeout_minutes, args.timeline)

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
        postrun_write_path=write_snap_path,
        timeline_path=args.timeline,
        dry_run_fixture=args.dry_run_fixture,
        wave4_max_factor_id=args.wave4_max_factor_id,
        wave4_max_candidate_id=args.wave4_max_candidate_id,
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
