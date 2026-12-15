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
from nekoradar.gui.dataserver import NOT_FOUND, TOKEN_HEADER, DataServer, Raw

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

    def test_16_bit_greyscale_and_a_camera_mpo(self):
        grey = self.dir / "deep.png"
        Image.new("I;16", (300, 200), 40000).save(grey)
        background.install(grey, self.home)
        with Image.open(background.path(self.home)) as im:
            self.assertEqual((im.mode, im.size), ("RGB", (300, 200)))
            self.assertGreater(im.getpixel((10, 10))[0], 120)            # 40000 of 65535 stays a mid grey, not white
            self.assertLess(im.getpixel((10, 10))[0], 190)
        mpo = self.dir / "camera.mpo"
        frames = [Image.new("RGB", (320, 240), (200, 30, 30)), Image.new("RGB", (320, 240), (30, 30, 200))]
        frames[0].save(mpo, "MPO", save_all=True, append_images=frames[1:])
        with Image.open(mpo) as im:
            self.assertEqual(im.format, "MPO")
        background.install(mpo, self.home)
        self.assertEqual(self.saved(), ("JPEG", (320, 240), "RGB"))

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
        self.answer = NOT_FOUND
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
        self.assertEqual((self.ctl.ui["background"], self.ctl.ui["background_rev"]), ("stars", 0))   # no stale rev left
        self.assertIs(self.route({}), NOT_FOUND)

    def test_cancel_changes_nothing(self):
        self.assertEqual(self.api.choose_background(), {"cancelled": True})
        self.assertEqual(self.ctl.ui, {"background": "stars"})

    def test_a_bad_file_is_an_error_and_changes_nothing(self):
        bad = self.dir / "bad.jpg"
        bad.write_text("not a picture", encoding="utf-8")
        self.ctl.window.picked = (str(bad),)
        self.assertIn("不是能用的圖片", self.api.choose_background()["error"])
        self.assertEqual(self.ctl.ui, {"background": "stars"})
        self.assertIs(self.route({}), NOT_FOUND)

    def test_the_settings_say_whether_a_picture_is_saved(self):
        self.ctl.raw = {}
        self.assertFalse(self.api.get_config()["has_background"])
        self.ctl.window.picked = (str(picture(self.dir / "mine.png")),)
        self.api.choose_background()
        self.assertTrue(self.api.get_config()["has_background"])
        self.api.remove_background()
        self.assertFalse(self.api.get_config()["has_background"])

    def test_no_window_yet(self):
        self.ctl.window = None
        self.assertIn("error", self.api.choose_background())


