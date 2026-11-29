# Market Desk: what was tested and what we found

*Research run: 27 Nov 2026 · Data: Nifty 500 (501 stocks), daily prices Dec 2020 – Nov 2026 from Yahoo Finance, annual financials FY2023–FY2026.*

## Method
- **Signal test:** every week for 5 years, each liquid stock (traded value ≥ ₹50 lakh a day) was scored on each candidate signal. We then measured its return over the next 2 weeks, 1 month, 3 months and 6 months, relative to the average stock.
- **Trade test:** realistic entries and exits (ATR stop, target or time exit), one trade at a time per stock, **after ~0.4% round-trip costs** (STT, charges, slippage). Each rule was compared with **random stocks bought on the same days with the same exits**.
- **Portfolio test:** monthly rebalance, equal weight, costs on turnover.
- **Robustness:** every result was checked separately in the first and second halves of the period, and in rising versus falling markets (Nifty above or below its 200-day average).

## What predicted returns (best to worst)
| Signal | 1-month edge | 6-month edge | Holds in both halves? |
|---|---|---|---|
| **12-month momentum (skip last month)** | strongest (rank IC 0.04, t≈2.4) | +7.9% top-vs-bottom fifth | ✅ |
| NSE-style volatility-adjusted momentum | similar, slightly weaker | +7.1% | ✅ |
| Near 52-week high / trend template | modest | +1.7% to +2.7% | ✅ (weaker recently) |
| **Old indicator score (RSI/MACD/crossovers)** | weak | +3.5% | ⚠️ barely |
| RSI oversold / 1-month reversal | none in rising markets | negative | ❌ |
| Low volatility | negative in this period | negative | ❌ |

Momentum and trend signals worked far better when the Nifty was above its 200-day average.

## Trade rules (per trade, after costs)
| Rule | Exit | Trades | Win % | Avg per trade | Recent half |
|---|---|---|---|---|---|
| Random stocks (market rising) | 3×ATR stop, 40 days | 7,099 | 48% | +2.4% | −0.1% |
| Old engine signal | 3×ATR stop, 40 days | 8,156 | 46% | +2.2% | −0.4% |
| **Leader buy-the-dip** | 3×ATR stop, 40 days | 893 | 51% | **+5.3%** | **+1.0%** |
| Old engine signal | 1.5×ATR stop, 1.5R target, 10 days | 22,087 | 48% | +0.1% | −0.3% |

*Leader buy-the-dip = top 20% momentum, trend template, down week, still above the 20-day average, Nifty above its 200-day average.*

Short 2-week trades were barely better than random once costs were included. Wider stops and longer holds worked best.

## Portfolios (Dec 2021 – Nov 2026, monthly)
| Portfolio | CAGR | Worst fall |
|---|---|---|
| **Top 25 by 12-month momentum** | **38.5%** | −29.6% |
| Same, in cash when Nifty is below its 200-day average | 29.0% | **−16.7%** |
| Top 25 by old engine score | 17.5% | −20.4% |
| All Nifty 500 stocks, equal weight | 23.8% | −20.9% |
| Nifty 50 index | 8.3% | −14.8% |

## Multibaggers
Each company's FY results were taken as they would have been known, and we checked which stocks later multiplied.

| Group | Base rate | Top 10% by combined score |
|---|---|---|
| FY2023 results, bought Aug 2023, held 3.2 yrs, reached 2× | 33% | **63%** |
| FY2024 results, bought Aug 2024, held 2.2 yrs, reached 1.75× | 9% | **21%** |

- **Combined score** = small size + earnings yield + book/price + 12-month momentum + free-cash-flow yield, with safety checks: profitable, FCF positive (non-financials), debt/equity under 1.5, liquid.
- **Single traits:** small size was the strongest. Cheapness and momentum helped in one group but were mixed in the other. ROE, ROA and margins did *not* predict multibaggers.
- Even the top picks included stocks that fell 30–58%.

**Research consulted:**
- Yartseva (2025), *The Alchemy of Multibagger Stocks*: FCF yield, size, value and profitability matter; earnings growth not significant.
- Motilal Oswal Wealth Creation Studies (QGLP).
- George & Hwang (2004), on nearness to the 52-week high.
- NSE Nifty200 Momentum 30 / Quality 30 methodologies.
- Daniel & Moskowitz, on momentum crashes after market falls.
- Bessembinder, on how few stocks create most wealth.

