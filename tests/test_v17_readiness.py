import unittest
from scripts.audit_v17_readiness import audit


class ReadinessTests(unittest.TestCase):
    def test_declarations_are_not_execution_evidence(self):
        result = audit({'status': 'PREREGISTERED_BEFORE_SEARCH',
                        'full_search_required_for_every_world': True})
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertEqual(len(result['blockers']), 7)
        self.assertFalse(result['search_authorized'])

    def test_truthy_placeholders_do_not_unlock(self):
        result = audit({'engine_lock': True, 'partition_lock': {}})
        self.assertEqual(len(result['blockers']), 7)

    def test_never_authorizes_final_or_certifies(self):
        result = audit({})
        self.assertFalse(result['certification_executed'])
        self.assertFalse(result['final_read_authorized'])


if __name__ == '__main__':
    unittest.main()
