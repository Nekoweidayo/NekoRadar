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
        self.assertIn("You must own the base game.", msg)
        self.assertIn("429", self.acc._refusal(Response(429, {}, b""), None))
        self.assertIn("需要主程式的 DLC", self.acc._refusal(Response(200, {}, b"[]"), []))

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
