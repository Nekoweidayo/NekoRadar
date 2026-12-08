import unittest

from nekodeals.net import HttpError
from nekodeals.rules import RuleError, compile_expr, eval_expr
from nekodeals.steam_account import Response, SteamAccount
from nekodeals.store import Store


class SecurityTest(unittest.TestCase):
    def test_only_own_pages_load_in_window(self):
        from nekodeals.gui.app import _is_own_page
        self.assertTrue(_is_own_page("http://127.0.0.1:51234/index.html"))
        self.assertTrue(_is_own_page("file:///C:/NekoDeals/nekodeals/gui/web/index.html"))
        for bad in ("https://evil.example/", "http://127.0.0.1.evil.example/", "http://localhost.evil/",
                    "javascript:alert(1)", "data:text/html,<b>x</b>"):
            self.assertFalse(_is_own_page(bad), bad)

    def test_webhook_token_not_in_errors(self):
        e = HttpError("https://discord.com/api/webhooks/123/SECRET-TOKEN?wait=true", 404, "Not Found")
        self.assertNotIn("SECRET", str(e))
        self.assertNotIn("123", str(e))
        self.assertIn("discord.com", str(e))

    def test_only_web_urls_are_requested(self):
        from nekodeals.net import Http
        for bad in ("file:///C:/Windows/win.ini", "ftp://x/y", "C:/secret.txt"):
            with self.assertRaises(HttpError):
                Http(retries=0).request(bad)

    def test_powershell_full_path(self):
        from nekodeals.notifiers.toast import _powershell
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
