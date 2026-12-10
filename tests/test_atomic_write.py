"""ui.json and config.toml are replaced whole (temp file + fsync + rename), so a power cut never
leaves half a file; a damaged ui.json does not stop the app (optimization report item 3)."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (puts the repository on sys.path)

from nekoradar import paths
from nekoradar.gui.api import UI_DEFAULTS, backup
from nekoradar.gui.app import Controller


class WriteAtomicTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "ui.json"

    def leftovers(self):
        return sorted(p.name for p in self.dir.iterdir() if p.name != self.path.name)

    def test_writes_text_like_write_text(self):
        paths.write_atomic(self.path, "一\n二\n")
        expected = self.dir / "expected"
        expected.write_text("一\n二\n", encoding="utf-8")
        self.assertEqual(self.path.read_bytes(), expected.read_bytes())
        expected.unlink()
        self.assertEqual(self.leftovers(), [])

    def test_replaces_an_existing_file_and_writes_bytes(self):
        self.path.write_text("old", encoding="utf-8")
        paths.write_atomic(self.path, b"\x00new")
        self.assertEqual(self.path.read_bytes(), b"\x00new")
        self.assertEqual(self.leftovers(), [])

    def test_the_temp_file_is_in_the_same_folder(self):
        """os.replace is only a quick, whole swap within one folder (one drive)."""
        real_replace = os.replace
        with mock.patch("os.replace", side_effect=real_replace) as replace:
            paths.write_atomic(self.path, "x")
        src, dst = replace.call_args.args
        self.assertEqual(Path(src).parent, Path(dst).parent)
        self.assertEqual(Path(dst), self.path)

    def test_flushes_to_disk_before_the_rename(self):
        order = []
        real_fsync, real_replace = os.fsync, os.replace
        with mock.patch("os.fsync", side_effect=lambda fd: (order.append("fsync"), real_fsync(fd))), \
                mock.patch("os.replace", side_effect=lambda a, b: (order.append("replace"), real_replace(a, b))):
            paths.write_atomic(self.path, "x")
        self.assertEqual(order, ["fsync", "replace"])

    def test_a_failed_write_keeps_the_old_file_whole(self):
        """Cut off while writing the temp file (here: fsync fails): the old file is untouched."""
        self.path.write_text('{"theme": "dark"}', encoding="utf-8")
        with mock.patch("os.fsync", side_effect=OSError("disk gone")):
            with self.assertRaises(OSError):
                paths.write_atomic(self.path, '{"theme": "li')
        self.assertEqual(self.path.read_text(encoding="utf-8"), '{"theme": "dark"}')
        self.assertEqual(self.leftovers(), [])           # and no temp file left behind

    def test_a_busy_file_is_retried(self):
        real_replace = os.replace
        calls = []

        def busy_once(a, b):
            calls.append(1)
            if len(calls) == 1:
                raise PermissionError(13, "in use")
            real_replace(a, b)
        with mock.patch("os.replace", side_effect=busy_once), mock.patch("time.sleep"):
            paths.write_atomic(self.path, "x")
        self.assertEqual((len(calls), self.path.read_text(encoding="utf-8")), (2, "x"))

    def test_a_file_that_stays_busy_waits_longer_each_time_about_2_seconds(self):
        self.path.write_text("old", encoding="utf-8")
        with mock.patch("os.replace", side_effect=PermissionError(13, "in use")) as replace, \
                mock.patch("time.sleep") as sleep:
            with self.assertRaises(PermissionError):
                paths.write_atomic(self.path, "new")
        waits = [c.args[0] for c in sleep.call_args_list]
        self.assertEqual(waits, sorted(waits))
        self.assertAlmostEqual(sum(waits), 2.0, delta=0.2)
        self.assertEqual(replace.call_count, len(waits) + 1)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "old")
        self.assertEqual(self.leftovers(), [])


class ControllerFilesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        c = Controller.__new__(Controller)        # just the file handling, no window or engine
        c.ui_path = self.dir / "ui.json"
        c.config_path = self.dir / "config.toml"
        c.ui = dict(UI_DEFAULTS)
        c.apply_titlebar = lambda: None
        c.reload = lambda: None
        c.raw = {}
        self.c = c

    def test_save_ui_goes_through_write_atomic(self):
        with mock.patch.object(paths, "write_atomic", wraps=paths.write_atomic) as w:
            self.c.save_ui({"theme": "dark"})
        w.assert_called_once()
        self.assertEqual(json.loads(self.c.ui_path.read_text(encoding="utf-8"))["theme"], "dark")

    def test_save_text_goes_through_write_atomic_and_keeps_a_backup(self):
        self.c.config_path.write_text("# old\n", encoding="utf-8")
        text = (paths.example_config()).read_text(encoding="utf-8")
        with mock.patch.object(paths, "write_atomic", wraps=paths.write_atomic) as w:
            self.c.save_text(text)
        self.assertEqual([call.args[0].name for call in w.call_args_list], ["config.toml.bak", "config.toml"])
        self.assertEqual(self.c.config_path.read_text(encoding="utf-8"), text)
        self.assertEqual((self.dir / "config.toml.bak").read_text(encoding="utf-8"), "# old\n")

    def test_settings_that_were_not_read_never_overwrite_config_toml(self):
        """A broken config.toml (raw is {}) or an empty save: refused, the file is left alone.
        The ignore button, the Epic 撤回 and every settings page go through save_raw."""
        self.c.config_path.write_text("[settings\nbroken = 1\n", encoding="utf-8")
        for loaded, raw in ((False, {"settings": {"ignore": ["steam:1"]}}), (True, {}), (True, None)):
            with self.subTest(loaded=loaded, raw=raw):
                self.c.raw_loaded = loaded
                with self.assertRaises(ValueError) as cm:
                    self.c.save_raw(raw)
                self.assertIn("為了不蓋掉原本的設定", str(cm.exception))
                self.assertEqual(self.c.config_path.read_text(encoding="utf-8"), "[settings\nbroken = 1\n")
                self.assertFalse((self.dir / "config.toml.bak").exists())

    def test_reload_says_whether_the_settings_were_read(self):
        c = self.c
        c._lock, c._wake, c.store, c.app = __import__("threading").RLock(), mock.Mock(), None, None
        c.config_path.write_text("[settings\nbroken = 1\n", encoding="utf-8")
        Controller._reload(c)
        self.assertFalse(c.raw_loaded)
        c.config_path.write_text(paths.example_config().read_text(encoding="utf-8"), encoding="utf-8")
        with mock.patch("nekoradar.gui.app.App"), mock.patch("nekoradar.gui.app.Store"):
            Controller._reload(c)
        self.assertTrue(c.raw_loaded)

    def test_backup_copies_the_bytes(self):
        self.c.config_path.write_bytes(b"\xff\xfe not utf-8")
        backup(self.c.config_path)
        self.assertEqual((self.dir / "config.toml.bak").read_bytes(), b"\xff\xfe not utf-8")

    def test_missing_ui_json_is_the_defaults(self):
        self.assertEqual(Controller._read_ui(self.c.ui_path), {})
        self.assertFalse((self.dir / "ui.json.bad").exists())

    def test_damaged_ui_json_is_kept_aside_and_the_app_starts(self):
        for broken in ('{"theme": "da', "", "[1, 2]", "\x00\x00"):
            with self.subTest(broken=broken):
                self.c.ui_path.write_text(broken, encoding="utf-8")
                with self.assertLogs("nekoradar.gui", "WARNING"):
                    self.assertEqual(Controller._read_ui(self.c.ui_path), {})
                self.assertFalse(self.c.ui_path.exists())
                self.assertEqual((self.dir / "ui.json.bad").read_text(encoding="utf-8"), broken)
                # the next save writes a fresh ui.json
                self.c.save_ui({"theme": "light"})
                self.assertEqual(Controller._read_ui(self.c.ui_path)["theme"], "light")
                self.c.ui_path.unlink()

    def test_good_ui_json_is_read(self):
        self.c.ui_path.write_text('﻿{"theme": "dark"}', encoding="utf-8")
        self.assertEqual(Controller._read_ui(self.c.ui_path), {"theme": "dark"})


if __name__ == "__main__":
    unittest.main()
