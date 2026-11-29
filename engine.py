"""
Market Desk signal engine — version 2 (evidence-based).

Every rule here was kept because it held up in a 5-year test on the
Nifty 500 (Dec 2021 – Nov 2026, weekly, after ~0.4% trading costs).
Rules that did NOT beat random picks were removed — including the old
indicator score (RSI/MACD/crossover points), which did no better than
picking stocks at random.

What the engine produces for each stock:
  * Momentum rank      — 12-month return excluding the last month, ranked
                          against all liquid Nifty 500 stocks (0-100).
  * Trend template     — price above rising 50/150/200-day averages.
  * Buy-the-dip setup  — a momentum leader (top 20%) in an uptrend that
                          dipped this week but held its 20-day average,
                          only while the Nifty is above its 200-day average.
  * Avoid              — below the 200-day average AND bottom-20% momentum.
  * Multibagger score  — small size + cheap (earnings yield, book/price)
                          + momentum + free-cash-flow yield, with safety
                          checks (profitable, positive FCF, debt in check).

Pure pandas/numpy: no network, no GUI.
"""

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------
# Settings (all tested values)
# ---------------------------------------------------------------------
LIQUIDITY_MIN = 5e6          # median daily traded value >= Rs 50 lakh
LEADER_PCT = 80              # momentum rank needed to be a "leader"
AVOID_PCT = 20               # momentum rank below this + downtrend = avoid
WEAK_PCT = 30
STOP_ATR = 3.0               # initial stop = 3 x ATR(14) below entry
REVIEW_SESSIONS = 40         # re-check the trade after ~2 months
MARKER_GAP = 10              # min sessions between chart markers
MB_LIST_SIZE = 25
MOMENTUM_LIST_SIZE = 25

DISCLAIMER = (
    "Automated rules for personal learning — not investment advice and not "
    "a SEBI-registered research service. Past test results do not guarantee "
    "future returns. Always use a stop loss and diversify."
)


