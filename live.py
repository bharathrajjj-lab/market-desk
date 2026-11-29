"""
Market Desk live robot - runs about every 15 minutes during market hours.

Downloads today's 5-minute prices for every stock and index, and writes:
  data/live.json               - latest quote for every stock + indices
  data/intraday/<SYMBOL>.json  - today's 5-minute bars (for the 1-day chart
                                 and for checking calls in the Call Tracker)

Prices come from Yahoo Finance and can lag the exchange by a few minutes;
GitHub may also start the robot late. Good for tracking, not for timing trades.

Usage:  python live.py SITE_DIR [--force]
"""

import json
import math
import sys
import time
from datetime import datetime, time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

import market_calendar

IST = ZoneInfo("Asia/Kolkata")
OPEN, CLOSE = dtime(9, 10), dtime(15, 45)
SESSION_MINUTES = 375
INDICES = [("Nifty 50", "^NSEI"), ("Sensex", "^BSESN"), ("Nifty Bank", "^NSEBANK"), ("Nifty Next 50", "^NSMIDCP"),
           ("Nifty Midcap 150", "NIFTYMIDCAP150.NS"), ("Nifty Smallcap 250", "NIFTYSMLCAP250.NS"), ("Nifty 500", "^CRSLDX"),
           ("India VIX", "^INDIAVIX"), ("USD/INR", "USDINR=X"), ("Nifty IT", "^CNXIT"), ("Nifty Auto", "^CNXAUTO"),
           ("Nifty Pharma", "^CNXPHARMA"), ("Nifty FMCG", "^CNXFMCG"), ("Nifty Metal", "^CNXMETAL"),
           ("Nifty Realty", "^CNXREALTY"), ("Nifty Energy", "^CNXENERGY"), ("Nifty PSU Bank", "^CNXPSUBANK")]
INTRADAY_DAYS = "5d"      # 5 sessions of 5-minute bars: enough for 5-min, 15-min and 1-hour charts


def r2(v, d=2):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or math.isinf(v) else round(v, d)


def market_hours(now):
    """Trading day (NSE calendar, incl. special sessions) and within the session, with a few minutes' margin."""
    win = market_calendar.session_window(now.date())
    if not win:
        return False
    start = (datetime.combine(now.date(), win[0]) - pd.Timedelta(minutes=5)).time()
    end = (datetime.combine(now.date(), win[1]) + pd.Timedelta(minutes=15)).time()
    return start <= now.time() <= end


def download(tickers):
    out = {}
    for i in range(0, len(tickers), 100):
        chunk = tickers[i:i + 100]
        try:
            raw = yf.download(chunk, period=INTRADAY_DAYS, interval="5m", group_by="ticker", auto_adjust=False,
                              threads=True, progress=False)
        except Exception as exc:
            print("chunk failed:", exc)
            continue
        for t in chunk:
            try:
                df = raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw
                df = df.dropna(subset=["Close"])
                if len(df):
                    out[t] = df
            except Exception:
                pass
        time.sleep(1)
    return out


