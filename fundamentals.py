"""
Weekly fundamentals robot for Market Desk.

Downloads the last ~4 years of annual results (income statement, balance
sheet, cash flow) plus today's market cap for every stock in stocks.csv,
and saves them to data/fundamentals.json. build_data.py turns these into
the Multibagger Watch scores.

Fundamentals only change every quarter, so this runs once a week
(Saturday). It takes ~10-20 minutes for 500 stocks.

Run it yourself with:   python fundamentals.py
"""

import json
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yfinance as yf

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data" / "fundamentals.json"
IST = ZoneInfo("Asia/Kolkata")

# (our name, statement, Yahoo row names to try in order)
FIELDS = [
    ("revenue", "inc", ["Total Revenue", "Operating Revenue"]),
    ("net_income", "inc", ["Net Income", "Net Income Common Stockholders"]),
    ("ebitda", "inc", ["EBITDA", "Normalized EBITDA"]),
    ("op_income", "inc", ["Operating Income", "EBIT"]),
    ("interest", "inc", ["Interest Expense"]),
    ("equity", "bs", ["Stockholders Equity", "Common Stock Equity"]),
    ("debt", "bs", ["Total Debt"]),
    ("assets", "bs", ["Total Assets"]),
    ("cur_liab", "bs", ["Current Liabilities"]),
    ("cash", "bs", ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"]),
    ("shares", "bs", ["Ordinary Shares Number", "Share Issued"]),
    ("ocf", "cf", ["Operating Cash Flow"]),
    ("capex", "cf", ["Capital Expenditure"]),
    ("fcf", "cf", ["Free Cash Flow"]),
]


def _clean(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or math.isinf(v) else v


def fetch_one(symbol):
    """Return {'years': [...], field: [...], 'mcap': x} or None."""
    t = yf.Ticker(f"{symbol}.NS")
    tables = {"inc": t.income_stmt, "bs": t.balance_sheet, "cf": t.cashflow}
    inc = tables["inc"]
    if inc is None or inc.empty:
        return None

    years = sorted({c.year for tbl in tables.values() if tbl is not None and not tbl.empty for c in tbl.columns}, reverse=True)[:4]
    rec = {"years": years}

    for name, which, rows in FIELDS:
        tbl = tables[which]
        series = [None] * len(years)
        if tbl is not None and not tbl.empty:
            for row in rows:
                if row in tbl.index:
                    by_year = {c.year: _clean(v) for c, v in tbl.loc[row].items()}
                    series = [by_year.get(y) for y in years]
                    if any(v is not None for v in series):
                        break
        rec[name] = series

    try:
        rec["mcap"] = _clean(t.fast_info["marketCap"])
    except Exception:
        rec["mcap"] = None

    # Quarterly profit and revenue (last up to 8 quarters, newest first)
    rec["q_dates"], rec["q_ni"], rec["q_rev"] = [], [], []
    try:
        q = t.quarterly_income_stmt
        if q is not None and not q.empty:
            cols = sorted(q.columns, reverse=True)[:8]
            rec["q_dates"] = [c.strftime("%Y-%m-%d") for c in cols]
            for key, rows in (("q_ni", ["Net Income", "Net Income Common Stockholders"]), ("q_rev", ["Total Revenue", "Operating Revenue"])):
                row = next((r for r in rows if r in q.index), None)
                rec[key] = [_clean(q.at[row, c]) if row else None for c in cols]
    except Exception:
        pass

    # Promoter ("insiders") and institutional holding
    rec["promoter_pct"] = rec["inst_pct"] = None
    try:
        mh = t.major_holders
        if mh is not None and not mh.empty:
            vals = mh.iloc[:, 0].to_dict()
            rec["promoter_pct"] = _clean(vals.get("insidersPercentHeld"))
            rec["inst_pct"] = _clean(vals.get("institutionsPercentHeld"))
    except Exception:
        pass

    # Next results date and ex-dividend date (Yahoo has these for roughly half of stocks)
    rec["results_date"] = rec["ex_div_date"] = None
    try:
        cal = t.calendar
        if isinstance(cal, dict):
            dates = cal.get("Earnings Date")
            if dates:
                rec["results_date"] = min(dates).isoformat()
            exd = cal.get("Ex-Dividend Date")
            if exd:
                rec["ex_div_date"] = exd.isoformat() if hasattr(exd, "isoformat") else str(exd)
    except Exception:
        pass

    # Analyst consensus (an aggregate of brokers' views, published by Yahoo)
    rec["analyst"] = None
    try:
        apt = t.analyst_price_targets or {}
        counts = None
        rs = t.recommendations_summary
        if rs is not None and not rs.empty:
            row = rs.iloc[0]
            counts = {k: int(row.get(k, 0) or 0) for k in ("strongBuy", "buy", "hold", "sell", "strongSell")}
        if apt.get("mean") or counts:
            rec["analyst"] = {
                "mean": _clean(apt.get("mean")), "median": _clean(apt.get("median")),
                "high": _clean(apt.get("high")), "low": _clean(apt.get("low")),
                "counts": counts,
            }
    except Exception:
        pass

    # Corporate actions: last 6 dividends / splits (bonus issues show up as splits)
    rec["actions"] = []
    try:
        a = t.actions
        if a is not None and not a.empty:
            for d, row in a.tail(12).iloc[::-1].iterrows():
                div, split = _clean(row.get("Dividends")), _clean(row.get("Stock Splits"))
                if div:
                    rec["actions"].append([d.strftime("%Y-%m-%d"), "dividend", div])
                if split:
                    rec["actions"].append([d.strftime("%Y-%m-%d"), "split", split])
            rec["actions"] = rec["actions"][:6]
    except Exception:
        pass

    return rec


def fetch_with_retry(symbol, tries=3):
    for attempt in range(tries):
        try:
            rec = fetch_one(symbol)
            if rec:
                return symbol, rec
        except Exception as exc:
            if attempt == tries - 1:
                print(f"  {symbol}: {exc}", flush=True)
        time.sleep(2 * (attempt + 1))
    return symbol, None


def load_symbols():
    import csv
    with open(ROOT / "stocks.csv", newline="", encoding="utf-8") as f:
        return [r["symbol"].strip().upper() for r in csv.DictReader(f) if r.get("symbol")]


def main(symbols=None, workers=4):
    symbols = symbols or load_symbols()
    old = {}
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8")).get("stocks", {})
        except Exception:
            old = {}

    result, failed = {}, []
    today = datetime.now(IST).strftime("%Y-%m-%d")
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(fetch_with_retry, s) for s in symbols]
        for n, fut in enumerate(as_completed(futures), 1):
            sym, rec = fut.result()
            if rec:
                # keep a rolling history of promoter holding to spot steady selling
                hist = (old.get(sym) or {}).get("promoter_hist", [])
                if rec.get("promoter_pct") is not None:
                    hist = [h for h in hist if h[0] != today] + [[today, rec["promoter_pct"]]]
                rec["promoter_hist"] = hist[-26:]
                result[sym] = rec
            elif sym in old:
                result[sym] = old[sym]        # keep last week's numbers
                failed.append(sym)
            else:
                failed.append(sym)
            if n % 50 == 0:
                print(f"{n}/{len(symbols)} done ({time.time() - t0:.0f}s)", flush=True)

    if len(result) < len(symbols) * 0.5:
        print("Too many failures — keeping last week's file.")
        sys.exit(1)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "generated_at": datetime.now(IST).isoformat(timespec="minutes"),
        "stocks": result,
    }, separators=(",", ":")), encoding="utf-8")
    print(f"Saved fundamentals for {len(result)} stocks; {len(failed)} failed or reused: {failed[:20]}")


if __name__ == "__main__":
    main()
