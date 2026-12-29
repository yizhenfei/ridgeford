"""Read the frozen GP P0 runs from QSuite and audit the five matched factor pools."""

from __future__ import annotations

import argparse
import json
import subprocess
from collections import Counter
from pathlib import Path

from analyze_v2_h35a_csi1000_dualpool_cm3 import assert_no_forbidden_keys_or_oos
from v2_m2_intake_pipeline import fetch_study_json, validate_study_guard_payload

# Parent set, rolling set, equal-rank combine, LightGBM combine.
RUNS = {
    "A": (147, 151, 7297, 7298),
    "B": (158, 161, 7388, 7389),
    "C": (159, 162, 7386, 7387),
    "D": (154, 156, 7371, 7372),
    "E": (160, 163, 7390, 7391),
}
GP = set(range(73658, 73663))
CUTOFF = "2024-12-31"


def query(*args: str) -> dict:
    scope = [] if "--arena" in args else ["--study", "24"]
    cmd = ["qsuite", *scope, *args, "--json"]
    return json.loads(subprocess.check_output(cmd, timeout=120))


def check(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def validate_parents(parents: dict[str, set[int]], sources: dict[int, str]) -> set[int]:
    a, d = parents["A"], parents["D"]
    check(len(a) == 173 and len(d) == 187 and a < d, "A/D parent mismatch")
    added = d - a
    check({i for i in added if sources.get(i) == "gp"} == GP, "Unexpected GP cohort")
    check(all(sources.get(i) == "llm" for i in added - GP), "Unexpected non-GP cohort")
    for arm, expected in (("B", d - GP), ("C", a | GP), ("E", d - {73662})):
        check(parents[arm] == expected, f"{arm} parent mismatch")
    return added - GP


def validate_slices(fs: dict, parent: set[int], reference: dict) -> list[list[int]]:
    sid = fs["id"]
    expected = reference["spec"] | {"parent_set_id": fs["parent_set_id"]}
    check(fs["spec"] == expected, f"FS#{sid} changed selection rules")
    check(len(fs["slices"]) == 8, f"FS#{sid} expected 8 slices")
    matrix = []
    for seq, (s, r) in enumerate(zip(fs["slices"], reference["slices"], strict=True)):
        check(s["slice_seq"] == seq and s["segment_seq"] == 1, f"FS#{sid} slice order")
        keys = ("slice_seq", "window_start", "window_end", "effective_date", "eval_config_hash")
        check(all(s[k] == r[k] for k in keys), f"FS#{sid} window or evaluation mismatch")
        check(s["window_end"] < s["effective_date"] <= CUTOFF, f"FS#{sid} invalid date")
        group = set(s["factor_ids"])
        check(len(group) == len(s["factor_ids"]) == 24 and group <= parent,
              f"FS#{sid} slice {s['slice_seq']} not 24 distinct pool members")
        matrix.append(sorted(group))
    counts = Counter(i for group in matrix for i in group)
    check(set(counts) == set(fs["factor_ids"]), f"FS#{sid} union mismatch")
    check(dict(counts) == {r["factor_id"]: r["active_slices"] for r in fs["items"]},
          f"FS#{sid} active counts disagree with slices")
    return matrix


def signal(job_id: int, fs: dict, kind: str, reference: dict) -> tuple[dict, list[tuple]]:
    job = query("combine", "show", str(job_id))
    check(job["status"] == "completed", f"C#{job_id} status: {job['status']}")
    check(job["study_id"] == 24 and job["segment_seq"] == 1
          and job["factor_set_id"] == fs["id"] and job["combine_config"] == reference
          and set(job["input_factor_ids"]) == set(fs["factor_ids"]),
          f"C#{job_id} configuration or input mismatch")
    fid = job["result_factor_id"]
    row = query("factor", "show", str(fid))
    spec, metrics = row["lgbm_spec"], row["eval"]
    check(row["factor"]["kind"] == kind and spec["factor_set_id"] == fs["id"]
          and {x["id"] for x in spec["input_factors"]} == set(fs["factor_ids"])
          and spec["train_start_date"] == metrics["start_date"] == "2018-01-02"
          and spec["train_end_date"] == metrics["end_date"] == CUTOFF
          and spec["train_universe"] == metrics["universe"] == "all-stock"
          and metrics["fee_bps"] == 15, f"F#{fid} model or data mismatch")
    folds = spec["folds"]
    check(len(folds) == job["done_folds"] == job["total_folds"] == (8 if kind == "linear" else 82),
          f"F#{fid} incomplete folds")
    calendar = []
    for f in folds:
        check(f["active_features"] == 24 and f["pred_start"] <= f["pred_end"] <= CUTOFF,
              f"F#{fid} unexpected fold")
        calendar.append(tuple(f[k] for k in ("slice_seq", "train_start", "train_end",
                                              "valid_start", "valid_end", "pred_start", "pred_end")))
    fields = ("rank_ic_5d", "top5_ann_excess_5d", "top5_ir_5d", "ir", "two_sided_turnover",
              "top10_one_sided_turnover_5d", "corr_vol", "corr_size")
    result = {"combine_id": job_id, "factor_id": fid, "metrics": {k: metrics[k] for k in fields}}
    if kind == "lgbm":
        result["gp_gain_share"] = {
            str(x["factor_id"]): x["gain_share"] for x in spec["feature_importance"]
            if x["factor_id"] in GP
        }
    return result, calendar


def collect() -> dict:
    guards = []
    for sid in (24, 26, 27):
        payload = fetch_study_json(sid)
        st = payload["study"]
        check(not st["ignore_discovery_watermark"] and st["holdout_policy"] == "rolling_continuation"
              and st["segments"][0]["end_date"] == CUTOFF, f"Study {sid} watermark or period")
        guards.append(validate_study_guard_payload(payload, sid))
    pools = {}
    for arm, (pid, rid, _, _) in RUNS.items():
        for sid in (pid, rid):
            fs = query("factor-set", "show", str(sid))
            check(fs["study_id"] == 24 and fs["segment_seq"] == 1 and fs["status"] == "ready",
                  f"FS#{sid} study, segment or readiness")
            pools[sid] = fs
        check(pools[rid]["parent_set_id"] == pid, f"{arm} parent ID mismatch")
    parents = {arm: set(pools[ids[0]]["factor_ids"]) for arm, ids in RUNS.items()}
    sources = {}
    offset = 0
    while True:
        arena = query("factor", "list", "--arena", "7", "--status", "accepted",
                      "--max-discovery-end-date", CUTOFF, "--limit", "200",
                      "--offset", str(offset), "--sort", "id", "--order", "asc")
        sources.update({x["factor"]["id"]: x["factor"]["source"] for x in arena["items"]})
        offset += len(arena["items"])
        if offset >= arena["total"] or not arena["items"]:
            break
    llm = validate_parents(parents, sources)
    ref = pools[156]
    rules = {k: v for k, v in ref["spec"].items() if v is not None and k != "parent_set_id"}
    check(rules["exact_orthogonal"] and "manual" in rules["exclude_sources"]
          and {"ownership", "etf"} <= set(rules["exclude_field_groups"])
          and rules["max_discovery_end_date"] == CUTOFF
          and rules["rolling"]["watermark_mode"] == "segment_end", "Invalid FS#156 rules")
    configs = {kind: query("combine", "show", str(jid))["combine_config"]
               for kind, jid in (("linear", 7371), ("lgbm", 7372))}
    arms, calendars = {}, {}
    for arm, (pid, rid, eq, tree) in RUNS.items():
        fs = pools[rid]
        slices = validate_slices(fs, parents[arm], ref)
        item = {"parent_id": pid, "parent_count": len(parents[arm]), "rolling_id": rid,
                "unique_count": len(fs["factor_ids"]), "slices": slices}
        for kind, jid in (("linear", eq), ("lgbm", tree)):
            item[kind], calendar = signal(jid, fs, kind, configs[kind])
            check(calendars.setdefault(kind, calendar) == calendar, f"{arm} {kind} calendar drift")
        arms[arm] = item
    dates = [{"effective_date": s["effective_date"], "window_end": s["window_end"]}
             for s in ref["slices"]]
    return {"studies": guards, "cutoff": CUTOFF, "base_ids": sorted(parents["A"]),
            "llm_added": sorted(llm), "gp_added": sorted(GP), "selection": rules,
            "combine_configs": configs, "dates": dates, "arms": arms,
            "folds_by_slice": {k: [sum(f[0] == i for f in cal) for i in range(8)]
                               for k, cal in calendars.items()},
            "industry_note": "行业历史时点口径待核"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args().out
    snapshot = collect()
    assert_no_forbidden_keys_or_oos(snapshot)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snapshot, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                   encoding="utf-8")
