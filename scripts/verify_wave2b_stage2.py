"""Reproducible read-only acceptance verification script for QSuite Wave 2B Stage 2 (Alpha side).

Covers (strictly read-only, zero proposals / zero study writes / strict blind isolation):
- M1: Proposal #1 (`job_id = 3078`) completion state, hard-cap enforcement
      (`generated_candidates <= 24`, `rounds_completed <= 2`, `stop_reason != budget_cap`,
      wall-clock duration), Arena 4 post-run state (`job_count == 1`, `active_task_count == 0`,
      `is_locked == True`), and CLI cost/task observability check.
- M2 (PR #256 P1 + P2): Post-run watermark zero-leakage reconciliation against
      `docs/experiments/data/wave2b_pr256_prerun_snapshot.json`:
      * Generates / validates metadata-only `wave2b_pr256_postrun_snapshot.json`
        (strictly ZERO `"eval"` keys anywhere in the snapshot JSON).
      * Verifies 100% exact accounting closure:
        `delta_compliant_expr == new_arena4_compliant + rehit_over_watermark_accepted`.
      * Verifies every Arena 4 new factor (`id > 66236`) has `discovery_end_date == "2024-12-31"`
        and `source == "llm"`.
      * Verifies zero historical `> 2024-12-31` factors tightened on Arena 4 rejection.
      * Verifies Arenas 1/2/3 factor totals unchanged and all 10 Arena 1 (`2026-12-04`)
        pure-metadata sentinels intact (ZERO `"eval"` reads on Arena 1/3).
      * Verifies P2 candidate conservation (`generated == accepted + rejected_factors + rejections`)
        and zero `TooComplex` / `stored_equivalent_expr` rebind errors.
- M3 (PR #245 / PR #247): Arena 4 (`2018-01-02..2024-12-31` strictly in-sample)
      admission gate assertions on every `Accepted` factor (`neutralize == "sector_size"`,
      `fee_bps == 15.0`, `end_date <= "2024-12-31"`, `two_sided_turnover <= 0.25`,
      `rank_autocorr_1d >= 0.75`), soft-guidance compliance (`flow_margin`/`event` hit rate,
      zero `fundamental` / `ownership` leakage), and full quality summary.

Strict safety & blind-state discipline:
- Read-only CLI queries ONLY.
- NEVER calls `llm-mine propose/approve/reject/cancel`, `study seed`, `factor eval`,
  `combine run`, or `factor-set create`.
- NEVER reads, prints, or persists any `eval` metric from Arena 1, Arena 3, or any
  `> 2024-12-31` factor.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/verify_wave2b_stage2.py \\
        --write-snapshot docs/experiments/data/wave2b_pr256_postrun_snapshot.json \\
        --out scratch/wave2b_stage2_verify.json
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

OFFICIAL_ARENA_ID = 4
OFFICIAL_ARENA_NAME = "cn_a_sector_size_2018_2024"
PILOT_PROPOSAL_ID = 1
PILOT_JOB_ID = 3078
DEFAULT_PRERUN_SNAPSHOT = Path("docs/experiments/data/wave2b_pr256_prerun_snapshot.json")
DEFAULT_POSTRUN_SNAPSHOT = Path("docs/experiments/data/wave2b_pr256_postrun_snapshot.json")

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


def run_cli_json_allow_error(args: list[str]) -> dict[str, Any]:
    full = [*args, "--json"] if "--json" not in args else list(args)
    rc, out, err = run_cli(full)
    text = out or err
    try:
        parsed = json.loads(text) if text else {}
    except json.JSONDecodeError:
        parsed = {"raw": text}
    return {"rc": rc, "payload": parsed}


def contains_forbidden_key(obj: Any, forbidden: str = "eval") -> bool:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == forbidden or contains_forbidden_key(v, forbidden):
                return True
    elif isinstance(obj, list):
        return any(contains_forbidden_key(item, forbidden) for item in obj)
    return False


def extract_meta(item: dict[str, Any]) -> dict[str, Any]:
    """Extract strictly metadata fields, guaranteeing zero access to `eval`."""
    factor = item.get("factor", item) if isinstance(item, dict) else {}
    return {k: factor.get(k) for k in META_KEYS}


def fetch_all_arena4_factors() -> list[dict[str, Any]]:
    """Fetch all pages of Arena 4 factors (`2018-01-02..2024-12-31` strictly in-sample)."""
    items: list[dict[str, Any]] = []
    offset = 0
    limit = 200
    while True:
        page = run_cli_json(
            ["factor", "list", "--arena", str(OFFICIAL_ARENA_ID), "--limit", str(limit), "--offset", str(offset)]
        )
        batch = page.get("items", [])
        items.extend(batch)
        total = page.get("total", len(items))
        if not batch or len(items) >= total:
            break
        offset += len(batch)
    return items


def fetch_all_arena4_rejections() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    offset = 0
    limit = 200
    while True:
        page = run_cli_json(
            ["mining-arena", "rejections", str(OFFICIAL_ARENA_ID), "--limit", str(limit), "--offset", str(offset)]
        )
        batch = page.get("items", [])
        items.extend(batch)
        total = page.get("total", len(items))
        if not batch or len(items) >= total:
            break
        offset += len(batch)
    return items


def fetch_new_expr_factors_meta(baseline_max_expr_id: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Fetch metadata-only list of all `cn_a` `expr` factors with `id > baseline_max_expr_id`."""
    new_items: list[dict[str, Any]] = []
    latest_5: list[dict[str, Any]] = []
    offset = 0
    limit = 100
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
                new_items.append(meta)
            else:
                stop = True
                break
        if stop or not batch:
            break
        offset += len(batch)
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


