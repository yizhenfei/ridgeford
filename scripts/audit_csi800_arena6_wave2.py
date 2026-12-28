"""Dual-mode offline/live audit engine for CSI 800 Arena 6 Wave 2 and Hybrid GP 80x10.

Supports two execution modes:
1. `--dry-run-fixture [PATH]` (DEFAULT, 100% offline): runs deterministic verification
   against either the built-in canonical Arena 6 Wave 2 fixture or a local fixture JSON.
   ZERO `qworker`, ZERO `qsuite` CLI calls, ZERO network access.
2. `--live`: strictly read-only live audit against `qsuite` CLI (enforced by an explicit
   read-only subcommand allowlist; NEVER calls `factor corr`, `llm-mine propose`,
   `gp start`, `mining-arena create`, `factor-set`, `combine`, `study seed`, or `backtest`).

Core guarantees:
- Native PR #275 exact 8-route LLM attribution by `proposal_id` and `job_id` foreign keys
  with ZERO heuristic timestamp fallback (`0` spillover). With `--strict-pr275` (default ON),
  any missing, null, invalid, unknown, or mismatched foreign key immediately marks `FAIL`
  and lists the offending factor/candidate IDs.
- Strict dual-engine segregation: LLM (`source == "llm"` / `origin == "llm"`) and Hybrid GP
  (`source == "gp"` / `origin == "gp"`) are tabulated in two independent summary tables with
  zero cross-pool contamination.
- PR #256 9-stage global watermark closure anchored on Stage 8
  (`docs/experiments/data/csi800_arena5_w1_pr256_snapshot.json`, baseline `26,234`):
  accounts separately for Arena 6 LLM, Arena 6 GP, and concurrent non-Arena-6 compliant
  `expr` factors; verifies `rehit_historical == 0`, constant `manual == 116`,
  `Arena 1` sentinels `10/10` intact, and zero drift across `Arena 1..5`.
- Fail-closed blind-state guards: recursive ZERO `"eval"` AND ZERO `"evals"` key checks on
  the Stage-8 anchor snapshot, generated Stage-9 audit snapshot, and full output payload;
  hard guard blocking `factor show` on any factor whose `arena_ids` contains `1` or is not `[6]`.
- Automatic `H-CSI800-1` verdict computed strictly from the deduplicated LLM Wave 2 pool:
  * `FALSIFIED`: `accepted < 15` OR (`accepted_y2022_median < 0.015` when available);
  * `PASS`: `accepted >= 32` AND `yield_rate >= 0.02` AND (`c8_02_corr_vol_median >= -0.15`);
  * `FAIL`: otherwise, with full per-criterion numeric evidence.

Usage:
    # Default 100% offline dry-run (built-in canonical fixture):
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/audit_csi800_arena6_wave2.py --dry-run-fixture

    # Dry-run with custom fixture JSON and checked output:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/audit_csi800_arena6_wave2.py \\
        --dry-run-fixture /path/to/fixture.json --out scratch/arena6_audit.json

    # Live strictly read-only audit (after Wave 2 + GP finish):
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/audit_csi800_arena6_wave2.py --live --strict-pr275 \\
        --out scratch/csi800_arena6_w2_audit_result.json
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import tempfile
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Any

# ---------------------------------------------------------------------------
# Frozen Arena 6, PR #256 Stage-8 Anchor, GP Leg & H-CSI800-1 Constants
# ---------------------------------------------------------------------------

OFFICIAL_ARENA_ID = 6
OFFICIAL_ARENA_NAME = "cn_a_csi800_sector_size_5d_2018_2024"
OFFICIAL_UNIVERSE = "000906.SH"
OFFICIAL_BENCHMARK = "H00300.CSI"
IN_SAMPLE_START = "2018-01-02"
IN_SAMPLE_CUTOFF = "2024-12-31"
FEE_BPS = 15.0

BASELINE_MAX_FACTOR_ID = 66236
STAGE8_MAX_FACTOR_ID = 72065
STAGE8_ANCHOR_COMPLIANT_EXPR = 26234
EXPECTED_PRE_ARENA6_WATERMARKS: tuple[int, ...] = (
    20547,
    20554,
    21117,
    21981,
    22715,
    23829,
    24999,
    26234,
)
EXPECTED_MANUAL_COUNT = 116
ARENA1_SENTINEL_DATE = "2026-12-04"  # whitelist: Arena 1 metadata sentinel
FORBIDDEN_EVAL_KEYS: frozenset[str] = frozenset({"eval", "evals"})
VALID_SOURCES: frozenset[str] = frozenset({"llm", "gp"})

DEFAULT_STAGE8_ANCHOR_PATH = Path("docs/experiments/data/csi800_arena5_w1_pr256_snapshot.json")
DEFAULT_OUTPUT_SNAPSHOT_PATH = Path("docs/experiments/data/csi800_arena6_w2_pr256_snapshot.json")

_BUILTIN_FIXTURE_SENTINEL = "__BUILTIN__"
_FLOAT_TOL = 1e-12

# Frozen Wave 2 8-route specifications (faithfully matching 39ad001 & Ignition CLI doc)
ARENA6_W2_SLOT_SPECS: dict[str, dict[str, Any]] = {
    "W2-01": {
        "title": "csi800_w2_01_wc_release_ocf_sq",
        "parent_leg": "Parent_A_fund",
        "w1_equivalent_slot": "C8-02",
        "c8_02_equivalent": True,
        "max_turnover": 0.07,
    },
    "W2-02": {
        "title": "csi800_w2_02_dedt_pead_lowto_floor",
        "parent_leg": "Parent_A_fund",
        "w1_equivalent_slot": "C8-03",
        "c8_02_equivalent": False,
        "max_turnover": 0.07,
    },
    "W2-03": {
        "title": "csi800_w2_03_rd_fcf_cash_conversion",
        "parent_leg": "Parent_A_fund",
        "w1_equivalent_slot": "C8-01",
        "c8_02_equivalent": False,
        "max_turnover": 0.07,
    },
    "W2-04": {
        "title": "csi800_w2_04_slow_elg_val_accum",
        "parent_leg": "Parent_B_flow_event",
        "w1_equivalent_slot": "C8-04",
        "c8_02_equivalent": False,
        "max_turnover": 0.07,
    },
    "W2-05": {
        "title": "csi800_w2_05_unlock_pledge_holder_gov",
        "parent_leg": "Parent_B_flow_event",
        "w1_equivalent_slot": "C8-06",
        "c8_02_equivalent": False,
        "max_turnover": 0.08,
    },
    "W2-06": {
        "title": "csi800_w2_06_pe_dispersion_bench_invto",
        "parent_leg": "Parent_B_flow_event",
        "w1_equivalent_slot": "C8-05",
        "c8_02_equivalent": False,
        "max_turnover": 0.07,
    },
    "W2-07": {
        "title": "csi800_w2_07_id_last30m_corr_ret_vol",
        "parent_leg": "Parent_C_intraday",
        "w1_equivalent_slot": "C8-08",
        "c8_02_equivalent": False,
        "max_turnover": 0.07,
    },
    "W2-08": {
        "title": "csi800_w2_08_id_smartq_amihud_rank",
        "parent_leg": "Parent_C_intraday",
        "w1_equivalent_slot": "C8-07",
        "c8_02_equivalent": False,
        "max_turnover": 0.07,
    },
}

TITLE_TO_W2_SLOT: dict[str, str] = {
    spec["title"]: slot for slot, spec in ARENA6_W2_SLOT_SPECS.items()
}

# Frozen Hybrid GP 80x10 3-leg templates
GP_LEG_SPECS: dict[str, dict[str, Any]] = {
    "GP-Fund": {
        "run_name": "arena6_hybrid_gp_leg_fund_80x10",
        "config_path": "configs/gp/arena6_hybrid_gp_leg_fund_template.json",
        "legacy_field_groups": ["financial_report", "daily_basic", "price_volume"],
        "population_size": 80,
        "generations": 10,
    },
    "GP-FlowEvent": {
        "run_name": "arena6_hybrid_gp_leg_flow_event_80x10",
        "config_path": "configs/gp/arena6_hybrid_gp_leg_flow_event_template.json",
        "legacy_field_groups": [
            "events",
            "money_flow",
            "margin_trading",
            "daily_basic",
            "price_volume",
        ],
        "population_size": 80,
        "generations": 10,
    },
    "GP-Intraday": {
        "run_name": "arena6_hybrid_gp_leg_intraday_80x10",
        "config_path": "configs/gp/arena6_hybrid_gp_leg_intraday_template.json",
        "legacy_field_groups": ["intraday", "price_volume"],
        "population_size": 80,
        "generations": 10,
    },
}

GP_NAME_TO_LEG: dict[str, str] = {spec["run_name"]: leg for leg, spec in GP_LEG_SPECS.items()}

# H-CSI800-1 automatic verdict thresholds
H_CSI800_1_MIN_ACCEPTED = 32
H_CSI800_1_MIN_YIELD_RATE = 0.02
H_CSI800_1_MIN_C802_CORR_VOL = -0.15
H_CSI800_1_FALSIFY_BELOW_ACCEPTED = 15
H_CSI800_1_FALSIFY_BELOW_Y2022 = 0.015

# Strictly read-only live subcommand allowlist
READONLY_LIVE_ALLOWLIST: frozenset[tuple[str, ...]] = frozenset(
    {
        ("capabilities",),
        ("auth", "whoami"),
        ("study", "show"),
        ("mining-arena", "list"),
        ("mining-arena", "show"),
        ("mining-arena", "rejections"),
        ("llm-mine", "list"),
        ("llm-mine", "show"),
        ("factor", "list"),
        ("tasks", "show"),
        ("tasks", "list"),
    }
)


# ---------------------------------------------------------------------------
# Fail-Closed Blind-State, Zero-Eval & Arena 1 Guards
# ---------------------------------------------------------------------------


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _is_finite_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def _safe_rate(num: int, den: int) -> float | None:
    if den <= 0:
        return None
    return round(num / den, 6)


def _safe_median(values: list[float]) -> float | None:
    if not values:
        return None
    return round(float(median(values)), 6)


def find_forbidden_eval_keys_recursive(obj: Any, path: str = "$") -> list[str]:
    """Recursively locate any dict key named `"eval"` or `"evals"` at any nesting depth."""
    hits: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            child = f"{path}.{key}"
            if str(key) in FORBIDDEN_EVAL_KEYS:
                hits.append(child)
            hits.extend(find_forbidden_eval_keys_recursive(value, child))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hits.extend(find_forbidden_eval_keys_recursive(item, f"{path}[{idx}]"))
    return hits


def assert_zero_eval_keys_recursive(obj: Any, *, context: str = "payload") -> None:
    """Fail closed if any nested dictionary contains `"eval"` or `"evals"`."""
    hits = find_forbidden_eval_keys_recursive(obj)
    if hits:
        sample = ", ".join(hits[:10])
        raise RuntimeError(
            f"Blind-state guard violation in {context}: found {len(hits)} forbidden "
            f"eval/evals key(s): {sample}"
        )


def strip_eval_keys_recursive(obj: Any) -> Any:
    """Return a deep copy with any `"eval"` or `"evals"` dict keys stripped.

    Used strictly when sanitizing raw read-only API payloads prior to writing
    metadata-only snapshots.
    """
    if isinstance(obj, dict):
        return {
            key: strip_eval_keys_recursive(value)
            for key, value in obj.items()
            if str(key) not in FORBIDDEN_EVAL_KEYS
        }
    if isinstance(obj, list):
        return [strip_eval_keys_recursive(item) for item in obj]
    return obj


def write_json_checked(payload: dict[str, Any], out_path: Path) -> None:
    """Assert recursive zero-eval/evals compliance BEFORE writing JSON to disk."""
    assert_zero_eval_keys_recursive(payload, context=str(out_path))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def guard_no_arena1_factor_show(factor_id: int, arena_ids: list[int] | None) -> None:
    """Hard guard blocking `qsuite factor show` on any factor touching Arena 1 or not [6]."""
    if not arena_ids:
        raise RuntimeError(
            f"Arena 1 blind guard blocked factor show for id={factor_id}: missing arena_ids"
        )
    normalized = [int(x) for x in arena_ids]
    if 1 in normalized:
        raise RuntimeError(
            f"Arena 1 blind guard blocked factor show for id={factor_id}: arena_ids={normalized}"
        )
    if normalized != [OFFICIAL_ARENA_ID]:
        raise RuntimeError(
            f"Refused non-exclusive Arena 6 factor show for id={factor_id}: "
            f"arena_ids={normalized}"
        )


def fetch_arena6_yearly_breakdown(
    factor_id: int,
    arena_ids: list[int] | None,
    *,
    cli_runner: Callable[[list[str]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Safely fetch Arena 6 (000906.SH) yearly metrics from temp dir without `.qsuite.toml`.

    Calls `guard_no_arena1_factor_show` BEFORE invoking `cli_runner` or subprocess.
    Never returns `"eval"` or `"evals"` keys.
    """
    guard_no_arena1_factor_show(factor_id, arena_ids)
    cmd = ["qsuite", "factor", "show", str(factor_id), "--json"]
    if cli_runner is not None:
        raw_payload = cli_runner(cmd)
    else:
        proc = subprocess.run(
            cmd,
            cwd=tempfile.gettempdir(),
            capture_output=True,
            text=True,
            check=True,
        )
        raw_payload = json.loads(proc.stdout)

    evals_list = raw_payload.get("evals") or []
    matched = next(
        (
            ev
            for ev in evals_list
            if isinstance(ev, dict)
            and ev.get("universe") == OFFICIAL_UNIVERSE
            and str(ev.get("start_date") or "")[:10] == IN_SAMPLE_START
            and str(ev.get("end_date") or "")[:10] == IN_SAMPLE_CUTOFF
        ),
        None,
    )
    if matched is None:
        matched = evals_list[0] if evals_list else (raw_payload.get("eval") or {})
    end_dt = str(matched.get("end_date") or "")[:10]
    if not end_dt or end_dt > IN_SAMPLE_CUTOFF:
        raise RuntimeError(
            f"Blind-state guard violation for factor {factor_id}: "
            f"end_date={end_dt!r} > {IN_SAMPLE_CUTOFF!r}"
        )

    yearly = (matched.get("detail") or {}).get("yearly_breakdown") or []
    by_year: dict[str, dict[str, Any]] = {}
    for row in yearly:
        yr = row.get("year")
        if yr is not None:
            by_year[str(int(yr))] = {
                "ann_excess_return": row.get("ann_excess_return"),
                "ir": row.get("ir"),
                "max_drawdown": row.get("max_drawdown"),
                "margin_bps": row.get("margin_bps"),
                "two_sided_turnover": row.get("two_sided_turnover"),
            }
    y22 = by_year.get("2022") or {}
    y24 = by_year.get("2024") or {}
    pos_years = sum(
        1 for vals in by_year.values() if float(vals.get("ann_excess_return") or 0.0) > 0.0
    )
    out = {
        "years_count": len(by_year),
        "positive_years": pos_years,
        "y2022_excess": y22.get("ann_excess_return"),
        "y2022_ir": y22.get("ir"),
        "y2024_max_dd": y24.get("max_drawdown"),
        "by_year": dict(sorted(by_year.items())),
    }
    assert_zero_eval_keys_recursive(out, context=f"yearly_breakdown({factor_id})")
    return out


