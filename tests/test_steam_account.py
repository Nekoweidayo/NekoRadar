import base64
import json
import sys
import time
import unittest
import urllib.parse

import helpers  # noqa: F401  (puts the repo on sys.path)

from nekoradar import qr, secret, steam_account
from nekoradar.steam_account import Response, SteamAccount, SteamError, pb
from nekoradar.store import Store


def jwt(claims):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{enc({'alg': 'none'})}.{enc(claims)}.sig"


def ok(body, status=200, headers=None):
    heads = {"x-eresult": ["1"]}
    heads.update({k: [v] for k, v in (headers or {}).items()})
    return Response(status, heads, json.dumps(body).encode())


class FakeSteam:
    """Answers the handful of Steam endpoints SteamAccount uses."""

    def __init__(self):
        self.calls = []
        self.polls = 0
        self.owned_apps = [10]
        self.owned_packages = [100]
        self.refresh = jwt({"sub": "76561190000000001", "exp": time.time() + 86400 * 200})
        self.access = jwt({"sub": "76561190000000001", "exp": time.time() + 86400})

    def __call__(self, method, url, form, headers):
        self.calls.append((method, url, form, headers))
        path = urllib.parse.urlsplit(url).path
        if path.endswith("/BeginAuthSessionViaQR/v1"):
            return ok({"response": {"client_id": "77", "request_id": base64.b64encode(b"rq").decode(),
                                    "interval": 0.1, "challenge_url": "https://s.team/q/1/77"}})
        if path.endswith("/GetPasswordRSAPublicKey/v1"):
            return ok({"response": {"publickey_mod": "c9" * 128, "publickey_exp": "010001", "timestamp": "123"}})
        if path.endswith("/BeginAuthSessionViaCredentials/v1"):
            return ok({"response": {"client_id": "88", "request_id": base64.b64encode(b"rq2").decode(),
                                    "steamid": "76561190000000001", "interval": 0.1,
                                    "allowed_confirmations": [{"confirmation_type": 3}, {"confirmation_type": 4}]}})
        if path.endswith("/UpdateAuthSessionWithSteamGuardCode/v1"):
            return ok({"response": {}})
        if path.endswith("/PollAuthSessionStatus/v1"):
            self.polls += 1
            if self.polls < 2:
                return ok({"response": {"new_challenge_url": "https://s.team/q/1/78"}})
            return ok({"response": {"refresh_token": self.refresh, "access_token": self.access,
                                    "account_name": "tester"}})
        if path == "/jwt/finalizelogin":
            return Response(200, {}, json.dumps({"steamID": "76561190000000001", "transfer_info": [
                {"url": "https://store.steampowered.com/login/settoken", "params": {"nonce": "n", "auth": "a"}}]}).encode())
        if path == "/login/settoken":
            cookie = urllib.parse.quote(f"76561190000000001||{self.access}")
            return Response(200, {"set-cookie": [f"steamLoginSecure={cookie}; Path=/; Secure"]}, b"{}")
        if path == "/dynamicstore/userdata/":
            return Response(200, {}, json.dumps({"rgOwnedApps": self.owned_apps,
                                                 "rgOwnedPackages": self.owned_packages}).encode())
        if path.startswith("/freelicense/addfreelicense/"):
            self.owned_packages.append(int(path.rsplit("/", 1)[1]))
            self.owned_apps.append(20)
            return Response(200, {}, b"[]")
        return Response(404, {}, b"")