def detect_fields_and_groups(expr_toml: str, field_to_group: dict[str, str]) -> tuple[list[str], list[str]]:
    tokens = set(re.findall(r"\b[a-zA-Z_][a-zA-Z0-9_]*\b", expr_toml or ""))
    fields = sorted(t for t in tokens if t in field_to_group)
    groups = sorted({field_to_group[f] for f in fields})
    return fields, groups


def collect_snapshot_and_verify(
    prerun_path: Path,
    postrun_write_path: Path | None,
) -> dict[str, Any]:
    prerun = json.loads(prerun_path.read_text(encoding="utf-8"))
    baseline_wm_expr = prerun["watermark_counts"]["cn_a_le_2024_12_31_exclude_manual_expr"]["total"]
    baseline_nm_expr = prerun["watermark_counts"]["cn_a_exclude_manual_expr"]["total"]
    baseline_max_expr_id = prerun["id_high_water"]["max_factor_id_expr"]

    queries: dict[str, list[str]] = {
        "caps": ["capabilities"],
        "whoami": ["auth", "whoami"],
        "proposal": ["llm-mine", "show", str(PILOT_PROPOSAL_ID)],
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
        "latest_all": ["factor", "list", "--market", "cn_a", "--sort", "id", "--order", "desc", "--limit", "15"],
        "a1_all": ["factor", "list", "--arena", "1", "--limit", "1"],
        "a1_expr": ["factor", "list", "--arena", "1", "--kind", "expr", "--limit", "1"],
        "a2_all": ["factor", "list", "--arena", "2", "--limit", "1"],
        "a2_expr": ["factor", "list", "--arena", "2", "--kind", "expr", "--limit", "1"],
        "a3_all": ["factor", "list", "--arena", "3", "--limit", "1"],
        "a3_expr": ["factor", "list", "--arena", "3", "--kind", "expr", "--limit", "1"],
        "a4_expr": ["factor", "list", "--arena", "4", "--kind", "expr", "--limit", "1"],
    }

    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {k: ex.submit(run_cli_json, v) for k, v in queries.items()}
        res = {k: f.result() for k, f in futs.items()}

    arena4_factors = fetch_all_arena4_factors()
    arena4_rejections = fetch_all_arena4_rejections()
    new_expr_meta, latest_5_expr = fetch_new_expr_factors_meta(baseline_max_expr_id)
    sentinels_post = fetch_sentinel_metadata(prerun["arena1_only_watermark_sentinels"])
    task_show_probe = run_cli_json_allow_error(["tasks", "show", str(PILOT_JOB_ID)])

    caps = res["caps"]
    whoami = res["whoami"]
    proposal = res["proposal"]
    jp = proposal.get("job_progress") or {}
    arena4_show = res["arena4_show"]

    field_to_group = {
        f["name"]: f["field_group"]
        for f in caps.get("factor_dsl", {}).get("builtin_fields", [])
        if "cn_a" in f.get("markets", [])
    }

    # --- M1: Proposal #1 / Job 3078 completion & hard-cap checks ---
    started_at = jp.get("started_at")
    finished_at = jp.get("finished_at")
    duration_sec: float | None = None
    if isinstance(started_at, str) and isinstance(finished_at, str):
        t0 = datetime.fromisoformat(started_at)
        t1 = datetime.fromisoformat(finished_at)
        duration_sec = round((t1 - t0).total_seconds(), 2)

    gen_cands = jp.get("generated_candidates")
    rounds_done = jp.get("rounds_completed")
    acc_count = jp.get("accepted_count")
    stop_reason = jp.get("stop_reason")
    m1_checks = {
        "proposal_status_approved": proposal.get("status") == "approved",
        "job_id_3078": proposal.get("job_id") == PILOT_JOB_ID,
        "job_status_completed": jp.get("job_status") == "completed",
        "stop_reason_valid_non_budget": stop_reason in {"max_rounds", "max_candidates", "completed"},
        "generated_le_24": isinstance(gen_cands, int) and 0 < gen_cands <= 24,
        "rounds_le_2": isinstance(rounds_done, int) and 0 < rounds_done <= 2,
        "max_total_cost_cap_5_00": proposal.get("max_total_cost") == "5.00",
        "approved_model_id_present": proposal.get("approved_model_id") is not None,
        "arena4_job_count_1": arena4_show.get("job_count") == 1,
        "arena4_active_task_count_0": arena4_show.get("active_task_count") == 0,
        "arena4_is_locked_true": arena4_show.get("is_locked") is True,
    }
    m1_pass = all(m1_checks.values())

    # --- M2: PR #256 P1 + P2 watermark reconciliation & zero-leakage ---
    post_wm_expr = res["wm_expr"]["total"]
    post_nm_expr = res["nm_expr"]["total"]
    delta_wm_expr = post_wm_expr - baseline_wm_expr
    delta_nm_expr = post_nm_expr - baseline_nm_expr

    arena4_meta_list = [extract_meta(it) for it in arena4_factors]
    arena4_new = [m for m in arena4_meta_list if isinstance(m["id"], int) and m["id"] > baseline_max_expr_id]
    arena4_rehit = [m for m in arena4_meta_list if isinstance(m["id"], int) and m["id"] <= baseline_max_expr_id]
    arena4_rehit_acc = [m for m in arena4_rehit if m["status"] == "accepted"]
    arena4_rehit_rej = [m for m in arena4_rehit if m["status"] == "rejected"]

    all_new_compliant_llm = all(
        m["discovery_end_date"] == "2024-12-31" and m["source"] == "llm" for m in arena4_new
    )
    new_expr_ids_match_arena4 = sorted(m["id"] for m in new_expr_meta) == sorted(m["id"] for m in arena4_new)

    # Check if any re-hit historical factor was tightened on rejection (0 expected here)
    rehit_rejected_tightened = [
        m for m in arena4_rehit_rej if isinstance(m["discovery_end_date"], str) and m["discovery_end_date"] <= "2024-12-31"
    ]
    rehit_accepted_tightened_count = sum(
        1
        for m in arena4_rehit_acc
        if isinstance(m["discovery_end_date"], str) and m["discovery_end_date"] <= "2024-12-31"
    )
    expected_delta_wm_expr = len(arena4_new) + rehit_accepted_tightened_count
    watermark_closure_exact = delta_wm_expr == expected_delta_wm_expr and delta_nm_expr == len(arena4_new)

    sentinels_all_intact = len(sentinels_post) == 10 and all(s.get("intact") is True for s in sentinels_post)

    # Arenas 1/2/3 unchanged check
    arenas_live_map = {a["arena"]["id"]: a for a in res["arenas_list"].get("items", [])}
    arena_123_unchanged = {}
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

    # P2 candidate conservation & error diagnostics
    arena4_acc_factors = [it for it in arena4_factors if it["factor"]["status"] == "accepted"]
    arena4_rej_factors = [it for it in arena4_factors if it["factor"]["status"] == "rejected"]
    candidate_conservation_exact = (
        isinstance(gen_cands, int)
        and gen_cands == len(arena4_acc_factors) + len(arena4_rej_factors) + len(arena4_rejections)
        and acc_count == len(arena4_acc_factors)
        and arena4_show.get("accepted_factor_count") == len(arena4_acc_factors)
        and arena4_show.get("rejected_factor_count") == len(arena4_rej_factors)
    )

    rejection_reasons = Counter(r.get("reason") for r in arena4_rejections)
    failure_tags: Counter[str] = Counter()
    anomaly_errors: list[dict[str, Any]] = []
    for r in arena4_rejections:
        reason = str(r.get("reason") or "")
        sj_raw = r.get("summary_json") or ""
        if any(tok in (reason + sj_raw).lower() for tok in ("toocomplex", "stored_equivalent_expr", "parse_error", "runtime_error")):
            anomaly_errors.append({"candidate_id": r.get("candidate_id"), "reason": reason, "summary_json": sj_raw})
        if sj_raw:
            sj = json.loads(sj_raw)
            for fl in sj.get("failures", []):
                failure_tags[fl] += 1

    m2_p1_checks = {
        "all_new_arena4_compliant_and_llm": all_new_compliant_llm,
        "new_expr_ids_exact_match_arena4": new_expr_ids_match_arena4,
        "zero_rehit_rejected_tightened": len(rehit_rejected_tightened) == 0,
        "watermark_delta_100pct_closed": watermark_closure_exact,
        "sentinels_10_of_10_intact": sentinels_all_intact,
        "arenas_1_2_3_unchanged": all(arena_123_unchanged.values()),
    }
    m2_p2_checks = {
        "candidate_conservation_exact": candidate_conservation_exact,
        "zero_toocomplex_or_equivalent_expr_errors": len(anomaly_errors) == 0,
        "all_arena_rejections_quality_failed": all(r.get("reason") == "quality_failed" for r in arena4_rejections),
    }

    # --- M3: PR #245 / PR #247 admission gates & soft-guidance audit ---
    accepted_gate_rows: list[dict[str, Any]] = []
    all_accepted_gates_pass = len(arena4_acc_factors) > 0
    for it in arena4_acc_factors:
        f = it["factor"]
        ev = it["eval"]
        fields, parsed_groups = detect_fields_and_groups(f.get("expr_toml", ""), field_to_group)
        gates = {
            "neutralize_sector_size": ev.get("neutralize") == "sector_size",
            "fee_bps_15": ev.get("fee_bps") == 15.0,
            "end_date_le_2024_12_31": isinstance(ev.get("end_date"), str) and ev["end_date"] <= "2024-12-31",
            "two_sided_turnover_le_0_25": isinstance(ev.get("two_sided_turnover"), (int, float))
            and ev["two_sided_turnover"] <= 0.25,
            "rank_autocorr_1d_ge_0_75": isinstance(ev.get("rank_autocorr_1d"), (int, float))
            and ev["rank_autocorr_1d"] >= 0.75,
        }
        all_accepted_gates_pass = all_accepted_gates_pass and all(gates.values())
        accepted_gate_rows.append(
            {
                "id": f["id"],
                "name": f["name"],
                "source_model": f.get("source_model"),
                "field_groups": f.get("field_groups"),
                "parsed_groups": parsed_groups,
                "parsed_fields": fields,
                "gates": gates,
                "metrics": {
                    "start_date": ev.get("start_date"),
                    "end_date": ev.get("end_date"),
                    "neutralize": ev.get("neutralize"),
                    "fee_bps": ev.get("fee_bps"),
                    "two_sided_turnover": ev.get("two_sided_turnover"),
                    "rank_autocorr_1d": ev.get("rank_autocorr_1d"),
                    "rank_ic_1d": ev.get("rank_ic_1d"),
                    "rank_ic_5d": ev.get("rank_ic_5d"),
                    "rank_ic_20d": ev.get("rank_ic_20d"),
                    "rank_ic_ir_5d": ev.get("rank_ic_ir_5d"),
                    "top5_ann_excess_5d": ev.get("top5_ann_excess_5d"),
                    "top5_ir_5d": ev.get("top5_ir_5d"),
                    "top10_ann_excess_5d": ev.get("top10_ann_excess_5d"),
                    "top10_one_sided_turnover_5d": ev.get("top10_one_sided_turnover_5d"),
                    "ann_excess_return": ev.get("ann_excess_return"),
                    "ir": ev.get("ir"),
                    "fitness": ev.get("fitness"),
                    "margin_bps": ev.get("margin_bps"),
                    "monotonicity": ev.get("monotonicity"),
                    "coverage": ev.get("coverage"),
                    "corr_size": ev.get("corr_size"),
                    "corr_vol": ev.get("corr_vol"),
                    "corr_liq": ev.get("corr_liq"),
                    "max_drawdown": ev.get("max_drawdown"),
                },
            }
        )

    # Guidance & field_group audit across ALL 16 candidates
    group_counts_all: Counter[str] = Counter()
    group_counts_acc: Counter[str] = Counter()
    preferred_hit_all = 0
    preferred_hit_acc = 0
    forbidden_fund_hits = 0
    forbidden_own_hits = 0
    source_models: Counter[str] = Counter()
    rejected_turnover_evidence: list[dict[str, Any]] = []

    for it in arena4_factors:
        f = it["factor"]
        ev = it["eval"]
        _, pgroups = detect_fields_and_groups(f.get("expr_toml", ""), field_to_group)
        gset = set(pgroups) | set(f.get("field_groups") or [])
        source_models[str(f.get("source_model"))] += 1
        for g in gset:
            group_counts_all[g] += 1
            if f["status"] == "accepted":
                group_counts_acc[g] += 1
        if gset & {"flow_margin", "event"}:
            preferred_hit_all += 1
            if f["status"] == "accepted":
                preferred_hit_acc += 1
        if "fundamental" in gset:
            forbidden_fund_hits += 1
        if "ownership" in gset:
            forbidden_own_hits += 1
        if (
            f["status"] == "rejected"
            and isinstance(ev.get("two_sided_turnover"), (int, float))
            and ev["two_sided_turnover"] > 0.25
        ):
            rejected_turnover_evidence.append(
                {
                    "id": f["id"],
                    "name": f["name"],
                    "two_sided_turnover": ev["two_sided_turnover"],
                    "rank_autocorr_1d": ev.get("rank_autocorr_1d"),
                    "in_tightened_band_0_25_to_0_35": 0.25 < ev["two_sided_turnover"] <= 0.35,
                }
            )

    for r in arena4_rejections:
        _, pgroups = detect_fields_and_groups(r.get("expr_toml", ""), field_to_group)
        gset = set(pgroups)
        source_models[str(r.get("source_model"))] += 1
        for g in gset:
            group_counts_all[g] += 1
        if gset & {"flow_margin", "event"}:
            preferred_hit_all += 1
        if "fundamental" in gset:
            forbidden_fund_hits += 1
        if "ownership" in gset:
            forbidden_own_hits += 1

    m3_checks = {
        "all_accepted_gates_pass": all_accepted_gates_pass,
        "zero_fundamental_leakage": forbidden_fund_hits == 0,
        "zero_ownership_leakage": forbidden_own_hits == 0,
        "preferred_groups_hit_rate_ge_50pct": (preferred_hit_all / max(gen_cands or 1, 1)) >= 0.50,
    }

    # --- Build strictly metadata-only post-run snapshot JSON (ZERO "eval" keys!) ---
    arena_factor_totals = {
        1: (res["a1_all"], res["a1_expr"]),
        2: (res["a2_all"], res["a2_expr"]),
        3: (res["a3_all"], res["a3_expr"]),
        4: (
            {
                "total": len(arena4_factors),
                "status_counts": {
                    "accepted": len(arena4_acc_factors),
                    "draft": 0,
                    "evaluated": 0,
                    "rejected": len(arena4_rej_factors),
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
                "min_margin_bps": a["min_margin_bps"],
                "job_count": live["job_count"],
                "gp_run_count": live["gp_run_count"],
                "gru_run_count": live["gru_run_count"],
                "active_task_count": live["active_task_count"],
                "is_locked": arena4_show.get("is_locked") if aid == OFFICIAL_ARENA_ID else live.get("is_locked"),
                "accepted_factor_count": live["accepted_factor_count"],
                "rejected_factor_count": live["rejected_factor_count"],
                "factor_list_total": fl_all["total"],
                "factor_list_status_counts": fl_all["status_counts"],
                "factor_list_expr_total": fl_expr["total"],
                "factor_list_expr_status_counts": fl_expr["status_counts"],
            }
        )

    latest_all_meta = [extract_meta(it) for it in res["latest_all"].get("items", [])]
    postrun_snapshot: dict[str, Any] = {
        "captured_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "purpose": (
            "Wave 2B Stage 2 post-run watermark snapshot for PR #256 zero-leakage reconciliation "
            "(strictly metadata-only, ZERO eval keys anywhere in snapshot)"
        ),
        "baseline_snapshot_path": str(prerun_path),
        "environment": {
            "server_build_id": caps.get("build_id"),
            "server_version": caps.get("server_version"),
            "protocol_version": caps.get("protocol_version"),
            "auth_role": whoami.get("role"),
            "auth_username": whoami.get("username"),
        },
        "proposal_1_completion": {
            "proposal_id": proposal.get("id"),
            "job_id": proposal.get("job_id"),
            "status": proposal.get("status"),
            "approved_model_id": proposal.get("approved_model_id"),
            "observed_source_models": dict(source_models),
            "job_progress": jp,
            "duration_seconds": duration_sec,
            "max_candidates": proposal.get("max_candidates"),
            "max_rounds": proposal.get("max_rounds"),
            "max_two_sided_turnover": proposal.get("max_two_sided_turnover"),
            "max_total_cost": proposal.get("max_total_cost"),
        },
        "watermark_counts": {
            "cn_a_le_2024_12_31_exclude_manual_all": {
                "total": res["wm_all"]["total"],
                "status_counts": res["wm_all"]["status_counts"],
            },
            "cn_a_le_2024_12_31_exclude_manual_expr": {
                "total": res["wm_expr"]["total"],
                "status_counts": res["wm_expr"]["status_counts"],
            },
            "cn_a_exclude_manual_all": {
                "total": res["nm_all"]["total"],
                "status_counts": res["nm_all"]["status_counts"],
            },
            "cn_a_exclude_manual_expr": {
                "total": res["nm_expr"]["total"],
                "status_counts": res["nm_expr"]["status_counts"],
            },
            "cn_a_all_sources_all": {
                "total": res["all_all"]["total"],
                "status_counts": res["all_all"]["status_counts"],
            },
            "cn_a_all_sources_expr": {
                "total": res["all_expr"]["total"],
                "status_counts": res["all_expr"]["status_counts"],
            },
        },
        "arenas": arenas_snap,
        "id_high_water": {
            "max_factor_id_all": latest_all_meta[0]["id"] if latest_all_meta else None,
            "latest_10_factors_all": latest_all_meta[:10],
            "max_factor_id_expr": latest_5_expr[0]["id"] if latest_5_expr else None,
            "latest_5_factors_expr": latest_5_expr,
            "new_expr_factors_gt_baseline_66236": sorted(new_expr_meta, key=lambda x: x["id"]),
        },
        "arena4_factors_metadata": sorted(arena4_meta_list, key=lambda x: x["id"]),
        "arena4_rejections_metadata": [
            {
                "candidate_id": r.get("candidate_id"),
                "reason": r.get("reason"),
                "origin": r.get("origin"),
                "source_model": r.get("source_model"),
                "promoted_factor_id": r.get("promoted_factor_id"),
                "created_at": r.get("created_at"),
                "failures": json.loads(r["summary_json"]).get("failures", []) if r.get("summary_json") else [],
            }
            for r in sorted(arena4_rejections, key=lambda x: x.get("candidate_id", 0))
        ],
        "arena1_only_watermark_sentinels_postrun": sentinels_post,
        "watermark_reconciliation": {
            "baseline_cn_a_le_2024_12_31_exclude_manual_expr": baseline_wm_expr,
            "postrun_cn_a_le_2024_12_31_exclude_manual_expr": post_wm_expr,
            "delta_compliant_expr": delta_wm_expr,
            "baseline_cn_a_exclude_manual_expr": baseline_nm_expr,
            "postrun_cn_a_exclude_manual_expr": post_nm_expr,
            "delta_non_manual_expr": delta_nm_expr,
            "new_arena4_compliant_count": len(arena4_new),
            "rehit_historical_count": len(arena4_rehit),
            "rehit_historical_accepted_count": len(arena4_rehit_acc),
            "rehit_historical_rejected_count": len(arena4_rehit_rej),
            "rehit_over_watermark_accepted_tightened": rehit_accepted_tightened_count,
            "rehit_over_watermark_rejected_tightened": len(rehit_rejected_tightened),
            "expected_delta_compliant_expr": expected_delta_wm_expr,
            "closure_exact": watermark_closure_exact,
        },
    }

    no_eval_in_postrun_snapshot = not contains_forbidden_key(postrun_snapshot, "eval")
    m2_p1_checks["postrun_snapshot_zero_eval_keys"] = no_eval_in_postrun_snapshot

    if postrun_write_path is not None:
        if not no_eval_in_postrun_snapshot:
            raise RuntimeError("Blind-state guard triggered: postrun snapshot contained forbidden 'eval' key")
        postrun_write_path.parent.mkdir(parents=True, exist_ok=True)
        postrun_write_path.write_text(
            json.dumps(postrun_snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    m2_p1_pass = all(m2_p1_checks.values())
    m2_p2_pass = all(m2_p2_checks.values())
    m3_pass = all(m3_checks.values())

    summary = {
        "M1_completion_and_caps": m1_pass,
        "M2_P1_watermark_zero_leakage": m2_p1_pass,
        "M2_P2_equivalent_expr_and_conservation": m2_p2_pass,
        "M3_gates_and_guidance": m3_pass,
    }
    return {
        "summary": summary,
        "M1": {
            "pass": m1_pass,
            "checks": m1_checks,
            "duration_seconds": duration_sec,
            "seconds_per_candidate": round(duration_sec / gen_cands, 2) if duration_sec and gen_cands else None,
            "seconds_per_accepted": round(duration_sec / acc_count, 2) if duration_sec and acc_count else None,
            "observed_source_models": dict(source_models),
            "cli_observability_note": {
                "llm_mine_show_has_actual_cost": "actual_cost" in proposal or "total_cost" in jp,
                "llm_mine_show_has_tokens": "total_tokens" in jp or "output_tokens" in jp,
                "tasks_show_3078_probe": task_show_probe,
            },
            "proposal": proposal,
        },
        "M2_P1": {
            "pass": m2_p1_pass,
            "checks": m2_p1_checks,
            "reconciliation": postrun_snapshot["watermark_reconciliation"],
            "arena_123_unchanged": arena_123_unchanged,
            "sentinels_intact_count": sum(1 for s in sentinels_post if s.get("intact")),
        },
        "M2_P2": {
            "pass": m2_p2_pass,
            "checks": m2_p2_checks,
            "candidate_breakdown": {
                "generated_candidates": gen_cands,
                "accepted_factors": len(arena4_acc_factors),
                "rejected_factors": len(arena4_rej_factors),
                "arena_rejections": len(arena4_rejections),
            },
            "rejection_reasons": dict(rejection_reasons),
            "failure_tags": dict(failure_tags),
            "anomaly_errors": anomaly_errors,
        },
        "M3": {
            "pass": m3_pass,
            "checks": m3_checks,
            "acceptance_rate": round(len(arena4_acc_factors) / max(gen_cands or 1, 1), 4),
            "preferred_groups_hit_all": f"{preferred_hit_all}/{gen_cands}",
            "preferred_groups_hit_accepted": f"{preferred_hit_acc}/{len(arena4_acc_factors)}",
            "group_counts_all_16": dict(group_counts_all),
            "group_counts_accepted_2": dict(group_counts_acc),
            "forbidden_hits": {"fundamental": forbidden_fund_hits, "ownership": forbidden_own_hits},
            "rejected_turnover_gt_0_25_evidence": rejected_turnover_evidence,
            "accepted_factors": accepted_gate_rows,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Verify QSuite Wave 2B Stage 2 Alpha-side acceptance gates (strictly read-only)."
    )
    parser.add_argument(
        "--prerun-snapshot",
        type=Path,
        default=DEFAULT_PRERUN_SNAPSHOT,
        help="Path to PR #256 pre-run watermark baseline snapshot JSON.",
    )
    parser.add_argument(
        "--write-snapshot",
        type=Path,
        default=None,
        help="Optional path to write metadata-only PR #256 post-run snapshot JSON.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional path to write full Stage 2 verification output JSON.",
    )
    args = parser.parse_args()

    result = collect_snapshot_and_verify(args.prerun_snapshot, args.write_snapshot)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(json.dumps(result["summary"], indent=2))
    if not all(result["summary"].values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
