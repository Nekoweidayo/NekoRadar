"""The window's read-only data server (nekoradar/gui/dataserver.py): who it answers and who it refuses."""
import http.client
import json
import socket
import unittest

import helpers  # noqa: F401  (puts the repo on sys.path)
from nekoradar.gui.dataserver import TOKEN_HEADER, DataServer

PAGE = "http://127.0.0.1:51234"   # the window's own page (pywebview's server)


class DataServerTest(unittest.TestCase):
    def setUp(self):
        self.asked = []

        def deals(q):
            self.asked.append(q)
            return {"deals": [{"title": "遊戲"}], "count": 1}

        self.srv = DataServer({"deals": deals, "broken": lambda q: 1 / 0}).start()
        self.srv.allow_origin(PAGE)
        self.addCleanup(self.srv.stop)

    def ask(self, method="GET", path="/deals", host=None, origin=PAGE, token=True, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=5)
        self.addCleanup(conn.close)
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", self.srv.host if host is None else host)
        if origin is not None:
            conn.putheader("Origin", origin)
        if token is True:
            conn.putheader(TOKEN_HEADER, self.srv.token)
        elif token:
            conn.putheader(TOKEN_HEADER, token)
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        conn.endheaders()
        r = conn.getresponse()
        return r, r.read()

    # ------------------------------------------------------------ what it answers
    def test_own_page_gets_the_data(self):
        r, body = self.ask(path="/deals?sort=-review_count")
        self.assertEqual(r.status, 200)
        self.assertEqual(json.loads(body.decode("utf-8")), {"deals": [{"title": "遊戲"}], "count": 1})
        self.assertEqual(r.getheader("Access-Control-Allow-Origin"), PAGE)
        self.assertEqual(r.getheader("Cache-Control"), "no-store")
        self.assertEqual(r.getheader("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(self.asked, [{"sort": "-review_count"}])

    def test_preflight_for_the_token_header(self):
        r, body = self.ask("OPTIONS", token=False, headers={
            "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": TOKEN_HEADER.lower()})
        self.assertEqual(r.status, 204)
        self.assertEqual(body, b"")
        self.assertEqual(r.getheader("Access-Control-Allow-Origin"), PAGE)
        self.assertEqual(r.getheader("Access-Control-Allow-Methods"), "GET")
        self.assertEqual(r.getheader("Access-Control-Allow-Headers"), TOKEN_HEADER)
        self.assertEqual(self.asked, [])

    def test_unknown_route_and_failing_route(self):
        r, _ = self.ask(path="/config")
        self.assertEqual(r.status, 404)
        with self.assertLogs("nekoradar.gui", "ERROR"):
            r, body = self.ask(path="/broken")
        self.assertEqual(r.status, 200)
        self.assertIn("ZeroDivisionError", json.loads(body)["error"])

    # ------------------------------------------------------------ what it refuses
    def test_refused_without_the_right_token(self):
        for token in (False, "", "wrong", self.srv.token + "x", self.srv.token.upper()):
            r, body = self.ask(token=token)
            self.assertEqual(r.status, 403, token)
            self.assertNotIn("遊戲", body.decode("utf-8"))
        self.assertEqual(self.asked, [])

    def test_refused_for_another_host(self):
        # A DNS-rebinding page reaches 127.0.0.1 under its own name, and the browser sends that name.
        for host in ("evil.example", f"evil.example:{self.srv.port}", f"localhost:{self.srv.port}",
                     "127.0.0.1", f"127.0.0.1:{self.srv.port + 1}", ""):
            r, _ = self.ask(host=host)
            self.assertEqual(r.status, 403, host)
        self.assertEqual(self.asked, [])

    def test_refused_for_another_origin(self):
        for origin in (None, "", "null", "http://evil.example", "http://127.0.0.1:51235",
                       "https://127.0.0.1:51234", "http://localhost:51234", PAGE + "/"):
            r, _ = self.ask(origin=origin)
            self.assertEqual(r.status, 403, origin)
        self.srv.allow_origin(None)  # a new window, its page not pinned yet
        r, _ = self.ask()
        self.assertEqual(r.status, 403)
        self.assertEqual(self.asked, [])

    def test_only_get(self):
        for method in ("POST", "PUT", "DELETE", "PATCH", "HEAD", "TRACE"):
            r, _ = self.ask(method)
            self.assertEqual(r.status, 405, method)
            self.assertEqual(r.getheader("Allow"), "GET")
        r, _ = self.ask("PROPFIND")
        self.assertEqual(r.status, 501)
        self.assertEqual(self.asked, [])

    def test_preflight_refused_unless_it_asks_for_a_get_from_the_page(self):
        cases = [
            ({"Origin": "http://evil.example"}, "GET", TOKEN_HEADER),
            ({}, "POST", TOKEN_HEADER),
            ({}, "GET", f"{TOKEN_HEADER}, content-type"),
            ({}, "", ""),
        ]
        for extra, method, headers in cases:
            r, _ = self.ask("OPTIONS", origin=extra.get("Origin", PAGE), token=False, headers={
                "Access-Control-Request-Method": method, "Access-Control-Request-Headers": headers})
            self.assertEqual(r.status, 403, (extra, method, headers))
        r, _ = self.ask("OPTIONS", host="evil.example", token=False, headers={
            "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": TOKEN_HEADER})
        self.assertEqual(r.status, 403)

    # ------------------------------------------------------------ where and how long
    def test_listens_on_loopback_only_with_a_new_token_each_time(self):
        self.assertEqual(self.srv.httpd.server_address[0], "127.0.0.1")
        other = DataServer({})
        self.addCleanup(other.stop)
        self.assertNotEqual(other.token, self.srv.token)
        self.assertGreaterEqual(len(self.srv.token), 40)
        self.assertEqual(self.srv.endpoint(), {"url": f"http://127.0.0.1:{self.srv.port}",
                                               "token": self.srv.token, "header": TOKEN_HEADER})

    def test_stop_closes_the_port(self):
        port = self.srv.port
        self.srv.stop()
        self.srv.stop()  # twice is fine (main() and a cleanup may both stop it)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=2).close()


class ApiDataTest(unittest.TestCase):
    def test_endpoint_and_routes(self):
        from nekoradar.gui.api import Api, data_routes

        class Ctl:
            data = None

        api = Api(Ctl())
        self.assertEqual(api.data_endpoint(), {})  # no server: the window uses the bridge
        srv = DataServer({})
        self.addCleanup(srv.stop)
        Ctl.data = srv
        self.assertEqual(api.data_endpoint()["token"], srv.token)

        seen = []
        api.events = lambda limit: seen.append(limit) or []
        api.deals = lambda opts: seen.append(opts) or {"deals": []}
        routes = data_routes(api)
        self.assertFalse(hasattr(api, "data_routes"))  # not reachable from the page
        self.assertEqual(set(routes), {"deals", "state", "events"})
        routes["events"]({"limit": "300"})
        routes["events"]({"limit": "999999"})
        routes["events"]({"limit": "x"})
        routes["events"]({})
        routes["deals"]({})
        routes["deals"]({"sort": "-review_count"})
        self.assertEqual(seen, [300, 1000, 200, 200, {"sort": "-discount_pct"}, {"sort": "-review_count"}])

    def test_new_window_resets_the_allowed_page(self):
        from nekoradar.gui import app as gapp

        calls = []

        class Data:
            def allow_origin(self, o):
                calls.append(o)

        class Ctl:
            data = Data()

        class Window:  # no WebView2 behind it: the guard logs and returns
            native = None

        with self.assertLogs("nekoradar.gui", "ERROR"):
            gapp._window_guard(Ctl())(Window())
        self.assertEqual(calls, [None])


if __name__ == "__main__":
    unittest.main()
