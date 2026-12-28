#!/usr/bin/env python3
"""Dual 5d-horizon targeted LLM mining wave launcher & verifier (Arena 6 + Arena 7).

DEFAULT MODE IS 100% `--dry-run` (prints CLI commands and validated JSON only;
zero `qsuite llm-mine propose` calls, zero model invocations).

Wave Layout (8 orthogonal routes = 4 Arena 6 + 4 Arena 7, split into 2 batches of 2+2):
  - Batch 1 (4 routes): 2 Arena 6 (CSI 800 5d) + 2 Arena 7 (CSI 1000 5d)
  - Batch 2 (4 routes): 2 Arena 6 (CSI 800 5d) + 2 Arena 7 (CSI 1000 5d)

Mandatory Safety Controls (aligned with Wave 3D launch gate):
  - Explicit `--max-candidates 200` (overrides CLI default 48 for 25 rounds x 8 batch).
  - Explicit `--max-total-cost 10.00`, `--model-id 28` (GPT-5.6 Luna, `gpt-5.6-luna`,
    no-approval direct route, $0.20/$1.20 per 1M ref rates), `--reasoning-effort low`,
    `--max-rounds 25`, `--batch-size 8`, `--no-auto-flip`, `--min-corr-vol -0.25`.
  - Built-in idempotency guard (`plan_idempotent_submissions`): before submitting any
    route in `--execute`, checks existing proposals by exact `title` / `proposal_id`
    on the target arena; any match (including pending/approved/failed/unclear receipt)
    is strictly skipped (`SKIP_EXISTING_VERIFY_ONLY`) and NEVER re-submitted.
  - Read-only `--verify-batch {1,2,all}` audits model receipt, candidate ingestion &
    evaluation counts, completed rounds, stop reason, and cost settlement (`<= $10.00`).
"""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

# Frozen defaults (Arena 7 ID & turnover cap are updated after Stage 1 calibration).
DEFAULT_ARENA_6_ID = 6
DEFAULT_ARENA_7_ID = 7
DEFAULT_ARENA_6_MAX_TURNOVER = 0.048
DEFAULT_ARENA_7_MAX_TURNOVER = 0.060
DEFAULT_MODEL_ID = 28
DEFAULT_MODEL_API_NAME = "gpt-5.6-luna"
DEFAULT_REASONING_EFFORT = "low"
DEFAULT_MAX_ROUNDS = 25
DEFAULT_BATCH_SIZE = 8
DEFAULT_MAX_CANDIDATES = 200
DEFAULT_MAX_TOTAL_COST = "10.00"
DEFAULT_MIN_CORR_VOL = -0.25
DEFAULT_A6_MIN_CORR_SIZE = 0.0
DEFAULT_A7_MIN_CORR_SIZE = -0.10

BASE_HARD_EXCLUDES: tuple[str, ...] = (
    "ownership",
    "etf",
    "crypto_orderflow",
    "crypto_perp",
    "crypto_sentiment",
)

VALID_CN_A_PREFER_GROUPS: frozenset[str] = frozenset(
    {
        "ohlcv",
        "benchmark",
        "cap_valuation",
        "fundamental",
        "flow_margin",
        "intraday",
        "event",
    }
)
VALID_EXCLUDE_GROUPS: frozenset[str] = frozenset(
    {
        *VALID_CN_A_PREFER_GROUPS,
        *BASE_HARD_EXCLUDES,
    }
)

FORBIDDEN_TRAP_TOKENS: tuple[str, ...] = (
    "id_down_vol_share",
    "id_path_efficiency",
    "fin_op_profit_ttm",
    "fin_net_profit_dedt_ttm",
    "crypto_*",
    "--max-two-sided-turnover",
)


def resolve_qsuite_bin() -> str:
    found = shutil.which("qsuite")
    if found:
        return found
    return str(Path.home() / ".local" / "bin" / "qsuite")


