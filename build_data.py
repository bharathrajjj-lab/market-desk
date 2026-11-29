"""
Market Desk daily robot (version 2).

Runs on GitHub every weekday after the market closes:
  1. Downloads 2 years of daily prices for every stock in stocks.csv
     (the Nifty 500) plus the indices, USD/INR, gold and silver.
  2. Ranks momentum across all liquid stocks, checks the market trend,
     finds buy-the-dip setups and stocks to avoid (engine.py).
  3. Scores the Multibagger Watch using data/fundamentals.json
     (refreshed weekly by fundamentals.py).
  4. Writes data/summary.json and data/charts/<SYMBOL>.json for the page.

If the download mostly fails it stops WITHOUT replacing the live site.

Run it yourself with:   python build_data.py
"""

import csv
import json
import math
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import yfinance as yf

import engine
import market_calendar

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
CHART_DIR = DATA_DIR / "charts"
IST = ZoneInfo("Asia/Kolkata")

OHLCV = ["Open", "High", "Low", "Close", "Volume"]
CHUNK_SIZE = 50
MIN_SUCCESS_SHARE = 0.6
TROY_OUNCE_GRAMS = 31.1035
CHART_BARS = 260          # ~1 year on the chart

NIFTY = "^NSEI"
# Gold & silver are no longer here: commodities.py publishes Indian (IBJA) and international prices separately.
MARKET = [
    ("Nifty 50", "^NSEI", "index"),
    ("Sensex", "^BSESN", "index"),
    ("Nifty Bank", "^NSEBANK", "index"),
    ("Nifty Next 50", "^NSMIDCP", "index"),
    ("Nifty Midcap 150", "NIFTYMIDCAP150.NS", "index"),
    ("Nifty Smallcap 250", "NIFTYSMLCAP250.NS", "index"),
    ("Nifty 500", "^CRSLDX", "index"),
    ("India VIX", "^INDIAVIX", "vix"),
    ("USD/INR", "USDINR=X", "fx"),
    ("Nifty IT", "^CNXIT", "sector"),
    ("Nifty Auto", "^CNXAUTO", "sector"),
    ("Nifty Pharma", "^CNXPHARMA", "sector"),
    ("Nifty FMCG", "^CNXFMCG", "sector"),
    ("Nifty Metal", "^CNXMETAL", "sector"),
    ("Nifty Realty", "^CNXREALTY", "sector"),
    ("Nifty Energy", "^CNXENERGY", "sector"),
    ("Nifty PSU Bank", "^CNXPSUBANK", "sector"),
]

# Results of the 5-year test (Nifty 500, Dec 2021 – Nov 2026, after ~0.4% costs).
# Shown on the "How it works" page. Re-run the research to update.
EVIDENCE = {
    "period": "Dec 2021 – Nov 2026",
    "setup": {"trades": 893, "win": 51, "avg": 5.3, "random_avg": 2.4, "recent_avg": 1.0, "recent_random": -0.1, "avg_win": 20.6, "avg_loss": -10.2, "profit_factor": 2.05, "days": 32.1, "worst": -28.9},
    "momentum": {"cagr": 38.5, "dd": -29.6, "cagr_safe": 29.0, "dd_safe": -16.7, "ew_cagr": 23.8, "ew_dd": -20.9, "nifty_cagr": 8.3},
    "old_score": {"cagr": 17.5},
    "trailing": {"avg": 3.6, "worst10": -10.6, "fixed_worst10": -14.0},
    # Day-by-day replay of the live robot, Jan–Nov 2026 (out-of-sample reality check)
    "replay_2026": {"period": "Jan – Nov 2026", "setups": 91, "wins": 29, "setup_avg": -3.0, "momentum": 30.4},
    "sector": {"strong": 6.0, "weak": 2.6, "recent_strong": 0.8, "recent_weak": 1.4},
    # v6 research (research/v6_research.py): buy-the-dip as a portfolio, the exit/avoid list, momentum by market trend
    "setup_portfolio": {"cagr": 19.8, "max_dd": -21.2, "nifty_cagr": 8.7, "nifty_dd": -16.5, "rr": 2.01, "by_year": {"2021": {"trades": 16, "win": 44, "avg": 1.7, "nifty": 0.3}, "2022": {"trades": 171, "win": 36, "avg": -2.4, "nifty": -2.2}, "2023": {"trades": 265, "win": 72, "avg": 14.8, "nifty": 3.1}, "2024": {"trades": 253, "win": 42, "avg": 3.8, "nifty": 0.7}, "2025": {"trades": 156, "win": 45, "avg": 1.3, "nifty": 0.6}, "2026": {"trades": 32, "win": 53, "avg": 1.5, "nifty": -5.6}}, "rule": "10% of capital per trade, at most 10 open, marked to market daily"},
    "avoid": {"21d": {"avoid": 1.3, "all": 2.1, "nifty": 0.6, "fell": 49, "months": 56, "avg_n": 62, "bull_avoid": 1.4, "bear_avoid": 1.2, "bull_all": 2.3, "bear_all": 1.6}, "63d": {"avoid": 4.8, "all": 6.8, "nifty": 2.0, "fell": 45, "months": 56, "avg_n": 62, "bull_avoid": 3.9, "bear_avoid": 7.1, "bull_all": 6.2, "bear_all": 8.0}},
    "momentum_regime": {"uptrend": {"months": 39, "avg": 3.07, "nifty": 0.4, "beat": 64}, "downtrend": {"months": 16, "avg": 2.67, "nifty": 1.42, "beat": 56}},
    "momentum_monthly_dd": -32.9,
    "costs": [["STT (securities transaction tax)", "0.1% on buy and 0.1% on sell (delivery)"], ["Exchange + SEBI charges", "about 0.003% per side"], ["Stamp duty", "0.015% on buy"], ["GST", "18% on brokerage and exchange charges"], ["DP charge", "about ₹15–20 per stock sold"], ["Brokerage", "₹0–20 per order at discount brokers"], ["Slippage", "about 0.1% (buying a little above / selling a little below the last price)"], ["Total used in tests", "0.4% per round trip (buy + sell)"]],
    "multibagger": [
        {"cohort": "FY2023 results, bought Aug 2023, held 3.2 yrs", "target": "2x", "base": 33, "top": 63},
        {"cohort": "FY2024 results, bought Aug 2024, held 2.2 yrs", "target": "1.75x", "base": 9, "top": 21},
    ],
}


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------
def log(msg):
    print(f"[{datetime.now(IST):%H:%M:%S}] {msg}", flush=True)


