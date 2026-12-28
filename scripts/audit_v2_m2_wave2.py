"""Read-only monitoring, Wave 2 audit, PR #256 3rd watermark verification, and Wave 1+2 summary script.

Covers QSuite v2-M2 Wave 2 (`proposal_id = 18..25` / `job_id = 3163..3170`, `arena_id = 4`):
1. `--watch` mode: polls `qsuite llm-mine list --json` every `--poll-seconds` (default 60s,
   up to `--timeout-minutes` 120m), appends round-by-round timeline snapshots to JSONL,
   and exits immediately once all target proposals reach a terminal `job_status`.
2. `--audit` mode (default):
   - Pulls `llm-mine show 18..25`, `mining-arena show 4`, `mining-arena list`,
     full paginated `factor list --arena 4`, and full paginated `mining-arena rejections 4`.
   - Strictly separates pilot (`job 3078`, `id 66298..66305`, `cand 4621..4629`) and Wave 1
     (`proposals 10..17`, `id 66309..66873`, `cand 4630..5007`) from Wave 2 (`proposals 18..25`,
     `id > 66873`, `cand > 5007`), while also reporting exact Wave 1+2 cumulative pool stats.
   - Attributes Wave 2 items to proposals `18..25` via round-batch timestamp clustering,
     proposal active windows, field-group/formula fingerprints, and 60s watch timeline deltas
     (verifying 100% exact `accepted_count` closure across all 8 routes).
   - Evaluates Wave 1 flip-trap fix effectiveness: native-positive vs auto-negated (`output = "-(...)"`),
     linear `cap/vol` bolt-on prevalence, double-target reserves (`corr_vol >= -0.15 / -0.05 / 0.00`,
     `corr_size >= +0.15 / +0.25`, joint `corr_vol >= -0.15 & corr_size >= +0.15`, and ultimate
     `corr_vol in [-0.05, +0.10] & corr_size >= +0.15`), forbidden-group violations (`ownership`,
     non-fundamental `fin_*`, non-intraday `id_*`), and rejection / near-miss root causes.
   - Executes PR #256 P1 + P2 tertiary watermark zero-leakage audit against baseline (`20,547`),
     Stage 2 (`20,554`), and Wave 1 (`21,117`), writing strictly metadata-only
     `docs/experiments/data/v2_m2_wave2_pr256_audit_snapshot.json` with automatic recursive
     assertion that ZERO `"eval"` keys appear anywhere in the snapshot.

Strict safety & blind-state guardrails:
- 100% read-only QSuite CLI queries ONLY.
- NEVER invokes `llm-mine propose/approve/reject/cancel`, `study`, `factor-set`, `combine`,
  or `factor eval`.
- NEVER reads, stores, or prints any `eval` metrics from Arena 1, Arena 3, or any historical
  factor (`id <= 66236` / `> 2024-12-31`).

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/audit_v2_m2_wave2.py \\
        --write-snapshot docs/experiments/data/v2_m2_wave2_pr256_audit_snapshot.json \\
        --out scratch/v2_m2_wave2_audit_result.json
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
WAVE2_PROPOSAL_IDS = list(range(18, 26))

PILOT_MAX_FACTOR_ID = 66305
PILOT_MAX_CANDIDATE_ID = 4629
WAVE1_MAX_FACTOR_ID = 66873
WAVE1_MAX_CANDIDATE_ID = 5007
WAVE2_MAX_FACTOR_ID = 67745
WAVE2_MAX_CANDIDATE_ID = 5621
TERMINAL_STATUSES = {"completed", "failed", "cancelled", "stopped", "error"}

DEFAULT_PRERUN_SNAPSHOT = Path("docs/experiments/data/wave2b_pr256_prerun_snapshot.json")
DEFAULT_STAGE2_SNAPSHOT = Path("docs/experiments/data/wave2b_pr256_postrun_snapshot.json")
DEFAULT_WAVE1_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave1_pr256_audit_snapshot.json")
DEFAULT_AUDIT_SNAPSHOT = Path("docs/experiments/data/v2_m2_wave2_pr256_audit_snapshot.json")
DEFAULT_TIMELINE_PATH = Path("scratch/wave2_watch_timeline.jsonl")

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

# Explicit guidance exclusions vs intended non-fundamental / non-intraday role per Wave 2 route
EXPLICIT_FORBIDDEN_BY_PROPOSAL: dict[int, set[str]] = {
    18: {"ownership"},
    19: {"fundamental", "intraday", "ownership"},
    20: {"fundamental", "intraday", "ownership"},
    21: {"fundamental", "ownership"},
    22: {"intraday", "ownership"},
    23: {"intraday", "ownership"},
    24: {"fundamental", "ownership"},
    25: {"intraday", "ownership"},
}

INTENDED_NON_FUNDAMENTAL_ROUTES = {18, 19, 20, 21, 23, 24}
INTENDED_NON_INTRADAY_ROUTES = {18, 19, 20, 22, 23, 25}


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


def watch_proposals(poll_seconds: int, timeout_minutes: int, timeline_path: Path) -> int:
    """Poll proposals 18..25 every `poll_seconds` until all enter terminal status."""
    timeline_path.parent.mkdir(parents=True, exist_ok=True)
    start_ts = time.monotonic()
    max_wait_secs = timeout_minutes * 60

    while True:
        now_utc = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            all_props = run_cli_json(["llm-mine", "list"])
            props = sorted([p for p in all_props if p.get("id") in WAVE2_PROPOSAL_IDS], key=lambda x: x["id"])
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
        print(f"[{now_utc}] done={done_count}/{len(WAVE2_PROPOSAL_IDS)} | {brief}", flush=True)

        if done_count == len(WAVE2_PROPOSAL_IDS):
            print("ALL_TERMINAL_JSON=" + json.dumps(record, ensure_ascii=False), flush=True)
            return 0
        if time.monotonic() - start_ts >= max_wait_secs:
            print("TIMEOUT_REACHED_JSON=" + json.dumps(record, ensure_ascii=False), flush=True)
            return 2
        time.sleep(poll_seconds)


def score_item_for_wave2_proposal(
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

    if pid == 18:
        # posvol_convex_tail_asymmetry (ohlcv, benchmark, cap_val; guidance omitted fin/id ban -> drifted into pure fin+cap_val)
        if has_fm or has_ev:
            sc -= 55.0
        if has_id:
            sc -= 12.0
        if has_bm and not has_fin:
            sc += 20.0
        elif "ohlcv" in gs and not has_fin:
            sc += 10.0
        if has_fin and not has_bm and not has_ev and not has_fm:
            sc += 14.0
        if any(
            w in txt
            for w in (
                "convex",
                "jump",
                "tail",
                "upside",
                "downside",
                "breakout",
                "skew",
                "gross profit",
                "recurring profit",
                "claims",
                "productivity",
                "asymmetric",
            )
        ):
            sc += 6.0
    elif pid == 19:
        # largecap_inst_flow_residual (flow_margin, cap_val, ohlcv; strictly excludes fin, id)
        if has_fin or has_id:
            sc -= 100.0
        if has_ev:
            sc -= 45.0
        if has_margin:
            sc -= 28.0
        if has_elg:
            sc += 26.0
        if has_fm and not has_margin:
            sc += 14.0
        if has_bm:
            sc -= 10.0
        if any(
            w in txt
            for w in (
                "stealth",
                "inventory",
                "accumulation",
                "residual",
                "retail",
                "extra-large",
                "sales",
                "institutional",
            )
        ):
            sc += 6.0
    elif pid == 20:
        # margin_leverage_crowding_flow (flow_margin, event, cap_val; strictly excludes fin, id)
        if has_fin or has_id:
            sc -= 100.0
        if has_margin:
            sc += 42.0
        if has_ev:
            sc += 28.0
        if has_fm:
            sc += 8.0
        if any(
            w in txt
            for w in (
                "margin",
                "financing",
                "credit",
                "leverage",
                "short",
                "buyback",
                "unlock",
                "repayment",
                "churn",
                "crowding",
            )
        ):
            sc += 8.0
    elif pid == 21:
        # anti_lowvol_intraday_f63398 (intraday, ohlcv, cap_val; strictly excludes fin)
        if has_fin:
            sc -= 100.0
        if has_fm:
            sc -= 50.0
        if has_ev:
            sc -= 45.0
        if has_id:
            sc += 36.0
        if any(
            w in txt
            for w in ("smart", "vwap", "log-volatility", "tail", "stability", "skew", "kurt", "id_vol", "intraday")
        ):
            sc += 6.0
    elif pid == 22:
        # pead_earnings_surprise_price_drift (event, fundamental, ohlcv; strictly excludes id)
        if has_id:
            sc -= 100.0
        if has_fm:
            sc -= 50.0
        if has_ev:
            sc += 42.0
        if has_fin:
            sc += 14.0
        if any(
            w in txt
            for w in (
                "pead",
                "forecast",
                "express",
                "surprise",
                "announcement",
                "revision",
                "guidance",
                "earnings",
                "drift",
            )
        ):
            sc += 10.0
    elif pid == 23:
        # valuation_flow_regime_rerating (cap_val, flow_margin, benchmark, ohlcv; strictly excludes id; drifted into fin)
        if has_id:
            sc -= 250.0
        if has_ev:
            sc -= 38.0
        if has_margin:
            sc -= 25.0
        if has_val:
            sc += 20.0
        if has_elg or has_fm:
            sc += 16.0
        if has_bm:
            sc += 14.0
        if has_fin and "ohlcv" in gs:
            sc += 5.0
        if any(
            w in txt
            for w in (
                "rerating",
                "re-rating",
                "valuation",
                "dividend",
                "concession",
                "execution",
                "weekly",
                "sponsorship",
                "dual",
                "upgrade",
            )
        ):
            sc += 6.0
    elif pid == 24:
        # intraday_flow_smart_vwap_fusion (intraday, flow_margin, benchmark; strictly excludes fin)
        if has_fin:
            sc -= 100.0
        if has_ev:
            sc -= 45.0
        if has_id and has_fm:
            sc += 60.0
        elif has_id and has_bm:
            sc += 34.0
        elif has_id:
            sc += 18.0
        elif has_fm and has_bm:
            sc += 14.0
        else:
            sc -= 35.0
        if any(
            w in txt
            for w in (
                "auction",
                "overnight",
                "midday",
                "afternoon",
                "smart",
                "vwap",
                "urgency",
                "first30m",
                "last30m",
            )
        ):
            sc += 6.0
    elif pid == 25:
        # quality_momentum_slow_pillar (fundamental, cap_val, ohlcv, benchmark; strictly excludes id)
        if has_id:
            sc -= 100.0
        if has_fm:
            sc -= 50.0
        if has_ev:
            sc -= 45.0
        if has_fin and has_bm:
            sc += 40.0
        elif has_fin:
            sc += 14.0
        elif has_bm:
            sc += 8.0
        if any(
            w in txt
            for w in (
                "franchise",
                "compound",
                "cash",
                "income",
                "breadth",
                "affinity",
                "operating scale",
                "recovery",
                "restraint",
                "dividend",
                "roe",
            )
        ):
            sc += 6.0
    return sc


def attribute_wave2_items(
    items: list[dict[str, Any]],
    proposals: dict[int, dict[str, Any]],
    timeline: list[dict[str, Any]],
) -> tuple[dict[int, list[dict[str, Any]]], dict[str, Any]]:
    """Attribute Wave 2 items to proposals 18..25 with exact timeline & accepted-count closure."""
    pwin = {
        pid: (
            parse_ts(proposals[pid]["job_progress"]["started_at"]),
            parse_ts(proposals[pid]["job_progress"]["finished_at"]) + 1.5,
        )
        for pid in WAVE2_PROPOSAL_IDS
    }
    t_obs = [parse_ts(t["observed_at_utc"]) for t in timeline]

    def get_bucket(ts_val: float) -> int:
        for i, t in enumerate(t_obs):
            if ts_val <= t:
                return i
        return max(len(t_obs) - 1, 0)

    bucket_dr: list[dict[int, int]] = []
    bucket_da: list[dict[int, int]] = []
    prev_r = {pid: 0 for pid in WAVE2_PROPOSAL_IDS}
    prev_a = {pid: 0 for pid in WAVE2_PROPOSAL_IDS}
    for row in timeline:
        dr: dict[int, int] = {}
        da: dict[int, int] = {}
        for p in row["proposals"]:
            pid = p["id"]
            rc = p["rounds_completed"] or 0
            ac = p["accepted_count"] or 0
            dr[pid] = rc - prev_r[pid]
            da[pid] = ac - prev_a[pid]
            prev_r[pid] = rc
            prev_a[pid] = ac
        bucket_dr.append(dr)
        bucket_da.append(da)

    by_ts: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in items:
        by_ts[it["created_at"]].append(it)

    batches_by_bucket: dict[int, list[tuple[str, float, list[dict[str, Any]]]]] = defaultdict(list)
    for ts_str, batch in sorted(by_ts.items()):
        ts_val = parse_ts(ts_str)
        b_idx = get_bucket(ts_val) if t_obs else 0
        batches_by_bucket[b_idx].append((ts_str, ts_val, batch))

    assigned: dict[int, list[dict[str, Any]]] = {pid: [] for pid in WAVE2_PROPOSAL_IDS}
    n_buckets = max(len(timeline), 1)
    for b_idx in range(n_buckets):
        dr = dict(bucket_dr[b_idx]) if timeline else {pid: 25 for pid in WAVE2_PROPOSAL_IDS}
        da = dict(bucket_da[b_idx]) if timeline else {pid: 10 for pid in WAVE2_PROPOSAL_IDS}
        adj_dr = {
            pid: dr.get(pid, 0)
            + (bucket_dr[b_idx - 1].get(pid, 0) if b_idx > 0 and timeline else 0)
            + (bucket_dr[b_idx + 1].get(pid, 0) if b_idx + 1 < len(timeline) else 0)
            for pid in WAVE2_PROPOSAL_IDS
        }

        units: list[tuple[str, float, list[dict[str, Any]]]] = []
        for ts_str, ts_val, batch in batches_by_bucket.get(b_idx, []):
            if len(batch) <= 8:
                units.append((ts_str, ts_val, batch))
            else:
                active = [pid for pid in WAVE2_PROPOSAL_IDS if pwin[pid][0] <= ts_val <= pwin[pid][1]]
                sub: dict[int, list[dict[str, Any]]] = defaultdict(list)
                for it in batch:
                    cands = active
                    if it["status"] == "accepted" and timeline:
                        ac_cands = [pid for pid in active if da.get(pid, 0) > 0]
                        if ac_cands:
                            cands = ac_cands
                    best = max(
                        cands,
                        key=lambda pid: score_item_for_wave2_proposal(it, pid, pwin)
                        + (12.0 if dr.get(pid, 0) > 0 else 0.0),
                    )
                    sub[best].append(it)
                for sb in sub.values():
                    units.append((ts_str, ts_val, sb))

        units.sort(key=lambda u: (-sum(1 for it in u[2] if it["status"] == "accepted"), u[0]))
        rem_r = dict(dr)
        rem_a = dict(da)

        for ts_str, ts_val, batch in units:
            n_acc = sum(1 for it in batch if it["status"] == "accepted")
            active = [pid for pid in WAVE2_PROPOSAL_IDS if pwin[pid][0] <= ts_val <= pwin[pid][1]]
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

            if fin_match and any(pid in cands for pid in fin_match):
                cands = [pid for pid in fin_match if pid in cands]

            def _batch_score(
                pid: int,
                _b: list[dict[str, Any]] = batch,
                _rem_r: dict[int, int] = rem_r,
                _adj_dr: dict[int, int] = adj_dr,
            ) -> float:
                base = sum(score_item_for_wave2_proposal(it, pid, pwin) for it in _b)
                if timeline:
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
    for pid in WAVE2_PROPOSAL_IDS:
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
            "round_batch_timestamp_clustering + active_window + finished_at_lock "
            "+ field_group_signature + 60s_watch_timeline_deltas "
            "(API omits job_id on Arena 4 factor/rejection items)"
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


def summarize_accepted_pool(rows: list[dict[str, Any]]) -> dict[str, Any]:
    cvol = [r["corr_vol"] for r in rows]
    csz = [r["corr_size"] for r in rows]
    return {
        "count": len(rows),
        "auto_negated": sum(1 for r in rows if r["auto_negated"]),
        "native_positive": sum(1 for r in rows if not r["auto_negated"]),
        "cap_bolton": sum(1 for r in rows if r["cap_bolton"]),
        "vol_bolton": sum(1 for r in rows if r["vol_bolton"]),
        "cap_or_vol_bolton": sum(1 for r in rows if r["cap_bolton"] or r["vol_bolton"]),
        "corr_vol_ge_neg0_15": sum(1 for v in cvol if v >= -0.15),
        "corr_vol_ge_neg0_05": sum(1 for v in cvol if v >= -0.05),
        "corr_vol_ge_0": sum(1 for v in cvol if v >= 0.0),
        "corr_size_ge_0_15": sum(1 for s in csz if s >= 0.15),
        "corr_size_ge_0_25": sum(1 for s in csz if s >= 0.25),
        "joint_cvol_ge_neg0_15_and_csz_ge_0_15": sum(
            1 for v, s in zip(cvol, csz, strict=True) if v >= -0.15 and s >= 0.15
        ),
        "ultimate_cvol_neg0_05_to_pos0_10_and_csz_ge_0_15": sum(
            1 for v, s in zip(cvol, csz, strict=True) if -0.05 <= v <= 0.10 and s >= 0.15
        ),
        "corr_vol": stats_block(cvol),
        "corr_size": stats_block(csz),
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
) -> dict[str, Any]:
    ev = it["eval"]
    expr = it["expr"]
    return {
        "wave": wave_label,
        "proposal_id": proposal_id,
        "job_id": job_id,
        "id": it["id"],
        "name": it["name"],
        "groups": it["groups"],
        "fields": it["fields"],
        "auto_negated": is_auto_negated(expr),
        "cap_bolton": has_linear_cap_bolton(expr),
        "vol_bolton": has_linear_vol_bolton(expr),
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
        "expr_toml": expr,
    }


def run_audit(
    prerun_path: Path,
    stage2_path: Path,
    wave1_path: Path,
    postrun_write_path: Path | None,
    timeline_path: Path,
) -> dict[str, Any]:
    prerun = json.loads(prerun_path.read_text(encoding="utf-8"))
    stage2 = json.loads(stage2_path.read_text(encoding="utf-8"))
    wave1_snap = json.loads(wave1_path.read_text(encoding="utf-8"))
    timeline = (
        [json.loads(line) for line in timeline_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if timeline_path.exists()
        else []
    )

    baseline_wm_expr = prerun["watermark_counts"]["cn_a_le_2024_12_31_exclude_manual_expr"]["total"]
    baseline_nm_expr = prerun["watermark_counts"]["cn_a_exclude_manual_expr"]["total"]
    baseline_max_expr_id = prerun["id_high_water"]["max_factor_id_expr"]
    stage2_wm_expr = stage2["watermark_counts"]["cn_a_le_2024_12_31_exclude_manual_expr"]["total"]
    wave1_wm_expr = wave1_snap["watermark_counts"]["cn_a_le_2024_12_31_exclude_manual_expr"]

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
    for pid in WAVE2_PROPOSAL_IDS:
        queries[f"p{pid}"] = ["llm-mine", "show", str(pid)]

    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = {k: ex.submit(run_cli_json, v) for k, v in queries.items()}
        res = {k: f.result() for k, f in futs.items()}

    # Parallelize heavy read-only paginated queries (ASC order prevents offset drift during live Wave 3!)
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

    # Exact atomic cutoff ID synchronized to t0 (`res["nm_expr"]["total"]`) so live Wave 3 inserts never cause skew
    expected_new_at_res = res["nm_expr"]["total"] - baseline_nm_expr
    new_expr_sorted = sorted(new_expr_meta_raw, key=lambda m: m["id"])
    if len(new_expr_sorted) >= expected_new_at_res > 0:
        snapshot_cutoff_expr_id = new_expr_sorted[expected_new_at_res - 1]["id"]
    else:
        snapshot_cutoff_expr_id = new_expr_sorted[-1]["id"] if new_expr_sorted else WAVE2_MAX_FACTOR_ID

    new_expr_meta = [m for m in new_expr_sorted if m["id"] <= snapshot_cutoff_expr_id]

    caps = res["caps"]
    whoami = res["whoami"]
    arena4_show = res["arena4_show"]
    proposals = {pid: res[f"p{pid}"] for pid in WAVE2_PROPOSAL_IDS}

    field_to_group = {
        f["name"]: f["field_group"]
        for f in caps.get("factor_dsl", {}).get("builtin_fields", [])
        if "cn_a" in f.get("markets", [])
    }

    # STRICT BLIND GUARD: strip eval from any historical rehit factor (id <= 66236) immediately!
    arena4_factors: list[dict[str, Any]] = []
    for it in arena4_factors_raw:
        fid = it["factor"]["id"]
        if isinstance(fid, int) and fid <= baseline_max_expr_id:
            arena4_factors.append({"factor": it["factor"], "arena_ids": it.get("arena_ids"), "eval": None})
        else:
            arena4_factors.append(it)

    # --- Step 3: PR #256 P1 + P2 Tertiary Watermark Audit (with strict Wave 2 vs in-flight Wave 3 isolation) ---
    post_wm_expr = res["wm_expr"]["total"]
    post_nm_expr = res["nm_expr"]["total"]
    delta_wm_vs_prerun = post_wm_expr - baseline_wm_expr
    delta_nm_vs_prerun = post_nm_expr - baseline_nm_expr
    delta_wm_vs_wave1 = post_wm_expr - wave1_wm_expr

    arena4_meta_all = [extract_meta(it) for it in arena4_factors]
    arena4_meta_cutoff = [
        m for m in arena4_meta_all if isinstance(m["id"], int) and m["id"] <= snapshot_cutoff_expr_id
    ]
    arena4_new_cutoff = [m for m in arena4_meta_cutoff if m["id"] > baseline_max_expr_id]
    arena4_pilot = [m for m in arena4_new_cutoff if m["id"] <= PILOT_MAX_FACTOR_ID]
    arena4_wave1_meta = [m for m in arena4_new_cutoff if PILOT_MAX_FACTOR_ID < m["id"] <= WAVE1_MAX_FACTOR_ID]
    arena4_wave2_meta = [m for m in arena4_new_cutoff if WAVE1_MAX_FACTOR_ID < m["id"] <= WAVE2_MAX_FACTOR_ID]
    arena4_inflight_wave3_meta = [m for m in arena4_new_cutoff if m["id"] > WAVE2_MAX_FACTOR_ID]

    # Audit ALL historical rehits across entire live Arena 4 (including any in-flight Wave 3 rehits!)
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
    wave2_isolated_compliant_expr = wave1_wm_expr + len(arena4_wave2_meta)
    watermark_closure_exact = (
        delta_wm_vs_prerun == expected_delta_wm_expr
        and delta_nm_vs_prerun == len(arena4_new_cutoff)
        and delta_wm_vs_wave1
        == len(arena4_wave2_meta) + len(arena4_inflight_wave3_meta) + len(rehit_accepted_tightened)
        and len(arena4_pilot) == 7
        and len(arena4_wave1_meta) == 563
        and len(arena4_wave2_meta) == 864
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

    # P2 diagnostics across Wave 2 rejections (strictly capped at WAVE2_MAX_CANDIDATE_ID)
    wave1_rejs = [
        r for r in arena4_rejections if PILOT_MAX_CANDIDATE_ID < (r.get("candidate_id") or 0) <= WAVE1_MAX_CANDIDATE_ID
    ]
    wave2_rejs = [
        r for r in arena4_rejections if WAVE1_MAX_CANDIDATE_ID < (r.get("candidate_id") or 0) <= WAVE2_MAX_CANDIDATE_ID
    ]
    inflight_wave3_rejs = [r for r in arena4_rejections if (r.get("candidate_id") or 0) > WAVE2_MAX_CANDIDATE_ID]
    all_rej_reasons = Counter(r.get("reason") for r in arena4_rejections)
    wave2_rej_reasons = Counter(r.get("reason") for r in wave2_rejs)
    wave2_failure_tags: Counter[str] = Counter()
    anomaly_errors: list[dict[str, Any]] = []
    for r in arena4_rejections:
        reason = str(r.get("reason") or "")
        sj_raw = r.get("summary_json") or ""
        if any(
            tok in (reason + sj_raw).lower()
            for tok in ("toocomplex", "stored_equivalent_expr", "parse_error", "runtime_error")
        ):
            anomaly_errors.append({"candidate_id": r.get("candidate_id"), "reason": reason, "summary_json": sj_raw})
        cid = r.get("candidate_id") or 0
        if WAVE1_MAX_CANDIDATE_ID < cid <= WAVE2_MAX_CANDIDATE_ID and sj_raw:
            for fl in json.loads(sj_raw).get("failures", []):
                wave2_failure_tags[fl] += 1

    p1_checks = {
        "all_new_arena4_compliant_and_llm": all_new_compliant_llm,
        "new_expr_ids_exact_match_arena4": new_expr_ids_match_arena4,
        "zero_rehit_rejected_tightened": len(rehit_rejected_tightened) == 0,
        "watermark_delta_100pct_closed_vs_prerun_and_wave1": watermark_closure_exact,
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
    for pid in WAVE2_PROPOSAL_IDS:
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
            "v2-M2 Wave 2 (proposals 18..25 / jobs 3163..3170) post-run PR #256 tertiary watermark "
            "zero-leakage audit snapshot (strictly metadata-only, ZERO eval keys anywhere)"
        ),
        "baseline_snapshot_path": str(prerun_path),
        "stage2_snapshot_path": str(stage2_path),
        "wave1_snapshot_path": str(wave1_path),
        "environment": {
            "server_build_id": caps.get("build_id"),
            "server_version": caps.get("server_version"),
            "protocol_version": caps.get("protocol_version"),
            "auth_role": whoami.get("role"),
            "auth_username": whoami.get("username"),
        },
        "wave2_proposals_summary": proposals_meta_snap,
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
            "wave1_max_factor_id_expr": WAVE1_MAX_FACTOR_ID,
            "wave2_max_factor_id_expr": WAVE2_MAX_FACTOR_ID,
            "snapshot_cutoff_factor_id_expr": snapshot_cutoff_expr_id,
            "post_wave2_max_factor_id_all": latest_all_meta[0]["id"] if latest_all_meta else None,
            "post_wave2_max_factor_id_expr": latest_5_expr[0]["id"] if latest_5_expr else None,
            "latest_5_factors_expr": latest_5_expr,
            "new_expr_gt_66236_at_cutoff_total": len(new_expr_meta),
            "new_expr_pilot_count": len(arena4_pilot),
            "new_expr_wave1_count": len(arena4_wave1_meta),
            "new_expr_wave2_count": len(arena4_wave2_meta),
            "new_expr_inflight_wave3_plus_count": len(arena4_inflight_wave3_meta),
            "new_expr_wave2_id_range": [
                min(m["id"] for m in arena4_wave2_meta),
                max(m["id"] for m in arena4_wave2_meta),
            ]
            if arena4_wave2_meta
            else [],
            "new_expr_inflight_wave3_id_range": [
                min(m["id"] for m in arena4_inflight_wave3_meta),
                max(m["id"] for m in arena4_inflight_wave3_meta),
            ]
            if arena4_inflight_wave3_meta
            else [],
        },
        "rehit_historical_factors_le_66236": arena4_rehit,
        "arena1_only_watermark_sentinels_postrun": sentinels_post,
        "arena4_rejections_summary": {
            "total_all": len(arena4_rejections),
            "pilot_count": len(arena4_rejections) - len(wave1_rejs) - len(wave2_rejs) - len(inflight_wave3_rejs),
            "wave1_count": len(wave1_rejs),
            "wave2_count": len(wave2_rejs),
            "inflight_wave3_plus_count": len(inflight_wave3_rejs),
            "all_reasons": dict(all_rej_reasons),
            "wave2_reasons": dict(wave2_rej_reasons),
            "wave2_failure_tags": dict(wave2_failure_tags.most_common()),
            "anomaly_errors": anomaly_errors,
        },
        "watermark_reconciliation": {
            "baseline_prerun_compliant_expr": baseline_wm_expr,
            "stage2_postpilot_compliant_expr": stage2_wm_expr,
            "wave1_postrun_compliant_expr": wave1_wm_expr,
            "wave2_isolated_compliant_expr": wave2_isolated_compliant_expr,
            "post_snapshot_compliant_expr": post_wm_expr,
            "delta_compliant_vs_prerun": delta_wm_vs_prerun,
            "delta_compliant_vs_wave1": delta_wm_vs_wave1,
            "baseline_prerun_non_manual_expr": baseline_nm_expr,
            "post_snapshot_non_manual_expr": post_nm_expr,
            "delta_non_manual_vs_prerun": delta_nm_vs_prerun,
            "new_arena4_at_cutoff_total_expr": len(arena4_new_cutoff),
            "new_arena4_pilot_expr": len(arena4_pilot),
            "new_arena4_wave1_expr": len(arena4_wave1_meta),
            "new_arena4_wave2_expr": len(arena4_wave2_meta),
            "new_arena4_inflight_wave3_plus_expr": len(arena4_inflight_wave3_meta),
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

    # --- Step 2: Per-Route Wave 2 Attribution & Wave 1+2 Cumulative Scorecard ---
    wave1_acc_rows: list[dict[str, Any]] = []
    wave2_items: list[dict[str, Any]] = []
    for it in arena4_factors:
        f = it["factor"]
        fid = f["id"]
        if not isinstance(fid, int) or fid <= PILOT_MAX_FACTOR_ID:
            continue
        fs, gs = detect_fields_and_groups(f.get("expr_toml", ""), field_to_group)
        rec = {
            "kind": "F",
            "status": f["status"],
            "id": fid,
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
        if fid <= WAVE1_MAX_FACTOR_ID:
            if f["status"] == "accepted":
                wave1_acc_rows.append(make_factor_row(rec, "wave1", None, None))
        elif fid <= WAVE2_MAX_FACTOR_ID:
            wave2_items.append(rec)

    for r in wave2_rejs:
        fs, gs = detect_fields_and_groups(r.get("expr_toml", ""), field_to_group)
        wave2_items.append(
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

    assigned, attr_meta = attribute_wave2_items(wave2_items, proposals, timeline)

    def _star_score(row: dict[str, Any]) -> float:
        return (
            row["top5_ann_excess_5d"] * 100.0
            + row["ir"] * 4.0
            + row["corr_vol"] * 18.0
            + row["corr_size"] * 12.0
            + (2.5 if not row["auto_negated"] else 0.0)
        )

    routes_report: list[dict[str, Any]] = []
    all_wave2_acc: list[dict[str, Any]] = []
    all_wave2_rejf_ultimate: list[dict[str, Any]] = []

    for pid in WAVE2_PROPOSAL_IDS:
        p = proposals[pid]
        jp = p["job_progress"]
        its = assigned[pid]
        acc = [it for it in its if it["status"] == "accepted"]
        rejf = [it for it in its if it["status"] == "rejected"]
        reja = [it for it in its if it["status"] == "arena_rej"]
        gen = jp["generated_candidates"]
        dur = round(parse_ts(jp["finished_at"]) - parse_ts(jp["started_at"]), 2)
        pref_groups = set(p.get("preferred_field_groups") or [])
        explicit_forbid = EXPLICIT_FORBIDDEN_BY_PROPOSAL[pid]

        pref_hit_all = sum(1 for it in its if set(it["groups"]) & pref_groups)
        pref_hit_acc = sum(1 for it in acc if set(it["groups"]) & pref_groups)
        group_counts_all = Counter(g for it in its for g in it["groups"])
        explicit_violations = {g: sum(1 for it in its if g in it["groups"]) for g in sorted(explicit_forbid)}

        role_violations = {
            "ownership": sum(1 for it in its if "ownership" in it["groups"]),
            "fundamental_on_non_fund_route": (
                sum(1 for it in its if "fundamental" in it["groups"])
                if pid in INTENDED_NON_FUNDAMENTAL_ROUTES
                else None
            ),
            "intraday_on_non_id_route": (
                sum(1 for it in its if "intraday" in it["groups"])
                if pid in INTENDED_NON_INTRADAY_ROUTES
                else None
            ),
        }

        all_cap_bolt = sum(1 for it in its if has_linear_cap_bolton(it["expr"]))
        all_vol_bolt = sum(1 for it in its if has_linear_vol_bolton(it["expr"]))
        all_any_bolt = sum(1 for it in its if has_linear_cap_bolton(it["expr"]) or has_linear_vol_bolton(it["expr"]))

        acc_rows = [make_factor_row(it, "wave2", pid, p["job_id"]) for it in acc]
        acc_rows.sort(key=_star_score, reverse=True)
        all_wave2_acc.extend(acc_rows)

        # Near-miss ultimate-target Rejected factors (corr_vol in [-0.05, +0.10] & corr_size >= +0.15)
        for it in rejf:
            ev = it["eval"]
            if ev and -0.05 <= (ev.get("corr_vol") or -99.0) <= 0.10 and (ev.get("corr_size") or -99.0) >= 0.15:
                row = make_factor_row(it, "wave2_rejf", pid, p["job_id"])
                all_wave2_rejf_ultimate.append(row)

        def _ev_list(col: str, rows: list[dict[str, Any]]) -> list[float]:
            return [r["eval"][col] for r in rows if r.get("eval") and r["eval"].get(col) is not None]

        rej_ftags: Counter[str] = Counter()
        for it in reja:
            if it["summary_json"]:
                for fl in json.loads(it["summary_json"]).get("failures", []):
                    rej_ftags[fl] += 1

        rejf_gate_counts: Counter[str] = Counter()
        for it in rejf:
            ev = it["eval"]
            if not ev:
                continue
            failed = False
            if (ev.get("rank_ic_1d") or 0.0) < 0.015:
                rejf_gate_counts["rank_ic_1d_lt_0.015"] += 1
                failed = True
            if (ev.get("ir") or 0.0) < 0.80:
                rejf_gate_counts["ir_lt_0.80"] += 1
                failed = True
            if (ev.get("rank_ic_ann_ir") or 0.0) < 3.0:
                rejf_gate_counts["rank_ic_ann_ir_lt_3.0"] += 1
                failed = True
            if (ev.get("margin_bps") or 0.0) < 7.0:
                rejf_gate_counts["margin_bps_lt_7"] += 1
                failed = True
            if (ev.get("monotonicity") or 0.0) < 0.70:
                rejf_gate_counts["monotonicity_lt_0.70"] += 1
                failed = True
            if not failed:
                rejf_gate_counts["passed_numeric_gates_dedup_or_stability"] += 1

        top_nearmiss = [
            make_factor_row(it, "wave2_rejf", pid, p["job_id"])
            for it in sorted(rejf, key=lambda r: (r["eval"].get("fitness") or -99.0), reverse=True)[:3]
        ]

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
                "all_cap_bolton_count": all_cap_bolt,
                "all_vol_bolton_count": all_vol_bolt,
                "all_cap_or_vol_bolton_count": all_any_bolt,
                "all_cap_or_vol_bolton_rate": round(all_any_bolt / max(len(its), 1), 4),
                "accepted_quality": summarize_accepted_pool(acc_rows),
                "field_purity": {
                    "prefer_groups_hit_all": pref_hit_all,
                    "prefer_groups_hit_rate_all": round(pref_hit_all / max(len(its), 1), 4),
                    "prefer_groups_hit_acc": pref_hit_acc,
                    "group_counts_all": dict(group_counts_all.most_common()),
                    "explicit_forbidden_violations": explicit_violations,
                    "role_violations": role_violations,
                },
                "rejected_diagnostics": {
                    "rejf_gate_failures": dict(rejf_gate_counts.most_common()),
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
                "accepted_factors": acc_rows,
            }
        )

    total_gen = sum(r["generated_candidates"] for r in routes_report)
    total_acc = sum(r["accepted_count"] for r in routes_report)
    total_rejf = sum(r["rejected_factor_count"] for r in routes_report)
    total_reja = sum(r["arena_rejection_count"] for r in routes_report)

    wave2_pool_summary = summarize_accepted_pool(all_wave2_acc)
    wave1_pool_summary = summarize_accepted_pool(wave1_acc_rows)
    cumulative_acc = wave1_acc_rows + all_wave2_acc
    cumulative_pool_summary = summarize_accepted_pool(cumulative_acc)

    all_wave2_rejf_ultimate.sort(key=lambda r: (r["ir"], r["fitness"]), reverse=True)
    top_cumulative_stars = sorted(cumulative_acc, key=_star_score, reverse=True)[:20]

    return {
        "summary": {
            "PR256_P1_PASS": all(p1_checks.values()),
            "PR256_P2_PASS": all(p2_checks.values()),
            "attribution_accepted_exact_8_of_8": attr_meta["all_8_routes_accepted_count_exact"],
            "wave2_generated_total": total_gen,
            "wave2_accepted_total": total_acc,
            "wave2_rejected_factors_total": total_rejf,
            "wave2_arena_rejections_total": total_reja,
            "wave2_pre_eval_filtered_total": total_gen - (total_acc + total_rejf + total_reja),
            "wave2_yield_rate": round(total_acc / total_gen, 4),
            "wave2_all_items_cap_bolton": sum(r["all_cap_bolton_count"] for r in routes_report),
            "wave2_all_items_vol_bolton": sum(r["all_vol_bolton_count"] for r in routes_report),
            "wave2_all_items_cap_or_vol_bolton": sum(r["all_cap_or_vol_bolton_count"] for r in routes_report),
            "wave2_accepted_summary": wave2_pool_summary,
            "wave1_accepted_summary": wave1_pool_summary,
            "wave1_plus_wave2_cumulative": {
                "generated_total": 960 + total_gen,
                "accepted_total": len(cumulative_acc),
                "yield_rate": round(len(cumulative_acc) / (960 + total_gen), 4),
                "accepted_summary": cumulative_pool_summary,
            },
            "wave2_rejf_ultimate_target_count": len(all_wave2_rejf_ultimate),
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
        "all_wave2_accepted": sorted(all_wave2_acc, key=_star_score, reverse=True),
        "top_wave2_rejf_ultimate_nearmiss": all_wave2_rejf_ultimate[:15],
        "top_cumulative_stars": top_cumulative_stars,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor and audit v2-M2 Wave 2 (proposals 18..25) & PR #256")
    parser.add_argument("--watch", action="store_true", help="Watch proposals 18..25 until all reach terminal status")
    parser.add_argument("--poll-seconds", type=int, default=60, help="Polling interval in seconds for --watch")
    parser.add_argument("--timeout-minutes", type=int, default=120, help="Maximum wait duration in minutes for --watch")
    parser.add_argument("--timeline", type=Path, default=DEFAULT_TIMELINE_PATH, help="Watch timeline JSONL path")
    parser.add_argument("--prerun-snapshot", type=Path, default=DEFAULT_PRERUN_SNAPSHOT)
    parser.add_argument("--stage2-snapshot", type=Path, default=DEFAULT_STAGE2_SNAPSHOT)
    parser.add_argument("--wave1-snapshot", type=Path, default=DEFAULT_WAVE1_SNAPSHOT)
    parser.add_argument("--write-snapshot", type=Path, default=DEFAULT_AUDIT_SNAPSHOT)
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output path for full audit report")
    args = parser.parse_args()

    if args.watch:
        return watch_proposals(args.poll_seconds, args.timeout_minutes, args.timeline)

    result = run_audit(
        prerun_path=args.prerun_snapshot,
        stage2_path=args.stage2_snapshot,
        wave1_path=args.wave1_snapshot,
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
