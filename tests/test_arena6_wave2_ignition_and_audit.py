"""100% offline deterministic tests for Offline-15 deliverables:
1. Static red-line linter for `docs/experiments/v2-m2-csi800-arena6-wave2-and-gp-ignition-cli.md`
   and all 3 legacy-enum Hybrid GP `80x10` templates under `configs/gp/`.
2. Unit & regression tests for `scripts/audit_csi800_arena6_wave2.py` covering:
   - `--dry-run-fixture` end-to-end execution and checked snapshot output;
   - PR #275 strict 8-route attribution (`0` spillover) and FAIL on missing/null/mismatched FKs;
   - strict LLM vs GP engine segregation (zero cross-pool contamination);
   - PR #256 9-stage global watermark closure (anchored at Stage 8 = `26,234`) & drift catches;
   - `H-CSI800-1` automatic verdict boundaries (`PASS`, `FAIL`, `FALSIFIED` on Acc & y2022);
   - recursive zero `"eval"` / `"evals"` key interception;
   - Arena 1 zero `factor show` hard guard;
   - self-hygiene sanitization & blind-state OOS date checks across all 6 deliverables.

ZERO `qworker`, ZERO `qsuite`, ZERO network calls, ZERO writes outside pytest `tmp_path`.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import re
import shlex
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
IGNITION_DOC = (
    REPO_ROOT / "docs" / "experiments" / "v2-m2-csi800-arena6-wave2-and-gp-ignition-cli.md"
)
GP_DIR = REPO_ROOT / "configs" / "gp"
STAGE8_ANCHOR_PATH = (
    REPO_ROOT / "docs" / "experiments" / "data" / "csi800_arena5_w1_pr256_snapshot.json"
)


def _load_module(name: str, filename: str) -> ModuleType:
    path = SCRIPTS_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


AUDIT = _load_module("audit_csi800_arena6_wave2_unit", "audit_csi800_arena6_wave2.py")
HYGIENE = _load_module("check_alpha_branch_hygiene_arena6", "check_alpha_branch_hygiene.py")
DISSECT = _load_module("dissect_96_gems_ast_arena6", "dissect_96_gems_ast.py")

VALID_CN_A_FIELDS: dict[str, str] = dict(DISSECT.CN_A_FIELD_TO_GROUP)
BANNED_FIELD_GROUPS: frozenset[str] = frozenset({"security_ownership", "ownership", "etf"})
FAKE_FIELD_ALIASES: tuple[str, ...] = ("fin_op_profit_ttm", "fin_net_profit_dedt_ttm")
TRAP_TOKENS: tuple[str, ...] = (
    "id_down_vol_share",
    "id_path_efficiency",
    "where(lt(bench_close,bench_open)",
    "where(lt(bench_close, bench_open)",
)
LEGACY_GP_VALID_ENUMS: frozenset[str] = frozenset(
    {
        "price_volume",
        "daily_basic",
        "money_flow",
        "margin_trading",
        "financial_report",
        "events",
        "intraday",
    }
)
BANNED_GP_ENUMS: frozenset[str] = frozenset(
    {
        "fundamental",
        "cap_valuation",
        "flow_margin",
        "ohlcv",
        "event",
        "ownership",
        "etf",
        "security_ownership",
    }
)
EXPECTED_GP_SCHEMA_KEYS: frozenset[str] = frozenset(
    {
        "name",
        "seed",
        "space",
        "evolution",
        "split",
        "fitness",
        "window_probe",
        "quality_gate",
        "dedup_gate",
    }
)
EXPECTED_GP_SPECS: dict[str, dict[str, Any]] = {
    "arena6_hybrid_gp_leg_fund_template.json": {
        "name": "arena6_hybrid_gp_leg_fund_80x10",
        "field_groups": ["financial_report", "daily_basic", "price_volume"],
        "seed_factor_ids": [71838, 71495, 71180, 71034, 71526, 71465, 71672, 71514, 71767, 71033],
    },
    "arena6_hybrid_gp_leg_flow_event_template.json": {
        "name": "arena6_hybrid_gp_leg_flow_event_80x10",
        "field_groups": ["events", "money_flow", "margin_trading", "daily_basic", "price_volume"],
        "seed_factor_ids": [71659, 71905, 71189, 71191, 70888, 70909, 71942, 71536],
    },
    "arena6_hybrid_gp_leg_intraday_template.json": {
        "name": "arena6_hybrid_gp_leg_intraday_80x10",
        "field_groups": ["intraday", "price_volume"],
        "seed_factor_ids": [70931, 71643, 71737, 71456],
    },
}
EXPECTED_W2_TITLES: list[str] = [spec["title"] for spec in AUDIT.ARENA6_W2_SLOT_SPECS.values()]
PREFIXED_FIELD_RE = re.compile(r"\b(?:fin|id|evt|mf|bench)_[a-z0-9_]+\b")
POST_2024_DATE_RE = re.compile(
    r"\b(202[5-9]|20[3-9]\d)-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b"
)


# ---------------------------------------------------------------------------
# Helpers for parsing Ignition CLI Doc
# ---------------------------------------------------------------------------


def _parse_bash_commands(md_text: str, prefix: str) -> list[dict[str, Any]]:
    bash_blocks = re.findall(r"```bash\n(.*?)```", md_text, flags=re.DOTALL)
    commands: list[dict[str, Any]] = []
    prefix_tokens = prefix.split()
    for block in bash_blocks:
        logical_lines: list[str] = []
        buf = ""
        for raw_line in block.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                if buf:
                    logical_lines.append(buf)
                    buf = ""
                continue
            if stripped.endswith("\\"):
                buf += stripped[:-1].rstrip() + " "
            else:
                buf += stripped
                logical_lines.append(buf)
                buf = ""
        if buf:
            logical_lines.append(buf)

        for cmd in logical_lines:
            if not cmd.startswith(prefix):
                continue
            tokens = shlex.split(cmd)
            flags: dict[str, Any] = {}
            i = len(prefix_tokens)
            while i < len(tokens):
                tok = tokens[i]
                if tok == "--json":
                    flags["json"] = True
                    i += 1
                elif tok.startswith("--"):
                    assert i + 1 < len(tokens), f"Missing value for flag {tok}"
                    flags[tok[2:]] = tokens[i + 1]
                    i += 2
                else:
                    raise AssertionError(f"Unexpected positional token: {tok}")
            commands.append({"raw": cmd, "flags": flags})
    return commands


def _split_prohibited_and_positive_sections(md_text: str) -> tuple[str, str]:
    start_marker = "<!-- PROHIBITED_ZONE_START -->"
    end_marker = "<!-- PROHIBITED_ZONE_END -->"
    assert start_marker in md_text and end_marker in md_text, (
        "Ignition doc must isolate prohibited bans with explicit zone markers"
    )
    pre, rest = md_text.split(start_marker, 1)
    prohibited, post = rest.split(end_marker, 1)
    return pre + "\n" + post, prohibited


def _lint_ignition_doc_text(md_text: str) -> None:
    positive_text, prohibited_text = _split_prohibited_and_positive_sections(md_text)

    # 1. Zero OOS dates across whole doc (via hygiene gate) and zero post-2024 dates in bash blocks
    oos = HYGIENE.check_oos_date_leakage("docs/experiments/arena6_ignition.md", md_text)
    assert oos["status"] == "PASS", f"OOS date leak in ignition doc: {oos['leaks']}"
    for block in re.findall(r"```bash\n(.*?)```", md_text, flags=re.DOTALL):
        assert not POST_2024_DATE_RE.search(block), (
            f"Post-2024 date found in bash CLI block: {POST_2024_DATE_RE.findall(block)}"
        )

    # 2. Frozen Arena 6 metadata & mining-arena create command
    for req_tok in (
        "arena_id = 6",
        "cn_a_csi800_sector_size_5d_2018_2024",
        "000906.SH",
        "H00300.CSI",
        "0.009",
        "0.22",
        "15.0",
        "0.10",
        "0.80",
        "2018-01-02",
        "2024-12-31",
        "sector_size",
        "min_list_days",
    ):
        assert req_tok in positive_text, f"Missing frozen Arena 6 contract token: {req_tok}"

    create_cmds = _parse_bash_commands(md_text, "qsuite mining-arena create")
    assert len(create_cmds) == 1, f"Expected 1 mining-arena create command, got {len(create_cmds)}"
    cf = create_cmds[0]["flags"]
    assert cf["name"] == "cn_a_csi800_sector_size_5d_2018_2024"
    assert cf["universe"] == "000906.SH"
    assert cf["benchmark"] == "H00300.CSI"
    assert cf["neutralize"] == "sector_size"
    assert cf["exec-price"] == "open"
    assert int(cf["min-list-days"]) == 60
    assert float(cf["fee-bps"]) == pytest.approx(15.0)
    assert cf["start-date"] == "2018-01-02"
    assert cf["end-date"] == "2024-12-31"
    assert float(cf["min-margin-bps"]) == pytest.approx(15.0)
    assert float(cf["max-turnover"]) == pytest.approx(0.10)
    assert float(cf["min-rank-autocorr"]) == pytest.approx(0.80)
    assert float(cf["min-rank-ic-5d"]) == pytest.approx(0.009)
    assert float(cf["min-rank-ic-ir-5d"]) == pytest.approx(0.22)

    # 3. Exactly 8 Wave 2 llm-mine propose commands
    propose_cmds = _parse_bash_commands(md_text, "qsuite llm-mine propose")
    assert len(propose_cmds) == 8, f"Expected 8 llm-mine propose commands, got {len(propose_cmds)}"
    assert [c["flags"].get("title") for c in propose_cmds] == EXPECTED_W2_TITLES

    for entry in propose_cmds:
        raw = entry["raw"]
        flags = entry["flags"]
        title = flags["title"]
        guidance = flags["guidance"]
        assert flags.get("arena") == "6", f"{title}: must target --arena 6"
        assert flags.get("model-id") == "20", f"{title}: must target --model-id 20"
        assert flags.get("max-candidates") == "200", f"{title}: max-candidates must be 200"
        assert flags.get("max-rounds") == "25", f"{title}: max-rounds must be 25"
        assert flags.get("max-total-cost") == "80.00", f"{title}: max-total-cost must be 80.00"
        assert flags.get("json") is True, f"{title}: missing --json"
        max_to = float(flags["max-turnover"])
        assert 0.0 < max_to <= 0.10, f"{title}: max-turnover {max_to} must be <= 0.10"
        assert "2sTO in [0.018, 0.042]" in guidance, f"{title}: missing [0.018, 0.042] band"
        assert "0.050" in guidance, f"{title}: missing 0.050 CSI 800 fee cliff warning"

        pref_groups = {g.strip() for g in flags.get("prefer-groups", "").split(",") if g.strip()}
        assert pref_groups.isdisjoint(BANNED_FIELD_GROUPS), (
            f"{title}: banned field group in --prefer-groups: {pref_groups & BANNED_FIELD_GROUPS}"
        )

        # CLI commands must never contain security_ownership or fake financial aliases
        assert "security_ownership" not in raw, f"{title}: forbidden security_ownership in CLI"
        for fake in FAKE_FIELD_ALIASES:
            assert fake not in raw, f"{title}: fake field alias `{fake}` in CLI"

        # Positive MECHANISM zone must only contain verified, non-banned real cn_a fields
        assert "MECHANISM:" in guidance, f"{title}: missing MECHANISM: section"
        mechanism = guidance.split("MECHANISM:", 1)[1]
        for trap in TRAP_TOKENS:
            assert trap not in mechanism, f"{title}: trap `{trap}` leaked into MECHANISM"
        for bad_group in BANNED_FIELD_GROUPS:
            assert bad_group not in mechanism, f"{title}: banned group `{bad_group}` in MECHANISM"
        for ftok in PREFIXED_FIELD_RE.findall(mechanism):
            assert ftok in VALID_CN_A_FIELDS, (
                f"{title}: unverified field `{ftok}` in MECHANISM"
            )
            assert VALID_CN_A_FIELDS[ftok] not in BANNED_FIELD_GROUPS, (
                f"{title}: banned-group field `{ftok}` in MECHANISM"
            )

    # 4. Positive doc zones outside isolated PROHIBITED_ZONE must stay free of fake/trap/banned tokens
    for fake in FAKE_FIELD_ALIASES:
        assert fake not in positive_text, f"Fake field `{fake}` leaked outside PROHIBITED_ZONE"
    for trap in TRAP_TOKENS:
        assert trap not in positive_text, f"Trap token `{trap}` leaked outside PROHIBITED_ZONE"
    assert "security_ownership" not in positive_text, (
        "security_ownership leaked outside PROHIBITED_ZONE"
    )

    # Isolated PROHIBITED_ZONE must explicitly document every required ban
    for req_ban in (
        "id_down_vol_share",
        "id_path_efficiency",
        "where(lt(bench_close,bench_open),x,0)",
        "#71189",
        "#70931",
        "fin_op_profit_ttm",
        "fin_net_profit_dedt_ttm",
        "fin_profit_dedt_ttm",
        "security_ownership",
        "ownership",
        "etf",
    ):
        assert req_ban in prohibited_text, f"PROHIBITED_ZONE missing mandatory ban: {req_ban}"

    # 5. All prefixed fields in positive doc sections exist in 100 verified cn_a fields
    for ftok in PREFIXED_FIELD_RE.findall(positive_text):
        assert ftok in VALID_CN_A_FIELDS, f"Unverified field `{ftok}` in ignition doc positive zone"
        assert VALID_CN_A_FIELDS[ftok] not in BANNED_FIELD_GROUPS

    # 6. GP start commands + Pre-flight Checklist requirements
    gp_cmds = _parse_bash_commands(md_text, "qsuite gp start")
    assert len(gp_cmds) == 3, f"Expected 3 gp start commands, got {len(gp_cmds)}"
    for gcmd in gp_cmds:
        assert gcmd["flags"].get("arena") == "6"
        assert gcmd["flags"].get("json") is True
        cfg_path = REPO_ROOT / gcmd["flags"]["config"]
        assert cfg_path.exists(), f"Missing GP template referenced by CLI: {cfg_path}"

    for preflight_tok in ("Wave 3C", "--live", "Item 337", "Parent A 440 + Parent B 469", "PR #281", "ExactDedup"):
        assert preflight_tok in positive_text, f"Missing Pre-flight Checklist item: {preflight_tok}"


def _lint_gp_template(filename: str, payload: dict[str, Any]) -> None:
    expected = EXPECTED_GP_SPECS[filename]
    assert set(payload.keys()) == EXPECTED_GP_SCHEMA_KEYS, (
        f"{filename}: unexpected top-level keys {sorted(payload.keys())}"
    )
    assert AUDIT.find_forbidden_eval_keys_recursive(payload) == []
    assert payload["name"] == expected["name"]
    assert payload["seed"]["mode"] == "hybrid"
    assert payload["seed"]["source"] == "explicit"
    seed_ids = payload["seed"]["seed_factor_ids"]
    assert seed_ids == expected["seed_factor_ids"]
    assert all(isinstance(sid, int) and not isinstance(sid, bool) and sid > 0 for sid in seed_ids)
    assert len(seed_ids) == len(set(seed_ids)), f"{filename}: duplicate seed_factor_ids"

    groups = payload["space"]["field_groups"]
    assert groups == expected["field_groups"]
    assert set(groups).issubset(LEGACY_GP_VALID_ENUMS)
    assert set(groups).isdisjoint(BANNED_GP_ENUMS)

    assert payload["evolution"]["population_size"] == 80
    assert payload["evolution"]["generations"] == 10
    assert payload["quality_gate"]["auto_flip_sign"] is False
    assert payload["quality_gate"]["max_two_sided_turnover"] <= 0.10
    assert payload["quality_gate"]["min_margin_bps"] >= 15.0
    assert payload["quality_gate"]["min_rank_autocorr_1d"] >= 0.80
    assert payload["dedup_gate"]["allow_replace"] is False

    raw_text = json.dumps(payload, ensure_ascii=False)
    assert not POST_2024_DATE_RE.search(raw_text), f"{filename}: contains OOS date > 2024-12-31"


# ---------------------------------------------------------------------------
# Part 1: Static Linter Tests on Ignition Doc & GP JSON Templates
# ---------------------------------------------------------------------------


def test_ignition_doc_passes_redline_linter() -> None:
    assert IGNITION_DOC.exists(), f"Missing ignition doc: {IGNITION_DOC}"
    _lint_ignition_doc_text(IGNITION_DOC.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("case_id", "mutator"),
    [
        (
            "wrong_arena",
            lambda txt: txt.replace(
                "qsuite llm-mine propose --arena 6 --model-id 20",
                "qsuite llm-mine propose --arena 5 --model-id 20",
                1,
            ),
        ),
        (
            "wrong_model_id",
            lambda txt: txt.replace(
                "qsuite llm-mine propose --arena 6 --model-id 20",
                "qsuite llm-mine propose --arena 6 --model-id 19",
                1,
            ),
        ),
        ("turnover_gt_0_10", lambda txt: txt.replace("--max-turnover 0.07", "--max-turnover 0.15", 1)),
        (
            "security_ownership_prefer_group",
            lambda txt: txt.replace(
                '--prefer-groups "fundamental,cap_valuation,ohlcv"',
                '--prefer-groups "fundamental,security_ownership,ohlcv"',
                1,
            ),
        ),
        (
            "etf_prefer_group",
            lambda txt: txt.replace(
                '--prefer-groups "flow_margin,cap_valuation,ohlcv"',
                '--prefer-groups "flow_margin,etf,ohlcv"',
                1,
            ),
        ),
        (
            "fake_fin_op_profit_in_mechanism",
            lambda txt: txt.replace("fin_ocf_sq/fin_revenue_sq", "fin_op_profit_ttm/fin_revenue_sq", 1),
        ),
        (
            "fake_fin_net_profit_dedt_in_mechanism",
            lambda txt: txt.replace("fin_profit_dedt_ttm", "fin_net_profit_dedt_ttm", 1),
        ),
        (
            "trap_in_mechanism",
            lambda txt: txt.replace("id_ret_last30m", "id_down_vol_share", 1),
        ),
        (
            "oos_date_in_bash",
            lambda txt: txt.replace("--end-date 2024-12-31", "--end-date 2025-06-30", 1),
        ),
    ],
)
def test_ignition_doc_linter_catches_redline_violations(case_id: str, mutator: Any) -> None:
    bad_text = mutator(IGNITION_DOC.read_text(encoding="utf-8"))
    with pytest.raises(AssertionError):
        _lint_ignition_doc_text(bad_text)


@pytest.mark.parametrize("filename", sorted(EXPECTED_GP_SPECS))
def test_gp_templates_pass_legacy_enum_and_schema_linter(filename: str) -> None:
    path = GP_DIR / filename
    assert path.exists(), f"Missing GP template: {path}"
    payload = json.loads(path.read_text(encoding="utf-8"))
    _lint_gp_template(filename, payload)


def test_offline16_seed_refresh_and_preflight_checked() -> None:
    fund_cfg = json.loads((GP_DIR / "arena6_hybrid_gp_leg_fund_template.json").read_text(encoding="utf-8"))
    flow_cfg = json.loads(
        (GP_DIR / "arena6_hybrid_gp_leg_flow_event_template.json").read_text(encoding="utf-8")
    )
    assert {71838, 71495, 71180, 71034, 71526}.issubset(fund_cfg["seed"]["seed_factor_ids"])
    assert {71659, 71905, 71189}.issubset(flow_cfg["seed"]["seed_factor_ids"])

    doc_text = IGNITION_DOC.read_text(encoding="utf-8")
    for sid in (71465, 71672, 71514, 71767, 71033, 71191, 70888, 70909, 71942, 71536):
        assert str(sid) in doc_text, f"Missing refreshed seed F#{sid} in ignition doc"
    assert "2sTO >= 0.05" in doc_text
    assert "max_2sTO=0.10" in doc_text
    assert "- [x] **4." in doc_text
    for item_num in (1, 2, 3, 5, 6):
        assert f"- [ ] **{item_num}." in doc_text, f"Pre-flight item {item_num} must stay unchecked"


@pytest.mark.parametrize(
    ("case_id", "mutator"),
    [
        ("canonical_fundamental_enum", lambda d: d["space"]["field_groups"].append("fundamental")),
        ("canonical_cap_valuation_enum", lambda d: d["space"]["field_groups"].append("cap_valuation")),
        ("canonical_flow_margin_enum", lambda d: d["space"]["field_groups"].append("flow_margin")),
        ("banned_ownership_enum", lambda d: d["space"]["field_groups"].append("ownership")),
        ("banned_etf_enum", lambda d: d["space"]["field_groups"].append("etf")),
        ("auto_flip_sign_true", lambda d: d["quality_gate"].__setitem__("auto_flip_sign", True)),
        ("wrong_pop_size", lambda d: d["evolution"].__setitem__("population_size", 40)),
        ("wrong_generations", lambda d: d["evolution"].__setitem__("generations", 5)),
        ("nested_eval_key", lambda d: d["dedup_gate"].__setitem__("eval", {"ir": 1.0})),
        ("nested_evals_key", lambda d: d["quality_gate"].__setitem__("evals", [])),
        ("extra_top_level_key", lambda d: d.__setitem__("arena_id", 6)),
        ("oos_date_value", lambda d: d.__setitem__("name", "bad_2025-03-01")),
    ],
)
def test_gp_template_linter_catches_violations(case_id: str, mutator: Any) -> None:
    filename = "arena6_hybrid_gp_leg_fund_template.json"
    payload = json.loads((GP_DIR / filename).read_text(encoding="utf-8"))
    mutator(payload)
    with pytest.raises(AssertionError):
        _lint_gp_template(filename, payload)


# ---------------------------------------------------------------------------
# Part 2: Deterministic Offline Tests for `scripts/audit_csi800_arena6_wave2.py`
# ---------------------------------------------------------------------------


def _load_stage8_anchor() -> dict[str, Any]:
    return json.loads(STAGE8_ANCHOR_PATH.read_text(encoding="utf-8"))


def test_dry_run_fixture_cli_end_to_end_and_snapshot_write(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snap_path = tmp_path / "stage9_snap.json"
    out_path = tmp_path / "audit_out.json"
    rc = AUDIT.main(
        [
            "--dry-run-fixture",
            "--write-snapshot",
            str(snap_path),
            "--out",
            str(out_path),
        ]
    )
    assert rc == 0
    stdout_payload = json.loads(capsys.readouterr().out)
    assert stdout_payload["overall_status"] == "PASS"
    assert stdout_payload["pr275_attribution"]["status"] == "PASS"
    assert stdout_payload["pr275_attribution"]["spillover_count"] == 0
    assert stdout_payload["pr275_attribution"]["heuristic_fallback_used"] is False
    assert stdout_payload["engine_segregation"]["zero_cross_contamination"] is True
    assert stdout_payload["llm_wave2_table"]["totals"]["accepted_count"] == 40
    assert stdout_payload["gp_hybrid_table"]["totals"]["evaluated_count"] == 18
    assert stdout_payload["gp_hybrid_table"]["totals"]["accepted_count"] == 6
    assert stdout_payload["pr256_watermark"]["reconciliation"]["nine_stage_progression"][-1] == 26372
    assert stdout_payload["h_csi800_1"]["verdict"] == "PASS"
    assert AUDIT.find_forbidden_eval_keys_recursive(stdout_payload) == []

    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    assert AUDIT.find_forbidden_eval_keys_recursive(snap) == []
    assert snap["watermark_reconciliation"]["eight_stage_anchor_compliant_expr"] == 26234
    assert out_path.exists()


@pytest.mark.parametrize("tamper_mode", ["drop_proposal_id", "null_job_id", "mismatch_fk"])
def test_pr275_strict_mode_fails_on_missing_or_mismatched_fks(
    tmp_path: Path, tamper_mode: str
) -> None:
    anchor = _load_stage8_anchor()
    bundle = AUDIT.build_canonical_dry_run_fixture(anchor)
    target = next(r for r in bundle["arena6_factors"] if r["factor"]["source"] == "llm")
    offending_id = target["factor"]["id"]

    if tamper_mode == "drop_proposal_id":
        del target["proposal_id"]
    elif tamper_mode == "null_job_id":
        target["job_id"] = None
    else:
        target["job_id"] = 4102  # valid job_id belonging to proposal 102, mismatched with 101

    fixture_path = tmp_path / "bad_fk.json"
    fixture_path.write_text(json.dumps(bundle), encoding="utf-8")
    rc = AUDIT.main(["--dry-run-fixture", str(fixture_path)])
    assert rc == 1

    res = AUDIT.run_audit_from_bundle(bundle=bundle, stage8_anchor=anchor, strict_pr275=True)
    attr = res["pr275_attribution"]
    assert attr["status"] == "FAIL"
    assert attr["pass"] is False
    assert attr["heuristic_fallback_used"] is False
    if tamper_mode == "drop_proposal_id":
        assert offending_id in attr["missing_proposal_id_ids"]
        assert offending_id in attr["missing_fk_factor_ids"]
    elif tamper_mode == "null_job_id":
        assert offending_id in attr["missing_job_id_ids"]
        assert offending_id in attr["missing_fk_factor_ids"]
    else:
        assert offending_id in attr["mismatched_fk_ids"]


def test_llm_and_gp_strict_engine_segregation_zero_contamination() -> None:
    anchor = _load_stage8_anchor()
    base_bundle = AUDIT.build_canonical_dry_run_fixture(anchor)
    base_res = AUDIT.run_audit_from_bundle(bundle=base_bundle, stage8_anchor=anchor)

    expanded_bundle = copy.deepcopy(base_bundle)
    next_id = 79000
    for k in range(10):
        rec = {
            "factor": {
                "id": next_id + k,
                "name": f"extra_gp_{k}",
                "kind": "expr",
                "source": "gp",
                "status": "accepted" if k < 5 else "rejected",
                "status_note": "dup of #72066 (corr=0.90)" if k >= 5 else None,
                "discovery_end_date": "2024-12-31",
                "arena_ids": [6],
                "field_groups": ["intraday", "ohlcv"],
                "created_at": "2026-12-28T03:00:00Z",
                "updated_at": "2026-12-28T03:00:00Z",
            },
            "job_id": 4203,
            "gp_run_name": "arena6_hybrid_gp_leg_intraday_80x10",
            "arena_ids": [6],
            "metrics": {"ir": 1.2, "corr_vol": -0.45},
        }
        expanded_bundle["arena6_factors"].append(rec)
        expanded_bundle["new_expr_meta"].append(AUDIT._extract_meta_only(rec))
    for k in range(4):
        expanded_bundle["arena6_rejections"].append(
            {
                "candidate_id": 9900 + k,
                "origin": "gp",
                "reason": "too_correlated",
                "job_id": 4203,
                "gp_run_name": "arena6_hybrid_gp_leg_intraday_80x10",
            }
        )
    for key in expanded_bundle["watermark_counts"]:
        expanded_bundle["watermark_counts"][key] += 10

    exp_res = AUDIT.run_audit_from_bundle(bundle=expanded_bundle, stage8_anchor=anchor)
    assert exp_res["overall_status"] == "PASS"
    # LLM table & H-CSI800-1 verdict must be 100% invariant to GP additions
    assert exp_res["llm_wave2_table"] == base_res["llm_wave2_table"]
    assert exp_res["h_csi800_1"] == base_res["h_csi800_1"]
    # GP table must reflect exact +10 eval / +5 acc / +4 arena rejections
    assert exp_res["gp_hybrid_table"]["totals"]["evaluated_count"] == 28
    assert exp_res["gp_hybrid_table"]["totals"]["accepted_count"] == 11
    assert exp_res["gp_hybrid_table"]["totals"]["arena_rejection_count"] == 13
    assert exp_res["pr256_watermark"]["reconciliation"]["arena6_gp_new_expr"] == 28


@pytest.mark.parametrize(
    ("case_id", "mutator", "expected_failed_check"),
    [
        (
            "watermark_delta_mismatch",
            lambda b: b["watermark_counts"].__setitem__(
                "cn_a_le_2024_12_31_exclude_manual_expr", 99999
            ),
            "watermark_delta_9stage_closed",
        ),
        (
            "manual_drift",
            lambda b: b["watermark_counts"].__setitem__(
                "cn_a_all_sources_expr",
                b["watermark_counts"]["cn_a_all_sources_expr"] + 1,
            ),
            "manual_count_constant_116",
        ),
        (
            "sentinel_tampered",
            lambda b: b["sentinels_post"][0].__setitem__("intact", False),
            "sentinels_10_of_10_intact",
        ),
        (
            "arena4_drift",
            lambda b: next(a for a in b["arenas_live"] if a["arena"]["id"] == 4).__setitem__(
                "accepted_factor_count", 165
            ),
            "arenas_1_to_5_unchanged",
        ),
        (
            "historical_rehit_le_66236",
            lambda b: b["arena6_factors"][0]["factor"].__setitem__("id", 66000),
            "zero_rehit_historical_le_66236",
        ),
        (
            "oos_discovery_end_date",
            lambda b: b["arena6_factors"][0]["factor"].__setitem__(
                "discovery_end_date", "2025-03-31"
            ),
            "all_new_arena6_compliant_and_valid_source",
        ),
    ],
)
def test_pr256_9stage_watermark_catches_all_integrity_breaks(
    case_id: str, mutator: Any, expected_failed_check: str
) -> None:
    anchor = _load_stage8_anchor()
    bundle = AUDIT.build_canonical_dry_run_fixture(anchor)
    mutator(bundle)
    res = AUDIT.run_audit_from_bundle(bundle=bundle, stage8_anchor=anchor)
    assert res["pr256_watermark"]["status"] == "FAIL", f"{case_id} should have failed PR #256"
    assert res["pr256_watermark"]["checks"][expected_failed_check] is False
    assert res["overall_pass"] is False


@pytest.mark.parametrize(
    ("acc", "gen", "c802_cvol", "y22", "expected_verdict"),
    [
        (32, 1600, -0.15, 0.015, "PASS"),
        (36, 1600, -0.05, 0.04, "PASS"),
        (31, 1600, -0.05, 0.04, "FAIL"),
        (32, 1601, -0.05, 0.04, "FAIL"),  # yield 0.019988 < 0.02
        (35, 1600, -0.151, 0.04, "FAIL"),  # C8-02 corr_vol < -0.15
        (14, 1600, -0.05, 0.04, "FALSIFIED"),  # Acc < 15
        (15, 1600, -0.05, 0.04, "FAIL"),  # Acc == 15 is FAIL, not FALSIFIED
        (40, 1600, -0.05, 0.0149, "FALSIFIED"),  # y2022 < +1.5%
    ],
)
def test_h_csi800_1_verdict_boundaries(
    acc: int,
    gen: int,
    c802_cvol: float | None,
    y22: float | None,
    expected_verdict: str,
) -> None:
    out = AUDIT.evaluate_h_csi800_1_verdict(
        dedup_llm_accepted_count=acc,
        llm_generated_candidates=gen,
        c8_02_corr_vol_median=c802_cvol,
        accepted_y2022_median=y22,
    )
    assert out["verdict"] == expected_verdict
    assert out["pass"] is (expected_verdict == "PASS")


def test_recursive_zero_eval_and_evals_guard_blocks_nested_keys(tmp_path: Path) -> None:
    anchor = _load_stage8_anchor()
    assert AUDIT.find_forbidden_eval_keys_recursive(anchor) == []

    for bad_key in ("eval", "evals"):
        tampered = {"outer": [{"inner": {bad_key: {"ir": 1.1}}}]}
        with pytest.raises(RuntimeError, match="eval/evals"):
            AUDIT.assert_zero_eval_keys_recursive(tampered, context="unit")
        with pytest.raises(RuntimeError, match="eval/evals"):
            AUDIT.write_json_checked(tampered, tmp_path / f"bad_{bad_key}.json")
        assert not (tmp_path / f"bad_{bad_key}.json").exists()

    # Tampered Stage-8 anchor must fail closed before running audit
    bad_anchor = copy.deepcopy(anchor)
    bad_anchor["arena1_only_watermark_sentinels_postrun"][0]["evals"] = []
    bad_anchor_path = tmp_path / "bad_anchor.json"
    bad_anchor_path.write_text(json.dumps(bad_anchor), encoding="utf-8")
    with pytest.raises(RuntimeError, match="eval/evals"):
        AUDIT.main(["--dry-run-fixture", "--stage8-anchor", str(bad_anchor_path)])


def test_arena1_blind_guard_blocks_factor_show_before_invocation() -> None:
    called: list[list[str]] = []

    def fake_runner(cmd: list[str]) -> dict[str, Any]:
        called.append(cmd)
        return {
            "evals": [
                {
                    "universe": "000906.SH",
                    "start_date": "2018-01-02",
                    "end_date": "2024-12-31",
                    "detail": {
                        "yearly_breakdown": [
                            {"year": 2022, "ann_excess_return": 0.041, "ir": 1.5},
                            {"year": 2024, "ann_excess_return": 0.025, "max_drawdown": 0.03},
                        ]
                    },
                }
            ]
        }

    for bad_aids in ([1], [1, 6], [5], []):
        with pytest.raises(RuntimeError):
            AUDIT.fetch_arena6_yearly_breakdown(72066, bad_aids, cli_runner=fake_runner)
    assert called == [], "Arena 1 / non-[6] guard must fire BEFORE invoking factor show"

    ok = AUDIT.fetch_arena6_yearly_breakdown(72066, [6], cli_runner=fake_runner)
    assert len(called) == 1
    assert ok["y2022_excess"] == pytest.approx(0.041)
    assert ok["y2024_max_dd"] == pytest.approx(0.03)
    assert AUDIT.find_forbidden_eval_keys_recursive(ok) == []

    # Reject OOS end_date returned by factor show
    def oos_runner(_cmd: list[str]) -> dict[str, Any]:
        return {"evals": [{"universe": "000906.SH", "start_date": "2018-01-02", "end_date": "2025-06-30"}]}

    with pytest.raises(RuntimeError, match="Blind-state guard"):
        AUDIT.fetch_arena6_yearly_breakdown(72067, [6], cli_runner=oos_runner)


def test_offline15_deliverables_pass_self_hygiene_and_sanitization() -> None:
    strict_files = [
        SCRIPTS_DIR / "audit_csi800_arena6_wave2.py",
        REPO_ROOT / "tests" / "test_arena6_wave2_ignition_and_audit.py",
        GP_DIR / "arena6_hybrid_gp_leg_fund_template.json",
        GP_DIR / "arena6_hybrid_gp_leg_flow_event_template.json",
        GP_DIR / "arena6_hybrid_gp_leg_intraday_template.json",
    ]
    for path in strict_files:
        rel = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        san = HYGIENE.check_sanitization(rel, text, strict_personal_paths=True)
        assert san["status"] == "PASS", f"{rel} failed sanitization: {san}"
        if rel.startswith("scripts/"):
            oos = HYGIENE.check_oos_date_leakage(rel, text)
            assert oos["status"] == "PASS", f"{rel} failed OOS date check: {oos}"

    doc_rel = IGNITION_DOC.relative_to(REPO_ROOT).as_posix()
    doc_text = IGNITION_DOC.read_text(encoding="utf-8")
    assert HYGIENE.check_sanitization(doc_rel, doc_text, strict_personal_paths=False)["status"] == "PASS"
    assert HYGIENE.check_oos_date_leakage(doc_rel, doc_text)["status"] == "PASS"
