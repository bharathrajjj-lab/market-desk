"""
Market Desk news and filings robot.

Only public feeds that are published for exactly this use:
  * Google News RSS        - headlines per company, plus two market feeds:
                             "stocks to buy today" articles and broker calls
                             (rating / target-price stories) in the news.
  * NSE and BSE RSS        - official "latest corporate announcements".
                             These list only the newest filings across all
                             companies, so the robot checks them often and
                             builds each company's history over time.

Only headlines, sources, dates and links are stored - never article text.

Usage (the robots call this; you don't need to):
  python feeds.py SITE_DIR --news all|lists --headlines --filings
"""

import csv
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
IST = ZoneInfo("Asia/Kolkata")
UA = {"User-Agent": "Mozilla/5.0 (Market Desk; personal use)"}

NEWS_PER_STOCK = 8
NEWS_MAX_AGE_DAYS = 30
FILINGS_PER_STOCK = 10

NSE_RSS = "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml"
BSE_RSS = "https://www.bseindia.com/data/xml/announcements.xml"

BROKERS = [
    "Motilal Oswal", "Sharekhan", "ICICI Securities", "Kotak Institutional Equities", "HDFC Securities",
    "Nuvama", "JM Financial", "Axis Securities", "Emkay", "Prabhudas Lilladher", "Anand Rathi",
    "Jefferies", "Nomura", "Morgan Stanley", "CLSA", "Goldman Sachs", "Macquarie", "Bernstein",
]
BROKER_WORDS = re.compile(
    r"\b(target|buy|sell|upgrade|downgrade|overweight|underweight|outperform|underperform|"
    r"neutral|accumulate|reduce|add rating|rating|initiat|coverage|price objective)\b", re.I)
INDIA_WORDS = re.compile(r"(nifty|sensex|\bnse\b|\bbse\b|₹|\brs\.?\s?\d|india|dalal street|bagadia|"
                         r"sumeet|anand rathi|choice broking|religare|kotak securities|motilal|sharekhan|icici|hdfc securities|angel one)", re.I)
SEO_JUNK = re.compile(r"(share price today|stock price today|share price live|stock price live|price, chart|"
                      r"share price target 20\d\d|price prediction|prediction for tomorrow|stock quote|live updates on .* share price)", re.I)
TODAY_WORDS = re.compile(r"(stocks? to buy|buy or sell|stock picks?|intraday|trading ideas?|stocks? to watch|recommend)", re.I)


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------
def now_ist():
    return datetime.now(IST)