def build_route_specs(
    *,
    arena6_id: int = DEFAULT_ARENA_6_ID,
    arena7_id: int = DEFAULT_ARENA_7_ID,
    arena6_max_turnover: float = DEFAULT_ARENA_6_MAX_TURNOVER,
    arena7_max_turnover: float = DEFAULT_ARENA_7_MAX_TURNOVER,
    arena7_min_corr_size: float = DEFAULT_A7_MIN_CORR_SIZE,
) -> list[dict[str, Any]]:
    """Return the 8 orthogonal dual-arena routes organized as Batch 1 (2+2) & Batch 2 (2+2)."""
    ex_no_intra = [*BASE_HARD_EXCLUDES, "intraday"]
    ex_no_fund_intra = [*BASE_HARD_EXCLUDES, "fundamental", "intraday"]
    ex_no_fund = [*BASE_HARD_EXCLUDES, "fundamental"]

    a6_to_str = f"{arena6_max_turnover:.3f}"
    a7_to_str = f"{arena7_max_turnover:.3f}"

    return [
        # ---- Batch 1 (4 routes: Arena 6 x 2 + Arena 7 x 2) ----
        {
            "batch": 1,
            "slot": "A6-R1",
            "arena_key": "arena6",
            "arena_id": int(arena6_id),
            "universe": "000906.SH",
            "title": "a6_b1_r1_fund_quality_val",
            "label": "中证800低换手基本面质量估值",
            "topic": "CSI 800 low-turnover fundamental earnings quality, free-cash-flow conversion, and industry-neutral valuation shield",
            "prefer_groups": ["fundamental", "cap_valuation", "ohlcv"],
            "exclude_groups": list(ex_no_intra),
            "max_turnover": float(arena6_max_turnover),
            "min_corr_vol": DEFAULT_MIN_CORR_VOL,
            "min_corr_size": DEFAULT_A6_MIN_CORR_SIZE,
            "guidance": (
                f"HARD GUARDRAILS (CSI 800 000906.SH 5d gate, fee_bps=15.0): "
                f"Keep 2sTO strictly <= {a6_to_str} (sweet spot 0.018..0.042) using one 80d-120d baseline anchor "
                f"and 20d-32d terminal ts_decay_linear with cs_ind_neutralize_industry. "
                f"Combine fin_profit_dedt_ttm/cap, fin_ocf_ttm minus abs(fin_capex_ttm), fin_roe_dt, fin_gross_margin, "
                f"and fin_money_cap/fin_cur_liab cash shield via sqrt(mul(...)), min(...), or soft_rational_squash. "
                f"Ban intraday fields, sparse masks, linear additive cap/vol tails, and auto-flip reliance. "
                f"Target corr_vol >= -0.25 and corr_size >= 0.0."
            ),
        },
        {
            "batch": 1,
            "slot": "A6-R2",
            "arena_key": "arena6",
            "arena_id": int(arena6_id),
            "universe": "000906.SH",
            "title": "a6_b1_r2_inst_chiplock_relstr",
            "label": "中证800机构筹码锁定与相对强弱",
            "topic": "CSI 800 slow directional institutional flow lockup paired with benchmark-relative resilience and calm turnover",
            "prefer_groups": ["flow_margin", "benchmark", "cap_valuation", "ohlcv"],
            "exclude_groups": list(ex_no_fund_intra),
            "max_turnover": float(arena6_max_turnover),
            "min_corr_vol": DEFAULT_MIN_CORR_VOL,
            "min_corr_size": DEFAULT_A6_MIN_CORR_SIZE,
            "guidance": (
                f"HARD GUARDRAILS (CSI 800 000906.SH 5d gate, fee_bps=15.0): "
                f"Keep 2sTO strictly <= {a6_to_str} using 60d-120d flow baselines and 22d-35d terminal ts_decay_linear. "
                f"Use strictly directional institutional net flow (mf_buy_elg_amount - mf_sell_elg_amount) + "
                f"(mf_buy_lg_amount - mf_sell_lg_amount) normalized by amount or circ_cap, crossed with "
                f"close/bench_close drawdown resilience and neg(ts_mean(turnover_rate_f, 20)) chip-lock proxy. "
                f"Ban gross buy+sell volume, fundamental fields, intraday fields, sparse masks, and raw amount multipliers. "
                f"Target corr_vol >= -0.25 and corr_size >= 0.0."
            ),
        },
        {
            "batch": 1,
            "slot": "A7-R1",
            "arena_key": "arena7",
            "arena_id": int(arena7_id),
            "universe": "000852.SH",
            "title": "a7_b1_r1_csi1000_growth_ocf_quality",
            "label": "中证1000低换手成长盈利与现金流质量",
            "topic": "CSI 1000 low-turnover sustainable growth, deducted earnings momentum, and cash-flow-backed balance-sheet quality",
            "prefer_groups": ["fundamental", "cap_valuation", "ohlcv"],
            "exclude_groups": list(ex_no_intra),
            "max_turnover": float(arena7_max_turnover),
            "min_corr_vol": DEFAULT_MIN_CORR_VOL,
            "min_corr_size": float(arena7_min_corr_size),
            "guidance": (
                f"HARD GUARDRAILS (CSI 1000 000852.SH 5d gate, fee_bps=15.0): "
                f"Keep 2sTO strictly <= {a7_to_str} (calibrated empirically from Study 27 native cliff). "
                f"Use 60d-120d anchors and 18d-30d terminal ts_decay_linear with cs_ind_neutralize_industry. "
                f"Focus on fin_profit_dedt_ttm growth resilience, fin_ocf_sq/fin_revenue_sq cash conversion, "
                f"fin_rd_exp_ttm discipline, fin_roa, and conservative leverage (neg(fin_total_liab/fin_total_assets)) "
                f"anchored by pe_ttm/pb/ps_ttm valuation discipline via sqrt(mul(...)) or min(...). "
                f"Allow modest mid-cap exposure (corr_size >= {arena7_min_corr_size:.2f}) while keeping corr_vol >= -0.25. "
                f"Ban intraday fields and sparse regime masks."
            ),
        },
        {
            "batch": 1,
            "slot": "A7-R2",
            "arena_key": "arena7",
            "arena_id": int(arena7_id),
            "universe": "000852.SH",
            "title": "a7_b1_r2_csi1000_flow_to_absorb",
            "label": "中证1000资金流与换手背离承接",
            "topic": "CSI 1000 directional smart money-flow accumulation diverging from turnover exhaustion and orderly pullbacks",
            "prefer_groups": ["flow_margin", "cap_valuation", "ohlcv"],
            "exclude_groups": list(ex_no_fund_intra),
            "max_turnover": float(arena7_max_turnover),
            "min_corr_vol": DEFAULT_MIN_CORR_VOL,
            "min_corr_size": float(arena7_min_corr_size),
            "guidance": (
                f"HARD GUARDRAILS (CSI 1000 000852.SH 5d gate, fee_bps=15.0): "
                f"Keep 2sTO strictly <= {a7_to_str} via 40d-100d directional flow windows and 20d-32d terminal ts_decay_linear. "
                f"Use directional net flow (mf_buy_elg_amount - mf_sell_elg_amount, mf_buy_lg_amount - mf_sell_lg_amount) "
                f"contrasted against retail net flow or turnover_rate_f compression (quiet absorption during flat/pullback price action) "
                f"and safe_div(x, add(1, abs(x))) tail bounding. "
                f"Ban fundamental fields, intraday fields, buy+sell gross totals, and sparse masks. "
                f"Target corr_vol >= -0.25 and corr_size >= {arena7_min_corr_size:.2f}."
            ),
        },
        # ---- Batch 2 (4 routes: Arena 6 x 2 + Arena 7 x 2) ----
        {
            "batch": 2,
            "slot": "A6-R3",
            "arena_key": "arena6",
            "arena_id": int(arena6_id),
            "universe": "000906.SH",
            "title": "a6_b2_r3_event_div_gov_repair",
            "label": "中证800事件与分红股东结构修复",
            "topic": "CSI 800 governance repair from float-unlock overhang relief, insider net buying, pledge safety, and dividend yield support",
            "prefer_groups": ["event", "cap_valuation", "ohlcv"],
            "exclude_groups": list(ex_no_intra),
            "max_turnover": float(arena6_max_turnover),
            "min_corr_vol": DEFAULT_MIN_CORR_VOL,
            "min_corr_size": DEFAULT_A6_MIN_CORR_SIZE,
            "guidance": (
                f"HARD GUARDRAILS (CSI 800 000906.SH 5d gate, fee_bps=15.0): "
                f"Keep 2sTO strictly <= {a6_to_str} with 20d-30d terminal ts_decay_linear and cs_ind_neutralize_industry. "
                f"Build supply-overhang soft-penalty composites using evt_float_ratio_30d, evt_float_ratio_90d, "
                f"evt_holder_net_ratio_60d, neg(evt_holder_num_chg), neg(evt_pledge_ratio), evt_repurchase_amount_90d/cap, "
                f"and evt_forecast_pchg paired with dv_ttm/dv_ratio or 1/pb floors. "
                f"Ban intraday fields, sparse zero masks, and adverse overnight-gap dividend clones. "
                f"Target corr_vol >= -0.25 and corr_size >= 0.0."
            ),
        },
        {
            "batch": 2,
            "slot": "A6-R4",
            "arena_key": "arena6",
            "arena_id": int(arena6_id),
            "universe": "000906.SH",
            "title": "a6_b2_r4_pv_vol_asymmetry",
            "label": "中证800受控量价波动不对称",
            "topic": "CSI 800 controlled intraday session drift, smart-execution volume asymmetry, and VoV-stabilized return-volume structure",
            "prefer_groups": ["intraday", "ohlcv", "cap_valuation"],
            "exclude_groups": list(ex_no_fund),
            "max_turnover": float(arena6_max_turnover),
            "min_corr_vol": DEFAULT_MIN_CORR_VOL,
            "min_corr_size": DEFAULT_A6_MIN_CORR_SIZE,
            "guidance": (
                f"HARD GUARDRAILS (CSI 800 000906.SH 5d gate, fee_bps=15.0): "
                f"Keep 2sTO strictly <= {a6_to_str} using 90d-120d volatility-of-volatility denominators and 22d-32d terminal ts_decay_linear. "
                f"Explore id_ret_last30m vs id_ret_first30m session drift, id_corr_ret_vol, id_corr_ret_vol_lag1 persistence, "
                f"id_smart_q_vwap_ratio rank-interacted with log1p(id_amihud), and id_vol_share_last30m balance, "
                f"with bounded soft_rational_squash or mild 0.35x partial vol orthogonalization. "
                f"Ban fundamental fields, downside-volatility-share traps, bare smart-VWAP clones, and sparse masks. "
                f"Target corr_vol >= -0.25 and corr_size >= 0.0."
            ),
        },
        {
            "batch": 2,
            "slot": "A7-R3",
            "arena_key": "arena7",
            "arena_id": int(arena7_id),
            "universe": "000852.SH",
            "title": "a7_b2_r3_csi1000_event_reduce_repurchase",
            "label": "中证1000事件催化与减持回购修复",
            "topic": "CSI 1000 event catalysts combining earnings forecast/express revisions, insider reduction relief, repurchase support, and pledge defense",
            "prefer_groups": ["event", "cap_valuation", "ohlcv"],
            "exclude_groups": list(ex_no_intra),
            "max_turnover": float(arena7_max_turnover),
            "min_corr_vol": DEFAULT_MIN_CORR_VOL,
            "min_corr_size": float(arena7_min_corr_size),
            "guidance": (
                f"HARD GUARDRAILS (CSI 1000 000852.SH 5d gate, fee_bps=15.0): "
                f"Keep 2sTO strictly <= {a7_to_str} with 18d-30d terminal ts_decay_linear and cs_ind_neutralize_industry. "
                f"Combine evt_forecast_pchg, evt_express_net_profit/evt_express_roe revisions, evt_repurchase_amount_90d/cap, "
                f"evt_holder_net_ratio_60d, neg(evt_pledge_ratio), and soft-denominator float-unlock overhang penalties "
                f"(evt_float_ratio_30d, evt_float_ratio_90d) reinforced by valuation sanity (pb, ps_ttm) and calm turnover. "
                f"Ban intraday fields and sparse regime masks. "
                f"Target corr_vol >= -0.25 and corr_size >= {arena7_min_corr_size:.2f}."
            ),
        },
        {
            "batch": 2,
            "slot": "A7-R4",
            "arena_key": "arena7",
            "arena_id": int(arena7_id),
            "universe": "000852.SH",
            "title": "a7_b2_r4_csi1000_midcap_liq_path",
            "label": "中证1000中盘流动性调整与路径效率",
            "topic": "CSI 1000 mid-cap Amihud-liquidity-adjusted execution quality, closing-session participation, and bounded return skewness",
            "prefer_groups": ["intraday", "ohlcv", "cap_valuation"],
            "exclude_groups": list(ex_no_fund),
            "max_turnover": float(arena7_max_turnover),
            "min_corr_vol": DEFAULT_MIN_CORR_VOL,
            "min_corr_size": float(arena7_min_corr_size),
            "guidance": (
                f"HARD GUARDRAILS (CSI 1000 000852.SH 5d gate, fee_bps=15.0): "
                f"Keep 2sTO strictly <= {a7_to_str} using 60d-120d baseline anchors and 20d-32d terminal ts_decay_linear. "
                f"Combine cs_rank(log1p(id_amihud)) impact resilience, id_smart_q_vwap_ratio execution advantage, "
                f"id_vol_share_last30m vs id_vol_share_first30m participation balance, id_corr_ret_vol persistence, "
                f"and clipped id_skew/id_kurt tail control normalized via circ_cap or ts_std(log1p(id_vol), 90). "
                f"Ban fundamental fields, downside-volatility-share traps, non-performing efficiency ratios, and sparse masks. "
                f"Target corr_vol >= -0.25 and corr_size >= {arena7_min_corr_size:.2f}."
            ),
        },
    ]


