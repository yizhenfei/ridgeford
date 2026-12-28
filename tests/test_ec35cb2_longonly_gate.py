"""Deterministic 100% offline unit tests for Offline-12 deliverables.

Covers:
1. `scripts/check_ec35cb2_longonly_gate.py`:
   - Active fast champion `F#66308` passes all `fast_leg` hard gates.
   - Active slow champion `F#68490` passes baseline pure long-only line and
     flags pending upgrade `corr_size +0.4108 < +0.435`.
   - All 6 known intercepted candidates (`F#68503`, `F#69596`, `F#69609`,
     `F#70798`, `F#70799`, `F#70803`) return `INTERCEPT` with exact `failed_gates`.
   - Exact boundary checks (Track A, `slow_leg` OR logic, `fast_leg` ranges,
     `third_leg` overlap & 3-tier `y2022_excess`, missing/NaN/blind-state guards).
   - CLI JSON/Markdown output modes, input wrapper shapes, zero `"eval"` keys,
     and `--fail-on-intercept` exit codes.
2. `docs/experiments/v2-alpha-signal-registry.md` (v2.3) & mutual links with
   `docs/design/ridgeford-v2-llm-mining-playbook.md`, plus hygiene checks
   (zero unwhitelisted OOS leakage, zero personal paths, zero credentials).

ZERO `qworker`, ZERO `qsuite` CLI calls, ZERO network access.
"""

from __future__ import annotations

import importlib.util
import json
import math
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
GATE_SCRIPT_PATH = REPO_ROOT / "scripts" / "check_ec35cb2_longonly_gate.py"
HYGIENE_SCRIPT_PATH = REPO_ROOT / "scripts" / "check_alpha_branch_hygiene.py"
REGISTRY_PATH = REPO_ROOT / "docs" / "experiments" / "v2-alpha-signal-registry.md"
PLAYBOOK_PATH = REPO_ROOT / "docs" / "design" / "ridgeford-v2-llm-mining-playbook.md"
TEST_SELF_PATH = Path(__file__).resolve()


def _load_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


GATE = _load_module("check_ec35cb2_longonly_gate_mod", GATE_SCRIPT_PATH)
HYGIENE = _load_module("check_alpha_branch_hygiene_for_ec35cb2", HYGIENE_SCRIPT_PATH)

# Exact Study 24 Segment 1 (2018-01-02..2024-12-31, fee_bps=15.0) read-only metrics
CHAMPION_FAST_66308: dict[str, Any] = {
    "factor_id": 66308,
    "factor_set_id": 80,
    "combine_id": 3111,
    "name": "v2_bl3_fs80_id_lgcap_eqrank_pn_ss_lb60_s50",
    "role": "fast_leg",
    "end_date": "2024-12-31",
    "corr_vol": -0.24972689282402763,
    "corr_size": 0.3704680858874575,
    "corr_liq": 0.01658565407200789,
    "top10_one_sided_turnover_5d": 0.1632345521925145,
    "top5_ann_excess_5d": 0.10490737812271875,
    "top10_ann_excess_5d": 0.09326882665147304,
    "top10_ir_5d": 1.6112337392252267,
    "top10_ann_excess_20d": 0.0873570460093323,
    "top10_ir_20d": 1.4683263215283764,
    "ir": 2.267440827522173,
    "y2022_excess": 0.0692137591413106,
}

CHAMPION_SLOW_68490: dict[str, Any] = {
    "factor_id": 68490,
    "factor_set_id": 85,
    "combine_id": 3260,
    "name": "v2_m2_w2_fs85_eqrank_pn_ss_lb60_s20",
    "role": "slow_leg",
    "end_date": "2024-12-31",
    "corr_vol": -0.22828974582332762,
    "corr_size": 0.41082030496257455,
    "corr_liq": 0.14288916249545278,
    "top10_one_sided_turnover_5d": 0.12862942986658568,
    "top5_ann_excess_5d": 0.09276443186648455,
    "top10_ann_excess_5d": 0.08157399991632144,
    "top10_ir_5d": 1.7602477077944505,
    "top10_ann_excess_20d": 0.07169509932964972,
    "top10_ir_20d": 1.5645908876296537,
    "ir": 2.8350226137701826,
    "y2022_excess": 0.06191165731389548,
}