WINDOW = """
const root = { dataset: {}, style: { props: {}, setProperty(k, v) { this.props[k] = v; }, removeProperty(k) { delete this.props[k]; } } };
const document = { documentElement: root };
const toasts = []; const toast = (m) => toasts.push(m);
let answer = null, made = 0, revoked = 0, decodes = true, server = true, fetched = 0;
const window = { pywebview: { api: { data_endpoint: async () => (server ? { url: "http://127.0.0.1:5", token: "T", header: "H" } : {}) } } };
globalThis.fetch = async (url, opts) => { fetched++; lastFetch = [String(url), opts.headers]; return answer; };
let lastFetch = null;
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
                                    *[jsrun.function(n, src) for n in ("dataServer", "dataFetch", "applyBackground",
                                                                         "backgroundUrl", "dropBackground")], script]))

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
            done({ first, then: [root.style.props["--bg-image"], made, revoked], toasts, asked: lastFetch });""")
        self.assertEqual(got["first"], ["custom", 'url("blob:1")', 1])
        self.assertEqual(got["asked"], ["http://127.0.0.1:5/background", {"H": "T"}])   # through the data server, with its token
        self.assertEqual(got["then"], ['url("blob:2")', 2, 1])          # the old one is let go
        self.assertEqual(got["toasts"], [])

    def test_a_missing_or_broken_picture_falls_back_to_the_stars_and_says_so_once(self):
        got = self.run_js("""S.ui = { background: "custom", background_rev: 1 };
            answer = { ok: false }; await applyBackground(); const missing = root.dataset.bg;
            answer = { ok: true, blob: async () => ({ type: "text/html" }) }; S.ui.background_rev = 2; await applyBackground();
            const html = [root.dataset.bg, made];
            answer = jpeg; decodes = false; S.ui.background_rev = 3; await applyBackground();
            done({ missing, html, after: root.dataset.bg, toasts: toasts.length, revoked });""")
        self.assertEqual(got["missing"], "stars")
        self.assertEqual(got["html"], ["stars", 0])                       # not a JPEG: never made into a picture
        self.assertEqual(got["after"], "stars")
        self.assertEqual(got["toasts"], 1)
        self.assertEqual(got["revoked"], 1)                               # the one that did not decode


    def test_no_data_server_just_the_stars_without_a_warning(self):
        got = self.run_js("""server = false; S.ui = { background: "custom", background_rev: 1 };
            await applyBackground(); done([root.dataset.bg, toasts.length, fetched]);""")
        self.assertEqual(got, ["stars", 0, 0])

    def test_removing_lets_the_picture_go(self):
        got = self.run_js("""answer = jpeg; S.ui = { background: "custom", background_rev: 1 }; await applyBackground();
            dropBackground(); S.ui = { background: "stars", background_rev: 0 }; await applyBackground();
            done([revoked, root.style.props["--bg-image"] || null, bgShown.url, root.dataset.bg]);""")
        self.assertEqual(got, [1, None, None, "stars"])


CTL = """
const S = { ui: { background: "stars" }, hasBackground: false };
const asked = []; let answers = {}; let redrawn = 0, saved = [];
const call = async (name) => { asked.push(name); const a = answers[name]; if (a instanceof Error) throw a; return a; };
const saveUi = async (p) => { saved.push(p); S.ui = { ...S.ui, ...p }; };
const applyTheme = () => {}, rerender = () => { redrawn++; }, dropBackground = () => { asked.push("drop"); };
const settle = () => new Promise((r) => setTimeout(r, 0));
const pick = (el, v) => el.all((k) => k.tag === "select")[0].on.change({ target: { value: v } });
const button = (el, words) => el.all((k) => k.tag === "button" && text(k) === words)[0];
"""


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class SettingsRowTest(unittest.TestCase):
    def run_js(self, script):
        from test_timeline import FAKE_DOM
        src = jsrun.source()
        body = FAKE_DOM.replace("const call = async", "const _call = async").replace("const toast =", "const _toast =")
        return jsrun.run("\n".join([body, "const toasts2 = []; const toast = (m) => toasts2.push(m);",
                                    jsrun.const("BACKGROUNDS", src), jsrun.const("bgKind", src), CTL,
                                    *[jsrun.function(n, src) for n in ("h", "select", "backgroundCtl")], script]))

    def test_custom_without_a_picture_asks_for_one_and_cancel_leaves_it(self):
        got = self.run_js("""answers.choose_background = { cancelled: true };
            pick(backgroundCtl(S.ui), "custom"); await settle();
            done({ asked, saved, ui: S.ui, redrawn });""")
        self.assertEqual(got["asked"], ["choose_background"])
        self.assertEqual(got["saved"], [])                                 # nothing stored: the row is drawn again as it was
        self.assertEqual(got["ui"], {"background": "stars"})
        self.assertEqual(got["redrawn"], 1)

    def test_picked_then_removed_then_custom_asks_again(self):
        got = self.run_js("""answers.choose_background = { ok: true, rev: 1 }; answers.remove_background = { ok: true };
            pick(backgroundCtl(S.ui), "custom"); await settle();
            const after = [S.ui.background, S.ui.background_rev, S.hasBackground];
            const row = backgroundCtl(S.ui); const buttons = row.all((k) => k.tag === "button").map(text);
            button(row, "移除圖片").click(); await settle();
            const removed = [S.ui.background, S.ui.background_rev, S.hasBackground];
            pick(backgroundCtl(S.ui), "plain"); pick(backgroundCtl(S.ui), "custom"); await settle();
            done({ after, buttons, removed, asked, saved });""")
        self.assertEqual(got["after"], ["custom", 1, True])
        self.assertEqual(got["buttons"], ["換一張…", "移除圖片"])
        self.assertEqual(got["removed"], ["stars", 0, False])
        self.assertEqual(got["asked"], ["choose_background", "remove_background", "drop", "choose_background"])
        self.assertEqual(got["saved"], [{"background": "plain"}])

    def test_with_a_picture_saved_custom_is_just_chosen(self):
        got = self.run_js("""S.hasBackground = true; S.ui.background_rev = 3;
            pick(backgroundCtl(S.ui), "custom"); await settle(); done({ asked, saved });""")
        self.assertEqual(got, {"asked": [], "saved": [{"background": "custom"}]})


