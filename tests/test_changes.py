import unittest

from ingegneus_autosave.changes import SkipTracker


class SkipTrackerTests(unittest.TestCase):
    def test_first_backup_is_never_skipped(self):
        self.assertFalse(SkipTracker().should_skip(1, "a"))

    def test_unchanged_is_skipped_then_forced(self):
        t = SkipTracker(max_skips=2)
        t.saved(1, "a")
        self.assertEqual([t.should_skip(1, "a") for _ in range(3)], [True, True, False])
        t.saved(1, "a")
        self.assertTrue(t.should_skip(1, "a"))

    def test_changed_or_unknown_is_saved(self):
        t = SkipTracker()
        t.saved(1, "a")
        self.assertFalse(t.should_skip(1, "b"))
        self.assertFalse(t.should_skip(1, None))
        t.saved(1, None)
        self.assertFalse(t.should_skip(1, "a"))

    def test_forget(self):
        t = SkipTracker()
        t.saved(1, "a")
        t.forget(1)
        self.assertFalse(t.should_skip(1, "a"))


if __name__ == "__main__":
    unittest.main()