# ---------------------------------------------------------------------------
# Strictly Read-Only Live CLI Helpers
# ---------------------------------------------------------------------------


def _assert_readonly_command(args: list[str]) -> None:
    if not args:
        raise RuntimeError("Empty qsuite command refused")
    two = tuple(args[:2])
    one = (args[0],)
    if two not in READONLY_LIVE_ALLOWLIST and one not in READONLY_LIVE_ALLOWLIST:
        raise RuntimeError(
            f"Read-only guard blocked disallowed live qsuite command: {args!r}"
        )


def run_readonly_qsuite_json(args: list[str]) -> Any:
    _assert_readonly_command(args)
    cmd = ["qsuite", *args, "--json"]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


def fetch_paged_readonly(base_args: list[str], *, page_size: int = 200) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    offset = 0
    while True:
        payload = run_readonly_qsuite_json(
            [*base_args, "--limit", str(page_size), "--offset", str(offset)]
        )
        batch = payload.get("items") if isinstance(payload, dict) else payload
        if not isinstance(batch, list) or not batch:
            break
        items.extend(batch)
        if len(batch) < page_size:
            break
        offset += page_size
    return items


# ---------------------------------------------------------------------------
# Record Normalization Helpers
# ---------------------------------------------------------------------------


def _factor_obj(record: dict[str, Any]) -> dict[str, Any]:
    nested = record.get("factor")
    return nested if isinstance(nested, dict) else record


def _record_id(record: dict[str, Any], *, is_rejection: bool = False) -> int | None:
    if is_rejection:
        raw = record.get("candidate_id") if record.get("candidate_id") is not None else record.get("id")
    else:
        f = _factor_obj(record)
        raw = f.get("id")
    return int(raw) if isinstance(raw, int) and not isinstance(raw, bool) else None


def _extract_fk(record: dict[str, Any], key: str) -> Any:
    if key in record:
        return record.get(key)
    for nested_name in ("factor", "arena_membership", "candidate"):
        sub = record.get(nested_name)
        if isinstance(sub, dict) and key in sub:
            return sub.get(key)
    return None


def _extract_record_arena_ids(record: dict[str, Any]) -> list[int]:
    f = _factor_obj(record)
    raw = record.get("arena_ids")
    if not isinstance(raw, list):
        raw = f.get("arena_ids")
    if not isinstance(raw, list):
        return []
    return [int(x) for x in raw if isinstance(x, int) and not isinstance(x, bool)]


def _extract_metrics_view(record: dict[str, Any]) -> dict[str, Any]:
    """Read numeric metrics from `metrics`/`summary_metrics`/`eval` without copying `eval`."""
    for key in ("metrics", "summary_metrics", "arena6_metrics"):
        blk = record.get(key)
        if isinstance(blk, dict):
            return blk
    ev = record.get("eval")
    if isinstance(ev, dict):
        return ev
    return {}


def _extract_y2022_excess(record: dict[str, Any]) -> float | None:
    yearly = record.get("yearly")
    if isinstance(yearly, dict):
        val = yearly.get("y2022_excess")
        if _is_finite_number(val):
            return float(val)
    metrics = _extract_metrics_view(record)
    val = metrics.get("y2022_excess")
    return float(val) if _is_finite_number(val) else None


