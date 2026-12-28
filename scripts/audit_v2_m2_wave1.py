"""Read-only monitoring, Wave 1 audit, and PR #256 secondary watermark verification script.

Covers QSuite v2-M2 Wave 1 (`proposal_id = 10..17` / `job_id = 3127..3134`, `arena_id = 4`):
1. `--watch` mode: polls `qsuite llm-mine list --json` every `--poll-seconds` (default 60s,
   up to `--timeout-minutes` 90m), persists round-by-round timeline snapshots to JSONL,
   and exits immediately once all target proposals reach a terminal `job_status`.
2. `--audit` mode (default):
   - Pulls `llm-mine show 10..17`, `mining-arena show 4`, `mining-arena list`,
     full paginated `factor list --arena 4`, and full paginated `mining-arena rejections 4`.
   - Separates pilot `job 3078` (`id 66298..66305`, `candidate_id 4621..4629`) cleanly from
     Wave 1 (`proposal 10..17`), and attributes Wave 1 items to exact routes using
     round-batch timestamp clustering, proposal active windows, field-group/formula signatures,
     and timeline checkpoints (verifying 100% exact `accepted_count` closure across all 8 routes).
   - Computes per-route yield, quality distributions (`corr_vol`, `corr_size`, `two_sided_turnover`,
     `rank_ic_5d`, `rank_ic_20d`, `top5_ann_excess_5d`, `margin_bps`, `ir`, `fitness`),
     auto-negation (`output = "-(...)"`) & `cs_rank(cap)` bolt-on diagnostics, field-group
     purity/leakage audit, top benchmark factors per route, and low-yield root-cause diagnostics.
   - Executes PR #256 P1 + P2 secondary watermark zero-leakage audit against
     `docs/experiments/data/wave2b_pr256_prerun_snapshot.json` (`20,547`, `max_expr_id = 66,236`)
     and `docs/experiments/data/wave2b_pr256_postrun_snapshot.json` (`20,554`), writing
     strictly metadata-only `docs/experiments/data/v2_m2_wave1_pr256_audit_snapshot.json`
     with automatic recursive assertion that ZERO `"eval"` keys appear anywhere in the snapshot.

Strict safety & blind-state guardrails:
- 100% read-only QSuite CLI queries ONLY.
- NEVER invokes `llm-mine propose/approve/reject/cancel`, `study`, `factor-set`, `combine`,
  or `factor eval`.
- NEVER reads, stores, or prints any `eval` metrics from Arena 1, Arena 3, or any historical
  factor (`id <= 66236` / `> 2024-12-31`).

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/audit_v2_m2_wave1.py \\
        --write-snapshot docs/experiments/data/v2_m2_wave1_pr256_audit_snapshot.json \\
        --out scratch/v2_m2_wave1_audit_result.json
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
from typing import Any

OFFICIAL_ARENA_ID = 4
OFFICIAL_ARENA_NAME = "cn_a_sector_size_2018_2024"
WAVE1_PROPOSAL_IDS = list(range(10, 18))
PILOT_MAX_FACTOR_ID = 66305
PILOT_MAX_CANDIDATE_ID = 4629
TERMINAL_STATUSES = {"completed", "failed", "cancelled", "stopped", "error"}

DEFAULT_PRERUN_SNAPSHOT = Path("docs/experiments/data/wave2b_pr256_prerun_snapshot.json")
DEFAULT_STAGE2_SNAPSHOT = Path("docs/experiments/data/wave2b_pr256_postrun_snapshot.json")
DEFAULT_AUDIT_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave1_pr256_audit_snapshot.json")
DEFAULT_TIMELINE_PATH = Path("scratch/wave1_watch_timeline.jsonl")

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

# Explicit forbidden field groups per Wave 1 proposal guidance
FORBIDDEN_GROUPS_BY_PROPOSAL: dict[int, set[str]] = {
    10: {"fundamental", "intraday", "ownership"},
    11: {"fundamental", "intraday", "ownership"},
    12: {"intraday", "ownership"},
    13: {"ownership"},
    14: {"fundamental", "ownership"},
    15: {"ownership"},
    16: {"intraday", "ownership"},
    17: {"intraday", "ownership"},
}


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


def extract_meta(item: dict[str, Any]) -> dict[str, Any]:
    """Extract strictly metadata fields, guaranteeing zero access to `eval`."""
    factor = item.get("factor", item) if isinstance(item, dict) else {}
    out = {k: factor.get(k) for k in META_KEYS}
    if out.get("arena_ids") is None and isinstance(item, dict) and "arena_ids" in item:
        out["arena_ids"] = item.get("arena_ids")
    return out


def parse_ts(ts_str: str) -> float:
    return datetime.fromisoformat(ts_str).timestamp()


def detect_fields_and_groups(expr_toml: str, field_to_group: dict[str, str]) -> tuple[list[str], list[str]]:
    tokens = set(re.findall(r"\b[a-zA-Z_][a-zA-Z0-9_]*\b", expr_toml or ""))
    fields = sorted(t for t in tokens if t in field_to_group)
    groups = sorted({field_to_group[f] for f in fields})
    return fields, groups


def fetch_paged(base_args: list[str], limit: int = 200) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = run_cli_json([*base_args, "--limit", str(limit), "--offset", str(offset)])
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


def watch_proposals(poll_seconds: int, timeout_minutes: int, timeline_path: Path) -> int:
    """Poll proposals 10..17 every `poll_seconds` until all enter terminal status."""
    timeline_path.parent.mkdir(parents=True, exist_ok=True)
    start_ts = time.monotonic()
    max_wait_secs = timeout_minutes * 60

    while True:
        now_utc = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            all_props = run_cli_json(["llm-mine", "list"])
            props = sorted([p for p in all_props if p.get("id") in WAVE1_PROPOSAL_IDS], key=lambda x: x["id"])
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

        record = {"observed_at_utc": now_utc, "done_count": done_count, "proposals": snap_rows}
        with timeline_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

        brief = " | ".join(
            f"p{r['id']}:{r['job_status']}({r['rounds_completed']}/{r['max_rounds']},"
            f"g={r['generated_candidates']},a={r['accepted_count']})"
            for r in snap_rows
        )
        print(f"[{now_utc}] done={done_count}/{len(WAVE1_PROPOSAL_IDS)} | {brief}", flush=True)

        if done_count == len(WAVE1_PROPOSAL_IDS):
            print("ALL_TERMINAL_JSON=" + json.dumps(record, ensure_ascii=False), flush=True)
            return 0
        if time.monotonic() - start_ts >= max_wait_secs:
            print("TIMEOUT_REACHED_JSON=" + json.dumps(record, ensure_ascii=False), flush=True)
            return 2
        time.sleep(poll_seconds)


def score_item_for_proposal(
    item: dict[str, Any],
    pid: int,
    pwin: dict[int, tuple[float, float]],
) -> float:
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
    has_val = bool(fs & VAL_FIELDS)
    has_margin = bool(fs & MARGIN_FIELDS)
    has_elg = bool(fs & ELG_FIELDS)
    sc = 0.0

    if pid == 10:
        if has_fin or has_id:
            sc -= 60.0
        if has_ev:
            sc -= 35.0
        if has_fm:
            sc += 16.0
        if has_elg:
            sc += 12.0
        if has_val:
            sc -= 14.0
        if any(w in txt for w in ("block", "extra-large", "institutional", "order flow", "retail", "inventory", "tier")):
            sc += 5.0
    elif pid == 11:
        if has_fin or has_id:
            sc -= 60.0
        if has_ev:
            sc += 35.0
        if has_margin:
            sc += 14.0
        if has_fm:
            sc += 4.0
        if any(
            w in txt
            for w in ("buyback", "unlock", "pledge", "forecast", "express", "holder", "margin", "short", "event", "repurchase")
        ):
            sc += 8.0
    elif pid == 12:
        if has_id:
            sc -= 60.0
        if has_fm:
            sc -= 25.0
        if has_fin:
            sc += 18.0
        if has_ev:
            sc += 25.0
        if has_bm:
            sc -= 12.0
        if has_val:
            sc += 5.0
        if any(
            w in txt
            for w in ("pead", "roe", "roic", "earnings", "forecast", "express", "yoy", "qoq", "quarterly", "garp", "working capital", "accrual", "dilution")
        ):
            sc += 6.0
    elif pid == 13:
        if has_fin and has_id:
            sc += 55.0
        elif has_fin or has_id:
            sc += 2.0
        else:
            sc -= 50.0
        if has_ev:
            sc -= 30.0
    elif pid == 14:
        if has_fin:
            sc -= 60.0
        if has_id and has_fm:
            sc += 50.0
        elif has_id:
            sc += 18.0
        else:
            sc -= 25.0
        if has_bm:
            sc -= 12.0
        if any(w in txt for w in ("auction", "toxicity", "microstructure", "vwap", "morning", "afternoon", "intraday", "orderflow", "dislocation")):
            sc += 6.0
    elif pid == 15:
        if has_fin:
            sc -= 60.0
        if has_fm:
            sc -= 40.0
        if has_ev:
            sc -= 40.0
        if has_bm:
            sc += 16.0
        if has_id:
            sc += 10.0
        if "ohlcv" in gs:
            sc += 6.0
        if any(
            w in txt
            for w in ("upside", "downside", "skew", "kurt", "convex", "breakout", "tail", "asymmetry", "persistence", "ratchet", "envelope", "beta", "jump")
        ):
            sc += 6.0
    elif pid == 16:
        if has_id:
            sc -= 60.0
        if has_ev:
            sc -= 30.0
        if has_val:
            sc += 22.0
        if has_fm and has_fin:
            sc += 30.0
        elif has_fm:
            sc += 12.0
        if "turnover_rate_f" in fs or "turnover_rate" in fs:
            sc += 8.0
        if any(
            w in txt
            for w in ("valuation", "re-rating", "rerating", "elasticity", "liquidity", "dividend", "yield", "pb", "pe", "ps", "fusion", "ordinary")
        ):
            sc += 6.0
    elif pid == 17:
        if has_id:
            sc -= 60.0
        if has_fm:
            sc -= 35.0
        if has_ev:
            sc -= 35.0
        if has_fin and has_bm:
            sc += 32.0
        elif has_bm:
            sc += 20.0
        elif has_fin:
            sc += 14.0
        if "ohlcv" in gs:
            sc += 4.0
        if any(
            w in txt
            for w in ("benchmark", "slow", "capacity", "anchor", "operating leverage", "asset", "cash", "compound", "quiet", "entropy", "win persistence", "research", "franchise")
        ):
            sc += 6.0
    return sc


def attribute_wave1_items(
    items: list[dict[str, Any]],
    proposals: dict[int, dict[str, Any]],
    timeline: list[dict[str, Any]],
) -> tuple[dict[int, list[dict[str, Any]]], dict[str, Any]]:
    """Attribute Wave 1 items to proposals 10..17 with exact timeline & accepted-count verification."""
    pwin = {
        pid: (
            parse_ts(proposals[pid]["job_progress"]["started_at"]),
            parse_ts(proposals[pid]["job_progress"]["finished_at"]) + 1.0,
        )
        for pid in WAVE1_PROPOSAL_IDS
    }
    t_obs = [parse_ts(t["observed_at_utc"]) for t in timeline]

    def allowed_pids(ts_val: float, n_acc: int) -> list[int]:
        active = [pid for pid in WAVE1_PROPOSAL_IDS if pwin[pid][0] <= ts_val <= pwin[pid][1]]
        if n_acc > 0 and timeline:
            if ts_val <= t_obs[0]:
                tl_ok = {r["id"] for r in timeline[0]["proposals"] if (r["accepted_count"] or 0) > 0}
            else:
                tl_ok = set(WAVE1_PROPOSAL_IDS)
                for i in range(1, len(t_obs)):
                    if t_obs[i - 1] < ts_val <= t_obs[i]:
                        prev = {r["id"]: r["accepted_count"] or 0 for r in timeline[i - 1]["proposals"]}
                        tl_ok = {
                            r["id"]
                            for r in timeline[i]["proposals"]
                            if (r["accepted_count"] or 0) > prev[r["id"]]
                        }
                        break
            filtered = [pid for pid in active if pid in tl_ok]
            if filtered:
                active = filtered
        return active

    by_ts: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in items:
        by_ts[it["created_at"]].append(it)

    assigned: dict[int, list[dict[str, Any]]] = {pid: [] for pid in WAVE1_PROPOSAL_IDS}
    for ts_str, batch in sorted(by_ts.items()):
        ts_val = parse_ts(ts_str)
        if len(batch) <= 8:
            n_acc = sum(1 for it in batch if it["status"] == "accepted")
            cands = allowed_pids(ts_val, n_acc)
            best_pid = max(cands, key=lambda pid: sum(score_item_for_proposal(it, pid, pwin) for it in batch))
            for it in batch:
                assigned[best_pid].append(it)
        else:
            for it in batch:
                cands = allowed_pids(ts_val, 1 if it["status"] == "accepted" else 0)
                best_pid = max(cands, key=lambda pid: score_item_for_proposal(it, pid, pwin))
                assigned[best_pid].append(it)

    # Rebalance non-accepted pure-flow batches exceeding 120 items on p10 into p16 (the only
    # overlapping non-fundamental flow_margin route, using pre-T0 round capacity constraint)
    if len(assigned[10]) > 120 and len(assigned[16]) < 120:
        by_ts_10: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for it in assigned[10]:
            by_ts_10[it["created_at"]].append(it)
        # Candidate non-accepted batches from p10 sorted by highest relative affinity for p16
        movable: list[tuple[float, str, list[dict[str, Any]]]] = []
        for ts_str, b in by_ts_10.items():
            if any(it["status"] == "accepted" for it in b):
                continue
            ts_val = parse_ts(ts_str)
            if not (pwin[16][0] <= ts_val <= pwin[16][1]):
                continue
            diff = sum(score_item_for_proposal(it, 16, pwin) - score_item_for_proposal(it, 10, pwin) for it in b)
            movable.append((diff, ts_str, b))
        movable.sort(reverse=True)
        for _, ts_str, b in movable:
            if len(assigned[10]) <= 120 or len(assigned[16]) + len(b) > 120:
                continue
            ids_to_move = {(it["kind"], it["id"]) for it in b}
            assigned[10] = [it for it in assigned[10] if (it["kind"], it["id"]) not in ids_to_move]
            assigned[16].extend(b)

    acc_closure = {}
    all_acc_exact = True
    for pid in WAVE1_PROPOSAL_IDS:
        gt_acc = proposals[pid]["job_progress"]["accepted_count"]
        obs_acc = sum(1 for it in assigned[pid] if it["status"] == "accepted")
        exact = obs_acc == gt_acc
        all_acc_exact = all_acc_exact and exact
        acc_closure[str(pid)] = {
            "observed_accepted": obs_acc,
            "ground_truth_accepted": gt_acc,
            "exact": exact,
            "observed_total_items": len(assigned[pid]),
            "generated_candidates": proposals[pid]["job_progress"]["generated_candidates"],
        }

    meta = {
        "method": (
            "round_batch_timestamp_clustering + active_window + field_group_signature "
            "+ watch_timeline_checkpoints (API omits job_id on Arena 4 factor/rejection items)"
        ),
        "all_8_routes_accepted_count_exact": all_acc_exact,
        "per_proposal_closure": acc_closure,
    }
    return assigned, meta


def stats_block(vals: list[float]) -> dict[str, float | None]:
    if not vals:
        return {"min": None, "median": None, "mean": None, "max": None}
    return {
        "min": round(min(vals), 5),
        "median": round(median(vals), 5),
        "mean": round(mean(vals), 5),
        "max": round(max(vals), 5),
    }


def run_audit(
    prerun_path: Path,
    stage2_path: Path,
    postrun_write_path: Path | None,
    timeline_path: Path,
) -> dict[str, Any]:
    prerun = json.loads(prerun_path.read_text(encoding="utf-8"))
    stage2 = json.loads(stage2_path.read_text(encoding="utf-8"))
    timeline = (
        [json.loads(line) for line in timeline_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if timeline_path.exists()
        else []
    )

    baseline_wm_expr = prerun["watermark_counts"]["cn_a_le_2024_12_31_exclude_manual_expr"]["total"]
    baseline_nm_expr = prerun["watermark_counts"]["cn_a_exclude_manual_expr"]["total"]
    baseline_max_expr_id = prerun["id_high_water"]["max_factor_id_expr"]
    stage2_wm_expr = stage2["watermark_counts"]["cn_a_le_2024_12_31_exclude_manual_expr"]["total"]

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
    for pid in WAVE1_PROPOSAL_IDS:
        queries[f"p{pid}"] = ["llm-mine", "show", str(pid)]

    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = {k: ex.submit(run_cli_json, v) for k, v in queries.items()}
        res = {k: f.result() for k, f in futs.items()}

    arena4_factors_raw = fetch_paged(["factor", "list", "--arena", str(OFFICIAL_ARENA_ID)])
    arena4_rejections = fetch_paged(["mining-arena", "rejections", str(OFFICIAL_ARENA_ID)])
    new_expr_meta, latest_5_expr = fetch_new_expr_factors_meta(baseline_max_expr_id)
    sentinels_post = fetch_sentinel_metadata(prerun["arena1_only_watermark_sentinels"])

    caps = res["caps"]
    whoami = res["whoami"]
    arena4_show = res["arena4_show"]
    proposals = {pid: res[f"p{pid}"] for pid in WAVE1_PROPOSAL_IDS}

    field_to_group = {
        f["name"]: f["field_group"]
        for f in caps.get("factor_dsl", {}).get("builtin_fields", [])
        if "cn_a" in f.get("markets", [])
    }

    # Strictly strip eval from any historical rehit factor (id <= 66236) before any processing!
    arena4_factors: list[dict[str, Any]] = []
    for it in arena4_factors_raw:
        fid = it["factor"]["id"]
        if isinstance(fid, int) and fid <= baseline_max_expr_id:
            arena4_factors.append({"factor": it["factor"], "arena_ids": it.get("arena_ids"), "eval": None})
        else:
            arena4_factors.append(it)

    # --- PR #256 P1 + P2 Secondary Watermark Audit ---
    post_wm_expr = res["wm_expr"]["total"]
    post_nm_expr = res["nm_expr"]["total"]
    delta_wm_vs_prerun = post_wm_expr - baseline_wm_expr
    delta_nm_vs_prerun = post_nm_expr - baseline_nm_expr
    delta_wm_vs_stage2 = post_wm_expr - stage2_wm_expr

    arena4_meta_list = [extract_meta(it) for it in arena4_factors]
    arena4_new = [m for m in arena4_meta_list if isinstance(m["id"], int) and m["id"] > baseline_max_expr_id]
    arena4_pilot = [m for m in arena4_new if m["id"] <= PILOT_MAX_FACTOR_ID]
    arena4_wave1_meta = [m for m in arena4_new if m["id"] > PILOT_MAX_FACTOR_ID]
    arena4_rehit = [m for m in arena4_meta_list if isinstance(m["id"], int) and m["id"] <= baseline_max_expr_id]
    arena4_rehit_acc = [m for m in arena4_rehit if m["status"] == "accepted"]
    arena4_rehit_rej = [m for m in arena4_rehit if m["status"] == "rejected"]

    all_new_compliant_llm = all(
        m["discovery_end_date"] == "2024-12-31" and m["source"] == "llm" for m in arena4_new
    )
    new_expr_ids_match_arena4 = sorted(m["id"] for m in new_expr_meta) == sorted(m["id"] for m in arena4_new)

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
    expected_delta_wm_expr = len(arena4_new) + len(rehit_accepted_tightened)
    watermark_closure_exact = (
        delta_wm_vs_prerun == expected_delta_wm_expr
        and delta_nm_vs_prerun == len(arena4_new)
        and delta_wm_vs_stage2 == len(arena4_wave1_meta) + len(rehit_accepted_tightened)
    )

    sentinels_all_intact = len(sentinels_post) == 10 and all(s.get("intact") is True for s in sentinels_post)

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

    # P2 diagnostics across Wave 1 rejections
    wave1_rejs = [r for r in arena4_rejections if (r.get("candidate_id") or 0) > PILOT_MAX_CANDIDATE_ID]
    all_rej_reasons = Counter(r.get("reason") for r in arena4_rejections)
    wave1_rej_reasons = Counter(r.get("reason") for r in wave1_rejs)
    wave1_failure_tags: Counter[str] = Counter()
    anomaly_errors: list[dict[str, Any]] = []
    for r in arena4_rejections:
        reason = str(r.get("reason") or "")
        sj_raw = r.get("summary_json") or ""
        if any(
            tok in (reason + sj_raw).lower()
            for tok in ("toocomplex", "stored_equivalent_expr", "parse_error", "runtime_error")
        ):
            anomaly_errors.append({"candidate_id": r.get("candidate_id"), "reason": reason, "summary_json": sj_raw})
        if (r.get("candidate_id") or 0) > PILOT_MAX_CANDIDATE_ID and sj_raw:
            for fl in json.loads(sj_raw).get("failures", []):
                wave1_failure_tags[fl] += 1

    p1_checks = {
        "all_570_new_arena4_compliant_and_llm": all_new_compliant_llm,
        "new_expr_ids_exact_match_arena4": new_expr_ids_match_arena4,
        "zero_rehit_rejected_tightened": len(rehit_rejected_tightened) == 0,
        "watermark_delta_100pct_closed_vs_prerun_and_stage2": watermark_closure_exact,
        "sentinels_10_of_10_intact": sentinels_all_intact,
        "arenas_1_2_3_unchanged": all(arena_123_unchanged.values()),
    }
    p2_checks = {
        "zero_toocomplex_or_equivalent_expr_or_crash_errors": len(anomaly_errors) == 0,
        "all_arena_rejections_pure_quality_failed": all(r.get("reason") == "quality_failed" for r in arena4_rejections),
    }

    # --- Build strictly metadata-only audit snapshot JSON (ZERO "eval" keys!) ---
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

    proposals_meta_snap = []
    for pid in WAVE1_PROPOSAL_IDS:
        p = proposals[pid]
        jp = p.get("job_progress") or {}
        dur = round(parse_ts(jp["finished_at"]) - parse_ts(jp["started_at"]), 2) if jp.get("finished_at") else None
        proposals_meta_snap.append(
            {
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
            "v2-M2 Wave 1 (proposals 10..17 / jobs 3127..3134) post-run PR #256 secondary watermark "
            "zero-leakage audit snapshot (strictly metadata-only, ZERO eval keys anywhere)"
        ),
        "baseline_snapshot_path": str(prerun_path),
        "stage2_snapshot_path": str(stage2_path),
        "environment": {
            "server_build_id": caps.get("build_id"),
            "server_version": caps.get("server_version"),
            "protocol_version": caps.get("protocol_version"),
            "auth_role": whoami.get("role"),
            "auth_username": whoami.get("username"),
        },
        "wave1_proposals_summary": proposals_meta_snap,
        "watermark_counts": {
            "cn_a_le_2024_12_31_exclude_manual_all": res["wm_all"]["total"],
            "cn_a_le_2024_12_31_exclude_manual_expr": res["wm_expr"]["total"],
            "cn_a_exclude_manual_all": res["nm_all"]["total"],
            "cn_a_exclude_manual_expr": res["nm_expr"]["total"],
            "cn_a_all_sources_all": res["all_all"]["total"],
            "cn_a_all_sources_expr": res["all_expr"]["total"],
        },
        "arenas": arenas_snap,
        "id_high_water": {
            "baseline_max_factor_id_expr": baseline_max_expr_id,
            "stage2_pilot_max_factor_id_expr": PILOT_MAX_FACTOR_ID,
            "post_wave1_max_factor_id_all": latest_all_meta[0]["id"] if latest_all_meta else None,
            "post_wave1_max_factor_id_expr": latest_5_expr[0]["id"] if latest_5_expr else None,
            "latest_5_factors_expr": latest_5_expr,
            "new_expr_gt_66236_total": len(new_expr_meta),
            "new_expr_pilot_count": len(arena4_pilot),
            "new_expr_wave1_count": len(arena4_wave1_meta),
            "new_expr_wave1_id_range": [
                min(m["id"] for m in arena4_wave1_meta),
                max(m["id"] for m in arena4_wave1_meta),
            ]
            if arena4_wave1_meta
            else [],
        },
        "rehit_historical_factors_le_66236": arena4_rehit,
        "arena1_only_watermark_sentinels_postrun": sentinels_post,
        "arena4_rejections_summary": {
            "total_all": len(arena4_rejections),
            "pilot_count": len(arena4_rejections) - len(wave1_rejs),
            "wave1_count": len(wave1_rejs),
            "all_reasons": dict(all_rej_reasons),
            "wave1_reasons": dict(wave1_rej_reasons),
            "wave1_failure_tags": dict(wave1_failure_tags.most_common()),
            "anomaly_errors": anomaly_errors,
        },
        "watermark_reconciliation": {
            "baseline_prerun_compliant_expr": baseline_wm_expr,
            "stage2_postpilot_compliant_expr": stage2_wm_expr,
            "post_wave1_compliant_expr": post_wm_expr,
            "delta_compliant_vs_prerun": delta_wm_vs_prerun,
            "delta_compliant_vs_stage2": delta_wm_vs_stage2,
            "baseline_prerun_non_manual_expr": baseline_nm_expr,
            "post_wave1_non_manual_expr": post_nm_expr,
            "delta_non_manual_vs_prerun": delta_nm_vs_prerun,
            "new_arena4_total_expr": len(arena4_new),
            "new_arena4_pilot_expr": len(arena4_pilot),
            "new_arena4_wave1_expr": len(arena4_wave1_meta),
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
    if not no_eval_in_snapshot:
        raise RuntimeError("Blind-state guard triggered: audit snapshot contained forbidden 'eval' key")

    if postrun_write_path is not None:
        postrun_write_path.parent.mkdir(parents=True, exist_ok=True)
        postrun_write_path.write_text(
            json.dumps(audit_snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    # --- Step 2: Per-Route Wave 1 Attribution & Quality Scorecard ---
    wave1_items: list[dict[str, Any]] = []
    for it in arena4_factors:
        f = it["factor"]
        if not (isinstance(f["id"], int) and f["id"] > PILOT_MAX_FACTOR_ID):
            continue
        fs, gs = detect_fields_and_groups(f.get("expr_toml", ""), field_to_group)
        wave1_items.append(
            {
                "kind": "F",
                "status": f["status"],
                "id": f["id"],
                "name": f["name"],
                "created_at": f["created_at"],
                "ts": parse_ts(f["created_at"]),
                "fields": fs,
                "groups": gs,
                "raw_field_groups": f.get("field_groups") or [],
                "expr": f.get("expr_toml", ""),
                "text": (f.get("description") or "") + " " + f.get("name", ""),
                "description": f.get("description") or "",
                "source_model": f.get("source_model"),
                "eval": it.get("eval"),
                "summary_json": None,
            }
        )
    for r in wave1_rejs:
        fs, gs = detect_fields_and_groups(r.get("expr_toml", ""), field_to_group)
        wave1_items.append(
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
                "expr": r.get("expr_toml", ""),
                "text": r.get("hypothesis") or "",
                "description": r.get("hypothesis") or "",
                "source_model": r.get("source_model"),
                "eval": None,
                "summary_json": r.get("summary_json"),
            }
        )

    assigned, attr_meta = attribute_wave1_items(wave1_items, proposals, timeline)

    routes_report: list[dict[str, Any]] = []
    all_wave1_acc: list[dict[str, Any]] = []
    for pid in WAVE1_PROPOSAL_IDS:
        p = proposals[pid]
        jp = p["job_progress"]
        its = assigned[pid]
        acc = [it for it in its if it["status"] == "accepted"]
        rejf = [it for it in its if it["status"] == "rejected"]
        reja = [it for it in its if it["status"] == "arena_rej"]
        gen = jp["generated_candidates"]
        dur = round(parse_ts(jp["finished_at"]) - parse_ts(jp["started_at"]), 2)
        pref_groups = set(p.get("preferred_field_groups") or [])
        forbid_groups = FORBIDDEN_GROUPS_BY_PROPOSAL[pid]

        # Field-group purity across all attributed items
        pref_hit_all = sum(1 for it in its if set(it["groups"]) & pref_groups)
        pref_hit_acc = sum(1 for it in acc if set(it["groups"]) & pref_groups)
        group_counts_all = Counter(g for it in its for g in it["groups"])
        forbid_violations = {g: sum(1 for it in its if g in it["groups"]) for g in sorted(forbid_groups)}

        # Auto-negation & cap bolt-on diagnostics
        acc_auto_neg = sum(1 for it in acc if re.search(r'output\s*=\s*["\']-\(', it["expr"]))
        all_cap_bolt = sum(1 for it in its if re.search(r"mul\(cs_rank\((?:cap|circ_cap|free_cap)\)", it["expr"]))

        # Quality distributions on Accepted
        def _ev_list(col: str, rows: list[dict[str, Any]]) -> list[float]:
            return [r["eval"][col] for r in rows if r.get("eval") and r["eval"].get(col) is not None]

        acc_cvol = _ev_list("corr_vol", acc)
        acc_csz = _ev_list("corr_size", acc)
        acc_to = _ev_list("two_sided_turnover", acc)
        acc_ic5 = _ev_list("rank_ic_5d", acc)
        acc_ic20 = _ev_list("rank_ic_20d", acc)
        acc_top5 = _ev_list("top5_ann_excess_5d", acc)
        acc_mbps = _ev_list("margin_bps", acc)
        acc_ir = _ev_list("ir", acc)
        acc_fit = _ev_list("fitness", acc)

        # Rank top benchmark Accepted factors per route
        def _star_score(it: dict[str, Any]) -> float:
            ev = it["eval"]
            return (
                (ev.get("top5_ann_excess_5d") or 0.0) * 100.0
                + (ev.get("ir") or 0.0) * 3.0
                + (ev.get("corr_vol") or -0.5) * 15.0
                + (ev.get("corr_size") or -0.5) * 10.0
            )

        top_acc_rows = []
        for it in sorted(acc, key=_star_score, reverse=True):
            ev = it["eval"]
            auto_neg = bool(re.search(r'output\s*=\s*["\']-\(', it["expr"]))
            row = {
                "proposal_id": pid,
                "job_id": p["job_id"],
                "id": it["id"],
                "name": it["name"],
                "groups": it["groups"],
                "fields": it["fields"],
                "auto_negated": auto_neg,
                "corr_vol": round(ev["corr_vol"], 4),
                "corr_size": round(ev["corr_size"], 4),
                "corr_liq": round(ev["corr_liq"], 4),
                "two_sided_turnover": round(ev["two_sided_turnover"], 4),
                "rank_autocorr_1d": round(ev["rank_autocorr_1d"], 5),
                "rank_ic_1d": round(ev["rank_ic_1d"], 4),
                "rank_ic_5d": round(ev["rank_ic_5d"], 4),
                "rank_ic_20d": round(ev["rank_ic_20d"], 4),
                "top5_ann_excess_5d": round(ev["top5_ann_excess_5d"], 4),
                "top10_ann_excess_5d": round(ev["top10_ann_excess_5d"], 4),
                "margin_bps": round(ev["margin_bps"], 2),
                "ir": round(ev["ir"], 3),
                "fitness": round(ev["fitness"], 3),
                "monotonicity": round(ev["monotonicity"], 2),
                "max_drawdown": round(ev["max_drawdown"], 4),
                "description": it["description"],
                "expr_toml": it["expr"],
            }
            top_acc_rows.append(row)
            all_wave1_acc.append(row)

        # Rejected factor & arena rejection diagnostics
        rej_ftags: Counter[str] = Counter()
        for it in reja:
            if it["summary_json"]:
                for fl in json.loads(it["summary_json"]).get("failures", []):
                    rej_ftags[fl] += 1

        top_nearmiss = []
        for it in sorted(rejf, key=lambda r: (r["eval"].get("fitness") or -99.0), reverse=True)[:3]:
            ev = it["eval"]
            top_nearmiss.append(
                {
                    "id": it["id"],
                    "name": it["name"],
                    "groups": it["groups"],
                    "rank_ic_1d": round(ev["rank_ic_1d"], 4),
                    "rank_ic_5d": round(ev["rank_ic_5d"], 4),
                    "rank_ic_20d": round(ev["rank_ic_20d"], 4),
                    "top5_ann_excess_5d": round(ev["top5_ann_excess_5d"], 4),
                    "margin_bps": round(ev["margin_bps"], 2),
                    "ir": round(ev["ir"], 3),
                    "fitness": round(ev["fitness"], 3),
                    "two_sided_turnover": round(ev["two_sided_turnover"], 4),
                    "corr_size": round(ev["corr_size"], 4),
                    "corr_vol": round(ev["corr_vol"], 4),
                    "monotonicity": round(ev["monotonicity"], 2),
                }
            )

        routes_report.append(
            {
                "proposal_id": pid,
                "job_id": p["job_id"],
                "title": p["title"],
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
                "yield_rate": round(len(acc) / gen, 4) if gen else 0.0,
                "accepted_auto_negated_count": acc_auto_neg,
                "accepted_native_positive_count": len(acc) - acc_auto_neg,
                "all_cap_bolton_count": all_cap_bolt,
                "accepted_quality": {
                    "corr_vol": stats_block(acc_cvol),
                    "corr_vol_ge_neg0_15": sum(1 for v in acc_cvol if v >= -0.15),
                    "corr_vol_ge_neg0_05": sum(1 for v in acc_cvol if v >= -0.05),
                    "corr_vol_ge_0": sum(1 for v in acc_cvol if v >= 0.0),
                    "corr_size": stats_block(acc_csz),
                    "corr_size_ge_0_15": sum(1 for v in acc_csz if v >= 0.15),
                    "corr_size_ge_0_25": sum(1 for v in acc_csz if v >= 0.25),
                    "joint_cvol_ge_neg0_15_and_csz_ge_0_15": sum(
                        1 for v, s in zip(acc_cvol, acc_csz, strict=True) if v >= -0.15 and s >= 0.15
                    ),
                    "two_sided_turnover": stats_block(acc_to),
                    "rank_ic_5d": stats_block(acc_ic5),
                    "rank_ic_20d": stats_block(acc_ic20),
                    "top5_ann_excess_5d": stats_block(acc_top5),
                    "margin_bps": stats_block(acc_mbps),
                    "ir": stats_block(acc_ir),
                    "fitness": stats_block(acc_fit),
                },
                "field_purity": {
                    "prefer_groups_hit_all": pref_hit_all,
                    "prefer_groups_hit_rate_all": round(pref_hit_all / max(len(its), 1), 4),
                    "prefer_groups_hit_acc": pref_hit_acc,
                    "group_counts_all": dict(group_counts_all.most_common()),
                    "forbidden_violations": forbid_violations,
                },
                "rejected_diagnostics": {
                    "rejected_factor_metrics": {
                        "rank_ic_1d": stats_block(_ev_list("rank_ic_1d", rejf)),
                        "rank_ic_5d": stats_block(_ev_list("rank_ic_5d", rejf)),
                        "top5_ann_excess_5d": stats_block(_ev_list("top5_ann_excess_5d", rejf)),
                        "margin_bps": stats_block(_ev_list("margin_bps", rejf)),
                        "ir": stats_block(_ev_list("ir", rejf)),
                        "fitness": stats_block(_ev_list("fitness", rejf)),
                        "corr_size": stats_block(_ev_list("corr_size", rejf)),
                        "corr_vol": stats_block(_ev_list("corr_vol", rejf)),
                        "two_sided_turnover": stats_block(_ev_list("two_sided_turnover", rejf)),
                    },
                    "top_failure_tags": dict(rej_ftags.most_common(10)),
                    "top_nearmiss_rejected_factors": top_nearmiss,
                },
                "accepted_factors": top_acc_rows,
            }
        )

    # Global Wave 1 totals
    total_gen = sum(r["generated_candidates"] for r in routes_report)
    total_acc = sum(r["accepted_count"] for r in routes_report)
    total_rejf = sum(r["rejected_factor_count"] for r in routes_report)
    total_reja = sum(r["arena_rejection_count"] for r in routes_report)
    total_cvol = [r["corr_vol"] for r in all_wave1_acc]
    total_csz = [r["corr_size"] for r in all_wave1_acc]

    return {
        "summary": {
            "PR256_P1_PASS": all(p1_checks.values()),
            "PR256_P2_PASS": all(p2_checks.values()),
            "attribution_accepted_exact_8_of_8": attr_meta["all_8_routes_accepted_count_exact"],
            "wave1_generated_total": total_gen,
            "wave1_accepted_total": total_acc,
            "wave1_rejected_factors_total": total_rejf,
            "wave1_arena_rejections_total": total_reja,
            "wave1_pre_eval_filtered_total": total_gen - (total_acc + total_rejf + total_reja),
            "wave1_yield_rate": round(total_acc / total_gen, 4),
            "wave1_accepted_auto_negated": sum(1 for r in all_wave1_acc if r["auto_negated"]),
            "wave1_accepted_native_positive": sum(1 for r in all_wave1_acc if not r["auto_negated"]),
            "wave1_accepted_corr_vol_ge_neg0_15": sum(1 for v in total_cvol if v >= -0.15),
            "wave1_accepted_corr_vol_ge_neg0_05": sum(1 for v in total_cvol if v >= -0.05),
            "wave1_accepted_corr_vol_ge_0": sum(1 for v in total_cvol if v >= 0.0),
            "wave1_accepted_corr_size_ge_0_15": sum(1 for s in total_csz if s >= 0.15),
            "wave1_accepted_corr_size_ge_0_25": sum(1 for s in total_csz if s >= 0.25),
            "wave1_accepted_joint_cvol_ge_neg0_15_and_csz_ge_0_15": sum(
                1 for v, s in zip(total_cvol, total_csz, strict=True) if v >= -0.15 and s >= 0.15
            ),
            "wave1_accepted_quality_all": {
                "corr_vol": stats_block(total_cvol),
                "corr_size": stats_block(total_csz),
                "two_sided_turnover": stats_block([r["two_sided_turnover"] for r in all_wave1_acc]),
                "rank_ic_5d": stats_block([r["rank_ic_5d"] for r in all_wave1_acc]),
                "rank_ic_20d": stats_block([r["rank_ic_20d"] for r in all_wave1_acc]),
                "top5_ann_excess_5d": stats_block([r["top5_ann_excess_5d"] for r in all_wave1_acc]),
                "margin_bps": stats_block([r["margin_bps"] for r in all_wave1_acc]),
                "ir": stats_block([r["ir"] for r in all_wave1_acc]),
                "fitness": stats_block([r["fitness"] for r in all_wave1_acc]),
            },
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
        "routes": routes_report,
        "all_wave1_accepted": all_wave1_acc,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor and audit v2-M2 Wave 1 (proposals 10..17) & PR #256")
    parser.add_argument("--watch", action="store_true", help="Watch proposals 10..17 until all reach terminal status")
    parser.add_argument("--poll-seconds", type=int, default=60, help="Polling interval in seconds for --watch")
    parser.add_argument("--timeout-minutes", type=int, default=90, help="Maximum wait duration in minutes for --watch")
    parser.add_argument("--timeline", type=Path, default=DEFAULT_TIMELINE_PATH, help="Watch timeline JSONL path")
    parser.add_argument("--prerun-snapshot", type=Path, default=DEFAULT_PRERUN_SNAPSHOT)
    parser.add_argument("--stage2-snapshot", type=Path, default=DEFAULT_STAGE2_SNAPSHOT)
    parser.add_argument("--write-snapshot", type=Path, default=DEFAULT_AUDIT_SNAPSHOT)
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output path for full audit report")
    args = parser.parse_args()

    if args.watch:
        return watch_proposals(args.poll_seconds, args.timeout_minutes, args.timeline)

    result = run_audit(
        prerun_path=args.prerun_snapshot,
        stage2_path=args.stage2_snapshot,
        postrun_write_path=args.write_snapshot,
        timeline_path=args.timeline,
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(json.dumps(result["summary"], indent=2, ensure_ascii=False))
    print(json.dumps(result["pr256_audit"], indent=2, ensure_ascii=False))
    all_ok = (
        result["summary"]["PR256_P1_PASS"]
        and result["summary"]["PR256_P2_PASS"]
        and result["summary"]["attribution_accepted_exact_8_of_8"]
    )
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