def main(argv):
    site = Path(argv[1])
    now = datetime.now(IST)
    if not market_hours(now) and "--force" not in argv:
        st, why = market_calendar.status(now)
        print(f"Market closed at {now:%a %d %b %H:%M} IST ({why}) - live prices not updated.")
        return

    summary = json.loads((site / "data" / "summary.json").read_text(encoding="utf-8"))
    stocks = summary["stocks"]
    tickers = [f"{r['s']}.NS" for r in stocks] + [t for _, t in INDICES]
    bars = download(tickers)
    if len(bars) < len(stocks) * 0.5:
        print(f"Only {len(bars)} downloads worked - keeping the previous live data.")
        sys.exit(0)

    stock_tickers = {f"{r['s']}.NS" for r in stocks}       # the session comes from stocks only (USD/INR trades on Saturdays)
    session = max(df.index[-1] for t, df in bars.items() if t in stock_tickers).tz_convert(IST)
    session_date = session.strftime("%Y-%m-%d")
    elapsed = min(SESSION_MINUTES, max(5, (session.hour * 60 + session.minute) - (9 * 60 + 15) + 5))
    frac = elapsed / SESSION_MINUTES

    def prev_close(r):
        # daily data is as of summary['as_of']; if today's session is that same day, step back one close
        if session_date > summary["as_of"]:
            return r["price"]
        if r.get("prev_close"):          # NSE's official previous close (v6 summaries)
            return r["prev_close"]
        return r["price"] / (1 + (r["chg"] or 0) / 100) if r["price"] else None

    quotes, intraday_dir = {}, site / "data" / "intraday"
    intraday_dir.mkdir(parents=True, exist_ok=True)
    dropped = []
    for r in stocks:
        full = bars.get(f"{r['s']}.NS")
        if full is None:
            continue
        df = full[full.index.tz_convert(IST).strftime("%Y-%m-%d") == session_date]
        if df.empty:
            continue
        pc = prev_close(r)
        # sanity check: a move far beyond the stock's circuit band (or 35% without one) means bad data, not a real price
        if pc and abs(float(df["Close"].iloc[-1]) / pc - 1) > max(0.35, (r.get("band") or 0) / 100 + 0.02):
            dropped.append(r["s"])
            continue
        last, op = float(df["Close"].iloc[-1]), float(df["Open"].iloc[0])
        hi, lo = float(df["High"].max()), float(df["Low"].min())
        vol = float(df["Volume"].sum())
        value = float((df["Close"] * df["Volume"]).sum())
        volx = (vol / (r["avgvol"] * frac)) if r.get("avgvol") else None
        quotes[r["s"]] = [
            r2(last), r2((last / pc - 1) * 100 if pc else None), r2(op), r2(hi), r2(lo), int(vol),
            r2(value / 1e7, 2), r2((op / pc - 1) * 100 if pc else None, 2), r2(volx, 2),
            bool(r.get("hi52") and hi >= r["hi52"]), r2(pc),
            bool(r.get("lo52") and lo <= r["lo52"]),
        ]
        full = full[full.index.tz_convert(IST).strftime("%Y-%m-%d") <= session_date]
        epoch = [int(ts.timestamp()) for ts in full.index]
        (intraday_dir / f"{r['key']}.json").write_text(json.dumps({
            "s": r["s"], "date": session_date,
            "bars": [[e, r2(o), r2(h), r2(l), r2(c), int(v)] for e, o, h, l, c, v in
                     zip(epoch, full["Open"], full["High"], full["Low"], full["Close"], full["Volume"])],
        }, separators=(",", ":")), encoding="utf-8")

    indices = []
    for name, t in INDICES:
        df = bars.get(t)
        if df is None:
            continue
        df = df[df.index.tz_convert(IST).strftime("%Y-%m-%d") == session_date]
        m = next((x for x in summary["market"] if x["name"] == name), None)
        if df.empty or not m or not m.get("price"):
            continue
        pc = m["price"] if session_date > summary["as_of"] else m["price"] / (1 + (m["chg"] or 0) / 100)
        last = float(df["Close"].iloc[-1])
        indices.append({"name": name, "price": r2(last), "chg": r2((last / pc - 1) * 100)})

    live = {
        "updated": now.isoformat(timespec="minutes"),
        "last_bar": session.isoformat(timespec="minutes"),
        "session_date": session_date,
        "market_open": market_hours(now),
        "fields": ["last", "chg", "open", "high", "low", "volume", "value_cr", "gap", "volx", "new_high52", "prev_close", "new_low52"],
        "provider": "Yahoo Finance 5-minute bars (unofficial, delayed; typically 15-20 minutes behind NSE)",
        "status": market_calendar.status(now)[1],
        "dropped": dropped,
        "indices": indices,
        "quotes": quotes,
    }
    (site / "data" / "live.json").write_text(json.dumps(live, separators=(",", ":")), encoding="utf-8")
    print(f"Live: {len(quotes)} stocks, session {session_date}, last bar {session:%H:%M} IST" + (f"; dropped bad quotes: {dropped}" if dropped else ""))


if __name__ == "__main__":
    main(sys.argv)