INTERCEPTED_CANDIDATES: dict[int, tuple[dict[str, Any], bool, list[str]]] = {
    68503: (
        {
            "factor_id": 68503,
            "factor_set_id": 90,
            "combine_id": 3321,
            "name": "v2_m2_w3_fs90_eqrank_pn_ss_lb60_s25",
            "role": "fast_leg",
            "end_date": "2024-12-31",
            "corr_vol": -0.23975995375367265,
            "corr_size": 0.4720361093153475,
            "top10_one_sided_turnover_5d": 0.11707134822123275,
            "top5_ann_excess_5d": 0.074042997463081,
            "top10_ann_excess_5d": 0.07501952861214294,
            "top10_ir_5d": 1.186248883220802,
            "top10_ann_excess_20d": 0.06444819717342241,
            "top10_ir_20d": 0.9996037476457408,
            "ir": 1.9135863201638466,
            "y2022_excess": 0.058394163922043774,
        },
        True,
        [
            "fast_top5_5d",
            "fast_top10_5d",
            "fast_top10_5d_ir",
            "fast_top10_20d",
            "fast_top10_20d_ir",
            "fast_to10_5d_range",
            "fast_corr_size_range",
        ],
    ),
    69596: (
        {
            "factor_id": 69596,
            "factor_set_id": 92,
            "combine_id": 3340,
            "name": "v2_m2_w3_fs92_eqrank_pn_ss_lb60_s15",
            "role": "slow_leg",
            "end_date": "2024-12-31",
            "corr_vol": -0.23931536801293898,
            "corr_size": 0.47436895638743326,
            "top10_one_sided_turnover_5d": 0.1297567178349122,
            "top5_ann_excess_5d": 0.08611662715851484,
            "top10_ann_excess_5d": 0.0827562156120346,
            "top10_ir_5d": 1.7120249412875557,
            "top10_ann_excess_20d": 0.07302643276669864,
            "top10_ir_20d": 1.5992487573645986,
            "ir": 2.584006066379008,
            "y2022_excess": 0.040228722149563204,
        },
        True,
        ["slow_top5_5d", "slow_y2022_excess"],
    ),
    69609: (
        {
            "factor_id": 69609,
            "factor_set_id": 94,
            "combine_id": 3344,
            "name": "v2_m2_w3_fs94_eqrank_pn_ss_lb60_s30",
            "role": "fast_leg",
            "end_date": "2024-12-31",
            "corr_vol": -0.26373901061949745,
            "corr_size": 0.4786717863501675,
            "top10_one_sided_turnover_5d": 0.14029366404403554,
            "top5_ann_excess_5d": 0.07274451950421593,
            "top10_ann_excess_5d": 0.07332567416281878,
            "top10_ir_5d": 1.3530539956618424,
            "top10_ann_excess_20d": 0.06942506753633135,
            "top10_ir_20d": 1.2965876089255421,
            "ir": 1.9852727307804754,
            "y2022_excess": 0.0464309037319591,
        },
        False,
        [
            "track_a_corr_vol",
            "fast_top5_5d",
            "fast_top10_5d",
            "fast_top10_5d_ir",
            "fast_top10_20d",
            "fast_top10_20d_ir",
            "fast_corr_size_range",
        ],
    ),
    70798: (
        {
            "factor_id": 70798,
            "factor_set_id": 95,
            "combine_id": 3384,
            "name": "v2_m2_w4_fs95_eqrank_pn_ss_lb60_s15",
            "role": "slow_leg",
            "end_date": "2024-12-31",
            "corr_vol": -0.24410784914758066,
            "corr_size": 0.38106159345102864,
            "top10_one_sided_turnover_5d": 0.11884507150928368,
            "top5_ann_excess_5d": 0.0849704724721296,
            "top10_ann_excess_5d": 0.08402306151478015,
            "top10_ir_5d": 1.831127623053508,
            "top10_ann_excess_20d": 0.07324435647910013,
            "top10_ir_20d": 1.556047323154812,
            "ir": 2.637833230310873,
            "y2022_excess": 0.05347496472392484,
        },
        True,
        ["slow_top5_5d", "slow_y2022_excess", "slow_corr_size_upgrade"],
    ),
    70799: (
        {
            "factor_id": 70799,
            "factor_set_id": 96,
            "combine_id": 3385,
            "name": "v2_m2_w4_fs96_eqrank_pn_ss_lb60_s25",
            "role": "fast_leg",
            "end_date": "2024-12-31",
            "corr_vol": -0.22916963840752638,
            "corr_size": 0.44738771124002985,
            "top10_one_sided_turnover_5d": 0.13532051704941198,
            "top5_ann_excess_5d": 0.0834659679862402,
            "top10_ann_excess_5d": 0.08259587653495855,
            "top10_ir_5d": 1.308184082547087,
            "top10_ann_excess_20d": 0.07101352193012286,
            "top10_ir_20d": 1.1127317636947733,
            "ir": 2.1591110070775223,
            "y2022_excess": 0.0755062124833051,
        },
        True,
        [
            "fast_top5_5d",
            "fast_top10_5d",
            "fast_top10_5d_ir",
            "fast_top10_20d",
            "fast_top10_20d_ir",
            "fast_corr_size_range",
        ],
    ),
    70803: (
        {
            "factor_id": 70803,
            "factor_set_id": 97,
            "combine_id": 3388,
            "name": "v2_m2_w4_fs97_eqrank_pn_ss_lb60_s15",
            "role": "third_leg",
            "end_date": "2024-12-31",
            "corr_vol": -0.24711822393958383,
            "corr_size": 0.6152173448692826,
            "top10_one_sided_turnover_5d": 0.10818197956946525,
            "top5_ann_excess_5d": 0.08457232359065017,
            "top10_ann_excess_5d": 0.08026535648906923,
            "top10_ir_5d": 1.5413492084689304,
            "top10_ann_excess_20d": 0.07734312336713868,
            "top10_ir_20d": 1.519452958878259,
            "ir": 1.8733731474686781,
            "y2022_excess": 0.045717015730109174,
            "cross_leg_overlap": 0,
        },
        True,
        ["third_ir", "third_top10_5d"],
    ),
}


