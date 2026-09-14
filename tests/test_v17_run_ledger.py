import tempfile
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


if __name__ == '__main__':
    unittest.main()
