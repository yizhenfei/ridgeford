"""Audit completed, non-replacing 5d GP runs against their arena admissions."""

import argparse
import json
import subprocess
from collections import Counter
from pathlib import Path

from analyze_v2_h35a_csi1000_dualpool_cm3 import assert_no_forbidden_keys_or_oos

DEFAULT_RUNS = [(7, 7330), (6, 7331)]
ARENA = {
    "market": "cn_a",
    "start_date": "2018-01-02",
    "end_date": "2024-12-31",
    "neutralize": "sector_size",
    "ic_horizon": 5,
    "exec_price": "open",
    "fee_bps": 15,
    "min_list_days": 60,
    "bar_interval": "1d",
}
GATES = (
    "min_rank_ic",
    "min_rank_ic_ann_ir",
    "max_two_sided_turnover",
    "min_rank_autocorr_1d",
    "min_margin_bps",
)


def read(*args):
    return json.loads(subprocess.check_output(["qsuite", *map(str, args), "--json"], timeout=60))


def summarize(arena, detail, members):
    run, elites = detail["run"], detail["elites"]
    cfg = json.loads(run["config_json"])
    budget = run["total_evaluated"]
    if run["status"] != "completed" or cfg["dedup_gate"]["allow_replace"] is not False:
        raise ValueError("requires completed GP with replacements disabled")
    if budget <= 0 or run["mining_arena_id"] != arena["id"]:
        raise ValueError("invalid evaluation count or arena")
    accepted, history, failures = [], Counter(), Counter()
    intra = both = 0
    outcomes = Counter(e["outcome"] for e in elites)
    for e in elites:
        if e["run_id"] != run["task_id"]:
            raise ValueError("elite belongs to another GP run")
        if e["outcome"] == "accepted":
            accepted.append(e["factor_id"])
            continue
        diag = json.loads(e["diagnostic_json"])
        failures.update(diag.get("gate1", diag).get("failures", []))
        if e["outcome"] == "gate2_dup":
            hist = diag["historical_conflict"]
            batch = diag["intra_conflict"] is not None
            if hist is not None:
                history[hist["factor_id"]] += 1
            intra += batch
            both += batch and hist is not None

    ids = set(accepted)
    for row in members:
        if (
            row["arena_id"] != arena["id"]
            or row["job_id"] != run["task_id"]
            or row["origin"] != "gp"
            or row["status"] != "accepted"
            or not row["discovery_end_date"]
            or row["discovery_end_date"] > arena["end_date"]
        ):
            raise ValueError("unexpected GP arena membership")
    cap = cfg["evolution"]["max_accepted"]
    counts_match = len(ids) == len(accepted) == len(members) == run["total_accepted"] <= cap
    if not counts_match or ids != {row["factor_id"] for row in members}:
        raise ValueError("GP accepted totals, elite IDs and arena IDs disagree")
    return {
        "arena_id": arena["id"],
        "run_id": run["task_id"],
        "universe": arena["universe"],
        "benchmark": arena["benchmark"],
        "arena_gates": {k: arena[k] for k in GATES},
        "total_evaluated": budget,
        "total_accepted": len(ids),
        "accepted_ids": sorted(ids),
        "accepted_per_1000": 1000 * len(ids) / budget,
        "core_secs": round(run["core_secs"], 3),
        "max_accepted": cap,
        "cap_reached": len(ids) == cap,
        "quality_gate": cfg["quality_gate"],
        "dedup_gate": cfg["dedup_gate"],
        "elite_outcomes": dict(outcomes),
        "gate1_failure_hits": dict(failures),
        "gate2_dup": {
            "historical": history.total(),
            "intra_batch": intra,
            "both": both,
            "neither": outcomes["gate2_dup"] - history.total() - intra + both,
            "historical_factor_hits": {str(k): v for k, v in history.items()},
        },
    }


def audit(arena_id, run_id):
    arena = read("mining-arena", "show", arena_id)["arena"]
    if arena["id"] != arena_id or any(arena[k] != v for k, v in ARENA.items()):
        raise ValueError(f"arena {arena_id} outside GP research scope")
    detail = read("gp", "show", run_id, "--arena", arena_id)
    if detail["run"]["task_id"] != run_id:
        raise ValueError("unexpected run ID")
    members = []
    while True:
        page = read(
            "mining-arena",
            "factors",
            arena_id,
            "--job",
            run_id,
            "--status",
            "accepted",
            "--origin",
            "gp",
            "--limit",
            100,
            "--offset",
            len(members),
        )
        members.extend(page["items"])
        if len(members) == page["total"]:
            return summarize(arena, detail, members)
        if not page["items"] or len(members) > page["total"]:
            raise ValueError("arena admission pagination mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", nargs=2, type=int, action="append", metavar=("ARENA", "RUN"))
    parser.add_argument("--out", type=Path, help="write JSON here instead of stdout")
    args = parser.parse_args()
    report = {"scope": ARENA, "runs": [audit(*pair) for pair in args.run or DEFAULT_RUNS]}
    assert_no_forbidden_keys_or_oos(report)
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
