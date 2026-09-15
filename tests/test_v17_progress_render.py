import unittest
from scripts.render_v17_progress import render


class RenderTests(unittest.TestCase):
    def test_empty_does_not_invent_running_worlds(self):
        html = render([])
        self.assertIn('尚未載入事件', html)
        self.assertIn('非即時連線', html)
        self.assertNotIn('<article>', html)

    def test_valid_progress(self):
        e = dict(worker=2, world=3, island=4, generation=5, evaluations=100,
                 budget=3840, state='RUNNING', run_id=123, commit='a'*40, sequence=0)
        html = render([e])
        self.assertIn('Worker 2 · Island 4', html)
        self.assertIn('100 / 3840', html)
        with self.assertRaises(ValueError):
            render([dict(e, state='<script>alert(1)</script>')])
        with self.assertRaises(ValueError):
            render([e, dict(e, world=4, run_id=999)])


if __name__ == '__main__':
    unittest.main()
