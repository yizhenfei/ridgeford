"""Offline unit tests for Arena-1 blind safety in `scripts/audit_factor_set.py`."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "audit_factor_set.py"


def _load_audit_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("audit_factor_set", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_audit_factor_set_uses_factor_list_and_never_calls_factor_show(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = _load_audit_module()
    calls: list[list[str]] = []

    def fake_qsuite_json(args: list[str], retries: int = 3) -> dict[str, Any]:
        calls.append(list(args))
        if args[:2] == ["factor", "show"]:
            raise AssertionError(f"Blind-unsafe `factor show` invoked: {args}")
        if args[:3] == ["factor-set", "show", "999"]:
            return {
                "id": 999,
                "name": "mock_acc_set",
                "status": "ready",
                "study_id": 24,
                "spec": {
                    "max_factors": 2,
                    "accepted_only": True,
                    "round_trip_cost_bps": None,
                    "neutralize": None,
                },
                "items": [
                    {
                        "factor_id": 13856,
                        "corr_vol": -0.10,
                        "corr_size": 0.15,
                        "corr_liq": 0.05,
                        "rank_ic_5d": 0.03,
                        "top5_ir_5d": 0.90,
                        "coverage": 0.95,
                    },
                    {
                        "factor_id": 68801,
                        "corr_vol": -0.20,
                        "corr_size": 0.40,
                        "corr_liq": 0.10,
                        "rank_ic_5d": 0.04,
                        "top5_ir_5d": 0.70,
                        "coverage": 0.96,
                    },
                ],
                "slices": [
                    {
                        "slice_seq": 0,
                        "effective_date": "2018-01-02",
                        "window_start": "2015-12-31",
                        "window_end": "2017-12-22",
                        "factor_ids": [13856, 68801],
                        "replaced_count": 0,
                        "jaccard_prev": None,
                        "quota_shortfalls": [],
                        "field_group_counts": {"fundamental": 1, "event": 1},
                    }
                ],
            }
        if args[:4] == ["factor", "list", "--study", "24"]:
            assert "--limit" in args and args[args.index("--limit") + 1] == "200"
            return {
                "total": 2,
                "items": [
                    {
                        "arena_ids": [1, 2],
                        "curation": {"field_groups": "fundamental"},
                        "factor": {
                            "id": 13856,
                            "source": "llm",
                            "discovery_end_date": "2024-12-31",
                            "expr_toml": "output = 'cs_rank(fin_ocf_ttm)'",
                            "field_groups": ["fundamental"],
                        },
                    },
                    {
                        "arena_ids": [4],
                        "curation": {"field_groups": "event"},
                        "factor": {
                            "id": 68801,
                            "source": "llm",
                            "discovery_end_date": "2024-12-31",
                            "expr_toml": "output = 'cs_rank(evt_pledge_ratio)'",
                            "field_groups": ["event"],
                        },
                    },
                ],
            }
        raise AssertionError(f"Unexpected command: {args}")

    monkeypatch.setattr(mod, "qsuite_json", fake_qsuite_json)
    res = mod.audit_factor_set(999, study=24)

    assert res["accepted_only"] is True
    assert res["round_trip_cost_bps"] is None
    assert res["neutralize"] is None
    assert res["unique_factor_ids"] == [13856, 68801]
    assert res["manual_violations"] == []
    assert res["watermark_violations"] == []
    assert res["ownership_violations"] == []
    assert res["etf_violations"] == []
    assert res["causal_violations"] == []
    assert res["era1_recomputed_check"]["era1_all_6_fields_non_null"] == 1
    assert any(c[:4] == ["factor", "list", "--study", "24"] for c in calls)
    assert not any(c[:2] == ["factor", "show"] for c in calls)


def test_audit_factor_set_detects_causal_violation_and_refuses_missing_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = _load_audit_module()

    def fake_qsuite_json(args: list[str], retries: int = 3) -> dict[str, Any]:
        if args[:2] == ["factor", "show"]:
            raise AssertionError("Must not fall back to `factor show`")
        if args[:3] == ["factor-set", "show", "998"]:
            return {
                "id": 998,
                "name": "mock_missing",
                "status": "ready",
                "study_id": 24,
                "spec": {"max_factors": 1},
                "items": [{"factor_id": 13856}],
                "slices": [
                    {
                        "slice_seq": 0,
                        "effective_date": "2018-01-02",
                        "window_start": "2015-12-31",
                        "window_end": "2018-01-02",
                        "factor_ids": [13856],
                    }
                ],
            }
        if args[:4] == ["factor", "list", "--study", "24"]:
            return {"total": 0, "items": []}
        raise AssertionError(f"Unexpected command: {args}")

    monkeypatch.setattr(mod, "qsuite_json", fake_qsuite_json)
    with pytest.raises(RuntimeError, match="refusing blind-unsafe `factor show`"):
        mod.audit_factor_set(998, study=24)

    # Also verify causal_violations catches window_end >= effective_date when factor metadata exists
    cache = {
        13856: {
            "arena_ids": [1, 2],
            "curation": {},
            "factor": {
                "id": 13856,
                "source": "llm",
                "discovery_end_date": "2024-12-31",
                "expr_toml": "output = 'cs_rank(fin_ocf_ttm)'",
                "field_groups": ["fundamental"],
            },
        }
    }
    res = mod.audit_factor_set(998, study=24, factor_cache=cache)
    assert len(res["causal_violations"]) == 1
    assert res["causal_violations"][0]["window_end"] == "2018-01-02"
    assert res["causal_violations"][0]["effective_date"] == "2018-01-02"


def test_load_study_factors_paginates_at_200(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_audit_module()
    offsets_seen: list[str] = []

    def fake_qsuite_json(args: list[str], retries: int = 3) -> dict[str, Any]:
        assert "--limit" in args and args[args.index("--limit") + 1] == "200"
        off = int(args[args.index("--offset") + 1])
        offsets_seen.append(str(off))
        if off == 0:
            return {
                "total": 201,
                "items": [{"factor": {"id": i}, "arena_ids": [2]} for i in range(1, 201)],
            }
        return {
            "total": 201,
            "items": [{"factor": {"id": 201}, "arena_ids": [4]}],
        }

    monkeypatch.setattr(mod, "qsuite_json", fake_qsuite_json)
    loaded = mod.load_study_factors(24, kind="expr", page_size=200)
    assert offsets_seen == ["0", "200"]
    assert len(loaded) == 201
    assert 1 in loaded and 201 in loaded
