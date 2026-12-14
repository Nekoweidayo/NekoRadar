"""The user's own background picture (nekoradar/gui/background.py), the data server route that hands
it to the window, and the Api methods behind 設定 → 外觀 → 背景."""
import http.client
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (puts the repo on sys.path)
import jsrun
from nekoradar.gui import background
from nekoradar.gui.dataserver import TOKEN_HEADER, DataServer, Raw

try:
    from PIL import Image
except ImportError:  # pillow is in requirements.txt; without it these tests cannot make pictures
    Image = None

PAGE = "http://127.0.0.1:51234"


def picture(path, size=(800, 450), fmt="PNG", mode="RGB", color=(40, 80, 200)):
    Image.new(mode, size, color if mode == "RGB" else (*color, 0) if mode == "RGBA" else 128).save(path, fmt)
    return Path(path)


@unittest.skipUnless(Image, "pillow is not installed")
class InstallTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="nr-bg-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.home = self.dir / "home"
        self.home.mkdir()

    def saved(self):
        with Image.open(background.path(self.home)) as im:
            return im.format, im.size, im.mode

    def test_a_picture_is_shrunk_and_saved_as_a_jpeg(self):
        background.install(picture(self.dir / "big.png", (4000, 2000)), self.home)
        self.assertEqual(self.saved(), ("JPEG", (1920, 960), "RGB"))
        self.assertTrue(background.read(self.home).startswith(b"\xff\xd8\xff"))

    def test_a_small_one_keeps_its_size(self):
        for fmt, ext in (("JPEG", "jpg"), ("WEBP", "webp"), ("BMP", "bmp")):
            background.install(picture(self.dir / f"s.{ext}", (640, 360), fmt), self.home)
            self.assertEqual(self.saved(), ("JPEG", (640, 360), "RGB"), fmt)

    def test_see_through_parts_become_black(self):
        background.install(picture(self.dir / "a.png", (100, 100), mode="RGBA"), self.home)
        with Image.open(background.path(self.home)) as im:
            self.assertLess(sum(im.getpixel((50, 50))), 30)

    def refused(self, src, words):
        old = picture(self.dir / "old.png", (320, 200))
        background.install(old, self.home)
        before = background.path(self.home).read_bytes()
        with self.assertRaises(background.BackgroundError) as e:
            background.install(src, self.home)
        self.assertIn(words, str(e.exception))
        self.assertIsInstance(e.exception, ValueError)          # the bridge shows it as {"error": ...}
        self.assertEqual(background.path(self.home).read_bytes(), before)   # the old one stays

    def test_too_big_a_file(self):
        src = self.dir / "huge.png"
        src.write_bytes(b"\0" * (background.MAX_INPUT + 1))
        self.refused(src, "太大")

    def test_not_a_picture(self):
        src = self.dir / "evil.png"
        src.write_text("<script>alert(1)</script>", encoding="utf-8")
        self.refused(src, "不是能用的圖片")

    def test_a_damaged_picture(self):
        good = picture(self.dir / "good.png", (800, 600)).read_bytes()
        src = self.dir / "cut.png"
        src.write_bytes(good[: len(good) // 3])
        self.refused(src, "不是能用的圖片")

    def test_another_format(self):
        self.refused(picture(self.dir / "a.gif", (200, 200), "GIF", mode="L"), "只能用")

    def test_too_many_pixels(self):
        with mock.patch.object(background, "MAX_PIXELS", 100_000):   # the old one (320 x 200) still fits
            self.refused(picture(self.dir / "wide.png", (400, 300)), "像素太多")

    def test_too_small(self):
        self.refused(picture(self.dir / "dot.png", (8, 8)), "太小")

    def test_empty_and_missing_files(self):
        empty = self.dir / "empty.png"
        empty.write_bytes(b"")
        self.refused(empty, "空的")
        self.refused(self.dir / "nope.png", "讀不到")

    def test_read_only_gives_what_install_made(self):
        self.assertIsNone(background.read(self.home))                      # none yet
        background.path(self.home).write_bytes(b"\x89PNG not ours")
        self.assertIsNone(background.read(self.home))                      # not a JPEG: default background
        background.path(self.home).write_bytes(b"\xff\xd8\xff" + b"\0" * background.MAX_STORED)
        self.assertIsNone(background.read(self.home))                      # bigger than install ever writes

    def test_remove(self):
        background.install(picture(self.dir / "p.png"), self.home)
        background.remove(self.home)
        background.remove(self.home)   # twice is fine
        self.assertFalse(background.path(self.home).exists())


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.answer = None
        self.srv = DataServer({"background": lambda q: self.answer}).start()
        self.srv.allow_origin(PAGE)
        self.addCleanup(self.srv.stop)

    def ask(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=5)
        self.addCleanup(conn.close)
        conn.putrequest("GET", "/background", skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", self.srv.host)
        conn.putheader("Origin", PAGE)
        conn.putheader(TOKEN_HEADER, self.srv.token)
        conn.endheaders()
        r = conn.getresponse()
        return r, r.read()

    def test_the_picture_goes_out_as_it_is(self):
        self.answer = Raw(b"\xff\xd8\xff-jpeg-bytes", "image/jpeg")
        r, body = self.ask()
        self.assertEqual((r.status, body), (200, b"\xff\xd8\xff-jpeg-bytes"))
        self.assertEqual(r.getheader("Content-Type"), "image/jpeg")
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(r.getheader("Access-Control-Allow-Origin"), PAGE)

    def test_no_picture_is_not_found(self):
        r, _ = self.ask()
        self.assertEqual(r.status, 404)


@unittest.skipUnless(Image, "pillow is not installed")
class ApiTest(unittest.TestCase):
    def setUp(self):
        from nekoradar.gui.api import Api, data_routes
        self.dir = Path(tempfile.mkdtemp(prefix="nr-bg-api-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        test = self

        class Window:
            picked = None

            def create_file_dialog(self, kind, allow_multiple=False, file_types=()):
                test.dialog = (allow_multiple, file_types)
                return self.picked

        class Ctl:
            home = self.dir
            ui = {"background": "stars"}
            window = Window()

            def save_ui(self, patch):
                self.ui = {**self.ui, **patch}

        self.ctl = Ctl()
        self.api = Api(self.ctl)
        self.route = data_routes(self.api)["background"]
        webview = mock.MagicMock()
        patcher = mock.patch.dict("sys.modules", {"webview": webview})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_pick_then_remove(self):
        self.ctl.window.picked = (str(picture(self.dir / "mine.png")),)
        self.assertEqual(self.api.choose_background(), {"ok": True, "rev": 1})
        self.assertEqual(self.dialog, (False, background.DIALOG_TYPES))
        self.assertEqual((self.ctl.ui["background"], self.ctl.ui["background_rev"]), ("custom", 1))
        self.assertTrue(self.route({}).body.startswith(b"\xff\xd8\xff"))
        self.assertEqual(self.api.choose_background()["rev"], 2)             # a new one: fetched again
        self.assertEqual(self.api.remove_background(), {"ok": True})
        self.assertEqual(self.ctl.ui["background"], "stars")
        self.assertIsNone(self.route({}))

    def test_cancel_changes_nothing(self):
        self.assertEqual(self.api.choose_background(), {"cancelled": True})
        self.assertEqual(self.ctl.ui, {"background": "stars"})

    def test_a_bad_file_is_an_error_and_changes_nothing(self):
        bad = self.dir / "bad.jpg"
        bad.write_text("not a picture", encoding="utf-8")
        self.ctl.window.picked = (str(bad),)
        self.assertIn("不是能用的圖片", self.api.choose_background()["error"])
        self.assertEqual(self.ctl.ui, {"background": "stars"})
        self.assertIsNone(self.route({}))

    def test_no_window_yet(self):
        self.ctl.window = None
        self.assertIn("error", self.api.choose_background())


WINDOW = """
const root = { dataset: {}, style: { props: {}, setProperty(k, v) { this.props[k] = v; } } };
const document = { documentElement: root };
const toasts = []; const toast = (m) => toasts.push(m);
let answer = null, made = 0, revoked = 0, decodes = true;
const window = { pywebview: { api: { data_endpoint: async () => ({ url: "http://127.0.0.1:5", token: "T", header: "H" }) } } };
globalThis.fetch = async () => answer;
globalThis.URL = class extends URL {};
URL.createObjectURL = () => `blob:${++made}`; URL.revokeObjectURL = () => { revoked++; };
globalThis.Image = class { decode() { return decodes ? Promise.resolve() : Promise.reject(new Error("bad")); } };
let dataEndpoint = null;
const S = { ui: {} };
const jpeg = { ok: true, blob: async () => ({ type: "image/jpeg" }) };
"""


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class WindowSideTest(unittest.TestCase):
    def run_js(self, script):
        src = jsrun.source()
        return jsrun.run("\n".join([WINDOW, jsrun.const("bgKind", src), "let bgShown = { rev: null, url: null, warned: false };",
                                    jsrun.function("applyBackground", src), jsrun.function("backgroundUrl", src), script]))

    def test_stars_by_default_and_plain(self):
        got = self.run_js("""await applyBackground(); const a = root.dataset.bg;
            S.ui = { background: "plain" }; await applyBackground(); const b = root.dataset.bg;
            S.ui = { background: "something else" }; await applyBackground();
            done([a, b, root.dataset.bg, made]);""")
        self.assertEqual(got, ["stars", "plain", "stars", 0])     # nothing fetched for those

    def test_own_picture_shown_and_fetched_once_per_change(self):
        got = self.run_js("""answer = jpeg; S.ui = { background: "custom", background_rev: 1 };
            await applyBackground(); await applyBackground();
            const first = [root.dataset.bg, root.style.props["--bg-image"], made];
            S.ui = { background: "custom", background_rev: 2 }; await applyBackground();
            done({ first, then: [root.style.props["--bg-image"], made, revoked], toasts });""")
        self.assertEqual(got["first"], ["custom", 'url("blob:1")', 1])
        self.assertEqual(got["then"], ['url("blob:2")', 2, 1])          # the old one is let go
        self.assertEqual(got["toasts"], [])

    def test_a_missing_or_broken_picture_falls_back_to_the_stars_and_says_so_once(self):
        got = self.run_js("""S.ui = { background: "custom", background_rev: 1 };
            answer = { ok: false }; await applyBackground(); const missing = root.dataset.bg;
            answer = { ok: true, blob: async () => ({ type: "text/html" }) }; S.ui.background_rev = 2; await applyBackground();
            answer = jpeg; decodes = false; S.ui.background_rev = 3; await applyBackground();
            done({ missing, after: root.dataset.bg, toasts: toasts.length, revoked });""")
        self.assertEqual(got["missing"], "stars")
        self.assertEqual(got["after"], "stars")
        self.assertEqual(got["toasts"], 1)
        self.assertEqual(got["revoked"], 1)                               # the one that did not decode


if __name__ == "__main__":
    unittest.main()
