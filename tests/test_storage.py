import json
import tempfile
import time
import unittest
from pathlib import Path

from ingegneus_autosave import storage
from ingegneus_autosave.lock import FileLock, is_locked


class FakeClock:
    def __init__(self, t=1_765_440_000.0):
        self.t = t

    def __call__(self):
        return self.t


def write_backup(session, image_id, name="cat.png", source="/pics/cat.png", keep=3):
    """Simulate GIMP writing a file, then commit it."""
    tmp, final = session.backup_paths(image_id, name)
    tmp.write_bytes(b"gimp xcf file\0")
    session.commit(image_id, name, source, tmp, final, keep)
    return final


class TempRootCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "backups"
        self.clock = FakeClock()
        self.sessions = []

    def tearDown(self):
        for s in self.sessions:
            s.close()
        self._tmp.cleanup()

    def new_session(self, pid):
        s = storage.Session.create(self.root, clock=self.clock, pid=pid)
        self.sessions.append(s)
        return s

    def end(self, session):
        """Simulate the GIMP process going away (crash or quit)."""
        session.close()
        self.sessions.remove(session)


class SlugTests(unittest.TestCase):
    def test_slugify(self):
        self.assertEqual(storage.slugify("photo.jpg"), "photo")
        self.assertEqual(storage.slugify("[Untitled]"), "Untitled")
        self.assertEqual(storage.slugify("my pic (1).xcf"), "my_pic_1")
        self.assertEqual(storage.slugify("../../etc/passwd"), "etc_passwd")
        self.assertEqual(storage.slugify("???"), "image")
        self.assertEqual(storage.slugify("Café 日本.png"), "Café_日本")
        self.assertEqual(storage.slugify(".hidden"), "hidden")
        self.assertLessEqual(len(storage.slugify("x" * 500)), 60)


class LockTests(TempRootCase):
    def test_lock_is_exclusive_and_released(self):
        self.root.mkdir(parents=True)
        path = self.root / "l"
        a, b = FileLock(path), FileLock(path)
        self.assertTrue(a.acquire())
        self.assertFalse(b.acquire())
        self.assertTrue(is_locked(path))
        a.release()
        self.assertFalse(is_locked(path))
        self.assertTrue(b.acquire())
        b.release()

    def test_missing_lock_file_is_not_locked(self):
        self.assertFalse(is_locked(self.root / "nope"))


class SessionTests(TempRootCase):
    def test_commit_writes_file_and_manifest(self):
        s = self.new_session(1)
        final = write_backup(s, 3)
        self.assertTrue(final.is_file())
        self.assertTrue(final.name.startswith("id3-cat-"))
        self.assertEqual(final.suffix, ".xcf")
        data = json.loads((s.dir / storage.MANIFEST).read_text())
        self.assertEqual(data["images"]["3"]["files"], [final.name])
        self.assertEqual(data["images"]["3"]["source"], "/pics/cat.png")
        self.assertFalse(list(s.dir.glob(storage.TMP_PREFIX + "*")))

    def test_temp_path_keeps_xcf_extension(self):
        tmp, _ = self.new_session(1).backup_paths(1, "a")
        self.assertEqual(tmp.suffix, ".xcf")

    def test_same_second_does_not_overwrite(self):
        s = self.new_session(1)
        a = write_backup(s, 1)
        b = write_backup(s, 1)
        self.assertNotEqual(a, b)
        self.assertTrue(a.is_file() and b.is_file())

    def test_rotation_keeps_newest(self):
        s = self.new_session(1)
        files = []
        for _ in range(5):
            files.append(write_backup(s, 1, keep=2))
            self.clock.t += 60
        self.assertEqual(sorted(p for p in s.dir.glob("*.xcf")), sorted(files[-2:]))

    def test_discard_removes_files(self):
        s = self.new_session(1)
        f = write_backup(s, 1)
        write_backup(s, 2, name="dog.png")
        self.assertEqual(s.discard(1), [f])
        self.assertFalse(f.exists())
        self.assertFalse(s.has_backups(1))
        self.assertTrue(s.has_backups(2))
        self.assertEqual(s.discard(1), [])

    def test_second_daemon_cannot_take_same_session(self):
        s = self.new_session(1)
        other = storage.Session(self.root, s.id)
        with self.assertRaises(storage.SessionLockedError):
            other.open()


