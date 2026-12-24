"""The only file that talks to Dellivery's TMS."""
import contextvars
import hashlib
import json
import os
import threading
import time

import httpx
from dotenv import load_dotenv

load_dotenv()
BASE = os.environ["TMS_BASE_URL"]
KEY = os.environ["TMS_API_KEY"]

# BLOCK: which TMS key this request uses. Default = ours; the eval test bot brings its own key per conversation
_key = contextvars.ContextVar("tms_key", default=KEY)   # per request: FastAPI runs each request in its own context copy


def use_key(key):
    _key.set(key)


# BLOCK: rate limit: at most one call every 2 seconds (= 30 a minute) PER KEY, since TMS limits each key separately
# ponytail: per-process lock; if we ever run 2+ processes on one key, move it to the database
_lock = threading.Lock()
_next_free = {}


def wait_turn(key):
    with _lock:
        now = time.monotonic()
        wait = _next_free.get(key, 0.0) - now
        _next_free[key] = max(now, _next_free.get(key, 0.0)) + 2
    if wait > 0:
        time.sleep(wait)


# BLOCK: every request goes through here: retries 429 / 500 / dropped connections, stops on our mistakes
def call(method, path, params=None, body=None, idem_key=None):
    key = _key.get()
    headers = {"Authorization": "Bearer " + key}
    if idem_key:
        headers["Idempotency-Key"] = idem_key
    for attempt in range(5):
        wait_turn(key)
        try:
            r = httpx.request(method, BASE + path, params=params, json=body, headers=headers, timeout=10)
        except httpx.TransportError:
            r = None                                   # response lost: the write may have gone through
        if r is not None and r.status_code == 429:
            time.sleep(float(r.headers.get("Retry-After", 2)))
            continue
        if r is None or r.status_code >= 500:
            time.sleep(2 ** attempt)                   # 1, 2, 4, 8, 16 seconds
            continue
        r.raise_for_status()                           # 4xx = our mistake: don't retry
        return r.json()
    raise Exception(f"{method} {path} still failing after 5 tries")


# BLOCK: writes: same shipment + same action + same details = same key on every retry, so no double booking
def write(awb, action, body):
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
    return call("POST", f"/v1/shipments/{awb}/{action}", body=body, idem_key=f"{awb}:{action}:{digest}")


# BLOCK: reads the rest of the app uses
def get_ndr(awb):
    found = call("GET", "/v1/ndr", params={"awb": awb})["data"]
    return found[0] if found else None


def get_shipment(awb):
    return call("GET", f"/v1/shipments/{awb}")


def pincode_ok(pincode):
    p = call("GET", f"/v1/pincodes/{pincode}")
    return p["valid"] and p["serviceable"]
