import unittest

from nekoradar.net import HttpError
from nekoradar.rules import RuleError, compile_expr, eval_expr
from nekoradar.steam_account import Response, SteamAccount
from nekoradar.store import Store


class SecurityTest(unittest.TestCase):
    def test_only_own_pages_load_in_window(self):
        from nekoradar.gui.app import _is_own_page
        self.assertTrue(_is_own_page("http://127.0.0.1:51234/index.html"))
        self.assertTrue(_is_own_page("file:///C:/NekoRadar/nekoradar/gui/web/index.html"))
        for bad in ("https://evil.example/", "http://127.0.0.1.evil.example/", "http://localhost.evil/",
                    "javascript:alert(1)", "data:text/html,<b>x</b>"):
            self.assertFalse(_is_own_page(bad), bad)

    def test_webhook_token_not_in_errors(self):
        e = HttpError("https://discord.com/api/webhooks/123/SECRET-TOKEN?wait=true", 404, "Not Found")
        self.assertNotIn("SECRET", str(e))
        self.assertNotIn("123", str(e))
        self.assertIn("discord.com", str(e))

    def test_only_web_urls_are_requested(self):
        from nekoradar.net import Http
        for bad in ("file:///C:/Windows/win.ini", "ftp://x/y", "C:/secret.txt"):
            with self.assertRaises(HttpError):
                Http(retries=0).request(bad)

    def test_powershell_full_path(self):
        from nekoradar.notifiers.toast import _powershell
        self.assertTrue(_powershell().lower().endswith("/".join(["system32", "windowspowershell", "v1.0", "powershell.exe"]).replace("/", chr(92))))

    def test_huge_repeat_refused(self):
        with self.assertRaises(RuleError):
            eval_expr(compile_expr("'a' * 100000000 == ''"), {})
        self.assertTrue(eval_expr(compile_expr("'ab' * 2 == 'abab'"), {}))

    def test_sign_in_only_sent_to_steam_store(self):
        sent = []

        def transport(method, url, form, headers):
            sent.append(url)
            if "finalizelogin" in url:
                return Response(200, {}, b'{"steamID":"1","transfer_info":['
                                         b'{"url":"https://store.steampowered.com.evil.example/x","params":{}},'
                                         b'{"url":"http://store.steampowered.com/x","params":{}}]}')
            return Response(500, {}, b"")

        acc = SteamAccount(Store(":memory:"), transport)
        self.assertIsNone(acc._finalize_login("token", {"sessionid": "s", "steamid": "1"}))
        self.assertEqual(sent, ["https://login.steampowered.com/jwt/finalizelogin"])


if __name__ == "__main__":
    unittest.main()


class OpenBaseGameTest(unittest.TestCase):
    """steam_open_base_game: the page names a giveaway; the app id comes from the saved deal."""

    def setUp(self):
        from unittest import mock
        from nekoradar.gui.api import Api
        from nekoradar.models import Deal
        from nekoradar.store import Store
        self.store = Store(":memory:")
        dlc = Deal(store="steam", id="3", title="Pack", kind="dlc", price_final=0, price_original=100,
                   discount_pct=100, free_to_keep=True, ends_at=4_000_000_000,
                   extra={"steam_appid": 3, "steam_packageid": 7, "steam_parent_appid": 99})
        game = Deal(store="steam", id="5", title="Game", ends_at=4_000_000_000, extra={"steam_appid": 5})
        zero = Deal(store="steam", id="6", title="Zero", kind="dlc", price_final=0, price_original=100,
                    discount_pct=100, free_to_keep=True, ends_at=4_000_000_000,
                    extra={"steam_appid": 6, "steam_packageid": 8, "steam_parent_appid": 0})
        negative = Deal(store="steam", id="7", title="Neg", kind="dlc", price_final=0, price_original=100,
                        discount_pct=100, free_to_keep=True, ends_at=4_000_000_000,
                        extra={"steam_appid": 7, "steam_packageid": 9, "steam_parent_appid": -5})
        epic = Deal(store="epic", id="x", title="Epic DLC", kind="dlc", price_final=0, price_original=100,
                    discount_pct=100, free_to_keep=True, ends_at=4_000_000_000, extra={"steam_parent_appid": 99})
        paid = Deal(store="steam", id="9", title="Paid DLC", kind="dlc", price_final=50, price_original=100,
                    discount_pct=50, ends_at=4_000_000_000, extra={"steam_appid": 9, "steam_parent_appid": 99})
        zero_text = Deal(store="steam", id="10", title="Zero text", kind="dlc", price_final=0, price_original=100,
                         discount_pct=100, free_to_keep=True, ends_at=4_000_000_000,
                         extra={"steam_appid": 10, "steam_packageid": 11, "steam_parent_appid": "0"})
        not_zero = Deal(store="steam", id="12", title="Odd price", kind="dlc", price_final=5, price_original=100,
                        discount_pct=95, free_to_keep=True, ends_at=4_000_000_000,
                        extra={"steam_appid": 12, "steam_packageid": 13, "steam_parent_appid": 99})
        self.store.save_deals("s", [dlc, game, zero, negative, paid, zero_text, not_zero], 1)
        self.store.save_deals("e", [epic], 1)
        app = mock.Mock(store=self.store)
        self.api = Api(mock.Mock(require_app=lambda: app))
        self.opened = []
        self.patch = mock.patch("os.startfile", self.opened.append, create=True)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.store.close()

    def test_opens_the_parent_of_a_saved_dlc(self):
        self.assertIs(self.api.steam_open_base_game("steam:3"), True)
        self.assertEqual(self.opened, ["steam://run/99"])

    def test_anything_else_opens_nothing(self):
        for key in ("steam:5", "steam:404", "steam://run/1", 99, None,
                    "steam:6", "steam:7", "epic:x", "steam:9",    # appid 0 / negative, other store, not a giveaway
                    "steam:10", "steam:12"):                     # parent "0" as text; free_to_keep but not price 0
            self.assertIn("error", self.api.steam_open_base_game(key))
        self.assertEqual(self.opened, [])
        self.assertFalse(hasattr(self.api, "steam_open_game"))       # no way to pass a raw app id