def validate_route_specs(routes: list[dict[str, Any]]) -> None:
    """Validate 4+4 orthogonality, 2+2 batching, enum integrity, and zero trap strings."""
    if len(routes) != 8:
        raise AssertionError(f"Expected 8 routes, got {len(routes)}")
    titles = [r["title"] for r in routes]
    if len(set(titles)) != 8:
        raise AssertionError("Duplicate route titles detected")
    for b in (1, 2):
        b_routes = [r for r in routes if int(r["batch"]) == b]
        a6_cnt = sum(1 for r in b_routes if r["arena_key"] == "arena6")
        a7_cnt = sum(1 for r in b_routes if r["arena_key"] == "arena7")
        if (len(b_routes), a6_cnt, a7_cnt) != (4, 2, 2):
            raise AssertionError(
                f"Batch {b} must be 4 routes (2 Arena6 + 2 Arena7), got total={len(b_routes)} A6={a6_cnt} A7={a7_cnt}"
            )
    for r in routes:
        pref = set(r["prefer_groups"])
        excl = set(r["exclude_groups"])
        if not pref.issubset(VALID_CN_A_PREFER_GROUPS):
            raise AssertionError(f"Invalid prefer_groups in {r['title']}: {pref - VALID_CN_A_PREFER_GROUPS}")
        if not excl.issubset(VALID_EXCLUDE_GROUPS):
            raise AssertionError(f"Invalid exclude_groups in {r['title']}: {excl - VALID_EXCLUDE_GROUPS}")
        if not set(BASE_HARD_EXCLUDES).issubset(excl):
            raise AssertionError(f"Missing base hard excludes in {r['title']}")
        if pref & excl:
            raise AssertionError(f"Overlap between prefer/exclude in {r['title']}: {pref & excl}")
        if not (0.01 <= float(r["max_turnover"]) <= 0.10):
            raise AssertionError(f"max_turnover out of range in {r['title']}: {r['max_turnover']}")
        blob = f"{r['title']} {r['topic']} {r['guidance']}"
        for trap in FORBIDDEN_TRAP_TOKENS:
            if trap in blob:
                raise AssertionError(f"Forbidden token '{trap}' found in route {r['title']}")