def test_active_fast_champion_66308_passes_all_fast_leg_gates() -> None:
    res = GATE.evaluate_signal(CHAMPION_FAST_66308)
    assert res["verdict"] == "PASS"
    assert res["track_a_pass"] is True
    assert res["failed_gates"] == []
    assert res["pending_checks"] == ["fast_corr_vs_slow"]

    with_corr = dict(CHAMPION_FAST_66308, corr_vs_slow=0.28)
    res_full = GATE.evaluate_signal(with_corr, require_cross_leg=True)
    assert res_full["verdict"] == "PASS"
    assert res_full["failed_gates"] == []
    assert res_full["pending_checks"] == []

    with_high_corr = dict(CHAMPION_FAST_66308, corr_vs_slow=0.2801)
    res_fail = GATE.evaluate_signal(with_high_corr, require_cross_leg=True)
    assert res_fail["verdict"] == "INTERCEPT"
    assert res_fail["failed_gates"] == ["fast_corr_vs_slow"]


def test_active_slow_champion_68490_baseline_pass_and_upgrade_intercept() -> None:
    # Default upgrade mode intercepts ONLY on corr_size >= +0.435
    res_up = GATE.evaluate_signal(CHAMPION_SLOW_68490)
    assert res_up["slow_leg_mode"] == "upgrade"
    assert res_up["track_a_pass"] is True
    assert res_up["baseline_longonly_pass"] is True
    assert res_up["baseline_failed_gates"] == []
    assert res_up["upgrade_pass"] is False
    assert res_up["upgrade_failed_gates"] == ["slow_corr_size_upgrade"]
    assert res_up["verdict"] == "INTERCEPT"
    assert res_up["failed_gates"] == ["slow_corr_size_upgrade"]
    assert math.isclose(res_up["corr_size_gap_to_upgrade"], 0.435 - 0.41082030496257455, abs_tol=1e-5)

    # Explicit baseline mode (or is_baseline_anchor=True) passes baseline and still notes upgrade gap
    res_base = GATE.evaluate_signal(CHAMPION_SLOW_68490, slow_leg_mode="baseline")
    assert res_base["verdict"] == "PASS"
    assert res_base["failed_gates"] == []
    assert res_base["baseline_longonly_pass"] is True
    assert res_base["upgrade_pass"] is False
    assert res_base["upgrade_failed_gates"] == ["slow_corr_size_upgrade"]
    assert any("pending upgrade" in n for n in res_base["notes"])

    anchor_rec = dict(CHAMPION_SLOW_68490, is_baseline_anchor=True)
    res_anchor = GATE.evaluate_signal(anchor_rec)
    assert res_anchor["slow_leg_mode"] == "baseline"
    assert res_anchor["verdict"] == "PASS"
    assert res_anchor["failed_gates"] == []


