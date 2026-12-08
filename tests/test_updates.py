import unittest

from nekoradar import updates
from nekoradar.net import HttpError


class FakeHttp:
    def __init__(self, result):
        self.result, self.calls = result, 0

    def get_json(self, url, params=None, **kw):
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class UpdateTest(unittest.TestCase):
    def setUp(self):
        updates._cache.clear()

    def test_newer_release(self):
        r = updates.check(FakeHttp({"tag_name": "v9.1.0", "html_url": "https://x/r", "body": "notes"}), now=1)
        self.assertTrue(r["newer"])
        self.assertEqual((r["latest"], r["url"], r["notes"]), ("9.1.0", "https://x/r", "notes"))

    def test_same_or_older(self):
        self.assertFalse(updates.check(FakeHttp({"tag_name": f"v{updates.__version__}"}), now=1)["newer"])
        self.assertFalse(updates.check(FakeHttp({"tag_name": "v0.0.9"}), force=True, now=2)["newer"])

    def test_nothing_released_yet(self):
        r = updates.check(FakeHttp(HttpError("u", 404, "Not Found")), now=1)
        self.assertEqual((r["latest"], r["newer"]), ("", False))

    def test_network_error_raises(self):
        with self.assertRaises(HttpError):
            updates.check(FakeHttp(HttpError("u", None, "offline")), now=1)

    def test_cached_for_half_a_day(self):
        http = FakeHttp({"tag_name": "v0.1.0"})
        updates.check(http, now=0)
        updates.check(http, now=3600)
        self.assertEqual(http.calls, 1)
        updates.check(http, now=13 * 3600)
        self.assertEqual(http.calls, 2)

    def test_version_order(self):
        self.assertGreater(updates.version_tuple("v0.10.0"), updates.version_tuple("0.9.9"))
        self.assertEqual(updates.version_tuple("1.2.3-beta"), (1, 2, 3))
