import copy
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import universal_evolution_v15_core_fix1 as core
import universal_evolution_v14_core as legacy
from run_universal_factor_zoo_v15_stage1_fix1 import V15Env
from v15_integrity_fix1 import (METADATA, INPUT_FILES, timestamp_ms, registry_columns,
    partition_masks, keyed_frame, calendar_risk, verify_manifest, sha256)
from aggregate_v15_stage1_fix1 import aggregate, median_score


def ms(text):
    return int(pd.Timestamp(text).timestamp()*1000)


class IntegrityTests(unittest.TestCase):
    def test_checked_in_repair_lock(self):
        repair=json.loads((ROOT/"research_specs/universal_factor_zoo_v15_engine_integrity_fix1.json").read_text())
        self.assertFalse(repair["search_authorized"])
        self.assertIsNone(repair["input_manifest_sha256"])
        for path,digest in repair["source_sha256"].items():
            with self.subTest(path=path): self.assertEqual(sha256(ROOT/path),digest)

    def test_all_winners_drawdown_regression(self):
        self.assertEqual(legacy.maxdd(np.array([1.,1.])), -1.)
        self.assertEqual(core.maxdd(np.array([1.,1.])), 0.)

    def test_drawdown_cases(self):
        for values,expected in (([],0),([0,0],0),([-2,1,-3],4),([2,-3,1],3)):
            with self.subTest(values=values):
                self.assertEqual(core.maxdd(np.array(values)),expected)

    def test_no_trade_months_stay_in_denominator(self):
        t=np.array([ms("2025-01-03T00:00:00Z")])
        dd,pos=calendar_risk(t,np.array([1.]),ms("2025-01-01T00:00Z"),ms("2025-07-01T00:00Z"))
        self.assertEqual(dd,0); self.assertEqual(pos,1/6)

    def test_exit_order_not_entry_order(self):
        t=np.array([ms("2025-01-04T00:00Z"),ms("2025-01-02T00:00Z"),ms("2025-01-03T00:00Z")])
        dd,_=calendar_risk(t,np.array([-2.,1.,-2.]),ms("2025-01-01T00:00Z"),ms("2025-02-01T00:00Z"))
        self.assertEqual(dd,4.)  # Entry-order DD would be 3R.

    def test_simultaneous_exits_netted(self):
        t=np.array([ms("2025-01-03T00:00Z")]*2)
        dd,_=calendar_risk(t,np.array([-2.,2.]),ms("2025-01-01T00:00Z"),ms("2025-02-01T00:00Z"))
        self.assertEqual(dd,0.)

    def test_cashflow_boundary_rejected(self):
        with self.assertRaisesRegex(ValueError,"crosses"):
            calendar_risk(np.array([10]),np.array([1.]),0,10)

    def test_timestamp_units_and_resolution(self):
        expected=np.array([1694563200000,1694584800000])
        inputs=[pd.Series(expected),pd.Series(expected//1000),
                pd.Series(pd.to_datetime(expected,unit="ms",utc=True).as_unit("us")),
                pd.Series(pd.to_datetime(expected,unit="ms",utc=True).as_unit("ns")),
                pd.Series(["2023-09-13T00:00:00Z","2023-09-13T06:00:00Z"])]
        for values in inputs:
            with self.subTest(dtype=str(values.dtype)):
                np.testing.assert_array_equal(timestamp_ms(values),expected)

    def test_bad_timestamps_fail_closed(self):
        for values in ([],[None],[1694563200,1694563200000],[1694563200000000],["2023-09-13",1694563200]):
            with self.subTest(values=values),self.assertRaises(ValueError):
                timestamp_ms(pd.Series(values))

    def test_duplicate_keys_after_unit_normalization(self):
        frame=pd.DataFrame({"anchor_t":[1694563200]*2,"symbol":["A","A"]})
        with self.assertRaisesRegex(ValueError,"duplicate"):
            keyed_frame(frame,"factor")

    def test_registry_rejects_metadata_even_if_enabled(self):
        for field in METADATA | {"future_return", "path_ret_1h", "funding_coverage"}:
            if field in ("anchor_t","symbol"): continue
            factors=pd.DataFrame({"atr14_1h_pct":[1.],"median_daily_quotevol_7d":[1.],field:[1.]})
            registry=pd.DataFrame({"enabled":[True]*3,"source_column":list(factors)})
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,"forbidden"):
                registry_columns(registry,factors,3)

    def test_registry_ignores_metadata_not_in_whitelist(self):
        f=pd.DataFrame({"atr14_1h_pct":[1.],"median_daily_quotevol_7d":[1.],"funding_basis_available":[1]})
        r=pd.DataFrame({"enabled":[True,True],"source_column":list(f)[:2]})
        self.assertEqual(registry_columns(r,f,2),list(f)[:2])

    def test_registry_unknown_column_rejected(self):
        f=pd.DataFrame({"atr14_1h_pct":[1.],"median_daily_quotevol_7d":[1.],"new_alpha":[1.]})
        r=pd.DataFrame({"enabled":[True,True],"source_column":list(f)[:2]})
        with self.assertRaisesRegex(ValueError,"unregistered"):
            registry_columns(r,f,2)

    def test_purge_boundary_and_no_outcome_dependent_selection(self):
        end=ms("2025-03-01T00:00Z")
        times=np.array([end-49*3600000,end-48*3600000,end-6*3600000])
        masks,_=partition_masks(times,{"train":["2025-02-01T00:00Z","2025-03-01T00:00Z"]})
        self.assertEqual(masks["train"].tolist(),[True,False,False])

    def test_empty_partition_rejected(self):
        with self.assertRaisesRegex(ValueError,"empty partition"):
            partition_masks(np.array([ms("2025-02-28T00:00Z")]),{"train":["2025-02-01T00:00Z","2025-03-01T00:00Z"]})

    def test_gap_final_and_overlap_rejected(self):
        windows={"train":["2025-01-01T00:00Z","2025-02-01T00:00Z"]}
        for extra in ("2025-03-01T00:00Z","2026-09-14T00:00Z"):
            with self.subTest(extra=extra),self.assertRaisesRegex(ValueError,"outside"):
                partition_masks(np.array([ms("2025-01-03T00:00Z"),ms(extra)]),windows)
        with self.assertRaisesRegex(ValueError,"overlapping"):
            partition_masks(np.array([ms("2025-01-03T00:00Z")]),{**windows,"selection":windows["train"]})

    def test_pending_manifest_blocks_search(self):
        with self.assertRaisesRegex(ValueError,"BLOCKED"):
            verify_manifest("nonexistent","nonexistent",None)


