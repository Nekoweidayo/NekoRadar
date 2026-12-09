"""Local Steam account detection, with fake registry and file readers only."""
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (puts the repo on sys.path)

from nekoradar import local_steam

A, B = "76561197960265729", "76561197960265730"

TWO_USERS = f'''"users"
{{
\t"{A}"
\t{{
\t\t"AccountName"\t\t"old_account"
\t\t"PersonaName"\t\t"Old \\"Neko\\""
\t\t"MostRecent"\t\t"0"
\t\t"Timestamp"\t\t"1700000000"
\t}}
\t"{B}"
\t{{
\t\t"AccountName"\t\t"neko_main"
\t\t"PersonaName"\t\t"貓"
\t\t"RememberPassword"\t\t"1"
\t\t"MostRecent"\t\t"1"
\t\t"Timestamp"\t\t"1600000000"
\t}}
}}
'''


def reg(values):
    calls = []

    def read(subkey, name):
        calls.append((subkey, name))
        return values.get((subkey, name))
    read.calls = calls
    return read


def files(content):
    opened = []

    def read(path):
        opened.append(Path(path))
        if isinstance(content, Exception):
            raise content
        return content
    read.opened = opened
    return read


STEAM = {(local_steam.STEAM_KEY, "SteamPath"): "c:/program files (x86)/steam"}


class ParseVdf(unittest.TestCase):
    def test_nested_blocks_and_escapes(self):
        data = local_steam.parse_vdf(TWO_USERS)
        self.assertEqual(data["users"][B]["AccountName"], "neko_main")
        self.assertEqual(data["users"][A]["PersonaName"], 'Old "Neko"')

    def test_comments_and_unquoted_tokens(self):
        data = local_steam.parse_vdf('// header\nusers { 123 { AccountName x } }')
        self.assertEqual(data, {"users": {"123": {"AccountName": "x"}}})

    def test_malformed(self):
        for bad in ['"users" {', '"users" { "a" "b" } }', '"users" { "a" }', '"a', '{ "a" "b" }', '"key"']:
            with self.subTest(bad=bad), self.assertRaises(local_steam.VdfError):
                local_steam.parse_vdf(bad)