def _extract_meta_only(record: dict[str, Any]) -> dict[str, Any]:
    f = _factor_obj(record)
    return {
        "id": int(f["id"]),
        "name": f.get("name"),
        "kind": f.get("kind"),
        "source": f.get("source"),
        "status": f.get("status"),
        "discovery_end_date": f.get("discovery_end_date"),
        "arena_ids": _extract_record_arena_ids(record),
        "field_groups": list(f.get("field_groups") or []),
        "created_at": f.get("created_at"),
        "updated_at": f.get("updated_at"),
    }


def resolve_w2_slot(proposal: dict[str, Any]) -> str:
    """Resolve canonical Wave 2 slot (`W2-01..W2-08`) from proposal title or explicit slot."""
    explicit = str(proposal.get("slot") or "").strip()
    if explicit in ARENA6_W2_SLOT_SPECS:
        return explicit
    title = str(proposal.get("title") or "").strip()
    if title in TITLE_TO_W2_SLOT:
        return TITLE_TO_W2_SLOT[title]
    raise ValueError(
        f"Cannot resolve Arena 6 Wave 2 slot for proposal id={proposal.get('id')!r}, "
        f"title={title!r}"
    )


def _is_corr_dedup_rejection(record: dict[str, Any], *, is_rejection: bool) -> bool:
    if is_rejection:
        return str(record.get("reason") or "") == "too_correlated"
    f = _factor_obj(record)
    if str(f.get("status") or "") != "rejected":
        return False
    note = str(f.get("status_note") or "").lower()
    return "dup of #" in note or "too_correlated" in note


# ---------------------------------------------------------------------------
# Dual-Engine Strict Segregation (LLM vs GP — Zero Cross-Pool Mixing)
# ---------------------------------------------------------------------------


def segregate_llm_and_gp(
    arena6_factors: list[dict[str, Any]],
    arena6_rejections: list[dict[str, Any]],
) -> dict[str, Any]:
    """Partition Arena 6 factors and rejections strictly into LLM vs GP pools."""
    llm_factors: list[dict[str, Any]] = []
    gp_factors: list[dict[str, Any]] = []
    other_factors: list[dict[str, Any]] = []

    for rec in arena6_factors:
        src = str(_factor_obj(rec).get("source") or "").strip().lower()
        if src == "llm":
            llm_factors.append(rec)
        elif src == "gp":
            gp_factors.append(rec)
        else:
            other_factors.append(rec)

    llm_rejections: list[dict[str, Any]] = []
    gp_rejections: list[dict[str, Any]] = []
    other_rejections: list[dict[str, Any]] = []

    for rej in arena6_rejections:
        orig = str(rej.get("origin") or "").strip().lower()
        if orig == "llm":
            llm_rejections.append(rej)
        elif orig == "gp":
            gp_rejections.append(rej)
        else:
            other_rejections.append(rej)

    llm_fids = {rid for rec in llm_factors if (rid := _record_id(rec)) is not None}
    gp_fids = {rid for rec in gp_factors if (rid := _record_id(rec)) is not None}
    llm_rids = {
        rid for rej in llm_rejections if (rid := _record_id(rej, is_rejection=True)) is not None
    }
    gp_rids = {
        rid for rej in gp_rejections if (rid := _record_id(rej, is_rejection=True)) is not None
    }
    factor_overlap = sorted(llm_fids & gp_fids)
    rej_overlap = sorted(llm_rids & gp_rids)

    return {
        "llm_factors": llm_factors,
        "gp_factors": gp_factors,
        "other_factors": other_factors,
        "llm_rejections": llm_rejections,
        "gp_rejections": gp_rejections,
        "other_rejections": other_rejections,
        "audit": {
            "llm_factor_count": len(llm_factors),
            "gp_factor_count": len(gp_factors),
            "other_source_factor_count": len(other_factors),
            "llm_rejection_count": len(llm_rejections),
            "gp_rejection_count": len(gp_rejections),
            "other_origin_rejection_count": len(other_rejections),
            "factor_id_overlap": factor_overlap,
            "rejection_id_overlap": rej_overlap,
            "zero_cross_contamination": (
                len(factor_overlap) == 0
                and len(rej_overlap) == 0
                and len(other_factors) == 0
                and len(other_rejections) == 0
            ),
        },
    }


# ---------------------------------------------------------------------------
# Native PR #275 Exact 8-Route Attribution (Zero Heuristic Spillover)
# ---------------------------------------------------------------------------


def attribute_llm_items_pr275(
    llm_factors: list[dict[str, Any]],
    llm_rejections: list[dict[str, Any]],
    proposals: dict[int, dict[str, Any]],
    *,
    strict_pr275: bool = True,
) -> dict[str, Any]:
    """Assign LLM Arena 6 items strictly by `proposal_id` and `job_id` foreign keys.

    Zero heuristic fallback or timestamp guessing is permitted.
    """
    pid_to_job: dict[int, int] = {}
    job_to_pid: dict[int, int] = {}
    slot_by_pid: dict[int, str] = {}
    for raw_pid, prop in proposals.items():
        pid = int(raw_pid)
        slot_by_pid[pid] = resolve_w2_slot(prop)
        jid = prop.get("job_id")
        if _is_positive_int(jid):
            pid_to_job[pid] = int(jid)
            job_to_pid[int(jid)] = pid

    assigned_factors: dict[int, list[dict[str, Any]]] = {int(pid): [] for pid in proposals}
    assigned_rejections: dict[int, list[dict[str, Any]]] = {int(pid): [] for pid in proposals}

    missing_proposal_id_ids: list[int] = []
    missing_job_id_ids: list[int] = []
    missing_fk_factor_ids: list[int] = []
    missing_fk_rejection_ids: list[int] = []
    mismatched_fk_ids: list[int] = []
    unknown_fk_ids: list[int] = []
    unattributed_count = 0

    def _route_record(rec: dict[str, Any], *, is_rejection: bool) -> None:
        nonlocal unattributed_count
        rid = _record_id(rec, is_rejection=is_rejection)
        label_id = rid if rid is not None else -1

        raw_pid = _extract_fk(rec, "proposal_id")
        raw_jid = _extract_fk(rec, "job_id")
        pid_ok = _is_positive_int(raw_pid)
        jid_ok = _is_positive_int(raw_jid)

        if not pid_ok:
            missing_proposal_id_ids.append(label_id)
        if not jid_ok:
            missing_job_id_ids.append(label_id)
        if not (pid_ok and jid_ok):
            unattributed_count += 1
            if is_rejection:
                missing_fk_rejection_ids.append(label_id)
            else:
                missing_fk_factor_ids.append(label_id)
            return

        pid = int(raw_pid)
        jid = int(raw_jid)
        if pid not in assigned_factors or jid not in job_to_pid:
            unattributed_count += 1
            unknown_fk_ids.append(label_id)
            return
        if pid_to_job.get(pid) != jid or job_to_pid.get(jid) != pid:
            unattributed_count += 1
            mismatched_fk_ids.append(label_id)
            return

        if is_rejection:
            assigned_rejections[pid].append(rec)
        else:
            assigned_factors[pid].append(rec)

    for rec in llm_factors:
        _route_record(rec, is_rejection=False)
    for rej in llm_rejections:
        _route_record(rej, is_rejection=True)

    per_route_closure: dict[str, dict[str, Any]] = {}
    accepted_closure_exact = True
    for raw_pid in sorted(proposals):
        pid = int(raw_pid)
        prop = proposals[pid]
        jp = prop.get("job_progress") or {}
        gt_acc = int(jp.get("accepted_count") or 0)
        obs_acc = sum(
            1 for rec in assigned_factors[pid] if str(_factor_obj(rec).get("status") or "") == "accepted"
        )
        exact = obs_acc == gt_acc
        accepted_closure_exact = accepted_closure_exact and exact
        per_route_closure[slot_by_pid[pid]] = {
            "proposal_id": pid,
            "job_id": prop.get("job_id"),
            "observed_accepted": obs_acc,
            "ground_truth_accepted": gt_acc,
            "exact": exact,
            "observed_factors": len(assigned_factors[pid]),
            "observed_rejections": len(assigned_rejections[pid]),
        }

    fk_clean = (
        len(missing_proposal_id_ids) == 0
        and len(missing_job_id_ids) == 0
        and len(mismatched_fk_ids) == 0
        and len(unknown_fk_ids) == 0
        and unattributed_count == 0
    )
    pr275_pass = (fk_clean and accepted_closure_exact) if strict_pr275 else accepted_closure_exact

    return {
        "assigned_factors": assigned_factors,
        "assigned_rejections": assigned_rejections,
        "slot_by_pid": slot_by_pid,
        "audit": {
            "mode": "native_pr275_strict_fk" if strict_pr275 else "native_pr275_relaxed",
            "strict_pr275": strict_pr275,
            "heuristic_fallback_used": False,
            "spillover_count": 0,
            "total_llm_items": len(llm_factors) + len(llm_rejections),
            "unattributed_count": unattributed_count,
            "missing_proposal_id_ids": sorted(missing_proposal_id_ids),
            "missing_job_id_ids": sorted(missing_job_id_ids),
            "missing_fk_factor_ids": sorted(missing_fk_factor_ids),
            "missing_fk_rejection_ids": sorted(missing_fk_rejection_ids),
            "mismatched_fk_ids": sorted(mismatched_fk_ids),
            "unknown_fk_ids": sorted(unknown_fk_ids),
            "fk_clean": fk_clean,
            "all_routes_accepted_count_exact": accepted_closure_exact,
            "status": "PASS" if pr275_pass else "FAIL",
            "pass": pr275_pass,
            "per_route_closure": per_route_closure,
        },
    }


