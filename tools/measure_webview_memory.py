"""Measure the window's memory (Python + every WebView2 process) on made-up data.

Used for PR #15 (the deals list over the local data server instead of evaluate_js). Opens the
real pywebview / WebView2 window of the source tree given by --src, on a throw-away home in
%TEMP% that is deleted afterwards. Nothing leaves this PC: store requests are refused, the game
pictures are generated and served by this script on 127.0.0.1, no scheduler, no tray icon, no
notification, no registry, and the Steam client's account on this PC is not read. Does not run
main(), so it never meets a NekoRadar that is already running.

    python tools/measure_webview_memory.py --mode reload --reloads 500
    python tools/measure_webview_memory.py --mode page
    python tools/measure_webview_memory.py --mode startup
    python tools/measure_webview_memory.py --src C:/somewhere/older-checkout --mode reload

Modes:
  startup  seconds from start to the first cards
  reload   reload the deals list N times (what every finished check does); a line every --every
  page     show every card (顯示更多 until the end), scroll through so every picture loads

Each line: JS heap (performance.memory, after 3 forced gc() rounds), the biggest WebView2 process
(the page: "renderer"), all WebView2 processes, Python, and their total, as private bytes in MB.
Needs: Windows, the packages in requirements.txt (pywebview, Pillow). Results also go to --out.
"""
from __future__ import annotations

import time as _t

T_START = _t.time()

import argparse  # noqa: E402
import ctypes  # noqa: E402
import ctypes.wintypes as wt  # noqa: E402
import functools  # noqa: E402
import http.server  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
p.add_argument("--src", default=str(ROOT), help="source tree to measure (has nekoradar/ and config.example.toml)")
p.add_argument("--mode", choices=("startup", "reload", "page"), default="reload")
p.add_argument("--deals", type=int, default=2304)
p.add_argument("--reloads", type=int, default=120)
p.add_argument("--every", type=int, default=20, help="reload mode: a line every N reloads")
p.add_argument("--out", default="", help="write the results here as JSON")
p.add_argument("--keep", action="store_true", help="keep the throw-away home and pictures")
args = p.parse_args()

work = Path(tempfile.mkdtemp(prefix="nekoradar-measure-"))
home, images = work / "home", work / "images"
os.environ["NEKORADAR_HOME"] = str(home)
os.environ.pop("NEKORADAR_CONFIG", None)
sys.path.insert(0, args.src)

# ------------------------------------------------------------------ memory of this process tree
MB = 1024 * 1024


class _PMC(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("a", ctypes.c_size_t), ("b", ctypes.c_size_t),
                ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]


class _PE32(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


k32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
k32.OpenProcess.restype = wt.HANDLE
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.CloseHandle.argtypes = [wt.HANDLE]
k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
k32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.c_void_p]
k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.c_void_p]
psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD]


def private_mb(pid: int) -> float:
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return 0.0
    c = _PMC()
    c.cb = ctypes.sizeof(c)
    ok = psapi.GetProcessMemoryInfo(h, ctypes.byref(c), c.cb)
    k32.CloseHandle(h)
    return round(c.PrivateUsage / MB, 1) if ok else 0.0


def memory() -> dict[str, float]:
    snap = k32.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    e = _PE32()
    e.dwSize = ctypes.sizeof(e)
    procs = {}
    ok = k32.Process32FirstW(snap, ctypes.byref(e))
    while ok:
        procs[e.th32ProcessID] = (e.th32ParentProcessID, e.szExeFile)
        ok = k32.Process32NextW(snap, ctypes.byref(e))
    k32.CloseHandle(snap)
    kids, todo = [], [os.getpid()]
    while todo:
        parent = todo.pop()
        for pid, (par, name) in procs.items():
            if par == parent and pid != parent:
                kids.append((pid, name))
                todo.append(pid)
    wv = [private_mb(pid) for pid, name in kids if "webview" in name.lower()]
    py = private_mb(os.getpid())
    return {"python": py, "webview": round(sum(wv), 1), "renderer": max(wv, default=0.0),
            "total": round(py + sum(wv), 1)}


# ------------------------------------------------------------------ made-up deals and pictures
def make_pictures(n: int) -> None:
    from PIL import Image, ImageDraw
    images.mkdir(parents=True)
    for i in range(n):  # a different 460x215 picture per game, like Steam's header.jpg
        im = Image.new("RGB", (460, 215), ((i * 37) % 256, (i * 91) % 256, (i * 53) % 256))
        dr = ImageDraw.Draw(im)
        for k in range(0, 460, 23):
            dr.rectangle([k, (k * i) % 200, k + 11, 215], fill=((i + k) % 256, (k * 3) % 256, (i * 7 + k) % 256))
        dr.text((20, 90), f"GAME {i}", fill=(255, 255, 255))
        im.save(images / f"{i}.jpg", quality=80)