class CountingMixin:
    def __init__(self):
        self.calls=0; self.serial=0; self.seen=set()
        self.spec={"evolution":{"islands":2,"population_per_island":6,"generations":2,
            "elite_fraction_per_island":.5,"migration_every_generations":1,
            "crossover_probability":0.,"evaluations_per_world":24}}
    def random_g(self,rng):
        self.serial+=1
        return {"clauses":[],"id":self.serial}
    def mutate(self,g,rng): return self.random_g(rng)
    def fast(self,g,*args):
        self.calls+=1; self.seen.add(core.sig(g))
        return {"score":0.,"phenotype_hash":str(g["id"])}
    def prank(self,items): return [0]*len(items)
    def finalize(self,hall,mp,typ,idx,seed,fam,budget):
        return {"budget":budget,"actual":self.calls,"unique":len(self.seen)}


class Counted(CountingMixin,core.Env): pass
class LegacyCounted(CountingMixin,legacy.Env): pass


class ComputeTests(unittest.TestCase):
    def test_legacy_count_mismatch_reproduced(self):
        result=LegacyCounted().evolve(0,150001)
        self.assertLess(result["actual"],result["budget"])
    def test_every_evolution_slot_is_rescored(self):
        result=Counted().evolve(0,150001)
        self.assertEqual(result["actual"],24)
        self.assertEqual(result["actual"],result["budget"])
        self.assertLess(result["unique"],result["actual"])
    def test_random_and_evolution_metric_call_parity(self):
        self.assertEqual(Counted().random_world(0,200001)["actual"],Counted().evolve(0,150001)["actual"])
    def test_deterministic_repeat(self):
        self.assertEqual(Counted().evolve(0,150001),Counted().evolve(0,150001))


