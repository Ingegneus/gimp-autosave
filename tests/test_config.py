import json
import tempfile
import unittest
from pathlib import Path

from ingegneus_autosave import config as cfgmod


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.path = self.dir / "config.json"

    def tearDown(self):
        self._tmp.cleanup()

    def test_missing_file_gives_defaults(self):
        self.assertEqual(cfgmod.load(self.path), cfgmod.Config())

    def test_corrupt_file_gives_defaults(self):
        self.path.write_text("{not json")
        self.assertEqual(cfgmod.load(self.path), cfgmod.Config())

    def test_non_object_json_gives_defaults(self):
        self.path.write_text("[1, 2]")
        self.assertEqual(cfgmod.load(self.path), cfgmod.Config())

    def test_round_trip(self):
        cfg = cfgmod.Config(enabled=False, interval_minutes=12, keep_copies=7,
                            max_age_days=30, backup_dir="/x/y", notify_on_startup=False)
        cfgmod.save(cfg, self.path)
        self.assertEqual(cfgmod.load(self.path), cfg)

    def test_values_are_clamped(self):
        self.path.write_text(json.dumps({"interval_minutes": 0, "keep_copies": 999}))
        cfg = cfgmod.load(self.path)
        self.assertEqual(cfg.interval_minutes, 1)
        self.assertEqual(cfg.keep_copies, 50)

    def test_bad_types_fall_back_per_field(self):
        self.path.write_text(json.dumps(
            {"enabled": "nope", "interval_minutes": "7", "keep_copies": True,
             "backup_dir": 5, "unknown": 1}))
        cfg = cfgmod.load(self.path)
        self.assertTrue(cfg.enabled)
        self.assertEqual(cfg.interval_minutes, 7)
        self.assertEqual(cfg.keep_copies, cfgmod.Config().keep_copies)
        self.assertEqual(cfg.backup_dir, "")

    def test_backups_root(self):
        profile = Path("/profile")
        custom = self.dir / "b"  # absolute on every OS (has a drive on Windows)
        self.assertEqual(cfgmod.Config().backups_root(profile), profile / "backups")
        self.assertEqual(cfgmod.Config(backup_dir=str(custom)).backups_root(profile), custom)

    def test_relative_backup_dir_falls_back_to_default(self):
        profile = Path("/profile")
        cfg = cfgmod.Config(backup_dir="relative/dir")
        self.assertEqual(cfg.backups_root(profile), profile / "backups")

    def test_save_leaves_no_temp_files(self):
        cfgmod.save(cfgmod.Config(), self.path)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["config.json"])


if __name__ == "__main__":
    unittest.main()