def get(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def tag(block, name):
    m = re.search(rf"<{name}[^>]*>(.*?)</{name}>", block, re.S)
    if not m:
        return ""
    text = m.group(1).strip()
    text = re.sub(r"^<!\[CDATA\[(.*)\]\]>$", r"\1", text, flags=re.S)
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def parse_date(text):
    text = (text or "").strip()
    for fn in (parsedate_to_datetime,
               lambda t: datetime.strptime(t, "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST),
               lambda t: datetime.strptime(t, "%d-%b-%Y %H:%M").replace(tzinfo=IST)):
        try:
            d = fn(text)
            return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(IST)
        except Exception:
            continue
    return None


def rss_items(text):
    return re.findall(r"<item>(.*?)</item>", text, re.S)


def norm_name(name):
    n = name.lower().replace("&", " and ")
    n = re.sub(r"\(\d+\)", " ", n)                          # BSE scrip code
    n = re.sub(r"\b(limited|ltd|the|india|co|company|corporation|corp|inc)\b", " ", n)
    n = re.sub(r"[^a-z0-9 ]", " ", n)
    return re.sub(r"\s+", " ", n).strip()


def load_stocks():
    with open(ROOT / "stocks.csv", newline="", encoding="utf-8") as f:
        return [r for r in csv.DictReader(f) if r.get("symbol")]


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def google_news(query, when=None):
    q = query + (f" when:{when}" if when else "")
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"})
    out = []
    for it in rss_items(get(url)):
        title, src = tag(it, "title"), tag(it, "source")
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        d = parse_date(tag(it, "pubDate"))
        out.append({"t": title, "src": src, "url": tag(it, "link"), "ts": d.isoformat(timespec="minutes") if d else None})
    return out


def name_matcher(stocks):
    """Find stock symbols mentioned in a headline (full company name, or a distinctive symbol)."""
    pats = []
    for r in stocks:
        nm = norm_name(r["name"])
        if len(nm) >= 5:
            pats.append((re.compile(r"\b" + re.escape(nm) + r"\b"), r["symbol"]))
        sym = r["symbol"]
        if len(sym) >= 5 and sym.isalpha():
            pats.append((re.compile(r"\b" + re.escape(sym.lower()) + r"\b"), sym))

    def match(text):
        t = norm_name(text)
        return sorted({s for p, s in pats if p.search(t)})
    return match


# ---------------------------------------------------------------------
# Company news
# ---------------------------------------------------------------------
def company_news(row):
    name = re.sub(r"\s*\(.*?\)", "", row["name"]).strip()
    items = google_news(f'"{name}" (share OR shares OR stock)')
    cutoff = now_ist() - timedelta(days=NEWS_MAX_AGE_DAYS)
    keep = []
    for it in items:
        d = datetime.fromisoformat(it["ts"]) if it["ts"] else None
        if d and d < cutoff:
            continue
        if SEO_JUNK.search(it["t"]):
            continue
        it["broker"] = bool(BROKER_WORDS.search(it["t"]) and any(b.lower() in it["t"].lower() for b in BROKERS + ["brokerage", "analyst"]))
        keep.append(it)
    keep.sort(key=lambda x: x["ts"] or "", reverse=True)
    return keep[:NEWS_PER_STOCK]


def update_news(site, symbols, stocks):
    path = Path(site) / "data" / "news.json"
    data = load_json(path, {"stocks": {}})
    by = {r["symbol"]: r for r in stocks}
    todo = [by[s] for s in symbols if s in by]
    ok = 0

    def work(row):
        time.sleep(0.3)
        try:
            return row["symbol"], company_news(row)
        except Exception:
            return row["symbol"], None

    with ThreadPoolExecutor(max_workers=3) as pool:
        for sym, items in pool.map(work, todo):
            if items is not None:
                data["stocks"][sym] = items
                ok += 1
    data["generated_at"] = now_ist().isoformat(timespec="minutes")
    save_json(path, data)
    print(f"News: updated {ok}/{len(todo)} companies")


# ---------------------------------------------------------------------
# Market headline feeds
# ---------------------------------------------------------------------
def update_headlines(site, stocks):
    match = name_matcher(stocks)
    path = Path(site) / "data" / "market_news.json"
    data = load_json(path, {})

    def collect(queries, when, keep_if, limit):
        seen, out = set(), []
        for q in queries:
            try:
                items = google_news(q, when)
            except Exception:
                continue
            for it in items:
                if re.search(r"facebook|instagram|youtube|telegram|reddit|^x$|twitter", it["src"] or "", re.I):
                    continue
                key = re.sub(r"\W+", "", it["t"].lower())[:80]
                if key in seen or not keep_if(it["t"]):
                    continue
                seen.add(key)
                it["syms"] = match(it["t"])
                out.append(it)
            time.sleep(0.5)
        out.sort(key=lambda x: x["ts"] or "", reverse=True)
        return out[:limit]

    today = collect(["stocks to buy today India", "intraday stocks to buy today Nifty", "buy or sell stocks today Sumeet Bagadia",
                     "stocks to watch today NSE", "stock market today trading ideas Nifty"], "1d",
                    lambda t: bool(TODAY_WORDS.search(t)) and bool(INDIA_WORDS.search(t) or match(t)), 25)
    brokers = collect([f'"{b}" target price India stock' for b in BROKERS] + ["brokerage target price stock India",
                      "upgrade downgrade stock rating India", "brokerages bullish stocks target price NSE"], "3d",
                      lambda t: bool(re.search(r"target|rating|upgrade|downgrade|\bbuy\b|\bsell\b|initiat|overweight|underweight|accumulate", t, re.I))
                      and bool(match(t)) and not SEO_JUNK.search(t), 40)
    if today:
        data["stocks_to_buy"] = today
    if brokers:
        data["broker_calls"] = brokers
    data["generated_at"] = now_ist().isoformat(timespec="minutes")
    save_json(path, data)
    print(f"Headlines: {len(today)} 'stocks to buy', {len(brokers)} broker calls")


# ---------------------------------------------------------------------
# Exchange filings
# ---------------------------------------------------------------------
def update_filings(site, stocks):
    path = Path(site) / "data" / "filings.json"
    data = load_json(path, {"stocks": {}})
    names = {}
    for r in stocks:
        names.setdefault(norm_name(r["name"]), r["symbol"])

    found = 0
    for ex, url in (("NSE", NSE_RSS), ("BSE", BSE_RSS)):
        try:
            items = rss_items(get(url))
        except Exception as exc:
            print(f"Filings: {ex} feed failed ({exc})")
            continue
        for it in items:
            sym = names.get(norm_name(tag(it, "title")))
            if not sym:
                continue
            desc = tag(it, "description")
            subject = desc.split("|SUBJECT:")[-1].strip() if "|SUBJECT:" in desc else ""
            text = desc.split("|SUBJECT:")[0].strip() if "|SUBJECT:" in desc else desc
            d = parse_date(tag(it, "pubDate"))
            rec = {"ex": ex, "subject": subject[:120], "t": text[:240], "url": tag(it, "link"),
                   "ts": d.isoformat(timespec="minutes") if d else None}
            lst = data["stocks"].setdefault(sym, [])
            if any(x["url"] == rec["url"] for x in lst):
                continue
            lst.append(rec)
            lst.sort(key=lambda x: x["ts"] or "", reverse=True)
            del lst[FILINGS_PER_STOCK:]
            found += 1
    data["generated_at"] = now_ist().isoformat(timespec="minutes")
    data.setdefault("started", data["generated_at"])
    data["governance"] = governance_flags(data["stocks"])
    save_json(path, data)
    print(f"Filings: {found} new for tracked companies; governance flags for {len(data['governance'])}")


# Exchange filings whose wording often signals a governance or financial-stress problem.
# A keyword match is a prompt to read the filing, not proof of wrongdoing.
GOVERNANCE = [
    ("auditor", re.compile(r"(resignation|resigned|resigns)[^|]{0,60}(statutory )?auditor|auditor[^|]{0,40}(resign|resignation)", re.I), "Auditor resignation"),
    ("default", re.compile(r"\bdefault\b|delay in (payment|servicing)|non[- ]payment of (interest|principal)", re.I), "Possible payment default or delay"),
    ("regulator", re.compile(r"show[- ]cause|SEBI (order|notice)|adjudication order|penalty|search and seizure|enforcement directorate|\bED\b raid|income tax search", re.I), "Regulatory action, penalty or search"),
    ("pledge", re.compile(r"pledge|encumbrance", re.I), "Promoter share pledge or encumbrance disclosure"),
    ("insolvency", re.compile(r"insolvency|NCLT|IBC\b|winding up", re.I), "Insolvency or NCLT proceedings"),
    ("fraud", re.compile(r"fraud|forensic audit|misappropriation|whistle[- ]?blower", re.I), "Fraud, forensic audit or whistle-blower matter"),
    ("rating", re.compile(r"(rating|ratings)[^|]{0,60}(downgrad|revised to|watch with negative)|downgrade", re.I), "Credit rating downgrade"),
    ("exit", re.compile(r"resignation of[^|]{0,40}(independent director|chief financial officer|CFO|managing director|CEO)", re.I), "Senior resignation (CFO, CEO, MD or independent director)"),
]


def governance_flags(stocks):
    out = {}
    for sym, items in stocks.items():
        hits = []
        for x in items:
            text = f"{x.get('subject', '')} | {x.get('t', '')}"
            for code, rx, label in GOVERNANCE:
                if rx.search(text) and not any(h[0] == code for h in hits):
                    hits.append([code, label, (x.get("ts") or "")[:10], x.get("url")])
        if hits:
            out[sym] = hits
    return out


# ---------------------------------------------------------------------
def list_symbols(site):
    """Stocks worth refreshing news for during the day: on any list or moving a lot."""
    s = load_json(Path(site) / "data" / "summary.json", {})
    syms = set()
    for v in (s.get("lists") or {}).values():
        syms.update(v)
    syms.update((s.get("track") or {}).get("rebalance", {}).get("list", []) if s.get("track") else [])
    live = load_json(Path(site) / "data" / "live.json", {})
    q = live.get("quotes") or {}
    movers = sorted(q, key=lambda k: abs(q[k][1] or 0), reverse=True)[:30]
    syms.update(movers)
    return sorted(syms)


def main(argv):
    site = argv[1]
    stocks = load_stocks()
    if "--filings" in argv:
        update_filings(site, stocks)
        try:                                   # gold & silver ride along with every filings run (self-throttled to 30 min)
            import commodities
            commodities.update(site)
        except Exception as exc:
            print("commodities failed:", exc)
    if "--headlines" in argv:
        update_headlines(site, stocks)
    if "--news" in argv:
        which = argv[argv.index("--news") + 1]
        syms = [r["symbol"] for r in stocks] if which == "all" else list_symbols(site)
        update_news(site, syms, stocks)


if __name__ == "__main__":
    main(sys.argv)
