"""Zero-qworker read-only forensic analysis of CSI 800 (Arena 5) Wave 1 (1,235 factors).

Reads ONLY sanitized read-only QSuite endpoints when `--fetch` is supplied (storing raw pulls
strictly in untracked `scratch/`), or runs 100% offline from `--raw-dump`:
- `qsuite version --json`
- `qsuite capabilities --json`
- `qsuite study show 24 --json` (pre-fetch & post-fetch verifying Seg2 LOCKED)
- `qsuite mining-arena show 5 --json`
- paginated `qsuite factor list --arena 5 --limit 200 --offset ... --json`
- paginated `qsuite mining-arena rejections 5 --limit 200 --offset ... --json`
- `qsuite llm-mine show 60..67 --json`

Hard guardrails:
- ZERO `qworker` compute calls (no eval/combine/export/corr/propose/gp/attach/seed/holdout).
- NEVER calls `qsuite factor show`.
- Enforces `1 not in arena_ids`, `discovery_end_date == "2024-12-31"`, `universe == "000906.SH"`.
- Asserts ZERO `"eval"` or `"evals"` keys anywhere in the sanitized summary JSON.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/forensics_csi800_arena5_wave1.py --fetch \\
        --raw-dump scratch/arena5_wave1_raw_dump.json \\
        --arena4-compact scratch/arena4_w5r2_compact.json \\
        --out scratch/arena5_wave1_forensics_summary.json
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean, median
from typing import Any

ARENA5_ID = 5
STUDY24_ID = 24
PROPOSAL_IDS: list[int] = list(range(60, 68))

B9279FC_PACKAGE: dict[str, float] = {
    "min_rank_ic_5d": 0.009,
    "min_rank_ic_ir_5d": 0.22,
    "min_margin_bps": 15.0,
    "max_two_sided_turnover": 0.25,
    "min_rank_autocorr_1d": 0.80,
}

ARENA6_RECOMMENDED_PACKAGE: dict[str, float] = {
    "min_rank_ic_5d": 0.009,
    "min_rank_ic_ir_5d": 0.22,
    "min_margin_bps": 15.0,
    "max_two_sided_turnover": 0.10,
    "min_rank_autocorr_1d": 0.80,
}

STD_ARENA_QUALITY_GATES: dict[str, float] = {
    "min_ir": 0.80,
    "min_fitness": 0.30,
    "min_monotonicity": 0.60,
    "min_coverage": 0.50,
}

GRID_IC5: list[float] = [0.008, 0.009, 0.010, 0.012, 0.014, 0.015, 0.016, 0.018]
GRID_ICIR5: list[float] = [0.20, 0.22, 0.25, 0.28, 0.30, 0.32, 0.35]
GRID_MBPS: list[float] = [10.0, 12.0, 15.0, 18.0, 20.0, 22.0, 25.0]
GRID_TO: list[float] = [0.06, 0.08, 0.10, 0.12, 0.15, 0.25]
GRID_AC: list[float] = [0.80, 0.85, 0.90, 0.95]

COARSE_2STO_BINS: list[tuple[str, float, float, bool]] = [
    ("[0.00, 0.02)", 0.00, 0.02, False),
    ("[0.02, 0.04)", 0.02, 0.04, False),
    ("[0.04, 0.06)", 0.04, 0.06, False),
    ("[0.06, 0.08)", 0.06, 0.08, False),
    ("[0.08, 0.10)", 0.08, 0.10, False),
    ("[0.10, 0.15)", 0.10, 0.15, False),
    ("[0.15, 0.25]", 0.15, 0.25, True),
]

FINE_2STO_BINS: list[tuple[str, float, float, bool]] = [
    (f"[{i * 0.01:.2f}, {(i + 1) * 0.01:.2f})", round(i * 0.01, 2), round((i + 1) * 0.01, 2), False)
    for i in range(12)
]

A4_CONTRAST_BINS: list[tuple[str, float, float, bool]] = [
    ("[0.00, 0.02)", 0.00, 0.02, False),
    ("[0.02, 0.04)", 0.02, 0.04, False),
    ("[0.04, 0.06)", 0.04, 0.06, False),
    ("[0.06, 0.08)", 0.06, 0.08, False),
    ("[0.08, 0.10)", 0.08, 0.10, False),
    ("[0.10, 0.25]", 0.10, 0.25, True),
]

SMOOTH_BUCKETS: list[tuple[str, int, int]] = [
    ("<12", 0, 12),
    ("[12, 16)", 12, 16),
    ("[16, 20)", 16, 20),
    ("[20, 25)", 20, 25),
    (">=25", 25, 10_000),
]

PARENT_ORDER = ("Parent_A_fund", "Parent_B_flow_evt_bench", "Parent_C_intraday")

REFERENCE_PACKAGES: list[tuple[str, dict[str, float]]] = [
    ("b9279fc_allstock", B9279FC_PACKAGE),
    (
        "arena6_recommended",
        ARENA6_RECOMMENDED_PACKAGE,
    ),
    (
        "csi800_to08_ac80",
        {
            "min_rank_ic_5d": 0.009,
            "min_rank_ic_ir_5d": 0.22,
            "min_margin_bps": 15.0,
            "max_two_sided_turnover": 0.08,
            "min_rank_autocorr_1d": 0.80,
        },
    ),
    (
        "csi800_ic08_m15_to08_ac85",
        {
            "min_rank_ic_5d": 0.008,
            "min_rank_ic_ir_5d": 0.22,
            "min_margin_bps": 15.0,
            "max_two_sided_turnover": 0.08,
            "min_rank_autocorr_1d": 0.85,
        },
    ),
    (
        "csi800_ic09_m18_to10_ac85",
        {
            "min_rank_ic_5d": 0.009,
            "min_rank_ic_ir_5d": 0.22,
            "min_margin_bps": 18.0,
            "max_two_sided_turnover": 0.10,
            "min_rank_autocorr_1d": 0.85,
        },
    ),
    (
        "csi800_ic08_m18_to08_ac85",
        {
            "min_rank_ic_5d": 0.008,
            "min_rank_ic_ir_5d": 0.22,
            "min_margin_bps": 18.0,
            "max_two_sided_turnover": 0.08,
            "min_rank_autocorr_1d": 0.85,
        },
    ),
    (
        "csi800_ic10_m18_to08_ac85",
        {
            "min_rank_ic_5d": 0.010,
            "min_rank_ic_ir_5d": 0.22,
            "min_margin_bps": 18.0,
            "max_two_sided_turnover": 0.08,
            "min_rank_autocorr_1d": 0.85,
        },
    ),
    (
        "csi800_ic12_icir25_m18_to08_ac90",
        {
            "min_rank_ic_5d": 0.012,
            "min_rank_ic_ir_5d": 0.25,
            "min_margin_bps": 18.0,
            "max_two_sided_turnover": 0.08,
            "min_rank_autocorr_1d": 0.90,
        },
    ),
    (
        "csi800_ic15_icir30_m20_to10_ac90",
        {
            "min_rank_ic_5d": 0.015,
            "min_rank_ic_ir_5d": 0.30,
            "min_margin_bps": 20.0,
            "max_two_sided_turnover": 0.10,
            "min_rank_autocorr_1d": 0.90,
        },
    ),
    (
        "csi800_ic18_icir35_m20_to08_ac95",
        {
            "min_rank_ic_5d": 0.018,
            "min_rank_ic_ir_5d": 0.35,
            "min_margin_bps": 20.0,
            "max_two_sided_turnover": 0.08,
            "min_rank_autocorr_1d": 0.95,
        },
    ),
]


def safe_mean(vals: list[float], ndigits: int = 4) -> float | None:
    return round(mean(vals), ndigits) if vals else None


def safe_median(vals: list[float], ndigits: int = 4) -> float | None:
    return round(median(vals), ndigits) if vals else None


def safe_pct(vals: list[float], q: float, ndigits: int = 4) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(q * (len(s) - 1))))
    return round(s[idx], ndigits)


def contains_forbidden_keys(obj: Any, forbidden: tuple[str, ...] = ("eval", "evals")) -> bool:
    """Recursively return True if any dict key matches any name in `forbidden`."""
    bad = set(forbidden)
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in bad or contains_forbidden_keys(v, forbidden):
                return True
        return False
    if isinstance(obj, list):
        return any(contains_forbidden_keys(item, forbidden) for item in obj)
    return False


def assert_study24_seg2_locked(study_payload: dict[str, Any]) -> dict[str, Any]:
    """Verify Study 24 Segment 2 remains strictly LOCKED."""
    study = study_payload.get("study") or {}
    if int(study.get("id", -1)) != STUDY24_ID:
        raise ValueError(f"Expected study id {STUDY24_ID}, got {study.get('id')!r}")
    if int(study.get("current_segment_seq", -1)) != 1:
        raise ValueError(f"Study {STUDY24_ID} current_segment_seq != 1: {study.get('current_segment_seq')!r}")
    segs = study.get("segments") or []
    seg2_list = [s for s in segs if int(s.get("seq", -1)) == 2]
    if len(seg2_list) != 1:
        raise ValueError(f"Study {STUDY24_ID} missing unique segment 2 entry")
    if seg2_list[0].get("unlocked_at") is not None:
        raise ValueError(f"Study {STUDY24_ID} Segment 2 is UNLOCKED: {seg2_list[0].get('unlocked_at')!r}")
    return {
        "study_id": STUDY24_ID,
        "current_segment_seq": 1,
        "seg2_unlocked_at": None,
        "seg2_locked": True,
        "total_factor_count": study_payload.get("total_factor_count"),
        "evaluated_expr_count": study_payload.get("evaluated_expr_count"),
        "active_task_counts": study_payload.get("active_task_counts"),
    }


def _factor_obj(item: dict[str, Any]) -> dict[str, Any]:
    return item.get("factor", item)


def _metric_obj(item: dict[str, Any]) -> dict[str, Any]:
    # Kept strictly for offline reads of untracked raw dumps; output dicts never copy this key.
    return item.get("eval") or {}


def assert_no_arena1_contamination(items: list[dict[str, Any]]) -> None:
    """Reject any factor belonging to Arena 1, beyond 2024-12-31, or outside 000906.SH."""
    for item in items:
        f = _factor_obj(item)
        fid = f.get("id")
        arena_ids = item.get("arena_ids")
        if arena_ids is None:
            arena_ids = f.get("arena_ids") or []
        if 1 in arena_ids:
            raise ValueError(f"Blind guard violation: factor {fid} contains Arena 1 in arena_ids={arena_ids}")
        ded = f.get("discovery_end_date")
        if ded != "2024-12-31":
            raise ValueError(f"Watermark violation: factor {fid} has discovery_end_date={ded!r}")
        univ = _metric_obj(item).get("universe")
        if univ != "000906.SH":
            raise ValueError(f"Universe violation: factor {fid} has universe={univ!r}")


def _run_readonly_cli_json(args: list[str], retries: int = 3) -> Any:
    """Execute a strictly read-only qsuite CLI command (never `factor show` or compute)."""
    if len(args) >= 2 and args[0] == "factor" and args[1] == "show":
        raise RuntimeError("Forbidden CLI call: `qsuite factor show` is banned in Offline-13")
    full = [*args, "--json"] if "--json" not in args else list(args)
    last_err = ""
    for attempt in range(retries):
        proc = subprocess.run(["qsuite", *full], check=False, capture_output=True, text=True)
        if proc.returncode == 0:
            return json.loads(proc.stdout)
        last_err = (proc.stdout + "\n" + proc.stderr).strip()
        if attempt + 1 < retries:
            time.sleep(0.5 * (2**attempt))
    raise RuntimeError(f"qsuite {' '.join(full)} failed after {retries} attempts: {last_err}")


def fetch_arena5_readonly(raw_dump_path: Path) -> dict[str, Any]:
    """Pull Arena 5 Wave 1 read-only snapshot and save to untracked `scratch/`."""
    version = _run_readonly_cli_json(["version"])
    capabilities = _run_readonly_cli_json(["capabilities"])
    study24_pre = _run_readonly_cli_json(["study", "show", str(STUDY24_ID)])
    assert_study24_seg2_locked(study24_pre)

    arena5_show = _run_readonly_cli_json(["mining-arena", "show", str(ARENA5_ID)])

    factors: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = _run_readonly_cli_json(
            ["factor", "list", "--arena", str(ARENA5_ID), "--limit", "200", "--offset", str(offset)]
        )
        batch = page.get("items") or []
        factors.extend(batch)
        if len(batch) < 200 or len(factors) >= int(page.get("total") or 0):
            break
        offset += 200

    assert_no_arena1_contamination(factors)

    rejections: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = _run_readonly_cli_json(
            ["mining-arena", "rejections", str(ARENA5_ID), "--limit", "200", "--offset", str(offset)]
        )
        batch = page.get("items") or []
        rejections.extend(batch)
        if len(batch) < 200 or len(rejections) >= int(page.get("total") or 0):
            break
        offset += 200

    proposals = [
        _run_readonly_cli_json(["llm-mine", "show", str(pid)])
        for pid in PROPOSAL_IDS
    ]

    study24_post = _run_readonly_cli_json(["study", "show", str(STUDY24_ID)])
    assert_study24_seg2_locked(study24_post)

    # Store only cn_a builtin field names from capabilities (keeps raw dump compact)
    cn_a_fields_by_group: dict[str, list[str]] = defaultdict(list)
    for field in (capabilities.get("factor_dsl") or {}).get("builtin_fields") or []:
        if "cn_a" in (field.get("markets") or []):
            cn_a_fields_by_group[str(field["field_group"])].append(str(field["name"]))

    payload = {
        "fetched_at": datetime.now(UTC).isoformat(),
        "version": version,
        "cn_a_fields_by_group": {g: sorted(v) for g, v in sorted(cn_a_fields_by_group.items())},
        "study24_pre": study24_pre,
        "study24_post": study24_post,
        "arena5_show": arena5_show,
        "proposals": proposals,
        "factors": factors,
        "rejections": rejections,
    }
    raw_dump_path.parent.mkdir(parents=True, exist_ok=True)
    raw_dump_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return payload


def is_auto_negated(expr_toml: str) -> bool:
    return bool(re.search(r'output\s*=\s*["\']-\(', expr_toml or ""))


def classify_parent_leg(field_groups: list[str]) -> str:
    gs = set(field_groups or [])
    has_id = "intraday" in gs
    has_fin = "fundamental" in gs
    if has_id and has_fin:
        return "MIXED_fund_and_id"
    if has_id:
        return "Parent_C_intraday"
    if has_fin:
        return "Parent_A_fund"
    return "Parent_B_flow_evt_bench"


def classify_parent_expr(expr_toml: str) -> str:
    expr = expr_toml or ""
    has_id = bool(re.search(r"\bid_[a-z0-9_]+\b", expr))
    has_fin = bool(re.search(r"\bfin_[a-z0-9_]+\b", expr))
    if has_id and has_fin:
        return "MIXED_fund_and_id"
    if has_id:
        return "Parent_C_intraday"
    if has_fin:
        return "Parent_A_fund"
    return "Parent_B_flow_evt_bench"


def attribute_route(item: dict[str, Any]) -> int:
    """Attribute an Arena 5 Wave 1 factor to proposal 60..67 deterministically.

    Parent disjointness (A=60..62, B=63..65, C=66..67) is exact by `field_groups`;
    intra-parent route uses AST/field-group signatures (verified to 4/4 exact Acc closure).
    """
    f = _factor_obj(item)
    s = set(f.get("field_groups") or [])
    expr = f.get("expr_toml") or ""
    txt = (expr + " " + (f.get("name") or "") + " " + (f.get("description") or "")).lower()

    if "intraday" in s:
        s66 = 0
        s67 = 0
        if "id_smart_vwap_ratio" in expr or "vwap" in txt or "execution" in txt:
            s66 += 5
        if (
            "id_down_vol_share" in expr
            or "id_up_vol_share" in expr
            or "id_skew" in expr
            or "downside" in txt
            or "asymm" in txt
            or "path" in txt
        ):
            s67 += 5
        return 66 if s66 >= s67 else 67

    if "fundamental" in s:
        if (
            "event" in s
            or re.search(r"evt_(?:forecast|express)", expr)
            or "fin_revenue_yoy" in expr
            or "fin_roe" in expr
        ):
            return 62
        if (
            "fin_gross_margin" in expr
            or "fin_op_profit" in expr
            or "fin_cur_assets" in expr
            or "fin_revenue_ttm" in expr
            or "working" in txt
            or "margin" in txt
        ):
            if (
                "fin_money_cap" in expr
                and "fin_ocf_ttm" in expr
                and "fin_gross_margin" not in expr
                and "fin_revenue_ttm" not in expr
            ):
                return 60
            return 61
        return 60

    if "event" in s:
        return 65
    if "benchmark" in s:
        return 64
    if re.search(r"\bdv_(?:ratio|ttm)\b", expr) and "flow_margin" not in s:
        return 65
    if re.search(r"ts_max\(\s*close|high.*prox|rel.*high|chip", txt):
        return 64
    if "flow_margin" in s:
        return 63
    return 64


def extract_smooth_window(expr_toml: str) -> int | None:
    expr = expr_toml or ""
    m = re.search(r"^\s*smooth\s*=\s*(\d+)\s*$", expr, re.MULTILINE)
    if m:
        return int(m.group(1))
    ms = re.findall(r"ts_decay_linear\([^,]+,\s*(\d+)\s*\)", expr)
    if ms:
        return int(ms[-1])
    return None


def detect_csi800_motifs(expr_toml: str) -> list[str]:
    e = expr_toml or ""
    m: list[str] = []
    if "cs_ind_neutralize_industry(" in e:
        m.append("cs_ind_neutralize_industry")
    if "cs_ind_neutralize_sector(" in e:
        m.append("cs_ind_neutralize_sector")
    if "ts_decay_linear(" in e:
        m.append("ts_decay_linear")
    if re.search(r"output\s*=\s*['\"]ts_decay_linear\(", e):
        m.append("terminal_ts_decay_linear")
    if re.search(r"output\s*=\s*['\"]ts_mean\(", e):
        m.append("terminal_ts_mean")
    if "ts_regbeta_if(" in e:
        m.append("ts_regbeta_if")
    if "ts_regbeta_if(" in e and re.search(r"sub\([^)]*mul\(\s*0\.\d+\s*,\s*mul\(", e):
        m.append("partial_regbeta_matched")
    if "log1p(id_vol)" in e or (re.search(r"ts_std\([^)]*id_vol", e) and "safe_div(" in e):
        m.append("vov_id_vol_denom")
    if "min(" in e:
        m.append("conjunctive_min")
    if "sqrt(mul(" in e:
        m.append("geom_mean_sqrt_mul")
    if "where(" in e:
        m.append("conditional_where")
    if "log1p(" in e:
        m.append("log1p_compression")
    if "clip(" in e:
        m.append("clip_tail_control")
    if re.search(r"safe_div\([^)]*,\s*add\(\s*1\b", e):
        m.append("soft_rational_squash")
    if re.search(r"\b(?:dv_ratio|dv_ttm)\b", e):
        m.append("dividend_yield")
    if re.search(r"\b(?:ps_ttm|pb|pe_ttm)\b", e):
        m.append("valuation_multiples")
    if re.search(r"\bfin_ocf_ttm\b", e):
        m.append("fin_ocf_cashflow")
    if re.search(r"\bfin_money_cap\b", e) and re.search(r"\bfin_cur_liab\b", e):
        m.append("cash_debt_shield")
    if re.search(r"\bfin_gross_margin\b", e):
        m.append("fin_gross_margin")
    if re.search(r"\bevt_float_ratio_30d\b", e):
        m.append("evt_float_ratio_30d")
    if re.search(r"\bevt_float_ratio_90d\b", e):
        m.append("evt_float_ratio_90d")
    if re.search(r"\bevt_holder_net_ratio_60d\b", e):
        m.append("evt_holder_net_ratio_60d")
    if re.search(r"\bevt_holder_num_chg\b", e):
        m.append("evt_holder_num_chg")
    if re.search(r"\bevt_pledge_ratio\b", e):
        m.append("evt_pledge_ratio")
    if re.search(r"\bevt_repurchase_amount_90d\b", e):
        m.append("evt_repurchase_amount_90d")
    if re.search(r"\bevt_forecast|\bevt_express", e):
        m.append("evt_pead_surprise")
    if re.search(r"\bmf_(?:buy|sell)_(?:elg|lg)|mf_main_net", e):
        m.append("mf_elg_lg_flow")
    if re.search(r"\bmargin_balance|\bmargin_buy|\bshort_balance", e):
        m.append("margin_short")
    if re.search(r"\bbench_close\b", e):
        m.append("bench_close_anchor")
    if re.search(r"\bid_smart_vwap_ratio\b", e):
        m.append("id_smart_vwap_ratio")
    if re.search(r"\bid_smart_q_vwap_ratio\b", e):
        m.append("id_smart_q_vwap_ratio")
    if re.search(r"\bid_down_vol_share\b", e):
        m.append("id_down_vol_share")
    if re.search(r"\bid_path_efficiency\b", e):
        m.append("id_path_efficiency")
    if re.search(r"\bid_ret_last30m\b", e):
        m.append("id_ret_last30m")
    if re.search(r"\bid_ret_first30m\b", e):
        m.append("id_ret_first30m")
    if re.search(r"\bid_corr_ret_vol\b", e):
        m.append("id_corr_ret_vol")
    if re.search(r"(?:neg|safe_div\([^,]+,\s*)[^)]*turnover_rate", e):
        m.append("neg_or_inv_turnover_rate")
    if re.search(r"mul\([^)]*(?:turnover_rate|amount)", e):
        m.append("mul_amount_or_turnover")
    if re.search(r"ts_ret\(\s*(?:ps_ttm|pb|pe_ttm|close|vwap)", e):
        m.append("ts_ret_repricing")
    if re.search(r"safe_div\(\s*sub\(\s*close\s*,\s*vwap\s*\)\s*,\s*vwap\s*\)", e):
        m.append("close_vwap_premium")
    return m


def _gem_flags(m: dict[str, Any]) -> dict[str, bool]:
    ir = float(m.get("ir") if m.get("ir") is not None else -999.0)
    fit = float(m.get("fitness") if m.get("fitness") is not None else -999.0)
    mono = float(m.get("monotonicity") if m.get("monotonicity") is not None else -999.0)
    t5 = float(m.get("top5_ann_excess_5d") if m.get("top5_ann_excess_5d") is not None else -999.0)
    cvol = float(m.get("corr_vol") if m.get("corr_vol") is not None else 999.0)
    cal = float(m.get("calmar") if m.get("calmar") is not None else -999.0)
    return {
        "G1_ir80_t5_4_vol28": ir >= 0.80 and t5 >= 0.04 and abs(cvol) <= 0.28,
        "G2_ir80_t5_5_vol28": ir >= 0.80 and t5 >= 0.05 and abs(cvol) <= 0.28,
        "G3_ir80_t5_4_vol28_cal50": ir >= 0.80 and t5 >= 0.04 and abs(cvol) <= 0.28 and cal >= 0.50,
        "G7_ir80_fit30_mono60": ir >= 0.80 and fit >= 0.30 and mono >= 0.60,
    }


def _passes_5d_pkg(m: dict[str, Any], pkg: dict[str, float]) -> bool:
    return (
        float(m.get("rank_ic_5d") if m.get("rank_ic_5d") is not None else -999.0) >= pkg["min_rank_ic_5d"]
        and float(m.get("rank_ic_ir_5d") if m.get("rank_ic_ir_5d") is not None else -999.0) >= pkg["min_rank_ic_ir_5d"]
        and float(m.get("margin_bps") if m.get("margin_bps") is not None else -999.0) >= pkg["min_margin_bps"]
        and float(m.get("two_sided_turnover") if m.get("two_sided_turnover") is not None else 999.0)
        <= pkg["max_two_sided_turnover"]
        and float(m.get("rank_autocorr_1d") if m.get("rank_autocorr_1d") is not None else -999.0)
        >= pkg["min_rank_autocorr_1d"]
    )


def _passes_std_quality(m: dict[str, Any]) -> bool:
    return (
        float(m.get("ir") if m.get("ir") is not None else -999.0) >= STD_ARENA_QUALITY_GATES["min_ir"]
        and float(m.get("fitness") if m.get("fitness") is not None else -999.0)
        >= STD_ARENA_QUALITY_GATES["min_fitness"]
        and float(m.get("monotonicity") if m.get("monotonicity") is not None else -999.0)
        >= STD_ARENA_QUALITY_GATES["min_monotonicity"]
        and float(m.get("coverage") if m.get("coverage") is not None else 0.0)
        >= STD_ARENA_QUALITY_GATES["min_coverage"]
    )


def compute_1d_failure_funnel(items: list[dict[str, Any]], rejections: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(items)
    rej_items = [x for x in items if _factor_obj(x).get("status") == "rejected"]
    n_rej = len(rej_items)
    n_acc = n - n_rej

    def _cnt(pred: Any) -> dict[str, Any]:
        c_all = sum(1 for x in items if pred(_metric_obj(x), _factor_obj(x)))
        c_rej = sum(1 for x in rej_items if pred(_metric_obj(x), _factor_obj(x)))
        return {
            "all": c_all,
            "all_pct": round(100.0 * c_all / n, 2) if n else 0.0,
            "rejected": c_rej,
            "rejected_pct": round(100.0 * c_rej / n_rej, 2) if n_rej else 0.0,
        }

    gate_checks = {
        "rank_ic_1d_lt_0015": _cnt(lambda m, f: float(m.get("rank_ic_1d", -9.0)) < 0.015),
        "abs_rank_ic_1d_lt_0015": _cnt(lambda m, f: abs(float(m.get("rank_ic_1d", 0.0))) < 0.015),
        "rank_ic_1d_lt_0": _cnt(lambda m, f: float(m.get("rank_ic_1d", 0.0)) < 0.0),
        "ir_lt_080": _cnt(lambda m, f: float(m.get("ir", -9.0)) < 0.80),
        "ir_lt_0_neg_ir": _cnt(lambda m, f: float(m.get("ir", 0.0)) < 0.0),
        "fitness_lt_030": _cnt(lambda m, f: float(m.get("fitness", -9.0)) < 0.30),
        "margin_bps_lt_15": _cnt(lambda m, f: float(m.get("margin_bps", -999.0)) < 15.0),
        "two_sided_turnover_gt_025": _cnt(lambda m, f: float(m.get("two_sided_turnover", 9.0)) > 0.25),
        "rank_autocorr_1d_lt_080": _cnt(lambda m, f: float(m.get("rank_autocorr_1d", 0.0)) < 0.80),
        "coverage_lt_050": _cnt(lambda m, f: float(m.get("coverage", 0.0)) < 0.50),
        "monotonicity_lt_060": _cnt(lambda m, f: float(m.get("monotonicity", -9.0)) < 0.60),
        "monotonicity_lt_070": _cnt(lambda m, f: float(m.get("monotonicity", -9.0)) < 0.70),
        "status_note_corr_dedup": _cnt(lambda m, f: bool(f.get("status_note") and "dup" in str(f["status_note"]))),
        "auto_flip_neg_expr": _cnt(lambda m, f: is_auto_negated(str(f.get("expr_toml") or ""))),
    }

    ir80 = [x for x in items if float(_metric_obj(x).get("ir", -9.0)) >= 0.80]
    ic1_pass = [x for x in items if float(_metric_obj(x).get("rank_ic_1d", -9.0)) >= 0.015]
    ir80_breakdown = {
        "total": len(ir80),
        "pass_rank_ic_1d_ge_0015": sum(1 for x in ir80 if float(_metric_obj(x).get("rank_ic_1d", -9.0)) >= 0.015),
        "killed_by_rank_ic_1d_only_cnt": sum(
            1
            for x in ir80
            if float(_metric_obj(x).get("rank_ic_1d", -9.0)) < 0.015
            and float(_metric_obj(x).get("margin_bps", -999.0)) >= 15.0
            and float(_metric_obj(x).get("fitness", -9.0)) >= 0.30
            and float(_metric_obj(x).get("rank_autocorr_1d", 0.0)) >= 0.80
            and float(_metric_obj(x).get("monotonicity", -9.0)) >= 0.60
            and float(_metric_obj(x).get("coverage", 0.0)) >= 0.50
        ),
        "pass_margin_bps_ge_15": sum(1 for x in ir80 if float(_metric_obj(x).get("margin_bps", -999.0)) >= 15.0),
        "pass_fitness_ge_030": sum(1 for x in ir80 if float(_metric_obj(x).get("fitness", -9.0)) >= 0.30),
        "pass_ac1d_ge_080": sum(1 for x in ir80 if float(_metric_obj(x).get("rank_autocorr_1d", 0.0)) >= 0.80),
        "pass_2sto_le_025": sum(1 for x in ir80 if float(_metric_obj(x).get("two_sided_turnover", 9.0)) <= 0.25),
        "status_note_dup": sum(1 for x in ir80 if bool(_factor_obj(x).get("status_note"))),
        "pass_rank_ic_5d_ge_0009": sum(1 for x in ir80 if float(_metric_obj(x).get("rank_ic_5d", -9.0)) >= 0.009),
        "pass_rank_ic_ir_5d_ge_022": sum(
            1 for x in ir80 if float(_metric_obj(x).get("rank_ic_ir_5d", -9.0)) >= 0.22
        ),
    }

    ic1_pass_breakdown = {
        "total": len(ic1_pass),
        "accepted": sum(1 for x in ic1_pass if _factor_obj(x).get("status") == "accepted"),
        "failed_ir_lt_080": sum(1 for x in ic1_pass if float(_metric_obj(x).get("ir", -9.0)) < 0.80),
        "failed_ir_pct": round(
            100.0
            * sum(1 for x in ic1_pass if float(_metric_obj(x).get("ir", -9.0)) < 0.80)
            / max(len(ic1_pass), 1),
            2,
        ),
    }

    rej_reasons = Counter(str(r.get("reason") or "") for r in rejections)
    rej_failures: Counter[str] = Counter()
    corr_conflicts: Counter[int] = Counter()
    for r in rejections:
        sj = r.get("summary_json")
        if not sj:
            continue
        parsed = json.loads(sj) if isinstance(sj, str) else sj
        for fl in parsed.get("failures") or []:
            rej_failures[str(fl)] += 1
        if r.get("reason") == "too_correlated" and parsed.get("conflict_id") is not None:
            corr_conflicts[int(parsed["conflict_id"])] += 1

    return {
        "factor_total": n,
        "accepted_total": n_acc,
        "rejected_total": n_rej,
        "gate_checks": gate_checks,
        "ir_ge_080_breakdown": ir80_breakdown,
        "rank_ic_1d_ge_0015_breakdown": ic1_pass_breakdown,
        "arena_rejections": {
            "total": len(rejections),
            "by_reason": dict(rej_reasons.most_common()),
            "summary_failure_counts": dict(rej_failures.most_common()),
            "too_correlated_by_conflict_id": {str(k): v for k, v in sorted(corr_conflicts.items())},
        },
    }


def compute_margin_bps_gap(items: list[dict[str, Any]]) -> dict[str, Any]:
    ir_bands: dict[str, Any] = {}
    for label, lo, hi in [
        ("neg_ir_lt_0", -999.0, 0.0),
        ("mid_ir_0_to_080", 0.0, 0.80),
        ("hi_ir_ge_080", 0.80, 999.0),
    ]:
        sub = [x for x in items if lo <= float(_metric_obj(x).get("ir", -999.0)) < hi]
        mb = [float(_metric_obj(x).get("margin_bps", 0.0)) for x in sub]
        ic5 = [float(_metric_obj(x).get("rank_ic_5d", 0.0)) for x in sub]
        icir5 = [float(_metric_obj(x).get("rank_ic_ir_5d", 0.0)) for x in sub]
        to = [float(_metric_obj(x).get("two_sided_turnover", 0.0)) for x in sub]
        t5 = [float(_metric_obj(x).get("top5_ann_excess_5d", 0.0)) for x in sub]
        ir_bands[label] = {
            "n": len(sub),
            "mbps_min": round(min(mb), 3) if mb else None,
            "mbps_p50": safe_median(mb, 3),
            "mbps_p95": safe_pct(mb, 0.95, 3),
            "mbps_max": round(max(mb), 3) if mb else None,
            "mbps_gt_0_count": sum(1 for v in mb if v > 0.0),
            "ic5_p10": safe_pct(ic5, 0.10, 4),
            "ic5_p50": safe_median(ic5, 4),
            "ic5_max": round(max(ic5), 4) if ic5 else None,
            "icir5_p10": safe_pct(icir5, 0.10, 3),
            "icir5_p50": safe_median(icir5, 3),
            "icir5_max": round(max(icir5), 3) if icir5 else None,
            "two_sided_turnover_p50": safe_median(to, 4),
            "two_sided_turnover_p90": safe_pct(to, 0.90, 4),
            "top5_5d_p50": safe_median(t5, 4),
        }

    cumulative_thresholds: list[dict[str, Any]] = []
    for thr in (0.0, 0.20, 0.40, 0.50, 0.60, 0.80):
        sub = [x for x in items if float(_metric_obj(x).get("ir", -999.0)) < thr]
        mb = [float(_metric_obj(x).get("margin_bps", 0.0)) for x in sub]
        cumulative_thresholds.append(
            {
                "ir_lt": thr,
                "n": len(sub),
                "max_margin_bps": round(max(mb), 3) if mb else None,
                "mbps_ge_15": sum(1 for v in mb if v >= 15.0),
                "mbps_ge_18": sum(1 for v in mb if v >= 18.0),
                "mbps_ge_20": sum(1 for v in mb if v >= 20.0),
                "mbps_ge_25": sum(1 for v in mb if v >= 25.0),
            }
        )

    gem_profiles: dict[str, Any] = {}
    for gname in ("G1_ir80_t5_4_vol28", "G2_ir80_t5_5_vol28", "G3_ir80_t5_4_vol28_cal50", "G7_ir80_fit30_mono60"):
        sub = [x for x in items if _gem_flags(_metric_obj(x))[gname]]
        if not sub:
            gem_profiles[gname] = {"n": 0}
            continue
        ic5 = [float(_metric_obj(x)["rank_ic_5d"]) for x in sub]
        icir5 = [float(_metric_obj(x)["rank_ic_ir_5d"]) for x in sub]
        mb = [float(_metric_obj(x)["margin_bps"]) for x in sub]
        to = [float(_metric_obj(x)["two_sided_turnover"]) for x in sub]
        ac = [float(_metric_obj(x)["rank_autocorr_1d"]) for x in sub]
        gem_profiles[gname] = {
            "n": len(sub),
            "ic5_min": round(min(ic5), 4),
            "ic5_p10": safe_pct(ic5, 0.10, 4),
            "ic5_p50": safe_median(ic5, 4),
            "icir5_min": round(min(icir5), 3),
            "icir5_p10": safe_pct(icir5, 0.10, 3),
            "icir5_p50": safe_median(icir5, 3),
            "mbps_min": round(min(mb), 2),
            "mbps_p10": safe_pct(mb, 0.10, 2),
            "mbps_p50": safe_median(mb, 2),
            "max_2sto": round(max(to), 4),
            "min_ac1d": round(min(ac), 4),
        }

    return {
        "ir_bands": ir_bands,
        "cumulative_ir_upper_bounds": cumulative_thresholds,
        "gem_tier_profiles": gem_profiles,
    }


def evaluate_5d_package(items: list[dict[str, Any]], pkg: dict[str, float]) -> dict[str, Any]:
    neg_total = sum(1 for x in items if float(_metric_obj(x).get("ir", 0.0)) < 0.0)
    passed_5d = [x for x in items if _passes_5d_pkg(_metric_obj(x), pkg)]
    passed_full = [x for x in passed_5d if _passes_std_quality(_metric_obj(x))]
    passed_ids = {int(_factor_obj(x)["id"]) for x in passed_5d}
    neg_leaks = sum(1 for x in passed_5d if float(_metric_obj(x).get("ir", 0.0)) < 0.0)
    ir_lt05 = sum(1 for x in passed_5d if float(_metric_obj(x).get("ir", 0.0)) < 0.50)

    recalls: dict[str, dict[str, Any]] = {}
    for gname in ("G1_ir80_t5_4_vol28", "G2_ir80_t5_5_vol28", "G3_ir80_t5_4_vol28_cal50", "G7_ir80_fit30_mono60"):
        g_ids = {int(_factor_obj(x)["id"]) for x in items if _gem_flags(_metric_obj(x))[gname]}
        hits = len(g_ids & passed_ids)
        recalls[gname] = {
            "hits": hits,
            "total": len(g_ids),
            "recall_pct": round(100.0 * hits / len(g_ids), 2) if g_ids else 0.0,
        }

    parent_full = Counter(classify_parent_leg(_factor_obj(x).get("field_groups") or []) for x in passed_full)
    return {
        "package": dict(pkg),
        "n5_only": len(passed_5d),
        "n_with_std_quality": len(passed_full),
        "neg_ir_leaks": neg_leaks,
        "neg_ir_interception_pct": round(100.0 * (1.0 - neg_leaks / neg_total), 2) if neg_total else 100.0,
        "ir_lt_050_count": ir_lt05,
        "max_2sto_among_n5": round(max(float(_metric_obj(x)["two_sided_turnover"]) for x in passed_5d), 4)
        if passed_5d
        else None,
        "min_ac1d_among_n5": round(min(float(_metric_obj(x)["rank_autocorr_1d"]) for x in passed_5d), 4)
        if passed_5d
        else None,
        "median_ir_n5": safe_median([float(_metric_obj(x)["ir"]) for x in passed_5d], 4),
        "gem_recalls": recalls,
        "parent_breakdown_with_std_quality": {p: int(parent_full.get(p, 0)) for p in PARENT_ORDER},
    }


def _compute_plateau_stability(items: list[dict[str, Any]], pkg: dict[str, float]) -> dict[str, Any]:
    dims = [
        ("min_rank_ic_5d", GRID_IC5),
        ("min_rank_ic_ir_5d", GRID_ICIR5),
        ("min_margin_bps", GRID_MBPS),
        ("max_two_sided_turnover", GRID_TO),
        ("min_rank_autocorr_1d", GRID_AC),
    ]
    if not all(pkg[k] in grid for k, grid in dims):
        return {"available": False}
    nbr_results: list[dict[str, Any]] = []
    for key, grid in dims:
        idx = grid.index(pkg[key])
        for delta in (-1, 1):
            j = idx + delta
            if 0 <= j < len(grid):
                p2 = dict(pkg)
                p2[key] = grid[j]
                res = evaluate_5d_package(items, p2)
                nbr_results.append(
                    {
                        "perturbed_dim": key,
                        "value": grid[j],
                        "neg_ir_leaks": res["neg_ir_leaks"],
                        "n5_only": res["n5_only"],
                        "n_with_std_quality": res["n_with_std_quality"],
                        "g1_hits": res["gem_recalls"]["G1_ir80_t5_4_vol28"]["hits"],
                        "g2_hits": res["gem_recalls"]["G2_ir80_t5_5_vol28"]["hits"],
                        "g7_hits": res["gem_recalls"]["G7_ir80_fit30_mono60"]["hits"],
                    }
                )
    return {
        "available": True,
        "neighbor_count": len(nbr_results),
        "max_neg_ir_leaks": max(r["neg_ir_leaks"] for r in nbr_results),
        "g1_hits_range": [min(r["g1_hits"] for r in nbr_results), max(r["g1_hits"] for r in nbr_results)],
        "g2_hits_range": [min(r["g2_hits"] for r in nbr_results), max(r["g2_hits"] for r in nbr_results)],
        "g7_hits_range": [min(r["g7_hits"] for r in nbr_results), max(r["g7_hits"] for r in nbr_results)],
        "n_with_std_quality_range": [
            min(r["n_with_std_quality"] for r in nbr_results),
            max(r["n_with_std_quality"] for r in nbr_results),
        ],
        "neighbors": nbr_results,
    }


def sweep_5d_grid_and_plateau(items: list[dict[str, Any]]) -> dict[str, Any]:
    ref_table: list[dict[str, Any]] = []
    for name, pkg in REFERENCE_PACKAGES:
        res = evaluate_5d_package(items, pkg)
        res["name"] = name
        res["plateau_1step"] = _compute_plateau_stability(items, pkg)
        ref_table.append(res)

    b9_pass = [x for x in items if _passes_5d_pkg(_metric_obj(x), B9279FC_PACKAGE)]
    b9_by_to = {
        f"gt_{thr:.2f}": sum(1 for x in b9_pass if float(_metric_obj(x)["two_sided_turnover"]) > thr)
        for thr in (0.04, 0.05, 0.06, 0.08, 0.10)
    }

    # Sparse coarse grid check confirming 100% neg-IR interception whenever margin_bps >= 15.0
    zero_leak_grid_cells = 0
    total_grid_cells = 0
    for ic5 in (0.008, 0.009, 0.010, 0.012, 0.015):
        for icir5 in (0.20, 0.22, 0.25, 0.30):
            for mbps in (10.0, 15.0, 18.0, 20.0):
                for to_max in (0.08, 0.10, 0.15, 0.25):
                    for ac in (0.80, 0.85, 0.90):
                        total_grid_cells += 1
                        pkg = {
                            "min_rank_ic_5d": ic5,
                            "min_rank_ic_ir_5d": icir5,
                            "min_margin_bps": mbps,
                            "max_two_sided_turnover": to_max,
                            "min_rank_autocorr_1d": ac,
                        }
                        if all(
                            float(_metric_obj(x).get("ir", 0.0)) >= 0.0
                            for x in items
                            if _passes_5d_pkg(_metric_obj(x), pkg)
                        ):
                            zero_leak_grid_cells += 1

    return {
        "b9279fc_benchmark": evaluate_5d_package(items, B9279FC_PACKAGE),
        "b9279fc_pass_2sto_tail": b9_by_to,
        "recommended_arena6_package": ARENA6_RECOMMENDED_PACKAGE,
        "recommended_arena6_metrics": evaluate_5d_package(items, ARENA6_RECOMMENDED_PACKAGE),
        "reference_packages": ref_table,
        "grid_summary": {
            "total_cells": total_grid_cells,
            "zero_neg_ir_leak_cells": zero_leak_grid_cells,
        },
    }


def _in_bin(val: float, lo: float, hi: float, inclusive_hi: bool) -> bool:
    return (lo <= val <= hi) if inclusive_hi else (lo <= val < hi)


def compute_turnover_curves(
    items: list[dict[str, Any]], arena4_compact: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    n_all = len(items)
    coarse_rows: list[dict[str, Any]] = []
    for label, lo, hi, inc in COARSE_2STO_BINS:
        sub = [x for x in items if _in_bin(float(_metric_obj(x)["two_sided_turnover"]), lo, hi, inc)]
        if not sub:
            coarse_rows.append({"bin": label, "n": 0})
            continue
        acc = sum(1 for x in sub if _factor_obj(x).get("status") == "accepted")
        ir8 = sum(1 for x in sub if float(_metric_obj(x)["ir"]) >= 0.80)
        neg = sum(1 for x in sub if float(_metric_obj(x)["ir"]) < 0.0)
        ic1 = sum(1 for x in sub if float(_metric_obj(x)["rank_ic_1d"]) >= 0.015)
        both1 = sum(
            1
            for x in sub
            if float(_metric_obj(x)["rank_ic_1d"]) >= 0.015 and float(_metric_obj(x)["ir"]) >= 0.80
        )
        y5d = sum(
            1
            for x in sub
            if _passes_5d_pkg(_metric_obj(x), ARENA6_RECOMMENDED_PACKAGE) and _passes_std_quality(_metric_obj(x))
        )
        g1 = sum(1 for x in sub if _gem_flags(_metric_obj(x))["G1_ir80_t5_4_vol28"])
        coarse_rows.append(
            {
                "bin": label,
                "n": len(sub),
                "share_pct": round(100.0 * len(sub) / n_all, 2) if n_all else 0.0,
                "accepted": acc,
                "ic1_ge_0015_pct": round(100.0 * ic1 / len(sub), 2),
                "ir_ge_080": ir8,
                "ir_ge_080_pct": round(100.0 * ir8 / len(sub), 2),
                "neg_ir_pct": round(100.0 * neg / len(sub), 2),
                "p_ic1_given_ir_pct": round(100.0 * both1 / ir8, 2) if ir8 else None,
                "arena6_5d_yield": y5d,
                "arena6_5d_yield_pct": round(100.0 * y5d / len(sub), 2),
                "g1_count": g1,
                "median_ir": safe_median([float(_metric_obj(x)["ir"]) for x in sub], 3),
                "median_margin_bps": safe_median([float(_metric_obj(x)["margin_bps"]) for x in sub], 1),
                "median_top5_5d": safe_median([float(_metric_obj(x)["top5_ann_excess_5d"]) for x in sub], 4),
                "median_corr_vol": safe_median([float(_metric_obj(x)["corr_vol"]) for x in sub], 3),
            }
        )

    fine_rows: list[dict[str, Any]] = []
    for label, lo, hi, inc in FINE_2STO_BINS:
        sub = [x for x in items if _in_bin(float(_metric_obj(x)["two_sided_turnover"]), lo, hi, inc)]
        if not sub:
            continue
        ir8 = sum(1 for x in sub if float(_metric_obj(x)["ir"]) >= 0.80)
        neg = sum(1 for x in sub if float(_metric_obj(x)["ir"]) < 0.0)
        fine_rows.append(
            {
                "bin": label,
                "n": len(sub),
                "ir_ge_080": ir8,
                "ir_ge_080_pct": round(100.0 * ir8 / len(sub), 2),
                "neg_ir_pct": round(100.0 * neg / len(sub), 2),
                "median_ir": safe_median([float(_metric_obj(x)["ir"]) for x in sub], 3),
                "median_margin_bps": safe_median([float(_metric_obj(x)["margin_bps"]) for x in sub], 1),
                "median_ic1": safe_median([float(_metric_obj(x)["rank_ic_1d"]) for x in sub], 4),
                "median_ic5": safe_median([float(_metric_obj(x)["rank_ic_5d"]) for x in sub], 4),
                "median_top5_5d": safe_median([float(_metric_obj(x)["top5_ann_excess_5d"]) for x in sub], 4),
            }
        )

    flow_items = [
        x
        for x in items
        if "flow_margin" in (_factor_obj(x).get("field_groups") or [])
        and "fundamental" not in (_factor_obj(x).get("field_groups") or [])
        and "intraday" not in (_factor_obj(x).get("field_groups") or [])
    ]
    flow_by_2sto: list[dict[str, Any]] = []
    for label, lo, hi, inc in [
        ("<0.04", 0.0, 0.04, False),
        ("[0.04, 0.06)", 0.04, 0.06, False),
        (">=0.06", 0.06, 2.0, True),
    ]:
        sub = [x for x in flow_items if _in_bin(float(_metric_obj(x)["two_sided_turnover"]), lo, hi, inc)]
        ir8 = sum(1 for x in sub if float(_metric_obj(x)["ir"]) >= 0.80)
        neg = sum(1 for x in sub if float(_metric_obj(x)["ir"]) < 0.0)
        g1 = sum(1 for x in sub if _gem_flags(_metric_obj(x))["G1_ir80_t5_4_vol28"])
        flow_by_2sto.append(
            {
                "band": label,
                "n": len(sub),
                "ir_ge_080": ir8,
                "ir_ge_080_pct": round(100.0 * ir8 / len(sub), 2) if sub else 0.0,
                "neg_ir_pct": round(100.0 * neg / len(sub), 2) if sub else 0.0,
                "g1_count": g1,
                "median_ir": safe_median([float(_metric_obj(x)["ir"]) for x in sub], 3),
                "median_top5_5d": safe_median([float(_metric_obj(x)["top5_ann_excess_5d"]) for x in sub], 4),
            }
        )

    ge_005_cnt = sum(1 for x in items if float(_metric_obj(x)["two_sided_turnover"]) >= 0.05)
    ge_006_sub = [x for x in items if float(_metric_obj(x)["two_sided_turnover"]) >= 0.06]
    contrast: dict[str, Any] | None = None
    if arena4_compact:
        def _summary_side(grp: list[dict[str, Any]], is_a4: bool) -> dict[str, Any]:
            def _val(rec: dict[str, Any], key: str) -> float | None:
                v = rec.get(key) if is_a4 else _metric_obj(rec).get(key)
                return float(v) if v is not None else None

            irs = [v for r in grp if (v := _val(r, "ir")) is not None]
            tos = [v for r in grp if (v := _val(r, "two_sided_turnover")) is not None]
            t5s = [v for r in grp if (v := _val(r, "top5_ann_excess_5d")) is not None]
            t10s = [v for r in grp if (v := _val(r, "top10_ann_excess_5d")) is not None]
            cvols = [v for r in grp if (v := _val(r, "corr_vol")) is not None]
            cszs = [v for r in grp if (v := _val(r, "corr_size")) is not None]
            cliqs = [v for r in grp if (v := _val(r, "corr_liq")) is not None]
            acc = sum(1 for r in grp if (r.get("status") if is_a4 else _factor_obj(r).get("status")) == "accepted")
            bins_out = []
            for lbl, lo, hi, inc in A4_CONTRAST_BINS:
                sub = [r for r in grp if (t := _val(r, "two_sided_turnover")) is not None and _in_bin(t, lo, hi, inc)]
                s_ir = [v for r in sub if (v := _val(r, "ir")) is not None]
                s_t5 = [v for r in sub if (v := _val(r, "top5_ann_excess_5d")) is not None]
                bins_out.append(
                    {
                        "bin": lbl,
                        "n": len(sub),
                        "ir_ge_080_pct": round(100.0 * sum(1 for v in s_ir if v >= 0.80) / len(s_ir), 2)
                        if s_ir
                        else 0.0,
                        "neg_ir_pct": round(100.0 * sum(1 for v in s_ir if v < 0.0) / len(s_ir), 2) if s_ir else 0.0,
                        "median_ir": safe_median(s_ir, 3),
                        "median_top5_5d": safe_median(s_t5, 4),
                    }
                )
            return {
                "n": len(grp),
                "accepted": acc,
                "accepted_pct": round(100.0 * acc / len(grp), 2) if grp else 0.0,
                "ir_ge_080": sum(1 for v in irs if v >= 0.80),
                "ir_ge_080_pct": round(100.0 * sum(1 for v in irs if v >= 0.80) / len(irs), 2) if irs else 0.0,
                "neg_ir_pct": round(100.0 * sum(1 for v in irs if v < 0.0) / len(irs), 2) if irs else 0.0,
                "median_ir": safe_median(irs, 3),
                "median_2sto": safe_median(tos, 4),
                "median_top5_5d": safe_median(t5s, 4),
                "median_top10_5d": safe_median(t10s, 4),
                "median_corr_vol": safe_median(cvols, 3),
                "median_corr_size": safe_median(cszs, 3),
                "median_corr_liq": safe_median(cliqs, 3),
                "bins": bins_out,
            }

        contrast = {
            "arena4_all_stock": _summary_side(arena4_compact, True),
            "arena5_csi800": _summary_side(items, False),
        }

    return {
        "coarse_bins": coarse_rows,
        "fine_bins_001": fine_rows,
        "share_2sto_ge_005_pct": round(100.0 * ge_005_cnt / n_all, 2) if n_all else 0.0,
        "count_2sto_ge_005": ge_005_cnt,
        "count_2sto_ge_006": len(ge_006_sub),
        "ir_ge_080_in_2sto_ge_006": sum(1 for x in ge_006_sub if float(_metric_obj(x)["ir"]) >= 0.80),
        "flow_conditioned_by_2sto": flow_by_2sto,
        "arena4_vs_arena5_contrast": contrast,
    }


def _summarize_subset_metrics(sub: list[dict[str, Any]]) -> dict[str, Any]:
    if not sub:
        return {"n": 0}
    return {
        "n": len(sub),
        "ir": safe_median([float(_metric_obj(x)["ir"]) for x in sub], 3),
        "top5_5d": safe_median([float(_metric_obj(x)["top5_ann_excess_5d"]) for x in sub], 4),
        "top10_5d": safe_median([float(_metric_obj(x)["top10_ann_excess_5d"]) for x in sub], 4),
        "top10_20d": safe_median([float(_metric_obj(x)["top10_ann_excess_20d"]) for x in sub], 4),
        "margin_bps": safe_median([float(_metric_obj(x)["margin_bps"]) for x in sub], 1),
        "two_sided_turnover": safe_median([float(_metric_obj(x)["two_sided_turnover"]) for x in sub], 4),
        "corr_vol": safe_median([float(_metric_obj(x)["corr_vol"]) for x in sub], 3),
        "corr_size": safe_median([float(_metric_obj(x)["corr_size"]) for x in sub], 3),
        "corr_liq": safe_median([float(_metric_obj(x)["corr_liq"]) for x in sub], 3),
        "calmar": safe_median([float(_metric_obj(x)["calmar"]) for x in sub], 3),
        "max_drawdown": safe_median([float(_metric_obj(x)["max_drawdown"]) for x in sub], 4),
    }


def compute_parent_and_route_breakdown(
    items: list[dict[str, Any]],
    rejections: list[dict[str, Any]],
    proposals: list[dict[str, Any]],
) -> dict[str, Any]:
    rej_by_parent = Counter(classify_parent_expr(str(r.get("expr_toml") or "")) for r in rejections)
    parents_out: dict[str, Any] = {}
    mixed_count = sum(
        1 for x in items if classify_parent_leg(_factor_obj(x).get("field_groups") or []) == "MIXED_fund_and_id"
    )
    for pl in PARENT_ORDER:
        sub = [x for x in items if classify_parent_leg(_factor_obj(x).get("field_groups") or []) == pl]
        ir8 = [x for x in sub if float(_metric_obj(x)["ir"]) >= 0.80]
        acc = [x for x in sub if _factor_obj(x).get("status") == "accepted"]
        neg = [x for x in sub if float(_metric_obj(x)["ir"]) < 0.0]
        flips = sum(1 for x in sub if is_auto_negated(str(_factor_obj(x).get("expr_toml") or "")))
        dups = sum(1 for x in sub if bool(_factor_obj(x).get("status_note")))
        ic1_ir = sum(
            1
            for x in sub
            if float(_metric_obj(x)["rank_ic_1d"]) >= 0.015 and float(_metric_obj(x)["ir"]) >= 0.80
        )
        b9_5d = [x for x in sub if _passes_5d_pkg(_metric_obj(x), B9279FC_PACKAGE)]
        b9_full = [x for x in b9_5d if _passes_std_quality(_metric_obj(x))]
        g1 = sum(1 for x in sub if _gem_flags(_metric_obj(x))["G1_ir80_t5_4_vol28"])
        g2 = sum(1 for x in sub if _gem_flags(_metric_obj(x))["G2_ir80_t5_5_vol28"])
        parents_out[pl] = {
            "n": len(sub),
            "arena_rejections": int(rej_by_parent.get(pl, 0)),
            "accepted": len(acc),
            "accepted_pct": round(100.0 * len(acc) / len(sub), 2) if sub else 0.0,
            "ir_ge_080": len(ir8),
            "ir_ge_080_pct": round(100.0 * len(ir8) / len(sub), 2) if sub else 0.0,
            "neg_ir": len(neg),
            "neg_ir_pct": round(100.0 * len(neg) / len(sub), 2) if sub else 0.0,
            "b9279fc_5d_only": len(b9_5d),
            "b9279fc_with_std_quality": len(b9_full),
            "g1_count": g1,
            "g2_count": g2,
            "auto_flip_count": flips,
            "auto_flip_pct": round(100.0 * flips / len(sub), 2) if sub else 0.0,
            "corr_dedup_count": dups,
            "ic1_and_ir80_count": ic1_ir,
            "corr_dedup_collision_pct": round(100.0 * dups / ic1_ir, 2) if ic1_ir else 0.0,
            "medians_all": _summarize_subset_metrics(sub),
            "medians_ir_ge_080": _summarize_subset_metrics(ir8),
        }

    prop_map = {int(p["id"]): p for p in proposals}
    by_route: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for x in items:
        by_route[attribute_route(x)].append(x)

    routes_out: list[dict[str, Any]] = []
    exact_acc_closure = True
    total_generated = 0
    for pid in PROPOSAL_IDS:
        pr = prop_map.get(pid) or {}
        jp = pr.get("job_progress") or {}
        gen = int(jp.get("generated_candidates") or 0)
        total_generated += gen
        exp_acc = int(jp.get("accepted_count") or 0)
        sub = by_route.get(pid, [])
        obs_acc = sum(1 for x in sub if _factor_obj(x).get("status") == "accepted")
        if obs_acc != exp_acc:
            exact_acc_closure = False
        ir8 = sum(1 for x in sub if float(_metric_obj(x)["ir"]) >= 0.80)
        neg = sum(1 for x in sub if float(_metric_obj(x)["ir"]) < 0.0)
        g1 = sum(1 for x in sub if _gem_flags(_metric_obj(x))["G1_ir80_t5_4_vol28"])
        dups = sum(1 for x in sub if bool(_factor_obj(x).get("status_note")))
        flips = sum(1 for x in sub if is_auto_negated(str(_factor_obj(x).get("expr_toml") or "")))
        routes_out.append(
            {
                "proposal_id": pid,
                "job_id": pr.get("job_id"),
                "title": pr.get("title"),
                "preferred_field_groups": pr.get("preferred_field_groups"),
                "max_two_sided_turnover": pr.get("effective_max_two_sided_turnover"),
                "generated_candidates": gen,
                "rounds_completed": jp.get("rounds_completed"),
                "stop_reason": jp.get("stop_reason"),
                "expected_accepted": exp_acc,
                "attributed_factors": len(sub),
                "attributed_accepted": obs_acc,
                "ir_ge_080": ir8,
                "ir_ge_080_pct": round(100.0 * ir8 / len(sub), 2) if sub else 0.0,
                "neg_ir_pct": round(100.0 * neg / len(sub), 2) if sub else 0.0,
                "g1_count": g1,
                "dup_count": dups,
                "auto_flip_count": flips,
                "medians": _summarize_subset_metrics(sub),
            }
        )

    return {
        "mixed_parent_count": mixed_count,
        "total_generated_candidates": total_generated,
        "pre_filtered_candidates": total_generated - len(items) - len(rejections),
        "exact_route_accepted_closure": exact_acc_closure,
        "parents": parents_out,
        "routes": routes_out,
    }


def _compact_factor_record(item: dict[str, Any]) -> dict[str, Any]:
    """Build a sanitized record holding zero `eval`/`evals` keys."""
    f = _factor_obj(item)
    m = _metric_obj(item)
    return {
        "id": int(f["id"]),
        "name": f.get("name"),
        "status": f.get("status"),
        "status_note": f.get("status_note"),
        "parent_leg": classify_parent_leg(f.get("field_groups") or []),
        "attributed_route": attribute_route(item),
        "field_groups": list(f.get("field_groups") or []),
        "auto_negated": is_auto_negated(str(f.get("expr_toml") or "")),
        "smooth_window": extract_smooth_window(str(f.get("expr_toml") or "")),
        "rank_ic_1d": round(float(m.get("rank_ic_1d", 0.0)), 4),
        "rank_ic_5d": round(float(m.get("rank_ic_5d", 0.0)), 4),
        "rank_ic_ir_5d": round(float(m.get("rank_ic_ir_5d", 0.0)), 3),
        "rank_ic_20d": round(float(m.get("rank_ic_20d", 0.0)), 4),
        "ir": round(float(m.get("ir", 0.0)), 3),
        "fitness": round(float(m.get("fitness", 0.0)), 3),
        "monotonicity": round(float(m.get("monotonicity", 0.0)), 2),
        "margin_bps": round(float(m.get("margin_bps", 0.0)), 2),
        "two_sided_turnover": round(float(m.get("two_sided_turnover", 0.0)), 4),
        "rank_autocorr_1d": round(float(m.get("rank_autocorr_1d", 0.0)), 4),
        "top5_ann_excess_5d": round(float(m.get("top5_ann_excess_5d", 0.0)), 4),
        "top10_ann_excess_5d": round(float(m.get("top10_ann_excess_5d", 0.0)), 4),
        "top10_ann_excess_20d": round(float(m.get("top10_ann_excess_20d", 0.0)), 4),
        "corr_vol": round(float(m.get("corr_vol", 0.0)), 3),
        "corr_size": round(float(m.get("corr_size", 0.0)), 3),
        "corr_liq": round(float(m.get("corr_liq", 0.0)), 3),
        "calmar": round(float(m.get("calmar", 0.0)), 3),
        "max_drawdown": round(float(m.get("max_drawdown", 0.0)), 4),
        "expr_toml": f.get("expr_toml") or "",
    }


def compute_ast_and_trap_forensics(items: list[dict[str, Any]]) -> dict[str, Any]:
    motif_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for x in items:
        for motif in detect_csi800_motifs(str(_factor_obj(x).get("expr_toml") or "")):
            motif_map[motif].append(x)

    motif_stats: list[dict[str, Any]] = []
    for motif, sub in motif_map.items():
        if len(sub) < 5:
            continue
        ir8 = sum(1 for x in sub if float(_metric_obj(x)["ir"]) >= 0.80)
        neg = sum(1 for x in sub if float(_metric_obj(x)["ir"]) < 0.0)
        g1 = sum(1 for x in sub if _gem_flags(_metric_obj(x))["G1_ir80_t5_4_vol28"])
        flips = sum(1 for x in sub if is_auto_negated(str(_factor_obj(x).get("expr_toml") or "")))
        motif_stats.append(
            {
                "motif": motif,
                "n": len(sub),
                "ir_ge_080": ir8,
                "ir_ge_080_pct": round(100.0 * ir8 / len(sub), 2),
                "neg_ir_pct": round(100.0 * neg / len(sub), 2),
                "g1_count": g1,
                "auto_flip_count": flips,
                "median_ir": safe_median([float(_metric_obj(x)["ir"]) for x in sub], 3),
                "median_top5_5d": safe_median([float(_metric_obj(x)["top5_ann_excess_5d"]) for x in sub], 4),
                "median_margin_bps": safe_median([float(_metric_obj(x)["margin_bps"]) for x in sub], 1),
                "median_2sto": safe_median([float(_metric_obj(x)["two_sided_turnover"]) for x in sub], 4),
                "median_corr_vol": safe_median([float(_metric_obj(x)["corr_vol"]) for x in sub], 3),
                "median_corr_liq": safe_median([float(_metric_obj(x)["corr_liq"]) for x in sub], 3),
            }
        )
    motif_stats.sort(key=lambda r: (-r["ir_ge_080_pct"], -(r["median_ir"] or -9.0)))

    smooth_stats: list[dict[str, Any]] = []
    for label, lo, hi in SMOOTH_BUCKETS:
        sub = [
            x
            for x in items
            if (w := extract_smooth_window(str(_factor_obj(x).get("expr_toml") or ""))) is not None and lo <= w < hi
        ]
        if not sub:
            continue
        ir8 = sum(1 for x in sub if float(_metric_obj(x)["ir"]) >= 0.80)
        neg = sum(1 for x in sub if float(_metric_obj(x)["ir"]) < 0.0)
        smooth_stats.append(
            {
                "bucket": label,
                "n": len(sub),
                "ir_ge_080": ir8,
                "ir_ge_080_pct": round(100.0 * ir8 / len(sub), 2),
                "neg_ir_pct": round(100.0 * neg / len(sub), 2),
                "median_2sto": safe_median([float(_metric_obj(x)["two_sided_turnover"]) for x in sub], 4),
                "median_ir": safe_median([float(_metric_obj(x)["ir"]) for x in sub], 3),
                "median_margin_bps": safe_median([float(_metric_obj(x)["margin_bps"]) for x in sub], 1),
            }
        )

    accepted_recs = sorted(
        [_compact_factor_record(x) for x in items if _factor_obj(x).get("status") == "accepted"],
        key=lambda r: -r["ir"],
    )
    g1_recs = sorted(
        [_compact_factor_record(x) for x in items if _gem_flags(_metric_obj(x))["G1_ir80_t5_4_vol28"]],
        key=lambda r: (-r["top5_ann_excess_5d"], -r["ir"]),
    )
    auto_flips = [
        _compact_factor_record(x) for x in items if is_auto_negated(str(_factor_obj(x).get("expr_toml") or ""))
    ]
    sparse_ac_traps = sorted(
        [_compact_factor_record(x) for x in items if float(_metric_obj(x).get("rank_autocorr_1d", 1.0)) < 0.80],
        key=lambda r: (r["rank_autocorr_1d"], -r["ir"]),
    )
    dup_collisions = sorted(
        [_compact_factor_record(x) for x in items if bool(_factor_obj(x).get("status_note"))],
        key=lambda r: -r["ir"],
    )

    return {
        "motif_stats": motif_stats,
        "smooth_window_buckets": smooth_stats,
        "accepted_factors": accepted_recs,
        "g1_gems": g1_recs,
        "auto_flip_factors": auto_flips,
        "sparse_ac1d_lt_080_traps": sparse_ac_traps,
        "dup_collision_factors": dup_collisions,
    }


def check_wave1_prompt_field_audit(
    proposals: list[dict[str, Any]], cn_a_fields_by_group: dict[str, list[str]]
) -> dict[str, Any]:
    """Detect non-existent `fin_*`/`evt_*`/`id_*`/`mf_*` field references in Wave 1 prompt guidance."""
    known = {name for names in cn_a_fields_by_group.values() for name in names}
    if not known:
        return {"available": False, "unknown_by_proposal": {}}
    unknown_by_prop: dict[str, list[str]] = {}
    for pr in proposals:
        txt = f"{pr.get('topic', '')} {pr.get('guidance_notes', '')}"
        tokens = set(re.findall(r"\b(?:fin|evt|id|mf)_[a-z0-9_]+\b", txt))
        bad = sorted(t for t in tokens if t not in known and not t.endswith("_"))
        if bad:
            unknown_by_prop[str(pr["id"])] = bad
    return {"available": True, "unknown_by_proposal": unknown_by_prop}


def run_forensics(
    raw_dump: dict[str, Any], arena4_compact: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Run complete read-only forensics on a loaded Arena 5 Wave 1 raw dump dict."""
    items = raw_dump.get("factors") or []
    rejections = raw_dump.get("rejections") or []
    proposals = raw_dump.get("proposals") or []

    assert_no_arena1_contamination(items)
    study24_pre = assert_study24_seg2_locked(raw_dump["study24_pre"]) if raw_dump.get("study24_pre") else None
    study24_post = assert_study24_seg2_locked(raw_dump["study24_post"]) if raw_dump.get("study24_post") else None

    ts_non_null = sum(1 for x in items if _metric_obj(x).get("ts_metrics_json") is not None)
    seg_hist_non_empty = sum(1 for x in items if bool(x.get("segment_history")))

    summary: dict[str, Any] = {
        "schema_version": 1,
        "arena_id": ARENA5_ID,
        "universe": "000906.SH",
        "start_date": "2018-01-02",
        "end_date": "2024-12-31",
        "fee_bps": 15.0,
        "study24_pre": study24_pre,
        "study24_post": study24_post,
        "data_quality": {
            "ts_metrics_json_non_null": ts_non_null,
            "segment_history_non_empty": seg_hist_non_empty,
            "arena1_contamination_count": 0,
            "factor_id_range": [
                min(int(_factor_obj(x)["id"]) for x in items),
                max(int(_factor_obj(x)["id"]) for x in items),
            ]
            if items
            else None,
        },
        "module_a_1d_funnel": compute_1d_failure_funnel(items, rejections),
        "module_a_margin_bps_gap": compute_margin_bps_gap(items),
        "module_a_5d_calibration": sweep_5d_grid_and_plateau(items),
        "module_b_turnover_curves": compute_turnover_curves(items, arena4_compact),
        "module_b_parents_and_routes": compute_parent_and_route_breakdown(items, rejections, proposals),
        "module_b_ast_and_traps": compute_ast_and_trap_forensics(items),
        "module_b_prompt_field_audit": check_wave1_prompt_field_audit(
            proposals, raw_dump.get("cn_a_fields_by_group") or {}
        ),
    }

    if contains_forbidden_keys(summary, ("eval", "evals")):
        raise AssertionError("Sanitization failed: summary contains forbidden 'eval'/'evals' key")
    return summary


