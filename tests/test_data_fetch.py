"""The window's side of the data server (app.js getData), run in Node."""
import json
import subprocess
import unittest

import helpers  # noqa: F401
import jsrun


def run(script: str):
    """Run app.js pieces plus an async test body in Node; the body returns what to compare."""
    code = "\n".join([script, "main().then((r) => process.stdout.write(JSON.stringify(r)),"
                              " (e) => { console.error(e); process.exit(1); });"])
    out = subprocess.run([jsrun.NODE, "-e", code], capture_output=True, check=True)
    return json.loads(out.stdout.decode("utf-8"))


@unittest.skipUnless(jsrun.NODE, "Node is not installed")
class GetDataTest(unittest.TestCase):
    def harness(self, endpoint):
        src = jsrun.source()
        return "\n".join([
            "const window = { pywebview: { api: {} } };",
            "const toasts = [], fetched = [], bridge = []; let asked = 0;",
            "function toast(msg) { toasts.push(msg); }",
            "let answer = null;",
            "globalThis.fetch = async (url, opts) => {",
            "  fetched.push({ url: String(url), headers: opts.headers, cache: opts.cache, credentials: opts.credentials });",
            "  if (answer instanceof Error) throw answer;",
            "  return { ok: answer.status === 200, status: answer.status, json: async () => answer.body };",
            "};",
            "const fallback = (v) => () => { bridge.push(v); return Promise.resolve({ from: 'bridge' }); };",
            f"window.pywebview.api.data_endpoint = async () => {{ asked++; return {json.dumps(endpoint)}; }};",
            "let dataEndpoint = null;",
            jsrun.function("getData", src),
        ])

    EP = {"url": "http://127.0.0.1:50123", "token": "T0KEN", "header": "X-NekoRadar-Token"}

    def test_fetches_from_the_server_with_the_token(self):
        r = run(self.harness(self.EP) + """
async function main() {
  answer = { status: 200, body: { deals: [1, 2], count: 2 } };
  const a = await getData("deals", { sort: "-discount_pct", none: null }, fallback("deals"));
  const b = await getData("events", { limit: 300 }, fallback("events"));
  return { a, b, fetched, bridge, asked };
}""")
        self.assertEqual(r["a"], {"deals": [1, 2], "count": 2})
        self.assertEqual(r["bridge"], [])
        self.assertEqual(r["asked"], 1)  # the endpoint is asked once, then remembered
        self.assertEqual(r["fetched"][0], {"url": "http://127.0.0.1:50123/deals?sort=-discount_pct",
                                           "headers": {"X-NekoRadar-Token": "T0KEN"},
                                           "cache": "no-store", "credentials": "omit"})
        self.assertEqual(r["fetched"][1]["url"], "http://127.0.0.1:50123/events?limit=300")

    def test_falls_back_to_the_bridge_when_the_server_fails(self):
        r = run(self.harness(self.EP) + """
async function main() {
  answer = new TypeError("Failed to fetch");
  const a = await getData("deals", {}, fallback("deals-1"));
  answer = { status: 403, body: { error: "refused" } };
  const b = await getData("deals", {}, fallback("deals-2"));
  answer = { status: 200, body: { ok: 1 } };
  const c = await getData("state", {}, fallback("state"));
  return { a, b, c, bridge, toasts, n: fetched.length };
}""")
        self.assertEqual([r["a"], r["b"], r["c"]], [{"from": "bridge"}, {"from": "bridge"}, {"ok": 1}])
        self.assertEqual(r["bridge"], ["deals-1", "deals-2"])   # still tries the server each time
        self.assertEqual(r["toasts"], [])
        self.assertEqual(r["n"], 3)

    def test_no_server_means_the_bridge(self):
        for endpoint in ({}, {"error": "x"}, None):
            r = run(self.harness(endpoint) + """
async function main() {
  const a = await getData("deals", {}, fallback("d"));
  const b = await getData("state", {}, fallback("s"));
  return { a, b, bridge, n: fetched.length, asked };
}""")
            self.assertEqual(r["bridge"], ["d", "s"], endpoint)
            self.assertEqual(r["n"], 0)
            self.assertEqual(r["asked"], 1)

    def test_an_error_answer_is_shown_like_the_bridge_does(self):
        r = run(self.harness(self.EP) + """
async function main() {
  answer = { status: 200, body: { error: "設定檔有錯誤" } };
  let thrown = null;
  try { await getData("deals", {}, fallback("d")); } catch (e) { thrown = e.message; }
  return { thrown, toasts, bridge };
}""")
        self.assertEqual(r, {"thrown": "設定檔有錯誤", "toasts": ["設定檔有錯誤"], "bridge": []})


if __name__ == "__main__":
    unittest.main()