def file_key(symbol):
    return re.sub(r"[^A-Za-z0-9]", "_", symbol)


def num(value, digits=2):
    if value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(value) or math.isinf(value):
        return None
    return round(value, digits)


def load_stocks():
    stocks = []
    with open(ROOT / "stocks.csv", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            sym = (row.get("symbol") or "").strip().upper()
            if not sym:
                continue
            industry = (row.get("industry") or "").strip()
            stocks.append({
                "symbol": sym,
                "yahoo": sym if sym.startswith("^") or "." in sym else f"{sym}.NS",
                "name": (row.get("name") or sym).strip(),
                "industry": industry,
                "fin": industry == "Financial Services",
                "groups": [g.strip() for g in (row.get("groups") or "").split(";") if g.strip()],
            })
    return stocks


# ---------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------
def _clean_frame(df):
    if df is None or df.empty:
        return None
    df = df[[c for c in OHLCV if c in df.columns]].copy()
    if "Close" not in df.columns:
        return None
    df = df.dropna(subset=[c for c in ("Open", "High", "Low", "Close") if c in df.columns])
    if "Volume" not in df.columns:
        df["Volume"] = 0.0
    df["Volume"] = df["Volume"].fillna(0)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df.index = pd.DatetimeIndex(df.index.date)      # plain dates, no timezone
    return df if len(df) >= 2 else None


def _extract(raw, ticker):
    if raw is None or raw.empty:
        return None
    if isinstance(raw.columns, pd.MultiIndex):
        if ticker in raw.columns.get_level_values(0):
            return _clean_frame(raw[ticker])
        if ticker in raw.columns.get_level_values(1):
            return _clean_frame(raw.xs(ticker, axis=1, level=1))
        return None
    return _clean_frame(raw)


def download_all(tickers, period="2y"):
    result = {}
    for start in range(0, len(tickers), CHUNK_SIZE):
        chunk = tickers[start:start + CHUNK_SIZE]
        log(f"Downloading {start + 1}-{start + len(chunk)} of {len(tickers)}")
        try:
            raw = yf.download(chunk, period=period, interval="1d", group_by="ticker",
                              auto_adjust=True, threads=True, progress=False)
            for t in chunk:
                df = _extract(raw, t)
                if df is not None:
                    result[t] = df
        except Exception as exc:
            log(f"  batch failed: {exc}")
        time.sleep(2)

    missing = [t for t in tickers if t not in result]
    if missing:
        log(f"Retrying {len(missing)} one by one")
    for t in missing:
        for attempt in range(2):
            try:
                df = _clean_frame(yf.Ticker(t).history(period=period, auto_adjust=True))
                if df is not None:
                    result[t] = df
                    break
            except Exception as exc:
                log(f"  {t} attempt {attempt + 1}: {exc}")
            time.sleep(3 * (attempt + 1))
    return result


# ---------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------
def last_change(df):
    close = df["Close"]
    price = float(close.iloc[-1])
    prev = float(close.iloc[-2]) if len(close) >= 2 else price
    return price, ((price - prev) / prev * 100 if prev else 0.0)


def build_market(prices):
    usdinr = float(prices["USDINR=X"]["Close"].iloc[-1]) if "USDINR=X" in prices else None
    items = []
    for name, ticker, kind in MARKET:
        df = prices.get(ticker)
        if df is None or (kind == "per_gram" and not usdinr):
            items.append({"name": name, "price": None, "chg": None})
            continue
        price, pct = last_change(df)
        items.append({"name": name, "ticker": ticker, "kind": kind, "price": num(price), "chg": num(pct),
                      "prev": num(float(df["Close"].iloc[-2])) if len(df) > 1 else None,
                      "date": df.index[-1].strftime("%Y-%m-%d")})
    return items


def load_fundamentals():
    path = DATA_DIR / "fundamentals.json"
    if not path.exists():
        log("No data/fundamentals.json yet — Multibagger Watch will be empty until the weekly robot runs.")
        return {}, None
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("stocks", {}), data.get("generated_at")


SEC_LIST_URL = "https://nsearchives.nseindia.com/content/equities/sec_list.csv"


def load_price_bands():
    """NSE's official list of each stock's daily price band (circuit limit %)."""
    import urllib.request
    try:
        req = urllib.request.Request(SEC_LIST_URL, headers={"User-Agent": "Mozilla/5.0 (Market Desk; personal use)"})
        with urllib.request.urlopen(req, timeout=30) as r:
            rows = list(csv.DictReader(r.read().decode("utf-8", "replace").splitlines()))
        bands = {}
        for row in rows:
            sym, band = (row.get("Symbol") or "").strip(), (row.get("Band") or "").strip()
            if sym and sym not in bands:
                bands[sym] = {"band": None if band.lower() == "no band" else num(band, 0), "series": (row.get("Series") or "").strip()}
        log(f"Price bands for {len(bands)} NSE securities")
        return bands
    except Exception as exc:
        log(f"Could not load NSE price bands ({exc})")
        return {}


def analyst_view(a, price):
    if not a:
        return None
    counts = a.get("counts") or {}
    n = sum(counts.values()) if counts else 0
    rating = None
    if n:
        score = (5 * counts.get("strongBuy", 0) + 4 * counts.get("buy", 0) + 3 * counts.get("hold", 0)
                 + 2 * counts.get("sell", 0) + counts.get("strongSell", 0)) / n
        rating = ("Strong Buy" if score >= 4.2 else "Buy" if score >= 3.5 else "Hold" if score >= 2.5
                  else "Sell" if score >= 1.8 else "Strong Sell")
    mean = a.get("mean")
    return {"mean": num(mean), "high": num(a.get("high")), "low": num(a.get("low")), "n": n, "counts": counts,
            "rating": rating, "upside": num((mean / price - 1) * 100 if mean and price else None, 1)}


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


# ---------------------------------------------------------------------
# Live track record & monthly snapshots (data/track.json, saved daily)
# ---------------------------------------------------------------------
TRACK_PATH = DATA_DIR / "track.json"
REBAL_COST = 0.004        # ~0.4% round trip on each name replaced


def load_track():
    if TRACK_PATH.exists():
        try:
            return json.loads(TRACK_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"started": None, "setups": [], "momentum": [], "multibagger": [], "last": {}}


def close_on(frames, sym, date):
    f = frames.get(sym)
    if f is None:
        return None
    pos = f.index.searchsorted(pd.Timestamp(date), side="right") - 1
    return float(f["Close"].iloc[pos]) if pos >= 0 else None


def update_track(track, frames, records, as_of, bull, mom_list, mb_list, avoid_list=None):
    by = {r["s"]: r for r in records}
    prev_last = track.get("last") or {}
    fresh = prev_last.get("date") != as_of
    track["started"] = track.get("started") or as_of

    # 1. log today's setups once per trading day (skip if already open)
    new_setups = []
    if fresh:
        open_syms = {t["sym"] for t in track["setups"] if t.get("status") != "closed"}
        for r in records:
            if r["setup"] and r["s"] not in open_syms:
                track["setups"].append({"sym": r["s"], "date": as_of, "entry": r["levels"]["entry"],
                                        "stop": r["levels"]["stop"], "risk_pct": r["levels"]["risk_pct"]})
                new_setups.append(r["s"])

    # 2. follow every setup with the tested rule
    closed_today = []
    for t in track["setups"]:
        f = frames.get(t["sym"])
        if f is None:
            continue
        res = engine.simulate_setup(f, t["date"], t["entry"], t["stop"])
        was_open = t.get("status") != "closed"
        for k in ("last_price", "exit_date", "exit_price", "reason"):
            t.pop(k, None)
        t.update({k: (round(v, 2) if isinstance(v, float) else v) for k, v in res.items()})
        if was_open and res["status"] == "closed" and res["exit_date"] == as_of:
            closed_today.append(t["sym"])

    # 3. monthly snapshots (first run of each month)
    month = as_of[:7]
    rebalance_today = False
    for key, lst in (("momentum", mom_list), ("multibagger", mb_list), ("avoid", avoid_list or [])):
        snaps = track.setdefault(key, [])
        if not snaps or snaps[-1]["month"] != month:
            if snaps and key == "momentum":
                last = snaps[-1]
                px = {s: close_on(frames, s, as_of) for s in last["list"]}
                rets = [px[s] / last["prices"][s] - 1 for s in last["list"] if px.get(s) and last["prices"].get(s)]
                last["final_ret"] = round(float(np.mean(rets)) * 100, 2) if rets else None
                rebalance_today = True
            prev = set(snaps[-1]["list"]) if snaps else set()
            turnover = len(set(lst) ^ prev) / 2 / max(len(lst), 1) if prev else 1.0
            snaps.append({"month": month, "date": as_of, "list": list(lst),
                          "prices": {s: by[s]["price"] for s in lst if s in by}, "turnover": round(turnover, 3)})

    track["last"] = {"date": as_of, "bull": bull, "setups": [r["s"] for r in records if r["setup"]]}
    alerts = {
        "fresh": fresh,
        "regime_changed": fresh and "bull" in prev_last and prev_last["bull"] != bull,
        "new_setups": new_setups,
        "closed_today": closed_today,
        "rebalance_today": rebalance_today and fresh,
    }
    return alerts


def nifty_return(nifty_close, d0, d1=None):
    """Nifty % change from the close on d0 to the close on d1 (or the latest close)."""
    s = nifty_close.dropna()
    i0 = s.index.searchsorted(pd.Timestamp(d0), side="right") - 1
    i1 = len(s) - 1 if d1 is None else s.index.searchsorted(pd.Timestamp(d1), side="right") - 1
    if i0 < 0 or i1 < i0:
        return None
    return float((s.iloc[i1] / s.iloc[i0] - 1) * 100)


def max_drawdown(curve):
    peak, worst = 1.0, 0.0
    for v in curve:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    return worst * 100


def regime_on(bull_series, date):
    pos = bull_series.index.searchsorted(pd.Timestamp(date), side="right") - 1
    return bool(bull_series.iloc[pos]) if pos >= 0 else None


def track_summary(track, by_price, nifty_close=None, frames=None, bull_series=None):
    setups = sorted((dict(t) for t in track["setups"]), key=lambda t: (t["date"], t["sym"]), reverse=True)
    closed = [t for t in setups if t.get("status") == "closed"]
    opened = [t for t in setups if t.get("status") != "closed"]
    stats = {
        "started": track.get("started"),
        "closed": len(closed),
        "wins": sum(1 for t in closed if t["ret"] > 0),
        "avg_closed": round(float(np.mean([t["ret"] - 0.4 for t in closed])), 2) if closed else None,
        "open": len(opened),
        "avg_open": round(float(np.mean([t["ret"] for t in opened])), 2) if opened else None,
    }

    # v5: fuller statistics for the live (paper) record, after ~0.4% costs, compared with the Nifty
    if nifty_close is not None:
        for t in setups:
            nr = nifty_return(nifty_close, t["date"], t.get("exit_date"))
            t["nifty"] = round(nr, 2) if nr is not None else None
    if closed:
        rets = [t["ret"] - 0.4 for t in closed]
        wins, losses = [r for r in rets if r > 0], [r for r in rets if r <= 0]
        by_exit = sorted(closed, key=lambda t: t["exit_date"])
        streak = run = 0
        for t in by_exit:
            run = run + 1 if t["ret"] - 0.4 <= 0 else 0
            streak = max(streak, run)
        vs = [t["ret"] - 0.4 - t["nifty"] for t in closed if t.get("nifty") is not None]
        stats.update({
            "avg_win": round(float(np.mean(wins)), 2) if wins else None,
            "avg_loss": round(float(np.mean(losses)), 2) if losses else None,
            "profit_factor": round(sum(wins) / abs(sum(losses)), 2) if losses and sum(losses) < 0 else None,
            "best": round(max(rets), 2), "worst": round(min(rets), 2),
            "avg_days": round(float(np.mean([t.get("days") or 0 for t in closed])), 1),
            "stops": sum(1 for t in closed if t.get("reason") == "stop"),
            "losing_streak": streak,
            "beat_nifty": round(100 * sum(1 for v in vs if v > 0) / len(vs)) if vs else None,
            "vs_nifty": round(float(np.mean(vs)), 2) if vs else None,
        })

    def live_ret(snap):
        rets = [by_price[s] / snap["prices"][s] - 1 for s in snap["list"] if by_price.get(s) and snap["prices"].get(s)]
        return round(float(np.mean(rets)) * 100, 2) if rets else None

    mom = track.get("momentum", [])
    equity, n_equity, months, curve = 1.0, 1.0, [], []
    for i, snap in enumerate(mom):
        last = i == len(mom) - 1
        r = live_ret(snap) if last else snap.get("final_ret")
        cost = snap.get("turnover", 1.0) * REBAL_COST * 100
        if r is not None:
            equity *= 1 + (r - cost) / 100
        curve.append(equity)
        nr = nifty_return(nifty_close, snap["date"], None if last else mom[i + 1]["date"]) if nifty_close is not None else None
        if nr is not None:
            n_equity *= 1 + nr / 100
        months.append({"month": snap["month"], "date": snap["date"], "ret": r, "live": last,
                       "nifty": round(nr, 2) if nr is not None else None,
                       "bull": regime_on(bull_series, snap["date"]) if bull_series is not None else None})
    reb = None
    if mom:
        cur = mom[-1]
        prev = set(mom[-2]["list"]) if len(mom) > 1 else set()
        reb = {"month": cur["month"], "date": cur["date"], "list": cur["list"],
               "buys": [s for s in cur["list"] if s not in prev] if prev else [],
               "sells": sorted(prev - set(cur["list"])), "first": not prev,
               "since": {s: (round((by_price[s] / cur["prices"][s] - 1) * 100, 2) if by_price.get(s) and cur["prices"].get(s) else None) for s in cur["list"]}}
    mbc = []
    for snap in track.get("multibagger", []):
        nr = nifty_return(nifty_close, snap["date"]) if nifty_close is not None else None
        mbc.append({"month": snap["month"], "date": snap["date"], "n": len(snap["list"]), "ret": live_ret(snap),
                    "nifty": round(nr, 2) if nr is not None else None})
    avc = []
    for snap in track.get("avoid", []):
        nr = nifty_return(nifty_close, snap["date"]) if nifty_close is not None else None
        avc.append({"month": snap["month"], "date": snap["date"], "n": len(snap["list"]), "ret": live_ret(snap),
                    "nifty": round(nr, 2) if nr is not None else None})
    mom_stats = None
    if mom:
        mom_stats = {"started": mom[0]["date"], "months": len(mom),
                     "total": round((equity - 1) * 100, 2), "nifty": round((n_equity - 1) * 100, 2),
                     "worst_drop": round(max_drawdown(curve), 2),
                     "beat_months": sum(1 for m in months if m["ret"] is not None and m["nifty"] is not None and m["ret"] > m["nifty"])}
    return {"stats": stats, "setups": setups[:200], "momentum_months": months,
            "momentum_equity": round((equity - 1) * 100, 2) if mom else None, "momentum_stats": mom_stats,
            "rebalance": reb, "mb_cohorts": mbc, "avoid_cohorts": avc}


def main():
    stocks = load_stocks()
    log(f"{len(stocks)} stocks in stocks.csv")

    tickers = [s["yahoo"] for s in stocks] + [m[1] for m in MARKET if m[1] not in [s["yahoo"] for s in stocks]]
    prices = download_all(list(dict.fromkeys(tickers)))

    # --- check every stock against NSE's official end-of-day file ---
    import official
    bhav_date, bhav = official.fetch_latest(datetime.now(IST).date(), log=log)
    official_rows, data_checks = official.validate(prices, stocks, bhav_date, bhav, log=log)

    got = sum(1 for s in stocks if s["yahoo"] in prices)
    log(f"Downloaded {got}/{len(stocks)} stocks")
    if got < len(stocks) * MIN_SUCCESS_SHARE or NIFTY not in prices:
        log("Too many downloads failed — keeping the current site. Try again later.")
        sys.exit(1)

    # --- market regime ---
    nifty_close = prices[NIFTY]["Close"]
    bull_series, nifty_sma = engine.market_regime(nifty_close)
    bull = bool(bull_series.iloc[-1])

    # --- per-stock indicators ---
    frames, skipped = {}, []
    for s in stocks:
        df = prices.get(s["yahoo"])
        if df is None or len(df) < 60:
            skipped.append(s["symbol"])
            continue
        frames[s["symbol"]] = engine.indicators(df)

    mom_rank = engine.momentum_rank_panel(frames)
    breadth_vals = [bool(f["Above200"].iloc[-1]) for f in frames.values() if f["TradedValue"].iloc[-1] >= engine.LIQUIDITY_MIN]
    breadth = 100 * sum(breadth_vals) / len(breadth_vals) if breadth_vals else None

    bands = load_price_bands()

    # --- fundamentals & multibagger ---
    fund_raw, fund_date = load_fundamentals()
    mb_items, metrics = {}, {}
    for s in stocks:
        f = frames.get(s["symbol"])
        if f is None:
            continue
        m = engine.fundamentals_metrics(fund_raw.get(s["symbol"]), float(f["Close"].iloc[-1]))
        metrics[s["symbol"]] = m
        qt = engine.quarterly_trend(fund_raw.get(s["symbol"]))
        mb_items[s["symbol"]] = {
            "m": m, "mom": num(f["Mom12_1"].iloc[-1], 4), "fin": s["fin"],
            "liquid": bool(f["TradedValue"].iloc[-1] >= engine.LIQUIDITY_MIN),
            "q_loss": bool(qt and qt["loss_latest"]),
        }
    mb = engine.multibagger_scores(mb_items)
    mb_ranked = sorted((s for s, v in mb.items() if v["eligible"]), key=lambda s: -mb[s]["score"])
    mb_rank = {s: i + 1 for i, s in enumerate(mb_ranked)}

    # --- Nifty reference for relative strength ---
    nifty_by_date = {d.strftime("%Y-%m-%d"): float(v) for d, v in nifty_close.dropna().items()}
    nifty_ret6 = float(nifty_close.iloc[-1] / nifty_close.iloc[-127] - 1) if len(nifty_close) > 127 else None
    nifty_ret12 = float(nifty_close.iloc[-1] / nifty_close.iloc[-253] - 1) if len(nifty_close) > 253 else None

    # --- records ---
    records, charts, score_items = [], {}, {}
    for s in stocks:
        sym = s["symbol"]
        f = frames.get(sym)
        if f is None:
            continue
        row = f.iloc[-1]
        mp = mom_rank[sym].iloc[-1] if sym in mom_rank else np.nan
        mp = None if pd.isna(mp) else float(mp)
        label, setup = engine.classify(row, mp if mp is not None else np.nan, bull)
        lv = engine.trade_levels(row) if setup else None
        m = metrics.get(sym)
        price, chg = float(row["Close"]), float((row["Close"] / f["Close"].iloc[-2] - 1) * 100)

        mbv = mb.get(sym)
        fr = fund_raw.get(sym) or {}
        qt = engine.quarterly_trend(fr)
        flags = engine.warning_flags(f, fr, f.index[-1].strftime("%Y-%m-%d"))
        gf = engine.growth_facts(fr)
        sm = engine.scan_metrics(f)
        sr = engine.support_resistance(f)
        off = official_rows.get(sym) if official_rows and bhav_date == f.index[-1].strftime("%Y-%m-%d") else None
        trend_score, trend_tests = engine.trend_points(f)
        ret12 = float(row["Close"] / f["Close"].iloc[-253] - 1) if len(f) > 253 else None
        score_items[sym] = {
            "mom_pct": mp, "trend": trend_score, "fin": s["fin"],
            "roe": m["roe"] if m else None, "de": m["de"] if m else None,
            "ey": m["earn_yield"] if m else None, "bm": m["book_to_mkt"] if m else None, "fcf": m["fcf_yield"] if m else None,
            "sales_cagr": gf["sales_cagr"] if gf else None, "profit_cagr": gf["profit_cagr"] if gf else None,
            "profit_loss": bool(gf and gf["profit_loss_years"]),
            "atr_pct": float(row["ATR"] / row["Close"]) if row["Close"] else None,
            "tv": float(row["TradedValue"]), "flags": len(flags),
        }
        rec = {
            "s": sym, "key": file_key(sym), "name": s["name"], "industry": s["industry"], "groups": s["groups"],
            "price": num(price), "chg": num(chg), "label": label, "setup": setup,
            "mom_pct": num(mp, 0), "mom12": num(row["Mom12_1"] * 100, 1), "ret6m": num(row["Ret6m"] * 100, 1),
            "tt": bool(row["TT"]), "above200": bool(row["Above200"]),
            "rsi": num(row["RSI"], 1), "atr": num(row["ATR"]), "volr": num(row["VolRatio"], 2),
            "sma50": num(row["SMA50"]), "sma200": num(row["SMA200"]),
            "hi52": num(row["Hi52"]), "lo52": num(row["Lo52"]),
            "tv_cr": num(row["TradedValue"] / 1e7, 2), "liquid": bool(row["TradedValue"] >= engine.LIQUIDITY_MIN),
            "levels": {k: num(v) for k, v in lv.items()} if lv else None,
            "reasons": engine.reasons(row, mp if mp is not None else np.nan, bull, label),
            "mb": {"score": mbv["score"], "eligible": mbv["eligible"], "fails": mbv["fails"], "rank": mb_rank.get(sym)} if mbv else None,
            "fund": {
                "fy": m["fy"], "mcap_cr": num(m["mcap"] / 1e7, 0), "pe": num(m["pe"], 1), "pb": num(m["pb"], 2),
                "fcf_yield": num(m["fcf_yield"] * 100 if m["fcf_yield"] is not None else None, 1),
                "earn_yield": num(m["earn_yield"] * 100 if m["earn_yield"] is not None else None, 1),
                "roe": num(m["roe"] * 100 if m["roe"] is not None else None, 1), "de": num(m["de"], 2),
                "rev_growth": num(m["rev_growth"] * 100 if m["rev_growth"] is not None else None, 1),
                "ebitda_margin": num(m["ebitda_margin"] * 100 if m["ebitda_margin"] is not None else None, 1),
                "fin": s["fin"],
                "promoter_pct": num(fr["promoter_pct"] * 100 if fr.get("promoter_pct") is not None else None, 1),
                "inst_pct": num(fr["inst_pct"] * 100 if fr.get("inst_pct") is not None else None, 1),
                "results_date": fr.get("results_date"),
                "quarters": [[q, num(v / 1e7 if v is not None else None, 0)] for q, v in (qt["history"] if qt else [])],
                "q_yoy": num(qt["yoy_best"] * 100 if qt and qt.get("yoy_best") is not None else None, 1),
                "q_yoy_quarter": qt.get("yoy_quarter") if qt else None,
                "sales_cagr": num(gf["sales_cagr"] * 100 if gf and gf["sales_cagr"] is not None else None, 1),
                "profit_cagr": num(gf["profit_cagr"] * 100 if gf and gf["profit_cagr"] is not None else None, 1),
                "growth_years": (gf["sales_years"] if gf else None),
                "sales_up": gf["sales_up"] if gf else None, "profit_up": gf["profit_up"] if gf else None, "up_of": gf["up_of"] if gf else None,
                "roce": num(m["roce"] * 100 if m.get("roce") is not None else None, 1),
                "ocf_cr": num(m["ocf"] / 1e7 if m.get("ocf") is not None else None, 0),
                "fcf_cr": num(m["fcf"] / 1e7 if m.get("fcf") is not None else None, 0),
                "ocf_ni": num(m.get("ocf_ni"), 2),
                "roe_hist": [[y, num(v * 100, 1)] for y, v in gf["roe_hist"]] if gf else [],
                "q_rev": [[q, num(v / 1e7 if v is not None else None, 0)] for q, v in gf["q_rev"]] if gf else [],
                "prom_change": [gf["prom_change"][0], num(gf["prom_change"][1], 2)] if gf and gf["prom_change"] else None,
            } if m else None,
            "trend_tests": trend_tests,
            "scan": {k: (num(v * 100, 2) if k in ("gap", "dist_hi52", "dist_lo52", "sd20") and v is not None else
                         num(v, 2) if isinstance(v, float) else v) for k, v in sm.items()} if sm else None,
            "sr": {k: [num(x) for x in v] for k, v in sr.items()},
            "verified": bool(off),
            "prev_close": num(off["prev_close"]) if off else num(float(f["Close"].iloc[-2])),
            "deliv_pct": num(off["deliv_pct"], 1) if off else None,
            "volume": int(f["Volume"].iloc[-1] or 0),
            "day": [num(row["Open"]), num(row["High"]), num(row["Low"])],
            "ret12": num(ret12 * 100 if ret12 is not None else None, 1),
            "rs6": num((row["Ret6m"] - nifty_ret6) * 100 if nifty_ret6 is not None and not pd.isna(row["Ret6m"]) else None, 1),
            "rs12": num((ret12 - nifty_ret12) * 100 if nifty_ret12 is not None and ret12 is not None else None, 1),
            "flags": [[c, t] for c, t in flags],
            "avgvol": num(f["Volume"].tail(20).mean(), 0),
            "band": (bands.get(sym) or {}).get("band"),
            "series": (bands.get(sym) or {}).get("series"),
            "analyst": analyst_view(fr.get("analyst"), price),
            "actions": fr.get("actions") or [],
            "ex_div_date": fr.get("ex_div_date"),
            "asof": f.index[-1].strftime("%Y-%m-%d"),
            "spark": [num(v) for v in f["Close"].tail(60)],
        }
        records.append(rec)

        # chart file
        tail = f.tail(CHART_BARS)
        dates = [d.strftime("%Y-%m-%d") for d in tail.index]
        setups = engine.setup_history(f, mom_rank[sym] if sym in mom_rank else pd.Series(dtype=float), bull_series)
        charts[rec["key"]] = {
            "s": sym,
            "bars": [[dates[i], num(o), num(h), num(l), num(c), int(v or 0)]
                     for i, (o, h, l, c, v) in enumerate(zip(tail["Open"], tail["High"], tail["Low"], tail["Close"], tail["Volume"]))],
            "sma20": [num(v) for v in tail["SMA20"]],
            "sma50": [num(v) for v in tail["SMA50"]],
            "sma200": [num(v) for v in tail["SMA200"]],
            **{f"ema{n}": [num(v) for v in f["Close"].ewm(span=n, adjust=False).mean().tail(CHART_BARS)] for n in (9, 20, 50, 200)},
            "markers": [d.strftime("%Y-%m-%d") for d in setups if d >= tail.index[0]],
            "nifty": [num(nifty_by_date.get(d)) for d in dates],
            "levels": rec["levels"],
        }

    # Use the date most stocks agree on; refuse to go backwards or publish half-updated data.
    from collections import Counter
    date_counts = Counter(r["asof"] for r in records)
    as_of, n_latest = max(date_counts.items(), key=lambda kv: (kv[1], kv[0]))
    newest = max(date_counts)
    if newest > as_of and date_counts[newest] >= len(records) * 0.4:
        log(f"Yahoo is mid-update ({date_counts[newest]} stocks have {newest}, {n_latest} have {as_of}) — keeping the current site. Try again later.")
        sys.exit(1)
    previous = (load_track().get("last") or {}).get("date")
    if previous and as_of < previous:
        log(f"Yahoo returned older prices ({as_of}) than the last run ({previous}) — keeping the current site. Try again later.")
        sys.exit(1)
    liquid = [r for r in records if r["liquid"]]
    lists = {
        "setups": [r["s"] for r in sorted((r for r in records if r["setup"]), key=lambda r: -(r["mom_pct"] or 0))],
        "momentum": [r["s"] for r in sorted((r for r in liquid if r["mom_pct"] is not None), key=lambda r: -r["mom12"])[:engine.MOMENTUM_LIST_SIZE]],
        "multibagger": mb_ranked[:engine.MB_LIST_SIZE],
        "avoid": [r["s"] for r in sorted((r for r in liquid if r["label"] == "AVOID"), key=lambda r: r["mom_pct"] or 0)],
    }

    scores = engine.score_components(score_items)
    for r in records:
        r["score"] = scores.get(r["s"])

    sectors = engine.sector_strength(records)
    sec_rank = {row["industry"]: row["rank"] for row in sectors}
    for r in records:
        r["sector_rank"] = sec_rank.get(r["industry"])

    track = load_track()
    alerts = update_track(track, frames, records, as_of, bull, lists["momentum"], lists["multibagger"], lists["avoid"])
    by_price = {r["s"]: r["price"] for r in records}
    track_info = track_summary(track, by_price, nifty_close, frames, bull_series)

    summary = {
        "generated_at": datetime.now(IST).isoformat(timespec="minutes"),
        "as_of": as_of,
        "fundamentals_at": fund_date,
        "regime": {
            "bull": bull,
            "nifty": num(nifty_close.iloc[-1]),
            "sma200": num(nifty_sma.iloc[-1]),
            "dist_pct": num((nifty_close.iloc[-1] / nifty_sma.iloc[-1] - 1) * 100, 1),
            "breadth": num(breadth, 0),
        },
        "market": build_market(prices),
        "stocks": records,
        "lists": lists,
        "skipped": skipped,
        "rules": {
            "leader_pct": engine.LEADER_PCT, "avoid_pct": engine.AVOID_PCT, "stop_atr": engine.STOP_ATR,
            "review": engine.REVIEW_SESSIONS, "liquidity_lakh": engine.LIQUIDITY_MIN / 1e5,
        },
        "evidence": EVIDENCE,
        "sectors": sectors,
        "track": track_info,
        "alerts": alerts,
        "disclaimer": engine.DISCLAIMER,
        "data_checks": data_checks,
        "scan_rules": engine.SCAN_RULES,
        "calendar": market_calendar.for_site(),
        "next_rebalance": market_calendar.first_trading_day_of_next_month(pd.Timestamp(as_of).date()).isoformat(),
        "sources": {"prices": "Yahoo Finance (daily), checked against NSE's official end-of-day file (bhavcopy)",
                    "official": "NSE sec_bhavdata_full: official close, previous close, volume and delivery %"},
    }

    for old in CHART_DIR.glob("*.json"):
        if old.stem not in charts:
            old.unlink()
    for key, chart in charts.items():
        write_json(CHART_DIR / f"{key}.json", chart)
    write_json(DATA_DIR / "summary.json", summary)
    TRACK_PATH.write_text(json.dumps(track, indent=1), encoding="utf-8")

    counts = {}
    for r in records:
        counts[r["label"]] = counts.get(r["label"], 0) + 1
    log(f"Done. As of {as_of}. Market {'UP' if bull else 'DOWN'}trend, breadth {breadth:.0f}%. {counts}. "
        f"Setups {len(lists['setups'])}, multibagger eligible {len(mb_ranked)}. Skipped: {skipped or 'none'}")


if __name__ == "__main__":
    main()
