"""下載並安裝 (nekoradar/selfupdate.py): only NekoRadar's own release, checked before it runs.

Fake downloads and a fake subprocess: no installer is ever started."""
import hashlib
import io
import os
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (puts the repo root on sys.path, so this file also runs on its own)
import jsrun
from nekoradar import selfupdate
from nekoradar.selfupdate import Cancelled, UpdateError

EXE = b"MZ fake installer " * 1000
NEW = "9.0.0"
TAG = f"v{NEW}"
BASE = f"https://github.com/Nekoweidayo/NekoRadar/releases/download/{TAG}/"
EXE_NAME = f"NekoRadar-{NEW}-setup.exe"


def release(**over):
    r = {"tag_name": TAG, "draft": False, "prerelease": False, "assets": [
        {"name": EXE_NAME, "browser_download_url": BASE + EXE_NAME, "size": len(EXE)},
        {"name": f"NekoRadar-{NEW}-win64.zip", "browser_download_url": BASE + f"NekoRadar-{NEW}-win64.zip", "size": 9},
        {"name": "SHA256SUMS", "browser_download_url": BASE + "SHA256SUMS", "size": 0},
    ]}
    r.update(over)
    return r


def sums(digest=None, name=EXE_NAME):
    return f"{digest or hashlib.sha256(EXE).hexdigest()}  {name}\n{'0' * 64}  NekoRadar-{NEW}-win64.zip\n".encode()


class FakeResp(io.BytesIO):
    def __init__(self, data, url, length=True):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))} if length else {}
        self._url = url

    def geturl(self):
        return self._url


class Files:
    """Stands in for selfupdate._open: serves bytes by URL, records what was asked."""

    def __init__(self, files, on_read=None):
        self.files, self.asked, self.on_read = files, [], on_read

    def __call__(self, url, timeout=30):
        selfupdate.check_url(url)
        self.asked.append(url)
        resp = FakeResp(self.files[url], url)
        if self.on_read:
            orig = resp.read
            resp.read = lambda n=-1: (self.on_read(), orig(n))[1]
        return resp


class PlanTest(unittest.TestCase):
    def test_finds_installer_and_sums(self):
        p = selfupdate.plan(release(), current="0.1.1")
        self.assertEqual(p["version"], NEW)
        self.assertEqual(p["installer"]["url"], BASE + EXE_NAME)
        self.assertEqual(p["sums"]["url"], BASE + "SHA256SUMS")

    def test_not_newer_is_refused(self):
        for cur in (NEW, "9.0.1", "10.0.0"):
            with self.assertRaisesRegex(UpdateError, "沒有比目前"):
                selfupdate.plan(release(), current=cur)

    def test_missing_sums_is_refused(self):
        r = release(assets=[a for a in release()["assets"] if a["name"] != "SHA256SUMS"])
        with self.assertRaisesRegex(UpdateError, "SHA256SUMS"):
            selfupdate.plan(r, current="0.1.1")

    def test_missing_installer_is_refused(self):
        r = release(assets=[a for a in release()["assets"] if a["name"] != EXE_NAME])
        with self.assertRaisesRegex(UpdateError, "安裝檔"):
            selfupdate.plan(r, current="0.1.1")

    def test_only_this_repos_release_urls(self):
        bad = [
            "http://github.com/Nekoweidayo/NekoRadar/releases/download/v9.0.0/" + EXE_NAME,
            "https://github.com/someone/NekoRadar/releases/download/v9.0.0/" + EXE_NAME,
            "https://evil.example/Nekoweidayo/NekoRadar/releases/download/v9.0.0/" + EXE_NAME,
            "https://github.com.evil.example/Nekoweidayo/NekoRadar/releases/download/v9.0.0/" + EXE_NAME,
            "https://github.com/Nekoweidayo/NekoRadar/releases/download/v8.0.0/" + EXE_NAME,
            "https://x@github.com/Nekoweidayo/NekoRadar/releases/download/v9.0.0/" + EXE_NAME,
            "https://github.com:8443/Nekoweidayo/NekoRadar/releases/download/v9.0.0/" + EXE_NAME,
        ]
        for url in bad:
            r = release()
            r["assets"][0]["browser_download_url"] = url
            with self.assertRaises(UpdateError, msg=url):
                selfupdate.plan(r, current="0.1.1")

    def test_odd_tags_and_drafts(self):
        for tag in ("latest", "v9", "v9.0.0-beta", "v9.0.0/../x", ""):
            with self.assertRaises(UpdateError, msg=tag):
                selfupdate.plan(release(tag_name=tag), current="0.1.1")
        with self.assertRaises(UpdateError):
            selfupdate.plan(release(draft=True), current="0.1.1")
        with self.assertRaises(UpdateError):
            selfupdate.plan(release(prerelease=True), current="0.1.1")

    def test_hosts(self):
        for ok in ("https://github.com/x", "https://release-assets.githubusercontent.com/x",
                   "https://objects.githubusercontent.com/x"):
            selfupdate.check_url(ok)
        for bad in ("http://release-assets.githubusercontent.com/x", "https://raw.githubusercontent.com/x",
                    "https://githubusercontent.com/x", "file:///C:/x.exe", "https://127.0.0.1/x"):
            with self.assertRaises(UpdateError, msg=bad):
                selfupdate.check_url(bad)

    def test_redirects_are_checked(self):
        h = selfupdate._CheckedRedirects()
        req = urllib.request.Request(BASE + EXE_NAME)
        with self.assertRaises(UpdateError):
            h.redirect_request(req, None, 302, "Found", {}, "https://evil.example/setup.exe")
        with self.assertRaises(UpdateError):
            h.redirect_request(req, None, 302, "Found", {}, "http://release-assets.githubusercontent.com/a")
        self.assertIsNotNone(h.redirect_request(req, None, 302, "Found", {}, "https://release-assets.githubusercontent.com/a"))

    def test_parse_sums(self):
        d = hashlib.sha256(b"x").hexdigest()
        self.assertEqual(selfupdate.parse_sums(f"{d.upper()}  a.exe\r\n{d} *b.zip\nnot a line\n"), {"a.exe": d, "b.zip": d})


