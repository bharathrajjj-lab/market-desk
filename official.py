"""
Checks Yahoo's daily prices against NSE's official end-of-day file (the "bhavcopy").

Why: Yahoo sometimes applies a split/bonus adjustment before it happens (TECHM, Nov 2026:
Yahoo halved the price for a 1:1 bonus that hadn't gone ex yet), mixes adjusted and
unadjusted bars, or is a day late. NSE's file is the exchange's own record of each
day's open, high, low, close, volume and delivery, so it wins whenever they disagree.

The file is published every trading evening at
https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_DDMMYYYY.csv
"""

import csv
import math
import urllib.request
from datetime import datetime, timedelta

import pandas as pd

BHAV_URL = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{d:%d%m%Y}.csv"
UA = {"User-Agent": "Mozilla/5.0 (Market Desk; personal use)"}
SERIES_OK = ("EQ", "BE", "BZ", "RR", "IV")   # RR = REITs, IV = InvITs
SPLIT_FACTORS = [2, 3, 4, 5, 10, 20, 1.5]   # 1.2-1.33 left out: a 20% circuit gap would look like a 1:5 bonus


def _f(x):
    try:
        v = float(str(x).strip())
        return None if math.isnan(v) else v
    except (TypeError, ValueError):
        return None


def parse_bhav(text):
    rows = list(csv.reader(text.splitlines()))
    if not rows:
        return None, {}
    head = [h.strip() for h in rows[0]]
    idx = {h: i for i, h in enumerate(head)}
    out, date = {}, None
    for row in rows[1:]:
        if len(row) < len(head):
            continue
        get = lambda k: row[idx[k]].strip()
        sym, series = get("SYMBOL"), get("SERIES")
        if series not in SERIES_OK or (sym in out and out[sym]["series"] == "EQ"):
            continue
        date = date or datetime.strptime(get("DATE1"), "%d-%b-%Y").strftime("%Y-%m-%d")
        out[sym] = {"series": series, "prev_close": _f(get("PREV_CLOSE")), "open": _f(get("OPEN_PRICE")),
                    "high": _f(get("HIGH_PRICE")), "low": _f(get("LOW_PRICE")), "close": _f(get("CLOSE_PRICE")),
                    "volume": _f(get("TTL_TRD_QNTY")), "deliv_qty": _f(get("DELIV_QTY")), "deliv_pct": _f(get("DELIV_PER")),
                    "avg_price": _f(get("AVG_PRICE"))}
    return date, out


def fetch_latest(today, max_days=7, log=print):
    """Newest bhavcopy on or before `today` (a date). Returns (YYYY-MM-DD, {symbol: row}) or (None, {})."""
    d = today
    for _ in range(max_days):
        if d.weekday() < 5:
            try:
                req = urllib.request.Request(BHAV_URL.format(d=d), headers=UA)
                with urllib.request.urlopen(req, timeout=30) as r:
                    text = r.read().decode("utf-8", "replace")
                date, rows = parse_bhav(text)
                if rows:
                    log(f"NSE official prices: {date} ({len(rows)} securities)")
                    return date, rows
            except Exception:
                pass
        d -= timedelta(days=1)
    log("NSE official price file not available - prices are Yahoo's only (unverified).")
    return None, {}


def _split_like(ratio):
    for f in SPLIT_FACTORS:
        for x in (f, 1 / f):
            if abs(ratio / x - 1) < 0.03:
                return x
    return None


def repair_jumps(df):
    """Fix one-day jumps that look like an unadjusted split/bonus (e.g. exactly 2x) by rescaling the older bars."""
    fixed = []
    c = df["Close"].values
    for i in range(len(df) - 1, 0, -1):
        prev_c, op = c[i - 1], df["Open"].iloc[i]
        if not prev_c or not op:
            continue
        f = _split_like(op / prev_c)
        if f and abs(math.log(f)) > math.log(1.4):
            df.iloc[:i, df.columns.get_indexer(["Open", "High", "Low", "Close"])] *= f
            df.iloc[:i, df.columns.get_loc("Volume")] /= f
            c = df["Close"].values
            fixed.append((df.index[i].strftime("%Y-%m-%d"), round(f, 4)))
    return fixed


def validate(prices, stocks, bhav_date, bhav, log=print):
    """
    Correct Yahoo daily frames in place using NSE's official file.
    Returns {symbol: official row} for the official date and a report dict.
    """
    report = {"date": bhav_date, "checked": 0, "rescaled": [], "filled": [], "missing": [], "jumps": []}
    if not bhav:
        return {}, report
    bd = pd.Timestamp(bhav_date)
    official = {}
    for s in stocks:
        df = prices.get(s["yahoo"])
        o = bhav.get(s["symbol"])
        if df is None or not o or not o["close"]:
            if df is not None:
                report["missing"].append(s["symbol"])
            continue
        report["checked"] += 1
        df = df.copy()
        df[["Open", "High", "Low", "Close", "Volume"]] = df[["Open", "High", "Low", "Close", "Volume"]].astype(float)
        last = df.index[-1]
        # 1. scale check against the official close (or previous close if Yahoo is a day behind)
        if bd in df.index:
            y, ref, tol = float(df.loc[bd, "Close"]), o["close"], 0.015 if last == bd else 0.08
        elif last < bd and o["prev_close"]:
            y, ref, tol = float(df["Close"].iloc[-1]), o["prev_close"], 0.015
        else:
            y, ref, tol = None, None, None
        if y and ref and abs(y / ref - 1) > tol:
            r = y / ref
            df[["Open", "High", "Low", "Close"]] = df[["Open", "High", "Low", "Close"]] / r
            df["Volume"] = df["Volume"] * r
            report["rescaled"].append({"s": s["symbol"], "factor": round(1 / r, 4)})
            log(f"  {s['symbol']}: Yahoo prices were off by {1 / r:.3f}x vs NSE - corrected")
        # 2. any leftover split-like jumps inside the history
        j = repair_jumps(df)
        if j:
            report["jumps"].append({"s": s["symbol"], "at": j})
        # 3. the official bar replaces (or adds) the official day
        row = [o["open"] or o["close"], o["high"] or o["close"], o["low"] or o["close"], o["close"], o["volume"] or 0]
        if bd in df.index:
            df.loc[bd, ["Open", "High", "Low", "Close", "Volume"]] = row
        elif last < bd:
            df.loc[bd] = row
            df = df.sort_index()
            report["filled"].append(s["symbol"])
        prices[s["yahoo"]] = df
        official[s["symbol"]] = o
    log(f"Checked {report['checked']} stocks against NSE: {len(report['rescaled'])} rescaled, "
        f"{len(report['filled'])} filled in from NSE, {len(report['jumps'])} with split-like jumps repaired")
    return official, report
