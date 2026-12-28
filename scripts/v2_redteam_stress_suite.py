"""Standardized Red-Team Execution Friction, Capacity & Micro-Stress Suite for Ridgeford v2.

Features:
  1. Hard OOS Firewall Guard: asserts Study 24 Seg2 is LOCKED and `max(trade_date) < 2025-01-01`
     across equity curves, exported positions, trades, index bars, and optional stock liquidity CSVs.
  2. Built-in `--preset study24_backlog3` reproducing the full Backlog #3 dual-champion matrix
     (Champion A `BT#2024`/`BT#2042` vs Champion B `BT#2060`) across:
       - Axis 1: Stock slippage sensitivity (15 / 20 / 25 bps at 100M & 200M)
       - Axis 2: Futures slippage sensitivity (1 / 2 / 3 ticks at 100M)
       - Axis 3: Capacity decay (50M -> 100M -> 200M -> 300M -> 500M) & R1 D-5 -> R3a threshold
       - Axis 4: Combined worst-case (200M + 25bps + 3t + R3a) + 3 offline microscopic diagnostics:
           (a) Per-year exact unbiased basis/roll/friction drag (2019-2021 deep backwardation vs 2023)
           (b) 2023.11-2024.02 micro-cap liquidity crunch (P5/P10 turnover, vol ratio, 5d drop, recovery)
           (c) 2024.09.18-10.08 924 squeeze (bar-open vs EOD margin util, cash floor, xfers, safety margin)
  3. Ad-hoc `--run-ids <id1> <id2> ...` mode to audit any future v2-M2 candidate runs.
  4. `--submit-matrix` mode (dry-run by default; `--execute` to submit) to plug any future v2-M2
     champion directly into the standardized pre-freeze Red-Team Stress Suite.

Usage:
    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/v2_redteam_stress_suite.py --study 24 --preset study24_backlog3

    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/v2_redteam_stress_suite.py --study 24 --run-ids 2042 2060

    uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \\
        python scripts/v2_redteam_stress_suite.py --study 24 --submit-matrix \\
        --factor 66300 --stock-share 0.85 --top-k 120 --hold-buffer-k 350 --vol-ortho 0 \\
        --name-prefix v2m2_cand1
"""

from __future__ import annotations

import argparse
import contextlib
import io
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v2_pr250_e2e import check_study_guard
from analyze_v2_stage1bc import extract_run_record
from verify_wave1_pr254_pr242 import ensure_export

REPO_ROOT = Path(__file__).resolve().parent.parent
OOS_CUTOFF = "2025-01-01"
IN_SAMPLE_MAX_DATE = "2024-12-31"
CACHE_DIR_NAME = "ridgeford_v2_cache"
IDX_CACHE_FILENAME = "idx_300_500_2018_2024.csv"
LIQ_CACHE_FILENAME = "liq_202311_202402.csv"
MICROCAP_WINDOW_START = "2023-11-01"
MICROCAP_WINDOW_END = "2024-02-29"
TRADING_DAYS_PER_YEAR = 252.0
FUT_INIT_MARGIN_RATE = 0.12
FUT_MAINT_MARGIN_RATE = 0.08
FUT_OPEN_COMM_RATE = 0.000023
MIN_TRANSFER_YUAN = 500_000.0


# ---------------------------------------------------------------------------
# Out-of-Repo Shared Cache Resolution & Read-Only In-Sample Auto-Bootstrap
# ---------------------------------------------------------------------------
def default_cache_root() -> Path:
    """Return the shared out-of-repo cache directory under the OS temp dir."""
    return Path(tempfile.gettempdir()) / CACHE_DIR_NAME


def is_within_repo(path: Path, repo_root: Path | None = None) -> bool:
    """Return True if `path` resolves inside `repo_root` (defaults to REPO_ROOT)."""
    root = (repo_root or REPO_ROOT).resolve()
    try:
        return path.expanduser().resolve().is_relative_to(root)
    except (OSError, ValueError):
        return False


def resolve_export_base(
    cli_export_base: Path | str | None = None,
    *,
    env: Mapping[str, str] | None = None,
    cache_root: Path | None = None,
) -> Path:
    """Resolve writable export base: CLI > RIDGEFORD_EXPORT_BASE > temp cache."""
    if cli_export_base is not None and str(cli_export_base).strip():
        return Path(cli_export_base).expanduser()
    env_map = os.environ if env is None else env
    env_val = env_map.get("RIDGEFORD_EXPORT_BASE", "").strip()
    if env_val:
        return Path(env_val).expanduser()
    return (cache_root or default_cache_root()) / "exports"


def resolve_default_cache_file(
    env_var: str,
    filename: str,
    *,
    env: Mapping[str, str] | None = None,
    cache_root: Path | None = None,
) -> Path:
    """Return default out-of-repo cache file path honoring optional env override."""
    env_map = os.environ if env is None else env
    env_val = env_map.get(env_var, "").strip()
    if env_val:
        return Path(env_val).expanduser()
    return (cache_root or default_cache_root()) / filename


def resolve_cache_csv_path(
    filename: str,
    env_var: str,
    cli_path: Path | str | None = None,
    *,
    env: Mapping[str, str] | None = None,
    cache_root: Path | None = None,
    repo_root: Path | None = None,
) -> tuple[Path, str]:
    """4-tier read-only cache CSV resolution (never defaults to writing inside repo).

    Priority:
      (a) Explicit CLI argument (`cli_path`) -> source="cli"
      (a') Environment variable (`env_var`) -> source="env"
      (b) Existing out-of-repo cache `<cache_root>/<filename>` -> source="out_of_repo_cache"
      (c) Existing `<repo_root>/scratch/<filename>` (read-only) -> source="repo_scratch_readonly"
      (d) Out-of-repo bootstrap target `<cache_root>/<filename>` -> source="bootstrap"
    """
    if cli_path is not None and str(cli_path).strip():
        return Path(cli_path).expanduser(), "cli"
    env_map = os.environ if env is None else env
    env_val = env_map.get(env_var, "").strip()
    if env_val:
        return Path(env_val).expanduser(), "env"
    out_cache = (cache_root or default_cache_root()) / filename
    if out_cache.is_file():
        return out_cache, "out_of_repo_cache"
    repo_scratch = (repo_root or REPO_ROOT) / "scratch" / filename
    if repo_scratch.is_file():
        return repo_scratch, "repo_scratch_readonly"
    return out_cache, "bootstrap"


DEFAULT_EXPORT_BASE: Path = resolve_export_base()
DEFAULT_IDX_CSV: Path = resolve_default_cache_file("RIDGEFORD_IDX_CSV", IDX_CACHE_FILENAME)
DEFAULT_LIQ_CSV: Path = resolve_default_cache_file("RIDGEFORD_LIQ_CSV", LIQ_CACHE_FILENAME)

# Standardized Red-Team Gate Spec (Pre-Freeze v2)
REDTEAM_GATES: dict[str, Any] = {
    "rt_g1_zero_rejected": 0,
    "rt_g1_zero_liquidations": 0,
    "rt_g2_max_stock_slip_slope_per_5bps_pct": 0.40,
    "rt_g2_stress25_max_dd_pct": 12.0,
    "rt_g2_stress25_min_pos_years": 6,
    "rt_g3_max_fut_drag_slope_per_tick_pct": 0.06,
    "rt_g4_scale_50_200_max_cagr_spread_pct": 0.30,
    "rt_g4_scale_100_300_r3a_max_cagr_drop_pct": 0.40,
    "rt_g5_max_ic_roll_vol_share_pct": 1.00,
    "rt_g5_warn_ic_roll_vol_share_pct": 0.50,
    "rt_g5_max_d0_roll_share_pct": 2.0,
    "rt_g6_worst_case_max_dd_pct": 12.0,
    "rt_g6_worst_case_min_pos_years": 6,
    "rt_g6_worst_case_max_cagr_loss_vs_base_pct": 1.00,
    "rt_g7_microcap_min_p10_amt_wan": 2500.0,
    "rt_g7_microcap_min_p5_amt_wan": 1800.0,
    "rt_g7_microcap_200m_max_p95_vol_ratio_pct": 3.0,
    "rt_g7_microcap_max_recovery_tdays": 45,
    "rt_g8_max_bar_open_peak_mu_pct": 60.0,
    "rt_g8_max_eod_peak_mu_pct": 75.0,
    "rt_g8_min_maint_coverage_ratio": 2.00,
}

# Backlog #3 canonical run registry (populated with Study 24 run IDs)
# Keys: (champ, cap_m, slip_bps, fut_ticks, roll)
STUDY24_BACKLOG3_GRID: dict[tuple[str, int, int, int, str], int] = {
    # Anchors (reused from v2-M1.5 & Backlog #1)
    ("champA", 50, 15, 1, "r1"): 2033,
    ("champA", 100, 15, 1, "r1"): 2042,  # build_id=57 exact twin of BT#2024
    ("champA", 200, 15, 1, "r1"): 2034,
    ("champB", 50, 15, 1, "r1"): 2067,
    ("champB", 100, 15, 1, "r1"): 2060,
    ("champB", 200, 15, 1, "r1"): 2066,
    # Axis 1: Stock slippage
    ("champA", 100, 20, 1, "r1"): 2068,
    ("champA", 100, 25, 1, "r1"): 2072,
    ("champB", 100, 20, 1, "r1"): 2070,
    ("champB", 100, 25, 1, "r1"): 2069,
    ("champA", 200, 25, 1, "r1"): 2071,
    ("champB", 200, 25, 1, "r1"): 2073,
    # Axis 2: Futures slippage
    ("champA", 100, 15, 2, "r1"): 2077,
    ("champA", 100, 15, 3, "r1"): 2076,
    ("champB", 100, 15, 2, "r1"): 2074,
    ("champB", 100, 15, 3, "r1"): 2075,
    # Axis 3: 200M R3a & 300M R1/R3a x 1t/3t
    ("champA", 200, 15, 1, "r3a"): 2078,
    ("champB", 200, 15, 1, "r3a"): 2079,
    ("champA", 300, 15, 1, "r1"): 2082,
    ("champA", 300, 15, 1, "r3a"): 2080,
    ("champA", 300, 15, 3, "r1"): 2081,
    ("champA", 300, 15, 3, "r3a"): 2083,
    ("champB", 300, 15, 1, "r1"): 2085,
    ("champB", 300, 15, 1, "r3a"): 2086,
    ("champB", 300, 15, 3, "r1"): 2084,
    ("champB", 300, 15, 3, "r3a"): 2087,
    # Axis 3: 500M R1/R3a x 1t & Axis 4: Combined worst-case
    ("champA", 500, 15, 1, "r1"): 2088,
    ("champA", 500, 15, 1, "r3a"): 2092,
    ("champB", 500, 15, 1, "r1"): 2090,
    ("champB", 500, 15, 1, "r3a"): 2091,
    ("champA", 200, 25, 3, "r3a"): 2093,
    ("champB", 200, 25, 3, "r3a"): 2089,
}


