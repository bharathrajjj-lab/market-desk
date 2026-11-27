"""
Sends the daily Market Desk summary to a private Telegram group.

Runs after build_data.py in the daily robot. It only sends when the
two GitHub secrets TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set, and
only once per trading day (the 7 PM backup run won't send a duplicate).

Try it without sending:   python telegram_alert.py --dry-run
"""

import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAX_LIST = 8


def site_url():
    if os.environ.get("SITE_URL"):
        return os.environ["SITE_URL"].rstrip("/") + "/"
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repo:
        owner, name = repo.split("/", 1)
        return f"https://{owner.lower()}.github.io/{name}/"
    return ""


def inr(v):
    return "—" if v is None else f"₹{v:,.0f}" if v >= 100 else f"₹{v:,.2f}"


def build_message(summary):
    by = {r["s"]: r for r in summary["stocks"]}
    a, g, t = summary["alerts"], summary["regime"], summary["track"]
    from datetime import date
    d = date.fromisoformat(summary["as_of"])
    lines = [f"📈 <b>Market Desk — {d:%d %b %Y}</b>"]

    trend = "✅ Uptrend" if g["bull"] else "⚠️ Downtrend"
    side = "above" if g["bull"] else "below"
    lines.append(f"{trend}: Nifty {abs(g['dist_pct']):.1f}% {side} its 200-day avg · {g['breadth']:.0f}% of stocks above theirs")
    if a.get("regime_changed"):
        lines.append("🔔 <b>The market trend just changed.</b> " + (
            "Buy-the-dip setups are back on." if g["bull"] else "Setups are paused. The safer momentum plan moves to cash."))

    new = a.get("new_setups") or []
    if new:
        lines.append(f"\n🟢 <b>New buy-the-dip setups ({len(new)})</b>")
        for s in new[:MAX_LIST]:
            r = by.get(s, {}); lv = r.get("levels") or {}
            warn = " ⚠️" if r.get("flags") else ""
            lines.append(f"• {s} {inr(lv.get('entry'))} · stop {inr(lv.get('stop'))} (−{lv.get('risk_pct', 0):.0f}%){warn}")
        if len(new) > MAX_LIST:
            lines.append(f"• …and {len(new) - MAX_LIST} more on the site")

    closed = [x for x in t["setups"] if x["sym"] in set(a.get("closed_today") or []) and x.get("exit_date") == summary["as_of"]]
    if closed:
        lines.append("\n📒 <b>Closed today (track record)</b>")
        for x in closed[:MAX_LIST]:
            why = "stop hit" if x["reason"] == "stop" else "2-month review"
            lines.append(f"• {x['sym']} {x['ret']:+.1f}% ({why})")

    if a.get("rebalance_today") and t.get("rebalance"):
        rb = t["rebalance"]
        lines.append("\n🔁 <b>Monthly momentum rebalance</b>")
        if rb["sells"]:
            lines.append("Sell: " + ", ".join(rb["sells"]))
        if rb["buys"]:
            lines.append("Buy: " + ", ".join(rb["buys"]))

    st = t["stats"]
    if st["closed"]:
        lines.append(f"\nTrack record since {st['started']}: {st['closed']} closed, {st['wins']} won, avg {st['avg_closed']:+.1f}% after costs")

    url = site_url()
    if url:
        lines.append(f"\n<a href=\"{url}\">Open Market Desk</a>")
    lines.append("<i>Automated rules for personal use. Not investment advice.</i>")
    return "\n".join(lines)


def send(text, token, chat_id):
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                                   "disable_web_page_preview": "true"}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def main():
    summary = json.loads((ROOT / "data" / "summary.json").read_text(encoding="utf-8"))
    text = build_message(summary)
    if "--dry-run" in sys.argv:
        print(text)
        return
    token, chat_id = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("Telegram not set up (no TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID secrets) — skipping.")
        return
    if not summary.get("alerts", {}).get("fresh"):
        print("Already sent today's message — skipping.")
        return
    try:
        res = send(text, token, chat_id)
        print("Telegram:", "sent" if res.get("ok") else res)
    except Exception as exc:          # never fail the robot because of Telegram
        print(f"Telegram failed: {exc}")


if __name__ == "__main__":
    main()
