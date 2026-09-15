import json
import sys
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from v15_integrity_fix1 import sha256, INPUT_FILES


class CommittedInputLockTests(unittest.TestCase):
    def setUp(self):
        self.spec=json.loads((ROOT/"research_specs/universal_factor_zoo_v15_inputs_locked_v1.json").read_text())
        self.review=self.spec["input_review"]
        self.manifest_path=ROOT/self.review["manifest_path"]
        self.manifest=json.loads(self.manifest_path.read_text())
        self.audit_path=ROOT/self.review["audit_path"]
        self.audit=json.loads(self.audit_path.read_text())
    def test_exact_audit_manifest_hash_chain(self):
        self.assertEqual(sha256(self.manifest_path),self.spec["input_manifest_sha256"])
        self.assertEqual(sha256(self.audit_path),self.manifest["audit_sha256"])
        self.assertEqual(set(self.manifest["files"]),set(INPUT_FILES))
        for name,digest in self.spec["source_sha256"].items():
            self.assertEqual(sha256(ROOT/name),digest)
    def test_no_search_no_final_certification(self):
        for key in ("search_authorized","final_holdout_read","certified_edge","deployment_certified"):
            self.assertIs(self.spec[key],False)
        self.assertIs(self.audit["candidate_scoring_performed"],False)
        self.assertIs(self.audit["point_in_time_lineage_independently_revalidated"],False)
    def test_audit_preflight_counts_match(self):
        pre=json.loads((self.audit_path.parent/"preflight.json").read_text())
        self.assertEqual(pre["status"],"PASS_INPUT_INTEGRITY")
        self.assertEqual(pre["input_rows"],806043); self.assertEqual(pre["gene_count"],54)
        self.assertEqual(pre["purged_rows"],7188)
        for part,stats in self.audit["partitions"].items():
            self.assertEqual(pre["eligible_partition_rows"][part],stats["eligible_rows_after_48h_purge"])


if __name__=="__main__": unittest.main()