def parts_fixture():
    parts=[]
    for mode in ("real","random","null"):
        size=10 if mode=="null" else 4
        for group in range(4 if mode=="null" else 2):
            worlds=[]
            for idx in range(group*size,(group+1)*size):
                worlds.append({"world_type":mode,"run_idx":idx,
                    "seed":150001+idx+{"real":0,"random":50000,"null":100000}[mode],
                    "null_family":("symbolwise_circular_outcome_shift" if idx<20 else "within_month_outcome_permutation") if mode=="null" else None,
                    "evaluation_budget":1536,"actual_train_metric_calls":1536,"unique_train_genomes":900,
                    "best_validation_score":1. if mode=="real" else 0.,"validation_pass_count":int(mode=="real")})
            parts.append({"engine_revision":"v15-engine-integrity-fix1","status":"PASS","final_holdout_read":False,
                "funding_cashflow_in_outcome":True,"mode":mode,"group":group,"worlds":worlds,
                "repair_spec_sha256":"a"*64,"input_manifest_sha256":"b"*64})
    return parts


class AggregateTests(unittest.TestCase):
    def test_valid_parts_stay_diagnostic(self):
        result=aggregate(parts_fixture())
        self.assertTrue(result["continue_to_200_plus_nulls"])
        self.assertFalse(result["certified_edge"])
    def test_missing_world_scores_not_dropped(self):
        self.assertEqual(median_score([{"best_validation_score":None},{"best_validation_score":1.}]),-math.inf)
    def test_all_no_candidate_worlds_do_not_pass(self):
        parts=parts_fixture()
        for p in parts:
            for w in p["worlds"]: w.update(best_validation_score=None,validation_pass_count=0)
        self.assertFalse(aggregate(parts)["continue_to_200_plus_nulls"])
    def test_duplicate_group(self):
        p=parts_fixture(); p[-1]=copy.deepcopy(p[-2])
        with self.assertRaisesRegex(ValueError,"duplicate"): aggregate(p)
    def test_duplicate_world(self):
        p=parts_fixture(); p[0]["worlds"][1]=copy.deepcopy(p[0]["worlds"][0])
        with self.assertRaisesRegex(ValueError,"duplicate"): aggregate(p)
    def test_mixed_hashes(self):
        p=parts_fixture(); p[0]["input_manifest_sha256"]="c"*64
        with self.assertRaisesRegex(ValueError,"mixed"): aggregate(p)
    def test_invalid_world_fields(self):
        for field,value in (("seed",0),("actual_train_metric_calls",1),("best_validation_score",float("nan")),("null_family","bad")):
            p=parts_fixture(); p[0]["worlds"][0][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError): aggregate(p)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        times=["2023-09-15T00:00Z","2023-09-16T00:00Z","2024-09-03T00:00Z",
               "2024-09-04T00:00Z","2025-03-03T00:00Z","2025-03-04T00:00Z"]
        cols=["atr14_1h_pct","median_daily_quotevol_7d"]+[f"test_gene_{i}" for i in range(52)]
        factors=pd.DataFrame({"anchor_t":times,"symbol":["AAAUSDT"]*6,**{c:[.01]*6 for c in cols},
                              "funding_basis_available":[1]*6,"open_interest_positioning_available":[1]*6})
        path=factors[["anchor_t","symbol"]].copy(); path["full_48h_path_available"]=1
        funding=factors[["anchor_t","symbol"]].copy()
        for h in (1,3,6,12,24,48):
            path[f"ret_{h}h"]=.01; funding[f"funding_rate_sum_hold_{h}h"]=0.
        for barrier in (.5,1.,1.5,2.,3.):
            for side in ("up","down"):
                label=f"{side}_{str(barrier).replace('.', 'p')}atr"
                path[f"{label}_first_bar"]=np.nan
                funding[f"funding_rate_sum_{label}_first_hit"]=0.
        factors.to_csv(self.root/INPUT_FILES[0],index=False)
        path.to_csv(self.root/INPUT_FILES[1],index=False)
        funding.to_csv(self.root/INPUT_FILES[2],index=False)
        pd.DataFrame({"source_column":cols,"enabled":[True]*54}).to_csv(self.root/INPUT_FILES[3],index=False)
        self.audit=self.root/"audit.json"
        self.audit.write_text(json.dumps({"status":"PASS","rows":6,"final_holdout_read":False}))
        self.manifest=self.root/"manifest.json"
        self.manifest.write_text(json.dumps({"status":"LOCKED_DEVELOPMENT_INPUTS","final_holdout_read":False,
             "files":{n:sha256(self.root/n) for n in INPUT_FILES},"audit_sha256":sha256(self.audit)}))
        self.repair=self.root/"repair.json"
        parent="research_specs/universal_factor_zoo_v15_prereg_v1.json"
        impl="research_specs/universal_factor_zoo_v15_engine_implementation_v1.json"
        self.parent=ROOT/parent; self.impl=ROOT/impl
        self.repair.write_text(json.dumps({"status":"LOCKED_REPAIR_AFTER_DISCOVERY","expected_rows":6,
            "expected_gene_count":54,"partition_purge_hours":48,"search_authorized":False,
            "input_manifest_sha256":sha256(self.manifest),"source_sha256":{p:sha256(ROOT/p) for p in (parent,impl)}}))
    def env(self):
        return V15Env(self.parent,self.impl,self.root,self.audit,self.repair,self.manifest)
    def test_adapter_full_load_and_metrics(self):
        env=self.env()
        self.assertEqual(len(env.cols),54)
        self.assertEqual(len(env.unary)+len(env.thresh)+len(env.pair),5211)
        self.assertFalse(any("available" in c for c in env.cols))
        g={"side":"long","stop_atr":2.,"tp_atr":2.,"hold_h":3,"clauses":[]}
        rows=np.flatnonzero(env.part["validation"])
        metric=env.metrics(rows,g,part="validation")
        self.assertAlmostEqual(metric["expectancy_r"],.4,places=6)
        self.assertEqual(metric["max_drawdown_r"],0.)
        self.assertEqual(metric["positive_month_fraction"],1/6)
        self.assertEqual(env.fast(g,"validation")["n"],2)
        self.assertEqual(env.portfolio(g,"validation")["n"],2)
    def test_null_maps_preserve_purged_partitions(self):
        env=self.env()
        for family in ("symbolwise_circular_outcome_shift","within_month_outcome_permutation"):
            mapping=env.nullmap(family,123)
            for mask in env.part.values():
                self.assertTrue(mask[mapping[np.flatnonzero(mask)]].all())
    def test_file_tamper_rejected(self):
        with (self.root/"gene_registry.csv").open("a") as stream: stream.write("tamper\n")
        with self.assertRaisesRegex(ValueError,"SHA256 mismatch"): self.env()
    def test_manifest_tamper_rejected(self):
        self.manifest.write_text("{}")
        with self.assertRaisesRegex(ValueError,"manifest SHA256"): self.env()
    def test_funding_missing_stays_invalid(self):
        env=self.env(); env.funding["funding_rate_sum_hold_3h"]=np.full(env.n,np.nan)
        g={"side":"short","stop_atr":2.,"tp_atr":2.,"hold_h":3,"clauses":[]}
        r,d=env.outcome(g)
        self.assertTrue(np.isnan(r).all()); self.assertTrue((d==0).all())
    def test_funding_sign_and_adverse_first(self):
        env=self.env(); env.funding["funding_rate_sum_hold_3h"]=np.full(env.n,.001)
        long={"side":"long","stop_atr":2.,"tp_atr":2.,"hold_h":3,"clauses":[]}
        short={**long,"side":"short"}
        self.assertAlmostEqual(float(env.outcome(long)[0][0]),.35,places=6)
        self.assertAlmostEqual(float(env.outcome(short)[0][0]),-.55,places=6)
        env.outcomes.clear()
        env.path["up_2p0atr_first_bar"]=np.ones(env.n); env.path["down_2p0atr_first_bar"]=np.ones(env.n)
        for g in (long,short): self.assertAlmostEqual(float(env.outcome(g)[0][0]),-1.1,places=6)
    def test_incomplete_path_fail_closed(self):
        env=self.env(); env.valid[0]=False
        g={"side":"long","stop_atr":2.,"tp_atr":2.,"hold_h":3,"clauses":[]}
        r,d=env.outcome(g)
        self.assertTrue(np.isnan(r[0])); self.assertEqual(d[0],0)


if __name__ == "__main__":
    unittest.main()