class LimitsTest(unittest.TestCase):
    """Review: each of these must turn red when its check is removed."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def test_user_password_and_port(self):
        for bad in ("https://user:pw@github.com/Nekoweidayo/NekoRadar/releases/download/v9.0.0/x",
                    "https://user@github.com/x", "https://github.com:8443/Nekoweidayo/NekoRadar/releases/download/v9.0.0/x"):
            with self.assertRaises(UpdateError, msg=bad):
                selfupdate.check_url(bad)
        selfupdate.check_url("https://github.com:443/x")

    def test_final_url_after_redirects_is_checked(self):
        class Opener:
            def open(self, req, timeout=30):
                return FakeResp(b"x", "https://evil.example/setup.exe")
        with mock.patch.object(selfupdate, "_opener", Opener()):
            with self.assertRaises(UpdateError):
                selfupdate._open(BASE + EXE_NAME)

        class Good:
            def open(self, req, timeout=30):
                return FakeResp(b"x", "https://release-assets.githubusercontent.com/a")
        with mock.patch.object(selfupdate, "_opener", Good()):
            self.assertEqual(selfupdate._open(BASE + EXE_NAME).read(), b"x")

    def fetch(self, resp, limit):
        with mock.patch.object(selfupdate, "_open", mock.Mock(return_value=resp)):
            return selfupdate._fetch(BASE + EXE_NAME, self.tmp / "f", limit, threading.Event())

    def test_content_length_over_the_limit(self):
        resp = FakeResp(b"x" * 100, BASE + EXE_NAME)
        resp.read = mock.Mock(side_effect=AssertionError("must stop before reading"))
        with self.assertRaisesRegex(UpdateError, "大小"):
            self.fetch(resp, 99)

    def test_more_bytes_than_the_limit(self):
        resp = FakeResp(b"x" * (200 * 1024), BASE + EXE_NAME, length=False)   # no Content-Length
        with self.assertRaisesRegex(UpdateError, "大小"):
            self.fetch(resp, 100 * 1024)

    def test_second_start_while_downloading(self):
        gate = threading.Event()
        job = selfupdate.Job(lambda exe, v: None)
        with mock.patch.object(selfupdate, "download", side_effect=lambda *a, **k: gate.wait(5) and None), \
                mock.patch.object(threading, "Thread", wraps=threading.Thread) as made:
            first = job.start(release())
            second = job.start(release())
            gate.set()
            job.wait(5)
        self.assertEqual(made.call_count, 1)
        self.assertEqual(first["stage"], second["stage"])
        self.assertIn(second["stage"], ("preparing", "downloading"))


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.p = selfupdate.plan(release(), current="0.1.1")

    def run_download(self, files, cancel=None, progress=None):
        folder = self.tmp / "dl"
        folder.mkdir()
        with mock.patch.object(selfupdate, "_open", Files(files)):
            return folder, selfupdate.download(self.p, cancel or threading.Event(), progress, folder=folder)

    def test_good_download(self):
        seen = []
        folder, exe = self.run_download({BASE + "SHA256SUMS": sums(), BASE + EXE_NAME: EXE},
                                        progress=lambda d, t: seen.append((d, t)))
        self.assertEqual(exe, folder / EXE_NAME)
        self.assertEqual(exe.read_bytes(), EXE)
        self.assertEqual(seen[-1], (len(EXE), len(EXE)))

    def test_hash_mismatch_deletes_everything(self):
        with self.assertRaisesRegex(UpdateError, "對不上"):
            self.run_download({BASE + "SHA256SUMS": sums("ab" * 32), BASE + EXE_NAME: EXE})
        self.assertFalse((self.tmp / "dl").exists())

    def test_tampered_installer_is_refused(self):
        with self.assertRaisesRegex(UpdateError, "對不上"):
            self.run_download({BASE + "SHA256SUMS": sums(), BASE + EXE_NAME: EXE[:-1] + b"!"})
        self.assertFalse((self.tmp / "dl").exists())

    def test_sums_without_the_installer_is_refused(self):
        files = {BASE + "SHA256SUMS": sums(name="NekoRadar-9.0.0-other.exe"), BASE + EXE_NAME: EXE}
        with self.assertRaisesRegex(UpdateError, "官方核對檔（SHA256SUMS）裡沒有"):
            self.run_download(files)
        self.assertFalse((self.tmp / "dl").exists())

    def test_short_download_is_refused(self):
        self.p["installer"]["size"] = len(EXE) + 5
        with self.assertRaisesRegex(UpdateError, "不完整"):
            self.run_download({BASE + "SHA256SUMS": sums(), BASE + EXE_NAME: EXE})
        self.assertFalse((self.tmp / "dl").exists())

    def test_cancel_deletes_the_folder(self):
        cancel = threading.Event()
        files = Files({BASE + "SHA256SUMS": sums(), BASE + EXE_NAME: EXE})
        reads = []

        def after_first_chunk():
            reads.append(1)
            if len(reads) == 3:   # SHA256SUMS: 2 reads; the installer's first chunk, then cancel
                cancel.set()
        files.on_read = after_first_chunk
        folder = self.tmp / "dl"
        folder.mkdir()
        with mock.patch.object(selfupdate, "_open", files), mock.patch.object(selfupdate, "MAX_INSTALLER", 10 ** 9):
            with self.assertRaises(Cancelled):
                selfupdate.download(self.p, cancel, folder=folder)
        self.assertFalse(folder.exists())

    def test_new_folder_is_fresh_and_marked(self):
        a, b = selfupdate.new_folder(), selfupdate.new_folder()
        try:
            self.assertNotEqual(a, b)
            self.assertTrue(a.name.startswith(selfupdate.TEMP_PREFIX))
            self.assertTrue((a / selfupdate.MARKER).is_file())
            self.assertEqual(Path(tempfile.gettempdir()).resolve(), a.parent.resolve())
        finally:
            for d in (a, b):
                __import__("shutil").rmtree(d, ignore_errors=True)

    def test_cleanup_only_takes_old_marked_folders(self):
        old = self.tmp / (selfupdate.TEMP_PREFIX + "old")
        fresh = self.tmp / (selfupdate.TEMP_PREFIX + "fresh")
        unmarked = self.tmp / (selfupdate.TEMP_PREFIX + "someone-else")
        other = self.tmp / "other-old"
        for d in (old, fresh, unmarked, other):
            d.mkdir()
            (d / selfupdate.MARKER).write_text("x")
        (unmarked / selfupdate.MARKER).unlink()
        now = time.time()   # every folder's age is set from this one clock, not left to the disk's
        os.utime(fresh, (now, now))
        for d in (old, unmarked, other):
            os.utime(d, (now - 7200, now - 7200))
        self.assertEqual(selfupdate.cleanup_leftovers(self.tmp), 1)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()),
                         sorted([fresh.name, unmarked.name, other.name]))


class PlainWordsTest(unittest.TestCase):
    """The window shows plain Chinese and what to do next; exception text goes to the log only."""

    def test_reasons_only(self):
        """The window already says 「沒有安裝：」, so the reasons never repeat it; SHA256SUMS is 「官方核對檔」."""
        import re
        src = Path(selfupdate.__file__).read_text(encoding="utf-8")
        msgs = re.findall(r'(?:UpdateError\(f?|error=)"([^"]*)"', src)
        self.assertGreater(len(msgs), 10)
        for m in msgs:
            self.assertNotIn("不會安裝", m)
            self.assertNotIn("不會自動安裝", m)
            self.assertNotIn("不需要安裝", m)
            self.assertEqual(m.count("SHA256SUMS"), m.count("官方核對檔（SHA256SUMS）"), m)
            self.assertNotIn("SHA-256", m)

    def setUp(self):
        self.p = selfupdate.plan(release(), current="0.1.1")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def fetch_error(self, opener):
        with mock.patch.object(selfupdate, "_open", opener), self.assertLogs("nekoradar.selfupdate", "WARNING") as logs:
            with self.assertRaises(UpdateError) as cm:
                selfupdate._fetch(BASE + EXE_NAME, self.tmp / "x", 10 ** 9, threading.Event())
        return str(cm.exception), "\n".join(logs.output)

    def test_network_errors(self):
        import urllib.error
        msg, logged = self.fetch_error(mock.Mock(side_effect=urllib.error.URLError(OSError("[WinError 10061] refused"))))
        self.assertNotIn("WinError", msg)
        self.assertIn("網路", msg)
        self.assertIn("WinError 10061", logged)
        msg, logged = self.fetch_error(mock.Mock(side_effect=urllib.error.HTTPError(BASE, 503, "Service Unavailable", {}, None)))
        self.assertNotIn("503", msg)
        self.assertNotIn("Service", msg)
        self.assertIn("503", logged)

    def test_broken_read(self):
        resp = FakeResp(b"x" * 10, BASE + EXE_NAME)
        resp.read = mock.Mock(side_effect=ConnectionResetError("[WinError 10054] reset by peer"))
        msg, logged = self.fetch_error(mock.Mock(return_value=resp))
        self.assertNotIn("WinError", msg)
        self.assertIn("中斷", msg)
        self.assertIn("10054", logged)

    def test_unexpected_error_in_the_job(self):
        job = selfupdate.Job(lambda exe, v: None)
        with mock.patch.object(selfupdate, "download", side_effect=KeyError("assets")), \
                self.assertLogs("nekoradar.selfupdate", "ERROR"):
            job.start(release())
            job.wait(10)
        st = job.state()
        self.assertEqual(st["stage"], "error")
        self.assertNotIn("KeyError", st["error"])
        self.assertNotIn("assets", st["error"])

    def test_window_never_shows_exception_text(self):
        f = jsrun.function("showUpdate")
        self.assertNotIn("e?.message", f)
        self.assertNotIn("String(e", f)


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dir, ignore_errors=True))
        self.exe = self.dir / EXE_NAME

    def proc(self, exits_after=None):
        """A fake installer process: still running, or ended after `exits_after` polls."""
        p = mock.Mock()
        polls = iter([None] * (exits_after or 0) + [1] * 100) if exits_after is not None else iter([None] * 100)
        p.poll.side_effect = lambda: next(polls)
        return p

    def test_installer_arguments(self):
        self.assertEqual(selfupdate.install_command(self.exe),
                         [str(self.exe), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/RELAUNCH=1",
                          f"/LOG={self.dir / 'install.log'}"])
        popen = mock.Mock(return_value=self.proc())
        selfupdate.launch(self.exe, NEW, popen=popen, sleep=lambda s: None)
        args, kw = popen.call_args
        self.assertEqual(args[0], selfupdate.install_command(self.exe))
        self.assertNotIn("shell", kw)
        self.assertEqual(kw["cwd"], str(self.dir))
        pending = __import__("json").loads((self.dir / selfupdate.PENDING).read_text(encoding="utf-8"))
        self.assertEqual(pending["to"], NEW)

    def test_installer_runs_on_its_own(self):
        """DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP: the installer outlives NekoRadar, no console, no Ctrl+C."""
        popen = mock.Mock(return_value=self.proc())
        with mock.patch.object(selfupdate.sys, "platform", "win32"):
            selfupdate.launch(self.exe, NEW, popen=popen, sleep=lambda s: None)
        flags = popen.call_args.kwargs["creationflags"]
        self.assertEqual(flags & 0x00000008, 0x00000008)    # DETACHED_PROCESS
        self.assertEqual(flags & 0x00000200, 0x00000200)    # CREATE_NEW_PROCESS_GROUP
        self.assertTrue(popen.call_args.kwargs["close_fds"])

    def test_installer_that_ends_at_once_keeps_nekoradar_open(self):
        popen = mock.Mock(return_value=self.proc(exits_after=2))
        with self.assertRaisesRegex(UpdateError, "防毒"):
            selfupdate.launch(self.exe, NEW, popen=popen, sleep=lambda s: None)
        self.assertFalse((self.dir / selfupdate.PENDING).exists())

    def test_installer_that_cannot_start(self):
        with self.assertRaisesRegex(UpdateError, "沒辦法啟動") as cm:
            selfupdate.launch(self.exe, NEW, popen=mock.Mock(side_effect=OSError("[WinError 225] virus")),
                              sleep=lambda s: None)
        self.assertNotIn("WinError", str(cm.exception))
        self.assertFalse((self.dir / selfupdate.PENDING).exists())

    def test_api_does_not_quit_when_the_installer_ended(self):
        from nekoradar.gui.api import Api
        ctl = mock.Mock()
        api = Api(ctl)
        with mock.patch.object(selfupdate, "launch", side_effect=UpdateError("x")), mock.patch("threading.Timer") as t:
            with self.assertRaises(UpdateError):
                api._install_and_quit(self.exe, NEW)
        t.assert_not_called()
        with mock.patch.object(selfupdate, "launch"), mock.patch("threading.Timer") as t:
            api._install_and_quit(self.exe, NEW)
        self.assertIs(t.call_args.args[1], ctl.quit)

    @staticmethod
    def pascal(name):
        """The text of one [Code] function or procedure in installer.iss, up to its closing 「end;」."""
        import re
        iss = (Path(__file__).resolve().parents[1] / "installer.iss").read_text(encoding="utf-8-sig").replace("\r\n", "\n")
        m = re.search(rf"^(?:function|procedure) {name}\(.*?^end;", iss, re.M | re.S)
        assert m, name
        return m.group(0)

    def test_installer_iss_code_sections(self):
        relaunch = self.pascal("RelaunchAfterUpdate")
        self.assertIn("WizardSilent()", relaunch)                         # never for a normal, visible install
        self.assertIn("ExpandConstant('{param:RELAUNCH|0}') = '1'", relaunch)
        prep = self.pascal("PrepareToInstall")
        self.assertRegex(prep, r"if RelaunchAfterUpdate\(\) then\s+WaitForApp\(\);")
        self.assertLess(prep.index("WaitForApp();"), prep.index("StopApp();"))   # wait first, taskkill after
        wait = self.pascal("WaitForApp")
        self.assertIn("CheckForMutexes('Local\\NekoRadar.SingleInstance')", wait)
        self.assertIn("Sleep(500)", wait)
        step = self.pascal("CurStepChanged")
        self.assertIn("InstallDone := True", step)
        self.assertRegex(step, r"if CurStep = ssInstall then\s+InstallStarted := True;")
        deinit = self.pascal("DeinitializeSetup")
        self.assertIn("if InstallDone or not RelaunchAfterUpdate() then", deinit)
        # copying had begun ([InstallDelete] already removed _internal): never open the half-gone old version
        self.assertRegex(deinit, r"if InstallStarted then\s+Exit;")
        self.assertLess(deinit.index("if InstallStarted then"), deinit.index("Exec(Exe"))
        self.assertIn("Exec(Exe, '--update-failed'", deinit)
        exe = self.pascal("InstalledExe")
        self.assertIn("ExpandConstant('{app}')", exe)
        self.assertIn("'InstallLocation'", exe)
        self.assertIn("DirExists(Dir + '_internal')", exe)

    def test_installer_iss_opens_the_old_version_when_it_stops_early(self):
        iss = (Path(__file__).resolve().parents[1] / "installer.iss").read_text(encoding="utf-8-sig")
        for s in ("procedure CurStepChanged(", "ssPostInstall", "procedure DeinitializeSetup(",
                  "if InstallDone or not RelaunchAfterUpdate() then", "'--update-failed'"):
            self.assertIn(s, iss)
        app = (Path(__file__).resolve().parents[1] / "nekoradar" / "gui" / "app.py").read_text(encoding="utf-8")
        self.assertIn('selfupdate.startup(update_failed="--update-failed" in argv,', app)
        self.assertIn('log_dir=paths.home() / "data"', app)

    def test_installer_iss_supports_those_arguments(self):
        iss = (Path(__file__).resolve().parents[1] / "installer.iss").read_text(encoding="utf-8-sig")
        self.assertIn("{param:RELAUNCH|0}", iss)
        self.assertIn("Check: LaunchAfterSilentInstall", iss)
        self.assertIn("CheckForMutexes('Local\\NekoRadar.SingleInstance')", iss)
        app = (Path(__file__).resolve().parents[1] / "nekoradar" / "gui" / "app.py").read_text(encoding="utf-8")
        self.assertIn('"Local\\\\NekoRadar.SingleInstance"', app)   # the same mutex the installer waits for

    def test_installer_iss_opens_nekoradar_after_every_install(self):
        """Normal, over-the-top and silent installs all end with NekoRadar open, never as administrator."""
        import re
        iss = (Path(__file__).resolve().parents[1] / "installer.iss").read_text(encoding="utf-8-sig").replace("\r\n", "\n")
        run = re.search(r"^\[Run\]\n(.*?)(?=^\[)", iss, re.M | re.S).group(1)
        entries = [ln for ln in run.splitlines() if ln.startswith("Filename:")]
        self.assertEqual(len(entries), 2, entries)
        for e in entries:
            self.assertIn('Filename: "{app}\\NekoRadar.exe"', e)
            flags = re.search(r"Flags: ([^;]+)", e).group(1).split()
            self.assertIn("nowait", flags)                 # setup must not wait for the tray app to exit
            self.assertIn("runasoriginaluser", flags)
            self.assertNotIn("runascurrentuser", flags)
            self.assertNotIn("unchecked", flags)           # the last page's box starts ticked
        visible, silent = entries
        self.assertIn("postinstall", visible)
        self.assertIn("skipifsilent", visible)
        self.assertNotIn("skipifsilent", silent)           # the silent one is what runs for /SILENT, /VERYSILENT
        self.assertNotIn("postinstall", silent)
        self.assertIn("Check: LaunchAfterSilentInstall", silent)
        check = self.pascal("LaunchAfterSilentInstall")
        self.assertIn("WizardSilent()", check)             # never both: a visible install has its own box
        self.assertIn("ExpandConstant('{param:NOLAUNCH|0}') <> '1'", check)
        self.assertNotIn("RELAUNCH", check)                # a silent install by hand opens it, too
        self.assertIn("/RELAUNCH=1", selfupdate.INSTALLER_ARGS)   # 下載並安裝 still waits / reopens on failure
        self.assertNotIn("/NOLAUNCH=1", selfupdate.INSTALLER_ARGS)

    def test_app_id_matches_installer_iss(self):
        iss = (Path(__file__).resolve().parents[1] / "installer.iss").read_text(encoding="utf-8-sig")
        app_id = __import__("re").search(r"^AppId=\{(\{[0-9A-F-]+\})$", iss, __import__("re").M).group(1)
        self.assertEqual(selfupdate.APP_ID, app_id)                  # 「{{…}」 in Inno is the literal 「{…}」
        self.assertIn(f"Uninstall\\{app_id}_is1'", iss)              # installer.iss's own lookup, too

    def test_only_the_installed_copy_installs(self):
        where = Path(tempfile.gettempdir()) / "NekoRadarInstalled"
        exe = str(where / "NekoRadar.exe")
        self.assertFalse(selfupdate.can_install(exe, frozen=False, where=where))
        self.assertTrue(selfupdate.can_install(exe, frozen=True, where=where))
        self.assertFalse(selfupdate.can_install(str(Path(tempfile.gettempdir()) / "zip" / "NekoRadar.exe"),
                                                frozen=True, where=where))
        with mock.patch.object(selfupdate, "installed_dir", return_value=None):
            self.assertFalse(selfupdate.can_install(exe, frozen=True))


class StartupTest(unittest.TestCase):
    """The next start after 下載並安裝: say once when it did not finish."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def attempt(self, to, age):
        d = self.tmp / (selfupdate.TEMP_PREFIX + to)
        d.mkdir()
        (d / selfupdate.MARKER).write_text("x")
        (d / selfupdate.PENDING).write_text(__import__("json").dumps({"from": "0.1.1", "to": to, "time": 1000 - age}))
        return d / selfupdate.PENDING

    def test_relaunched_by_the_installer(self):
        p = self.attempt("0.1.2", age=60)
        n = selfupdate.startup(True, self.tmp, now=1000, current="0.1.1")
        self.assertIn("沒有完成", n)
        self.assertIn("0.1.2", n)
        self.assertIn("前往下載", n)
        self.assertFalse(p.exists())
        self.assertIsNone(selfupdate.startup(False, self.tmp, now=1000, current="0.1.1"))  # only once

    def test_notice_wording(self):
        self.assertEqual(selfupdate.failed_notice("0.1.1", "0.1.2"),
                         "上次自動安裝 NekoRadar 0.1.2 沒有完成，已維持原本的 0.1.1 版。"
                         "可以再按一次「下載並安裝」，或改按「前往下載」自己安裝。")
        self.assertTrue(selfupdate.failed_notice("0.1.1").startswith("上次自動安裝新版沒有完成"))

    def test_installer_log_is_kept_before_cleanup(self):
        p = self.attempt("0.1.2", age=7200)
        (p.parent / selfupdate.INSTALL_LOG).write_text("Log opened.\nSetup failed.\nLog closed.\n", encoding="utf-8")
        old = time.time() - 7200
        os.utime(p.parent, (old, old))
        logs = self.tmp / "logs"
        with self.assertLogs("nekoradar.selfupdate", "WARNING") as cm:
            with mock.patch.object(selfupdate, "cleanup_leftovers", wraps=selfupdate.cleanup_leftovers) as clean:
                self.assertIn("沒有完成", selfupdate.startup(True, self.tmp, now=time.time(), current="0.1.1", log_dir=logs))
        clean.assert_called_once()
        self.assertEqual((logs / "install-failed.log").read_text(encoding="utf-8"), "Log opened.\nSetup failed.\nLog closed.\n")
        self.assertIn(str(logs / "install-failed.log"), "\n".join(cm.output))   # the log points at the copy

    def test_flag_without_a_folder_still_says_it(self):
        self.assertIn("沒有完成", selfupdate.startup(True, self.tmp, now=1000, current="0.1.1"))

    def test_install_still_running_is_left_alone(self):
        p = self.attempt("0.1.2", age=60)
        self.assertIsNone(selfupdate.startup(False, self.tmp, now=1000, current="0.1.1"))
        self.assertTrue(p.exists())

    def test_never_finished(self):
        p = self.attempt("0.1.2", age=3600)
        self.assertIn("沒有完成", selfupdate.startup(False, self.tmp, now=1000, current="0.1.1"))
        self.assertFalse(p.exists())

    def test_it_worked(self):
        p = self.attempt("0.1.2", age=60)
        self.assertIsNone(selfupdate.startup(False, self.tmp, now=1000, current="0.1.2"))
        self.assertFalse(p.exists())

    def test_api_gives_the_notice_once(self):
        from nekoradar.gui.api import Api
        api = Api(mock.Mock())
        with mock.patch.object(selfupdate, "NOTICE", "上次自動安裝沒有完成"):
            self.assertEqual(api.update_notice(), "上次自動安裝沒有完成")
            self.assertIsNone(api.update_notice())