## Added in version 3

**Fixed stop vs trailing stop** (buy-the-dip setups, after costs):

| Exit | Avg per trade | Worst 10% of trades | Recent half |
|---|---|---|---|
| Fixed 3×ATR stop, exit after 40 days (**default**) | **+5.3%** | −14.0% | +1.0% |
| Trailing 3×ATR stop, 40 days | +3.6% | **−10.6%** | +1.0% |
| Fixed stop, 120 days | +12.8% | −15.5% | +0.7% |

A trailing stop trims the worst losses but cuts the average, so the page uses the fixed stop and shows trailing as an optional safer level.

**Sector strength:**
- Setups in top-half sectors averaged +6.0%, against +2.6% in bottom-half sectors.
- In the recent half it reversed: +0.8% against +1.4%.
- Shown for context only; it doesn't filter anything.

**Day-by-day replay of the live robot, Jan–Nov 2026:**
- **Buy-the-dip setups:** 138 logged and 91 closed (56 at the stop, 35 at the 40-day exit). Only 29 won, and the average was **−3.0% per trade** after costs.
- **Momentum portfolio:** +30.4% over the same period.
- **Market trend:** the market flipped above and below its 200-day average 6 times in Jan–Feb, which is exactly the choppy kind of market where dip-buying fails.

**Takeaway:** the setup edge is weak or gone recently. Momentum remains the core, and the live track record will show whether setups recover.

**Warning flags:**
- *Wild swings* (3-month range above 100%, volatility above 80%, or 3+ days of 10% moves in 20 sessions) marks about 2% of stocks.
- In the test, flagged stocks didn't underperform on median, though survivorship bias hides the ones that crashed out. Treat it as a risk warning, not a return signal.
- Quarterly loss, falling profit, results-soon and promoter-selling flags come from Yahoo data.
- They weren't backtested, because Yahoo only has about 5 quarters of history.

**Not built:** promoter pledging, because there's no free automated source (NSE's feeds block robots).

## Caveats, honestly
1. **Survivorship bias:** we used today's Nifty 500 list, so stocks that collapsed and left the index are missing. This flatters all absolute numbers, especially small caps and multibaggers. Comparisons between rules are more reliable than the absolute returns.
2. **One market, five years:** the second half (2024–2026) was much weaker than the first. Edges shrink and can disappear.
3. **Free data:** Yahoo prices and financials can have gaps or errors. Financials are annual, not quarterly.
4. **Small samples** for the multibagger groups (about 430–450 stocks each, with 30–45 in each top 10%).
5. Nothing here knows about news, results dates, governance or frauds.


## v6 additions (November 2026)

Script: `research/v6_research.py` (same data and rules as above, ~0.4% costs per round trip, signals use only data available on each day).

**Buy-the-dip as a portfolio** (10% of capital per trade, at most 10 open, marked to market daily): 19.8% a year against 8.7% for the Nifty, with a maximum drawdown of −21.2% (Nifty −16.5%). Average win ÷ average loss = 2.0. By year: 2022 −2.4% per trade (36% won), 2023 +14.8% (72%), 2024 +3.8%, 2025 +1.3%, 2026 +1.5%. Most of the edge came from 2023.

**Exit / avoid list** (below the 200-day average and bottom 20% for momentum, liquid stocks, 56 monthly lists): the next month averaged +1.3% against +2.1% for all liquid stocks and +0.6% for the Nifty; over 3 months +4.8% against +6.8%. About half of AVOID stocks still rose. The list flags laggards; it doesn't predict falls.

**Momentum 25 by market trend:** in uptrend months it averaged +3.1% a month against +0.4% for the Nifty (beat it 64% of the time); in downtrend months +2.7% against +1.4% (56%). Worst month-end drawdown −32.9%.

**Known limits:** survivorship bias (today's index list), fundamentals that aren't point-in-time, Yahoo's corporate-action errors (now checked against NSE's official file going forward, but not in the 5-year history).
