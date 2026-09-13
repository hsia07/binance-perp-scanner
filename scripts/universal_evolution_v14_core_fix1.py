#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

import universal_evolution_v14_core as base

wd = base.wd


class Env(base.Env):
    """Implementation-only loader fix for causal-factor/path return-name collisions.

    The frozen factor panel contains causal trailing-return genes such as ret_1h,
    while the future path substrate also contains future outcome columns named
    ret_1h, ret_6h, etc.  Pandas' default merge suffixing hid the causal factor
    columns from the original loader.  Rename only the path-side future-return
    columns before merge; gene semantics, preregistered search space, gates,
    path values, and all time partitions remain unchanged.
    """

    def _load(self):
        reg = pd.read_csv('genes/gene_registry.csv')
        enabled = reg['enabled'].astype(str).str.lower().isin(['true', '1'])
        self.cols = reg.loc[enabled, 'source_column'].astype(str).tolist()
        assert len(self.cols) == 54

        f = pd.read_csv(
            'factor/oi_positioning_factor_panel.csv.gz',
            usecols=['anchor_t', 'symbol'] + self.cols,
        )
        ps = sorted(Path('path').glob('path_shard_*.csv.gz'))
        assert len(ps) == 4
        p = pd.concat([pd.read_csv(x) for x in ps], ignore_index=True)
        assert len(f) == len(p) == int(self.spec['locked_inputs']['rows_expected'])

        future_ret_cols = [f"ret_{h}h" for h in self.spec['genome']['maximum_hold_hours']]
        overlap = (set(f.columns) & set(p.columns)) - {'anchor_t', 'symbol'}
        unexpected = overlap - set(future_ret_cols)
        assert not unexpected, f'unexpected factor/path column collision: {sorted(unexpected)}'
        path_ret_name = {c: f'path_future_{c}' for c in future_ret_cols if c in p.columns}
        p = p.rename(columns=path_ret_name)
        assert not ((set(f.columns) & set(p.columns)) - {'anchor_t', 'symbol'})

        d = f.merge(p, on=['anchor_t', 'symbol'], validate='one_to_one', sort=False)
        d.sort_values(['anchor_t', 'symbol'], kind='mergesort', inplace=True)
        d.reset_index(drop=True, inplace=True)

        self.d = d
        self.n = len(d)
        self.t = d.anchor_t.to_numpy(np.int64)
        self.syms = d.symbol.astype(str).to_numpy()
        names = sorted(set(self.syms))
        sm = {s: i for i, s in enumerate(names)}
        self.symnames = names
        self.sym = np.fromiter((sm[s] for s in self.syms), dtype=np.int32, count=self.n)
        self.raw = {
            c: pd.to_numeric(d[c], errors='coerce').to_numpy(np.float32)
            for c in self.cols
        }

        tp = self.spec['time_partitions_utc']
        self.part = {}
        for k, key in [
            ('train', 'evolution_train'),
            ('selection', 'frozen_selection'),
            ('validation', 'frozen_validation'),
        ]:
            a, b = map(base.ms, tp[key])
            self.part[k] = (self.t >= a) & (self.t < b)
        assert not np.any(self.t >= base.ms(tp['final_holdout_start']))

        self.full = (
            pd.to_numeric(d.full_48h_path_available, errors='coerce')
            .fillna(0)
            .to_numpy(np.int8)
            == 1
        )
        self.atr = self.raw['atr14_1h_pct']
        self.valid = self.full & np.isfinite(self.atr) & (self.atr > 0)
        self.liq = self.raw['median_daily_quotevol_7d']
        tm = pd.to_datetime(self.t, unit='ms', utc=True)
        self.month = tm.year.to_numpy(np.int32) * 12 + tm.month.to_numpy(np.int32)
        self.acode, _ = pd.factorize(self.t, sort=True)
        self.acode = self.acode.astype(np.int32)
        self.order = np.lexsort(
            (
                self.sym,
                -np.nan_to_num(self.liq.astype(np.float64), nan=-np.inf),
                self.t,
            )
        ).astype(np.int64)
        self.porder = {k: self.order[v[self.order]] for k, v in self.part.items()}

        self.path = {}
        for h in self.spec['genome']['maximum_hold_hours']:
            src = f'path_future_ret_{h}h'
            self.path[f'ret_{h}h'] = pd.to_numeric(d[src], errors='coerce').to_numpy(np.float32)
        for m in self.spec['genome']['stop_atr_multiples']:
            tag = str(float(m)).replace('.', 'p')
            for s in ('up', 'down'):
                c = f'{s}_{tag}atr_first_bar'
                self.path[c] = pd.to_numeric(d[c], errors='coerce').to_numpy(np.float32)
