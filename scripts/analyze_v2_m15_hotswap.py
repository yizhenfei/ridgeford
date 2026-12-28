"""Read-only attribution, exact PnL identity, scale audit, and v2.2 gate checker for Study 24 v2-M1.5 hot-swap.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
        python scripts/analyze_v2_m15_hotswap.py --study 24
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# Allow importing sibling script directly when invoked as `python scripts/analyze_v2_m15_hotswap.py`
sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_stage1bc import (
    TRADING_DAYS_PER_YEAR,
    build_curve_df,
    extract_run_record,
    fetch_show,
)

# Default Study 24 run IDs covering v2-M1 baselines and v2-M1.5 hot-swap + scale audit
DEFAULT_RUN_IDS: list[int] = [
    # v2-M1 F#66249 baselines
    1967,  # F#66249 pure stock (vol0)
    1971,  # F#66249 pure stock (vol50)
    2000,  # F#66249 80/20 vol50 100M
    2014,  # F#66249 85/15 vol50 100M
    2020,  # F#66249 80/20 vol50 50M
    2019,  # F#66249 80/20 vol50 200M
    # v2-M1.5 F#66253 (FS#73 eqrank_5d)
    2026,  # F#66253 pure stock (vol50)
    2024,  # F#66253 80/20 vol50 100M
    2025,  # F#66253 85/15 vol50 100M
    2023,  # F#66253 80/20 vol0 100M
    2033,  # F#66253 80/20 vol50 50M
    2034,  # F#66253 80/20 vol50 200M
    # v2-M1.5 F#66256 (FS#73 icir_5d)
    2032,  # F#66256 pure stock (vol50)
    2029,  # F#66256 80/20 vol50 100M
    2030,  # F#66256 85/15 vol50 100M
    2027,  # F#66256 80/20 vol0 100M
    # v1 FS#67 parity anchor F#66254 (FS#71 icir_5d)
    2028,  # F#66254 pure stock (vol0)
    2031,  # F#66254 80/20 vol50 100M
]

# Pairing hedged runs with their matched pure-stock run ID for CAGR * w_stk decomposition
PURE_STOCK_PAIR: dict[int, int] = {
    2000: 1971,
    2014: 1971,
    2020: 1971,
    2019: 1971,
    2024: 2026,
    2025: 2026,
    2023: 2026,  # Note: pure-stock anchor is vol50 (BT#2026); telemetry stock_net_wan is exact
    2033: 2026,
    2034: 2026,
    2029: 2032,
    2030: 2032,
    2027: 2032,
    2031: 2028,  # Note: pure-stock anchor is vol0 (BT#2028); telemetry stock_net_wan is exact
}

V22_GATES: dict[str, float] = {
    "cagr_min": 0.15,
    "mdd_max": 0.12,
    "sharpe_min": 1.20,
    "calmar_min": 1.30,
    "pos_years_min": 6,
    "scale_spread_max": 0.0030,
    "capacity_wan_min": 25000.0,
    "peak_margin_pct_max": 60.0,
}


def compute_exact_pnl_identity(
    record: dict[str, Any],
    pure_stock_cagr: float | None,
    study: int,
) -> dict[str, Any]:
    """Compute exact 6-year Wan and annualized %/yr profit identity matching strategy.rs."""
    payload = fetch_show(record["id"], study)
    df = build_curve_df(payload)
    years = len(df) / TRADING_DAYS_PER_YEAR
    mean_eq_wan = float(df["equity"].mean()) / 1e4 if not df.empty else 0.0
    tot_pnl_wan = (record["final_equity"] - record["initial_cash"]) / 1e4

    subs = record.get("subportfolios") or []
    w_stk = float(subs[0]["initial_cash"]) / record["initial_cash"] if subs else 1.0
    t = record["telemetry"]

    stock_net_wan = t.get("stock_net_wan")
    fut_net_wan = t.get("fut_net_wan")
    spot_tot_wan = t.get("exact_spot_tot_wan")
    spot_if_wan = t.get("exact_spot_if_wan")
    spot_ic_wan = t.get("exact_spot_ic_wan")
    drag_wan = t.get("exact_basis_drag_wan")
    drag_ann_pct = t.get("ann_drag_on_eq_pct")

    # Infer exact strategy denominator (mean_eq_wan * years) from strategy telemetry when present
    if drag_wan is not None and drag_ann_pct is not None and abs(drag_ann_pct) > 1e-9:
        denom_wan_yr = drag_wan / (drag_ann_pct / 100.0)
    else:
        denom_wan_yr = mean_eq_wan * years

    def to_ann_pct(wan: float | None) -> float | None:
        if wan is None or denom_wan_yr <= 0:
            return None
        return float((wan / denom_wan_yr) * 100.0)

    stock_ann_on_eq_pct = to_ann_pct(stock_net_wan)
    spot_ann_on_eq_pct = to_ann_pct(spot_tot_wan)
    net_ann_on_eq_pct = to_ann_pct(tot_pnl_wan)

    pure_stk_contrib_pct = (
        float(pure_stock_cagr * w_stk * 100.0) if pure_stock_cagr is not None else None
    )

    identity_err_wan: float | None = None
    if stock_net_wan is not None and spot_tot_wan is not None and drag_wan is not None:
        identity_err_wan = (stock_net_wan + spot_tot_wan + drag_wan) - tot_pnl_wan

    # Compounding / rebalancing bridge: pure_stk_cagr * w_stk + spot_ann + drag_ann vs actual CAGR
    cagr_bridge_residual_pct: float | None = None
    if (
        pure_stk_contrib_pct is not None
        and spot_ann_on_eq_pct is not None
        and drag_ann_pct is not None
    ):
        cagr_bridge_residual_pct = (
            record["cagr"] * 100.0 - (pure_stk_contrib_pct + spot_ann_on_eq_pct + drag_ann_pct)
        )

    return {
        "w_stk": w_stk,
        "years": years,
        "mean_eq_wan": mean_eq_wan,
        "pure_stock_cagr_pct": pure_stock_cagr * 100.0 if pure_stock_cagr is not None else None,
        "pure_stk_contrib_pct": pure_stk_contrib_pct,
        "stock_net_wan": stock_net_wan,
        "stock_ann_on_eq_pct": stock_ann_on_eq_pct,
        "fut_net_wan": fut_net_wan,
        "exact_spot_if_wan": spot_if_wan,
        "exact_spot_ic_wan": spot_ic_wan,
        "exact_spot_tot_wan": spot_tot_wan,
        "exact_spot_ann_pct": spot_ann_on_eq_pct,
        "exact_basis_drag_wan": drag_wan,
        "exact_basis_drag_ann_pct": drag_ann_pct,
        "tot_pnl_wan": tot_pnl_wan,
        "net_ann_on_eq_pct": net_ann_on_eq_pct,
        "actual_cagr_pct": record["cagr"] * 100.0,
        "identity_err_wan": identity_err_wan,
        "cagr_bridge_residual_pct": cagr_bridge_residual_pct,
    }


def evaluate_v22_gates(
    record: dict[str, Any],
    scale_cagr_spread: float | None = None,
) -> dict[str, Any]:
    t = record["telemetry"]
    peak_mu = t.get("peak_mu_pct")
    return {
        "cagr_gap_pct": (record["cagr"] - V22_GATES["cagr_min"]) * 100.0,
        "mdd_margin_pct": (V22_GATES["mdd_max"] - record["max_dd"]) * 100.0,
        "sharpe_gap": record["sharpe"] - V22_GATES["sharpe_min"],
        "calmar_gap": record["calmar"] - V22_GATES["calmar_min"],
        "pos_years_ok": record["pos_years"] >= V22_GATES["pos_years_min"],
        "scale_spread_pct": scale_cagr_spread * 100.0 if scale_cagr_spread is not None else None,
        "scale_spread_ok": (
            scale_cagr_spread <= V22_GATES["scale_spread_max"]
            if scale_cagr_spread is not None
            else None
        ),
        "capacity_ok": record["capacity_wan"] >= V22_GATES["capacity_wan_min"],
        "peak_margin_ok": (
            peak_mu <= V22_GATES["peak_margin_pct_max"] if peak_mu is not None else None
        ),
        "zero_rej_liq": record["rejected"] == 0 and record["liquidations"] == 0,
    }


def print_summary(records: dict[int, dict[str, Any]]) -> None:
    print("=== CORE COMPARISON (100M) ===")
    for rid in [2028, 2031, 1971, 2000, 2014, 2026, 2024, 2025, 2023, 2032, 2029, 2030, 2027]:
        if rid not in records:
            continue
        r = records[rid]
        p = r["pnl_identity"]
        t = r["telemetry"]
        md = r["mdd_detail"]
        print(
            f"BT#{rid} {r['name']:32s} | CAGR={r['cagr']*100:5.2f}% "
            f"MDD={r['max_dd']*100:5.2f}% ({md['peak_date']}..{md['trough_date']}, {md['recovery_tdays']}td) "
            f"Vol={r['ann_vol']*100:5.2f}% Shp={r['sharpe']:.2f} Srt={r['sortino']:.2f} Cal={r['calmar']:.2f} "
            f"Pos={r['pos_years']}/{r['total_years']}"
        )
        if p["stock_net_wan"] is not None:
            print(
                f"   PNL: stk={p['stock_net_wan']:+.2f}w ({p['stock_ann_on_eq_pct']:+.2f}%/y; "
                f"pure*w={p['pure_stk_contrib_pct']:.2f}%) | "
                f"spot={p['exact_spot_tot_wan']:+.2f}w ({p['exact_spot_ann_pct']:+.2f}%/y; "
                f"IF={p['exact_spot_if_wan']:+.2f}w, IC={p['exact_spot_ic_wan']:+.2f}w) | "
                f"drag={p['exact_basis_drag_wan']:+.2f}w ({p['exact_basis_drag_ann_pct']:+.2f}%/y) | "
                f"net={p['tot_pnl_wan']:+.2f}w (err={p['identity_err_wan']:+.4f}w, "
                f"bridge_res={p['cagr_bridge_residual_pct']:+.2f}%/y)"
            )
            print(
                f"   EXEC: TO={t['stock_ann_to']:.2f}x/{t['fut_ann_to']:.2f}x Cap={r['capacity_wan']:.0f}w "
                f"PeakMU={t['peak_mu_pct']:.2f}% IFsh={t['if_share_of_short_pct']:.1f}% "
                f"IFdays={t['if_days_pct']:.1f}% flips={t['if_flips']} "
                f"CapW={[round(x*100, 1) for x in r['cap_weights']]} "
                f"Bkt=[{t['w_300_pct']:.1f},{t['w_500_pct']:.1f},{t['w_other_pct']:.1f}] "
                f"Rej={r['rejected']} Liq={r['liquidations']} Partial={r['partial_fills']}"
            )
        else:
            print(
                f"   PURE: net={p['tot_pnl_wan']:+.2f}w TO={r['turnover']:.2f}x "
                f"Cap={r['capacity_wan']:.0f}w "
                f"CapW={[round(x*100, 1) for x in r['cap_weights']]} "
                f"Bkt=[{t['w_300_pct']:.1f},{t['w_500_pct']:.1f},{t['w_other_pct']:.1f}]"
            )

    print("\n=== SCALE AUDIT (50M / 100M / 200M) ===")
    for label, trio in [("v2-M1.5 F#66253 80/20 vol50", [2033, 2024, 2034]), ("v2-M1 F#66249 80/20 vol50", [2020, 2000, 2019])]:
        if not all(x in records for x in trio):
            continue
        cagrs = [records[x]["cagr"] for x in trio]
        mdds = [records[x]["max_dd"] for x in trio]
        spread_cagr = (max(cagrs) - min(cagrs)) * 100.0
        spread_mdd = (max(mdds) - min(mdds)) * 100.0
        print(f"{label}: CAGR spread={spread_cagr:.2f}% | MDD spread={spread_mdd:.2f}%")
        for rid in trio:
            r = records[rid]
            t = r["telemetry"]
            print(
                f"   BT#{rid} {r['initial_cash']/1e6:3.0f}M: CAGR={r['cagr']*100:.2f}% MDD={r['max_dd']*100:.2f}% "
                f"Shp={r['sharpe']:.2f} Cal={r['calmar']:.2f} Pos={r['pos_years']}/{r['total_years']} "
                f"Drag={t['exact_basis_drag_wan']:+.1f}w({t['ann_drag_on_eq_pct']:+.2f}%/y) "
                f"Slip={r['total_slippage_cost']/1e4:.1f}w CostRatio={r['cost_ratio']*100:.2f}% "
                f"Cap={r['capacity_wan']:.0f}w IC_vs={t['ic_vol_share_pct']}% PeakMU={t['peak_mu_pct']}% "
                f"Partial={r['partial_fills']} Rej={r['rejected']} Liq={r['liquidations']}"
            )

    print("\n=== V2.2 GATE GAP (WINNER BT#2024 vs BT#2000 vs BT#2031) ===")
    if all(x in records for x in [2033, 2024, 2034]):
        cagrs_w = [records[x]["cagr"] for x in [2033, 2024, 2034]]
        spread_w = max(cagrs_w) - min(cagrs_w)
    else:
        spread_w = None
    if all(x in records for x in [2020, 2000, 2019]):
        cagrs_m1 = [records[x]["cagr"] for x in [2020, 2000, 2019]]
        spread_m1 = max(cagrs_m1) - min(cagrs_m1)
    else:
        spread_m1 = None

    for rid, sp in [(2024, spread_w), (2023, None), (2025, None), (2000, spread_m1), (2031, None)]:
        if rid not in records:
            continue
        g = evaluate_v22_gates(records[rid], sp)
        print(f"BT#{rid} ({records[rid]['name']}): {json.dumps(g)}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Analyze Study 24 v2-M1.5 hot-swap backtests.")
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--run-ids", type=int, nargs="+", default=DEFAULT_RUN_IDS)
    parser.add_argument("--out-json", type=Path, default=None)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    records: dict[int, dict[str, Any]] = {}
    for rid in args.run_ids:
        records[rid] = extract_run_record(rid, args.study)

    for rid, rec in records.items():
        pair_id = PURE_STOCK_PAIR.get(rid)
        pure_cagr = records[pair_id]["cagr"] if pair_id in records else None
        rec["pnl_identity"] = compute_exact_pnl_identity(rec, pure_cagr, args.study)

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(records, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    print_summary(records)


if __name__ == "__main__":
    main()
