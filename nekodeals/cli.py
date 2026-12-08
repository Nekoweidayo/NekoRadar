"""Command line: python -m nekodeals <command>."""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import time
from pathlib import Path

from . import __version__, registry
from .config import ConfigError, load
from .rules import OPS, RuleError, Rule, sort_values

from . import paths

DEFAULT_CONFIG = paths.config_path()


def _app(args):
    from .engine import App
    cfg = load(args.config)
    logging.getLogger().setLevel(cfg.settings["log_level"].upper())
    return App(cfg)


def _print_report(rep) -> None:
    for name, n in rep.fetched.items():
        print(f"✓ 來源 {name}：{n} 筆")
    for name in rep.skipped:
        print(f"· 來源 {name}：還沒到排程時間，略過")
    for rule, items in rep.matched.items():
        sent = rep.sent.get(rule)
        state = f"已通知 {sent}" if sent else ("安靜時段，延後" if rep.held else "未送出")
        print(f"\n▶ 規則「{rule}」符合 {len(items)} 筆（{state}）")
        for v in items[:30]:
            up = "  [即將開始]" if v["upcoming"] else ""
            print(f"   -{v['discount_pct']:>3}%  {v['price_text']:>12}  {v['title']}{up}  [{v['key']}]")
        if len(items) > 30:
            print(f"   …還有 {len(items) - 30} 筆")
    if not rep.matched:
        print("\n沒有新的符合項目。")
    for k, e in rep.errors.items():
        print(f"✗ {k}：{e}")


def cmd_init(args) -> int:
    target = Path(args.config)
    if target.exists() and not args.force:
        print(f"{target} 已存在；要覆蓋請加 --force")
        return 1
    shutil.copyfile(paths.example_config(), target)
    print(f"已建立 {target}，編輯後執行 `python -m nekodeals check`")
    return 0


def cmd_check(args) -> int:
    cfg = load(args.config)
    print(f"設定檔 OK：{cfg.path}")
    def listing(d):
        return ", ".join("%s(%s)" % (k, v["type"]) for k, v in d.items())
    rules = ", ".join(r.name + ("" if r.enabled else "(停用)") for r in cfg.rules)
    print(f"  來源 {len(cfg.sources)}：{listing(cfg.sources)}")
    print(f"  通知 {len(cfg.notifiers)}：{listing(cfg.notifiers)}")
    print(f"  規則 {len(cfg.rules)}：{rules}")
    return 0


def cmd_scan(args) -> int:
    app = _app(args)
    rep = app.scan(only=args.source or None, only_due=args.due, dry_run=args.dry_run)
    _print_report(rep)
    return 1 if rep.errors and not rep.fetched else 0


def cmd_run(args) -> int:
    app = _app(args)
    print("NekoDeals 常駐中，Ctrl+C 結束。")
    while True:
        rep = app.scan(only_due=True)
        if rep.fetched or rep.errors:
            _print_report(rep)
        wait = max(60.0, min(app.next_due_in(time.time()), 3600.0))
        if rep.held:
            wait = min(wait, 900.0)
        time.sleep(wait)


def cmd_deals(args) -> int:
    app = _app(args)
    rule = Rule.from_config({"name": "cli", "expr": args.expr or "", "stores": args.store or [],
                             "sources": args.source or []})
    rows = []
    for d in app.store.active_deals(app.sources):
        v = app.values(d)
        if (not args.free or d.free_to_keep) and rule.matches(d, v):
            rows.append(v)
    rows = sort_values(rows, args.sort)[:args.limit]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1, default=str))
        return 0
    for v in rows:
        extra = f"  評價 {v['review_pct']}%({v['review_count']})" if v.get("review_pct") is not None else ""
        up = ("  [即將開始]" if v["upcoming"] else "") + ("" if v["kind"] == "game" else f"  ({v['kind']})")
        print(f"-{v['discount_pct']:>3}%  {v['price_text']:>12}  {v['title']}{extra}{up}\n"
              f"        {v['key']}  {v['ends_text'] and '截止 ' + v['ends_text']}  {v['url']}")
    print(f"\n共 {len(rows)} 筆（資料庫內目前有效的特價）")
    return 0


