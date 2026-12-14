"""The window's read-only data server (nekoradar/gui/dataserver.py): who it answers and who it refuses."""
import http.client
import json
import logging
import socket
import sys
import types
import unittest
from unittest import mock

import helpers  # noqa: F401  (puts the repo on sys.path)
from nekoradar.gui.dataserver import TOKEN_HEADER, DataServer

PAGE = "http://127.0.0.1:51234"   # the window's own page (pywebview's server)


def capture_log(case, name):
    """The records `name` logs during the test (kept off the console)."""
    records = []
    handler = logging.Handler()
    handler.emit = records.append
    logger = logging.getLogger(name)
    logger.addHandler(handler)
    old = logger.propagate
    logger.propagate = False

    def undo():
        logger.removeHandler(handler)
        logger.propagate = old
    case.addCleanup(undo)
    return records


class DataServerTest(unittest.TestCase):
    def setUp(self):
        self.asked = []

        def deals(q):
            self.asked.append(q)
            return {"deals": [{"title": "遊戲"}], "count": 1}

        self.srv = DataServer({"deals": deals, "broken": lambda q: 1 / 0}).start()
        self.srv.allow_origin(PAGE)
        self.addCleanup(self.srv.stop)
        self.logged = capture_log(self, "nekoradar.gui")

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
        r, body = self.ask(path="/broken")
        self.assertEqual([x.levelname for x in self.logged], ["ERROR"])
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
            r, body = self.ask(method)
            self.assertEqual(r.status, 405, method)
            self.assertEqual(r.getheader("Allow"), "GET")
            self.assertEqual((body, r.getheader("Content-Length")), (b"", "0"))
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

    def test_refusals_are_logged_once_each_without_the_token(self):
        for _ in range(3):
            self.ask(token="wrong-" + self.srv.token)
            self.ask(host="evil.example")
            self.ask(origin="http://evil.example")
            self.ask("POST")
        self.srv.allow_origin(None)
        self.ask()
        self.ask(path="/deals?secret=" + self.srv.token)
        lines = [r.getMessage() for r in self.logged]
        self.assertEqual(len(lines), 5, lines)   # token, Host, Origin, method, page not ready: once each
        self.assertTrue(all(r.levelname == "WARNING" for r in self.logged))
        for words in ("token 不對", "Host 不對", "evil.example", "Origin 不對", "POST /deals", "視窗頁面還沒準備好"):
            self.assertTrue(any(words in line for line in lines), words)
        self.assertFalse(any(self.srv.token in line for line in lines))
        self.assertFalse(any("secret" in line for line in lines))   # the query string is not logged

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
        api.events = lambda limit, show, q: seen.append((limit, show, q)) or []
        api.event_counts = lambda q: seen.append(q) or {"counts": {}}
        api.deals = lambda opts: seen.append(opts) or {"deals": []}
        routes = data_routes(api)
        self.assertFalse(hasattr(api, "data_routes"))  # not reachable from the page
        self.assertEqual(set(routes), {"deals", "state", "events", "event_counts", "background"})
        routes["events"]({"limit": "300", "show": "scan", "q": "steam"})
        routes["events"]({"limit": "999999"})
        routes["events"]({"limit": "x"})
        routes["events"]({})
        routes["event_counts"]({})
        routes["event_counts"]({"q": "steam"})
        routes["deals"]({})
        routes["deals"]({"sort": "-review_count", "q": "rpg"})
        self.assertEqual(seen, [(300, "scan", "steam"), (1000, "all", ""), (200, "all", ""), (200, "all", ""), "", "steam",
                                {"sort": "-discount_pct", "q": ""},
                                {"sort": "-review_count", "q": "rpg"}])

    def test_window_reports_using_the_bridge(self):
        from nekoradar.gui.api import Api
        logged = capture_log(self, "nekoradar.gui")
        Api(object()).data_fallback("deals:   HTTP 403\n" + "x" * 500)
        self.assertEqual(len(logged), 1)
        msg = logged[0].getMessage()
        self.assertEqual(logged[0].levelname, "WARNING")
        self.assertIn("deals: HTTP 403 x", msg)
        self.assertLess(len(msg), 300)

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



class FakeEvent:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, fn):
        self.handlers.append(fn)
        return self


class FakeWebView:
    def __init__(self):
        self.NavigationStarting = FakeEvent()
        self.AllowExternalDrop = True

    def navigate(self, uri):
        args = types.SimpleNamespace(Uri=uri, Cancel=False)
        for fn in self.NavigationStarting.handlers:
            fn(self, args)
        return args.Cancel


