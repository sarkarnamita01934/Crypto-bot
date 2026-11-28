#!/usr/bin/env python3
"""২৪ ঘণ্টার সিগন্যাল বট।

  python3 main.py                  চালু (লুপ), সিগন্যাল টেলিগ্রামে যাবে
  python3 main.py --once           একবার স্ক্যান করে ফলাফল দেখাবে (টেলিগ্রামে পাঠাবে না)
  python3 main.py --once --send    একবার স্ক্যান, সিগন্যাল পেলে টেলিগ্রামেও পাঠাবে
  python3 main.py --get-chat-id    আপনার Chat ID বের করবে
  python3 main.py --test-telegram  টেস্ট মেসেজ পাঠাবে
"""
import argparse
import logging
import logging.handlers
import sys
import time
from dataclasses import asdict

import config
import telegram_bot as tg
from analyzer import analyze
from exchange import ExchangeError, Feed
from tracker import Tracker, summarize

TFS = ["1d", "4h", "1h", "15m", "5m"]
log = logging.getLogger("tradebot")
LAST = {}   # প্রতি কয়েনের সর্বশেষ বিশ্লেষণ (/status এর জন্য)


def setup_logging():
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    fh = logging.handlers.RotatingFileHandler(
        config.BASE / "bot.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    log.addHandler(sh)
    log.addHandler(fh)


def scan(feed: Feed, tracker: Tracker, notify, send_signals: bool = True):
    btc_state = None
    order = sorted(config.SYMBOLS, key=lambda s: 0 if s == "BTCUSDT" else 1)
    found = []
    for sym in order:
        try:
            data = {tf: feed.get(sym, tf) for tf in TFS}
            try:
                data["1m"] = feed.get(sym, "1m")
            except ExchangeError:
                pass                                   # 1m না পেলেও চলবে
            sig, dbg = analyze(sym, data, btc_state=btc_state)
        except ExchangeError as e:
            log.warning("%s ডেটা আনা যায়নি: %s", sym, e)
            continue
        except Exception:
            log.exception("%s বিশ্লেষণে ত্রুটি", sym)
            continue
        LAST[sym] = dbg
        if sym == "BTCUSDT":
            btc_state = dbg.get("state")
        if not sig:
            continue
        found.append(sig)
        if not send_signals:
            continue
        ok, why = tracker.can_signal(sig.symbol, sig.side, sig.created_ms)
        if ok:
            tracker.add(asdict(sig))
            notify(tg.format_signal(sig))
            log.info("সিগন্যাল: %s %s স্কোর %s", sig.symbol, sig.side, sig.score)
        else:
            log.info("সিগন্যাল স্কিপ (%s): %s %s", why, sig.symbol, sig.side)
    if send_signals:
        tracker.update(feed, notify)
    return found


# ------------------------------------------------------------------ টেলিগ্রাম কমান্ড
def reply_for(cmd: str, tracker: Tracker) -> str:
    cmd = cmd.strip().split()[0].lower().split("@")[0] if cmd.strip() else ""
    if cmd in ("/start", "/help"):
        return ("কমান্ড:\n/status — প্রতি কয়েনের বর্তমান স্কোর\n/active — চালু সিগন্যাল\n"
                "/stats — এ পর্যন্ত ফলাফল (পেপার রেকর্ড)")
    if cmd == "/status":
        if not LAST:
            return "এখনো স্ক্যান শেষ হয়নি, একটু অপেক্ষা করুন।"
        lines = [f"স্ক্যান: {len(LAST)} কয়েন (সিগন্যালের জন্য স্কোর ≥ {config.MIN_SCORE:g})"]
        for sym, d in LAST.items():
            if d.get("note"):
                lines.append(f"{sym}: {d['note']}")
                continue
            lines.append(f"{sym}: লং {d['long']['score']} | শর্ট {d['short']['score']}")
        return "\n".join(lines)
    if cmd == "/active":
        if not tracker.active:
            return "কোনো সিগন্যাল চালু নেই।"
        return "\n".join(
            f"{a['symbol']} {a['side']} | Entry {a['entry']:.6g} | SL {a['sl']:.6g} | TP {a['tp']:.6g}"
            for a in tracker.active)
    if cmd == "/stats":
        s = summarize(tracker.history)
        if not s["n"]:
            return "এখনো কোনো সিগন্যাল শেষ হয়নি।"
        pf = "∞" if s["profit_factor"] == float("inf") else f"{s['profit_factor']:.2f}"
        return (f"মোট: {s['n']} | TP {s['tp']} | SL {s['sl']} | মেয়াদ শেষ {s['expired']}\n"
                f"উইনরেট: {s['winrate']:.1f}% | নেট: ${s['net']:,.1f} | প্রফিট ফ্যাক্টর: {pf}")
    return ""


class Commands:
    def __init__(self, tracker: Tracker):
        self.tracker = tracker
        self.offset = 0

    def drain(self):
        ups = tg.get_updates(0)
        if ups:
            self.offset = ups[-1]["update_id"] + 1

    def poll(self):
        if not tg.enabled():
            return
        for u in tg.get_updates(self.offset):
            self.offset = u["update_id"] + 1
            m = u.get("message") or {}
            if str(m.get("chat", {}).get("id")) != str(config.TELEGRAM_CHAT_ID):
                continue                               # অন্য কারও মেসেজ উপেক্ষা
            text = m.get("text", "")
            if text.startswith("/"):
                r = reply_for(text, self.tracker)
                if r:
                    tg.send(r)


# ------------------------------------------------------------------ CLI
def cmd_get_chat_id():
    if not config.TELEGRAM_TOKEN:
        print("আগে .env ফাইলে TELEGRAM_TOKEN বসান।")
        return
    ups = tg.get_updates(0)
    seen = {}
    for u in ups:
        c = (u.get("message") or {}).get("chat")
        if c:
            seen[c["id"]] = c.get("first_name") or c.get("title") or ""
    if not seen:
        print("কিছু পাইনি। টেলিগ্রামে আপনার বটকে খুলে /start লিখে পাঠান, তারপর আবার চালান।")
    for cid, name in seen.items():
        print(f"Chat ID: {cid}   ({name})")


def print_scan(found):
    print(f"\n{'কয়েন':<10}{'দাম':>12}{'লং':>6}{'শর্ট':>6}  নোট")
    for sym in config.SYMBOLS:
        d = LAST.get(sym)
        if not d:
            print(f"{sym:<10}{'—':>12}   ডেটা আসেনি")
            continue
        if d.get("note"):
            print(f"{sym:<10}{'—':>12}   {d['note']}")
            continue
        blocks = d["long"]["block"] + d["short"]["block"]
        print(f"{sym:<10}{d['price']:>12.5g}{d['long']['score']:>6}{d['short']['score']:>6}  "
              + ("; ".join(blocks[:2]) if blocks else ""))
    print(f"\nসিগন্যাল পাওয়া গেছে: {len(found)}")
    for s in found:
        print("\n" + tg._strip_html(tg.format_signal(s)))


def run_cron(feed=None, tracker=None) -> int:
    """GitHub Actions-এর মতো শিডিউলারের জন্য: একবার স্ক্যান করে বেরিয়ে যায়।
    টেলিগ্রামের offset ও heartbeat-এর সময় state.json-এর meta-তে থাকে।"""
    feed = feed or Feed()
    tracker = tracker or Tracker()
    now = time.time()
    scan(feed, tracker, tg.send)

    # কমান্ড (/status ইত্যাদি) — প্রতি রানে একবার, তাই উত্তর আসতে একটু দেরি হতে পারে
    cmds = Commands(tracker)
    if "tg_offset" in tracker.meta:
        cmds.offset = int(tracker.meta["tg_offset"])
    elif tg.enabled():
        cmds.drain()                                  # প্রথমবার: পুরনো মেসেজ বাদ
    try:
        cmds.poll()
    except Exception:
        log.exception("কমান্ড পোলিং ত্রুটি")
    if tg.enabled():
        tracker.meta["tg_offset"] = cmds.offset

    # কোনো কয়েনেরই ডেটা না এলে (যেমন এক্সচেঞ্জ ব্লক) জানাও — ৬ ঘণ্টায় একবার
    failed = not LAST
    if failed and now - tracker.meta.get("last_warn", 0) > 6 * 3600:
        tg.send("⚠️ কোনো কয়েনের ডেটা আনা যায়নি (এক্সচেঞ্জ ব্লক বা নেটওয়ার্ক সমস্যা)। "
                "GitHub-এর Actions লগ দেখুন।")
        tracker.meta["last_warn"] = now

    # প্রথম রানে "চালু হয়েছে", তারপর প্রতি HEARTBEAT_HOURS ঘণ্টায় "বেঁচে আছি"
    if not failed:
        first = "last_beat" not in tracker.meta
        if first:
            tg.send(f"🤖 বট চালু হয়েছে ({len(config.SYMBOLS)}টা কয়েন)। প্রতি ~৫ মিনিটে স্ক্যান হবে।\n"
                    "/status দিয়ে অবস্থা দেখুন (উত্তর আসতে কয়েক মিনিট লাগতে পারে)।")
        if first or (config.HEARTBEAT_HOURS > 0
                     and now - tracker.meta["last_beat"] > config.HEARTBEAT_HOURS * 3600):
            if not first:
                s = summarize(tracker.history)
                tg.send(f"💚 বট বেঁচে আছে। চালু সিগন্যাল: {len(tracker.active)} | এ পর্যন্ত শেষ: {s['n']}")
            tracker.meta["last_beat"] = now
    tracker.save()
    return 1 if failed else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cron", action="store_true", help="একবার স্ক্যান করে বেরোয় (GitHub Actions-এর জন্য)")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--send", action="store_true", help="--once এর সাথে: টেলিগ্রামেও পাঠাও")
    ap.add_argument("--get-chat-id", action="store_true")
    ap.add_argument("--test-telegram", action="store_true")
    args = ap.parse_args()

    if args.get_chat_id:
        return cmd_get_chat_id()
    if args.test_telegram:
        ok = tg.send("✅ টেস্ট মেসেজ — বট ঠিকঠাক কানেক্টেড।")
        print("পাঠানো হয়েছে" if ok else "পাঠানো যায়নি — TOKEN / CHAT_ID দেখুন")
        return

    setup_logging()
    if args.cron:
        sys.exit(run_cron())
    feed, tracker = Feed(), Tracker()

    if args.once:
        found = scan(feed, tracker, tg.send, send_signals=args.send)
        print_scan(found)
        return

    log.info("বট চালু। কয়েন: %s | স্কোর ≥ %s | %sx | মার্জিন %s%%",
             ",".join(config.SYMBOLS), config.MIN_SCORE, config.LEVERAGE, config.MARGIN_PCT)
    if not tg.enabled():
        log.warning("টেলিগ্রাম সেট করা নেই — সিগন্যাল শুধু স্ক্রিনে/লগে দেখা যাবে।")
    cmds = Commands(tracker)
    cmds.drain()
    tg.send(f"🤖 বট চালু হয়েছে। {len(config.SYMBOLS)}টা কয়েন স্ক্যান হচ্ছে।\n/status দিয়ে অবস্থা দেখুন।")
    last_beat = time.time()
    while True:
        try:
            scan(feed, tracker, tg.send)
        except Exception:
            log.exception("স্ক্যান লুপে ত্রুটি — চলতে থাকবে")
        if config.HEARTBEAT_HOURS > 0 and time.time() - last_beat > config.HEARTBEAT_HOURS * 3600:
            s = summarize(tracker.history)
            tg.send(f"💚 বট বেঁচে আছে। চালু সিগন্যাল: {len(tracker.active)} | এ পর্যন্ত শেষ: {s['n']}")
            last_beat = time.time()
        end = time.time() + config.SCAN_INTERVAL_SEC
        while time.time() < end:
            try:
                cmds.poll()
            except Exception:
                log.exception("কমান্ড পোলিং ত্রুটি")
            time.sleep(5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nবন্ধ করা হলো।")