class Detect(unittest.TestCase):
    def test_reads_loginusers_under_steam_path(self):
        f = files(TWO_USERS)
        r = local_steam.detect(reg(STEAM), f)
        self.assertEqual(r, {"steamid": B, "account_name": "neko_main"})
        self.assertEqual(f.opened, [Path("c:/program files (x86)/steam/config/loginusers.vdf")])

    def test_only_account_fields_come_back(self):
        r = local_steam.detect(reg(STEAM), files(TWO_USERS))
        self.assertEqual(set(r), {"steamid", "account_name"})

    def test_most_recent_wins_over_newer_timestamp(self):
        self.assertEqual(local_steam.detect(reg(STEAM), files(TWO_USERS))["steamid"], B)

    def test_no_most_recent_uses_newest_timestamp(self):
        text = TWO_USERS.replace('"MostRecent"\t\t"1"', '"MostRecent"\t\t"0"')
        self.assertEqual(local_steam.detect(reg(STEAM), files(text))["steamid"], A)

    def test_lowercase_mostrecent_key(self):
        text = TWO_USERS.replace('"MostRecent"\t\t"1"', '"mostrecent"\t\t"1"')
        self.assertEqual(local_steam.detect(reg(STEAM), files(text))["steamid"], B)

    def test_running_client_account_wins(self):
        active = {**STEAM, (local_steam.ACTIVE_KEY, "ActiveUser"): int(A) - local_steam.STEAMID64_BASE}
        self.assertEqual(local_steam.detect(reg(active), files(TWO_USERS)),
                         {"steamid": A, "account_name": "old_account"})

    def test_running_client_account_missing_from_file(self):
        active = {(local_steam.ACTIVE_KEY, "ActiveUser"): 12345}
        r = local_steam.detect(reg(active), files(OSError("no file")))
        self.assertEqual(r, {"steamid": str(local_steam.STEAMID64_BASE + 12345), "account_name": ""})

    def test_active_user_zero_means_not_running(self):
        active = {**STEAM, (local_steam.ACTIVE_KEY, "ActiveUser"): 0}
        self.assertEqual(local_steam.detect(reg(active), files(TWO_USERS))["steamid"], B)

    def test_no_steam_installed(self):
        f = files(TWO_USERS)
        self.assertIsNone(local_steam.detect(reg({}), f))
        self.assertEqual(f.opened, [])

    def test_missing_file(self):
        self.assertIsNone(local_steam.detect(reg(STEAM), files(FileNotFoundError("gone"))))

    def test_malformed_file(self):
        for bad in ['"users" {', "", '"users" "flat"', '"users" { "123" { "AccountName" "x" } }',
                    '"users" { "notanid" { "AccountName" "x" "MostRecent" "1" } }']:
            with self.subTest(bad=bad):
                self.assertIsNone(local_steam.detect(reg(STEAM), files(bad)))

    def test_undecodable_file(self):
        self.assertIsNone(local_steam.detect(reg(STEAM), files(UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"))))

    def test_registry_reader_crashing(self):
        def boom(subkey, name):
            raise RuntimeError("registry broke")
        self.assertIsNone(local_steam.detect(boom, files(TWO_USERS)))

    def test_odd_registry_types(self):
        odd = {(local_steam.STEAM_KEY, "SteamPath"): 7, (local_steam.ACTIVE_KEY, "ActiveUser"): "12"}
        self.assertIsNone(local_steam.detect(reg(odd), files(TWO_USERS)))

    def test_never_asks_for_credentials(self):
        r, f = reg(STEAM), files(TWO_USERS)
        local_steam.detect(r, f)
        self.assertEqual({k for k, _ in r.calls}, {local_steam.STEAM_KEY, local_steam.ACTIVE_KEY})
        self.assertEqual({n for _, n in r.calls}, {"SteamPath", "ActiveUser"})
        self.assertTrue(all(p.name == "loginusers.vdf" for p in f.opened))

    def test_real_reader_refuses_other_files_without_opening_them(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            for name in ("local.vdf", "config.vdf", "ssfn123"):
                path = Path(d) / name
                path.write_text('"ConnectCache" { "x" "secret" }', encoding="utf-8")   # exists, readable
                with self.subTest(name=name), mock.patch("builtins.open", side_effect=AssertionError("opened")) as o:
                    with self.assertRaises(OSError):
                        local_steam._read_file(path)
                    o.assert_not_called()                                         # refused before opening

    def test_real_reader_refuses_a_huge_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "loginusers.vdf"
            path.write_bytes(b" " * (local_steam.MAX_BYTES + 1))
            with self.assertRaises(OSError):
                local_steam._read_file(path)
            path.write_text(TWO_USERS, encoding="utf-8")
            self.assertIn("neko_main", local_steam._read_file(path))

    def test_ids_that_are_not_steamid64_are_ignored(self):
        text = TWO_USERS.replace(B, "12345678901234567")                       # 17 digits, wrong prefix
        self.assertEqual(local_steam.detect(reg(STEAM), files(text))["steamid"], A)

    def test_active_user_out_of_range_is_ignored(self):
        for bad in (-1, -12345, 1 << 32, (1 << 32) + 5):
            active = {**STEAM, (local_steam.ACTIVE_KEY, "ActiveUser"): bad}
            with self.subTest(bad=bad):
                self.assertEqual(local_steam.detect(reg(active), files(TWO_USERS))["steamid"], B)


class WishlistAuto(unittest.TestCase):
    def source(self, store_values, steamid="auto"):
        from nekoradar.sources.steam import SteamWishlist
        http = helpers.FakeHttp({"https://api.steampowered.com/IWishlistService/GetWishlist/v1/":
                                 {"response": {"items": [{"appid": 10}, {"appid": 20}]}}})
        store = mock.Mock()
        store.get.side_effect = lambda k, d=None: store_values.get(k, d)
        src = SteamWishlist.__new__(SteamWishlist)
        src.cfg = {"steamid": steamid}
        src.ctx = mock.Mock(store=store, http=http)
        src.log = mock.Mock()
        return src, http

    def test_uses_local_account_when_not_signed_in(self):
        src, http = self.source({})
        with mock.patch.object(local_steam, "detect", return_value={"steamid": B, "account_name": "x"}):
            self.assertEqual(src.app_ids(), [10, 20])
        self.assertEqual(http.gets[0][1], {"steamid": B})

    def test_signed_in_account_wins(self):
        src, http = self.source({"steam:account": {"steamid": A}})
        with mock.patch.object(local_steam, "detect", return_value={"steamid": B, "account_name": "x"}) as d:
            src.app_ids()
        self.assertEqual(http.gets[0][1], {"steamid": A})
        d.assert_not_called()

    def test_nothing_found_is_not_an_error(self):
        src, http = self.source({})
        with mock.patch.object(local_steam, "detect", return_value=None):
            self.assertEqual(src.app_ids(), [])
        self.assertEqual(http.gets, [])

    def test_explicit_steamid_ignores_local(self):
        src, http = self.source({}, steamid=A)
        with mock.patch.object(local_steam, "detect") as d:
            src.app_ids()
        self.assertEqual(http.gets[0][1], {"steamid": A})
        d.assert_not_called()


class LocalAccountApi(unittest.TestCase):
    def api(self):
        from nekoradar.gui.api import Api
        return Api(controller=None)

    def test_returns_only_the_account_name(self):
        with mock.patch.object(local_steam, "detect", return_value={"steamid": B, "account_name": "neko_main"}):
            self.assertEqual(self.api().local_steam_account(), {"account_name": "neko_main"})

    def test_nothing_found(self):
        for found in (None, {"steamid": B, "account_name": ""}):
            with self.subTest(found=found), mock.patch.object(local_steam, "detect", return_value=found):
                self.assertEqual(self.api().local_steam_account(), {})


if __name__ == "__main__":
    unittest.main()


class WishlistAccountShown(unittest.TestCase):
    """The source card shows the account the scan will actually use."""

    def store(self, values):
        s = mock.Mock()
        s.get.side_effect = lambda k, d=None: values.get(k, d)
        return s

    def test_same_answer_as_the_scan(self):
        from nekoradar.sources.steam import wishlist_account
        local = lambda: {"steamid": B, "account_name": "neko_local"}  # noqa: E731
        self.assertEqual(wishlist_account("auto", self.store({}), local), {"steamid": B, "via": "local", "name": "neko_local"})
        self.assertEqual(wishlist_account("auto", self.store({"steam:account": {"steamid": A, "account_name": "me"}}), local),
                         {"steamid": A, "via": "signed_in", "name": "me"})
        self.assertEqual(wishlist_account(A, self.store({}), local)["via"], "config")
        self.assertIsNone(wishlist_account("auto", self.store({}), lambda: None))
        for bad in ("me", "123", "7656119796026572", "765611979602657290", " ", "76561197960265729x"):
            self.assertEqual(wishlist_account(bad, self.store({}), local)["via"], "invalid", bad)

    def test_an_invalid_steamid_is_not_fetched(self):
        from nekoradar.sources.steam import SteamWishlist
        http = helpers.FakeHttp({})
        src = SteamWishlist.__new__(SteamWishlist)
        src.cfg, src.ctx, src.log = {"steamid": "12345"}, mock.Mock(store=self.store({}), http=http), mock.Mock()
        with self.assertRaises(ValueError):
            src.app_ids()
        self.assertEqual(http.gets, [])

    def test_state_lists_it_for_the_wishlist_card(self):
        from nekoradar.gui.api import Api
        from nekoradar.store import Store
        store = Store(":memory:")
        ctl = mock.Mock(app=None, store=store, raw={}, scanning=False, progress={}, last_scan=None, config_error=None)
        with mock.patch.object(local_steam, "detect", return_value={"steamid": B, "account_name": "neko_local"}):
            cards = {s["type"]: s for s in Api(ctl).state()["sources"]}
        self.assertEqual(cards["steam_wishlist"]["account"], {"via": "local", "name": "neko_local"})
        self.assertIsNone(cards["steam_search"]["account"])
        with mock.patch.object(local_steam, "detect", return_value=None):
            cards = {s["type"]: s for s in Api(ctl).state()["sources"]}
        self.assertIsNone(cards["steam_wishlist"]["account"])            # nobody: the card asks to sign in
        store.close()
