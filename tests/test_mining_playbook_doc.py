"""100% offline deterministic regression tests for Offline-10 formal playbook.

Verifies `docs/design/ridgeford-v2-llm-mining-playbook.md` satisfies all structural,
quantitative accuracy, cross-snapshot conservation, anti-Wave-6-CLI, blind-state
zero-OOS-leakage, and sanitization requirements.

ZERO `qworker` calls, ZERO `qsuite` invocations, ZERO network access.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK_PATH = REPO_ROOT / "docs" / "design" / "ridgeford-v2-llm-mining-playbook.md"
TEST_SELF_PATH = Path(__file__).resolve()
WAVE5R2_SNAPSHOT_PATH = (
    REPO_ROOT / "docs" / "experiments" / "data" / "v2_m2_wave5r2_pr256_audit_snapshot.json"
)
HYGIENE_SCRIPT_PATH = REPO_ROOT / "scripts" / "check_alpha_branch_hygiene.py"


def _load_hygiene_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_alpha_branch_hygiene_for_playbook", HYGIENE_SCRIPT_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_alpha_branch_hygiene_for_playbook"] = mod
    spec.loader.exec_module(mod)
    return mod


HYGIENE = _load_hygiene_module()


def _read_playbook() -> str:
    assert PLAYBOOK_PATH.exists(), f"Missing formal playbook: {PLAYBOOK_PATH}"
    return PLAYBOOK_PATH.read_text(encoding="utf-8")


def test_playbook_exists_and_has_seven_sections_and_mermaid() -> None:
    text = _read_playbook()
    assert len(text) > 10_000

    section_headers = [
        "## 1. ",
        "## 2. ",
        "## 3. ",
        "## 4. ",
        "## 5. ",
        "## 6. ",
        "## 7. ",
    ]
    positions: list[int] = []
    for header in section_headers:
        idx = text.find(header)
        assert idx != -1, f"Missing required section header {header!r}"
        positions.append(idx)
    assert positions == sorted(positions), "Top-level sections must appear in order 1..7"

    mermaid_blocks = re.findall(r"```mermaid\n(.*?)```", text, flags=re.DOTALL)
    assert mermaid_blocks, "Playbook must include a Mermaid flowchart LR diagram"
    diagram = mermaid_blocks[0]
    assert "flowchart LR" in diagram
    assert "<br" not in diagram.lower(), "Avoid HTML <br> tags in Mermaid labels"

    assert text.count("Design Rationale") >= 4


def test_playbook_contains_all_seven_tombstones_and_evidence() -> None:
    text = _read_playbook()

    positions: list[int] = []
    for i in range(1, 8):
        marker = f"### 墓碑 {i}："
        idx = text.find(marker)
        assert idx != -1, f"Missing tombstone heading {marker!r}"
        positions.append(idx)
    assert positions == sorted(positions), "Tombstones 1..7 must appear in order"

    for evidence in (
        "52/60",
        "86.7%",
        "130d",
        "0/152",
        "0/20",
        "-0.146",
        "-0.312",
        "-0.257",
        "68.2%",
        "72.3%",
        "44.4%",
        "000413.SZ",
        "0.85",
        "11×",
        "0/401",
        "F#67672",
        "6/6",
    ):
        assert evidence in text, f"Missing tombstone evidence token {evidence!r}"


def test_playbook_authoritative_numbers_and_cross_snapshot_consistency() -> None:
    text = _read_playbook()

    required_tokens = (
        # §1 & §2 five-wave ledger
        "7,351",
        "7,335",
        "4,452",
        "20,547",
        "24,999",
        "0/152",
        "856",
        "855",
        "2.58×",
        "104/150",
        "116",
        "v2-alpha-signal-registry.md",
        "v2.2.0-pre",
        # §4 winning templates
        "--model-id 20",
        "[0.035, 0.085]",
        "add(0.5, mul(0.5, sqrt(cs_rank(circ_cap))))",
        "sub(core, mul(0.45, mul(beta, vol)))",
        "F#63398",
        "cs_ind_neutralize_industry",
        # §5 Track A & F11 four hard lines
        "|corr_vol| <= 0.25",
        "corr_size >= +0.32",
        "to10_5d <= 0.18",
        "[+0.36, +0.43]",
        "<= 0.28",
        "Jaccard",
        "ec35cb2",
        "w_other",
        # §6 b9279fc five-dim package & Offline-9 F-8/F-9
        "0.009",
        "0.22",
        "15.0",
        "0.25",
        "0.80",
        "2,284",
        "88.89%",
        "779/779",
        "+14.95",
        "1,708/1,708",
        "+14.58",
        "ΔIR >= +0.15",
        "9/48",
        "+0.363",
        "+1.20%",
        "+5.51",
        "F#70427",
        "F#70572",
        "allow_replace",
        # §6.3 GP prerequisites & §7 ops
        "ExactDedup",
        "110d",
        "field_groups",
        "positive_only",
        "window_probe",
        "export-scores",
        "check_alpha_branch_hygiene.py",
    )
    for token in required_tokens:
        assert token in text, f"Missing authoritative token {token!r}"

    # Verify arithmetic conservation matches committed Wave 5r2 PR #256 snapshot
    snapshot = json.loads(WAVE5R2_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert HYGIENE.find_eval_keys_recursive(snapshot) == []
    recon = snapshot["watermark_reconciliation"]
    assert snapshot["watermark_counts"]["cn_a_le_2024_12_31_exclude_manual_expr"] == 24999
    assert recon["seven_stage_progression"] == [
        20547,
        20554,
        21117,
        21981,
        22715,
        23829,
        24999,
    ]
    assert 20547 + 4452 == 24999
    assert 16 + 7335 == 7351
    assert 7 + 563 + 864 + 734 + 1114 + 1170 == 4452
    assert recon["manual_expr_count"] == 116


def test_playbook_no_wave6_propose_cli() -> None:
    text = _read_playbook()
    forbidden_cmd = "llm-mine " + "propose"
    assert forbidden_cmd not in text, "Playbook must not draft Wave 6 propose CLI commands"


@pytest.mark.parametrize(
    ("file_path", "rel_name"),
    [
        (PLAYBOOK_PATH, "docs/design/ridgeford-v2-llm-mining-playbook.md"),
        (TEST_SELF_PATH, "tests/test_mining_playbook_doc.py"),
    ],
)
def test_playbook_and_test_pass_oos_and_sanitization_hygiene(
    file_path: Path, rel_name: str
) -> None:
    text = file_path.read_text(encoding="utf-8")
    oos = HYGIENE.check_oos_date_leakage(rel_name, text)
    assert oos["status"] == "PASS", f"OOS date leak(s) in {rel_name}: {oos['leaks']}"
    assert oos["leak_count"] == 0

    san = HYGIENE.check_sanitization(rel_name, text, strict_personal_paths=True)
    assert san["failures"] == [], f"Sanitization failures in {rel_name}: {san['failures']}"
    assert san["warnings"] == [], f"Unexpected sanitization warnings in {rel_name}: {san['warnings']}"
