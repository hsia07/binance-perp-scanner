import unittest
import hashlib
import tempfile
from pathlib import Path
from scripts.audit_v17_readiness import audit


class ReadinessTests(unittest.TestCase):
    def test_declarations_are_not_execution_evidence(self):
        result = audit({'status': 'PREREGISTERED_BEFORE_SEARCH',
                        'full_search_required_for_every_world': True})
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertEqual(len(result['blockers']), 8)
        self.assertFalse(result['search_authorized'])

    def test_truthy_placeholders_do_not_unlock(self):
        result = audit({'engine_lock': True, 'partition_lock': {'artifacts': []}})
        self.assertEqual(len(result['blockers']), 8)

    def test_hash_mismatch_does_not_unlock(self):
        result = audit({'engine_lock': {'artifacts': [{'path': 'scripts/audit_v17_readiness.py',
                                                       'sha256': '0'*64}]}})
        self.assertEqual(len(result['blockers']), 8)

    def test_never_authorizes_final_or_certifies(self):
        result = audit({})
        self.assertFalse(result['certification_executed'])
        self.assertFalse(result['final_read_authorized'])

    def test_exact_artifact_locks_authorize_development_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); locks = {}
            for index, key in enumerate(('engine_lock', 'partition_lock', 'selection_statistic_lock',
                                         'null_transform_lock', 'fake_experiment_lock',
                                         'governance_lock', 'telemetry_lock')):
                path = root / f'{index}.txt'; path.write_text(key)
                locks[key] = {'artifacts': [{'path': path.name,
                                             'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}]}
            locks['status'] = 'PREREGISTERED_SUCCESSOR_HUMAN_REVIEWED'
            result = audit(locks, root)
            self.assertEqual(result['status'], 'READY_FOR_DEVELOPMENT_SEARCH')
            self.assertTrue(result['search_authorized'])
            self.assertFalse(result['certification_executed'])
            self.assertFalse(result['final_read_authorized'])

            locks['status'] = 'NON_CERTIFYING_ENGINEERING_DIAGNOSTIC'
            result = audit(locks, root, allow_diagnostic=True)
            self.assertEqual(result['status'], 'READY_FOR_ENGINEERING_DIAGNOSTIC')
            self.assertTrue(result['search_authorized'])

    def test_diagnostic_spec_cannot_authorize_formal_search(self):
        result = audit({'status': 'NON_CERTIFYING_ENGINEERING_DIAGNOSTIC'})
        self.assertIn('Formal search requires', result['blockers'][0])


if __name__ == '__main__':
    unittest.main()