# ---------------------------------------------------------------------------
# Independent Engine Tables (Wave 2 LLM 8-Route Table + Hybrid GP 3-Leg Table)
# ---------------------------------------------------------------------------


def build_llm_wave2_table(
    proposals: dict[int, dict[str, Any]],
    attr_result: dict[str, Any],
) -> dict[str, Any]:
    """Build strictly LLM-only Wave 2 8-route summary table (zero GP records)."""
    assigned_factors: dict[int, list[dict[str, Any]]] = attr_result["assigned_factors"]
    assigned_rejections: dict[int, list[dict[str, Any]]] = attr_result["assigned_rejections"]
    slot_by_pid: dict[int, str] = attr_result["slot_by_pid"]

    rows: list[dict[str, Any]] = []
    all_acc_y2022: list[float] = []
    c802_corr_vols: list[float] = []
    total_gen = 0
    total_eval = 0
    total_acc = 0
    total_rejf = 0
    total_reja = 0
    total_dedup_rejf = 0
    total_dedup_reja = 0

    for pid in sorted(proposals, key=lambda p: slot_by_pid[int(p)]):
        pid_int = int(pid)
        prop = proposals[pid_int]
        jp = prop.get("job_progress") or {}
        slot = slot_by_pid[pid_int]
        spec = ARENA6_W2_SLOT_SPECS[slot]
        facs = assigned_factors[pid_int]
        rejs = assigned_rejections[pid_int]

        gen = int(jp.get("generated_candidates") or 0)
        acc = [r for r in facs if str(_factor_obj(r).get("status") or "") == "accepted"]
        rejf = [r for r in facs if str(_factor_obj(r).get("status") or "") == "rejected"]
        dedup_rejf = [r for r in rejf if _is_corr_dedup_rejection(r, is_rejection=False)]
        dedup_reja = [r for r in rejs if _is_corr_dedup_rejection(r, is_rejection=True)]

        corr_vols = [
            float(m["corr_vol"])
            for r in facs
            if _is_finite_number((m := _extract_metrics_view(r)).get("corr_vol"))
        ]
        acc_y22 = [
            yv for r in acc if (yv := _extract_y2022_excess(r)) is not None
        ]
        all_acc_y2022.extend(acc_y22)
        if spec["c8_02_equivalent"]:
            c802_corr_vols.extend(corr_vols)

        total_gen += gen
        total_eval += len(facs)
        total_acc += len(acc)
        total_rejf += len(rejf)
        total_reja += len(rejs)
        total_dedup_rejf += len(dedup_rejf)
        total_dedup_reja += len(dedup_reja)

        rows.append(
            {
                "slot": slot,
                "parent_leg": spec["parent_leg"],
                "w1_equivalent_slot": spec["w1_equivalent_slot"],
                "c8_02_equivalent": spec["c8_02_equivalent"],
                "proposal_id": pid_int,
                "job_id": prop.get("job_id"),
                "title": prop.get("title"),
                "job_status": jp.get("job_status"),
                "generated_candidates": gen,
                "evaluated_count": len(facs),
                "accepted_count": len(acc),
                "rejected_factor_count": len(rejf),
                "arena_rejection_count": len(rejs),
                "corr_dedup_rejf_count": len(dedup_rejf),
                "corr_dedup_reja_count": len(dedup_reja),
                "yield_rate": _safe_rate(len(acc), gen),
                "accepted_rate_of_evaluated": _safe_rate(len(acc), len(facs)),
                "median_corr_vol": _safe_median(corr_vols),
                "accepted_median_y2022": _safe_median(acc_y22),
            }
        )

    return {
        "engine": "llm",
        "routes": rows,
        "totals": {
            "route_count": len(rows),
            "generated_candidates": total_gen,
            "evaluated_count": total_eval,
            "accepted_count": total_acc,
            "rejected_factor_count": total_rejf,
            "arena_rejection_count": total_reja,
            "corr_dedup_rejf_count": total_dedup_rejf,
            "corr_dedup_reja_count": total_dedup_reja,
            "yield_rate": _safe_rate(total_acc, total_gen),
            "accepted_rate_of_evaluated": _safe_rate(total_acc, total_eval),
            "c8_02_corr_vol_median": _safe_median(c802_corr_vols),
            "accepted_y2022_median": _safe_median(all_acc_y2022),
            "accepted_y2022_count": len(all_acc_y2022),
        },
    }


def _resolve_gp_leg(record: dict[str, Any], gp_runs: list[dict[str, Any]]) -> str:
    run_by_job = {
        int(r["job_id"]): str(r["name"])
        for r in gp_runs
        if _is_positive_int(r.get("job_id")) and isinstance(r.get("name"), str)
    }
    raw_name = record.get("gp_run_name") or _factor_obj(record).get("gp_run_name")
    if isinstance(raw_name, str) and raw_name in GP_NAME_TO_LEG:
        return GP_NAME_TO_LEG[raw_name]
    raw_leg = record.get("gp_leg") or _factor_obj(record).get("gp_leg")
    if isinstance(raw_leg, str) and raw_leg in GP_LEG_SPECS:
        return raw_leg
    raw_jid = _extract_fk(record, "job_id")
    if _is_positive_int(raw_jid) and int(raw_jid) in run_by_job:
        name = run_by_job[int(raw_jid)]
        if name in GP_NAME_TO_LEG:
            return GP_NAME_TO_LEG[name]
    return "GP-Unassigned"


