import copy
import json
import math
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts import run_v15_retired_final_stress_v1 as s


class StressTests(unittest.TestCase):
    def seq(self, high=101, low=99, close=100):
        return [(i * s.old.STEP_MS, 100., high, low, close) for i in range(12)]

    def test_adverse_first(self):
        r, d, why = s.simulate(self.seq(104, 96), .01, 3., 3., lambda d: 0.)
        self.assertAlmostEqual(r, -1 - .002 / .03)
        self.assertEqual((d, why), (1, 'valid'))

    def test_candidate_specific_tp(self):
        r, d, why = s.simulate(self.seq(100.5, 96, 97), .01, 2., 3., lambda d: .0001)
        self.assertAlmostEqual(r, 1.5 - .002 / .02 + .0001 / .02)
        self.assertEqual(d, 1)

    def test_funding_at_actual_exit(self):
        seen = []
        def f(d):
            seen.append(d)
            return .0002
        r, d, _ = s.simulate(self.seq(close=100.5), .01, 3., 3., f)
        self.assertEqual(seen, [12])
        self.assertAlmostEqual(r, -.005 / .03 - .002 / .03 + .0002 / .03)

    def test_missing_funding_fails_closed(self):
        r, d, why = s.simulate(self.seq(), .01, 2., 3., lambda d: math.nan)
        self.assertTrue(math.isnan(r)); self.assertEqual(d, 0)
        self.assertEqual(why, 'missing_funding_coverage')

    def test_invalid_atr_ohlc_path(self):
        for atr in [0., -1., math.nan, math.inf]:
            self.assertTrue(math.isnan(s.simulate(self.seq(), atr, 2., 3., lambda d: 0)[0]))
        self.assertTrue(math.isnan(s.simulate(self.seq()[:11], .01, 2., 3., lambda d: 0)[0]))
        self.assertTrue(math.isnan(s.simulate(self.seq(90, 99), .01, 2., 3., lambda d: 0)[0]))

    def test_url_encoding(self):
        url=s.old.kline15_url('币安人生USDT', '2026-03-12')
        result=s.bounded_url(url)
        self.assertNotIn('币', result)
        self.assertIn('%', result)

    def test_fresh_final_network_boundary(self):
        for key in ['2026-03', '2026-03-13', '2026-09-01', '2025-08']:
            with self.assertRaises(AssertionError):
                s.bounded_url(s.old.kline15_url('BTCUSDT', key))
        with self.assertRaises(AssertionError):
            s.bounded_url('https://example.com/data-2025-09.zip')

    def test_gate_boundary_no_lcb_reinterpretation(self):
        spec=json.loads(Path('research_specs/v15_retired_final_stress_v1.json').read_text())
        m=dict(n=100,effective_anchor_count=60,expectancy_r=.03,profit_factor=1.10,
               max_drawdown_r=20.,positive_month_fraction=.55,max_symbol_trade_share=.20,
               noise_gene_count=0,lcb_expectancy_r=-1.)
        self.assertTrue(s.old.gate(m,spec['stress_gate']))
        for key,bad in [('n',99),('effective_anchor_count',59),('expectancy_r',.029),
                        ('profit_factor',1.099),('max_drawdown_r',20.01),
                        ('positive_month_fraction',.549),('max_symbol_trade_share',.201),('noise_gene_count',1)]:
            mm=dict(m);mm[key]=bad
            self.assertFalse(s.old.gate(mm,spec['stress_gate']))

    def test_manifest_and_duplicates(self):
        spec=json.loads(Path('research_specs/v15_retired_final_stress_v1.json').read_text())
        worlds=json.loads(Path('stage1/final/worlds.json').read_text())
        self.assertEqual(len(s.verify_candidates(spec,worlds)),3)
        changed=copy.deepcopy(spec);changed['candidates'][0]['genome']['stop_atr']=2.
        with self.assertRaises(AssertionError):s.verify_candidates(changed,worlds)
        changed=copy.deepcopy(worlds);changed[-1]=changed[0]
        with self.assertRaises(AssertionError):s.verify_candidates(spec,changed)


if __name__ == '__main__':
    unittest.main()
