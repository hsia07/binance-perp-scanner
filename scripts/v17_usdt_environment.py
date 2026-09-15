#!/usr/bin/env python3
"""Locked v17 Development view: trade eligible USDT-quoted symbols only.

The source substrate hashes and raw row count remain the v15 locked inputs.
This adapter filters all three one-to-one tables *before* building the gene
arrays, universe ranks/order, outcome vectors, and null mappings.  It does not
modify the v15 source or open Final.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from run_universal_factor_zoo_v15_stage1_fix1 import V15Env, ms
from v15_integrity_fix1 import keyed_frame, registry_columns, partition_masks, require, timestamp_ms


# Dollar-pegged base assets have near-zero ATR against USDT.  Expressing fixed
# trading costs in ATR risk units then produces economically meaningless
# double-digit R outcomes.  USTC is deliberately absent: it was already
# de-pegged and volatile throughout this Development substrate.
PEGGED_BASE_ASSETS = frozenset({
    "USDC", "BUSD", "FDUSD", "TUSD", "USDP", "DAI", "USDE", "USD1", "PYUSD",
})
VECTOR_CACHE_DIRECTORY = ".v17_vector_cache_v2"


def usdt_only(frame: pd.DataFrame) -> pd.DataFrame:
    require("symbol" in frame, "symbol column missing")
    symbols = frame.symbol.astype(str)
    quoted = symbols.str.endswith("USDT")
    bases = symbols.str[:-4]
    return frame.loc[quoted & ~bases.isin(PEGGED_BASE_ASSETS)].reset_index(drop=True)


class V17USDTEnv(V15Env):
    VECTOR_CACHE_LIMIT = 64
    MASK_CACHE_LIMIT = 128
    OUTCOME_CACHE_LIMIT = 24

    def __init__(self, *args, **kwargs):
        data_root = Path(args[2] if len(args) > 2 else kwargs["root"])
        self._vector_cache_dir = data_root / VECTOR_CACHE_DIRECTORY
        self._vector_matrix = None
        self._vector_index = {}
        super().__init__(*args, **kwargs)
        manifest_path = self._vector_cache_dir / "manifest.json"
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            templates = list(self.unary) + [
                f"N|{i}" for i in range(int(self.spec["template_semantics"]
                                            ["synthetic_noise_controls"]["count"]))]
            require(manifest.get("schema") == 1, "invalid vector cache schema")
            require(manifest.get("rows") == self.n, "vector cache row mismatch")
            require(manifest.get("templates") == templates, "vector cache template mismatch")
            matrix_path = self._vector_cache_dir / manifest["matrix_file"]
            require(matrix_path.is_file(), "vector cache matrix missing")
            matrix = np.load(matrix_path, mmap_mode="r")
            require(matrix.dtype == np.float32 and matrix.shape == (len(templates), self.n),
                    "vector cache matrix shape or dtype mismatch")
            self._vector_matrix = matrix
            self._vector_index = {name: index for index, name in enumerate(templates)}
            self.num.clear()

    def vec(self, template_id):
        if template_id in self._vector_index:
            return self._vector_matrix[self._vector_index[template_id]]
        # The inherited v15 cache is unbounded (up to hundreds of 752,993-row
        # vectors).  LRU eviction changes recomputation only, never values.
        if template_id in self.num:
            value = self.num.pop(template_id)
            self.num[template_id] = value
            return value
        value = super().vec(template_id)
        while len(self.num) > self.VECTOR_CACHE_LIMIT:
            self.num.popitem(last=False)
        return value

    def vector_cache_identity(self):
        manifest_path = self._vector_cache_dir / "manifest.json"
        if not manifest_path.exists():
            return None
        raw = manifest_path.read_bytes()
        return hashlib.sha256(raw).hexdigest()

    def cmask(self, clause):
        value = super().cmask(clause)
        while len(self.masks) > self.MASK_CACHE_LIMIT:
            self.masks.popitem(last=False)
        return value

    def outcome(self, genome, cost=None):
        # Zero/NaN ATR rows are rejected by the inherited validity mask.  Keep
        # their intermediate divisions from flooding long-run stderr.
        with np.errstate(divide="ignore", invalid="ignore"):
            value = super().outcome(genome, cost)
        actual_cost = float(self.spec["outcome_decoder"]["fitness_cost_scenario"]
                            if cost is None else cost)
        key = ("v15", genome["side"], float(genome["stop_atr"]),
               float(genome["tp_atr"]), int(genome["hold_h"]), actual_cost)
        if key in self.outcomes:
            cached = self.outcomes.pop(key)
            self.outcomes[key] = cached
        while len(self.outcomes) > self.OUTCOME_CACHE_LIMIT:
            self.outcomes.popitem(last=False)
        return value

    def _load(self):
        exclusion_counts = {}

        def table(name, label):
            frame = keyed_frame(pd.read_csv(self.root / name, low_memory=False), label)
            require(len(frame) == self.repair["expected_rows"], f"{label}: locked raw row count")
            if label == "factor":
                symbols = frame.symbol.astype(str)
                quoted = symbols.str.endswith("USDT")
                exclusion_counts["non_usdt"] = int((~quoted).sum())
                exclusion_counts["pegged_base"] = int(
                    (quoted & symbols.str[:-4].isin(PEGGED_BASE_ASSETS)).sum())
            return usdt_only(frame)

        f = table("causal_factor_panel.csv.gz", "factor")
        p = table("path_outcome_substrate.csv.gz", "path")
        c = table("funding_cashflow_substrate.csv.gz", "funding")
        require(len(f) == len(p) == len(c) and len(f) > 0, "USDT row count mismatch")
        keys = ["anchor_t", "symbol"]
        require(f[keys].equals(p[keys]) and f[keys].equals(c[keys]), "USDT key coverage mismatch")
        require(f.symbol.str.endswith("USDT").all(), "non-USDT symbol reached v17")
        require(not f.symbol.str[:-4].isin(PEGGED_BASE_ASSETS).any(),
                "pegged base asset reached v17")
        for frame in (f, p, c):
            numeric = frame.select_dtypes(include="number")
            require(not np.isinf(numeric.to_numpy(dtype=np.float64)).any(), "infinite input value")
        for name in ("input_time_min", "input_time_max"):
            if name in f:
                require((timestamp_ms(f[name]) <= f.anchor_t.to_numpy(np.int64)).all(), "future feature timestamp")
        reg = pd.read_csv(self.root / "gene_registry.csv")
        self.cols = registry_columns(reg, f, self.repair["expected_gene_count"])
        self.n = len(f)
        self.t = f.anchor_t.to_numpy(np.int64)
        # Keep only compact search arrays after validation.  Retaining the full
        # float64 dataframe (and a second object-string symbol array) costs
        # several GB of committed memory in every persistent worker.
        symbols = f.symbol.to_numpy()
        names = sorted(set(symbols)); sm = {s: i for i, s in enumerate(names)}
        self.symnames = names
        self.sym = np.fromiter((sm[s] for s in symbols), dtype=np.int32, count=self.n)
        self.raw = {x: pd.to_numeric(f[x], errors="raise").to_numpy(np.float32) for x in self.cols}
        tp = self.spec["time_partitions_utc"]
        windows = {k: tp[key] for k, key in (("train", "evolution_train"),
                                              ("selection", "frozen_selection"),
                                              ("validation", "frozen_validation"))}
        self.part, self.partition_windows = partition_masks(self.t, windows, self.repair["partition_purge_hours"])
        require(not np.any(self.t >= ms(tp["final_holdout_start"])), "Final rows forbidden")
        flags = pd.to_numeric(p["full_48h_path_available"], errors="raise")
        require(flags.isin([0, 1]).all(), "invalid full path flag")
        self.full = flags.to_numpy() == 1
        self.atr = self.raw["atr14_1h_pct"]
        self.valid = self.full & np.isfinite(self.atr) & (self.atr > 0)
        self.liq = self.raw["median_daily_quotevol_7d"]
        require(np.isfinite(self.liq).all() and (self.liq >= 0).all(), "invalid liquidity ordering")
        tm = pd.to_datetime(self.t, unit="ms", utc=True)
        self.month = tm.year.to_numpy(np.int32) * 12 + tm.month.to_numpy(np.int32)
        self.acode, _ = pd.factorize(self.t, sort=True)
        self.acode = self.acode.astype(np.int32)
        self.order = np.lexsort((self.sym, -self.liq.astype(np.float64), self.t)).astype(np.int64)
        self.porder = {k: self.order[v[self.order]] for k, v in self.part.items()}
        for k, v in self.part.items():
            require(np.any(v & self.valid), f"no usable paths in {k}")
        self.path = {}
        for h in self.spec["genome"]["maximum_hold_hours"]:
            self.path[f"ret_{h}h"] = pd.to_numeric(p[f"ret_{h}h"], errors="raise").to_numpy(np.float32)
        for multiple in self.spec["genome"]["stop_atr_multiples"]:
            for side in ("up", "down"):
                name = f"{side}_{str(float(multiple)).replace('.', 'p')}atr_first_bar"
                bars = pd.to_numeric(p[name], errors="raise").to_numpy(np.float32)
                finite = bars[np.isfinite(bars)]
                require(((finite >= 1) & (finite <= 192) & (finite == np.floor(finite))).all(), "invalid barrier endpoint")
                self.path[name] = bars
        self.funding = {x: pd.to_numeric(c[x], errors="raise").to_numpy(np.float32)
                        for x in c.columns if x.startswith("funding_rate_sum_")}
        self.integrity = {"raw_input_rows": self.repair["expected_rows"],
                          "input_rows": self.n, "non_usdt_rows_excluded": exclusion_counts["non_usdt"],
                          "pegged_base_rows_excluded": exclusion_counts["pegged_base"],
                          "pegged_base_assets": sorted(PEGGED_BASE_ASSETS),
                          "symbol_count": len(names), "gene_count": len(self.cols),
                          "eligible_partition_rows": {k: int(v.sum()) for k, v in self.part.items()},
                          "purged_rows": int(self.n - sum(v.sum() for v in self.part.values()))}
