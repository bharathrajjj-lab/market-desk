"""
Gold & silver for Market Desk.

Two kinds of price, never mixed:
  * India (domestic): IBJA benchmark rates (India Bullion and Jewellers Association,
    https://ibjarates.com), published twice each trading day (AM and PM session).
    Gold 999 = 24K, 916 = 22K, per 10 grams; silver 999 per kg. Excluding 3% GST and
    making charges, so jewellers' shop prices will be higher.
  * International: COMEX front-month futures from Yahoo Finance (GC=F gold, SI=F silver),
    in US dollars per troy ounce. The rupee figure next to it is a plain currency
    conversion (no import duty, no GST), shown only for comparison.

Writes SITE/data/commodities.json and keeps the IBJA history in it (the site keeps it
between runs), so the history chart grows day by day.

Usage: python commodities.py SITE_DIR [--force]
"""

import json
import re
import sys
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo


IST = ZoneInfo("Asia/Kolkata")
IBJA_URL = "https://ibjarates.com/"
UA = {"User-Agent": "Mozilla/5.0 (Market Desk; personal use)"}
TROY_OZ_G = 31.1034768
MIN_GAP_MIN = 30          # don't fetch more often than this


def log(msg):
    print(f"[commodities] {msg}", flush=True)


def parse_ibja(html):
    """[(YYYY-MM-DD, 'AM'|'PM', {'g999','g995','g916','g750','s999'})] from the IBJA page."""
    out = []
    for block in re.findall(r"<tr>(.*?)</tr>", html, re.S):
        m = re.search(r'data-label="(AM|PM)"[^>]*>\s*<strong>\s*(\d{2}/\d{2}/\d{4})', block)
        if not m:
            continue
        cells = dict(re.findall(r'data-label="((?:Gold|Silver) \d+)"[^>]*>\s*([\d.,]+)', block))
        num = lambda k: float(cells[k].replace(",", "")) if cells.get(k) else None
        row = {"g999": num("Gold 999"), "g995": num("Gold 995"), "g916": num("Gold 916"), "g750": num("Gold 750"), "s999": num("Silver 999")}
        if not row["g999"]:
            continue
        # sanity: 24K per 10 g between ₹10k and ₹10 lakh, silver per kg between ₹10k and ₹50 lakh, 22K about 91.6% of 24K
        if not (1e4 < row["g999"] < 1e6) or (row["s999"] and not (1e4 < row["s999"] < 5e6)):
            continue
        if row["g916"] and not (0.88 < row["g916"] / row["g999"] < 0.95):
            row["g916"] = None
        date = datetime.strptime(m.group(2), "%d/%m/%Y").strftime("%Y-%m-%d")
        out.append((date, m.group(1), row))
    return out


