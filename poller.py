"""Background loop: finds new failed deliveries in the TMS and starts chats; nudges silent customers once."""
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import db
import tms
from agent import pll

log = logging.getLogger("uvicorn.error")
EVERY = int(os.environ.get("POLL_MINUTES", "15")) * 60                          # brief: first contact within 30 min
REMIND_AFTER = timedelta(minutes=int(os.environ.get("REMIND_AFTER_MINUTES", "60")))
FRESH = timedelta(hours=24)   # ponytail: older NDRs (the 2,000 seeded pilot ones) are skipped, not messaged days late
_page = 1                     # new NDRs land on the last page, so later runs start there


# BLOCK: page through open NDRs; start a chat for each fresh one we haven't seen (first message written, saved)
def find_new():
    global _page
    page = _page
    while page:
        r = tms.call("GET", "/v1/ndr", params={"status": "open", "page": page})
        for ndr in r["data"]:
            attempted = datetime.fromisoformat(ndr["attempted_at"].replace("Z", "+00:00"))
            if datetime.now(timezone.utc) - attempted < FRESH and not db.load(ndr["awb"]):
                db.save(pll.start(ndr, tms.get_shipment(ndr["awb"])))
                log.info("poller: started chat %s", ndr["awb"])   # ponytail: real life sends the /chat link by SMS here
        _page = page
        page = r["next_page"]


# BLOCK: silence never reaches PLL on its own (no message = no event), so the poller's clock finds quiet chats and PLL decides
def remind():
    for convo in db.silent_chats(REMIND_AFTER):
        pll.nudge(convo)
        db.save(convo)


# BLOCK: forever: find new, remind, sleep. One bad run (TMS down) is logged, the next run tries again
def loop():
    while True:
        try:
            find_new()
            remind()
        except Exception as e:
            log.warning("poller run failed: %s", e)
        time.sleep(EVERY)


def start():
    threading.Thread(target=loop, daemon=True).start()