class JobTest(unittest.TestCase):
    def job(self, files):
        started = []
        job = selfupdate.Job(lambda exe, version: started.append(exe))
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        patches = [mock.patch.object(selfupdate, "_open", Files(files)),
                   mock.patch.object(selfupdate.tempfile, "tempdir", str(tmp)),
                   mock.patch.object(selfupdate, "__version__", "0.1.1")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return job, started, tmp

    def test_checked_installer_is_started(self):
        job, started, tmp = self.job({BASE + "SHA256SUMS": sums(), BASE + EXE_NAME: EXE})
        job.start(release())
        job.wait(10)
        self.assertEqual(job.state()["stage"], "installing")
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0].read_bytes(), EXE)

    def test_bad_hash_never_starts_anything(self):
        job, started, tmp = self.job({BASE + "SHA256SUMS": sums("cd" * 32), BASE + EXE_NAME: EXE})
        job.start(release())
        job.wait(10)
        st = job.state()
        self.assertEqual((st["stage"], started), ("error", []))
        self.assertIn("對不上", st["error"])
        self.assertEqual(list(tmp.iterdir()), [])

    def test_refused_before_downloading(self):
        job, started, tmp = self.job({})
        with self.assertRaises(UpdateError):
            job.start(release(tag_name="v0.1.1"))
        self.assertEqual(job.state()["stage"], "idle")
        self.assertEqual(list(tmp.iterdir()), [])

    def test_cancel_while_preparing_wins(self):
        job, started, tmp = self.job({BASE + "SHA256SUMS": sums(), BASE + EXE_NAME: EXE})
        self.assertIsNone(job.prepare())
        self.assertEqual(job.prepare()["stage"], "preparing")      # a second window click: already taken
        self.assertEqual(job.cancel()["stage"], "cancelled")
        with mock.patch.object(selfupdate, "download") as dl:
            self.assertEqual(job.start(release(), prepared=True)["stage"], "cancelled")
        dl.assert_not_called()
        self.assertIsNone(job._thread)
        self.assertEqual(started, [])

    def test_cancel_right_after_the_download(self):
        job, started, tmp = self.job({})
        folder = tmp / "dl"
        folder.mkdir()
        (folder / EXE_NAME).write_bytes(EXE)

        def finished_then_cancelled(p, cancel, progress=None, folder_=None):
            job.cancel()
            return folder / EXE_NAME
        with mock.patch.object(selfupdate, "download", side_effect=finished_then_cancelled):
            job.start(release())
            job.wait(10)
        self.assertEqual((job.state()["stage"], started), ("cancelled", []))
        self.assertFalse(folder.exists())

    def test_refused_release_frees_the_job(self):
        job, started, tmp = self.job({})
        job.prepare()
        with self.assertRaises(UpdateError):
            job.start(release(tag_name="v0.0.1"), prepared=True)
        self.assertEqual(job.state()["stage"], "idle")
        self.assertIsNone(job.prepare())

    def test_launch_failure_cleans_up(self):
        files = {BASE + "SHA256SUMS": sums(), BASE + EXE_NAME: EXE}
        job, _, tmp = self.job(files)
        job._on_ready = mock.Mock(side_effect=OSError("blocked"))
        job.start(release())
        job.wait(10)
        self.assertEqual(job.state()["stage"], "error")
        self.assertEqual(list(tmp.iterdir()), [])