def build_gp_hybrid_table(
    gp_factors: list[dict[str, Any]],
    gp_rejections: list[dict[str, Any]],
    gp_runs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build strictly GP-only Hybrid 80x10 3-leg summary table (zero LLM records)."""
    run_meta_by_leg: dict[str, dict[str, Any]] = {}
    for run in gp_runs:
        name = str(run.get("name") or "")
        if name in GP_NAME_TO_LEG:
            run_meta_by_leg[GP_NAME_TO_LEG[name]] = run

    facs_by_leg: dict[str, list[dict[str, Any]]] = {leg: [] for leg in GP_LEG_SPECS}
    rejs_by_leg: dict[str, list[dict[str, Any]]] = {leg: [] for leg in GP_LEG_SPECS}
    facs_by_leg["GP-Unassigned"] = []
    rejs_by_leg["GP-Unassigned"] = []

    for rec in gp_factors:
        facs_by_leg[_resolve_gp_leg(rec, gp_runs)].append(rec)
    for rej in gp_rejections:
        rejs_by_leg[_resolve_gp_leg(rej, gp_runs)].append(rej)

    rows: list[dict[str, Any]] = []
    total_eval = 0
    total_acc = 0
    total_rejf = 0
    total_reja = 0

    for leg in list(GP_LEG_SPECS) + (
        ["GP-Unassigned"]
        if (facs_by_leg["GP-Unassigned"] or rejs_by_leg["GP-Unassigned"])
        else []
    ):
        spec = GP_LEG_SPECS.get(leg, {})
        rm = run_meta_by_leg.get(leg) or {}
        facs = facs_by_leg[leg]
        rejs = rejs_by_leg[leg]
        acc = [r for r in facs if str(_factor_obj(r).get("status") or "") == "accepted"]
        rejf = [r for r in facs if str(_factor_obj(r).get("status") or "") == "rejected"]
        reasons = dict(Counter(str(r.get("reason") or "unknown") for r in rejs))
        corr_vols = [
            float(m["corr_vol"])
            for r in facs
            if _is_finite_number((m := _extract_metrics_view(r)).get("corr_vol"))
        ]

        total_eval += len(facs)
        total_acc += len(acc)
        total_rejf += len(rejf)
        total_reja += len(rejs)

        rows.append(
            {
                "leg": leg,
                "run_name": spec.get("run_name"),
                "job_id": rm.get("job_id"),
                "run_status": rm.get("status"),
                "population_size": rm.get("population_size", spec.get("population_size")),
                "generations": rm.get("generations", spec.get("generations")),
                "evaluated_count": len(facs),
                "accepted_count": len(acc),
                "rejected_factor_count": len(rejf),
                "arena_rejection_count": len(rejs),
                "rejection_reasons": reasons,
                "accepted_rate_of_evaluated": _safe_rate(len(acc), len(facs)),
                "median_corr_vol": _safe_median(corr_vols),
            }
        )

    return {
        "engine": "gp",
        "legs": rows,
        "totals": {
            "leg_count": len(GP_LEG_SPECS),
            "evaluated_count": total_eval,
            "accepted_count": total_acc,
            "rejected_factor_count": total_rejf,
            "arena_rejection_count": total_reja,
            "unassigned_count": len(facs_by_leg["GP-Unassigned"])
            + len(rejs_by_leg["GP-Unassigned"]),
            "accepted_rate_of_evaluated": _safe_rate(total_acc, total_eval),
        },
    }


# ---------------------------------------------------------------------------
# PR #256 Nine-Stage Global Watermark Closure (Stage-8 Anchor = 26,234)
# ---------------------------------------------------------------------------


def verify_pr256_9stage_watermark(
    *,
    stage8_anchor: dict[str, Any],
    watermark_counts: dict[str, int],
    arenas_live: list[dict[str, Any]],
    sentinels_post: list[dict[str, Any]],
    study24: dict[str, Any],
    segregated: dict[str, Any],
    new_expr_meta: list[dict[str, Any]],
    arena6_all_factors: list[dict[str, Any]],
    environment: dict[str, Any],
    proposals: dict[int, dict[str, Any]],
    gp_runs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Verify exact PR #256 9-stage watermark conservation anchored at 26,234."""
    assert_zero_eval_keys_recursive(stage8_anchor, context="stage8_anchor_snapshot")

    s8_rec = stage8_anchor["watermark_reconciliation"]
    prior_prog = tuple(int(x) for x in s8_rec["eight_stage_progression"])
    s8_wm_expr = int(s8_rec["post_snapshot_compliant_expr"])
    s8_nm_expr = int(stage8_anchor["watermark_counts"]["cn_a_exclude_manual_expr"])
    s8_max_expr_id = int(stage8_anchor["id_high_water"]["post_arena5_w1_max_factor_id_expr"])
    prior_8_locked = (
        prior_prog == EXPECTED_PRE_ARENA6_WATERMARKS
        and s8_wm_expr == STAGE8_ANCHOR_COMPLIANT_EXPR
        and s8_max_expr_id == STAGE8_MAX_FACTOR_ID
    )

    post_wm_expr = int(watermark_counts["cn_a_le_2024_12_31_exclude_manual_expr"])
    post_nm_expr = int(watermark_counts["cn_a_exclude_manual_expr"])
    post_all_expr = int(watermark_counts["cn_a_all_sources_expr"])
    post_nm_all = int(watermark_counts["cn_a_exclude_manual_all"])
    post_all_all = int(watermark_counts["cn_a_all_sources_all"])
    manual_expr_count = post_all_expr - post_nm_expr
    manual_all_count = post_all_all - post_nm_all
    manual_constant_116 = (
        manual_expr_count == EXPECTED_MANUAL_COUNT and manual_all_count == EXPECTED_MANUAL_COUNT
    )

    a6_meta_all = [_extract_meta_only(rec) for rec in arena6_all_factors]
    rehit_le_66236 = [m for m in a6_meta_all if m["id"] <= BASELINE_MAX_FACTOR_ID]
    rehit_le_72065 = [m for m in a6_meta_all if BASELINE_MAX_FACTOR_ID < m["id"] <= s8_max_expr_id]
    a6_new_meta = [m for m in a6_meta_all if m["id"] > s8_max_expr_id]

    a6_llm_new = [m for m in a6_new_meta if m.get("source") == "llm"]
    a6_gp_new = [m for m in a6_new_meta if m.get("source") == "gp"]
    a6_other_new = [m for m in a6_new_meta if m.get("source") not in VALID_SOURCES]
    all_new_a6_compliant = all(
        m.get("discovery_end_date") == IN_SAMPLE_CUTOFF and m.get("source") in VALID_SOURCES
        for m in a6_new_meta
    )

    a6_new_ids = {m["id"] for m in a6_new_meta}
    new_expr_ids = {int(m["id"]) for m in new_expr_meta}
    a6_not_in_global = sorted(a6_new_ids - new_expr_ids)
    concurrent_non_a6 = [m for m in new_expr_meta if int(m["id"]) not in a6_new_ids]
    concurrent_non_a6_compliant = [
        m
        for m in concurrent_non_a6
        if str(m.get("discovery_end_date") or "") <= IN_SAMPLE_CUTOFF
        and m.get("source") != "manual"
    ]

    delta_wm_expr = post_wm_expr - s8_wm_expr
    delta_nm_expr = post_nm_expr - s8_nm_expr
    expected_delta_wm = len(a6_llm_new) + len(a6_gp_new) + len(concurrent_non_a6_compliant)
    expected_delta_nm = len(a6_llm_new) + len(a6_gp_new) + len(concurrent_non_a6)
    stage9_isolated_expr = s8_wm_expr + len(a6_llm_new) + len(a6_gp_new)
    delta_closed_exact = (
        len(a6_other_new) == 0
        and len(a6_not_in_global) == 0
        and delta_wm_expr == expected_delta_wm
        and delta_nm_expr == expected_delta_nm
    )

    sentinels_10_intact = len(sentinels_post) == 10 and all(
        s.get("intact") is True and s.get("discovery_end_date") == ARENA1_SENTINEL_DATE
        for s in sentinels_post
    )  # whitelist: Arena 1 metadata sentinel

    arenas_live_map = {
        int((a.get("arena") or a).get("id", a.get("arena_id", -1))): a for a in arenas_live
    }
    arenas_1_to_5_unchanged: dict[str, bool] = {}
    for s8_a in stage8_anchor["arenas"]:
        aid = int(s8_a["arena_id"])
        live_a = arenas_live_map.get(aid)
        if live_a is None:
            arenas_1_to_5_unchanged[f"arena_{aid}_unchanged"] = False
            continue
        arenas_1_to_5_unchanged[f"arena_{aid}_unchanged"] = (
            live_a.get("job_count") == s8_a["job_count"]
            and live_a.get("accepted_factor_count") == s8_a["accepted_factor_count"]
            and live_a.get("rejected_factor_count") == s8_a["rejected_factor_count"]
        )

    seg2_locked = False
    study_obj = study24.get("study") if isinstance(study24.get("study"), dict) else study24
    for seg in (study_obj.get("segments") or []):
        if seg.get("seq") == 2:
            seg2_locked = seg.get("unlocked_at") is None  # whitelist: Seg2 LOCKED blind check

    checks = {
        "prior_8_stage_watermarks_locked": prior_8_locked,
        "all_new_arena6_compliant_and_valid_source": all_new_a6_compliant and len(a6_other_new) == 0,
        "arena6_new_expr_subset_of_global_expr": len(a6_not_in_global) == 0,
        "zero_rehit_historical_le_66236": len(rehit_le_66236) == 0,
        "zero_rehit_prior_waves_le_72065": len(rehit_le_72065) == 0,
        "watermark_delta_9stage_closed": delta_closed_exact,
        "manual_count_constant_116": manual_constant_116,
        "sentinels_10_of_10_intact": sentinels_10_intact,
        "arenas_1_to_5_unchanged": all(arenas_1_to_5_unchanged.values()),
        "study24_seg2_locked": seg2_locked,
    }

    audit_snapshot: dict[str, Any] = {
        "captured_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "purpose": (
            "CSI 800 Arena 6 Wave 2 + Hybrid GP 80x10 PR #256 9-stage watermark "
            "audit snapshot (strictly metadata-only, ZERO eval or evals keys)"
        ),
        "baseline_stage8_snapshot_path": str(DEFAULT_STAGE8_ANCHOR_PATH),
        "environment": strip_eval_keys_recursive(environment),
        "study24_seg2_locked": seg2_locked,  # whitelist: Seg2 LOCKED blind check
        "arena_id": OFFICIAL_ARENA_ID,
        "arena_name": OFFICIAL_ARENA_NAME,
        "watermark_counts": {k: int(v) for k, v in watermark_counts.items()},
        "id_high_water": {
            "baseline_max_factor_id_expr": BASELINE_MAX_FACTOR_ID,
            "stage8_max_factor_id_expr": s8_max_expr_id,
            "arena6_new_id_range": (
                [min(m["id"] for m in a6_new_meta), max(m["id"] for m in a6_new_meta)]
                if a6_new_meta
                else []
            ),
            "new_arena6_expr_count": len(a6_new_meta),
            "new_arena6_llm_expr_count": len(a6_llm_new),
            "new_arena6_gp_expr_count": len(a6_gp_new),
            "new_arena6_other_expr_count": len(a6_other_new),
            "concurrent_non_arena6_expr_count": len(concurrent_non_a6),
            "concurrent_non_arena6_compliant_expr_count": len(concurrent_non_a6_compliant),
        },
        "rehit_historical_factors_le_66236": rehit_le_66236,
        "rehit_prior_waves_le_72065": rehit_le_72065,
        "arena1_only_watermark_sentinels_postrun": strip_eval_keys_recursive(sentinels_post),
        "arenas_1_to_5_unchanged": arenas_1_to_5_unchanged,
        "engine_counts": strip_eval_keys_recursive(segregated["audit"]),
        "llm_proposal_count": len(proposals),
        "gp_run_count": len(gp_runs),
        "watermark_reconciliation": {
            "eight_stage_anchor_compliant_expr": s8_wm_expr,
            "arena6_llm_new_expr": len(a6_llm_new),
            "arena6_gp_new_expr": len(a6_gp_new),
            "arena6_other_new_expr": len(a6_other_new),
            "concurrent_non_arena6_expr": len(concurrent_non_a6),
            "concurrent_non_arena6_compliant_expr": len(concurrent_non_a6_compliant),
            "stage9_isolated_compliant_expr": stage9_isolated_expr,
            "post_snapshot_compliant_expr": post_wm_expr,
            "nine_stage_progression": [*list(EXPECTED_PRE_ARENA6_WATERMARKS), stage9_isolated_expr],
            "delta_compliant_vs_stage8": delta_wm_expr,
            "delta_non_manual_expr_vs_stage8": delta_nm_expr,
            "expected_delta_compliant_vs_stage8": expected_delta_wm,
            "manual_expr_count": manual_expr_count,
            "manual_all_count": manual_all_count,
            "rehit_historical_count": len(rehit_le_66236),
            "rehit_prior_waves_count": len(rehit_le_72065),
            "closure_exact": delta_closed_exact,
        },
        "checks": checks,
    }
    assert_zero_eval_keys_recursive(audit_snapshot, context="stage9_audit_snapshot")
    checks["postrun_snapshot_zero_eval_and_evals_keys"] = True

    return {
        "status": "PASS" if all(checks.values()) else "FAIL",
        "pass": all(checks.values()),
        "checks": checks,
        "reconciliation": audit_snapshot["watermark_reconciliation"],
        "arenas_1_to_5_unchanged": arenas_1_to_5_unchanged,
        "sentinels_intact_count": sum(1 for s in sentinels_post if s.get("intact") is True),
        "audit_snapshot": audit_snapshot,
    }