@pytest.mark.parametrize("factor_id", sorted(INTERCEPTED_CANDIDATES))
def test_all_known_intercepted_candidates_exact_failed_gates(factor_id: int) -> None:
    record, expected_track_a, expected_failed = INTERCEPTED_CANDIDATES[factor_id]
    res = GATE.evaluate_signal(record)
    assert res["verdict"] == "INTERCEPT"
    assert res["track_a_pass"] is expected_track_a
    assert res["failed_gates"] == expected_failed

    if factor_id == 70803:
        assert res["checks"]["third_cross_leg_overlap"]["status"] == "PASS"
        assert res["checks"]["third_y2022_excess"]["status"] == "PASS"
        assert res["y2022_min_buffer_pass"] is True
        assert res["y2022_buffer_tier"] == "PASS_PRIMARY"


def test_boundary_conditions_track_a_and_all_roles() -> None:
    # Track A exact inclusive boundaries and epsilon violations
    ta_pass = {
        "role": "track_a_only",
        "corr_vol": -0.25,
        "corr_size": 0.32,
        "to10_5d": 0.18,
    }
    assert GATE.evaluate_signal(ta_pass)["verdict"] == "PASS"
    assert GATE.evaluate_signal(dict(ta_pass, corr_vol=0.25))["verdict"] == "PASS"
    assert GATE.evaluate_signal(dict(ta_pass, corr_vol=0.2501))["failed_gates"] == [
        "track_a_corr_vol"
    ]
    assert GATE.evaluate_signal(dict(ta_pass, corr_size=0.3199))["failed_gates"] == [
        "track_a_corr_size"
    ]
    assert GATE.evaluate_signal(dict(ta_pass, to10_5d=0.1801))["failed_gates"] == [
        "track_a_to10_5d"
    ]

    # slow_leg exact boundaries + OR logic on cross-leg metrics
    slow_edge = {
        "role": "slow_leg",
        "corr_vol": -0.25,
        "corr_size": 0.435,
        "to10_5d": 0.18,
        "top5_5d": 0.090,
        "top10_5d": 0.080,
        "top10_20d": 0.070,
        "yearly_breakdown": {"2022": {"ann_excess_return": 0.058}},
        "top200_overlap_vs_fast": 0.17,
        "corr_vs_fast": 0.40,
    }
    assert GATE.evaluate_signal(slow_edge, require_cross_leg=True)["verdict"] == "PASS"
    slow_or_corr = dict(slow_edge, top200_overlap_vs_fast=0.30, corr_vs_fast=0.28)
    assert GATE.evaluate_signal(slow_or_corr, require_cross_leg=True)["verdict"] == "PASS"
    slow_both_bad = dict(slow_edge, top200_overlap_vs_fast=0.1701, corr_vs_fast=0.2801)
    assert GATE.evaluate_signal(slow_both_bad, require_cross_leg=True)["failed_gates"] == [
        "slow_cross_leg_vs_fast"
    ]
    slow_missing_cross = {
        k: v
        for k, v in slow_edge.items()
        if k not in ("top200_overlap_vs_fast", "corr_vs_fast")
    }
    assert GATE.evaluate_signal(slow_missing_cross, require_cross_leg=True)[
        "failed_gates"
    ] == ["slow_cross_leg_vs_fast"]

    # fast_leg exact closed-interval boundaries
    fast_lo = {
        "role": "fast_leg",
        "corr_vol": -0.25,
        "corr_size": 0.36,
        "to10_5d": 0.13,
        "top5_5d": 0.095,
        "top10_5d": 0.088,
        "top10_5d_ir": 1.50,
        "top10_20d": 0.080,
        "top10_20d_ir": 1.35,
        "corr_vs_slow": 0.28,
    }
    assert GATE.evaluate_signal(fast_lo, require_cross_leg=True)["verdict"] == "PASS"
    fast_hi = dict(fast_lo, corr_size=0.43, to10_5d=0.18)
    assert GATE.evaluate_signal(fast_hi, require_cross_leg=True)["verdict"] == "PASS"
    assert GATE.evaluate_signal(dict(fast_lo, to10_5d=0.1299))["failed_gates"] == [
        "fast_to10_5d_range"
    ]
    assert GATE.evaluate_signal(dict(fast_lo, corr_size=0.4301))["failed_gates"] == [
        "fast_corr_size_range"
    ]

    # third_leg overlap strictness and 3-tier y2022_excess
    third_ok = {
        "role": "third_leg",
        "corr_vol": 0.0,
        "corr_size": 0.32,
        "to10_5d": 0.18,
        "cross_leg_overlap": 0,
        "ir": 2.20,
        "top10_5d": 0.090,
        "y2022_excess": 0.045,
    }
    r_ok = GATE.evaluate_signal(third_ok, require_cross_leg=True)
    assert r_ok["verdict"] == "PASS"
    assert r_ok["y2022_buffer_tier"] == "PASS_PRIMARY"

    r_buf = GATE.evaluate_signal(dict(third_ok, y2022_excess=0.030), require_cross_leg=True)
    assert r_buf["verdict"] == "INTERCEPT"
    assert r_buf["failed_gates"] == ["third_y2022_excess"]
    assert r_buf["y2022_min_buffer_pass"] is True
    assert r_buf["y2022_buffer_tier"] == "BUFFER_ONLY_BELOW_PRIMARY"

    r_low = GATE.evaluate_signal(dict(third_ok, y2022_excess=0.0299), require_cross_leg=True)
    assert r_low["y2022_min_buffer_pass"] is False
    assert r_low["y2022_buffer_tier"] == "BELOW_MIN_BUFFER"

    for bad_ov in (1, -1, True, 0.0):
        res_bad = GATE.evaluate_signal(dict(third_ok, cross_leg_overlap=bad_ov))
        assert "third_cross_leg_overlap" in res_bad["failed_gates"]

    # NaN / blind-state / unknown role guards
    nan_rec = dict(ta_pass, corr_vol=float("nan"))
    assert GATE.evaluate_signal(nan_rec)["failed_gates"] == ["track_a_corr_vol"]

    with pytest.raises(ValueError, match="Blind-state guard"):
        GATE.evaluate_signal(dict(ta_pass, end_date="2025-01-02"))  # blind-state guard test

    with pytest.raises(ValueError, match="Unsupported role"):
        GATE.evaluate_signal(dict(ta_pass, role="unknown_role"))