def assert_oos_clean(dates: Any, label: str) -> None:
    """Hard OOS firewall assertion: require max(trade_date) <= 2024-12-31 (< 2025-01-01)."""
    ser = pd.Series(dates).dropna().astype(str).str.strip()
    ser = ser[ser != ""]
    if ser.empty:
        return
    max_dt = str(ser.max())[:10]
    if max_dt > IN_SAMPLE_MAX_DATE or max_dt >= OOS_CUTOFF:
        raise AssertionError(
            f"OOS FIREWALL VIOLATION in {label}: max(trade_date)={max_dt} > {IN_SAMPLE_MAX_DATE} (>= {OOS_CUTOFF})"
        )


def _fetch_index_bars_qsuite(study: int, out_tmp: Path) -> None:
    """Read-only `qsuite data index` export bounded strictly to <= 2024-12-31."""
    subprocess.run(
        [
            "qsuite",
            "data",
            "index",
            "--study",
            str(study),
            "--symbols",
            "000300.SH,000905.SH",
            "--start",
            "2018-12-25",
            "--end",
            IN_SAMPLE_MAX_DATE,
            "--format",
            "csv",
            "--out",
            str(out_tmp),
            "--force",
            "--json",
        ],
        check=True,
        capture_output=True,
        text=True,
    )