# ---------------------------------------------------------------------------
# H-CSI800-1 Automatic Verdict (Strictly LLM Pool Only)
# ---------------------------------------------------------------------------


def evaluate_h_csi800_1_verdict(
    *,
    dedup_llm_accepted_count: int,
    llm_generated_candidates: int,
    c8_02_corr_vol_median: float | None,
    accepted_y2022_median: float | None,
) -> dict[str, Any]:
    """Evaluate hypothesis H-CSI800-1 strictly from deduplicated LLM Wave 2 metrics."""
    yield_rate = _safe_rate(dedup_llm_accepted_count, llm_generated_candidates)

    falsify_low_accepted = dedup_llm_accepted_count < H_CSI800_1_FALSIFY_BELOW_ACCEPTED
    falsify_low_y2022 = (
        accepted_y2022_median is not None
        and accepted_y2022_median < H_CSI800_1_FALSIFY_BELOW_Y2022 - _FLOAT_TOL
    )
    pass_accepted = dedup_llm_accepted_count >= H_CSI800_1_MIN_ACCEPTED
    pass_yield = (
        yield_rate is not None and yield_rate >= H_CSI800_1_MIN_YIELD_RATE - _FLOAT_TOL
    )
    pass_c802_cvol = (
        c8_02_corr_vol_median is not None
        and c8_02_corr_vol_median >= H_CSI800_1_MIN_C802_CORR_VOL - _FLOAT_TOL
    )

    reasons: list[str] = []
    if falsify_low_accepted or falsify_low_y2022:
        verdict = "FALSIFIED"
        if falsify_low_accepted:
            reasons.append(
                f"accepted_count={dedup_llm_accepted_count} < "
                f"{H_CSI800_1_FALSIFY_BELOW_ACCEPTED}"
            )
        if falsify_low_y2022:
            reasons.append(
                f"accepted_y2022_median={accepted_y2022_median:.6f} < "
                f"{H_CSI800_1_FALSIFY_BELOW_Y2022:.6f}"
            )
    elif pass_accepted and pass_yield and pass_c802_cvol:
        verdict = "PASS"
        reasons.append(
            f"accepted_count={dedup_llm_accepted_count} >= {H_CSI800_1_MIN_ACCEPTED}"
        )
        reasons.append(
            f"yield_rate={yield_rate:.6f} >= {H_CSI800_1_MIN_YIELD_RATE:.6f}"
        )
        reasons.append(
            f"c8_02_corr_vol_median={c8_02_corr_vol_median:.6f} >= "
            f"{H_CSI800_1_MIN_C802_CORR_VOL:.6f}"
        )
    else:
        verdict = "FAIL"
        if not pass_accepted:
            reasons.append(
                f"accepted_count={dedup_llm_accepted_count} < {H_CSI800_1_MIN_ACCEPTED}"
            )
        if not pass_yield:
            reasons.append(
                f"yield_rate={yield_rate} < {H_CSI800_1_MIN_YIELD_RATE:.6f}"
            )
        if not pass_c802_cvol:
            reasons.append(
                f"c8_02_corr_vol_median={c8_02_corr_vol_median} < "
                f"{H_CSI800_1_MIN_C802_CORR_VOL:.6f}"
            )

    return {
        "hypothesis": "H-CSI800-1",
        "verdict": verdict,
        "pass": verdict == "PASS",
        "thresholds": {
            "min_accepted": H_CSI800_1_MIN_ACCEPTED,
            "min_yield_rate": H_CSI800_1_MIN_YIELD_RATE,
            "min_c8_02_corr_vol": H_CSI800_1_MIN_C802_CORR_VOL,
            "falsify_below_accepted": H_CSI800_1_FALSIFY_BELOW_ACCEPTED,
            "falsify_below_y2022": H_CSI800_1_FALSIFY_BELOW_Y2022,
        },
        "observed": {
            "dedup_llm_accepted_count": dedup_llm_accepted_count,
            "llm_generated_candidates": llm_generated_candidates,
            "llm_yield_rate": yield_rate,
            "c8_02_corr_vol_median": c8_02_corr_vol_median,
            "accepted_y2022_median": accepted_y2022_median,
        },
        "checks": {
            "pass_accepted_ge_32": pass_accepted,
            "pass_yield_ge_2pct": pass_yield,
            "pass_c8_02_corr_vol_ge_neg_0_15": pass_c802_cvol,
            "falsified_accepted_lt_15": falsify_low_accepted,
            "falsified_y2022_lt_1_5pct": falsify_low_y2022,
        },
        "reasons": reasons,
    }


# ---------------------------------------------------------------------------
# Core Audit Pipeline (Shared by --dry-run-fixture and --live)
# ---------------------------------------------------------------------------


def run_audit_from_bundle(
    *,
    bundle: dict[str, Any],
    stage8_anchor: dict[str, Any],
    strict_pr275: bool = True,
    write_snapshot_path: Path | None = None,
) -> dict[str, Any]:
    """Execute full PR #275 + dual-engine + PR #256 9-stage + H-CSI800-1 audit."""
    proposals: dict[int, dict[str, Any]] = {
        int(k): v for k, v in (bundle.get("proposals") or {}).items()
    }
    gp_runs: list[dict[str, Any]] = list(bundle.get("gp_runs") or [])
    arena6_factors: list[dict[str, Any]] = list(bundle.get("arena6_factors") or [])
    arena6_rejections: list[dict[str, Any]] = list(bundle.get("arena6_rejections") or [])
    new_expr_meta: list[dict[str, Any]] = list(bundle.get("new_expr_meta") or [])
    watermark_counts: dict[str, int] = dict(bundle.get("watermark_counts") or {})
    arenas_live: list[dict[str, Any]] = list(bundle.get("arenas_live") or [])
    sentinels_post: list[dict[str, Any]] = list(bundle.get("sentinels_post") or [])
    study24: dict[str, Any] = dict(bundle.get("study24") or {})
    environment: dict[str, Any] = dict(bundle.get("environment") or {})

    # 1. Strict dual-engine segregation (LLM vs GP zero cross-pool contamination)
    segregated = segregate_llm_and_gp(arena6_factors, arena6_rejections)

    # 2. Native PR #275 exact 8-route attribution (LLM only, zero heuristic fallback)
    attr = attribute_llm_items_pr275(
        segregated["llm_factors"],
        segregated["llm_rejections"],
        proposals,
        strict_pr275=strict_pr275,
    )

    # 3. Independent summary tables (strictly segregated)
    llm_table = build_llm_wave2_table(proposals, attr)
    gp_table = build_gp_hybrid_table(
        segregated["gp_factors"],
        segregated["gp_rejections"],
        gp_runs,
    )

    # 4. PR #256 9-stage global watermark closure (anchored at Stage 8 = 26,234)
    pr256 = verify_pr256_9stage_watermark(
        stage8_anchor=stage8_anchor,
        watermark_counts=watermark_counts,
        arenas_live=arenas_live,
        sentinels_post=sentinels_post,
        study24=study24,
        segregated=segregated,
        new_expr_meta=new_expr_meta,
        arena6_all_factors=arena6_factors,
        environment=environment,
        proposals=proposals,
        gp_runs=gp_runs,
    )
    if write_snapshot_path is not None:
        write_json_checked(pr256["audit_snapshot"], write_snapshot_path)

    # 5. H-CSI800-1 automatic verdict (strictly LLM pool only)
    llm_totals = llm_table["totals"]
    verdict = evaluate_h_csi800_1_verdict(
        dedup_llm_accepted_count=llm_totals["accepted_count"],
        llm_generated_candidates=llm_totals["generated_candidates"],
        c8_02_corr_vol_median=llm_totals["c8_02_corr_vol_median"],
        accepted_y2022_median=llm_totals["accepted_y2022_median"],
    )

    overall_pass = (
        attr["audit"]["pass"]
        and segregated["audit"]["zero_cross_contamination"]
        and pr256["pass"]
        and verdict["pass"]
    )
    output: dict[str, Any] = {
        "arena_id": OFFICIAL_ARENA_ID,
        "arena_name": OFFICIAL_ARENA_NAME,
        "universe": OFFICIAL_UNIVERSE,
        "mode": str(bundle.get("mode") or "offline_fixture"),
        "overall_status": "PASS" if overall_pass else "FAIL",
        "overall_pass": overall_pass,
        "pr275_attribution": attr["audit"],
        "engine_segregation": segregated["audit"],
        "llm_wave2_table": llm_table,
        "gp_hybrid_table": gp_table,
        "pr256_watermark": {
            k: v for k, v in pr256.items() if k != "audit_snapshot"
        },
        "h_csi800_1": verdict,
        "audit_snapshot": pr256["audit_snapshot"],
    }
    assert_zero_eval_keys_recursive(output, context="audit_output")
    return output