class _Pictures(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "max-age=3600")
        super().end_headers()


make_pictures(args.deals)
pics = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Pictures, directory=str(images)))
pics.daemon_threads = True
threading.Thread(target=pics.serve_forever, daemon=True).start()
PIC = f"http://127.0.0.1:{pics.server_address[1]}"

from nekoradar import local_steam, net, paths  # noqa: E402


def _no_network(self, url, *a, **k):
    raise net.HttpError(url, None, "measurement: no network")


net.Http.request = _no_network
local_steam.detect = lambda *a, **k: None   # never read this PC's Steam client account

from nekoradar.models import Deal  # noqa: E402
from nekoradar.store import Store  # noqa: E402


def seed() -> None:
    home.mkdir(parents=True)
    (home / "config.toml").write_text((Path(args.src) / "config.example.toml").read_text(encoding="utf-8"),
                                      encoding="utf-8")
    (home / "ui.json").write_text(json.dumps({"check_updates": False, "seen_intro": True,
                                              "seen_changelog": "99.0.0", "tray_hint_shown": True}), encoding="utf-8")
    st = Store(paths.db_file(home / "data"))
    tags = ["動作", "冒險", "角色扮演", "策略", "模擬", "獨立", "休閒", "多人", "單人", "開放世界", "生存", "解謎",
            "平台", "射擊", "恐怖", "像素", "奇幻", "科幻", "回合制", "卡牌"]
    now = int(time.time())
    deals = []
    for i in range(args.deals):
        orig = 300 + (i * 37) % 1200
        pct = 10 + (i * 13) % 85
        deals.append(Deal(
            store="steam", id=str(100000 + i),
            title=f"測試遊戲 {i}：{'星海' if i % 3 else '迷宮'}的{'冒險' if i % 2 else '傳說'} Deluxe Edition",
            url=f"https://store.steampowered.com/app/{100000 + i}/", image=f"{PIC}/{i}.jpg",
            kind="game" if i % 4 else ("dlc" if i % 8 else "bundle"), currency="TWD",
            price_final=round(orig * (100 - pct) / 100), price_original=orig, discount_pct=pct,
            ends_at=now + 86400 * (1 + i % 14), review_pct=50 + i % 50, review_count=100 + i * 7,
            review_label="極度好評" if i % 5 else "褒貶不一", tags=[tags[(i + k) % 20] for k in range(12)],
            developers=[f"開發工作室 {i % 300}"], publishers=[f"發行商 {i % 120}"],
            extra={"steam_appid": 100000 + i, "steam_packageid": 200000 + i, "steam_parent_appid": None}))
    st.save_deals("Steam 特價", deals, now)
    for name in ("Steam 特價", "Steam 限時免費", "Epic 免費遊戲", "Steam 指定遊戲", "Steam 願望清單"):
        st.put(f"last_run:{name}", time.time() + 86400 * 30)   # nothing is due
    st.close()


seed()
T_START = time.time()   # startup is timed from here: the made-up data is not part of it

import webview  # noqa: E402
from nekoradar.gui import app as gapp  # noqa: E402
from nekoradar.gui import api as gapi  # noqa: E402

ctl = gapp.Controller(start_hidden=False)
api = gapi.Api(ctl)
has_server = hasattr(gapp, "_window_guard")   # False for a tree from before the data server
if has_server:
    from nekoradar.gui.dataserver import DataServer
    ctl.data = DataServer(gapi.data_routes(api)).start()
os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = " ".join([   # gui/app.py's, plus gc() for the page
    "--js-flags=--expose-gc", "--disable-gpu", "--renderer-process-limit=1", "--disable-extensions",
    "--disable-sync", "--disable-background-networking", "--disable-component-update", "--no-first-run",
    "--disable-features=Translate,AutofillServerCommunication,OptimizationHints,MediaRouter"])
ctl.window = webview.create_window("NekoRadar（量測）", url=str(gapp.WEB / "index.html"), js_api=api, width=1320,
                                   height=860, min_size=(960, 640), background_color="#202020", text_select=False)
ctl.window.events.before_show += gapp._window_guard(ctl) if has_server else gapp._lock_navigation

result: dict = {"src": args.src, "mode": args.mode, "deals": args.deals, "data_server": has_server, "rows": []}
peak = {"total": 0.0, "renderer": 0.0}
stop = threading.Event()


def sampler() -> None:
    while not stop.is_set():
        try:
            m = memory()
            for k in peak:
                peak[k] = max(peak[k], m[k])
        except Exception:
            pass
        time.sleep(0.25)


