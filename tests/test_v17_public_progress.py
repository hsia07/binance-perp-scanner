import random
import unittest
from scripts.v17_public_progress import public_progress, reduce_progress


def event(**updates):
    result = dict(worker=0, world=0, island=0, generation=0, evaluations=0,
                  budget=3840, state='RUNNING', run_id=123, commit='a'*40, sequence=0)
    result.update(updates)
    return result


class ProgressTests(unittest.TestCase):
    def test_rejects_performance_and_nested_payloads(self):
        for key in ('score', 'dna', 'p_value', 'trades', 'death_reason', 'world_type'):
            with self.assertRaises(ValueError):
                public_progress(event(**{key: {'secret': 1}}))
        with self.assertRaises(ValueError):
            public_progress(event(worker={'score': 1}))

    def test_no_rng_or_input_mutation(self):
        source = event()
        state = random.getstate()
        projected = public_progress(source)
        self.assertEqual(random.getstate(), state)
        self.assertEqual(source, event())
        self.assertIsNot(projected, source)

    def test_bad_types_and_budget(self):
        for change in ({'world': True}, {'budget': 0}, {'evaluations': 3841},
                       {'state': 'PASS'}, {'commit': 'bad'}, {'state': 'COMPLETED'}):
            with self.assertRaises(ValueError):
                public_progress(event(**change))

    def test_monotonic_and_identity_checks(self):
        prior = event(evaluations=4)
        for change in ({'sequence': 0}, {'sequence': 1, 'evaluations': 3},
                       {'sequence': 1, 'run_id': 999}, {'sequence': 1, 'state': 'QUEUED'}):
            with self.assertRaises(ValueError):
                reduce_progress(prior, event(evaluations=4, **{
                    k: v for k, v in change.items() if k != 'evaluations'
                }) if 'evaluations' not in change else event(**change))

    def test_success_and_terminal(self):
        final = reduce_progress(event(), event(sequence=1, evaluations=3840, state='COMPLETED'))
        with self.assertRaises(ValueError):
            reduce_progress(final, event(sequence=2, evaluations=3840))
        self.assertEqual(final['evaluations'], 3840)


if __name__ == '__main__':
    unittest.main()