# ---------------------------------------------------------------------------
# Built-In Canonical Offline Dry-Run Fixture (Anchored at Stage 8 = 26,234)
# ---------------------------------------------------------------------------


def build_canonical_dry_run_fixture(stage8_anchor: dict[str, Any]) -> dict[str, Any]:
    """Build deterministic Arena 6 Wave 2 + Hybrid GP 80x10 offline fixture."""
    proposals: dict[int, dict[str, Any]] = {}
    arena6_factors: list[dict[str, Any]] = []
    arena6_rejections: list[dict[str, Any]] = []
    new_expr_meta: list[dict[str, Any]] = []

    next_fid = STAGE8_MAX_FACTOR_ID + 1
    next_cid = 9001

    route_accepted_plan = [8, 6, 5, 4, 7, 3, 4, 3]  # sum = 40 -> 40 / 1600 = 2.50%
    route_rejected_plan = [7, 10, 10, 11, 8, 12, 11, 11]  # sum = 80 -> total LLM eval = 120
    route_cvol_plan = [-0.06, -0.09, -0.08, -0.18, -0.12, -0.14, -0.22, -0.21]

    for idx, (slot, spec) in enumerate(ARENA6_W2_SLOT_SPECS.items()):
        pid = 101 + idx
        jid = 4101 + idx
        n_acc = route_accepted_plan[idx]
        n_rej = route_rejected_plan[idx]
        cvol = route_cvol_plan[idx]
        proposals[pid] = {
            "id": pid,
            "job_id": jid,
            "slot": slot,
            "title": spec["title"],
            "mining_arena_id": OFFICIAL_ARENA_ID,
            "approved_model_id": 20,
            "max_candidates": 200,
            "max_rounds": 25,
            "max_two_sided_turnover": spec["max_turnover"],
            "job_progress": {
                "job_status": "completed",
                "generated_candidates": 200,
                "accepted_count": n_acc,
                "rounds_completed": 25,
            },
        }
        for k in range(n_acc):
            fid = next_fid
            next_fid += 1
            rec = {
                "factor": {
                    "id": fid,
                    "name": f"{spec['title']}_acc_{k + 1}",
                    "kind": "expr",
                    "source": "llm",
                    "status": "accepted",
                    "discovery_end_date": IN_SAMPLE_CUTOFF,
                    "arena_ids": [OFFICIAL_ARENA_ID],
                    "field_groups": ["cap_valuation", "ohlcv"],
                    "created_at": "2026-12-28T01:00:00Z",
                    "updated_at": "2026-12-28T01:00:00Z",
                },
                "proposal_id": pid,
                "job_id": jid,
                "arena_ids": [OFFICIAL_ARENA_ID],
                "metrics": {
                    "ir": 1.05,
                    "corr_vol": cvol,
                    "margin_bps": 28.0,
                    "two_sided_turnover": 0.032,
                },
                "yearly": {"y2022_excess": 0.036, "years_count": 7, "positive_years": 6},
            }
            arena6_factors.append(rec)
            new_expr_meta.append(_extract_meta_only(rec))

        for k in range(n_rej):
            fid = next_fid
            next_fid += 1
            status_note = f"dup of #{fid - 1} (corr=0.81)" if k == 0 else None
            rec = {
                "factor": {
                    "id": fid,
                    "name": f"{spec['title']}_rej_{k + 1}",
                    "kind": "expr",
                    "source": "llm",
                    "status": "rejected",
                    "status_note": status_note,
                    "discovery_end_date": IN_SAMPLE_CUTOFF,
                    "arena_ids": [OFFICIAL_ARENA_ID],
                    "field_groups": ["cap_valuation", "ohlcv"],
                    "created_at": "2026-12-28T01:05:00Z",
                    "updated_at": "2026-12-28T01:05:00Z",
                },
                "proposal_id": pid,
                "job_id": jid,
                "arena_ids": [OFFICIAL_ARENA_ID],
                "metrics": {
                    "ir": 0.55,
                    "corr_vol": cvol,
                    "margin_bps": 14.0,
                    "two_sided_turnover": 0.038,
                },
            }
            arena6_factors.append(rec)
            new_expr_meta.append(_extract_meta_only(rec))

        arena6_rejections.append(
            {
                "candidate_id": next_cid,
                "origin": "llm",
                "reason": "too_correlated" if idx % 2 == 0 else "quality_failed",
                "proposal_id": pid,
                "job_id": jid,
                "created_at": "2026-12-28T01:06:00Z",
            }
        )
        next_cid += 1

    # 3 Hybrid GP 80x10 legs (18 evaluated = 6 Accepted + 12 Rejected, 9 arena rejections)
    gp_runs: list[dict[str, Any]] = []
    for g_idx, (leg, spec) in enumerate(GP_LEG_SPECS.items()):
        gjid = 4201 + g_idx
        gp_runs.append(
            {
                "name": spec["run_name"],
                "leg": leg,
                "job_id": gjid,
                "status": "completed",
                "population_size": 80,
                "generations": 10,
            }
        )
        for k in range(6):
            fid = next_fid
            next_fid += 1
            st = "accepted" if k < 2 else "rejected"
            rec = {
                "factor": {
                    "id": fid,
                    "name": f"{spec['run_name']}_{st}_{k + 1}",
                    "kind": "expr",
                    "source": "gp",
                    "status": st,
                    "discovery_end_date": IN_SAMPLE_CUTOFF,
                    "arena_ids": [OFFICIAL_ARENA_ID],
                    "field_groups": ["cap_valuation", "ohlcv"],
                    "created_at": "2026-12-28T02:00:00Z",
                    "updated_at": "2026-12-28T02:00:00Z",
                },
                "job_id": gjid,
                "gp_run_name": spec["run_name"],
                "arena_ids": [OFFICIAL_ARENA_ID],
                "metrics": {
                    "ir": 0.95 if st == "accepted" else 0.45,
                    "corr_vol": -0.35,  # intentionally low to verify GP never contaminates C8-02
                    "margin_bps": 24.0,
                    "two_sided_turnover": 0.036,
                },
            }
            arena6_factors.append(rec)
            new_expr_meta.append(_extract_meta_only(rec))
        for k in range(3):
            arena6_rejections.append(
                {
                    "candidate_id": next_cid,
                    "origin": "gp",
                    "reason": "quality_failed",
                    "job_id": gjid,
                    "gp_run_name": spec["run_name"],
                    "created_at": "2026-12-28T02:05:00Z",
                }
            )
            next_cid += 1

    total_new = len(new_expr_meta)  # 120 LLM + 18 GP = 138
    s8_wc = stage8_anchor["watermark_counts"]
    watermark_counts = {
        "cn_a_le_2024_12_31_exclude_manual_all": int(
            s8_wc["cn_a_le_2024_12_31_exclude_manual_all"]
        )
        + total_new,
        "cn_a_le_2024_12_31_exclude_manual_expr": STAGE8_ANCHOR_COMPLIANT_EXPR + total_new,
        "cn_a_exclude_manual_all": int(s8_wc["cn_a_exclude_manual_all"]) + total_new,
        "cn_a_exclude_manual_expr": int(s8_wc["cn_a_exclude_manual_expr"]) + total_new,
        "cn_a_all_sources_all": int(s8_wc["cn_a_all_sources_all"]) + total_new,
        "cn_a_all_sources_expr": int(s8_wc["cn_a_all_sources_expr"]) + total_new,
    }
    arenas_live = [
        {
            "arena": {"id": a["arena_id"], "name": a["name"]},
            "job_count": a["job_count"],
            "accepted_factor_count": a["accepted_factor_count"],
            "rejected_factor_count": a["rejected_factor_count"],
        }
        for a in stage8_anchor["arenas"]
    ]
    arenas_live.append(
        {
            "arena": {"id": OFFICIAL_ARENA_ID, "name": OFFICIAL_ARENA_NAME},
            "job_count": len(proposals) + len(gp_runs),
            "accepted_factor_count": 46,
            "rejected_factor_count": 92,
        }
    )
    sentinels_post = [
        {
            "id": s["id"],
            "name": s["name"],
            "discovery_end_date": s["discovery_end_date"],
            "intact": True,
        }
        for s in stage8_anchor["arena1_only_watermark_sentinels_postrun"]
    ]
    bundle = {
        "mode": "dry_run_fixture",
        "environment": {
            "server_build_id": "offline-fixture",
            "server_version": "0.1.0",
            "protocol_version": 50,
            "auth_role": "research",
        },
        "proposals": proposals,
        "gp_runs": gp_runs,
        "arena6_factors": arena6_factors,
        "arena6_rejections": arena6_rejections,
        "new_expr_meta": new_expr_meta,
        "watermark_counts": watermark_counts,
        "arenas_live": arenas_live,
        "sentinels_post": sentinels_post,
        "study24": {
            "study": {
                "id": 24,
                "current_segment_seq": 1,
                "segments": [
                    {"seq": 1, "end_date": IN_SAMPLE_CUTOFF},
                    {"seq": 2, "unlocked_at": None},  # whitelist: Seg2 LOCKED blind check
                ],
            }
        },
    }
    assert_zero_eval_keys_recursive(bundle, context="builtin_dry_run_fixture")
    return bundle


