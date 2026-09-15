import tempfile
import json
import unittest
from pathlib import Path
from scripts.v17_run_ledger import Ledger


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'ledger.sqlite'
        self.a = Ledger(self.path)
        self.addCleanup(self.a.db.close)
        self.a.register('v17', 'a'*64)

    def test_two_connections_cannot_claim_same_generation(self):
        b = Ledger(self.path)
        self.addCleanup(b.db.close)
        self.a.transition('v17', 'a'*64, 'REGISTERED', 'RUNNING')
        with self.assertRaises(ValueError):
            b.transition('v17', 'a'*64, 'REGISTERED', 'RUNNING')

    def test_stop_is_terminal(self):
        self.a.transition('v17', 'a'*64, 'REGISTERED', 'STOPPED')
        with self.assertRaises(ValueError):
            self.a.transition('v17', 'a'*64, 'STOPPED', 'RUNNING')
        with self.assertRaises(ValueError):
            self.a.transition('v17', 'a'*64, 'REGISTERED', 'RUNNING')

    def test_hash_mismatch_and_missing_generation_fail_closed(self):
        for name, digest in [('v17', 'b'*64), ('unknown', 'a'*64)]:
            with self.assertRaises(ValueError):
                self.a.transition(name, digest, 'REGISTERED', 'RUNNING')
        self.assertEqual(self.a.db.execute('SELECT count(*) FROM events').fetchone()[0], 0)

    def test_stopped_run_requires_exact_human_review_for_successor(self):
        self.a.transition('v17', 'a'*64, 'REGISTERED', 'STOPPED')
        with self.assertRaisesRegex(ValueError, 'reviewed successor'):
            self.a.register('v18', 'b'*64)
        review = Path(self.tmp.name) / 'review.json'
        review.write_text(json.dumps({
            'predecessor': 'v17', 'successor': 'v18', 'reason': 'stress gate failed',
            'changed_code': ['engine.py'], 'new_evidence_boundary': 'all v17 evidence is adaptive',
            'reviewer': 'human-review-id', 'reviewed_at_utc': '2026-09-14T00:00:00Z',
            'successor_spec_sha256': 'b'*64,
        }))
        self.a.register_successor('v18', 'b'*64, 'v17', review)
        row = self.a.db.execute('SELECT state,predecessor,review_hash FROM generations WHERE id="v18"').fetchone()
        self.assertEqual(row[:2], ('REGISTERED', 'v17'))
        self.assertEqual(len(row[2]), 64)

    def test_review_cannot_restart_nonstopped_generation(self):
        review = Path(self.tmp.name) / 'review.json'
        review.write_text(json.dumps({
            'predecessor': 'v17', 'successor': 'v18', 'reason': 'reason',
            'changed_code': ['x'], 'new_evidence_boundary': 'boundary', 'reviewer': 'human',
            'reviewed_at_utc': '2026-09-14T00:00:00Z', 'successor_spec_sha256': 'b'*64,
        }))
        with self.assertRaisesRegex(ValueError, 'not terminal STOPPED'):
            self.a.register_successor('v18', 'b'*64, 'v17', review)


if __name__ == '__main__':
    unittest.main()
