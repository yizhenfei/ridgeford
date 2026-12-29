"""Offline regression checks for P0 controls and paired attribution."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import gp_p0_backtest as p0


@pytest.mark.parametrize("arm", ["B", "C", "E"])
def test_command_preserves_execution_and_first_three_slots(arm: str) -> None:
    cmd = p0.build_command(arm, 81001, 81002)

    def args(key: str) -> list[str]:
        return [cmd[i + 1] for i, arg in enumerate(cmd) if arg == key]

    assert cmd[:3] == ["qsuite", "backtest", "run"]
    assert args("--name") == [f"gp_pool_p0_{arm.lower()}_h65"]
    assert args("--tag") == ["gp_pool_p0"]
    assert args("--build-id") == ["60"] and args("--study") == ["24"]
    assert args("--start") == ["2019-01-02"] and args("--end") == ["2024-12-31"]
    assert args("--factor") == [
        "alpha=72089", "alpha_b=72079", "alpha_c=72106", "alpha_d=81001", "alpha_e=81002",
    ]
    assert args("--subportfolio") == ["stock:85000000", "index_futures:15000000"]
    assert args("--slippage-bps") == ["15"] and args("--future-slippage-ticks") == ["1"]
    assert args("--risk-free-rate") == ["0.02"]
    assert {"--holdings-attribution", "--json", "--no-wait"} <= set(cmd)
    assert not {"--wait", "--wait-timeout-secs"} & set(cmd)
    assert {"hedge_ratio_pct=65", "quota_800_k=48", "quota_1000_k=20",
            "csi1000_slot_e_weight_pct=50"} <= set(args("--param"))


def test_baseline_or_bad_ids_disallowed() -> None:
    for args in [("D", 1, 2), ("B", 1, 1), ("E", 0, 1)]:
        with pytest.raises(ValueError):
            p0.build_command(*args)


def test_summary_rejects_changed_costs_params_or_bindings() -> None:
    slots = {"alpha": 72089, "alpha_b": 72079, "alpha_c": 72106, "alpha_d": 41, "alpha_e": 42}
    summary = {
        "id": 101, "name": "gp_pool_p0_b_h65", "study_id": 24, "segment_seq": 1,
        "strategy_id": 26, "strategy_build_id": 60, "params": {"hedge_ratio_pct": "65"},
        "start_date": "2019-01-02", "end_date": "2024-12-31", "plugin_sha256": "frozen",
        "config": {"slippage_bps": "15"}, "data_latest_date": "2024-12-31",
        "benchmark": "H00300.CSI", "initial_cash": "100000000",
        "factor_bindings": [
            {"slot": s, "factor_id": fid, "factor_kind": "lgbm" if s == "alpha_e" else "linear"}
            for s, fid in slots.items()
        ],
    }
    ids = (101, 41, 42)
    p0.validate_summary(summary, "B", ids, summary)
    for key, value in [("segment_seq", 2), ("params", {}), ("config", {}), ("factor_bindings", [])]:
        with pytest.raises(ValueError):
            p0.validate_summary({**summary, key: value}, "B", ids, summary)
    with pytest.raises(ValueError):
        p0.validate_summary(summary, "B", (101, 42, 41), summary)


def test_holdings_compare_stock_sets_and_weights_only() -> None:
    def weights(rows):
        return p0.stock_weights(pd.DataFrame(rows, columns=["trade_date", "security_id", "qty", "weight"]))

    d1, d2 = "2020-12-31", "2021-01-04"
    a = weights([(d1, "A", 1, 0.5), (d1, "B", 1, 0.4), (d2, "A", 1, 0.9), (d2, "IF.CCFX", -1, -0.6)])
    b = weights([(d1, "A", 1, 0.5), (d1, "C", 1, 0.4), (d2, "A", 1, 0.9), (d2, "B", 0, 0.0)])
    h = p0.holdings_diff(a, b)
    assert h["days"] == 2
    assert h["mean_jaccard"] == pytest.approx(2 / 3)
    assert h["yearly_mean_jaccard"] == {"2020": 0.333333, "2021": 1.0}
    assert h["mean_half_abs_weight_diff_pct"] == 20
    with pytest.raises(ValueError, match="invested dates"):
        p0.holdings_diff(a, weights([(d1, "A", 1, 0.5)]))


def test_net_contributions_use_start_of_year_equity() -> None:
    ledger = pd.DataFrame({
        "trade_date": ["2019-12-31", "2020-01-02", "2020-12-31"],
        "total_equity": [120000.0, 125000.0, 108000.0],
        "fut_pnl_total": [-10000.0, -1000.0, -2000.0],
    })
    yearly = p0.pnl_attribution(ledger, 100000)
    assert yearly["2019"]["stock_contribution_pct"] == 30
    assert yearly["2020"]["net_wan"] == -1.2
    assert yearly["2020"]["fut_contribution_pct"] == -2.5
    assert yearly["2020"]["stock_contribution_pct"] == -7.5


def test_interaction_and_gp_split() -> None:
    def metrics(x: float) -> dict:
        return {
            "cagr_pct": x, "total_return_pct": x, "mdd_pct": -x, "sharpe": x,
            "calmar": x, "stock_ann_to": x, "fut_ann_to": x, "stock_net_wan": x,
            "fut_net_wan": 0, "net_wan": x, "yearly_pct": dict.fromkeys(p0.YEARS, x),
            "yearly_pnl": {y: {"stock_contribution_pct": x} for y in p0.YEARS},
        }
    rows = {key: metrics(x) for key, x in zip("ABCDE", [12, 15, 14, 13, 16], strict=True)}
    db = p0.contrast(rows, "D", "B")
    assert db["cagr_pp"] == -2 and db["mdd_pp"] == 2
    assert p0.contrast(rows, "DA", "BC")["yearly_pp"]["2024"] == -4
    assert p0.contrast(rows, "D", "E")["cagr_pp"] + p0.contrast(rows, "E", "B")["cagr_pp"] == -2


def test_offline_requires_local_exports(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(p0, "_check_live_inputs", lambda _: pytest.fail("offline read contacted server"))
    with pytest.raises(FileNotFoundError):
        p0.analyze({}, tmp_path, offline=True)
