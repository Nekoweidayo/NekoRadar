import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nekoradar import uninstall as u


class UninstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.app, self.data = root / "NekoRadar", root / "appdata" / "NekoRadar"
        self.app.mkdir()
        (self.app / "NekoRadar.exe").touch()
        (self.app / "_internal").mkdir()
        (self.app / "_internal" / "python313.dll").touch()
        (self.app / "README.md").touch()
        self.data.mkdir(parents=True)
        (self.data / "config.toml").touch()
        self.asked, self.deleted, self.closed = [], [], []

    def tearDown(self):
        self.tmp.cleanup()

    def run_with(self, answers):
        answers = list(answers)

        def ask(text, flags):
            self.asked.append(text)
            return answers.pop(0) if answers else u.YES
        with mock.patch.object(u, "ask", ask), \
                mock.patch.object(u, "app_folder", lambda: self.app), \
                mock.patch.object(u, "data_folder", lambda: self.data), \
                mock.patch.object(u, "close_running", self.closed.append), \
                mock.patch.object(u, "remove_startup", lambda f: None), \
                mock.patch.object(u, "delete_later", self.deleted.append):
            return u.main()

    def test_cancel_changes_nothing(self):
        self.run_with([u.NO])
        self.assertEqual((self.closed, self.deleted), ([], []))
        self.assertTrue(self.data.exists())

    def test_uninstall_keeping_data(self):
        self.run_with([u.YES, u.NO, u.YES])
        self.assertEqual(self.closed, [self.app])
        self.assertEqual(self.deleted, [self.app])
        self.assertTrue(self.data.exists())
        self.assertIn("保留", self.asked[-1])

    def test_uninstall_with_data(self):
        self.run_with([u.YES, u.YES, u.YES])
        self.assertFalse(self.data.exists())
        self.assertEqual(self.deleted, [self.app])

    def test_refuses_a_folder_without_nekoradar(self):
        (self.app / "NekoRadar.exe").unlink()
        self.assertEqual(self.run_with([u.YES]), 1)
        self.assertEqual((self.closed, self.deleted), ([], []))
        self.assertIn("找不到 NekoRadar", self.asked[0])

    def test_only_our_files_are_deleted(self):
        (self.app / "my notes.txt").write_text("keep me", encoding="utf-8")
        self.run_with([u.YES, u.NO, u.YES])
        self.assertEqual(sorted(p.name for p in self.app.iterdir()), ["my notes.txt"])

    def test_refuses_personal_and_root_folders(self):
        self.assertIn("根目錄", u.unsafe_folder(Path(self.app.anchor)))
        self.assertIn("個人資料夾", u.unsafe_folder(Path.home()))
        self.assertEqual(u.unsafe_folder(self.app), "")

    def test_no_data_folder_skips_the_question(self):
        import shutil
        shutil.rmtree(self.data)
        self.run_with([u.YES, u.YES])
        self.assertEqual(len(self.asked), 2)
        self.assertEqual(self.deleted, [self.app])