def build_propose_command(route: dict[str, Any], *, qsuite_bin: str = "qsuite") -> list[str]:
    """Build exact `qsuite llm-mine propose` CLI command with all mandatory flags."""
    return [
        qsuite_bin,
        "llm-mine",
        "propose",
        "--arena",
        str(route["arena_id"]),
        "--model-id",
        str(DEFAULT_MODEL_ID),
        "--reasoning-effort",
        DEFAULT_REASONING_EFFORT,
        "--max-rounds",
        str(DEFAULT_MAX_ROUNDS),
        "--batch-size",
        str(DEFAULT_BATCH_SIZE),
        "--max-candidates",
        str(DEFAULT_MAX_CANDIDATES),
        "--max-total-cost",
        DEFAULT_MAX_TOTAL_COST,
        "--no-auto-flip",
        "--min-corr-vol",
        str(route["min_corr_vol"]),
        "--min-corr-size",
        str(route["min_corr_size"]),
        "--max-turnover",
        f"{float(route['max_turnover']):.3f}",
        "--title",
        str(route["title"]),
        "--topic",
        str(route["topic"]),
        "--prefer-groups",
        ",".join(route["prefer_groups"]),
        "--exclude-groups",
        ",".join(route["exclude_groups"]),
        "--guidance",
        str(route["guidance"]),
        "--json",
    ]