def fake_window():
    wv = FakeWebView()
    return types.SimpleNamespace(native=types.SimpleNamespace(browser=types.SimpleNamespace(webview=wv))), wv


class NavigationOriginTest(unittest.TestCase):
    """_lock_navigation tells the data server the page's origin, once, and only for our page."""

    def test_first_local_page_sets_the_origin(self):
        from nekoradar.gui import app as gapp
        seen = []
        window, wv = fake_window()
        blocked = capture_log(self, "nekoradar.gui")
        with mock.patch.object(gapp.webbrowser, "open") as browser:
            gapp._lock_navigation(window, seen.append)
            self.assertFalse(wv.navigate("http://127.0.0.1:51234/index.html"))
            self.assertFalse(wv.navigate("http://127.0.0.1:51234/index.html#deals"))   # same page again
            self.assertTrue(wv.navigate("http://127.0.0.1:60000/index.html"))          # another local port
            self.assertTrue(wv.navigate("https://evil.example/"))
            self.assertTrue(wv.navigate("http://127.0.0.1.evil.example:51234/"))
        self.assertEqual(seen, ["http://127.0.0.1:51234"])
        self.assertEqual(len(blocked), 3)
        self.assertFalse(wv.AllowExternalDrop)
        self.assertEqual([c.args[0] for c in browser.call_args_list],
                         ["http://127.0.0.1:60000/index.html", "https://evil.example/",
                          "http://127.0.0.1.evil.example:51234/"])

    def test_foreign_page_first_never_sets_the_origin(self):
        from nekoradar.gui import app as gapp
        seen = []
        window, wv = fake_window()
        blocked = capture_log(self, "nekoradar.gui")
        with mock.patch.object(gapp.webbrowser, "open"):
            gapp._lock_navigation(window, seen.append)
            self.assertTrue(wv.navigate("https://evil.example/index.html"))
            self.assertTrue(wv.navigate("javascript:alert(1)"))
        self.assertEqual(seen, [])

    def test_window_guard_wires_the_server(self):
        from nekoradar.gui import app as gapp
        srv = DataServer({})
        self.addCleanup(srv.stop)
        srv.allow_origin("http://127.0.0.1:1")   # left over from the previous window
        ctl = types.SimpleNamespace(data=srv)
        window, wv = fake_window()
        gapp._window_guard(ctl)(window)
        self.assertIsNone(srv.origin)
        wv.navigate("http://127.0.0.1:52000/index.html")
        self.assertEqual(srv.origin, "http://127.0.0.1:52000")


class MainStopsServerTest(unittest.TestCase):
    """main() stops the data server however the window loop ends."""

    def run_main(self, run):
        from nekoradar import autostart, protocol, selfupdate
        from nekoradar.gui import app as gapp
        stopped, started = [], []

        class Server:
            def __init__(self, routes):
                self.routes = routes

            def start(self):
                started.append(self)
                return self

            def stop(self):
                stopped.append(self)

        ctl = types.SimpleNamespace(data=None)
        with mock.patch.object(gapp, "_single_instance", return_value=True), \
                mock.patch.object(gapp, "ctypes"), \
                mock.patch.object(gapp, "_setup_logging"), \
                mock.patch.object(selfupdate, "startup", return_value=None), \
                mock.patch.object(autostart, "migrate"), \
                mock.patch.object(protocol, "register"), \
                mock.patch.object(gapp, "Controller", return_value=ctl), \
                mock.patch.object(gapp, "Api"), \
                mock.patch.object(gapp, "data_routes", return_value={}), \
                mock.patch.object(gapp, "DataServer", Server), \
                mock.patch.object(gapp, "_run", side_effect=run), \
                mock.patch.dict(sys.modules, {"webview": types.ModuleType("webview")}):
            try:
                result = gapp.main([])
            except Exception as e:
                result = e
        return result, ctl, started, stopped

    def test_stopped_after_a_normal_end(self):
        result, ctl, started, stopped = self.run_main(lambda *a: 0)
        self.assertEqual(result, 0)
        self.assertEqual(len(started), 1)
        self.assertEqual(stopped, started)
        self.assertIs(ctl.data, started[0])

    def test_stopped_when_the_window_loop_fails(self):
        def boom(*a):
            raise RuntimeError("WebView2 went away")
        result, _ctl, started, stopped = self.run_main(boom)
        self.assertIsInstance(result, RuntimeError)
        self.assertEqual(stopped, started)
        self.assertEqual(len(stopped), 1)


if __name__ == "__main__":
    unittest.main()
