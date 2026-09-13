#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

import universal_evolution_v14_core as base
from universal_evolution_v14_core_fix1 import Env as FixedEnv

wd = base.wd


class Env(FixedEnv):
    """Frozen v14 search environment with realized funding in every outcome.

    The factor genes, Path substrate, grammar, gates, search budget and execution
    constraints are unchanged from v1. The only intentional research change is that
    the separately preregistered/frozen funding cashflow substrate is included in
    train, frozen selection and frozen validation outcomes from generation 1.
    """

    FUNDING_PATH = Path('funding/funding_cashflow_substrate.csv.gz')

    def _load(self):
        super()._load()

        f = pd.read_csv(self.FUNDING_PATH)
        assert len(f) == self.n == int(self.spec['locked_inputs']['rows_expected'])
        assert not f.duplicated(['anchor_t', 'symbol']).any()
        f.sort_values(['anchor_t', 'symbol'], kind='mergesort', inplace=True)
        f.reset_index(drop=True, inplace=True)

        assert np.array_equal(pd.to_numeric(f.anchor_t, errors='raise').to_numpy(np.int64), self.t)
        assert np.array_equal(f.symbol.astype(str).to_numpy(), self.syms)

        endpoint_cols = [c for c in f.columns if c.startswith('funding_rate_sum_')]
        assert len(endpoint_cols) == 16, endpoint_cols
        self.funding = {
            c: pd.to_numeric(f[c], errors='coerce').to_numpy(np.float64)
            for c in endpoint_cols
        }

    @staticmethod
    def _tag(x: float) -> str:
        return str(float(x)).replace('.', 'p')

    def outcome(self, g, cost=None):
        cost = float(self.spec['outcome_decoder']['fitness_cost_scenario'] if cost is None else cost)
        key = ('funding_v2', g['side'], float(g['stop_atr']), float(g['tp_atr']), int(g['hold_h']), cost)
        if key in self.outcomes:
            z = self.outcomes.pop(key)
            self.outcomes[key] = z
            return z

        side = g['side']
        sl = float(g['stop_atr'])
        tp = float(g['tp_atr'])
        h = int(g['hold_h'])
        hb = h * 4
        st = self._tag(sl)
        tt = self._tag(tp)

        if side == 'long':
            sb = self.path[f'down_{st}atr_first_bar']
            tb = self.path[f'up_{tt}atr_first_bar']
            stop_f = self.funding[f'funding_rate_sum_down_{st}atr_first_hit']
            take_f = self.funding[f'funding_rate_sum_up_{tt}atr_first_hit']
            funding_sign = -1.0
            price_sign = 1.0
        else:
            sb = self.path[f'up_{st}atr_first_bar']
            tb = self.path[f'down_{tt}atr_first_bar']
            stop_f = self.funding[f'funding_rate_sum_up_{st}atr_first_hit']
            take_f = self.funding[f'funding_rate_sum_down_{tt}atr_first_hit']
            funding_sign = 1.0
            price_sign = -1.0

        sh = np.isfinite(sb) & (sb <= hb)
        th = np.isfinite(tb) & (tb <= hb)
        adverse = sh & (~th | (sb <= tb))
        profit = th & (~sh | (tb < sb))

        den = sl * self.atr.astype(np.float64)
        ret = self.path[f'ret_{h}h'].astype(np.float64)
        r = price_sign * ret / den - cost / den
        r[adverse] = -1.0 - cost / den[adverse]
        r[profit] = tp / sl - cost / den[profit]

        fund = self.funding[f'funding_rate_sum_hold_{h}h'].copy()
        fund[adverse] = stop_f[adverse]
        fund[profit] = take_f[profit]
        r += funding_sign * fund / den

        ok = self.valid & np.isfinite(r) & np.isfinite(den) & (den > 0) & np.isfinite(fund)
        r[~ok] = np.nan

        dur = np.full(self.n, hb, np.int16)
        dur[adverse] = sb[adverse].astype(np.int16)
        dur[profit] = tb[profit].astype(np.int16)
        dur[~ok] = 0

        z = (r.astype(np.float32), dur)
        self.outcomes[key] = z
        while len(self.outcomes) > 64:
            self.outcomes.popitem(last=False)
        return z