def test_cli_json_and_markdown_outputs_and_exit_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    batch_items = [
        CHAMPION_FAST_66308,
        dict(CHAMPION_SLOW_68490, is_baseline_anchor=True),
        *[INTERCEPTED_CANDIDATES[fid][0] for fid in sorted(INTERCEPTED_CANDIDATES)],
    ]
    input_wrapped = tmp_path / "candidates.json"
    input_wrapped.write_text(json.dumps({"candidates": batch_items}), encoding="utf-8")
    json_out = tmp_path / "gate_report.json"
    md_out = tmp_path / "gate_report.md"

    rc_fail = GATE.main(
        [
            "--input",
            str(input_wrapped),
            "--json-out",
            str(json_out),
            "--md-out",
            str(md_out),
            "--fail-on-intercept",
        ]
    )
    assert rc_fail == 1

    report = json.loads(json_out.read_text(encoding="utf-8"))
    assert report["schema_version"] == "ec35cb2-longonly-gate-v1"
    assert HYGIENE.find_eval_keys_recursive(report) == []
    assert report["summary"]["total"] == 8
    assert report["summary"]["pass_count"] == 2
    assert report["summary"]["intercept_count"] == 6

    md = md_out.read_text(encoding="utf-8")
    assert "| F#66308 |" in md
    assert "| F#68490 |" in md
    assert "| F#70803 |" in md
    assert "**PASS**" in md
    assert "**INTERCEPT**" in md

    # Single-dict JSON + stdout markdown + exit code 0 when PASS
    single_in = tmp_path / "single.json"
    single_in.write_text(json.dumps(CHAMPION_FAST_66308), encoding="utf-8")
    rc_ok = GATE.main(
        ["--input", str(single_in), "--format", "markdown", "--fail-on-intercept"]
    )
    assert rc_ok == 0
    captured = capsys.readouterr().out
    assert "F#66308" in captured
    assert "PASS" in captured

    # List JSON + stdout json
    list_in = tmp_path / "list.json"
    list_in.write_text(json.dumps([CHAMPION_FAST_66308]), encoding="utf-8")
    rc_list = GATE.main(["--input", str(list_in), "--format", "json"])
    assert rc_list == 0
    parsed_stdout = json.loads(capsys.readouterr().out)
    assert parsed_stdout["summary"]["pass_count"] == 1
    assert HYGIENE.find_eval_keys_recursive(parsed_stdout) == []