class LeftoverTests(TempRootCase):
    def test_live_session_is_not_a_leftover(self):
        s = self.new_session(1)
        write_backup(s, 1)
        self.assertEqual(storage.find_leftovers(self.root), [])

    def test_dead_session_backups_are_found(self):
        old = self.new_session(1)
        write_backup(old, 1)
        self.clock.t += 60
        newest = write_backup(old, 1)
        self.end(old)
        current = self.new_session(2)
        found = storage.find_leftovers(self.root, exclude=current.id)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].latest, newest)
        self.assertEqual(found[0].name, "cat.png")
        self.assertEqual(found[0].source, "/pics/cat.png")

    def test_mark_recovered_persists(self):
        old = self.new_session(1)
        write_backup(old, 1)
        self.end(old)
        (b,) = storage.find_leftovers(self.root)
        storage.mark_recovered(b)
        (b2,) = storage.find_leftovers(self.root)
        self.assertTrue(b2.recovered)

    def test_delete_last_backup_removes_session_folder(self):
        old = self.new_session(1)
        write_backup(old, 1)
        write_backup(old, 2, name="dog.png")
        self.end(old)
        first, second = storage.find_leftovers(self.root)
        storage.delete_backup(first)
        self.assertTrue(old.dir.exists())
        self.assertEqual(len(storage.find_leftovers(self.root)), 1)
        storage.delete_backup(second)
        self.assertFalse(old.dir.exists())

    def test_corrupt_manifest_is_skipped(self):
        old = self.new_session(1)
        write_backup(old, 1)
        self.end(old)
        (old.dir / storage.MANIFEST).write_text("garbage")
        self.assertEqual(storage.find_leftovers(self.root), [])


class DetachTests(TempRootCase):
    def test_closed_image_is_recoverable_while_gimp_runs(self):
        live = self.new_session(1)
        a = write_backup(live, 1)
        write_backup(live, 2, name="dog.png")
        target = live.detach(1)
        self.assertFalse(live.has_backups(1))
        self.assertFalse(a.exists())
        (b,) = storage.find_leftovers(self.root, exclude=live.id)
        self.assertEqual(b.session_dir, target)
        self.assertTrue(b.closed_unsaved)
        self.assertEqual(b.latest.read_bytes(), b"gimp xcf file\0")
        # the live session keeps the other image and stays hidden
        self.assertTrue(live.has_backups(2))
        self.assertEqual(live.detach(1), None)

    def test_detached_folder_is_pruned_and_deleted_normally(self):
        live = self.new_session(1)
        write_backup(live, 1)
        target = live.detach(1)
        (b,) = storage.find_leftovers(self.root)
        storage.delete_backup(b)
        self.assertFalse(target.exists())
        write_backup(live, 2)
        target2 = live.detach(2)
        storage.prune(self.root, max_age_days=1, now=time.time() + 1e9, exclude=live.id)
        self.assertFalse(target2.exists())
        self.assertTrue(live.dir.exists())


class ManifestSafetyTests(TempRootCase):
    def test_manifest_cannot_point_outside_session(self):
        victim = self.root / "victim.xcf"
        old = self.new_session(1)
        write_backup(old, 1)
        self.end(old)
        victim.write_bytes(b"precious")
        data = json.loads((old.dir / storage.MANIFEST).read_text())
        data["images"]["1"]["files"] += ["../victim.xcf", "/etc/passwd", ".tmp-x.xcf", 7]
        (old.dir / storage.MANIFEST).write_text(json.dumps(data))
        (b,) = storage.find_leftovers(self.root)
        self.assertEqual(len(b.files), 1)
        storage.delete_backup(b)
        self.assertTrue(victim.exists())