@unittest.skipUnless(sys.platform == "win32", "DPAPI is Windows-only")
class SteamAccountTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeSteam()
        self.acc = SteamAccount(Store(":memory:"), self.fake)

    def login_qr(self):
        start = self.acc.begin_qr()
        self.assertEqual(start["challenge_url"], "https://s.team/q/1/77")
        first = self.acc.poll()
        self.assertFalse(first["done"])
        self.assertEqual(first["challenge_url"], "https://s.team/q/1/78")
        self.assertTrue(self.acc.poll()["done"])

    def test_qr_login_saves_encrypted_token(self):
        self.login_qr()
        st = self.acc.status()
        self.assertTrue(st["logged_in"])
        self.assertEqual((st["account_name"], st["steamid"]), ("tester", "76561190000000001"))
        raw = json.dumps(self.acc.store.get(steam_account.KV_KEY))
        self.assertNotIn(self.fake.refresh, raw)  # never stored in clear text

    def test_password_login_with_code(self):
        need = self.acc.begin_password("tester", "hunter2")
        self.assertEqual(need, {"need": "device_code", "can_confirm": True})
        self.acc.submit_code("abc12")
        self.acc.poll()
        self.assertTrue(self.acc.poll()["done"])
        update = [c for c in self.fake.calls if "UpdateAuthSession" in c[1]][0]
        sent = base64.b64decode(update[2]["input_protobuf_encoded"])
        self.assertIn(b"ABC12", sent)

    def test_owned_and_claim(self):
        self.login_qr()
        self.assertEqual(self.acc.owned()["apps"], {10})
        self.assertTrue(self.acc.claim(200, appid=20))
        claim = [c for c in self.fake.calls if "addfreelicense" in c[1]][0]
        self.assertEqual(claim[2]["ajax"], "true")
        self.assertIn("steamLoginSecure=76561190000000001%7C%7C", claim[3]["Cookie"])
        self.assertEqual(self.acc.cached_owned_apps(), {10, 20})

    def test_errors_are_readable(self):
        self.acc.send = lambda *a: Response(200, {"x-eresult": ["5"]}, b"{}")
        with self.assertRaises(SteamError) as cm:
            self.acc.begin_password("a", "b")
        self.assertIn("密碼錯誤", str(cm.exception))

    def test_refusal_says_why(self):
        r = Response(403, {}, b"<html><body><h2>Error</h2><p>You must own the base game.</p></body></html>")
        msg = self.acc._refusal(r, None)
        self.assertIn("HTTP 403", msg)
        self.assertNotIn("You must own", msg)                          # words from the code, not Steam's page
        self.assertIn("429", self.acc._refusal(Response(429, {}, b""), None))
        self.assertIn("需要主程式的 DLC", self.acc._refusal(Response(200, {}, b"[]"), []))

    def test_refusal_never_repeats_steams_page(self):
        """A signed-in Steam page shows the account's nickname: it must not reach the 紀錄 page."""
        page = ("<html><head><title>Steam</title></head><body><span class='persona'>喵喵大王NekoNick</span>"
                "<p>An error was encountered while processing your request.</p></body></html>").encode("utf-8")
        for status in (200, 302, 403, 429, 500, 400):
            msg = self.acc._refusal(Response(status, {}, page), None)
            self.assertNotIn("NekoNick", msg, status)
            self.assertNotIn("喵喵大王", msg, status)
            self.assertNotIn("error was encountered", msg, status)

    def test_gzipped_refusal_is_readable(self):
        import gzip
        from nekoradar.steam_account import _inflate
        body = _inflate(gzip.compress(b'{"purchaseresultdetail":24}'))
        self.assertEqual(body, b'{"purchaseresultdetail":24}')
        self.assertEqual(_inflate(b"plain"), b"plain")
        msg = self.acc._refusal(Response(500, {}, body), {"purchaseresultdetail": 24})
        self.assertIn("主程式", msg)
        self.assertNotIn("�", msg)
        self.assertIn("代碼 999", self.acc._refusal(Response(500, {}, b""), {"purchaseresultdetail": 999}))

    def test_not_logged_in(self):
        with self.assertRaises(SteamError):
            self.acc.claim(1)
        self.assertIsNone(self.acc.cached_owned_apps())