# ---------------------------------------------------------------------------
# Live Read-Only Collection (Only Invoked When --live Is Explicitly Passed)
# ---------------------------------------------------------------------------


def collect_live_bundle(
    stage8_anchor: dict[str, Any],
    *,
    proposal_ids: list[int] | None = None,
    fetch_yearly: bool = True,
) -> dict[str, Any]:
    """Collect strictly read-only live Arena 6 data from `qsuite` CLI."""
    queries = {
        "caps": ["capabilities"],
        "whoami": ["auth", "whoami"],
        "study24": ["study", "show", "24"],
        "arenas_list": ["mining-arena", "list"],
        "llm_list": ["llm-mine", "list"],
        "wm_all": [
            "factor",
            "list",
            "--market",
            "cn_a",
            "--max-discovery-end-date",
            IN_SAMPLE_CUTOFF,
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
            IN_SAMPLE_CUTOFF,
            "--exclude-source",
            "manual",
            "--limit",
            "1",
        ],
        "nm_all": [
            "factor",
            "list",
            "--market",
            "cn_a",
            "--exclude-source",
            "manual",
            "--limit",
            "1",
        ],
        "nm_expr": [
            "factor",
            "list",
            "--market",
            "cn_a",
            "--kind",
            "expr",
            "--exclude-source",
            "manual",
            "--limit",
            "1",
        ],
        "all_all": ["factor", "list", "--market", "cn_a", "--limit", "1"],
        "all_expr": ["factor", "list", "--market", "cn_a", "--kind", "expr", "--limit", "1"],
    }
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {k: ex.submit(run_readonly_qsuite_json, cmd) for k, cmd in queries.items()}
        res = {k: f.result() for k, f in futs.items()}

    target_set = set(proposal_ids) if proposal_ids else None
    proposals: dict[int, dict[str, Any]] = {}
    for prop in res["llm_list"]:
        if int(prop.get("mining_arena_id") or -1) != OFFICIAL_ARENA_ID:
            continue
        pid = int(prop["id"])
        if target_set is not None and pid not in target_set:
            continue
        proposals[pid] = run_readonly_qsuite_json(["llm-mine", "show", str(pid)])

    arena6_factors_raw = fetch_paged_readonly(
        ["factor", "list", "--arena", str(OFFICIAL_ARENA_ID), "--sort", "id", "--order", "asc"]
    )
    arena6_rejections_raw = fetch_paged_readonly(
        ["mining-arena", "rejections", str(OFFICIAL_ARENA_ID)]
    )
    s8_max_id = int(stage8_anchor["id_high_water"]["post_arena5_w1_max_factor_id_expr"])
    latest_expr_desc = fetch_paged_readonly(
        ["factor", "list", "--market", "cn_a", "--kind", "expr", "--sort", "id", "--order", "desc"]
    )
    new_expr_meta = [
        _extract_meta_only(rec)
        for rec in latest_expr_desc
        if int(_factor_obj(rec)["id"]) > s8_max_id
    ]

    sentinels_post: list[dict[str, Any]] = []
    for sent in stage8_anchor["arena1_only_watermark_sentinels_postrun"]:
        sid = int(sent["id"])
        # Metadata only via factor list --arena 1; NEVER call factor show on Arena 1!
        matched = run_readonly_qsuite_json(
            ["factor", "list", "--arena", "1", "--id", str(sid), "--limit", "1"]
        )
        items = matched.get("items") if isinstance(matched, dict) else []
        if items:
            meta = _extract_meta_only(items[0])
            intact = (
                meta.get("discovery_end_date") == sent["discovery_end_date"]
                and meta.get("status") == sent["baseline_status"]
            )
            sentinels_post.append({**meta, "intact": intact})
        else:
            sentinels_post.append({"id": sid, "name": sent.get("name"), "intact": False})

    arena6_factors: list[dict[str, Any]] = []
    for rec in arena6_factors_raw:
        f = _factor_obj(rec)
        fid = int(f["id"])
        aids = _extract_record_arena_ids(rec)
        sanitized = strip_eval_keys_recursive(rec)
        sanitized["metrics"] = strip_eval_keys_recursive(_extract_metrics_view(rec))
        if (
            fetch_yearly
            and str(f.get("source") or "") == "llm"
            and str(f.get("status") or "") == "accepted"
            and 1 not in aids
            and aids == [OFFICIAL_ARENA_ID]
        ):
            sanitized["yearly"] = fetch_arena6_yearly_breakdown(fid, aids)
        arena6_factors.append(sanitized)

    watermark_counts = {
        "cn_a_le_2024_12_31_exclude_manual_all": int(res["wm_all"]["total"]),
        "cn_a_le_2024_12_31_exclude_manual_expr": int(res["wm_expr"]["total"]),
        "cn_a_exclude_manual_all": int(res["nm_all"]["total"]),
        "cn_a_exclude_manual_expr": int(res["nm_expr"]["total"]),
        "cn_a_all_sources_all": int(res["all_all"]["total"]),
        "cn_a_all_sources_expr": int(res["all_expr"]["total"]),
    }

    return {
        "mode": "live_readonly",
        "environment": {
            "server_build_id": res["caps"].get("build_id"),
            "server_version": res["caps"].get("server_version"),
            "protocol_version": res["caps"].get("protocol_version"),
            "auth_role": res["whoami"].get("role"),
        },
        "proposals": proposals,
        "gp_runs": [],
        "arena6_factors": arena6_factors,
        "arena6_rejections": strip_eval_keys_recursive(arena6_rejections_raw),
        "new_expr_meta": new_expr_meta,
        "watermark_counts": watermark_counts,
        "arenas_live": list(res["arenas_list"].get("items") or []),
        "sentinels_post": sentinels_post,
        "study24": strip_eval_keys_recursive(res["study24"]),
    }


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Audit CSI 800 Arena 6 Wave 2 + Hybrid GP 80x10 with native PR #275 exact "
            "foreign-key attribution, strict LLM/GP segregation, PR #256 9-stage watermark "
            "closure, and H-CSI800-1 verdict."
        )
    )
    parser.add_argument(
        "--dry-run-fixture",
        nargs="?",
        const=_BUILTIN_FIXTURE_SENTINEL,
        default=None,
        help="Offline fixture mode (default when --live is not set). Optional JSON path.",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Explicit opt-in strictly read-only live audit against qsuite CLI.",
    )
    parser.add_argument(
        "--strict-pr275",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Require non-null positive proposal_id and job_id on every LLM record (default ON).",
    )
    parser.add_argument(
        "--proposal-ids",
        type=str,
        default="",
        help="Optional comma-separated Arena 6 Wave 2 proposal IDs in --live mode.",
    )
    parser.add_argument(
        "--stage8-anchor",
        type=Path,
        default=DEFAULT_STAGE8_ANCHOR_PATH,
        help="Path to PR #256 Stage-8 anchor snapshot (baseline 26,234).",
    )
    parser.add_argument(
        "--write-snapshot",
        type=Path,
        default=None,
        help="Optional path to write metadata-only Stage-9 PR #256 audit snapshot.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional path to write full sanitized JSON audit report.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.live and args.dry_run_fixture is not None:
        raise SystemExit("Cannot combine --live and --dry-run-fixture")

    stage8_anchor = json.loads(args.stage8_anchor.read_text(encoding="utf-8"))
    assert_zero_eval_keys_recursive(stage8_anchor, context=str(args.stage8_anchor))

    if args.live:
        pids = [int(x.strip()) for x in args.proposal_ids.split(",") if x.strip()] or None
        bundle = collect_live_bundle(stage8_anchor, proposal_ids=pids)
        write_snap = args.write_snapshot or DEFAULT_OUTPUT_SNAPSHOT_PATH
    else:
        fixture_arg = args.dry_run_fixture
        if fixture_arg is None or fixture_arg == _BUILTIN_FIXTURE_SENTINEL:
            bundle = build_canonical_dry_run_fixture(stage8_anchor)
        else:
            bundle = json.loads(Path(fixture_arg).read_text(encoding="utf-8"))
        write_snap = args.write_snapshot

    result = run_audit_from_bundle(
        bundle=bundle,
        stage8_anchor=stage8_anchor,
        strict_pr275=args.strict_pr275,
        write_snapshot_path=write_snap,
    )
    printable = {k: v for k, v in result.items() if k != "audit_snapshot"}
    assert_zero_eval_keys_recursive(printable, context="stdout_summary")
    if args.out is not None:
        write_json_checked(printable, args.out)

    print(json.dumps(printable, indent=2, ensure_ascii=False))
    return 0 if result["overall_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