def ensure_index_bars_csv(
    study: int,
    out_csv: Path | str | None = None,
    *,
    env: Mapping[str, str] | None = None,
    cache_root: Path | None = None,
    repo_root: Path | None = None,
    fetch_fn: Callable[[int, Path], None] | None = None,
) -> pd.DataFrame:
    """Resolve or read-only auto-bootstrap 000300.SH & 000905.SH bars (<= 2024-12-31).

    Never writes inside `repo_root`; enforces OOS date firewall BEFORE persisting.
    """
    resolved_path, source = resolve_cache_csv_path(
        IDX_CACHE_FILENAME,
        "RIDGEFORD_IDX_CSV",
        out_csv,
        env=env,
        cache_root=cache_root,
        repo_root=repo_root,
    )
    if resolved_path.is_file():
        df = pd.read_csv(resolved_path)
        if df.empty or "trade_date" not in df.columns:
            raise RuntimeError(
                f"Invalid index bars CSV at {resolved_path} (source={source}): missing rows or trade_date"
            )
        assert_oos_clean(df["trade_date"], f"index_bars:{resolved_path.name}")
        return df

    if is_within_repo(resolved_path, repo_root=repo_root):
        raise FileNotFoundError(
            f"Index bars CSV not found at in-repo path {resolved_path} (source={source}); "
            "refusing to create cache files inside the repository. "
            "Unset RIDGEFORD_IDX_CSV or point --idx-csv outside the repository."
        )

    resolved_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = resolved_path.with_name(
        f".{resolved_path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    )
    fetcher = fetch_fn or _fetch_index_bars_qsuite
    try:
        fetcher(study, tmp_path)
        if not tmp_path.is_file():
            raise RuntimeError(f"Index bars bootstrap did not produce file: {tmp_path}")
        df = pd.read_csv(tmp_path)
        if df.empty or "trade_date" not in df.columns:
            raise RuntimeError("Index bars bootstrap returned empty CSV or missing trade_date column")
        assert_oos_clean(df["trade_date"], f"index_bars_bootstrap:{resolved_path.name}")
        os.replace(tmp_path, resolved_path)
        return df
    except AssertionError:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise RuntimeError(
            f"Unable to locate or auto-bootstrap {IDX_CACHE_FILENAME} at {resolved_path} "
            f"(source={source}): {exc}. Provide an existing <= {IN_SAMPLE_MAX_DATE} CSV via "
            "--idx-csv or RIDGEFORD_IDX_CSV."
        ) from exc


def _to_baostock_code(security_id: str) -> str | None:
    """Convert `600519.SH` / `000001.SZ` into BaoStock `sh.600519` / `sz.000001`."""
    parts = str(security_id).strip().split(".")
    if len(parts) != 2:
        return None
    code, exch = parts[0], parts[1].upper()
    if exch == "SH":
        return f"sh.{code}"
    if exch == "SZ":
        return f"sz.{code}"
    return None


def collect_window_stock_symbols_from_exports(
    bt_ids: Sequence[int],
    study: int,
    export_base: Path,
    *,
    start_date: str = MICROCAP_WINDOW_START,
    end_date: str = MICROCAP_WINDOW_END,
) -> list[str]:
    """Collect unique held stock symbols in [start_date, end_date] from exported positions."""
    if start_date > IN_SAMPLE_MAX_DATE or end_date > IN_SAMPLE_MAX_DATE:
        raise AssertionError(
            f"OOS FIREWALL VIOLATION: microcap window {start_date}..{end_date} exceeds {IN_SAMPLE_MAX_DATE}"
        )
    syms: set[str] = set()
    for rid in sorted({int(x) for x in bt_ids}):
        _, pos = load_export_bundle(rid, study, export_base)
        if pos.empty:
            continue
        w_pos = pos[
            (pos["trade_date"].astype(str) >= start_date)
            & (pos["trade_date"].astype(str) <= end_date)
            & (~pos["security_id"].astype(str).str.endswith(".CCFX"))
        ]
        syms.update(w_pos["security_id"].astype(str).unique().tolist())
    return sorted(syms)


_QSUITE_DATA_DAILY_PROBE_CACHE: dict[str, bool] = {}
_DAILY_SUBCOMMAND_LINE_RE = re.compile(r"^\s{2,}daily(?:\s|$)")
LIQ_CANONICAL_COLUMNS: tuple[str, ...] = (
    "trade_date",
    "security_id",
    "volume",
    "amount",
    "turn",
)


class _QsuiteDailyUnsupportedError(RuntimeError):
    """Raised when `qsuite data daily` explicitly reports an unsupported subcommand."""


def _help_text_lists_daily_subcommand(help_text: str) -> bool:
    """Return True iff `qsuite data --help` lists `daily` under its `Commands:` section."""
    in_commands = False
    for line in help_text.splitlines():
        stripped = line.strip()
        if not in_commands:
            if stripped.lower() == "commands:":
                in_commands = True
            continue
        if not stripped:
            in_commands = False
            continue
        if not line[0].isspace() and stripped.endswith(":"):
            in_commands = False
            continue
        if _DAILY_SUBCOMMAND_LINE_RE.match(line):
            return True
    return False


def clear_qsuite_data_daily_probe_cache() -> None:
    """Clear the process-local cache for `probe_qsuite_data_daily_supported()`."""
    _QSUITE_DATA_DAILY_PROBE_CACHE.clear()


def probe_qsuite_data_daily_supported(
    *,
    qsuite_bin: str = "qsuite",
    force_refresh: bool = False,
    timeout_secs: float = 3.0,
) -> bool:
    """Fast, process-cached local CLI capability probe for `qsuite data daily`.

    Executes local `qsuite data --help` (millisecond-level, zero network I/O) and checks
    whether `daily` appears as a subcommand under `Commands:`. Returns False safely on
    missing binary, timeout, or non-zero exit.
    """
    cache_key = str(qsuite_bin)
    if not force_refresh and cache_key in _QSUITE_DATA_DAILY_PROBE_CACHE:
        return _QSUITE_DATA_DAILY_PROBE_CACHE[cache_key]

    supported = False
    try:
        proc = subprocess.run(
            [qsuite_bin, "data", "--help"],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_secs,
        )
        if proc.returncode == 0:
            supported = _help_text_lists_daily_subcommand(proc.stdout)
    except (OSError, subprocess.SubprocessError):
        supported = False

    _QSUITE_DATA_DAILY_PROBE_CACHE[cache_key] = supported
    return supported


def normalize_qsuite_daily_to_liq_df(
    raw_df: pd.DataFrame,
    *,
    label: str = "microcap_liq_qsuite_daily",
) -> pd.DataFrame:
    """Normalize `qsuite data daily` CSV schema into `liq_202311_202402.csv` 5-column schema.

    Maps `symbol -> security_id`, `turnover_rate -> turn` and enforces `assert_oos_clean`
    (`max(trade_date) <= 2024-12-31`) prior to numeric filtering or disk persistence.
    """
    if not isinstance(raw_df, pd.DataFrame) or raw_df.empty:
        raise RuntimeError(f"{label}: qsuite data daily returned empty DataFrame")

    df = raw_df.copy()
    rename_map: dict[str, str] = {}
    if "symbol" in df.columns and "security_id" not in df.columns:
        rename_map["symbol"] = "security_id"
    if "turnover_rate" in df.columns and "turn" not in df.columns:
        rename_map["turnover_rate"] = "turn"
    if rename_map:
        df = df.rename(columns=rename_map)

    required = {"trade_date", "security_id", "volume", "amount"}
    missing = sorted(required - set(df.columns))
    if missing:
        raise RuntimeError(
            f"{label}: qsuite data daily output missing required columns {missing}"
        )

    df["trade_date"] = df["trade_date"].astype(str).str.strip()
    df["security_id"] = df["security_id"].astype(str).str.strip()
    # Hard OOS firewall BEFORE any numeric filtering or disk write
    assert_oos_clean(df["trade_date"], label)

    if "turn" not in df.columns:
        df["turn"] = np.nan
    for col in ("volume", "amount", "turn"):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    out = (
        df[list(LIQ_CANONICAL_COLUMNS)]
        .dropna(subset=["trade_date", "security_id", "volume", "amount"], how="any")
        .reset_index(drop=True)
    )
    if out.empty:
        raise RuntimeError(f"{label}: no valid numeric volume/amount rows after normalization")
    return out


def _is_unsupported_subcommand_error(stderr: str, stdout: str) -> bool:
    combined = f"{stderr}\n{stdout}".lower()
    return any(
        marker in combined
        for marker in (
            "unrecognized subcommand 'daily'",
            'unrecognized subcommand "daily"',
            "unknown subcommand 'daily'",
            'unknown subcommand "daily"',
            "invalid subcommand 'daily'",
            "no such command 'daily'",
        )
    )


def _fetch_microcap_liq_qsuite_daily(
    study: int,
    symbols: Sequence[str],
    start_date: str = MICROCAP_WINDOW_START,
    end_date: str = MICROCAP_WINDOW_END,
    *,
    qsuite_bin: str = "qsuite",
) -> pd.DataFrame:
    """Read-only `qsuite data daily` liquidity fetcher strictly bounded to <= 2024-12-31."""
    if start_date > IN_SAMPLE_MAX_DATE or end_date > IN_SAMPLE_MAX_DATE:
        raise AssertionError(
            f"OOS FIREWALL VIOLATION: qsuite data daily query {start_date}..{end_date} "
            f"exceeds {IN_SAMPLE_MAX_DATE}"
        )
    unique_syms = sorted({str(s).strip() for s in symbols if str(s).strip()})
    if not unique_syms:
        raise RuntimeError(
            "No held stock symbols available to auto-bootstrap micro-cap liquidity CSV."
        )

    with tempfile.TemporaryDirectory(prefix="ridgeford_qsuite_daily_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        tmp_syms = tmp_root / "symbols.txt"
        tmp_csv = tmp_root / "daily.csv"
        tmp_syms.write_text("\n".join(unique_syms) + "\n", encoding="utf-8")

        cmd = [
            qsuite_bin,
            "data",
            "daily",
            "--study",
            str(study),
            "--symbols-file",
            str(tmp_syms),
            "--start",
            start_date,
            "--end",
            end_date,
            "--fields",
            "trade_date,symbol,volume,amount,turnover_rate",
            "--format",
            "csv",
            "--out",
            str(tmp_csv),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            if _is_unsupported_subcommand_error(proc.stderr, proc.stdout):
                raise _QsuiteDailyUnsupportedError(
                    proc.stderr.strip() or proc.stdout.strip() or "qsuite data daily unsupported"
                )
            raise RuntimeError(
                f"qsuite data daily failed (rc={proc.returncode}): "
                f"{proc.stderr.strip() or proc.stdout.strip()}"
            )
        if not tmp_csv.is_file():
            raise RuntimeError(f"qsuite data daily succeeded but did not produce {tmp_csv}")
        raw_df = pd.read_csv(tmp_csv)
        return normalize_qsuite_daily_to_liq_df(
            raw_df, label=f"qsuite_data_daily:study{study}"
        )


def _fetch_microcap_liq_baostock(
    symbols: Sequence[str],
    start_date: str = MICROCAP_WINDOW_START,
    end_date: str = MICROCAP_WINDOW_END,
) -> pd.DataFrame:
    """Read-only historical stock daily liquidity fetcher strictly bounded to <= 2024-12-31.

    Matches the Backlog #3 `liq_202311_202402.csv` schema (`trade_date,security_id,volume,amount,turn`).
    `qsuite data` currently exposes `index` and `market-stats` without per-stock daily bars,
    so stock-level liquidity uses read-only BaoStock queries on held symbols from `qsuite backtest export`.
    """
    if start_date > IN_SAMPLE_MAX_DATE or end_date > IN_SAMPLE_MAX_DATE:
        raise AssertionError(
            f"OOS FIREWALL VIOLATION: liquidity query {start_date}..{end_date} exceeds {IN_SAMPLE_MAX_DATE}"
        )
    unique_syms = sorted({str(s).strip() for s in symbols if str(s).strip()})
    if not unique_syms:
        raise RuntimeError(
            "No held stock symbols available to auto-bootstrap micro-cap liquidity CSV."
        )
    try:
        import baostock as bs
    except ImportError as exc:
        raise RuntimeError(
            "baostock is not available in the current Python environment for auto-bootstrapping "
            f"{LIQ_CACHE_FILENAME}"
        ) from exc

    rows: list[tuple[str, str, str, str, str]] = []
    with contextlib.redirect_stdout(io.StringIO()):
        lg = bs.login()
    if str(getattr(lg, "error_code", "")) != "0":
        raise RuntimeError(
            f"baostock login failed ({getattr(lg, 'error_code', '?')}): {getattr(lg, 'error_msg', '')}"
        )
    try:
        for sec in unique_syms:
            bsc = _to_baostock_code(sec)
            if bsc is None:
                continue
            rs = bs.query_history_k_data_plus(
                bsc,
                "date,volume,amount,turn",
                start_date=start_date,
                end_date=end_date,
                frequency="d",
                adjustflag="3",
            )
            while str(rs.error_code) == "0" and rs.next():
                r = rs.get_row_data()
                if not r or not str(r[0]).strip():
                    continue
                rows.append((str(r[0]).strip(), sec, r[1], r[2], r[3]))
    finally:
        with contextlib.redirect_stdout(io.StringIO()):
            bs.logout()

    df = pd.DataFrame(rows, columns=["trade_date", "security_id", "volume", "amount", "turn"])
    if df.empty:
        raise RuntimeError(
            f"baostock returned 0 liquidity rows for {len(unique_syms)} symbols ({start_date}..{end_date})"
        )
    assert_oos_clean(df["trade_date"], "microcap_liq_bootstrap_raw")
    for col in ("volume", "amount", "turn"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["trade_date", "volume", "amount"], how="any").reset_index(drop=True)
    if df.empty:
        raise RuntimeError("baostock liquidity bootstrap produced no valid numeric volume/amount rows")
    return df


def ensure_microcap_liq_csv(
    liq_csv: Path | str | None = None,
    *,
    study: int = 24,
    export_base: Path | None = None,
    bt_ids: Sequence[int] | None = None,
    symbols: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    cache_root: Path | None = None,
    repo_root: Path | None = None,
    fetch_fn: Callable[[Sequence[str], str, str], pd.DataFrame] | None = None,
    probe_daily_fn: Callable[[], bool] | None = None,
    daily_fetch_fn: Callable[[int, Sequence[str], str, str], pd.DataFrame] | None = None,
    baostock_fetch_fn: Callable[[Sequence[str], str, str], pd.DataFrame] | None = None,
) -> pd.DataFrame:
    """Resolve or read-only auto-bootstrap `liq_202311_202402.csv` (<= 2024-12-31).

    Priority:
      (a) CLI `--liq-csv` or `RIDGEFORD_LIQ_CSV` env var
      (b) Out-of-repo cache `<tempdir>/ridgeford_v2_cache/liq_202311_202402.csv`
      (c) Existing `<REPO_ROOT>/scratch/liq_202311_202402.csv` (strictly read-only)
      (d) Read-only in-sample auto-bootstrap into out-of-repo cache with hard OOS firewall:
          prefers `qsuite data daily` when local CLI capability probe succeeds, falling
          back to read-only BaoStock only when `daily` is unsupported. OOS violations
          (`AssertionError`) are NEVER swallowed or fallen back.

    Raises an actionable error instead of silently returning None when missing & unbootstrappable.
    """
    resolved_path, source = resolve_cache_csv_path(
        LIQ_CACHE_FILENAME,
        "RIDGEFORD_LIQ_CSV",
        liq_csv,
        env=env,
        cache_root=cache_root,
        repo_root=repo_root,
    )
    required_cols = {"trade_date", "security_id", "volume", "amount"}
    if resolved_path.is_file():
        df = pd.read_csv(resolved_path)
        if df.empty or not required_cols.issubset(df.columns):
            raise RuntimeError(
                f"Invalid micro-cap liquidity CSV at {resolved_path} (source={source}): "
                f"expected columns {sorted(required_cols)}"
            )
        assert_oos_clean(df["trade_date"], f"liq_csv:{resolved_path.name}")
        return df

    if is_within_repo(resolved_path, repo_root=repo_root):
        raise FileNotFoundError(
            f"Micro-cap liquidity CSV not found at in-repo path {resolved_path} (source={source}); "
            "refusing to create cache files inside the repository. "
            "Unset RIDGEFORD_LIQ_CSV or point --liq-csv outside the repository."
        )

    if source in ("cli", "env"):
        raise FileNotFoundError(
            f"Explicit micro-cap liquidity CSV ({source}) does not exist: {resolved_path}. "
            f"Provide an existing <= {IN_SAMPLE_MAX_DATE} CSV or unset RIDGEFORD_LIQ_CSV / --liq-csv "
            "to use the out-of-repo cache and read-only auto-bootstrap."
        )

    target_symbols: list[str]
    if symbols is not None:
        target_symbols = sorted({str(s).strip() for s in symbols if str(s).strip()})
    elif bt_ids:
        eff_export_base = resolve_export_base(export_base, env=env, cache_root=cache_root)
        target_symbols = collect_window_stock_symbols_from_exports(
            bt_ids, study, eff_export_base
        )
    else:
        raise RuntimeError(
            f"Micro-cap liquidity CSV not found at {resolved_path} and no target backtests or "
            "symbols were supplied for auto-bootstrap. Provide --liq-csv or RIDGEFORD_LIQ_CSV "
            f"(strictly <= {IN_SAMPLE_MAX_DATE})."
        )

    resolved_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = resolved_path.with_name(
        f".{resolved_path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    )
    try:
        if fetch_fn is not None:
            df = fetch_fn(target_symbols, MICROCAP_WINDOW_START, MICROCAP_WINDOW_END)
        else:
            probe_fn = probe_daily_fn or probe_qsuite_data_daily_supported
            if probe_fn():
                d_fetcher = daily_fetch_fn or _fetch_microcap_liq_qsuite_daily
                try:
                    df = d_fetcher(
                        study, target_symbols, MICROCAP_WINDOW_START, MICROCAP_WINDOW_END
                    )
                except _QsuiteDailyUnsupportedError:
                    b_fetcher = baostock_fetch_fn or _fetch_microcap_liq_baostock
                    df = b_fetcher(target_symbols, MICROCAP_WINDOW_START, MICROCAP_WINDOW_END)
            else:
                b_fetcher = baostock_fetch_fn or _fetch_microcap_liq_baostock
                df = b_fetcher(target_symbols, MICROCAP_WINDOW_START, MICROCAP_WINDOW_END)

        if not isinstance(df, pd.DataFrame) or df.empty or not required_cols.issubset(df.columns):
            raise RuntimeError(
                f"Liquidity bootstrap returned invalid DataFrame; expected columns {sorted(required_cols)}"
            )
        assert_oos_clean(df["trade_date"], f"liq_csv_bootstrap:{resolved_path.name}")
        df.to_csv(tmp_path, index=False)
        os.replace(tmp_path, resolved_path)
        return df
    except AssertionError:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise RuntimeError(
            f"Unable to locate or auto-bootstrap {LIQ_CACHE_FILENAME} at {resolved_path} "
            f"(source={source}): {exc}. Provide an existing <= {IN_SAMPLE_MAX_DATE} CSV via "
            "--liq-csv or RIDGEFORD_LIQ_CSV."
        ) from exc


def load_export_bundle(run_id: int, study: int, export_base: Path) -> tuple[dict[str, Any], pd.DataFrame]:
    """Load export.json + positions.csv with hard OOS firewall checks."""
    out_dir = ensure_export(run_id, study, export_base / f"bt_{run_id}")
    exp = json.loads((out_dir / "export.json").read_text(encoding="utf-8"))
    pos = pd.read_csv(out_dir / "positions.csv")
    assert_oos_clean([r["trade_date"] for r in exp["equity_curve"]], f"BT#{run_id}:equity_curve")
    assert_oos_clean(pos["trade_date"], f"BT#{run_id}:positions")
    if exp.get("trades"):
        assert_oos_clean([t["trade_date"] for t in exp["trades"]], f"BT#{run_id}:trades")
    return exp, pos


def reconstruct_daily_futures_pnl(
    exp: dict[str, Any],
    pos: pd.DataFrame,
    dates: list[str],
) -> tuple[pd.Series, pd.DataFrame]:
    """Reconstruct exact daily cumulative futures PnL and daily IF/IC short lots.

    Supports both post-PR#254 exports (exact `realized_pnl`) and legacy pre-PR#254 exports
    (exact weighted-average entry cost PnL reconstruction from trades).
    """
    trades = pd.DataFrame(exp.get("trades") or [])
    fut_pos = pos[pos["security_id"].astype(str).str.endswith(".CCFX")].copy()
    fut_pos["prod"] = fut_pos["security_id"].astype(str).str[:2]
    fut_pos["short_lots"] = (-pd.to_numeric(fut_pos["qty"], errors="coerce").fillna(0)).clip(lower=0)
    fut_pos["mult"] = np.where(fut_pos["prod"] == "IF", 300.0, 200.0)
    fut_pos["avg_cost"] = pd.to_numeric(fut_pos["avg_cost"], errors="coerce").fillna(0.0)
    fut_pos["close_price"] = pd.to_numeric(fut_pos["close_price"], errors="coerce").fillna(0.0)
    fut_pos["upnl"] = (
        (fut_pos["avg_cost"] - fut_pos["close_price"]) * fut_pos["short_lots"] * fut_pos["mult"]
    )
    fut_pos["open_comm_est"] = (
        fut_pos["short_lots"] * fut_pos["mult"] * fut_pos["avg_cost"] * FUT_OPEN_COMM_RATE
    )

    daily_lots = (
        fut_pos.groupby(["trade_date", "prod"])["short_lots"]
        .sum()
        .unstack(fill_value=0)
        .reindex(dates, fill_value=0)
    )
    for col in ("IF", "IC"):
        if col not in daily_lots.columns:
            daily_lots[col] = 0

    upnl_by_day = fut_pos.groupby("trade_date")["upnl"].sum().reindex(dates, fill_value=0.0)
    open_comm_carry = (
        fut_pos.groupby("trade_date")["open_comm_est"].sum().reindex(dates, fill_value=0.0)
    )

    ft = (
        trades[trades["security_id"].astype(str).str.endswith(".CCFX")].copy()
        if not trades.empty
        else pd.DataFrame()
    )
    if ft.empty:
        return pd.Series(0.0, index=dates), daily_lots

    has_rpnl = ft["realized_pnl"].notna().any()
    if has_rpnl:
        ft["rpnl"] = pd.to_numeric(ft["realized_pnl"], errors="coerce").fillna(0.0)
        rpnl_by_day = ft.groupby("trade_date")["rpnl"].sum().reindex(dates, fill_value=0.0)
        cum_fut_pnl = rpnl_by_day.cumsum() + upnl_by_day - open_comm_carry
    else:
        # Fallback for legacy pre-PR#254 exports: track per-contract avg short entry price
        pos_state: dict[str, tuple[float, float]] = {}  # sym -> (short_lots, avg_px)
        daily_realized: dict[str, float] = {}
        daily_comm: dict[str, float] = {}
        for _, row in ft.iterrows():
            dt = str(row["trade_date"])
            sym = str(row["security_id"])
            mult = 300.0 if sym.startswith("IF") else 200.0
            qty = float(row["qty"])
            px = float(row["price"])
            comm = float(row.get("commission", 0.0) or 0.0)
            daily_comm[dt] = daily_comm.get(dt, 0.0) + comm
            lots, avg_px = pos_state.get(sym, (0.0, 0.0))
            if str(row["side"]) == "Sell":
                new_lots = lots + qty
                new_avg = (lots * avg_px + qty * px) / new_lots if new_lots > 0 else 0.0
                pos_state[sym] = (new_lots, new_avg)
            else:
                close_qty = min(qty, lots)
                pnl = (avg_px - px) * close_qty * mult
                daily_realized[dt] = daily_realized.get(dt, 0.0) + pnl
                rem = max(0.0, lots - close_qty)
                pos_state[sym] = (rem, avg_px if rem > 0 else 0.0)
        real_s = pd.Series(daily_realized).reindex(dates, fill_value=0.0)
        comm_s = pd.Series(daily_comm).reindex(dates, fill_value=0.0)
        cum_fut_pnl = real_s.cumsum() - comm_s.cumsum() + upnl_by_day

    return cum_fut_pnl, daily_lots


def compute_yearly_basis_drag(
    run_id: int,
    study: int,
    export_base: Path,
    idx_df: pd.DataFrame,
    log_record: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Diagnostic 4.1: Exact per-year unbiased basis/roll/friction drag (2019..2024)."""
    exp, pos = load_export_bundle(run_id, study, export_base)
    curve = pd.DataFrame(exp["equity_curve"])
    dates = curve["trade_date"].astype(str).tolist()
    eq_s = pd.Series(curve["total_equity"].astype(float).to_numpy(), index=dates)

    cum_fut_pnl, daily_lots = reconstruct_daily_futures_pnl(exp, pos, dates)
    day_fut_pnl = cum_fut_pnl.diff().fillna(cum_fut_pnl.iloc[0])

    i300 = idx_df[idx_df["index_id"] == "000300.SH"].set_index("trade_date").reindex(dates)
    i500 = idx_df[idx_df["index_id"] == "000905.SH"].set_index("trade_date").reindex(dates)

    prev_if = daily_lots["IF"].shift(1).fillna(0.0)
    prev_ic = daily_lots["IC"].shift(1).fillna(0.0)
    eod_if = daily_lots["IF"].astype(float)
    eod_ic = daily_lots["IC"].astype(float)

    spot_if = -(
        prev_if * 300.0 * (i300["open"].to_numpy() - i300["pre_close"].to_numpy())
        + eod_if * 300.0 * (i300["close"].to_numpy() - i300["open"].to_numpy())
    )
    spot_ic = -(
        prev_ic * 200.0 * (i500["open"].to_numpy() - i500["pre_close"].to_numpy())
        + eod_ic * 200.0 * (i500["close"].to_numpy() - i500["open"].to_numpy())
    )
    spot_if_s = pd.Series(spot_if, index=dates)
    spot_ic_s = pd.Series(spot_ic, index=dates)
    spot_tot_s = spot_if_s + spot_ic_s
    drag_s = day_fut_pnl - spot_tot_s

    df_d = pd.DataFrame(
        {
            "year": [int(d[:4]) for d in dates],
            "eq": eq_s.to_numpy(),
            "fut_pnl": day_fut_pnl.to_numpy(),
            "spot_if": spot_if_s.to_numpy(),
            "spot_ic": spot_ic_s.to_numpy(),
            "spot_tot": spot_tot_s.to_numpy(),
            "drag": drag_s.to_numpy(),
        },
        index=dates,
    )

    yearly_rows: list[dict[str, Any]] = []
    for yr, grp in df_d.groupby("year", sort=True):
        days = len(grp)
        yrs = days / TRADING_DAYS_PER_YEAR
        mean_eq = float(grp["eq"].mean())
        fut_wan = float(grp["fut_pnl"].sum()) / 1e4
        spot_if_w = float(grp["spot_if"].sum()) / 1e4
        spot_ic_w = float(grp["spot_ic"].sum()) / 1e4
        spot_tot_w = float(grp["spot_tot"].sum()) / 1e4
        drag_w = float(grp["drag"].sum()) / 1e4
        drag_ann_pct = (float(grp["drag"].sum()) / (mean_eq * yrs)) * 100.0 if mean_eq > 0 else 0.0
        yearly_rows.append(
            {
                "year": int(yr),
                "days": days,
                "mean_eq_wan": round(mean_eq / 1e4, 2),
                "fut_net_wan": round(fut_wan, 2),
                "spot_if_wan": round(spot_if_w, 2),
                "spot_ic_wan": round(spot_ic_w, 2),
                "spot_tot_wan": round(spot_tot_w, 2),
                "basis_drag_wan": round(drag_w, 2),
                "basis_drag_ann_pct": round(drag_ann_pct, 3),
            }
        )

    tot_fut_w = float(df_d["fut_pnl"].sum()) / 1e4
    tot_spot_w = float(df_d["spot_tot"].sum()) / 1e4
    tot_drag_w = float(df_d["drag"].sum()) / 1e4
    tot_drag_ann_pct = (
        float(df_d["drag"].sum()) / (float(df_d["eq"].mean()) * (len(df_d) / TRADING_DAYS_PER_YEAR))
    ) * 100.0

    # Deep backwardation (2019-2021) vs flat year (2023)
    deep_rows = [r for r in yearly_rows if r["year"] in (2019, 2020, 2021)]
    flat_row = next((r for r in yearly_rows if r["year"] == 2023), None)
    deep_avg_pct = float(np.mean([r["basis_drag_ann_pct"] for r in deep_rows])) if deep_rows else 0.0
    flat_pct = float(flat_row["basis_drag_ann_pct"]) if flat_row else 0.0

    reconcile_err_wan: float | None = None
    if log_record is not None and log_record["telemetry"].get("exact_basis_drag_wan") is not None:
        reconcile_err_wan = round(
            tot_drag_w - float(log_record["telemetry"]["exact_basis_drag_wan"]), 3
        )

    return {
        "run_id": run_id,
        "yearly": yearly_rows,
        "total_fut_net_wan": round(tot_fut_w, 2),
        "total_spot_tot_wan": round(tot_spot_w, 2),
        "total_basis_drag_wan": round(tot_drag_w, 2),
        "total_basis_drag_ann_pct": round(tot_drag_ann_pct, 3),
        "reconcile_err_vs_log_wan": reconcile_err_wan,
        "deep_2019_2021_avg_drag_pct": round(deep_avg_pct, 3),
        "flat_2023_drag_pct": round(flat_pct, 3),
        "backwardation_spread_pct": round(deep_avg_pct - flat_pct, 3),
    }


def compute_microcap_window_diagnostics(
    run_id: int,
    study: int,
    export_base: Path,
    liq_df: pd.DataFrame | None = None,
    record: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Diagnostic 4.2: 2023.11-2024.02 micro-cap liquidity crunch microscopic audit."""
    exp, pos = load_export_bundle(run_id, study, export_base)
    curve = pd.DataFrame(exp["equity_curve"])
    curve["trade_date"] = curve["trade_date"].astype(str)
    curve["equity"] = curve["total_equity"].astype(float)
    curve["ret"] = curve["daily_return"].astype(float)

    w_start, w_end = "2023-11-01", "2024-02-29"
    w_curve = curve[(curve["trade_date"] >= w_start) & (curve["trade_date"] <= w_end)].copy()
    nav = w_curve["equity"] / w_curve["equity"].iloc[0]
    w_ret = float(nav.iloc[-1] - 1.0)
    dd_series = 1.0 - nav / nav.cummax()
    w_mdd = float(dd_series.max())
    trough_pos = int(dd_series.to_numpy().argmax())
    trough_date = str(w_curve.iloc[trough_pos]["trade_date"])
    peak_pos = int(nav.iloc[: trough_pos + 1].to_numpy().argmax())
    peak_date = str(w_curve.iloc[peak_pos]["trade_date"])
    peak_eq = float(w_curve.iloc[peak_pos]["equity"])

    # Recovery days after trough in the full equity curve (< 2025-01-01)
    full_trough_idx = int(curve.index[curve["trade_date"] == trough_date][0])
    post_trough = curve.iloc[full_trough_idx + 1 :]
    rec_rows = post_trough[post_trough["equity"] >= peak_eq]
    if not rec_rows.empty:
        rec_idx = int(rec_rows.index[0])
        recovery_date = str(curve.loc[rec_idx, "trade_date"])
        recovery_tdays = rec_idx - full_trough_idx
    else:
        recovery_date = None
        recovery_tdays = None

    # Max 5-trading-day cumulative drop inside window
    roll5 = w_curve["equity"] / w_curve["equity"].shift(5) - 1.0
    min5_idx = roll5.idxmin()
    max_5d_drop_pct = float(roll5.loc[min5_idx] * 100.0)
    min5_end_date = str(w_curve.loc[min5_idx, "trade_date"])
    loc_in_w = int(w_curve.index.get_loc(min5_idx))
    min5_start_date = str(w_curve.iloc[max(0, loc_in_w - 5)]["trade_date"])

    # Stock positions & trades inside window
    w_pos = pos[
        (pos["trade_date"].astype(str) >= w_start)
        & (pos["trade_date"].astype(str) <= w_end)
        & (~pos["security_id"].astype(str).str.endswith(".CCFX"))
    ].copy()
    trades = pd.DataFrame(exp.get("trades") or [])
    w_trades = (
        trades[
            (trades["trade_date"].astype(str) >= w_start)
            & (trades["trade_date"].astype(str) <= w_end)
            & (~trades["security_id"].astype(str).str.endswith(".CCFX"))
        ].copy()
        if not trades.empty
        else pd.DataFrame()
    )
    if not w_trades.empty:
        w_trades["amount_num"] = pd.to_numeric(w_trades["amount"], errors="coerce").fillna(0.0)
        w_trades["qty_num"] = pd.to_numeric(w_trades["qty"], errors="coerce").fillna(0.0)

    liq_stats: dict[str, Any] = {}
    if liq_df is not None and not liq_df.empty:
        assert_oos_clean(liq_df["trade_date"], "microcap_liq_df")
        liq_sub = liq_df[["trade_date", "security_id", "volume", "amount"]].rename(
            columns={"volume": "mkt_volume", "amount": "mkt_amount"}
        )
        merged_pos = w_pos.merge(liq_sub, on=["trade_date", "security_id"], how="left")
        amt_wan = (merged_pos["mkt_amount"].dropna() / 1e4).to_numpy()
        # Daily cross-sectional P5 / P10 then mean across days, plus pooled P5 / P10
        daily_p5 = merged_pos.groupby("trade_date")["mkt_amount"].quantile(0.05) / 1e4
        daily_p10 = merged_pos.groupby("trade_date")["mkt_amount"].quantile(0.10) / 1e4
        daily_med = merged_pos.groupby("trade_date")["mkt_amount"].median() / 1e4
        liq_stats = {
            "pos_coverage_pct": round(float(merged_pos["mkt_amount"].notna().mean() * 100.0), 2),
            "daily_p5_amt_wan_mean": round(float(daily_p5.mean()), 1),
            "daily_p5_amt_wan_min": round(float(daily_p5.min()), 1),
            "daily_p10_amt_wan_mean": round(float(daily_p10.mean()), 1),
            "daily_p10_amt_wan_min": round(float(daily_p10.min()), 1),
            "daily_median_amt_wan_mean": round(float(daily_med.mean()), 1),
            "pooled_p5_amt_wan": round(float(np.quantile(amt_wan, 0.05)), 1),
            "pooled_p10_amt_wan": round(float(np.quantile(amt_wan, 0.10)), 1),
        }
        if not w_trades.empty:
            mt = w_trades.merge(liq_sub, on=["trade_date", "security_id"], how="left")
            valid_mt = mt[(mt["mkt_amount"] > 0) & (mt["mkt_volume"] > 0)].copy()
            valid_mt["amt_ratio_pct"] = (valid_mt["amount_num"] / valid_mt["mkt_amount"]) * 100.0
            valid_mt["vol_ratio_pct"] = (valid_mt["qty_num"] / valid_mt["mkt_volume"]) * 100.0
            vr = valid_mt["vol_ratio_pct"].to_numpy()
            ar = valid_mt["amt_ratio_pct"].to_numpy()
            liq_stats.update(
                {
                    "window_stock_fills": len(w_trades),
                    "trade_coverage_pct": round(float(len(valid_mt) / len(w_trades) * 100.0), 2),
                    "trade_vol_ratio_median_pct": round(float(np.median(vr)), 3),
                    "trade_vol_ratio_p90_pct": round(float(np.quantile(vr, 0.90)), 3),
                    "trade_vol_ratio_p95_pct": round(float(np.quantile(vr, 0.95)), 3),
                    "trade_vol_ratio_p99_pct": round(float(np.quantile(vr, 0.99)), 3),
                    "trade_vol_ratio_max_pct": round(float(np.max(vr)), 3),
                    "trade_amt_ratio_p95_pct": round(float(np.quantile(ar, 0.95)), 3),
                    "trade_amt_ratio_max_pct": round(float(np.max(ar)), 3),
                    "fills_gt_2pct_vol": int(np.sum(vr > 2.0)),
                    "fills_gt_5pct_vol": int(np.sum(vr > 5.0)),
                    "fills_ge_9p5pct_vol_proxy": int(np.sum(vr >= 9.5)),
                }
            )

    full_partial = int(record["partial_fills"]) if record is not None else int(
        (exp["summary"]["metrics"].get("reject_stats") or {}).get("partial_fill_count", 0)
    )
    return {
        "run_id": run_id,
        "window": f"{w_start}..{w_end}",
        "window_ret_pct": round(w_ret * 100.0, 2),
        "window_mdd_pct": round(w_mdd * 100.0, 2),
        "peak_date": peak_date,
        "trough_date": trough_date,
        "recovery_date": recovery_date,
        "recovery_tdays": recovery_tdays,
        "max_5d_drop_pct": round(max_5d_drop_pct, 2),
        "max_5d_drop_span": f"{min5_start_date}..{min5_end_date}",
        "full_run_partial_fills": full_partial,
        "liquidity": liq_stats,
    }


def compute_924_squeeze_diagnostics(
    run_id: int,
    study: int,
    export_base: Path,
    record: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Diagnostic 4.3: 2024.09.18-10.08 924 short-squeeze margin, cash floor & transfer audit."""
    exp, pos = load_export_bundle(run_id, study, export_base)
    s = exp["summary"]
    cfg = s.get("config") or {}
    subs = cfg.get("subportfolios") or []
    fut_init = float(subs[1]["initial_cash"]) if len(subs) >= 2 else float(s["initial_cash"]) * 0.20
    params = s.get("params") or {}
    tgt_bps = int(params.get("fut_target_share_bps", "-1"))
    min_bps = int(params.get("fut_min_share_bps", "-1"))
    max_bps = int(params.get("fut_max_share_bps", "-1"))
    if tgt_bps <= 0:
        tgt_bps = round((fut_init / float(s["initial_cash"])) * 10_000)
    if min_bps <= 0:
        min_bps = max(500, tgt_bps - 500)
    if max_bps <= 0:
        max_bps = min(5000, tgt_bps + 500)

    curve = pd.DataFrame(exp["equity_curve"])
    dates = curve["trade_date"].astype(str).tolist()
    tot_eq_map = dict(zip(dates, curve["total_equity"].astype(float), strict=True))
    margin_map = dict(zip(dates, curve["margin_used"].astype(float), strict=True))

    cum_fut_pnl, _ = reconstruct_daily_futures_pnl(exp, pos, dates)
    stk_mv_s = (
        pos[~pos["security_id"].astype(str).str.endswith(".CCFX")]
        .groupby("trade_date")["market_value"]
        .sum()
        .reindex(dates, fill_value=0.0)
    )

    fut_eq = fut_init
    prev_cum_pnl = 0.0
    prev_tot_eq = float(s["initial_cash"])
    prev_margin = 0.0
    prev_stk_mv = 0.0
    xfer_fut_tot = 0
    xfer_stk_tot = 0
    rows: list[dict[str, Any]] = []

    for i, dt in enumerate(dates):
        xf = 0.0
        open_mu = 0.0
        if i > 0:
            min_f = prev_tot_eq * (min_bps / 10_000.0)
            tgt_f = prev_tot_eq * (tgt_bps / 10_000.0)
            max_f = prev_tot_eq * (max_bps / 10_000.0)
            stk_avail = max(0.0, (prev_tot_eq - fut_eq) - prev_stk_mv)
            if fut_eq < min_f:
                amt = min(tgt_f - fut_eq, stk_avail * 0.85)
                if amt >= MIN_TRANSFER_YUAN:
                    fut_eq += amt
                    xfer_fut_tot += 1
                    xf = amt
            elif fut_eq > max_f:
                fut_avail = max(0.0, fut_eq - prev_margin)
                amt = min(fut_eq - tgt_f, max(0.0, fut_avail - prev_margin))
                if amt >= MIN_TRANSFER_YUAN:
                    fut_eq -= amt
                    xfer_stk_tot += 1
                    xf = -amt
            open_mu = prev_margin / fut_eq if fut_eq > 0 else 0.0

        day_pnl = float(cum_fut_pnl.iloc[i]) - prev_cum_pnl
        fut_eq += day_pnl
        prev_cum_pnl = float(cum_fut_pnl.iloc[i])
        m_used = margin_map[dt]
        eod_mu = m_used / fut_eq if fut_eq > 0 else 0.0
        maint_margin = m_used * (FUT_MAINT_MARGIN_RATE / FUT_INIT_MARGIN_RATE)
        maint_cov = fut_eq / maint_margin if maint_margin > 0 else float("inf")
        short_notional = m_used / FUT_INIT_MARGIN_RATE
        # Extra single-day adverse move (%) absorbable before hitting maintenance margin
        extra_jump_pct = (
            ((fut_eq - maint_margin) / short_notional) * 100.0 if short_notional > 0 else float("inf")
        )
        rows.append(
            {
                "trade_date": dt,
                "fut_eq_wan": round(fut_eq / 1e4, 2),
                "margin_wan": round(m_used / 1e4, 2),
                "avail_cash_wan": round((fut_eq - m_used) / 1e4, 2),
                "avail_cash_pct_of_fut_eq": round(((fut_eq - m_used) / fut_eq) * 100.0, 2)
                if fut_eq > 0
                else 0.0,
                "open_mu_pct": round(open_mu * 100.0, 2),
                "eod_mu_pct": round(eod_mu * 100.0, 2),
                "maint_cov_x": round(maint_cov, 2),
                "extra_jump_to_liq_pct": round(extra_jump_pct, 2),
                "xfer_wan": round(xf / 1e4, 2),
            }
        )
        prev_tot_eq = tot_eq_map[dt]
        prev_margin = m_used
        prev_stk_mv = float(stk_mv_s.iloc[i])

    df_r = pd.DataFrame(rows)
    w924 = df_r[(df_r["trade_date"] >= "2024-09-18") & (df_r["trade_date"] <= "2024-10-08")].copy()
    p_eod = w924.loc[w924["eod_mu_pct"].idxmax()]
    p_open = w924.loc[w924["open_mu_pct"].idxmax()]
    min_cash = w924.loc[w924["avail_cash_wan"].idxmin()]

    log_xfer_fut = record["telemetry"].get("xfer_fut") if record else None
    log_xfer_stk = record["telemetry"].get("xfer_stk") if record else None
    log_peak_mu = record["telemetry"].get("peak_mu_pct") if record else None

    return {
        "run_id": run_id,
        "full_replay_xfer_fut": xfer_fut_tot,
        "full_replay_xfer_stk": xfer_stk_tot,
        "log_xfer_fut": log_xfer_fut,
        "log_xfer_stk": log_xfer_stk,
        "log_bar_open_peak_mu_pct": log_peak_mu,
        "full_eod_peak_mu_pct": round(float(df_r["eod_mu_pct"].max()), 2),
        "full_eod_peak_mu_date": str(df_r.loc[df_r["eod_mu_pct"].idxmax(), "trade_date"]),
        "window_924": {
            "peak_eod_mu_pct": float(p_eod["eod_mu_pct"]),
            "peak_eod_mu_date": str(p_eod["trade_date"]),
            "peak_open_mu_pct": float(p_open["open_mu_pct"]),
            "peak_open_mu_date": str(p_open["trade_date"]),
            "min_avail_cash_wan": float(min_cash["avail_cash_wan"]),
            "min_avail_cash_pct_of_fut_eq": float(min_cash["avail_cash_pct_of_fut_eq"]),
            "min_avail_cash_date": str(min_cash["trade_date"]),
            "min_maint_cov_x": float(w924["maint_cov_x"].min()),
            "min_extra_jump_to_liq_pct": float(w924["extra_jump_to_liq_pct"].min()),
            "xfer_to_fut_count": int((w924["xfer_wan"] > 0).sum()),
            "xfer_to_fut_total_wan": round(float(w924.loc[w924["xfer_wan"] > 0, "xfer_wan"].sum()), 2),
            "daily_trace": w924.to_dict(orient="records"),
        },
    }


def interpolate_threshold(points: list[tuple[float, float]], target_y: float) -> float | None:
    """Piecewise linear interpolation for capital C* where y(C*) == target_y."""
    pts = sorted(points, key=lambda p: p[0])
    for (x0, y0), (x1, y1) in itertools.pairwise(pts):
        if (y0 <= target_y <= y1) or (y1 <= target_y <= y0):
            if abs(y1 - y0) < 1e-12:
                return x0
            return x0 + (target_y - y0) * (x1 - x0) / (y1 - y0)
    return None


def analyze_backlog3_preset(
    study: int,
    export_base: Path | None = None,
    idx_csv: Path | None = None,
    liq_csv: Path | None = None,
) -> dict[str, Any]:
    """Run full Backlog #3 dual-champion red-team analysis & H3(a)/H3(b) verdicts."""
    eff_export_base = resolve_export_base(export_base)
    study_guard = check_study_guard(study)
    active_grid = {k: v for k, v in STUDY24_BACKLOG3_GRID.items() if v > 0}
    run_ids = sorted(set(active_grid.values()))

    records: dict[int, dict[str, Any]] = {}
    for rid in run_ids:
        records[rid] = extract_run_record(rid, study)

    def rec(champ: str, cap_m: int, slip: int, ticks: int, roll: str) -> dict[str, Any] | None:
        rid = active_grid.get((champ, cap_m, slip, ticks, roll))
        return records.get(rid) if rid else None

    # --- Axis 1: Stock slippage sensitivity ---
    axis1: dict[str, Any] = {"by_champ": {}, "spread_b_minus_a": []}
    for champ in ("champA", "champB"):
        r15 = rec(champ, 100, 15, 1, "r1")
        r20 = rec(champ, 100, 20, 1, "r1")
        r25 = rec(champ, 100, 25, 1, "r1")
        r200_15 = rec(champ, 200, 15, 1, "r1")
        r200_25 = rec(champ, 200, 25, 1, "r1")
        if r15 and r20 and r25 and r200_15 and r200_25:
            axis1["by_champ"][champ] = {
                "cagr_100m_15_20_25_pct": [
                    round(r15["cagr"] * 100, 3),
                    round(r20["cagr"] * 100, 3),
                    round(r25["cagr"] * 100, 3),
                ],
                "delta_cagr_per_5bps_100m_15_to_20": round((r20["cagr"] - r15["cagr"]) * 100, 3),
                "delta_cagr_per_5bps_100m_20_to_25": round((r25["cagr"] - r20["cagr"]) * 100, 3),
                "avg_delta_cagr_per_5bps_100m": round((r25["cagr"] - r15["cagr"]) * 50, 3),
                "avg_delta_sharpe_per_5bps_100m": round((r25["sharpe"] - r15["sharpe"]) / 2.0, 4),
                "avg_delta_calmar_per_5bps_100m": round((r25["calmar"] - r15["calmar"]) / 2.0, 4),
                "cagr_200m_15_25_pct": [
                    round(r200_15["cagr"] * 100, 3),
                    round(r200_25["cagr"] * 100, 3),
                ],
                "avg_delta_cagr_per_5bps_200m": round((r200_25["cagr"] - r200_15["cagr"]) * 50, 3),
                "avg_delta_sharpe_per_5bps_200m": round(
                    (r200_25["sharpe"] - r200_15["sharpe"]) / 2.0, 4
                ),
                "avg_delta_calmar_per_5bps_200m": round(
                    (r200_25["calmar"] - r200_15["calmar"]) / 2.0, 4
                ),
            }
    for cap_m, slip in ((100, 15), (100, 20), (100, 25), (200, 15), (200, 25)):
        ra = rec("champA", cap_m, slip, 1, "r1")
        rb = rec("champB", cap_m, slip, 1, "r1")
        if ra and rb:
            axis1["spread_b_minus_a"].append(
                {
                    "cap_m": cap_m,
                    "slip_bps": slip,
                    "a_id": ra["id"],
                    "b_id": rb["id"],
                    "a_cagr_pct": round(ra["cagr"] * 100, 3),
                    "b_cagr_pct": round(rb["cagr"] * 100, 3),
                    "b_minus_a_cagr_pct": round((rb["cagr"] - ra["cagr"]) * 100, 3),
                    "b_minus_a_sharpe": round(rb["sharpe"] - ra["sharpe"], 4),
                    "b_minus_a_calmar": round(rb["calmar"] - ra["calmar"], 4),
                    "b_overtakes_cagr": rb["cagr"] > ra["cagr"],
                }
            )

    # --- Axis 2: Futures slippage sensitivity ---
    axis2: dict[str, Any] = {}
    for champ in ("champA", "champB"):
        t1 = rec(champ, 100, 15, 1, "r1")
        t2 = rec(champ, 100, 15, 2, "r1")
        t3 = rec(champ, 100, 15, 3, "r1")
        if t1 and t2 and t3:
            d1 = float(t1["telemetry"]["ann_drag_on_eq_pct"])
            d2 = float(t2["telemetry"]["ann_drag_on_eq_pct"])
            d3 = float(t3["telemetry"]["ann_drag_on_eq_pct"])
            w1 = float(t1["telemetry"]["exact_basis_drag_wan"])
            w2 = float(t2["telemetry"]["exact_basis_drag_wan"])
            w3 = float(t3["telemetry"]["exact_basis_drag_wan"])
            axis2[champ] = {
                "run_ids": [t1["id"], t2["id"], t3["id"]],
                "cagr_1t_2t_3t_pct": [
                    round(t1["cagr"] * 100, 3),
                    round(t2["cagr"] * 100, 3),
                    round(t3["cagr"] * 100, 3),
                ],
                "ann_drag_1t_2t_3t_pct": [round(d1, 3), round(d2, 3), round(d3, 3)],
                "drag_wan_1t_2t_3t": [round(w1, 2), round(w2, 2), round(w3, 2)],
                "delta_drag_pct_per_tick": round((d3 - d1) / 2.0, 4),
                "delta_drag_wan_per_tick": round((w3 - w1) / 2.0, 2),
                "delta_cagr_pct_per_tick": round((t3["cagr"] - t1["cagr"]) * 50.0, 4),
            }

    # --- Axis 3: Scale decay 50M -> 500M & R1 -> R3a switching threshold ---
    axis3: dict[str, Any] = {"scale_curves": {}, "r1_vs_r3a": [], "ic_1pct_thresholds_m": {}}
    for champ in ("champA", "champB"):
        curve_rows: list[dict[str, Any]] = []
        ic_pts_r1: list[tuple[float, float]] = []
        for cap_m in (50, 100, 200, 300, 500):
            for roll in ("r1", "r3a"):
                r = rec(champ, cap_m, 15, 1, roll)
                if r is None:
                    continue
                t = r["telemetry"]
                if roll == "r1" and t.get("ic_vol_share_pct") is not None:
                    ic_pts_r1.append((float(cap_m), float(t["ic_vol_share_pct"])))
                curve_rows.append(
                    {
                        "cap_m": cap_m,
                        "roll": roll,
                        "run_id": r["id"],
                        "cagr_pct": round(r["cagr"] * 100, 3),
                        "mdd_pct": round(r["max_dd"] * 100, 3),
                        "sharpe": round(r["sharpe"], 4),
                        "calmar": round(r["calmar"], 4),
                        "pos_years": r["pos_years"],
                        "stock_ann_to": t["stock_ann_to"],
                        "partial_fills": r["partial_fills"],
                        "rejected": r["rejected"],
                        "liquidations": r["liquidations"],
                        "if_vol_share_pct": t["if_vol_share_pct"],
                        "ic_vol_share_pct": t["ic_vol_share_pct"],
                        "peak_mu_pct": t["peak_mu_pct"],
                        "ann_drag_pct": t["ann_drag_on_eq_pct"],
                    }
                )
        axis3["scale_curves"][champ] = curve_rows
        c_star = interpolate_threshold(ic_pts_r1, 1.0)
        axis3["ic_1pct_thresholds_m"][champ] = round(c_star, 1) if c_star is not None else None

    for champ in ("champA", "champB"):
        for cap_m, ticks in ((200, 1), (300, 1), (300, 3), (500, 1)):
            r1 = rec(champ, cap_m, 15, ticks, "r1")
            r3 = rec(champ, cap_m, 15, ticks, "r3a")
            if r1 and r3:
                t1, t3 = r1["telemetry"], r3["telemetry"]
                ic1 = float(t1["ic_vol_share_pct"] or 0.0)
                ic3 = float(t3["ic_vol_share_pct"] or 0.0)
                axis3["r1_vs_r3a"].append(
                    {
                        "champ": champ,
                        "cap_m": cap_m,
                        "ticks": ticks,
                        "r1_id": r1["id"],
                        "r3a_id": r3["id"],
                        "r1_ic_vs_pct": ic1,
                        "r3a_ic_vs_pct": ic3,
                        "ic_vs_reduction_x": round(ic1 / ic3, 2) if ic3 > 0 else None,
                        "r1_cagr_pct": round(r1["cagr"] * 100, 3),
                        "r3a_cagr_pct": round(r3["cagr"] * 100, 3),
                        "delta_cagr_r3a_minus_r1_pct": round((r3["cagr"] - r1["cagr"]) * 100, 3),
                        "delta_mdd_r3a_minus_r1_pct": round((r3["max_dd"] - r1["max_dd"]) * 100, 3),
                        "delta_drag_r3a_minus_r1_pct": round(
                            float(t3["ann_drag_on_eq_pct"] or 0.0)
                            - float(t1["ann_drag_on_eq_pct"] or 0.0),
                            3,
                        ),
                        "r1_peak_mu_pct": t1["peak_mu_pct"],
                        "r3a_peak_mu_pct": t3["peak_mu_pct"],
                    }
                )

    # --- Axis 4: Combined worst-case & 3 microscopic diagnostics ---
    idx_df = ensure_index_bars_csv(study, idx_csv)

    worst_case: dict[str, Any] = {}
    for champ in ("champA", "champB"):
        rw = rec(champ, 200, 25, 3, "r3a")
        rb = rec(champ, 100, 15, 1, "r1")
        if rw and rb:
            worst_case[champ] = {
                "run_id": rw["id"],
                "cagr_pct": round(rw["cagr"] * 100, 3),
                "delta_cagr_vs_100m_base_pct": round((rw["cagr"] - rb["cagr"]) * 100, 3),
                "mdd_pct": round(rw["max_dd"] * 100, 3),
                "sharpe": round(rw["sharpe"], 4),
                "calmar": round(rw["calmar"], 4),
                "pos_years": rw["pos_years"],
                "y2022_pct": round(
                    next(y["ret"] for y in rw["yearly"] if y["year"] == 2022) * 100, 2
                ),
                "rejected": rw["rejected"],
                "liquidations": rw["liquidations"],
                "partial_fills": rw["partial_fills"],
                "ic_vol_share_pct": rw["telemetry"]["ic_vol_share_pct"],
                "peak_mu_pct": rw["telemetry"]["peak_mu_pct"],
                "ann_drag_pct": rw["telemetry"]["ann_drag_on_eq_pct"],
            }

    # Microscopic exports: 100M/200M/300M/500M anchors + worst-case for both champions
    diag_targets: list[tuple[str, int]] = []
    for label, key in (
        ("champA_100m", ("champA", 100, 15, 1, "r1")),
        ("champB_100m", ("champB", 100, 15, 1, "r1")),
        ("champA_200m_r1", ("champA", 200, 15, 1, "r1")),
        ("champB_200m_r1", ("champB", 200, 15, 1, "r1")),
        ("champA_300m_r3a", ("champA", 300, 15, 1, "r3a")),
        ("champB_300m_r3a", ("champB", 300, 15, 1, "r3a")),
        ("champA_500m_r3a", ("champA", 500, 15, 1, "r3a")),
        ("champB_500m_r3a", ("champB", 500, 15, 1, "r3a")),
        ("champA_worst", ("champA", 200, 25, 3, "r3a")),
        ("champB_worst", ("champB", 200, 25, 3, "r3a")),
    ):
        rid = active_grid.get(key)
        if rid:
            diag_targets.append((label, rid))

    liq_df = ensure_microcap_liq_csv(
        liq_csv,
        study=study,
        export_base=eff_export_base,
        bt_ids=[rid for _, rid in diag_targets],
    )

    yearly_basis: dict[str, Any] = {}
    microcap_diag: dict[str, Any] = {}
    squeeze_924: dict[str, Any] = {}
    for label, rid in diag_targets:
        if label in ("champA_100m", "champB_100m", "champA_worst", "champB_worst"):
            yearly_basis[label] = compute_yearly_basis_drag(
                rid, study, eff_export_base, idx_df, records[rid]
            )
        microcap_diag[label] = compute_microcap_window_diagnostics(
            rid, study, eff_export_base, liq_df, records[rid]
        )
        if label in (
            "champA_100m",
            "champB_100m",
            "champA_200m_r1",
            "champB_200m_r1",
            "champA_500m_r3a",
            "champB_500m_r3a",
            "champA_worst",
            "champB_worst",
        ):
            squeeze_924[label] = compute_924_squeeze_diagnostics(
                rid, study, eff_export_base, records[rid]
            )

    # --- Hypothesis H3(a) & H3(b) Verdicts ---
    a_slope_100 = abs(axis1["by_champ"].get("champA", {}).get("avg_delta_cagr_per_5bps_100m", 0.0))
    b_slope_100 = abs(axis1["by_champ"].get("champB", {}).get("avg_delta_cagr_per_5bps_100m", 0.0))
    overtake_cells: list[str] = []
    for row in axis1["spread_b_minus_a"]:
        if row["b_overtakes_cagr"]:
            overtake_cells.append(f"{row['cap_m']}M/{row['slip_bps']}bps/R1")
    for cap_m, slip, ticks, roll in (
        (200, 15, 1, "r3a"),
        (300, 15, 1, "r1"),
        (300, 15, 1, "r3a"),
        (300, 15, 3, "r1"),
        (300, 15, 3, "r3a"),
        (500, 15, 1, "r1"),
        (500, 15, 1, "r3a"),
        (200, 25, 3, "r3a"),
    ):
        ra = rec("champA", cap_m, slip, ticks, roll)
        rb = rec("champB", cap_m, slip, ticks, roll)
        if ra and rb and rb["cagr"] > ra["cagr"]:
            overtake_cells.append(f"{cap_m}M/{slip}bps/{ticks}t/{roll}")

    h3_verdict = {
        "h3a_slope_champA_100m_per_5bps": round(-a_slope_100, 3),
        "h3a_slope_champB_100m_per_5bps": round(-b_slope_100, 3),
        "h3a_champB_lower_slip_slope": b_slope_100 < a_slope_100,
        "h3a_champB_cagr_overtake_cells": overtake_cells,
        "h3b_ic_1pct_threshold_m": axis3["ic_1pct_thresholds_m"],
    }

    return {
        "study_guard": study_guard,
        "redteam_gates_spec": REDTEAM_GATES,
        "axis1_stock_slippage": axis1,
        "axis2_futures_slippage": axis2,
        "axis3_scale_and_roll": axis3,
        "axis4_worst_case": worst_case,
        "diag_yearly_basis_drag": yearly_basis,
        "diag_microcap_202311_202402": microcap_diag,
        "diag_924_squeeze": squeeze_924,
        "h3_verdict": h3_verdict,
        "records": records,
    }


def evaluate_single_run_gates(r: dict[str, Any]) -> dict[str, Any]:
    """Evaluate standardized single-run Red-Team Gate checks on any backtest record."""
    t = r["telemetry"]
    ic_vs = t.get("ic_vol_share_pct")
    ic_rolls = t.get("ic_rolls") or 0
    ic_d0 = t.get("ic_d0") or 0
    d0_pct = (ic_d0 / ic_rolls * 100.0) if ic_rolls > 0 else 0.0
    peak_mu = t.get("peak_mu_pct")
    return {
        "run_id": r["id"],
        "name": r["name"],
        "cap_m": round(r["initial_cash"] / 1e6, 1),
        "slip_bps": r["slippage_bps"],
        "fut_ticks": r["future_slippage_ticks"],
        "roll_policy": t.get("roll_policy"),
        "cagr_pct": round(r["cagr"] * 100.0, 2),
        "mdd_pct": round(r["max_dd"] * 100.0, 2),
        "sharpe": round(r["sharpe"], 3),
        "calmar": round(r["calmar"], 3),
        "pos_years": f"{r['pos_years']}/{r['total_years']}",
        "rt_g1_zero_rej_liq": r["rejected"] == 0 and r["liquidations"] == 0,
        "rt_g5_ic_vs_le_1pct": (ic_vs <= 1.0) if ic_vs is not None else None,
        "rt_g5_d0_le_2pct": d0_pct <= 2.0,
        "rt_g8_open_mu_le_60pct": (peak_mu <= 60.0) if peak_mu is not None else None,
        "mdd_le_12pct": r["max_dd"] * 100.0 <= 12.0,
        "all_pos_years": r["pos_years"] >= r["total_years"],
    }


def build_standard_matrix_commands(
    study: int,
    build_id: int,
    factor_id: int,
    stock_share: float,
    top_k: int,
    hold_buffer_k: int,
    vol_ortho: int,
    name_prefix: str,
    max_sector_pct: int = 20,
) -> list[tuple[str, list[str]]]:
    """Build the 6-run canonical pre-freeze Red-Team Gate Suite for any v2-M2 champion."""
    fut_share = round(1.0 - stock_share, 4)
    fut_bps = round(fut_share * 10_000)
    fut_min_bps = max(500, fut_bps - 400 if fut_bps <= 1500 else fut_bps - 500)
    fut_max_bps = min(5000, fut_bps + 400 if fut_bps <= 1500 else fut_bps + 500)

    # Canonical 6-run pre-freeze Red-Team Gate Suite
    suite_cells = [
        ("base_100m_s15_t1_r1", 100, 15, 1, "FIXED_D_MINUS", 5, 3),
        ("slip_100m_s25_t1_r1", 100, 25, 1, "FIXED_D_MINUS", 5, 3),
        ("scale_200m_s15_t1_r1", 200, 15, 1, "FIXED_D_MINUS", 5, 3),
        ("roll_200m_s15_t1_r3a", 200, 15, 1, "STAGGERED", 4, 3),
        ("scale_300m_s15_t1_r3a", 300, 15, 1, "STAGGERED", 4, 3),
        ("worst_200m_s25_t3_r3a", 200, 25, 3, "STAGGERED", 4, 3),
    ]

    cmds: list[tuple[str, list[str]]] = []
    for suffix, cap_m, slip, ticks, rpol, rlead, rsplit in suite_cells:
        total_cash = cap_m * 1_000_000
        stk_cash = round(total_cash * stock_share)
        fut_cash = total_cash - stk_cash
        run_name = f"{name_prefix}_rt_{suffix}"
        params = {
            "risk_tier": "CUSTOM",
            "hedge_mode": "SHRUNK_MINVAR",
            "beta_window_days": "120",
            "beta_prior_shrink_pct": "25",
            "hedge_ratio_pct": "50",
            "vol_ortho_lambda_pct": str(vol_ortho),
            "vol_ortho_window": "20",
            "cap_balance_mode": "NONE",
            "min_circ_cap_yi": "20",
            "max_single_weight_bps": "300",
            "max_sector_pct": str(max_sector_pct),
            "top_k": str(top_k),
            "hold_buffer_k": str(hold_buffer_k),
            "weight_mode": "EQUAL",
            "dd_guard_enabled": "false",
            "roll_policy": rpol,
            "roll_lead_days": str(rlead),
            "roll_split_days": str(rsplit),
        }
        if fut_bps != 2000:
            params["fut_target_share_bps"] = str(fut_bps)
            params["fut_min_share_bps"] = str(fut_min_bps)
            params["fut_max_share_bps"] = str(fut_max_bps)
        cmd = [
            "qsuite",
            "backtest",
            "run",
            "--study",
            str(study),
            "--strategy",
            "ridgeford_abs_v2_pre",
            "--build-id",
            str(build_id),
            "--name",
            run_name,
            "--factor",
            f"alpha={factor_id}",
            "--start",
            "2019-01-02",
            "--end",
            "2024-12-31",
            "--cash",
            str(total_cash),
            "--subportfolio",
            f"stock:{stk_cash}",
            "--subportfolio",
            f"index_futures:{fut_cash}",
            "--slippage-bps",
            str(slip),
            "--future-slippage-ticks",
            str(ticks),
            "--risk-free-rate",
            "0.02",
            "--holdings-attribution",
            "--tag",
            "redteam_gate_suite",
            "--wait",
            "--json",
        ]
        for k, v in sorted(params.items()):
            cmd.extend(["--param", f"{k}={v}"])
        cmds.append((run_name, cmd))
    return cmds


def print_backlog3_summary(res: dict[str, Any]) -> None:
    print("=== Study Guard ===", json.dumps(res["study_guard"], ensure_ascii=False))
    print("\n=== Axis 1: Stock Slippage Sensitivity (15 / 20 / 25 bps, 1t, R1) ===")
    print(json.dumps(res["axis1_stock_slippage"], indent=2, ensure_ascii=False))
    print("\n=== Axis 2: Futures Slippage Sensitivity (1 / 2 / 3 ticks, 15 bps, R1) ===")
    print(json.dumps(res["axis2_futures_slippage"], indent=2, ensure_ascii=False))
    print("\n=== Axis 3: Scale Decay (50M..500M) & R1 -> R3a Switching ===")
    for champ, rows in res["axis3_scale_and_roll"]["scale_curves"].items():
        print(f"--- {champ} (R1 IC 1.0% threshold = {res['axis3_scale_and_roll']['ic_1pct_thresholds_m'][champ]}M) ---")
        for row in rows:
            print(
                f"  {row['cap_m']:>3}M {row['roll']:<3} BT#{row['run_id']} | "
                f"CAGR={row['cagr_pct']:5.2f}% MDD={row['mdd_pct']:5.2f}% "
                f"Sh={row['sharpe']:.3f} Cal={row['calmar']:.3f} Pos={row['pos_years']}/6 "
                f"IC_vs={row['ic_vol_share_pct']}% IF_vs={row['if_vol_share_pct']}% "
                f"PeakMU={row['peak_mu_pct']}% Drag={row['ann_drag_pct']}% "
                f"P/R/L={row['partial_fills']}/{row['rejected']}/{row['liquidations']}"
            )
    print("\n--- R1 vs R3a Head-to-Head ---")
    for row in res["axis3_scale_and_roll"]["r1_vs_r3a"]:
        print(
            f"  {row['champ']} {row['cap_m']}M {row['ticks']}t: "
            f"R1(BT#{row['r1_id']}) IC_vs={row['r1_ic_vs_pct']}% -> R3a(BT#{row['r3a_id']}) "
            f"IC_vs={row['r3a_ic_vs_pct']}% ({row['ic_vs_reduction_x']}x) | "
            f"dCAGR={row['delta_cagr_r3a_minus_r1_pct']:+.3f}% dMDD={row['delta_mdd_r3a_minus_r1_pct']:+.3f}% "
            f"dDrag={row['delta_drag_r3a_minus_r1_pct']:+.3f}%"
        )
    print("\n=== Axis 4: Combined Worst-Case (200M + 25bps + 3t + R3a) ===")
    print(json.dumps(res["axis4_worst_case"], indent=2, ensure_ascii=False))
    print("\n=== Diagnostic 4.1: Yearly Unbiased Basis Drag ===")
    for label, d in res["diag_yearly_basis_drag"].items():
        yrs = " ".join(f"{y['year']}:{y['basis_drag_ann_pct']:+.2f}%({y['basis_drag_wan']:+.0f}w)" for y in d["yearly"])
        print(
            f"  {label} (BT#{d['run_id']}): tot={d['total_basis_drag_ann_pct']:+.3f}% "
            f"(err={d['reconcile_err_vs_log_wan']}w) | 19-21avg={d['deep_2019_2021_avg_drag_pct']:+.3f}% "
            f"vs 2023={d['flat_2023_drag_pct']:+.3f}% | {yrs}"
        )
    print("\n=== Diagnostic 4.2: 2023.11-2024.02 Micro-Cap Liquidity Crunch ===")
    for label, d in res["diag_microcap_202311_202402"].items():
        liq = d["liquidity"]
        liq_s = (
            f"P5={liq.get('daily_p5_amt_wan_mean')}w P10={liq.get('daily_p10_amt_wan_mean')}w "
            f"VR_p95={liq.get('trade_vol_ratio_p95_pct')}% VR_max={liq.get('trade_vol_ratio_max_pct')}% "
            f"gt5%={liq.get('fills_gt_5pct_vol')}"
            if liq
            else "no_liq_csv"
        )
        print(
            f"  {label} (BT#{d['run_id']}): ret={d['window_ret_pct']:+.2f}% mdd={d['window_mdd_pct']:.2f}% "
            f"rec={d['recovery_tdays']}td max5d={d['max_5d_drop_pct']:+.2f}%({d['max_5d_drop_span']}) "
            f"partial={d['full_run_partial_fills']} | {liq_s}"
        )
    print("\n=== Diagnostic 4.3: 2024.09.18-10.08 924 Squeeze ===")
    for label, d in res["diag_924_squeeze"].items():
        w = d["window_924"]
        print(
            f"  {label} (BT#{d['run_id']}): xfer={d['full_replay_xfer_fut']}/{d['full_replay_xfer_stk']} "
            f"(log {d['log_xfer_fut']}/{d['log_xfer_stk']}) | 924 open_mu={w['peak_open_mu_pct']}% "
            f"eod_mu={w['peak_eod_mu_pct']}%({w['peak_eod_mu_date']}) "
            f"min_cash={w['min_avail_cash_wan']}w({w['min_avail_cash_pct_of_fut_eq']}%) "
            f"maint_cov={w['min_maint_cov_x']}x extra_jump={w['min_extra_jump_to_liq_pct']}% "
            f"xfers924={w['xfer_to_fut_count']}({w['xfer_to_fut_total_wan']:+.1f}w)"
        )
    print("\n=== Hypothesis H3 Verdict ===")
    print(json.dumps(res["h3_verdict"], indent=2, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Ridgeford v2 Standardized Red-Team Execution Friction & Capacity Suite"
    )
    parser.add_argument("--study", type=int, default=24)
    parser.add_argument("--preset", choices=["study24_backlog3"], default=None)
    parser.add_argument("--run-ids", type=int, nargs="+", default=None)
    parser.add_argument(
        "--export-base",
        type=Path,
        default=None,
        help="Out-of-repo export cache dir (default: RIDGEFORD_EXPORT_BASE or <tempdir>/ridgeford_v2_cache/exports).",
    )
    parser.add_argument(
        "--idx-csv",
        type=Path,
        default=None,
        help="Index bars CSV (<= 2024-12-31; default: RIDGEFORD_IDX_CSV, out-of-repo cache, repo scratch read-only, or auto-bootstrap).",
    )
    parser.add_argument(
        "--liq-csv",
        type=Path,
        default=None,
        help="Micro-cap liquidity CSV (<= 2024-12-31; default: RIDGEFORD_LIQ_CSV, out-of-repo cache, repo scratch read-only, or auto-bootstrap).",
    )
    parser.add_argument("--out-json", type=Path, default=None)
    # One-click future v2-M2 champion stress-matrix generator / submitter
    parser.add_argument("--submit-matrix", action="store_true")
    parser.add_argument("--execute", action="store_true", help="Actually submit runs (default dry-run)")
    parser.add_argument("--build-id", type=int, default=57)
    parser.add_argument("--factor", type=int, default=None)
    parser.add_argument("--stock-share", type=float, default=0.80)
    parser.add_argument("--top-k", type=int, default=80)
    parser.add_argument("--hold-buffer-k", type=int, default=250)
    parser.add_argument("--vol-ortho", type=int, default=50)
    parser.add_argument("--max-sector-pct", type=int, default=20)
    parser.add_argument("--name-prefix", type=str, default="v2m2_cand")
    args = parser.parse_args()

    if args.submit_matrix:
        if args.factor is None:
            parser.error("--submit-matrix requires --factor <factor_id>")
        check_study_guard(args.study)
        cmds = build_standard_matrix_commands(
            study=args.study,
            build_id=args.build_id,
            factor_id=args.factor,
            stock_share=args.stock_share,
            top_k=args.top_k,
            hold_buffer_k=args.hold_buffer_k,
            vol_ortho=args.vol_ortho,
            name_prefix=args.name_prefix,
            max_sector_pct=args.max_sector_pct,
        )
        run_ids_out: list[int] = []
        for run_name, cmd in cmds:
            if not args.execute:
                print(f"[DRY-RUN] {run_name}:\n  {' '.join(cmd)}")
            else:
                out = subprocess.check_output(cmd, text=True)
                resp = json.loads(out)
                rid = int(resp.get("summary", resp)["id"])
                run_ids_out.append(rid)
                print(f"[DONE] {run_name} -> BT#{rid}")
        if args.execute and run_ids_out:
            print(f"\nSubmitted {len(run_ids_out)} runs: {run_ids_out}")
        return

    if args.run_ids:
        study_guard = check_study_guard(args.study)
        rows = [evaluate_single_run_gates(extract_run_record(rid, args.study)) for rid in args.run_ids]
        payload = {
            "study_guard": study_guard,
            "redteam_gates_spec": REDTEAM_GATES,
            "evaluations": rows,
        }
        if args.out_json:
            args.out_json.parent.mkdir(parents=True, exist_ok=True)
            args.out_json.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return

    preset = args.preset or "study24_backlog3"
    if preset == "study24_backlog3":
        eff_export_base = resolve_export_base(args.export_base)
        res = analyze_backlog3_preset(args.study, eff_export_base, args.idx_csv, args.liq_csv)
        if args.out_json:
            args.out_json.parent.mkdir(parents=True, exist_ok=True)
            args.out_json.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
        print_backlog3_summary(res)


if __name__ == "__main__":
    main()