def js(code: str):
    return ctl.window.evaluate_js(code)


def wait_js(cond: str, timeout: float = 120) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            if js(cond):
                return True
        except Exception:
            pass
        time.sleep(0.1)
    return False


def gc() -> None:
    js("window.__g = 0; (async () => { for (let i = 0; i < 3; i++) { gc(); await new Promise((r) => setTimeout(r, 250)); }"
       " window.__g = 1; })()")
    wait_js("window.__g === 1", 30)


STATS = ("JSON.stringify({heap: Math.round(performance.memory.usedJSHeapSize / 1048576 * 10) / 10,"
         " cards: document.querySelectorAll('.card').length,"
         " pictures: [...document.images].filter((i) => i.complete && i.naturalWidth).length,"
         " via: typeof dataEndpoint === 'undefined' ? 'bridge' : (dataEndpoint ? 'fetch' : 'bridge (fallback)')})")


def mark(step: str, settle: float = 1.0, force_gc: bool = True) -> None:
    time.sleep(settle)
    if force_gc:
        gc()
    row = {"step": step, "t": round(time.time() - T_START, 1), **memory(), **json.loads(js(STATS)),
           "peak_total": peak["total"], "peak_renderer": peak["renderer"]}
    result["rows"].append(row)
    print(f"{step:<44} heap {row['heap']:>7} | renderer {row['renderer']:>7} | webview {row['webview']:>7} | "
          f"python {row['python']:>6} | total {row['total']:>7} | peak {row['peak_total']:>7} | "
          f"{row['cards']} cards, {row['pictures']} pictures, via {row['via']}", flush=True)


def reloads() -> None:
    mark("0 reloads")
    took = []
    for i in range(args.reloads):
        js("window.__r = 0; window.__t = performance.now();"
           " reloadDeals().then(() => { window.__r = performance.now() - window.__t; })")
        wait_js("window.__r !== 0", 120)
        took.append(js("window.__r"))
        if (i + 1) % args.every == 0 or i + 1 == args.reloads:
            mark(f"{i + 1} reloads", 0.5)
    result["reload_ms_median"] = round(sorted(took)[len(took) // 2]) if took else None


def every_card() -> None:
    mark("120 cards")
    peak["total"] = peak["renderer"] = 0.0
    view = "document.querySelector('#view')"
    js(f"{view}.style.scrollBehavior = 'auto'; {view}.scrollTop = 0")   # #view scrolls smoothly otherwise
    each = []
    for _ in range(100):
        r = js("(() => { if (S.shown >= filteredDeals().length) return null; const a = performance.now();"
               " fillGrid(null, null, true); return [Math.round(performance.now() - a), S.shown]; })()")
        if not r:
            break
        each.append(r)
        time.sleep(0.05)
    result["show_more_ms"] = each
    result["show_more_total_ms"] = sum(x[0] for x in each)
    for _ in range(1000):
        if not js(f"(() => {{ const v = {view}; const a = v.scrollTop; v.scrollTop = a + 700; return v.scrollTop - a; }})()"):
            break
        time.sleep(0.05)
    wait_js(f"[...document.images].filter((i) => i.complete && i.naturalWidth).length >= {args.deals - 5}", 60)
    mark("every card, scrolled to the end", 2, force_gc=False)
    mark("30 s later", 30)
    js("setView('rules'); setView('deals')")
    mark("another page and back (120 cards)", 10)


def drive() -> None:
    threading.Thread(target=sampler, daemon=True).start()
    try:
        wait_js("document.querySelectorAll('#deal-grid .card').length > 0", 120)
        result["startup_s"] = round(time.time() - T_START, 2)
        print(f"first cards after {result['startup_s']} s", flush=True)
        if args.mode != "startup":
            time.sleep(4)
            js("(() => { S.f.kind = 'all'; fillGrid(); })()")
            reloads() if args.mode == "reload" else every_card()
    except Exception as e:
        result["error"] = repr(e)
        print("error:", repr(e), flush=True)
    finally:
        stop.set()
        result["peak"] = dict(peak)
        ctl.quitting = True
        ctl.window.destroy()


try:
    webview.start(drive, gui="edgechromium", private_mode=True, icon=str(gapp.WEB / "icon.ico"))
finally:
    if has_server:
        ctl.data.stop()
    pics.shutdown()
    pics.server_close()
    if args.out:
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, ensure_ascii=False))
    for store in {id(x): x for x in (getattr(ctl, "store", None), getattr(ctl.app, "store", None)) if x}.values():
        try:
            store.close()   # Windows cannot delete an open database file
        except Exception:
            pass
    if args.keep:
        print("kept:", work)
    else:
        shutil.rmtree(work, ignore_errors=True)