class DrawnBackgroundsTest(unittest.TestCase):
    """設定 → 外觀 → 背景 has drawn ones besides 星空: CSS gradients on the one fixed layer, no picture
    file, no animation, made for both themes."""
    DRAWN = ["stars", "aurora", "nebula", "waves", "grid", "snow"]

    def setUp(self):
        import re
        self.re = re
        web = jsrun.APP_JS.parent
        self.css = re.sub(r"/\*.*?\*/", "", (web / "style.css").read_text(encoding="utf-8"), flags=re.S)

    def test_the_list_and_what_the_window_accepts_agree(self):
        src = jsrun.source()
        got = jsrun.run("\n".join([jsrun.const("BACKGROUNDS", src), jsrun.const("bgKind", src),
                                   "done([BACKGROUNDS, BACKGROUNDS.map(([k]) => bgKind({ background: k })), bgKind({ background: 'nope' })]);"]))
        keys = [k for k, _ in got[0]]
        self.assertEqual(keys, self.DRAWN + ["plain", "custom"])
        self.assertEqual([n for _, n in got[0]], ["星空", "極光", "星雲", "漸層波紋", "幾何網格", "雪夜", "純色", "自訂圖片"])
        self.assertEqual(got[1], keys)                                       # each one picked is the one shown
        self.assertEqual(got[2], "stars")

    def test_each_is_gradients_on_the_fixed_layer_only(self):
        for kind in self.DRAWN:
            m = self.re.search(r'\[data-bg="%s"\] #backdrop \{([^}]*)\}' % kind, self.css)
            self.assertIsNotNone(m, kind)
            rule = m.group(1)
            self.assertIn("gradient(", rule, kind)
            for banned in ("url(", "animation", "filter", "fixed"):         # no picture, nothing moving or blurred
                self.assertNotIn(banned, rule, kind)
        self.assertRegex(self.css, r"#backdrop \{ position: fixed; inset: 0; z-index: 0; pointer-events: none; contain: strict;")
        self.assertFalse(self.re.search(r"\[data-bg=\"(aurora|nebula|waves|grid|snow)\"\] (?!#backdrop)", self.css))   # nothing else changes

    def test_their_colours_are_set_for_both_themes(self):
        blocks = {t: self.re.search(r'\[data-theme="%s"\]\s*\{([^}]*)\}' % t, self.css).group(1) for t in ("dark", "light")}
        used = set(self.re.findall(r"var\((--(?:au|neb|wave|grid|snow)[\w-]*)\)", self.css))
        self.assertGreater(len(used), 10)
        for theme, block in blocks.items():
            missing = [v for v in used if v + ":" not in block]
            self.assertEqual(missing, [], theme)


if __name__ == "__main__":
    unittest.main()
