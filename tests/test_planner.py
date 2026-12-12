import unittest

from ingegneus_autosave.planner import ImageState, Planner

INTERVAL = 300


def img(image_id, dirty=True, name="a.xcf"):
    return ImageState(image_id=image_id, dirty=dirty, name=name)


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.p = Planner()

    def ids(self, plan):
        return [s.image_id for s in plan.save]

    def test_clean_images_are_never_saved(self):
        self.assertEqual(self.ids(self.p.plan([img(1, dirty=False)], 0, INTERVAL)), [])
        self.assertEqual(self.ids(self.p.plan([img(1, dirty=False)], 10_000, INTERVAL)), [])

    def test_waits_one_interval_after_becoming_dirty(self):
        self.assertEqual(self.ids(self.p.plan([img(1)], 0, INTERVAL)), [])
        self.assertEqual(self.ids(self.p.plan([img(1)], 299, INTERVAL)), [])
        self.assertEqual(self.ids(self.p.plan([img(1)], 300, INTERVAL)), [1])

    def test_repeats_every_interval_while_dirty(self):
        self.p.plan([img(1)], 0, INTERVAL)
        self.p.plan([img(1)], 300, INTERVAL)
        self.p.record(1, 300, ok=True)
        self.assertEqual(self.ids(self.p.plan([img(1)], 599, INTERVAL)), [])
        self.assertEqual(self.ids(self.p.plan([img(1)], 600, INTERVAL)), [1])

    def test_failure_backs_off_one_interval(self):
        self.p.plan([img(1)], 0, INTERVAL)
        self.p.plan([img(1)], 300, INTERVAL)
        self.p.record(1, 300, ok=False)
        self.assertEqual(self.ids(self.p.plan([img(1)], 330, INTERVAL)), [])
        self.assertEqual(self.ids(self.p.plan([img(1)], 600, INTERVAL)), [1])

    def test_saved_image_discards_backups(self):
        self.p.plan([img(1)], 0, INTERVAL)
        self.p.record(1, 300, ok=True)
        plan = self.p.plan([img(1, dirty=False)], 330, INTERVAL)
        self.assertEqual(plan.discard, [1])
        # and only once
        self.assertEqual(self.p.plan([img(1, dirty=False)], 360, INTERVAL).discard, [])

    def test_closed_unsaved_image_keeps_backups(self):
        self.p.plan([img(1), img(2)], 0, INTERVAL)
        self.p.record(1, 300, ok=True)
        plan = self.p.plan([img(2)], 330, INTERVAL)
        self.assertEqual((plan.discard, plan.closed), ([], [1]))
        self.assertEqual(self.p.plan([img(2)], 360, INTERVAL).closed, [])

    def test_saved_then_closed_is_discard_only(self):
        self.p.plan([img(1)], 0, INTERVAL)
        self.p.record(1, 300, ok=True)
        self.assertEqual(self.p.plan([img(1, dirty=False)], 330, INTERVAL).discard, [1])
        self.assertEqual(self.p.plan([], 360, INTERVAL).closed, [])

    def test_no_discard_without_successful_backup(self):
        self.p.plan([img(1)], 0, INTERVAL)
        self.p.record(1, 300, ok=False)
        plan = self.p.plan([], 330, INTERVAL)
        self.assertEqual((plan.discard, plan.closed), ([], []))

    def test_dirty_again_after_save_restarts_the_wait(self):
        self.p.plan([img(1)], 0, INTERVAL)
        self.p.record(1, 300, ok=True)
        self.p.plan([img(1, dirty=False)], 400, INTERVAL)
        self.assertEqual(self.ids(self.p.plan([img(1)], 500, INTERVAL)), [])
        self.assertEqual(self.ids(self.p.plan([img(1)], 800, INTERVAL)), [1])

    def test_slack_absorbs_early_timer_ticks(self):
        # Regression: the GLib timer fires slightly early, so a 60 s interval
        # became 90 s (seen in a real log: saves at :54, +90 s, +60 s).
        p = Planner(slack_s=15)
        p.plan([img(1)], 0.0, 60)
        p.record(1, 60.0, ok=True)
        self.assertEqual(self.ids(p.plan([img(1)], 119.98, 60)), [1])
        self.assertEqual(self.ids(p.plan([img(1)], 100.0, 60)), [])

    def test_disabled_still_discards(self):
        self.p.plan([img(1)], 0, INTERVAL)
        self.p.record(1, 300, ok=True)
        plan = self.p.plan([img(1, dirty=False)], 330, float("inf"))
        self.assertEqual((self.ids(plan), plan.discard), ([], [1]))
        self.assertEqual(self.ids(self.p.plan([img(2)], 10**9, float("inf"))), [])

    def test_shorter_interval_applies_immediately(self):
        self.p.plan([img(1)], 0, INTERVAL)
        self.assertEqual(self.ids(self.p.plan([img(1)], 60, 60)), [1])


if __name__ == "__main__":
    unittest.main()