class RecoveryCopyTests(TempRootCase):
    def leftover(self, source):
        old = self.new_session(1)
        write_backup(old, 1, name="cat.png", source=source)
        self.end(old)
        (b,) = storage.find_leftovers(self.root)
        return b

    def test_copy_goes_next_to_original(self):
        pics = Path(self._tmp.name) / "pics"
        pics.mkdir()
        b = self.leftover(str(pics / "cat.png"))
        copy = storage.copy_for_recovery(b, Path(self._tmp.name) / "fallback", self.clock())
        self.assertEqual(copy.parent, pics)
        self.assertTrue(copy.name.startswith("cat-recovered-"))
        self.assertEqual(copy.suffix, ".xcf")
        self.assertEqual(copy.read_bytes(), b.latest.read_bytes())

    def test_copy_falls_back_without_usable_original_folder(self):
        fallback = Path(self._tmp.name) / "fallback"
        for source in (None, "/nonexistent/dir/cat.png"):
            b = self.leftover(source)
            copy = storage.copy_for_recovery(b, fallback, self.clock())
            self.assertEqual(copy.parent, fallback)

    def test_copy_never_overwrites(self):
        fallback = Path(self._tmp.name) / "fallback"
        b = self.leftover(None)
        first = storage.copy_for_recovery(b, fallback, self.clock())
        first.write_bytes(b"user edits")
        second = storage.copy_for_recovery(b, fallback, self.clock())
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), b"user edits")

    def test_copy_survives_pruning(self):
        fallback = Path(self._tmp.name) / "fallback"
        b = self.leftover(None)
        copy = storage.copy_for_recovery(b, fallback, self.clock())
        storage.delete_backup(b)
        storage.prune(self.root, max_age_days=1, now=time.time() + 1e9)
        self.assertTrue(copy.exists())


class RootRegistryTests(TempRootCase):
    def test_roots_are_remembered_and_listed(self):
        base = Path(self._tmp.name)
        registry = base / "roots.json"
        default, old, new = base / "default", base / "old", base / "new"
        for d in (default, old):
            d.mkdir()
        storage.remember_root(registry, old)
        storage.remember_root(registry, old)
        storage.remember_root(registry, new)
        self.assertEqual(json.loads(registry.read_text()), [str(old), str(new)])
        # current first; missing remembered folders are dropped
        self.assertEqual(storage.known_roots(registry, new, default), [new, default, old])

    def test_broken_registry_is_ignored(self):
        registry = Path(self._tmp.name) / "roots.json"
        registry.write_text('{"x": 1}')
        cur = Path(self._tmp.name) / "cur"
        self.assertEqual(storage.known_roots(registry, cur, cur), [cur])

    def test_leftovers_found_across_roots(self):
        other = Path(self._tmp.name) / "other"
        for root in (self.root, other):
            s = storage.Session.create(root, clock=self.clock, pid=len(str(root)))
            write_backup(s, 1)
            s.close()
            self.clock.t += 1
        self.assertEqual(len(storage.find_leftovers_in([self.root, other])), 2)


class PruneTests(TempRootCase):
    def test_prune_empty_and_expired_but_not_recent_or_live(self):
        empty = self.new_session(1)
        self.end(empty)

        expired = self.new_session(2)
        f = write_backup(expired, 1)
        self.end(expired)
        old = time.time() - 10 * 86400
        import os
        os.utime(f, (old, old))

        recent = self.new_session(3)
        write_backup(recent, 1)
        self.end(recent)

        live = self.new_session(4)  # no backups, but still running

        removed = storage.prune(self.root, max_age_days=7, now=time.time())
        self.assertEqual(removed, 2)
        self.assertFalse(empty.dir.exists())
        self.assertFalse(expired.dir.exists())
        self.assertTrue(recent.dir.exists())
        self.assertTrue(live.dir.exists())

    def test_prune_removes_stray_temp_files(self):
        s = self.new_session(1)
        write_backup(s, 1)
        stray = s.dir / (storage.TMP_PREFIX + "half.xcf")
        stray.write_bytes(b"partial")
        self.end(s)
        storage.prune(self.root, max_age_days=7, now=time.time())
        self.assertFalse(stray.exists())
        self.assertTrue(s.dir.exists())

    def test_prune_never_touches_foreign_folders(self):
        foreign = self.root / "my-photos"
        foreign.mkdir(parents=True)
        (foreign / "important.xcf").write_bytes(b"x")
        lookalike = self.root / "20200101-000000-1"  # matches pattern, no manifest
        lookalike.mkdir()
        (lookalike / "keep.txt").write_text("x")
        storage.prune(self.root, max_age_days=1, now=time.time() + 1e9)
        self.assertTrue((foreign / "important.xcf").exists())
        self.assertTrue((lookalike / "keep.txt").exists())


if __name__ == "__main__":
    unittest.main()
