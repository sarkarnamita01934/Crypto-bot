"""টেলিগ্রাম: মেসেজ পাঠানো + কমান্ড (/status /active /stats) পড়া।"""
import html
import json
import logging
import urllib.parse
import urllib.request

import config
from indicators import fmt_price

log = logging.getLogger("tradebot")
_API = "https://api.telegram.org/bot{}/{}"


def enabled() -> bool:
    return bool(config.TELEGRAM_TOKEN and config.TELEGRAM_CHAT_ID)


def _call(method: str, params: dict, timeout: int = 20):
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(_API.format(config.TELEGRAM_TOKEN, method), data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _strip_html(t: str) -> str:
    import re
    return html.unescape(re.sub(r"<[^>]+>", "", t))


def _chunks(text: str, limit: int = 3800):
    cur = ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > limit and cur:
            yield cur
            cur = ""
        cur += line + "\n"
    if cur.strip():
        yield cur


def send(text: str, chat_id: str = None) -> bool:
    chat = chat_id or config.TELEGRAM_CHAT_ID
    if not config.TELEGRAM_TOKEN or not chat:
        print("[টেলিগ্রাম বন্ধ — শুধু স্ক্রিনে]\n" + _strip_html(text) + "\n")
        return False
    ok = True
    for part in _chunks(text):
        try:
            resp = _call("sendMessage", {
                "chat_id": chat, "text": part, "parse_mode": "HTML",
                "disable_web_page_preview": "true",
            })
            ok = ok and bool(resp.get("ok"))
        except Exception as e:
            log.error("টেলিগ্রাম পাঠানো ব্যর্থ: %s", e)
            ok = False
    return ok


def get_updates(offset: int = 0):
    try:
        resp = _call("getUpdates", {"offset": offset, "timeout": 0}, timeout=15)
        return resp.get("result", []) if resp.get("ok") else []
    except Exception as e:
        log.debug("getUpdates ব্যর্থ: %s", e)
        return []


# ------------------------------------------------------------------ ফরম্যাট
def format_signal(sig) -> str:
    e = html.escape
    icon = "🟢" if sig.side == "LONG" else "🔴"
    base = sig.symbol[:-4] if sig.symbol.endswith("USDT") else sig.symbol
    acct_pct = sig.loss_usd / config.ACCOUNT_USD * 100
    sl_sign, tp_sign = ("−", "+")
    lines = [
        f"{icon} <b>{sig.side} সিগন্যাল — {e(sig.symbol)}</b>",
        f"স্কোর: <b>{sig.score}/100</b>  |  R:R = 1:{sig.rr:.2f}",
        "",
        f"📍 <b>Entry:</b> <code>{fmt_price(sig.entry)}</code>  (জোন {fmt_price(sig.entry_lo)} – {fmt_price(sig.entry_hi)})",
        f"🛑 <b>Stop Loss:</b> <code>{fmt_price(sig.sl)}</code>  ({sl_sign}{sig.sl_pct:.2f}%)",
        f"🎯 <b>Take Profit:</b> <code>{fmt_price(sig.tp)}</code>  ({tp_sign}{sig.tp_pct:.2f}%)",
        "",
        f"💼 <b>পজিশন ({config.LEVERAGE:g}x, Isolated)</b>",
        f"Margin: ${sig.margin:,.0f} (অ্যাকাউন্টের {config.MARGIN_PCT:g}%)",
        f"Position size: ${sig.notional:,.0f}  (≈ {sig.qty:.4g} {e(base)})",
        f"SL হলে ক্ষতি: ≈ ${sig.loss_usd:,.1f} (অ্যাকাউন্টের {acct_pct:.2f}%)",
        f"TP হলে লাভ: ≈ ${sig.gain_usd:,.1f}",
        f"ফি (আনুমানিক, দুই দিক): ≈ ${sig.fees_usd:,.1f}",
        "",
        "📊 <b>ট্রেড সেটআপের কারণ:</b>",
    ]
    lines += [f"• {e(r)}" for r in sig.reasons[:10]]
    if sig.warnings:
        lines += ["", "⚠️ <b>সতর্কতা:</b>"] + [f"• {e(w)}" for w in sig.warnings]
    lines += [
        "",
        f"⏱ এন্ট্রি জোন {config.ENTRY_VALID_MIN} মিনিট ভ্যালিড। দাম জোনের বাইরে চলে গেলে ট্রেড স্কিপ করুন।",
        "ℹ️ এটি আর্থিক পরামর্শ নয়। নিজের রিস্কে ট্রেড করুন।",
    ]
    return "\n".join(lines)


def format_close(sig: dict, res: dict, pnl: float) -> str:
    e = html.escape
    emoji = {"TP": "✅ TAKE PROFIT", "SL": "❌ STOP LOSS", "EXPIRED": "⌛ মেয়াদ শেষ"}[res["result"]]
    return (
        f"{emoji} — <b>{e(sig['symbol'])} {sig['side']}</b>\n"
        f"Entry {fmt_price(sig['entry'])} → Exit {fmt_price(res['exit'])}\n"
        f"ফলাফল: <b>{'+' if pnl >= 0 else '−'}${abs(pnl):,.1f}</b> "
        f"(অ্যাকাউন্টের {pnl / config.ACCOUNT_USD * 100:+.2f}%, ফি ধরে)"
    )