def _print_console_summary(summary: dict[str, Any]) -> None:
    f = summary["module_a_1d_funnel"]
    pr = summary["module_b_parents_and_routes"]
    cal = summary["module_a_5d_calibration"]
    b9 = cal["b9279fc_benchmark"]
    a6 = cal["recommended_arena6_metrics"]
    print(
        f"CLOSURE: gen={pr['total_generated_candidates']} -> "
        f"factors={f['factor_total']} (acc={f['accepted_total']}, rej={f['rejected_total']}) + "
        f"rejs={f['arena_rejections']['total']} + pre_filtered={pr['pre_filtered_candidates']} | "
        f"mixed_parent={pr['mixed_parent_count']} | exact_route_acc_closure={pr['exact_route_accepted_closure']}"
    )
    print(
        f"b9279fc (0.009/0.22/15.0/0.25/0.80): n5={b9['n5_only']} +std={b9['n_with_std_quality']} "
        f"neg_intercept={b9['neg_ir_interception_pct']:.1f}% "
        f"G1={b9['gem_recalls']['G1_ir80_t5_4_vol28']['hits']}/{b9['gem_recalls']['G1_ir80_t5_4_vol28']['total']} "
        f"G2={b9['gem_recalls']['G2_ir80_t5_5_vol28']['hits']}/{b9['gem_recalls']['G2_ir80_t5_5_vol28']['total']} "
        f"G7={b9['gem_recalls']['G7_ir80_fit30_mono60']['hits']}/{b9['gem_recalls']['G7_ir80_fit30_mono60']['total']}"
    )
    print(
        f"Arena 6 (0.009/0.22/15.0/0.10/0.80): n5={a6['n5_only']} +std={a6['n_with_std_quality']} "
        f"neg_intercept={a6['neg_ir_interception_pct']:.1f}% "
        f"G1={a6['gem_recalls']['G1_ir80_t5_4_vol28']['hits']}/{a6['gem_recalls']['G1_ir80_t5_4_vol28']['total']} "
        f"G2={a6['gem_recalls']['G2_ir80_t5_5_vol28']['hits']}/{a6['gem_recalls']['G2_ir80_t5_5_vol28']['total']} "
        f"G7={a6['gem_recalls']['G7_ir80_fit30_mono60']['hits']}/{a6['gem_recalls']['G7_ir80_fit30_mono60']['total']}"
    )
    print(f"Prompt unknown fields: {summary['module_b_prompt_field_audit'].get('unknown_by_proposal')}")
    print(
        f"Sparse ac1d<0.80 traps: {len(summary['module_b_ast_and_traps']['sparse_ac1d_lt_080_traps'])}, "
        f"auto_flips: {len(summary['module_b_ast_and_traps']['auto_flip_factors'])}, "
        f"dup_collisions: {len(summary['module_b_ast_and_traps']['dup_collision_factors'])}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only CSI 800 Arena 5 Wave 1 forensics analyzer.")
    parser.add_argument("--fetch", action="store_true", help="Pull live read-only data into --raw-dump first.")
    parser.add_argument(
        "--raw-dump",
        type=Path,
        default=Path("scratch/arena5_wave1_raw_dump.json"),
        help="Path to raw Arena 5 JSON dump (kept strictly untracked inside scratch/).",
    )
    parser.add_argument(
        "--arena4-compact",
        type=Path,
        default=Path("scratch/arena4_w5r2_compact.json"),
        help="Optional path to Arena 4 compact JSON for side-by-side comparison.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("scratch/arena5_wave1_forensics_summary.json"),
        help="Path to write sanitized summary JSON.",
    )
    args = parser.parse_args()
    repo_root = Path(__file__).resolve().parents[1]
    raw_path = args.raw_dump if args.raw_dump.is_absolute() else repo_root / args.raw_dump
    a4_path = args.arena4_compact if args.arena4_compact.is_absolute() else repo_root / args.arena4_compact
    out_path = args.out if args.out.is_absolute() else repo_root / args.out

    raw_dump = fetch_arena5_readonly(raw_path) if args.fetch else json.loads(raw_path.read_text(encoding="utf-8"))
    arena4_compact = json.loads(a4_path.read_text(encoding="utf-8")) if a4_path.exists() else None
    summary = run_forensics(raw_dump, arena4_compact)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _print_console_summary(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