def plan_idempotent_submissions(
    routes: list[dict[str, Any]],
    existing_proposals: list[dict[str, Any]],
    *,
    proposal_map: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Anti-duplicate guard: NEVER re-submit if exact title or mapped proposal_id exists."""
    by_arena_title: dict[tuple[int, str], list[dict[str, Any]]] = {}
    by_id: dict[int, dict[str, Any]] = {}
    for p in existing_proposals:
        pid = int(p["id"])
        by_id[pid] = p
        aid = int(p.get("mining_arena_id") or 0)
        title = str(p.get("title") or "").strip()
        if title:
            by_arena_title.setdefault((aid, title), []).append(p)

    pmap = proposal_map or {}
    plan: list[dict[str, Any]] = []
    for r in routes:
        key = (int(r["arena_id"]), str(r["title"]).strip())
        matches = sorted(by_arena_title.get(key, []), key=lambda x: int(x["id"]), reverse=True)
        mapped_pid = pmap.get(r["title"])
        if mapped_pid is not None and int(mapped_pid) in by_id:
            mp = by_id[int(mapped_pid)]
            if mp not in matches:
                matches.insert(0, mp)
        if matches:
            latest = matches[0]
            plan.append(
                {
                    "title": r["title"],
                    "batch": r["batch"],
                    "arena_id": r["arena_id"],
                    "action": "SKIP_EXISTING_VERIFY_ONLY",
                    "existing_proposal_id": int(latest["id"]),
                    "existing_status": str(latest.get("status") or ""),
                    "existing_job_status": str((latest.get("job_progress") or {}).get("job_status") or ""),
                    "match_count": len(matches),
                }
            )
        else:
            plan.append(
                {
                    "title": r["title"],
                    "batch": r["batch"],
                    "arena_id": r["arena_id"],
                    "action": "SUBMIT_NEW",
                    "existing_proposal_id": None,
                    "existing_status": None,
                    "existing_job_status": None,
                    "match_count": 0,
                }
            )
    return plan


def evaluate_proposal_verification_row(
    route: dict[str, Any],
    proposal: dict[str, Any] | None,
    *,
    arena_factors_meta: dict[str, Any] | None = None,
    task_show: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Audit receipt, candidate counts, rounds completed, and cost settlement for one route."""
    if proposal is None:
        return {
            "title": route["title"],
            "batch": route["batch"],
            "arena_id": route["arena_id"],
            "found": False,
            "verdict": "MISSING",
            "issues": ["proposal_not_found_on_remote"],
        }

    jp = proposal.get("job_progress") or {}
    issues: list[str] = []
    req_model = proposal.get("requested_model_id")
    app_model = proposal.get("approved_model_id")
    eff_effort = proposal.get("effective_reasoning_effort") or proposal.get("reasoning_effort")
    eff_flip = proposal.get("effective_auto_flip_sign")
    max_cand = proposal.get("max_candidates")
    eff_rounds = proposal.get("effective_max_rounds") or proposal.get("max_rounds")
    eff_bs = proposal.get("effective_batch_size") or proposal.get("batch_size")
    max_cost_raw = proposal.get("max_total_cost")

    if int(req_model or -1) != DEFAULT_MODEL_ID:
        issues.append(f"requested_model_id={req_model}!={DEFAULT_MODEL_ID}")
    if app_model is not None and int(app_model) != DEFAULT_MODEL_ID:
        issues.append(f"approved_model_id={app_model}!={DEFAULT_MODEL_ID}")
    if eff_effort != DEFAULT_REASONING_EFFORT:
        issues.append(f"reasoning_effort={eff_effort!r}!={DEFAULT_REASONING_EFFORT!r}")
    if eff_flip is not False:
        issues.append(f"effective_auto_flip_sign={eff_flip!r}!=False")
    if int(max_cand or 0) != DEFAULT_MAX_CANDIDATES:
        issues.append(f"max_candidates={max_cand}!={DEFAULT_MAX_CANDIDATES}")
    if int(eff_rounds or 0) != DEFAULT_MAX_ROUNDS:
        issues.append(f"max_rounds={eff_rounds}!={DEFAULT_MAX_ROUNDS}")
    if int(eff_bs or 0) != DEFAULT_BATCH_SIZE:
        issues.append(f"batch_size={eff_bs}!={DEFAULT_BATCH_SIZE}")

    cost_spent: float | None = None
    for src in (proposal, jp, (task_show or {}).get("biz_counters") or {}, task_show or {}):
        for ck in ("total_cost_usd", "actual_cost_usd", "cost_usd", "total_cost", "settled_cost"):
            if src.get(ck) is not None:
                try:
                    cost_spent = float(src[ck])
                    break
                except (TypeError, ValueError):
                    pass
        if cost_spent is not None:
            break

    max_cost_f = float(max_cost_raw) if max_cost_raw is not None else None
    if max_cost_f is None or abs(max_cost_f - float(DEFAULT_MAX_TOTAL_COST)) > 1e-6:
        issues.append(f"max_total_cost={max_cost_raw!r}!={DEFAULT_MAX_TOTAL_COST!r}")
    if cost_spent is not None and cost_spent > float(DEFAULT_MAX_TOTAL_COST) + 1e-6:
        issues.append(f"cost_exceeded_cap:{cost_spent:.4f}>{DEFAULT_MAX_TOTAL_COST}")

    job_status = str(jp.get("job_status") or "")
    rounds_done = int(jp.get("rounds_completed") or 0)
    gen_cands = int(jp.get("generated_candidates") or 0)
    af = arena_factors_meta or {}
    ingested_total = af.get("total")
    accepted_cnt = af.get("accepted_count", jp.get("accepted_count"))
    rejected_cnt = af.get("rejected_count")

    verdict = "PASS" if (not issues and job_status == "completed") else ("ACTIVE_OR_PENDING" if (not issues and job_status in {"", "queued", "running"}) else "CHECK_REQUIRED")
    return {
        "title": route["title"],
        "batch": route["batch"],
        "arena_id": route["arena_id"],
        "found": True,
        "proposal_id": int(proposal["id"]),
        "status": str(proposal.get("status") or ""),
        "job_id": proposal.get("job_id"),
        "task_id": proposal.get("task_id"),
        "job_status": job_status,
        "stop_reason": jp.get("stop_reason"),
        "requested_model_id": req_model,
        "approved_model_id": app_model,
        "reasoning_effort": eff_effort,
        "effective_auto_flip_sign": eff_flip,
        "max_candidates": max_cand,
        "rounds_completed": rounds_done,
        "effective_max_rounds": eff_rounds,
        "effective_batch_size": eff_bs,
        "generated_candidates": gen_cands,
        "ingested_factor_total": ingested_total,
        "accepted_count": accepted_cnt,
        "rejected_count": rejected_cnt,
        "max_total_cost_usd": max_cost_raw,
        "settled_cost_usd": round(cost_spent, 4) if cost_spent is not None else None,
        "verdict": verdict,
        "issues": issues,
    }


def _run_qsuite_json(args: list[str]) -> Any:
    cmd = [resolve_qsuite_bin(), *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"qsuite failed (rc={proc.returncode}): {' '.join(cmd[:6])}\n{proc.stderr[-600:]}")
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def _fetch_existing_proposals(arena_ids: set[int]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for aid in sorted(arena_ids):
        offset = 0
        while True:
            d = _run_qsuite_json(
                ["llm-mine", "list", "--arena", str(aid), "--limit", "200", "--offset", str(offset), "--json"]
            )
            batch = d if isinstance(d, list) else d.get("items") or []
            for p in batch:
                pid = int(p["id"])
                if pid not in seen:
                    seen.add(pid)
                    out.append(p)
            if len(batch) < 200:
                break
            offset += 200
    return out


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Dual 5d-arena LLM mining wave launcher (default --dry-run, zero model calls)"
    )
    ap.add_argument("--batch", choices=["1", "2", "all"], default="all")
    ap.add_argument("--arena6-id", type=int, default=DEFAULT_ARENA_6_ID)
    ap.add_argument("--arena7-id", type=int, default=DEFAULT_ARENA_7_ID)
    ap.add_argument("--arena6-max-turnover", type=float, default=DEFAULT_ARENA_6_MAX_TURNOVER)
    ap.add_argument("--arena7-max-turnover", type=float, default=DEFAULT_ARENA_7_MAX_TURNOVER)
    ap.add_argument("--arena7-min-corr-size", type=float, default=DEFAULT_A7_MIN_CORR_SIZE)
    ap.add_argument("--dry-run", action="store_true", help="Print validated commands only (default)")
    ap.add_argument(
        "--execute",
        action="store_true",
        help="Submit missing routes after idempotency check (DO NOT pass during H35a!)",
    )
    ap.add_argument(
        "--verify-batch",
        choices=["1", "2", "all"],
        default=None,
        help="Read-only verification of remote proposals, rounds, candidate counts, and costs",
    )
    ap.add_argument(
        "--proposal-map",
        type=Path,
        default=None,
        help="Optional JSON mapping route title -> proposal_id for verification/idempotency",
    )
    ap.add_argument("--json-out", type=Path, default=None)
    return ap.parse_args()


def _filter_batch(routes: list[dict[str, Any]], batch_arg: str) -> list[dict[str, Any]]:
    if batch_arg == "all":
        return routes
    bnum = int(batch_arg)
    return [r for r in routes if int(r["batch"]) == bnum]


def main() -> int:
    args = parse_args()
    all_routes = build_route_specs(
        arena6_id=args.arena6_id,
        arena7_id=args.arena7_id,
        arena6_max_turnover=args.arena6_max_turnover,
        arena7_max_turnover=args.arena7_max_turnover,
        arena7_min_corr_size=args.arena7_min_corr_size,
    )
    validate_route_specs(all_routes)

    pmap: dict[str, int] = {}
    if args.proposal_map and args.proposal_map.is_file():
        pmap = {str(k): int(v) for k, v in json.loads(args.proposal_map.read_text(encoding="utf-8")).items()}

    # Read-only verification mode
    if args.verify_batch is not None:
        selected = _filter_batch(all_routes, args.verify_batch)
        existing = _fetch_existing_proposals({int(r["arena_id"]) for r in selected})
        plan = plan_idempotent_submissions(selected, existing, proposal_map=pmap)
        rows = []
        for r, pinfo in zip(selected, plan, strict=True):
            pid = pinfo["existing_proposal_id"]
            if pid is None:
                rows.append(evaluate_proposal_verification_row(r, None))
                continue
            pshow = _run_qsuite_json(["llm-mine", "show", str(pid), "--json"])
            af = _run_qsuite_json(
                ["mining-arena", "factors", str(r["arena_id"]), "--proposal", str(pid), "--limit", "1", "--json"]
            )
            tshow = None
            if pshow.get("task_id"):
                tshow = _run_qsuite_json(["tasks", "show", str(pshow["task_id"]), "--json"])
            rows.append(
                evaluate_proposal_verification_row(r, pshow, arena_factors_meta=af, task_show=tshow)
            )
        report = {"mode": "verify_batch", "batch": args.verify_batch, "results": rows}
        text = json.dumps(report, ensure_ascii=False, indent=2)
        if args.json_out:
            args.json_out.write_text(text, encoding="utf-8")
        print(text)
        return 0

    selected = _filter_batch(all_routes, args.batch)
    if args.execute:
        # Guarded idempotent execution (NEVER used during H35a preparation)
        existing = _fetch_existing_proposals({int(r["arena_id"]) for r in selected})
        plan = plan_idempotent_submissions(selected, existing, proposal_map=pmap)
        receipts = []
        for r, pinfo in zip(selected, plan, strict=True):
            if pinfo["action"] == "SKIP_EXISTING_VERIFY_ONLY":
                receipts.append({**pinfo, "submitted": False})
                print(
                    f"[SKIP-IDEMPOTENT] {r['title']} already exists as proposal #{pinfo['existing_proposal_id']} "
                    f"(status={pinfo['existing_status']}); refusing duplicate submission.",
                    file=sys.stderr,
                )
                continue
            cmd = build_propose_command(r, qsuite_bin=resolve_qsuite_bin())
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Submission failed for {r['title']} (rc={proc.returncode}); check remote before retry!\n"
                    f"stderr={proc.stderr[-600:]}"
                )
            res = json.loads(proc.stdout)
            receipts.append({**pinfo, "submitted": True, "new_proposal_id": res.get("id")})
        print(json.dumps({"mode": "execute", "batch": args.batch, "receipts": receipts}, ensure_ascii=False, indent=2))
        return 0

    # Default: 100% offline --dry-run
    cmds = [
        {
            "batch": r["batch"],
            "slot": r["slot"],
            "arena_id": r["arena_id"],
            "universe": r["universe"],
            "title": r["title"],
            "label": r["label"],
            "max_candidates": DEFAULT_MAX_CANDIDATES,
            "max_rounds": DEFAULT_MAX_ROUNDS,
            "batch_size": DEFAULT_BATCH_SIZE,
            "max_total_cost": DEFAULT_MAX_TOTAL_COST,
            "max_turnover": r["max_turnover"],
            "min_corr_vol": r["min_corr_vol"],
            "min_corr_size": r["min_corr_size"],
            "prefer_groups": r["prefer_groups"],
            "exclude_groups": r["exclude_groups"],
            "argv": build_propose_command(r, qsuite_bin="qsuite"),
            "command": shlex.join(build_propose_command(r, qsuite_bin="qsuite")),
        }
        for r in selected
    ]
    payload = {
        "mode": "dry_run",
        "batch": args.batch,
        "zero_model_calls": True,
        "route_count": len(cmds),
        "arena6_count": sum(1 for c in cmds if c["arena_id"] == args.arena6_id),
        "arena7_count": sum(1 for c in cmds if c["arena_id"] == args.arena7_id),
        "validation": "PASS",
        "routes": cmds,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.json_out:
        args.json_out.write_text(text, encoding="utf-8")
    print(text)
    print("\n# ---- Copy-paste dry-run CLI commands ----")
    for c in cmds:
        print(f"# [Batch {c['batch']} | {c['slot']}] {c['label']}")
        print(c["command"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
