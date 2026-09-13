"""Fail-closed v15 development-only input and metric helpers. No market I/O."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

METADATA = frozenset({"anchor_t", "symbol", "input_time_min", "input_time_max",
    "trailing_7d_bar_count", "eligible_universe_n", "selected_universe_n",
    "funding_basis_available", "open_interest_positioning_available"})
FORBIDDEN = re.compile(r"future|outcome|label|path_|mfe|mae|first_hit|holdout|available|coverage", re.I)
INPUT_FILES = ("causal_factor_panel.csv.gz", "path_outcome_substrate.csv.gz",
               "funding_cashflow_substrate.csv.gz", "gene_registry.csv")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def verify_manifest(root, manifest_path, expected_digest):
    require(isinstance(expected_digest, str) and bool(re.fullmatch(r"[0-9a-f]{64}", expected_digest)),
            "BLOCKED: a reviewed input manifest SHA256 must be locked before search")
    require(sha256(manifest_path) == expected_digest, "input manifest SHA256 mismatch")
    manifest = json.loads(Path(manifest_path).read_text())
    require(manifest.get("status") == "LOCKED_DEVELOPMENT_INPUTS", "unlocked inputs")
    require(manifest.get("final_holdout_read") is False, "Final input is forbidden")
    require(set(manifest.get("files", {})) == set(INPUT_FILES), "unexpected or missing input file")
    for name in INPUT_FILES:
        require(sha256(Path(root) / name) == manifest["files"][name], f"SHA256 mismatch: {name}")
    return manifest


def timestamp_ms(series):
    require(len(series) > 0 and not series.isna().any(), "empty or missing timestamps")
    if pd.api.types.is_datetime64_any_dtype(series):
        parsed = pd.to_datetime(series, utc=True, errors="raise")
        return parsed.to_numpy(dtype="datetime64[ms]").astype(np.int64)
    nums = pd.to_numeric(series, errors="coerce")
    if nums.notna().all():
        require(np.isfinite(nums).all(), "nonfinite timestamp")
        # Explicit supported numeric units; reject mixed units instead of repairing silently.
        seconds = nums.between(1e9, 1e10, inclusive="left").all()
        millis = nums.between(1e12, 1e13, inclusive="left").all()
        require(seconds or millis, "unsupported or mixed timestamp units")
        parsed = pd.to_datetime(nums, unit="s" if seconds else "ms", utc=True, errors="raise")
    else:
        require(nums.isna().all(), "mixed numeric and string timestamps")
        parsed = pd.to_datetime(series, utc=True, errors="raise")
    require(not parsed.isna().any(), "invalid timestamp")
    return parsed.to_numpy(dtype="datetime64[ms]").astype(np.int64)


def keyed_frame(frame, name):
    require({"anchor_t", "symbol"} <= set(frame.columns), f"{name}: missing keys")
    require(not frame[["anchor_t", "symbol"]].isna().any().any(), f"{name}: missing key")
    frame = frame.copy()
    frame["anchor_t"] = timestamp_ms(frame["anchor_t"])
    frame["symbol"] = frame["symbol"].astype(str)
    require(frame["symbol"].str.strip().ne("").all(), f"{name}: blank symbol")
    require(not frame.duplicated(["anchor_t", "symbol"]).any(), f"{name}: duplicate keys")
    return frame.sort_values(["anchor_t", "symbol"], kind="stable").reset_index(drop=True)


def registry_columns(registry, factors, expected_count=54):
    require({"enabled", "source_column"} <= set(registry.columns), "invalid gene registry")
    flags = registry["enabled"].astype(str).str.lower()
    require(flags.isin(["true", "false", "1", "0"]).all(), "invalid enabled flag")
    cols = registry.loc[flags.isin(["true", "1"]), "source_column"].tolist()
    require(len(cols) == expected_count and len(set(cols)) == len(cols), "registry count/uniqueness mismatch")
    for col in cols:
        require(isinstance(col, str) and col not in METADATA and not FORBIDDEN.search(col),
                f"forbidden gene: {col}")
        require(col in factors and pd.api.types.is_numeric_dtype(factors[col]), f"missing/non-numeric gene: {col}")
    require({"atr14_1h_pct", "median_daily_quotevol_7d"} <= set(cols), "missing ATR/liquidity genes")
    require(set(factors.columns) <= set(cols) | METADATA, "unregistered factor columns")
    return cols


def partition_masks(times, partitions, embargo_hours=48):
    masks, windows = {}, {}
    covered = np.zeros(len(times), dtype=bool)
    for name, (start, end) in partitions.items():
        a, b = int(pd.Timestamp(start).timestamp()*1000), int(pd.Timestamp(end).timestamp()*1000)
        require(a < b and b-a > embargo_hours*3600000, "invalid partition")
        raw = (times >= a) & (times < b)
        require(not np.any(covered & raw), "overlapping partitions")
        covered |= raw
        # Genome-independent: even its maximum possible exit must precede the next partition.
        masks[name] = raw & (times + embargo_hours*3600000 < b)
        require(masks[name].any(), f"empty partition after purge: {name}")
        windows[name] = (a, b)
    require(covered.all(), "rows outside locked development partitions (gap/Final forbidden)")
    return masks, windows


def calendar_risk(times, values, start, end):
    """Realized cashflow DD; simultaneous exits net together. Not mark-to-market DD."""
    require(len(times) == len(values) and len(times) > 0, "empty/mismatched cashflows")
    require(np.isfinite(values).all(), "nonfinite cashflow")
    require(((times >= start) & (times < end)).all(), "cashflow crosses partition")
    order = np.argsort(times, kind="stable")
    t, v = np.asarray(times)[order], np.asarray(values, dtype=float)[order]
    starts = np.r_[0, np.flatnonzero(t[1:] != t[:-1])+1]
    equity = np.r_[0., np.cumsum(np.add.reduceat(v, starts))]
    dd = float(np.max(np.maximum.accumulate(equity)-equity))
    first = pd.Timestamp(start, unit="ms", tz="UTC").normalize().replace(day=1)
    last = pd.Timestamp(end-1, unit="ms", tz="UTC").normalize().replace(day=1)
    calendar = pd.date_range(first, last, freq="MS")
    months = pd.to_datetime(t, unit="ms", utc=True)
    codes = months.year*12 + months.month
    pnl = {int(code): 0. for code in calendar.year*12 + calendar.month}
    for code, value in zip(codes, v):
        pnl[int(code)] += float(value)
    positive = sum(value > 0 for value in pnl.values())/len(pnl)
    return dd, positive