def test_registry_v23_completeness_and_playbook_mutual_links() -> None:
    reg_text = REGISTRY_PATH.read_text(encoding="utf-8")
    pb_text = PLAYBOOK_PATH.read_text(encoding="utf-8")

    # All FS#69..97 present
    for fsid in range(69, 98):
        assert f"`FS#{fsid}`" in reg_text, f"Missing FS#{fsid} in registry"

    for token in (
        "v2.3",
        "F#68490",
        "F#66308",
        "BT#2332",
        "BT#2331",
        "13.57%",
        "10.28%",
        "1.131",
        "1.320",
        "14.48%",
        "11.80%",
        "1.091",
        "vol_ortho=0",
        "fmin=1250",
        "PR #272",
        "accepted_only = false",
        "F#68503",
        "F#69596",
        "F#69609",
        "F#70798",
        "F#70799",
        "F#70803",
        "69070",
        "68742",
        "70773",
        "70089",
        "69687",
        "70051",
        "70501",
        "70657",
        "70500",
        "70715",
        "69975",
        "67122",
        "67232",
        "../design/ridgeford-v2-llm-mining-playbook.md",
        "../../scripts/check_ec35cb2_longonly_gate.py",
    ):
        assert token in reg_text, f"Missing token {token!r} in registry"

    # Mutual link in playbook
    assert "../experiments/v2-alpha-signal-registry.md" in pb_text
    assert "../../scripts/check_ec35cb2_longonly_gate.py" in pb_text


