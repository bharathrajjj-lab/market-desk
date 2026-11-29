"""
NSE trading calendar for the equity segment.

Source: NSE circular NSE/CMTR/71775 "Trading holidays for the calendar year 2026"
(December 2025), plus the extra holiday on 15 Jan 2026 (Maharashtra municipal elections).
NSE publishes next year's list each December: add it to HOLIDAYS below (one line per date).
If a year isn't listed yet, every weekday is treated as a trading day, and the robots
also notice a closed day from the data itself (no new prices).
"""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

HOLIDAYS = {
    "2026-01-15": "Municipal Corporation elections (Maharashtra)",
    "2026-01-26": "Republic Day",
    "2026-03-03": "Holi",
    "2026-03-26": "Shri Ram Navami",
    "2026-03-31": "Shri Mahavir Jayanti",
    "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2026-05-01": "Maharashtra Day",
    "2026-05-28": "Bakri Id",
    "2026-06-26": "Muharram",
    "2026-09-14": "Ganesh Chaturthi",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-10-20": "Dussehra",
    "2026-11-10": "Diwali-Balipratipada",
    "2026-11-24": "Prakash Gurpurb Sri Guru Nanak Dev",
    "2026-12-25": "Christmas",
}
# Special sessions on days that are otherwise closed (times in IST; update from NSE's circular)
SPECIAL = {
    "2026-11-08": {"name": "Muhurat trading (Diwali)", "start": "14:20", "end": "15:30"},   # NSE/CMTR/76941, 19 Oct 2026
}
KNOWN_YEARS = {2026}

SESSIONS = {"preopen": ("09:00", "09:08"), "normal": ("09:15", "15:30"), "closing": ("15:40", "16:00")}


def _t(s):
    h, m = s.split(":")
    return time(int(h), int(m))


def is_trading_day(d):
    k = d.isoformat()
    if k in SPECIAL:
        return True
    return d.weekday() < 5 and k not in HOLIDAYS


def session_window(d):
    """(start, end) of continuous trading on date d, or None if closed."""
    k = d.isoformat()
    if k in SPECIAL:
        return _t(SPECIAL[k]["start"]), _t(SPECIAL[k]["end"])
    if not is_trading_day(d):
        return None
    return _t(SESSIONS["normal"][0]), _t(SESSIONS["normal"][1])


def status(now=None):
    """Plain-language market status for the given IST time."""
    now = now or datetime.now(IST)
    d, t = now.date(), now.time()
    k = d.isoformat()
    if k in SPECIAL:
        s, e = session_window(d)
        return ("open" if s <= t <= e else "closed"), SPECIAL[k]["name"]
    if d.weekday() >= 5:
        return "closed", "Weekend"
    if k in HOLIDAYS:
        return "closed", f"Holiday: {HOLIDAYS[k]}"
    if _t("09:00") <= t < _t("09:08"):
        return "preopen", "Pre-open session (9:00-9:08)"
    if _t("09:08") <= t < _t("09:15"):
        return "preopen", "Pre-open order matching (opens 9:15)"
    if _t("09:15") <= t <= _t("15:30"):
        return "open", "Market open"
    if _t("15:40") <= t <= _t("16:00"):
        return "closing", "Closing session (trades at the closing price)"
    return "closed", "Before the open" if t < _t("09:00") else "After the close"


def next_trading_day(d):
    d = d + timedelta(days=1)
    while not is_trading_day(d) or d.isoformat() in SPECIAL:
        d += timedelta(days=1)
    return d


def first_trading_day_of_next_month(d):
    n = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    while not is_trading_day(n) or n.isoformat() in SPECIAL:
        n += timedelta(days=1)
    return n


def for_site():
    """What the web page needs."""
    return {"holidays": HOLIDAYS, "special": SPECIAL, "sessions": SESSIONS, "known_years": sorted(KNOWN_YEARS),
            "source": "NSE circular: trading holidays for the calendar year 2026"}
