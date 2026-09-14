#!/usr/bin/env python3
"""Locked v17 Development view: trade USDT-quoted symbols only.

The source substrate hashes and raw row count remain the v15 locked inputs.
This adapter filters all three one-to-one tables *before* building the gene
arrays, universe ranks/order, outcome vectors, and null mappings.  It does not
modify the v15 source or open Final.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from run_universal_factor_zoo_v15_stage1_fix1 import V15Env, ms
from v15_integrity_fix1 import keyed_frame, registry_columns, partition_masks, require, timestamp_ms


def usdt_only(frame: pd.DataFrame) -> pd.DataFrame:
    require("symbol" in frame, "symbol column missing")
    return frame.loc[frame.symbol.str.endswith("USDT")].reset_index(drop=True)


class V17USDTEnv(V15Env):
    def outcome(self, genome, cost=None):
        # Zero/NaN ATR rows are rejected by the inherited validity mask.  Keep
        # their intermediate divisions from flooding long-run stderr.
        with np.errstate(divide="ignore", invalid="ignore"):
            return super().outcome(genome, cost)

    def _load(self):
        def table(name, label):
            frame = keyed_frame(pd.read_csv(self.root / name, low_memory=False), label)
            require(len(frame) == self.repair["expected_rows"], f"{label}: locked raw row count")
            return usdt_only(frame)

        f = table("causal_factor_panel.csv.gz", "factor")
        p = table("path_outcome_substrate.csv.gz", "path")
        c = table("funding_cashflow_substrate.csv.gz", "funding")
        require(len(f) == len(p) == len(c) and len(f) > 0, "USDT row count mismatch")
        keys = ["anchor_t", "symbol"]
        require(f[keys].equals(p[keys]) and f[keys].equals(c[keys]), "USDT key coverage mismatch")
        require(f.symbol.str.endswith("USDT").all(), "non-USDT symbol reached v17")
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
                          "input_rows": self.n, "non_usdt_rows_excluded": self.repair["expected_rows"] - self.n,
                          "symbol_count": len(names), "gene_count": len(self.cols),
                          "eligible_partition_rows": {k: int(v.sum()) for k, v in self.part.items()},
                          "purged_rows": int(self.n - sum(v.sum() for v in self.part.values()))}