# ---------------------------------------------------------------------
# Per-stock indicators
# ---------------------------------------------------------------------
def _rsi(close, period=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    return 100 - 100 / (1 + gain / loss)


def indicators(df):
    """Full-history indicator frame for one stock (OHLCV DataFrame)."""
    c = df["Close"].astype(float)
    h = df["High"].astype(float)
    l = df["Low"].astype(float)
    v = df["Volume"].astype(float).fillna(0) if "Volume" in df else pd.Series(0.0, index=df.index)

    prev = c.shift(1)
    tr = pd.concat([h - l, (h - prev).abs(), (l - prev).abs()], axis=1).max(axis=1)

    out = pd.DataFrame(index=df.index)
    out["Open"] = df["Open"].astype(float) if "Open" in df else c
    out["Close"], out["High"], out["Low"], out["Volume"] = c, h, l, v
    for n in (20, 50, 150, 200):
        out[f"SMA{n}"] = c.rolling(n, min_periods=n).mean()
    out["ATR"] = tr.rolling(14).mean()
    out["RSI"] = _rsi(c)
    out["Ret5"] = c / c.shift(5) - 1
    out["Ret6m"] = c / c.shift(126) - 1
    out["Mom12_1"] = c.shift(21) / c.shift(252) - 1
    out["Hi52"] = h.rolling(252, min_periods=200).max()
    out["Lo52"] = l.rolling(252, min_periods=200).min()
    out["TradedValue"] = (c * v).rolling(63, min_periods=40).median()
    out["VolRatio"] = v / v.rolling(20).mean().replace(0, np.nan)

    s50, s150, s200 = out["SMA50"], out["SMA150"], out["SMA200"]
    tt = (c > s50) & (s50 > s150) & (s150 > s200) & (s200 > s200.shift(21))
    out["TT"] = tt & s200.shift(21).notna()
    out["Above200"] = (c > s200) & s200.notna()
    return out


# ---------------------------------------------------------------------
# Cross-sectional pieces
# ---------------------------------------------------------------------
def momentum_rank_panel(frames):
    """Momentum rank (0-100) for every stock on every date, among liquid stocks."""
    mom = pd.DataFrame({s: f["Mom12_1"] for s, f in frames.items()})
    liq = pd.DataFrame({s: f["TradedValue"] for s, f in frames.items()}) >= LIQUIDITY_MIN
    return mom.where(liq).rank(axis=1, pct=True) * 100


def market_regime(nifty_close):
    """True when the Nifty closes above its 200-day average."""
    sma = nifty_close.rolling(200, min_periods=200).mean()
    return (nifty_close > sma) & sma.notna(), sma


def is_setup(row, mom_pct, bull):
    """Buy-the-dip setup on one bar (the rule that tested best)."""
    return bool(
        bull
        and mom_pct is not None and not np.isnan(mom_pct) and mom_pct >= LEADER_PCT
        and row["TT"]
        and row["Ret5"] < 0
        and row["Close"] > row["SMA20"]
        and row["TradedValue"] >= LIQUIDITY_MIN
    )


def setup_history(frame, mom_pct_series, bull_series):
    """Dates of past setups (thinned so markers don't crowd the chart)."""
    m = mom_pct_series.reindex(frame.index)
    b = bull_series.reindex(frame.index).fillna(False).astype(bool)
    mask = (
        b & (m >= LEADER_PCT) & frame["TT"] & (frame["Ret5"] < 0)
        & (frame["Close"] > frame["SMA20"]) & (frame["TradedValue"] >= LIQUIDITY_MIN)
    ).fillna(False).values
    dates, last = [], -10**9
    for i in np.flatnonzero(mask):
        if i - last >= MARKER_GAP:
            dates.append(frame.index[i])
            last = i
    return dates


def classify(row, mom_pct, bull):
    """Return (label, setup_bool)."""
    setup = is_setup(row, mom_pct, bull)
    mp = mom_pct if mom_pct is not None and not np.isnan(mom_pct) else None
    if setup:
        return "SETUP", True
    if mp is not None and mp >= LEADER_PCT and row["TT"]:
        return "LEADER", False
    if not row["Above200"] and mp is not None and mp < AVOID_PCT:
        return "AVOID", False
    if not row["Above200"] or (mp is not None and mp < WEAK_PCT):
        return "WEAK", False
    return "NEUTRAL", False


def trade_levels(row):
    entry = float(row["Close"])
    atr = float(row["ATR"])
    stop = entry - STOP_ATR * atr
    return {
        "entry": entry,
        "stop": stop,
        "risk_pct": (entry - stop) / entry * 100,
        "review_sessions": REVIEW_SESSIONS,
    }


def reasons(row, mom_pct, bull, label):
    """Plain-English reasons, each tagged good (+) / bad (-) / info (i)."""
    out = []
    mp = mom_pct if mom_pct is not None and not np.isnan(mom_pct) else None
    mom = row["Mom12_1"]

    if mp is not None:
        tag = "+" if mp >= LEADER_PCT else "-" if mp < WEAK_PCT else "i"
        out.append((tag, f"Momentum: stronger than {mp:.0f}% of Nifty 500 stocks over the past year "
                         f"({mom * 100:+.0f}%, last month excluded)"))
    elif row["TradedValue"] < LIQUIDITY_MIN:
        out.append(("-", "Thinly traded (under ₹50 lakh a day) — left out of rankings"))

    if row["TT"]:
        out.append(("+", "Uptrend: price above its rising 50, 150 and 200-day averages"))
    elif row["Above200"]:
        out.append(("i", "Above its 200-day average, but the trend isn't fully lined up"))
    else:
        out.append(("-", "Downtrend: price below its 200-day average"))

    if label == "SETUP":
        out.append(("+", f"Buy-the-dip: fell {row['Ret5'] * 100:.1f}% this week but held its 20-day average"))
    elif mp is not None and mp >= LEADER_PCT and row["TT"]:
        if row["Ret5"] >= 0:
            out.append(("i", "Leader, but no dip this week — the tested entry waits for a down week"))
        elif row["Close"] <= row["SMA20"]:
            out.append(("i", "Dipped below its 20-day average — wait for it to recover before buying"))

    out.append(("+" if bull else "-",
                "Market: Nifty above its 200-day average" if bull
                else "Market: Nifty below its 200-day average — new buy setups are paused"))

    if not np.isnan(row["Hi52"]):
        off = (row["Close"] / row["Hi52"] - 1) * 100
        out.append(("i", f"{abs(off):.0f}% below its 52-week high" if off < -0.5 else "At its 52-week high"))
    return out


# ---------------------------------------------------------------------
# Multibagger Watch
# ---------------------------------------------------------------------
def fundamentals_metrics(fund, price):
    """Turn raw annual statements into ratios using today's price."""
    if not fund:
        return None

    def latest(k, i=0):
        vals = fund.get(k) or []
        return vals[i] if i < len(vals) else None

    shares = latest("shares")
    mcap = shares * price if shares and price else fund.get("mcap")
    if not mcap or mcap <= 0:
        return None
    ni, eq, debt, fcf = latest("net_income"), latest("equity"), latest("debt"), latest("fcf")
    ebit, assets, cl, ocf = latest("op_income"), latest("assets"), latest("cur_liab"), latest("ocf")
    cap_emp = (assets - cl) if assets and cl else (eq + (debt or 0)) if eq and eq > 0 else None
    rev, rev_prev, ebitda = latest("revenue"), latest("revenue", 1), latest("ebitda")
    years = fund.get("years") or [None]
    return {
        "fy": years[0],
        "mcap": mcap,
        "pe": mcap / ni if ni and ni > 0 else None,
        "pb": mcap / eq if eq and eq > 0 else None,
        "earn_yield": ni / mcap if ni is not None else None,
        "book_to_mkt": eq / mcap if eq is not None else None,
        "fcf_yield": fcf / mcap if fcf is not None else None,
        "roe": ni / eq if ni is not None and eq and eq > 0 else None,
        "de": debt / eq if debt is not None and eq and eq > 0 else None,
        "rev_growth": rev / rev_prev - 1 if rev and rev_prev and rev_prev > 0 else None,
        "ebitda_margin": ebitda / rev if ebitda and rev else None,
        "net_income": ni,
        "fcf": fcf,
        "roce": ebit / cap_emp if ebit is not None and cap_emp and cap_emp > 0 else None,
        "ocf": ocf,
        "ocf_ni": ocf / ni if ocf is not None and ni and ni > 0 else None,
    }


def multibagger_scores(items):
    """
    items: {symbol: {"m": metrics or None, "mom": 12-1m return, "fin": bool, "liquid": bool}}
    Returns {symbol: {"score": 0-100, "eligible": bool, "fails": [...]}}.

    Score = average percentile of: small size, earnings yield, book/price,
    12-1m momentum, FCF yield (banks/NBFCs get a neutral FCF value).
    Eligible only if profitable, FCF positive (non-financials), debt/equity
    under 1.5 (non-financials) and liquid.
    """
    rows = {}
    for s, it in items.items():
        m = it.get("m")
        if not m:
            continue
        rows[s] = {
            "size": -np.log(m["mcap"]),
            "ey": m["earn_yield"],
            "bm": m["book_to_mkt"],
            "mom": it.get("mom"),
            "fcf": None if it.get("fin") else m["fcf_yield"],
        }
    if not rows:
        return {}
    df = pd.DataFrame(rows).T.astype(float)
    df["fcf"] = df["fcf"].fillna(df["fcf"].median())
    df["mom"] = df["mom"].fillna(df["mom"].median())
    pct = df.rank(pct=True)
    score = pct.mean(axis=1, skipna=True) * 100

    out = {}
    for s in df.index:
        it, m = items[s], items[s]["m"]
        fails = []
        if not (m["net_income"] and m["net_income"] > 0):
            fails.append("not profitable")
        if not it.get("fin"):
            if not (m["fcf"] and m["fcf"] > 0):
                fails.append("negative free cash flow")
            if m["de"] is not None and m["de"] > 1.5:
                fails.append("high debt")
        if it.get("q_loss"):
            fails.append("loss in the latest quarter")
        if not it.get("liquid"):
            fails.append("thinly traded")
        out[s] = {"score": float(round(score[s], 1)), "eligible": not fails, "fails": fails}
    return out


# ---------------------------------------------------------------------
# Warning flags (shown as badges; they don't change the label)
# ---------------------------------------------------------------------
WILD_RANGE_3M = 1.0        # 3-month high/low range above 100%
WILD_VOL_3M = 0.8          # or 3-month annualised volatility above 80%
WILD_BIG_DAYS = 3          # or 3+ days with a 10% move in the last 20 sessions
RESULTS_SOON_DAYS = 10
PROMOTER_DROP_PTS = 2.0    # promoter holding down 2+ percentage points
PROFIT_DROP = 0.15         # quarterly profit down 15%+ vs the same quarter last year


def price_flags(df):
    """Surveillance-style 'wild swings' check on the last bar."""
    c, h, l = df["Close"], df["High"], df["Low"]
    r = c.pct_change(fill_method=None)
    rng = h.tail(63).max() / l.tail(63).min() - 1 if len(df) >= 63 else 0
    vol = r.tail(63).std() * np.sqrt(252) if len(df) >= 63 else 0
    big = int((r.tail(20).abs() >= 0.10).sum())
    wild = bool(rng > WILD_RANGE_3M or vol > WILD_VOL_3M or big >= WILD_BIG_DAYS)
    return {"wild": wild, "range3m": float(rng), "vol3m": float(vol), "big_days": big}


def quarterly_trend(fund):
    """Latest quarterly profit vs the same quarter a year earlier."""
    if not fund or not fund.get("q_dates"):
        return None
    dates = [pd.Timestamp(d) for d in fund["q_dates"]]
    ni = fund.get("q_ni") or []
    by_date = {d: v for d, v in zip(dates, ni)}

    def yoy(d):
        prev = [p for p in by_date if abs((d - p).days - 365) <= 20]
        if not prev or by_date.get(d) is None or by_date.get(prev[0]) is None:
            return None
        a, b = by_date[d], by_date[prev[0]]
        return (a - b) / b if b and b > 0 else None      # % change from a loss isn't meaningful

    latest = dates[0]
    out = {
        "latest_q": latest.strftime("%b %Y"),
        "latest_ni": by_date.get(latest),
        "loss_latest": by_date.get(latest) is not None and by_date[latest] < 0,
        "yoy": [yoy(d) for d in dates[:2]],
    }
    y = out["yoy"]
    # Yahoo usually has only ~5 quarters, so use the newest quarter that has a year-ago match
    pick = next(((i, v) for i, v in enumerate(y) if v is not None), None)
    out["yoy_best"] = pick[1] if pick else None
    out["yoy_quarter"] = dates[pick[0]].strftime("%b %Y") if pick else None
    out["falling"] = bool(pick and pick[1] < -PROFIT_DROP)
    out["history"] = [[d.strftime("%b %y"), v] for d, v in zip(dates[:6], ni[:6])]
    return out


def warning_flags(df, fund, as_of):
    """List of (code, text) warnings for a stock."""
    flags = []
    pf = price_flags(df)
    if pf["wild"]:
        flags.append(("wild", f"Wild price swings (3-month range {pf['range3m'] * 100:.0f}%, "
                              f"{pf['big_days']} days of 10%+ moves lately) — the kind of action NSE puts under surveillance"))
    if fund:
        rd = fund.get("results_date")
        if rd:
            days = (pd.Timestamp(rd) - pd.Timestamp(as_of)).days
            if 0 <= days <= RESULTS_SOON_DAYS:
                flags.append(("results", f"Results expected around {pd.Timestamp(rd):%d %b} — prices can jump either way"))
        qt = quarterly_trend(fund)
        if qt:
            if qt["loss_latest"]:
                flags.append(("loss", f"Made a loss in the latest quarter ({qt['latest_q']})"))
            elif qt["falling"]:
                flags.append(("falling", f"Profit down {abs(qt['yoy_best']) * 100:.0f}% vs a year earlier ({qt['yoy_quarter']} quarter)"))
        hist = fund.get("promoter_hist") or []
        if len(hist) >= 2 and hist[0][1] is not None and hist[-1][1] is not None:
            drop = (hist[0][1] - hist[-1][1]) * 100
            if drop >= PROMOTER_DROP_PTS:
                flags.append(("promoter", f"Promoter holding down {drop:.1f} points since {hist[0][0]}"))
    return flags


# ---------------------------------------------------------------------
# Live track record
# ---------------------------------------------------------------------
def simulate_setup(frame, entry_date, entry, stop, as_of_index=None):
    """
    Follow one logged setup with the tested rule: fixed stop, exit after
    REVIEW_SESSIONS sessions. Returns a status dict.
    """
    idx = frame.index
    pos = int(idx.searchsorted(pd.Timestamp(entry_date), side="right"))    # first bar after entry
    last_allowed = int(idx.searchsorted(pd.Timestamp(entry_date), side="left")) + REVIEW_SESSIONS
    end = len(idx) - 1 if as_of_index is None else as_of_index
    for k in range(pos, min(end, last_allowed) + 1):
        if frame["Low"].iloc[k] <= stop:
            px = float(min(stop, frame["Open"].iloc[k]))      # a gap down fills below the stop
            return {"status": "closed", "reason": "stop", "exit_date": idx[k].strftime("%Y-%m-%d"),
                    "exit_price": px, "ret": float((px / entry - 1) * 100), "days": int(k - pos + 1)}
    if last_allowed <= end:
        k = last_allowed
        px = float(frame["Close"].iloc[k])
        return {"status": "closed", "reason": "time", "exit_date": idx[k].strftime("%Y-%m-%d"),
                "exit_price": px, "ret": float((px / entry - 1) * 100), "days": int(k - pos + 1)}
    px = float(frame["Close"].iloc[end])
    return {"status": "open", "reason": None, "exit_date": None, "exit_price": None,
            "last_price": px, "ret": float((px / entry - 1) * 100), "days": int(max(0, end - pos + 1))}


def sector_strength(records):
    """Median 12-1m momentum per industry (liquid stocks, 3+ names)."""
    groups = {}
    for r in records:
        if r.get("liquid") and r.get("mom12") is not None and r.get("industry"):
            groups.setdefault(r["industry"], []).append(r)
    rows = []
    for ind, rs in groups.items():
        if len(rs) < 3:
            continue
        rows.append({
            "industry": ind, "count": len(rs),
            "median_mom": float(np.median([r["mom12"] for r in rs])),
            "above200": round(100 * sum(r["above200"] for r in rs) / len(rs)),
            "leaders": sum(1 for r in rs if r["label"] in ("LEADER", "SETUP")),
            "setups": sum(1 for r in rs if r["label"] == "SETUP"),
        })
    rows.sort(key=lambda x: -x["median_mom"])
    for i, row in enumerate(rows):
        row["rank"] = i + 1
    return rows


# ---------------------------------------------------------------------
# v5: growth facts and the five-part scorecard
# ---------------------------------------------------------------------
def growth_facts(fund):
    """3-year sales/profit growth, ROE by year and quarterly sales from raw statements."""
    if not fund:
        return None
    years = fund.get("years") or []
    rev, ni, eq = fund.get("revenue") or [], fund.get("net_income") or [], fund.get("equity") or []

    def cagr(vals):
        n = min(len(vals), len(years)) - 1
        n = min(n, 3)
        if n < 2:
            return None, None
        a, b = vals[0], vals[n]
        if a is None or b is None or a <= 0 or b <= 0:
            return None, n
        return (a / b) ** (1 / n) - 1, n

    sales_cagr, sn = cagr(rev)
    profit_cagr, pn = cagr(ni)
    roe_hist = []
    for i, y in enumerate(years[:4]):
        if i < len(ni) and i < len(eq) and ni[i] is not None and eq[i] and eq[i] > 0:
            roe_hist.append([y, ni[i] / eq[i]])
    q_rev = [[pd.Timestamp(d).strftime("%b %y"), v] for d, v in zip(fund.get("q_dates") or [], fund.get("q_rev") or [])][:6]
    ph = fund.get("promoter_hist") or []
    prom_change = None
    if len(ph) >= 2:
        first, last = ph[0], ph[-1]
        if (pd.Timestamp(last[0]) - pd.Timestamp(first[0])).days >= 60 and first[1] is not None and last[1] is not None:
            prom_change = [first[0], (last[1] - first[1]) * 100]
    def ups(vals):
        v = [x for x in vals[:4] if x is not None]
        return sum(1 for a, b in zip(v, v[1:]) if a > b), max(0, len(v) - 1)
    su, sn_ = ups(rev)
    pu, pn_ = ups(ni)
    return {"sales_up": su, "profit_up": pu, "up_of": min(sn_, pn_) if sn_ and pn_ else max(sn_, pn_),
            "sales_cagr": sales_cagr, "sales_years": sn, "profit_cagr": profit_cagr, "profit_years": pn,
            "profit_loss_years": bool(ni and any(v is not None and v < 0 for v in ni[:4])),
            "roe_hist": roe_hist, "q_rev": q_rev, "prom_change": prom_change}


def trend_points(f):
    """0-100 from five simple, checkable trend tests."""
    row = f.iloc[-1]
    c, s50, s200 = row["Close"], row["SMA50"], row["SMA200"]
    if pd.isna(s200):
        return None, []
    s200_prev = f["SMA200"].iloc[-21] if len(f) > 21 else np.nan
    tests = [
        (30, bool(c > s200), "above its 200-day average"),
        (20, bool(s50 > s200), "50-day average above the 200-day"),
        (20, bool(c > s50), "above its 50-day average"),
        (15, bool(not pd.isna(s200_prev) and s200 > s200_prev), "200-day average rising"),
        (15, bool(c >= row["Hi52"] * 0.85), "within 15% of its 52-week high"),
    ]
    return sum(p for p, ok, _ in tests if ok), [[ok, t] for _, ok, t in tests]


def score_components(items):
    """
    items: {sym: {"mom_pct", "trend", "roe", "sales_cagr", "profit_cagr", "de", "fin",
                  "ey", "bm", "fcf", "atr_pct", "tv", "flags"}}
    Returns {sym: {"momentum", "trend", "quality", "value", "safety"}} each 0-100 or None.
    Each part is a percentile within the Nifty 500 (trend uses fixed tests), kept separate on purpose.
    """
    df = pd.DataFrame(items).T
    for c in ("roe", "sales_cagr", "profit_cagr", "de", "ey", "bm", "fcf", "atr_pct", "tv"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    fin = df["fin"].astype(bool)
    pr = lambda s: s.rank(pct=True) * 100

    # Quality: ROE, 3-year sales growth, 3-year profit growth (a loss in any year counts as weakest), low debt
    profit = df["profit_cagr"].copy()
    profit[df["profit_loss"].astype(bool) & profit.isna()] = -1.0
    q_parts = pd.DataFrame({"roe": pr(df["roe"]), "sales": pr(df["sales_cagr"]), "profit": pr(profit),
                            "debt": pr(-df["de"].where(~fin))})
    quality = q_parts.mean(axis=1, skipna=True).where(q_parts.notna().sum(axis=1) >= 2)

    v_parts = pd.DataFrame({"ey": pr(df["ey"]), "bm": pr(df["bm"]), "fcf": pr(df["fcf"].where(~fin))})
    value = v_parts.mean(axis=1, skipna=True).where(v_parts.notna().sum(axis=1) >= 2)

    s_parts = pd.DataFrame({"calm": pr(-df["atr_pct"]), "liquid": pr(np.log(df["tv"].clip(lower=1))),
                            "debt": pr(-df["de"].where(~fin))})
    safety = s_parts.mean(axis=1, skipna=True) - 12 * df["flags"].astype(float)
    safety = safety.clip(lower=0)

    out = {}
    for s in df.index:
        def v(x):
            return None if pd.isna(x) else int(round(float(x)))
        out[s] = {"momentum": v(df.at[s, "mom_pct"]) if df.at[s, "mom_pct"] is not None else None,
                  "trend": v(df.at[s, "trend"]) if df.at[s, "trend"] is not None else None,
                  "quality": v(quality[s]), "value": v(value[s]), "safety": v(safety[s])}
    return out


# ---------------------------------------------------------------------
# v6: scanner measurements (each with a stated reference period)
# ---------------------------------------------------------------------
SCAN_RULES = {
    "relvol": "Today's volume ÷ the average daily volume of the previous 20 sessions.",
    "breakout": "Close above the highest high of the previous 20 sessions.",
    "breakdown": "Close below the lowest low of the previous 20 sessions.",
    "confirmed": "Confirmed = relative volume of at least 1.5× AND a close in the top 30% of the day's range (bottom 30% for a breakdown). Otherwise it's marked 'unconfirmed': these fail more often.",
    "gap": "Gap = today's open vs the previous close; listed when 2% or more.",
    "unusual_move": "Today's % change is at least 2.5× the stock's typical daily move (standard deviation of the previous 20 daily returns).",
    "near_high": "Within 3% of the 52-week high (highest high of the last 252 sessions).",
    "near_low": "Within 3% of the 52-week low.",
    "cross": "50-day average crossing the 200-day average in the last 5 sessions (golden cross up, death cross down).",
}


def scan_metrics(f):
    """Per-stock scanner numbers from the indicator frame (latest session vs earlier ones)."""
    if len(f) < 25:
        return None
    c, h, l, o, v = f["Close"], f["High"], f["Low"], f["Open"], f["Volume"]
    last_c, last_h, last_l = float(c.iloc[-1]), float(h.iloc[-1]), float(l.iloc[-1])
    prev_c = float(c.iloc[-2])
    avgv = float(v.iloc[-21:-1].mean())
    relvol = float(v.iloc[-1]) / avgv if avgv > 0 else None
    rets = c.pct_change()
    sd = float(rets.iloc[-21:-1].std())
    chg = last_c / prev_c - 1
    hi20, lo20 = float(h.iloc[-21:-1].max()), float(l.iloc[-21:-1].min())
    rng = last_h - last_l
    pos = (last_c - last_l) / rng if rng > 0 else 0.5
    hi52_prev = float(h.iloc[-253:-1].max()) if len(f) > 60 else None
    lo52_prev = float(l.iloc[-253:-1].min()) if len(f) > 60 else None
    hi52, lo52 = float(f["Hi52"].iloc[-1]) if not pd.isna(f["Hi52"].iloc[-1]) else None, float(f["Lo52"].iloc[-1]) if not pd.isna(f["Lo52"].iloc[-1]) else None
    brk = last_c > hi20
    bdn = last_c < lo20
    conf_up = bool(brk and relvol is not None and relvol >= 1.5 and pos >= 0.7)
    conf_dn = bool(bdn and relvol is not None and relvol >= 1.5 and pos <= 0.3)
    s50, s200 = f["SMA50"], f["SMA200"]
    cross = None
    if not pd.isna(s200.iloc[-1]) and len(f) > 210:
        d = (s50 - s200).iloc[-6:]
        if d.iloc[0] <= 0 < d.iloc[-1]:
            cross = "golden"
        elif d.iloc[0] >= 0 > d.iloc[-1]:
            cross = "death"
    return {
        "relvol": relvol, "avgvol20": avgv, "gap": float(o.iloc[-1]) / prev_c - 1 if prev_c else None,
        "move_z": chg / sd if sd > 0 else None, "sd20": sd,
        "breakout": "confirmed" if conf_up else "unconfirmed" if brk else None,
        "breakdown": "confirmed" if conf_dn else "unconfirmed" if bdn else None,
        "hi20": hi20, "lo20": lo20,
        "new_high52": bool(hi52_prev and last_h > hi52_prev), "new_low52": bool(lo52_prev and last_l < lo52_prev),
        "dist_hi52": last_c / hi52 - 1 if hi52 else None, "dist_lo52": last_c / lo52 - 1 if lo52 else None,
        "cross": cross, "close_pos": pos,
    }


def support_resistance(f, lookback=120, width=2):
    """Nearest swing-low support below and swing-high resistance above the last close (pivot highs/lows of the last ~6 months)."""
    t = f.tail(lookback)
    c = float(t["Close"].iloc[-1])
    hs, ls = t["High"].values, t["Low"].values
    highs, lows = [], []
    for i in range(width, len(t) - width):
        if hs[i] == max(hs[i - width:i + width + 1]):
            highs.append(float(hs[i]))
        if ls[i] == min(ls[i - width:i + width + 1]):
            lows.append(float(ls[i]))
    res = sorted(x for x in highs if x > c * 1.005)
    sup = sorted((x for x in lows if x < c * 0.995), reverse=True)
    return {"support": sup[:2], "resistance": res[:2]}
