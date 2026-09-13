import copy
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from audit_v15_real_inputs_v1 import audit_frames
from fetch_v15_locked_inputs_v1 import check_metadata, extract_selected
from v15_integrity_fix1 import INPUT_FILES, sha256
import test_v15_engine_integrity_fix1 as fixtures


class FullInputAuditTests(unittest.TestCase):
    def setUp(self):
        fixture=fixtures.AdapterTests(); fixture.setUp(); self.addCleanup(fixture.doCleanups)
        self.frames=[pd.read_csv(fixture.root/name) for name in INPUT_FILES[:3]]
        self.registry=pd.read_csv(fixture.root/"gene_registry.csv")
        parent=json.loads(fixture.parent.read_text())
        self.windows={k:[v["start"],v["end"]] for k,v in parent["windows"]["development"].items()}
    def audit(self): return audit_frames(*self.frames,self.registry,self.windows,6,54)
    def test_full_fixture_no_scoring(self):
        r=self.audit(); self.assertEqual(r["status"],"PASS")
        self.assertFalse(r["candidate_scoring_performed"]); self.assertFalse(r["search_authorized"])
        self.assertEqual(r["gene_count"],54)
    def test_key_mismatch(self):
        self.frames[1].loc[0,"symbol"]="BAD"
        with self.assertRaisesRegex(ValueError,"key coverage"): self.audit()
    def test_incomplete_path_quarantined(self):
        self.frames[1].loc[0,"full_48h_path_available"]=0
        self.assertEqual(self.audit()["quarantined_incomplete_path_rows"],1)
    def test_unsafe_partial_hit_rejected(self):
        self.frames[1].loc[0,"full_48h_path_available"]=0
        self.frames[1].loc[0,"up_2p0atr_first_bar"]=1
        with self.assertRaisesRegex(ValueError,"unsafe first hit"): self.audit()
    def test_missing_funding_reported_not_filled(self):
        self.frames[2].loc[0,"funding_rate_sum_hold_3h"]=np.nan
        r=self.audit()
        self.assertEqual(r["funding_endpoint_coverage"]["funding_rate_sum_hold_3h"]["missing_required_rows"],1)
        self.assertTrue(np.isnan(self.frames[2].loc[0,"funding_rate_sum_hold_3h"]))
    def test_missing_endpoint_column_rejected(self):
        self.frames[2]=self.frames[2].drop(columns="funding_rate_sum_hold_3h")
        with self.assertRaises(KeyError): self.audit()
    def test_off_grid_anchor_rejected(self):
        for frame in self.frames: frame.loc[0,"anchor_t"]="2023-09-15T00:15Z"
        with self.assertRaisesRegex(ValueError,"off-grid"): self.audit()
    def test_future_timestamp_rejected(self):
        self.frames[0]["input_time_max"]="2026-09-14T00:00:00Z"
        with self.assertRaisesRegex(ValueError,"future causal"): self.audit()
    def test_development_gap_rejected(self):
        for frame in self.frames: frame.loc[0,"anchor_t"]="2026-03-01T00:00Z"
        with self.assertRaisesRegex(ValueError,"outside"): self.audit()
    def test_no_funding_coverage_partition_rejected(self):
        self.frames[2]["funding_rate_sum_hold_48h"]=np.nan
        with self.assertRaisesRegex(ValueError,"no funding-covered"): self.audit()


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name); self.archive=self.root/"test.zip"
        with zipfile.ZipFile(self.archive,"w") as z:
            z.writestr("gene_registry.csv","source_column,enabled\nret_1h,True\n")
            z.writestr("../outside.txt","do not extract")
    def test_only_selected_member_extracted(self):
        extract_selected(self.archive,sha256(self.archive),{"gene_registry.csv":"gene_registry.csv"},self.root)
        self.assertTrue((self.root/"gene_registry.csv").exists())
        self.assertFalse((self.root/"outside.txt").exists())
    def test_hash_checked_before_extraction(self):
        with self.assertRaisesRegex(ValueError,"SHA256"):
            extract_selected(self.archive,"0"*64,{"gene_registry.csv":"gene_registry.csv"},self.root)
        self.assertFalse((self.root/"gene_registry.csv").exists())
    def test_unsafe_output_name_rejected(self):
        with self.assertRaisesRegex(ValueError,"unsafe"):
            extract_selected(self.archive,sha256(self.archive),{"gene_registry.csv":"../escape"},self.root)
    def test_wrong_artifact_run_rejected(self):
        expected={"id":1,"name":"development","run_id":2,"head_sha":"a","sha256":"b"}
        actual={"id":1,"name":"development","expired":False,"digest":"sha256:b","workflow_run":{"id":3,"head_sha":"a"}}
        with self.assertRaisesRegex(ValueError,"run/head"): check_metadata(actual,expected)


if __name__=="__main__": unittest.main()