class PieceTest(unittest.TestCase):
    def test_protobuf(self):
        self.assertEqual(pb([(1, "str", "ab"), (2, "uint", 300), (3, "bool", True)]), b"\x0a\x02ab\x10\xac\x02\x18\x01")
        self.assertEqual(pb([(2, "fixed64", 1)]), b"\x11" + (1).to_bytes(8, "little"))

    def test_rsa_padding_roundtrip(self):
        p, q = 1000000007, 998244353  # toy key, just to check the padding layout
        n, e = p * q, 65537
        d = pow(e, -1, (p - 1) * (q - 1))
        # message must fit: use a big enough modulus by repeating the check on the structure only
        with self.assertRaises(SteamError):
            steam_account.rsa_encrypt("x" * 10, format(n, "x"), format(e, "x"))
        big_p = (1 << 521) - 1  # Mersenne prime
        big_q = (1 << 607) - 1
        n2 = big_p * big_q
        d2 = pow(e, -1, (big_p - 1) * (big_q - 1))
        c = int.from_bytes(base64.b64decode(steam_account.rsa_encrypt("hunter2", format(n2, "x"), "10001")), "big")
        em = pow(c, d2, n2).to_bytes((n2.bit_length() + 7) // 8, "big")
        self.assertEqual(em[:2], b"\x00\x02")
        self.assertTrue(em.endswith(b"\x00hunter2"))
        self.assertNotIn(0, em[2:-8])
        del d

    @unittest.skipUnless(sys.platform == "win32", "DPAPI is Windows-only")
    def test_dpapi_roundtrip(self):
        blob = secret.protect("秘密 token")
        self.assertNotIn("token", blob)
        self.assertEqual(secret.unprotect(blob), "秘密 token")


class QrTest(unittest.TestCase):
    def test_known_reed_solomon(self):
        # "HELLO WORLD" 1-Q example from the QR specification tutorials
        data = [32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236]
        self.assertEqual(qr.rs_ecc(data, 13), [168, 72, 22, 82, 217, 54, 156, 0, 46, 15, 180, 122, 16])

    def test_format_bits(self):
        self.assertEqual(format(qr.format_bits(0), "015b"), "101010000010010")

    def test_matrix_reads_back(self):
        """Independent reader: format info -> unmask -> zigzag -> every block has zero RS syndromes."""
        for text in ["https://s.team/q/1/1234567890123456789", "x" * 100, "短"]:
            m = qr.encode(text)
            n = len(m)
            version = (n - 17) // 4
            f = sum(m[8][n - 1 - i] << i for i in range(8)) | sum(m[n - 15 + i][8] << i for i in range(8, 15))
            mask = next(k for k in range(8) if qr.format_bits(k) == f)
            base = qr._base(version)
            bits = []
            col, up = n - 1, True
            while col > 0:
                if col == 6:
                    col -= 1
                for r in (range(n - 1, -1, -1) if up else range(n)):
                    for c in (col, col - 1):
                        if base[r][c] is None:
                            bits.append(m[r][c] ^ qr._MASKS[mask](r, c))
                up, col = not up, col - 2
            ec, groups = qr._BLOCKS[version]
            sizes = [d for cnt, d in groups for _ in range(cnt)]
            words = [int("".join("1" if b else "0" for b in bits[i:i + 8]), 2) for i in range(0, (sum(sizes) + ec * len(sizes)) * 8, 8)]
            blocks = [[] for _ in sizes]
            k = 0
            for i in range(max(sizes)):
                for b, size in enumerate(sizes):
                    if i < size:
                        blocks[b].append(words[k]); k += 1
            for i in range(ec):
                for b in range(len(sizes)):
                    blocks[b].append(words[k]); k += 1
            for b, size in enumerate(sizes):
                self.assertEqual(qr.rs_ecc(blocks[b][:size], ec), blocks[b][size:])
            payload = "".join(format(w, "08b") for b, s in zip(blocks, sizes) for w in b[:s])
            self.assertEqual(payload[:4], "0100")
            length = int(payload[4:12] if version < 10 else payload[4:20], 2)
            start = 12 if version < 10 else 20
            raw = bytes(int(payload[start + i * 8:start + i * 8 + 8], 2) for i in range(length))
            self.assertEqual(raw.decode("utf-8"), text)

    def test_svg(self):
        self.assertTrue(qr.svg("hello").startswith("<svg"))


if __name__ == "__main__":
    unittest.main()


class RevokingSteam(FakeSteam):
    """Steam after the user changed the password or signed out everywhere (or during an outage)."""

    def __init__(self):
        super().__init__()
        self.mode = "ok"   # ok | revoked | expired | down | busy | refused:<eresult> | no_token
        self.during = None  # called while Steam is being asked for a new token

    def __call__(self, method, url, form, headers):
        path = urllib.parse.urlsplit(url).path
        if self.mode != "ok" and (path == "/jwt/finalizelogin" or path.endswith("/GenerateAccessTokenForApp/v1")):
            self.calls.append((method, url, form, headers))
            if self.mode == "down":
                raise SteamError("連不上 Steam：timed out")
            if self.mode == "busy":
                return Response(503, {"x-eresult": ["2"]}, b"")
            if path == "/jwt/finalizelogin":
                return Response(200, {}, b'{"error": 1}')
            if self.during:
                self.during()
            if self.mode == "no_token":
                return ok({"response": {}})
            code = {"revoked": "26", "expired": "27"}.get(self.mode) or self.mode.split(":")[1]
            return Response(200, {"x-eresult": [code]}, b"{}")
        if path.endswith("/GenerateAccessTokenForApp/v1"):
            return ok({"response": {"access_token": self.access}})
        return super().__call__(method, url, form, headers)


@unittest.skipUnless(sys.platform == "win32", "DPAPI is Windows-only")
class LoginLostTest(unittest.TestCase):
    def setUp(self):
        self.fake = RevokingSteam()
        self.acc = SteamAccount(Store(":memory:"), self.fake)
        self.acc.begin_qr()
        self.acc.poll()
        self.assertTrue(self.acc.poll()["done"])

    def test_still_good(self):
        self.assertIsNone(self.acc.check_login())
        self.assertTrue(self.acc.logged_in)
        self.assertIsNone(self.acc.status()["lost"])

    def test_revoked_sign_in_is_noticed_and_forgotten(self):
        self.fake.mode = "revoked"
        reason = self.acc.check_login()
        self.assertIn("不再接受", reason)
        self.assertFalse(self.acc.logged_in)
        st = self.acc.status()
        self.assertEqual(st["lost"]["account_name"], "tester")
        self.assertIn("不再接受", st["lost"]["reason"])
        self.assertEqual(self.acc.store.get(steam_account.KV_KEY), {})   # the dead token is gone
        self.assertIsNone(self.acc.store.get(steam_account.OWNED_KEY).get("apps"))

    def test_only_revoked_or_expired_lose_it(self):
        for mode in ("refused:84", "refused:5", "refused:8", "refused:15", "refused:21", "no_token"):
            self.fake.mode = mode
            self.assertIsNone(self.acc.check_login(), mode)
            self.assertTrue(self.acc.store.get(steam_account.KV_KEY).get("refresh"), mode)  # kept
            self.assertIsNone(self.acc.lost(), mode)
            self.assertTrue(self.acc.logged_in, mode)
        self.fake.mode = "expired"                                       # EResult 27
        self.assertIn("不再接受", self.acc.check_login())
        self.assertFalse(self.acc.logged_in)

    def test_a_new_sign_in_during_the_check_is_kept(self):
        self.fake.mode = "revoked"
        newer = secret.protect(jwt({"sub": "76561190000000001", "exp": time.time() + 86400 * 300}))

        def sign_in_again():                                             # the QR login finishes meanwhile
            st = self.acc.store.get(steam_account.KV_KEY)
            self.acc.store.put(steam_account.KV_KEY, {**st, "refresh": newer})
        self.fake.during = sign_in_again
        self.assertIsNone(self.acc.check_login())
        self.assertEqual(self.acc.store.get(steam_account.KV_KEY)["refresh"], newer)
        self.assertIsNone(self.acc.lost())

    def test_status_while_signed_in_has_no_lost(self):
        self.acc.store.put(steam_account.LOST_KEY, {"account_name": "old", "reason": "x", "ts": 1})
        self.assertIsNone(self.acc.status()["lost"])
        self.acc.store.put(steam_account.KV_KEY, {})
        self.assertEqual(self.acc.status()["lost"]["account_name"], "old")

    def test_an_outage_is_not_a_lost_sign_in(self):
        for mode in ("down", "busy"):
            self.fake.mode = mode
            self.assertIsNone(self.acc.check_login(), mode)
            self.assertTrue(self.acc.logged_in, mode)
            self.assertIsNone(self.acc.lost(), mode)

    def test_expired_token(self):
        st = self.acc.store.get(steam_account.KV_KEY)
        st["refresh"] = secret.protect(jwt({"sub": "76561190000000001", "exp": time.time() - 60}))
        self.acc.store.put(steam_account.KV_KEY, st)
        reason = self.acc.check_login()
        self.assertIn("過期", reason)
        self.assertFalse(self.acc.logged_in)
        # The app shows 「Steam 登入已失效：{reason}。」: the reason must not say "Steam 登入" again.
        self.assertFalse(reason.startswith("Steam 登入"), reason)

    def test_unreadable_under_another_windows_account(self):
        from unittest import mock
        with mock.patch.object(secret, "unprotect", side_effect=OSError("DPAPI")):
            self.assertIn("Windows 帳號", self.acc.check_login())
        self.assertFalse(self.acc.logged_in)

    def test_signing_in_again_or_logging_out_clears_it(self):
        self.fake.mode = "revoked"
        self.acc.check_login()
        self.fake.mode, self.fake.polls = "ok", 0
        self.acc.begin_qr()
        self.acc.poll()
        self.acc.poll()
        self.assertIsNone(self.acc.lost())
        self.fake.mode = "revoked"
        self.acc.check_login()
        self.acc.logout()
        self.assertIsNone(self.acc.status()["lost"])

    def test_dismissing_the_reminder(self):
        self.fake.mode = "revoked"
        self.acc.check_login()
        self.assertIsNotNone(self.acc.status()["lost"])
        self.acc.dismiss_lost()
        self.assertIsNone(self.acc.status()["lost"])
        self.assertFalse(self.acc.logged_in)                             # still signed out

    def test_claiming_with_a_lost_sign_in_says_so(self):
        self.fake.mode = "revoked"
        self.acc.check_login()
        with self.assertRaises(SteamError):
            self.acc.claim(200)


@unittest.skipUnless(sys.platform == "win32", "DPAPI is Windows-only")
class LoginLostNoticeTest(unittest.TestCase):
    """The engine tells the user once, right away, instead of when a claim fails."""

    def setUp(self):
        import test_engine
        self.t = test_engine.EngineTest()
        self.t.setUp()
        self.app = self.t.make(test_engine.CONFIG.replace('quiet_hours = ""', "auto_claim_steam = true"))
        self.fake = RevokingSteam()
        self.app.steam = SteamAccount(self.app.store, self.fake)
        self.app.steam.begin_qr()
        self.app.steam.poll()
        self.app.steam.poll()

    def tearDown(self):
        self.t.tearDown()

    def notices(self):
        return [v for v in self.t.sent() if v["rule"] == "Steam 登入失效"]

    def test_told_once_when_steam_stops_accepting_it(self):
        from nekoradar.engine import ScanReport
        self.assertEqual(self.app.check_steam_login(now=1000), "")
        self.fake.mode = "revoked"
        self.assertEqual(self.app.check_steam_login(now=2000), "")         # checked at most every 6 h
        rep = ScanReport()
        reason = self.app.check_steam_login(rep, now=1000 + 6 * 3600)
        self.assertIn("不再接受", reason)
        self.assertEqual(rep.steam_lost, reason)
        self.assertEqual(len(self.notices()), 1)
        self.assertEqual(self.notices()[0]["title"], "Steam 登入已失效")
        self.assertTrue(any("重新掃 QR Code" in e["message"] for e in self.app.store.events(20)))
        for t in (1000 + 13 * 3600, 1000 + 30 * 3600):
            self.assertEqual(self.app.check_steam_login(now=t), "")
        self.assertEqual(len(self.notices()), 1)                            # once

    def test_the_reason_does_not_repeat_the_heading(self):
        from nekoradar.engine import ScanReport
        st = self.app.store.get(steam_account.KV_KEY)
        st["refresh"] = secret.protect(jwt({"sub": "76561190000000001", "exp": time.time() - 60}))
        self.app.store.put(steam_account.KV_KEY, st)
        rep = ScanReport()
        reason = self.app.check_steam_login(rep, now=10 ** 9)
        self.assertIn("過期", reason)
        for text in (f"Steam 登入已失效：{rep.steam_lost}。", rep.errors["steam"]):
            self.assertNotIn("：Steam 登入", text)
        self.app.store.put("steam:lost", {"reason": ""})                # no reason given
        rep = ScanReport()
        self.app.check_steam_login(rep, now=10 ** 9 + 1)
        self.assertNotIn("：Steam 登入", rep.errors["steam"])

    def test_the_notice_never_carries_the_account_name(self):
        """Notifications can go to Discord or a webhook; the Steam account name stays on this PC."""
        import json as _json
        from nekoradar.notifiers import render
        self.fake.mode = "revoked"
        self.app.check_steam_login(now=10 ** 9)
        sent = self.notices()
        self.assertEqual(len(sent), 1)
        self.assertNotIn("tester", _json.dumps(sent, ensure_ascii=False))
        self.assertNotIn("76561190000000001", _json.dumps(sent, ensure_ascii=False))
        text = render(self.app.LOGIN_NOTICE, sent[0])
        self.assertIn("Steam 登入已失效，請打開 NekoRadar", text)
        self.assertNotIn("tester", text)
        self.assertEqual(self.app.steam.status()["lost"]["account_name"], "tester")   # still shown in the app

    def test_a_scan_finds_it_before_any_claim_fails(self):
        self.fake.mode = "revoked"
        rep = self.app.scan()
        self.assertTrue(rep.steam_lost)
        self.assertEqual(len(self.notices()), 1)
        self.assertEqual(rep.claimed, [])
        self.assertFalse(any(k.startswith("claim:") for k in rep.errors))

    def test_an_outage_tells_nobody(self):
        self.fake.mode = "down"
        self.assertEqual(self.app.check_steam_login(now=10 ** 9), "")
        self.assertEqual(self.notices(), [])
        self.assertTrue(self.app.steam.logged_in)

    def test_quiet_hours_hold_the_notice(self):
        self.fake.mode = "revoked"
        self.app.check_steam_login(held=True, now=10 ** 9)
        self.assertEqual(self.notices(), [])
        self.assertEqual(self.app.store.get(self.app.HELD_KEY)[0]["label"], "Steam 登入失效")