def test_registry_v24_completeness_and_hygiene() -> None:
    reg_text = REGISTRY_PATH.read_text(encoding="utf-8")

    # All FS#98..116 present
    for fsid in range(98, 117):
        assert f"`FS#{fsid}`" in reg_text, f"Missing FS#{fsid} in v2.4 registry"

    for token in (
        "v2.4",
        "FS#98",
        "0.491725",
        "F#70805",
        "F#70808",
        "F#70810",
        "F#70811",
        "F#71184",
        "F#71285",
        "F#71261",
        "F#71153",
        "F#72075",
        "F#72074",
        "F#68742",
        "BT#2380",
        "BT#2385",
        "39.83%",
        "8.72%",
        "1.385",
        "12.08%",
        "18.02%",
        "12.56%",
        "10.59%",
        "11.51%",
        "F#72079",
        "C#3840",
        "+0.1791",
        "+0.6513",
        "arena_id = 6",
        "cn_a_csi800_sector_size_5d_2018_2024",
        "0.009 / 0.22 / 15.0 / 0.10 / 0.80",
        "[0.018, 0.042]",
        "Parent A (440)",
        "Parent B (469)",
        "Item 337",
        "v2.5",
    ):
        assert token in reg_text, f"Missing v2.4 token {token!r} in registry"

    oos = HYGIENE.check_oos_date_leakage("docs/experiments/v2-alpha-signal-registry.md", reg_text)
    assert oos["status"] == "PASS", f"OOS date leak(s) in v2.4 registry: {oos['leaks']}"
    assert oos["leak_count"] == 0


def test_registry_v25_completeness_and_hygiene() -> None:
    reg_text = REGISTRY_PATH.read_text(encoding="utf-8")

    # All FS#117..122 present
    for fsid in range(117, 123):
        assert f"`FS#{fsid}`" in reg_text, f"Missing FS#{fsid} in v2.5 registry"

    for token in (
        "v2.5",
        "6002944",
        "98.4%",
        "77.5%",
        "100.0%",
        "0/0/0/0/0",
        "63.2%",
        "25.6%",
        "74.1%",
        "57.1%",
        *[f"C#{cid}" for cid in range(4793, 4804)],
        "F#72089",
        "F#72087",
        "F#72090",
        "F#72079",
        "F#72091",
        "8.41%",
        "7.50%",
        "20.92%",
        "1.4425×",
        "1.4823×",
        "1.3547×",
        "1.3506×",
        "1.2739×",
        "A5-H1",
        "A5-H2",
        "Backlog #12B",
        "v2.6",
    ):
        assert token in reg_text, f"Missing v2.5 token {token!r} in registry"

    oos = HYGIENE.check_oos_date_leakage("docs/experiments/v2-alpha-signal-registry.md", reg_text)
    assert oos["status"] == "PASS", f"OOS date leak(s) in v2.5 registry: {oos['leaks']}"
    assert oos["leak_count"] == 0

    san = HYGIENE.check_sanitization(
        "docs/experiments/v2-alpha-signal-registry.md", reg_text, strict_personal_paths=True
    )
    assert san["failures"] == [], f"Sanitization failures in v2.5 registry: {san['failures']}"
    assert san["warnings"] == [], f"Sanitization warnings in v2.5 registry: {san['warnings']}"


@pytest.mark.parametrize(
    ("file_path", "rel_name"),
    [
        (REGISTRY_PATH, "docs/experiments/v2-alpha-signal-registry.md"),
        (GATE_SCRIPT_PATH, "scripts/check_ec35cb2_longonly_gate.py"),
        (TEST_SELF_PATH, "tests/test_ec35cb2_longonly_gate.py"),
    ],
)
def test_offline12_files_pass_oos_and_sanitization_hygiene(
    file_path: Path, rel_name: str
) -> None:
    text = file_path.read_text(encoding="utf-8")
    oos = HYGIENE.check_oos_date_leakage(rel_name, text)
    assert oos["status"] == "PASS", f"OOS date leak(s) in {rel_name}: {oos['leaks']}"
    assert oos["leak_count"] == 0

    san = HYGIENE.check_sanitization(rel_name, text, strict_personal_paths=True)
    assert san["failures"] == [], f"Sanitization failures in {rel_name}: {san['failures']}"
    assert san["warnings"] == [], f"Sanitization warnings in {rel_name}: {san['warnings']}"