def fetch_ibja():
    req = urllib.request.Request(IBJA_URL, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return parse_ibja(r.read().decode("utf-8", "replace"))


def clean_futures(df):
    """Drop Yahoo's duplicated rows (same OHLC and volume repeated on the next day)."""
    df = df.dropna(subset=["Close"]).copy()
    dup = (df[["Open", "High", "Low", "Close", "Volume"]].diff().abs().sum(axis=1) == 0)
    return df[~dup]


def international():
    import yfinance as yf
    raw = yf.download(["GC=F", "SI=F", "USDINR=X"], period="1y", interval="1d", group_by="ticker",
                      auto_adjust=False, progress=False, threads=True)
    out = {}
    fx = raw["USDINR=X"].dropna(subset=["Close"]) if "USDINR=X" in raw.columns.get_level_values(0) else None
    usdinr = float(fx["Close"].iloc[-1]) if fx is not None and len(fx) else None
    out["usdinr"] = {"rate": round(usdinr, 4) if usdinr else None, "date": fx.index[-1].strftime("%Y-%m-%d") if usdinr else None}
    for key, t, name in (("gold", "GC=F", "Gold"), ("silver", "SI=F", "Silver")):
        try:
            df = clean_futures(raw[t])
        except Exception:
            continue
        if len(df) < 2:
            continue
        last, prev = df.iloc[-1], df.iloc[-2]
        px = float(last["Close"])
        item = {
            "name": f"{name} COMEX futures (front month)", "exchange": "COMEX (CME Group)", "unit": "US$ per troy ounce",
            "price": round(px, 2), "prev": round(float(prev["Close"]), 2), "date": df.index[-1].strftime("%Y-%m-%d"),
            "prev_date": df.index[-2].strftime("%Y-%m-%d"), "chg_pct": round((px / float(prev["Close"]) - 1) * 100, 2),
            "volume": int(last["Volume"] or 0),
            "history": [[d.strftime("%Y-%m-%d"), round(float(c), 2)] for d, c in df["Close"].items()],
        }
        if usdinr:
            per_g = px * usdinr / TROY_OZ_G
            item["inr_equiv"] = round(per_g * (10 if key == "gold" else 1000), 0)
            item["inr_unit"] = "₹ per 10 g" if key == "gold" else "₹ per kg"
        item["thin"] = item["volume"] < 1000
        out[key] = item
    return out


def merge_history(old, rows):
    seen = {(h[0], h[1]): h for h in old}
    for date, sess, r in rows:
        seen[(date, sess)] = [date, sess, r["g999"], r["g916"], r["s999"]]
    hist = sorted(seen.values(), key=lambda h: (h[0], h[1]))
    return hist[-800:]


def summarize(hist):
    """Latest IBJA rate and its change from the previous published rate of the same session type."""
    if not hist:
        return None
    last = hist[-1]
    prev = next((h for h in reversed(hist[:-1]) if h[1] == last[1] and h[0] < last[0]), None)
    g24, g22, s = last[2], last[3], last[4]
    def chg(i):
        return round((last[i] / prev[i] - 1) * 100, 2) if prev and prev[i] and last[i] else None
    return {
        "date": last[0], "session": last[1], "prev_date": prev[0] if prev else None,
        "gold24_10g": g24, "gold24_g": round(g24 / 10, 2) if g24 else None, "gold24_chg": chg(2),
        "gold22_10g": g22, "gold22_g": round(g22 / 10, 2) if g22 else None, "gold22_chg": chg(3),
        "silver_kg": s, "silver_g": round(s / 1000, 2) if s else None, "silver_chg": chg(4),
    }


def update(site, force=False):
    path = Path(site) / "data" / "commodities.json"
    old = {}
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            old = {}
    now = datetime.now(IST)
    if not force and old.get("checked") and now - datetime.fromisoformat(old["checked"]) < timedelta(minutes=MIN_GAP_MIN):
        log("checked recently - skipping")
        return
    out = dict(old)
    out["checked"] = now.isoformat(timespec="minutes")
    try:
        rows = fetch_ibja()
        if rows:
            out["ibja_history"] = merge_history(old.get("ibja_history", []), rows)
            out["india"] = summarize(out["ibja_history"])
            out["india_ok"] = now.isoformat(timespec="minutes")
            log(f"IBJA: {len(rows)} rows, latest {out['india']['date']} {out['india']['session']}")
        else:
            log("IBJA page had no rates - keeping the last good ones")
    except Exception as exc:
        log(f"IBJA not reachable ({exc}) - keeping the last good rates")
    try:
        intl = international()
        if intl.get("gold") or intl.get("silver"):
            out["intl"] = intl
            out["intl_ok"] = now.isoformat(timespec="minutes")
    except Exception as exc:
        log(f"International prices failed ({exc}) - keeping the last good ones")
    out["sources"] = {
        "india": "IBJA (India Bullion and Jewellers Association) benchmark rates, ibjarates.com. Gold 999 = 24K, 916 = 22K. Excludes 3% GST and making charges.",
        "intl": "COMEX front-month futures via Yahoo Finance (can be delayed). The ₹ figure is a currency conversion only: no import duty or GST.",
        "mcx": "MCX gold and silver futures need a paid data licence, so they aren't shown.",
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    update(sys.argv[1], "--force" in sys.argv)
