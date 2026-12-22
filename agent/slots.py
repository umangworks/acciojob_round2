"""Clock: which delivery dates and time slots are still bookable (India time)."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


# BLOCK: slots end at 12:00, 16:00, 20:00. Today, a slot is only open if it ends more than an hour from now
SLOT_END = {"morning": 12, "afternoon": 16, "evening": 20}


def open_slots(day):
    soon = datetime.now(IST) + timedelta(hours=1)
    if day != soon.date() and day != datetime.now(IST).date():
        return list(SLOT_END)
    if soon.date() != datetime.now(IST).date():
        return []                          # an hour from now is already tomorrow
    return [slot for slot, end in SLOT_END.items() if soon.hour < end]


# BLOCK: allowed delivery dates: today (only if a slot is still open) to 3 days ahead (IST), no Sundays
def allowed_dates():
    today = datetime.now(IST).date()
    days = [today + timedelta(d) for d in range(4)]
    return [d for d in days if d.weekday() != 6 and open_slots(d)]


def tomorrow():
    today = datetime.now(IST).date()
    return next(d for d in allowed_dates() if d > today).isoformat()


def now():
    return datetime.now(IST).strftime("%H:%M")


def nice(d):
    return d.strftime("%a %d %b")           # e.g. "Wed 23 Dec"