def cmd_history(args) -> int:
    app = _app(args)
    rows = app.store.price_history(args.key)
    if not rows:
        print("沒有紀錄")
    for r in rows:
        print(f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(r['ts']))}  "
              f"{r['currency']} {r['price_final']}（原價 {r['price_original']}，-{r['discount_pct']}%）")
    return 0


def cmd_test_notify(args) -> int:
    app = _app(args)
    notifier = app.notifiers.get(args.name)
    if notifier is None:
        print(f"沒有名為 {args.name} 的通知；有：{', '.join(app.notifiers)}")
        return 1
    from .models import Deal
    sample = Deal(store="steam", id="0", title="NekoDeals 測試通知", url="https://store.steampowered.com/",
                  currency="TWD", price_final=0, price_original=299, discount_pct=100, free_to_keep=True,
                  ends_at=int(time.time()) + 86400 * 3, tags=["測試"], source="test")
    notifier.send("測試", [{**sample.fields(), "rule": "測試"}])
    print("已送出")
    return 0


def cmd_forget(args) -> int:
    app = _app(args)
    n = app.store.forget(args.rule)
    print(f"已清除 {n} 筆通知紀錄，下次掃描會重新通知")
    return 0


def cmd_fields(args) -> int:
    from .models import Deal
    names = list(Deal(store="", id="", title="").fields().keys()) + ["history_low", "history_points", "at_history_low"]
    print("規則／模板可用欄位：\n  " + ", ".join(n for n in names if n != "extra"))
    print("\nconditions 運算子：\n  " + ", ".join(OPS))
    print("\nexpr 函式：\n  has(tags, 'A', 'B'), has_all(...), match(regex, text), lower, len, min, max, abs, round"
          + (", " + ", ".join(registry.FUNCTIONS) if registry.FUNCTIONS else ""))
    registry.load_builtins()
    print("\n來源 type：", ", ".join(sorted(registry.SOURCES)))
    print("通知 type：", ", ".join(sorted(registry.NOTIFIERS)))
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    p = argparse.ArgumentParser(prog="nekodeals", description="本地 Steam / Epic 特價監控")
    p.add_argument("--config", default=str(DEFAULT_CONFIG))
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="建立 config.toml")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_init)
    sub.add_parser("check", help="檢查設定檔").set_defaults(fn=cmd_check)
    s = sub.add_parser("scan", help="立即掃描一次")
    s.add_argument("--source", action="append", help="只掃這個來源（可重複）")
    s.add_argument("--due", action="store_true", help="只掃到期的來源")
    s.add_argument("--dry-run", action="store_true", help="只列出結果，不通知也不記錄")
    s.set_defaults(fn=cmd_scan)
    sub.add_parser("run", help="常駐，依各來源的間隔自動掃描").set_defaults(fn=cmd_run)
    s = sub.add_parser("deals", help="查詢資料庫裡目前的特價")
    s.add_argument("--expr", help="篩選運算式，例如 \"discount_pct >= 80 and review_pct >= 90\"")
    s.add_argument("--store", action="append")
    s.add_argument("--source", action="append")
    s.add_argument("--free", action="store_true", help="只看限時免費")
    s.add_argument("--sort", default="-discount_pct")
    s.add_argument("--limit", type=int, default=50)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_deals)
    s = sub.add_parser("history", help="某個遊戲的價格紀錄")
    s.add_argument("key", help="例如 steam:1361210")
    s.set_defaults(fn=cmd_history)
    s = sub.add_parser("test-notify", help="送一則測試通知")
    s.add_argument("name")
    s.set_defaults(fn=cmd_test_notify)
    s = sub.add_parser("forget", help="清除通知紀錄")
    s.add_argument("--rule")
    s.set_defaults(fn=cmd_forget)
    sub.add_parser("fields", help="列出可用欄位、運算子與類型").set_defaults(fn=cmd_fields)

    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except (ConfigError, RuleError) as e:
        print(e)
        return 2
    except KeyboardInterrupt:
        return 130