class WindowTest(unittest.TestCase):
    """The 有新版 window: 下載並安裝 first, 前往下載 kept, and every stage says something."""

    def test_buttons(self):
        f = jsrun.function("showUpdate")
        for s in ('"下載並安裝"', '"前往下載"', '"取消下載"', "start_update", "update_status", "cancel_update",
                  "u.can_install", "數位簽章"):
            self.assertIn(s, f)

    def test_says_plainly_what_happens(self):
        f = jsrun.function("showUpdate")
        self.assertIn("安裝檔沒有數位簽章，會直接安裝、不會再詢問。", f)   # what really happens: no prompt at all
        self.assertNotIn("安全提醒", f)
        self.assertNotIn("SHA-256", f)

    HARNESS = r"""
class Node { constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.hidden = false; this.disabled = false;
    this.style = {}; this.className = ""; this.textContent = ""; this.on = {}; this.parentElement = null; }
  append(...k) { for (const x of k) { if (x instanceof Node) x.parentElement = this; this.kids.push(x); } }
  setAttribute(k, v) { this.attrs[k] = v; } addEventListener(k, f) { this.on[k] = f; }
  click() { if (!this.disabled && !this.hidden) this.on.click?.(); } }
const document = { createElement: (t) => new Node(t), createTextNode: (t) => { const n = new Node("#text"); n.textContent = t; return n; } };
const label = (b) => b.kids.map((k) => k.textContent).join("");
const realTimeout = setTimeout;
setTimeout = (f, ms) => realTimeout(f, 0);                 // the window polls every 400 ms: make it instant
const tick = (ms = 5) => new Promise((r) => realTimeout(r, ms));
// Wait until cond() holds (at most about 2 s): a fixed wait fails on a busy machine.
const until = async (cond, ms = 2000) => { const end = Date.now() + ms; while (!cond() && Date.now() < end) await tick(); };
let modal = null;
function openModal(title, body, buttons, opts) { modal = { body, buttons, opts, open: true };
  return () => { if (modal.open) { modal.open = false; opts.onClose?.(); } }; }
const notesEl = () => new Node("div"); const call = async () => {}; const toast = () => {};
const counts = { start: 0, status: 0, cancel: 0 };
let startAnswer, statusAnswers = [];
const window = { pywebview: { api: {
  start_update: () => { counts.start++; return new Promise((r) => { startAnswer = r; }); },
  update_status: async () => { counts.status++; return statusAnswers.length > 1 ? statusAnswers.shift() : statusAnswers[0]; },
  cancel_update: async () => { counts.cancel++; return { stage: "cancelled" }; } } } };
const S = { update: { latest: "0.1.2", current: "0.1.1", url: "https://x", can_install: true, notes_blocks: [] } };
const look = () => { const [later, page, cancel, go] = modal.buttons;
  return { later: !later.hidden, page: !page.hidden, cancel: !cancel.hidden, go: !go.hidden, goDisabled: go.disabled,
           cancelLabel: label(cancel), goLabel: go.textContent || label(go), text: modal.body[2].kids[1].textContent }; };
const dl = (done) => ({ stage: "downloading", done, total: 100 });
async function main() {
  const out = {};
  // A: closed while start_update is still asking GitHub
  showUpdate(); modal.buttons[3].click(); await tick();
  out.preparing = look();
  modal.opts.onClose && (modal.open = false, modal.opts.onClose());     // Esc / × / 之後再說
  const cancelsAtClose = counts.cancel;
  startAnswer(dl(10)); await until(() => counts.cancel > cancelsAtClose); await tick(30);
  out.a = { cancelsAtClose, cancels: counts.cancel, status: counts.status };
  // B: a normal run, then closing while it downloads stops the polling
  for (const k in counts) counts[k] = 0;
  showUpdate(); modal.buttons[3].click(); await tick();
  statusAnswers = [dl(30), dl(60)];
  startAnswer(dl(10)); await until(() => counts.status >= 2);
  out.downloading = look();
  modal.open = false; modal.opts.onClose();
  const polled = counts.status; await tick(30);
  out.b = { polledMore: counts.status - polled, cancels: counts.cancel };
  // C: download finished: installing hides everything but the text, and keeps asking
  for (const k in counts) counts[k] = 0;
  showUpdate(); modal.buttons[3].click(); await tick();
  statusAnswers = [{ stage: "installing", done: 100, total: 100 }];
  startAnswer(dl(10)); await until(() => counts.status > 1);
  out.installing = look(); out.c = { ...counts };
  modal.open = false; modal.opts.onClose(); await tick(10);
  // D: the installer ended at once: installing turns to error, which the window must show
  for (const k in counts) counts[k] = 0;
  showUpdate(); modal.buttons[3].click(); await tick();
  const inst = { stage: "installing", done: 100, total: 100 };
  statusAnswers = [inst, inst, { stage: "error", done: 100, total: 100, error: "安裝程式一啟動就結束了（可能被防毒軟體擋下）" }];
  startAnswer(dl(10)); await until(() => look().goLabel === "再試一次"); await tick(30);
  out.failed = look(); out.d = { ...counts };
  modal.open = false; modal.opts.onClose(); await tick(10);
  process.stdout.write(JSON.stringify(out));
}
"""

    @unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
    def test_window_behaviour(self):
        import json
        import subprocess
        src = jsrun.source()
        code = "\n".join([self.HARNESS, jsrun.function("h", src), jsrun.function("updateStatusText", src),
                          jsrun.function("updatePercent", src), jsrun.const("UPDATE_BUSY", src),
                          jsrun.function("showUpdate", src), "main();"])
        run = subprocess.run([jsrun.NODE, "-e", code], capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace")[-800:])
        out = json.loads(run.stdout)
        only_cancel = {"later": False, "page": False, "cancel": True, "go": False}
        # 準備中: the button press shows it at once, and only 取消下載 is left
        self.assertEqual({k: out["preparing"][k] for k in only_cancel}, only_cancel)
        self.assertEqual(out["preparing"]["cancelLabel"], "取消下載")
        self.assertTrue(out["preparing"]["goDisabled"])
        # closed before start_update came back: cancelled when closing and again after it, never polled
        self.assertGreaterEqual(out["a"]["cancelsAtClose"], 1)
        self.assertGreater(out["a"]["cancels"], out["a"]["cancelsAtClose"])
        self.assertEqual(out["a"]["status"], 0)
        # downloading: only 取消下載; closing cancels and the polling stops
        self.assertEqual({k: out["downloading"][k] for k in only_cancel}, only_cancel)
        self.assertGreaterEqual(out["b"]["cancels"], 1)
        self.assertEqual(out["b"]["polledMore"], 0)
        # installing: no buttons to press, and it keeps asking (the job may still turn to error)
        self.assertEqual({k: out["installing"][k] for k in only_cancel},
                         {"later": False, "page": False, "cancel": False, "go": False})
        self.assertGreater(out["c"]["status"], 1)
        # the installer ended at once: the error and 再試一次 show up, the polling stops
        self.assertIn("沒有安裝：安裝程式一啟動就結束了", out["failed"]["text"])
        self.assertEqual({k: out["failed"][k] for k in only_cancel},
                         {"later": True, "page": True, "cancel": False, "go": True})
        self.assertEqual(out["failed"]["goLabel"], "再試一次")
        self.assertEqual(out["d"]["status"], 3)

    @unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
    def test_status_lines(self):
        cases = [[{"stage": "downloading", "done": 1048576, "total": 18 * 1048576}],
                 [{"stage": "installing"}], [{"stage": "cancelled"}],
                 [{"stage": "error", "error": "下載的安裝檔和 SHA256SUMS 對不上"}], [{"stage": "idle"}]]
        out = jsrun.call([jsrun.function("updateStatusText")], "updateStatusText", cases)
        self.assertEqual(out[0], "正在下載 1.0 / 18.0 MB。關閉這個視窗會取消下載。")
        self.assertIn("自動重新開啟", out[1])
        prep = jsrun.call([jsrun.function("updateStatusText")], "updateStatusText", [[{"stage": "preparing"}]])[0]
        self.assertEqual(prep, "準備中：正在向 GitHub 確認新版。關閉這個視窗會取消下載。")
        self.assertIn("已刪除", out[2])
        self.assertIn("對不上", out[3])
        self.assertIn("前往下載", out[3])
        self.assertEqual(out[4], "")
        pct = jsrun.call([jsrun.function("updatePercent")], "updatePercent",
                         [[{"stage": "downloading", "done": 5, "total": 10}], [{"stage": "installing"}],
                          [{"stage": "downloading", "done": 0, "total": 0}]])
        self.assertEqual(pct, [50, 100, 0])


class ApiTest(unittest.TestCase):
    def test_not_installed_copy_gets_a_plain_answer(self):
        from nekoradar.gui.api import Api
        api = Api(mock.Mock())
        with mock.patch.object(selfupdate, "can_install", return_value=False):
            self.assertIn("前往下載", api.start_update()["error"])

    def test_reads_the_release_again_first(self):
        """Never the release from an earlier check: it may have been replaced since (like v0.1.1 was)."""
        from nekoradar import updates
        from nekoradar.gui.api import Api
        api = Api(mock.Mock())
        order = []
        fresh = {"v": release(tag_name="v0.0.1")}          # what an old check left behind: refused

        def check(force=False):
            order.append(("check", force))
            fresh["v"] = release()                          # GitHub now: the newer release
        with mock.patch.object(selfupdate, "can_install", return_value=True), \
                mock.patch.object(updates, "check", side_effect=check), \
                mock.patch.object(updates, "latest_release", side_effect=lambda: order.append("read") or fresh["v"]), \
                mock.patch.object(selfupdate, "download", side_effect=Cancelled()):
            r = api.start_update()
            api._update.wait(5)
        self.assertEqual(order, [("check", True), "read"])
        self.assertEqual(r["version"], NEW)

    def test_closed_while_github_is_asked(self):
        """The window closes (cancel_update) while start_update still reads the release: nothing downloads."""
        from nekoradar import updates
        from nekoradar.gui.api import Api
        api = Api(mock.Mock())
        with mock.patch.object(selfupdate, "can_install", return_value=True), \
                mock.patch.object(updates, "check", side_effect=lambda force: api.cancel_update()), \
                mock.patch.object(updates, "latest_release", return_value=release()), \
                mock.patch.object(selfupdate, "download") as dl:
            self.assertEqual(api.start_update()["stage"], "cancelled")
        dl.assert_not_called()
        self.assertEqual(api.update_status()["stage"], "cancelled")

    def test_github_unreachable_frees_the_job(self):
        from nekoradar import updates
        from nekoradar.gui.api import Api
        api = Api(mock.Mock())
        with mock.patch.object(selfupdate, "can_install", return_value=True), \
                mock.patch.object(updates, "check", side_effect=OSError("[WinError 10051] unreachable")):
            self.assertEqual(api.start_update()["error"], "連不上 GitHub，稍後再試")
        self.assertEqual(api.update_status()["stage"], "idle")

    def test_api_refuses_an_older_release(self):
        from nekoradar import updates
        from nekoradar.gui.api import Api
        api = Api(mock.Mock())
        with mock.patch.object(selfupdate, "can_install", return_value=True), \
                mock.patch.object(updates, "check", return_value={}), \
                mock.patch.object(updates, "latest_release", return_value=release(tag_name="v0.0.1")):
            self.assertIn("沒有比目前", api.start_update()["error"])
        self.assertEqual(api.update_status()["stage"], "idle")


if __name__ == "__main__":
    unittest.main()
