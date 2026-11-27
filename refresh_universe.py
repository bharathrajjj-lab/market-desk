"""
Rebuilds stocks.csv from NSE's official index lists (niftyindices.com).

NSE reshuffles its indices twice a year (around March and September).
The weekly robot runs this; if NSE's site can't be reached, the existing
stocks.csv is kept unchanged.

Run it yourself with:   python refresh_universe.py
"""

import csv
import io
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BASE = "https://www.niftyindices.com/IndexConstituent/ind_{}list.csv"

MAIN = "nifty500"
# file name -> group label shown on the website
GROUPS = {
    "nifty50": "Nifty 50",
    "niftynext50": "Nifty Next 50",
    "niftymidcap150": "Midcap 150",
    "niftysmallcap250": "Smallcap 250",
    "niftybank": "Nifty Bank",
    "niftyit": "Nifty IT",
    "niftyauto": "Nifty Auto",
    "niftypharma": "Nifty Pharma",
    "niftyfmcg": "Nifty FMCG",
    "niftymetal": "Nifty Metal",
    "niftyrealty": "Nifty Realty",
    "niftyfinance": "Nifty Financial Services",
    "niftyenergy": "Nifty Energy",
    "niftyhealthcare": "Nifty Healthcare",
    "niftyconsumerdurables": "Nifty Consumer Durables",
    "niftyoilgas": "Nifty Oil & Gas",
    "niftymedia": "Nifty Media",
    "niftypsubank": "Nifty PSU Bank",
}


def fetch(name, local_dir=None):
    if local_dir:
        p = Path(local_dir) / f"{name}.csv"
        text = p.read_text(encoding="utf-8") if p.exists() else ""
    else:
        req = urllib.request.Request(BASE.format(name), headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            text = r.read().decode("utf-8", "replace")
    if not text.startswith("Company Name"):
        return None
    return list(csv.DictReader(io.StringIO(text)))


def clean_name(name):
    name = re.sub(r"\s+(Ltd\.?|Limited)$", "", name.strip(), flags=re.I)
    return name.replace(" Ltd.", "").strip()


def main(local_dir=None):
    try:
        base = fetch(MAIN, local_dir)
    except Exception as exc:
        print(f"Could not reach NSE ({exc}) — keeping existing stocks.csv")
        return
    if not base or len(base) < 400:
        print("NSE list looks wrong — keeping existing stocks.csv")
        return

    members = {}
    for fname, label in GROUPS.items():
        try:
            rows = fetch(fname, local_dir) or []
        except Exception:
            rows = []
        for r in rows:
            members.setdefault(r["Symbol"].strip(), []).append(label)

    out = ROOT / "stocks.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["symbol", "name", "industry", "groups"])
        for r in sorted(base, key=lambda r: r["Symbol"]):
            sym = r["Symbol"].strip()
            w.writerow([sym, clean_name(r["Company Name"]), r["Industry"].strip(), "; ".join(members.get(sym, []))])
    print(f"stocks.csv updated: {len(base)} stocks")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
