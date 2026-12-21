"""Python logic layer (PLL). Sits between customer, LLM and TMS. Makes every decision.
Flow: STOP check -> mask -> LLM -> unmask -> check -> confirm with customer -> TMS write."""
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import llm
import tms
from replies import REPLIES, SLOTS

PROMPT = Path("system_prompt.txt").read_text(encoding="utf-8")
IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("uvicorn.error")   # prints in the uvicorn terminal next to its INFO lines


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


# BLOCK: mask: hide phone numbers, pincodes, house numbers before the LLM sees the text (legal)
def mask(text):
    secrets = {}
    patterns = [
        ("PHONE", r"(?:\+91[\s-]?)?\b[6-9]\d{9}\b"),
        ("PIN", r"\b\d{5,6}\b"),             # 5-digit kept as PIN so we can reject it later
        ("NUM", r"\b\d{3,4}\b"),             # house/flat numbers; 1-2 digits kept so "25 tarikh" works
    ]
    for label, pattern in patterns:
        for i, value in enumerate(dict.fromkeys(re.findall(pattern, text)), 1):
            token = f"[{label}{i}]"
            secrets[token] = value
            text = re.sub(rf"(?<!\d){re.escape(value)}(?!\d)", token, text)
    return text, secrets


def unmask(value, secrets):
    if not value:
        return value
    for token, real in secrets.items():
        value = value.replace(token, real)
    return value


# BLOCK: pick reply text in the customer's language and fill the gaps
def say(convo, key, **fill):
    lang = convo["lang"] if convo["lang"] in REPLIES else "en"
    fill.setdefault("brand", convo["ndr"]["brand"])
    fill.setdefault("dates", ", ".join(nice(d) for d in allowed_dates()))
    if "slot" in fill:
        fill["slot"] = SLOTS[lang][fill["slot"]]
    return REPLIES[lang][key].format(**fill)


# BLOCK: first message: which question to ask depends on why delivery failed
FIRST_QUESTION = {
    "CUSTOMER_NOT_REACHABLE": "ask_reattempt",
    "FUTURE_DELIVERY_REQUESTED": "ask_reattempt",
    "ADDRESS_ISSUE": "ask_address",
    "COD_NOT_READY": "ask_cod",
    "CUSTOMER_REFUSED": "ask_refused",
}


def start(ndr, shipment):
    lang = ndr["customer"]["preferred_language"] or "en"   # ponytail: no language given -> English; could guess from city
    convo = {"ndr": ndr, "lang": lang, "status": "open", "pending": None, "messages": []}
    # BLOCK: said STOP before (TMS remembers even if we restarted) -> never message them again
    if shipment["opted_out"]:
        convo["status"] = "opted_out"
        return convo
    convo["messages"].append({"from": "agent", "text": say(convo, FIRST_QUESTION[ndr["reason_code"]]), "at": now()})
    return convo


# BLOCK: main entry: customer message in -> bot reply out (None = send nothing)
def handle(convo, text, pick=None):
    convo["messages"].append({"from": "customer", "text": text, "at": now()})
    reply = decide(convo, text, pick)
    if reply:
        convo["messages"].append({"from": "agent", "text": reply, "at": now()})
    return reply


# BLOCK: tap buttons on the confirm card: exact text, no LLM needed
BUTTONS = {"Confirm": {"intent": "confirm_yes"}, "Change": {"intent": "confirm_no"}}   # Change -> picker shows again


def decide(convo, text, pick=None):
    # BLOCK: finished or opted out -> say nothing ever again
    if convo["status"] != "open":
        return None

    # BLOCK: STOP (typed or button) -> opt out without asking the LLM
    if text.strip().upper() == "STOP":
        return opt_out(convo)

    # BLOCK: day + time picked from the picker -> same checks as typed answers (never trust the page either)
    if pick:
        convo["reattempt_draft"] = {"date": pick.get("date"), "slot": pick.get("slot")}
        return reattempt_step(convo)

    # BLOCK: Yes / No buttons skip the LLM; anything typed goes: mask -> LLM
    if text.strip() in BUTTONS:
        out, secrets = BUTTONS[text.strip()], {}
    else:
        out, secrets = ask_llm(convo, text)
    intent = out.get("intent", "unclear")
    if out.get("slot") == "next":       # "in an hour" is always a re-attempt, even if the LLM hedged
        intent = "reattempt"
    if out.get("language") in REPLIES:
        convo["lang"] = out["language"]
    return act(convo, intent, out, secrets)


def ask_llm(convo, text):
    masked, secrets = mask(text)
    prompt = (PROMPT
              .replace("{reason}", convo["ndr"]["reason_code"])
              .replace("{brand}", convo["ndr"]["brand"])
              .replace("{pending}", waiting_for(convo))
              .replace("{today}", datetime.now(IST).strftime("%Y-%m-%d (%A), %H:%M"))
              .replace("{allowed_dates}", "\n".join(f"  {d.isoformat()} ({d.strftime('%A')})" for d in allowed_dates())))
    out = llm.classify(prompt, masked)
    log.info("LLM saw: %s | returned: %s", masked, out)   # masked text only, safe to log
    return out, secrets


# BLOCK: act on what the customer wants
def act(convo, intent, out, secrets):
    awb = convo["ndr"]["awb"]

    # BLOCK: customer said yes -> NOW write to TMS (the only place writes happen)
    if intent == "confirm_yes" and convo["pending"]:
        p = convo["pending"]
        try:
            tms.write(awb, p["action"], p["body"])
        except Exception as e:                       # TMS refused or stayed down: hand to a person, don't crash
            log.warning("TMS write failed for %s %s: %s", awb, p["action"], e)
            convo["status"] = "needs_human"
            convo["pending"] = None
            return say(convo, "handoff")
        convo["status"] = "done"
        convo["pending"] = None
        return say(convo, p["done"], **p["fill"])

    if intent == "confirm_no":
        convo["pending"] = None
        convo.pop("reattempt_draft", None)
        return say(convo, FIRST_QUESTION[convo["ndr"]["reason_code"]])

    # BLOCK: re-attempt: check date and slot ourselves, never trust the LLM
    if intent == "reattempt":
        # keep what we already have: customer may give the day and the time in separate messages
        draft = convo.setdefault("reattempt_draft", {})
        if out.get("slot") == "next":                 # "in an hour" / "later today"
            today = datetime.now(IST).date()
            if open_slots(today):
                draft["date"], draft["slot"] = today.isoformat(), open_slots(today)[0]
            else:                                     # nothing left today: say so, offer first slot tomorrow
                draft["date"], draft["slot"] = tomorrow(), "morning"
                return reattempt_step(convo, confirm_key="none_today")
        else:
            for field in ("date", "slot"):
                if out.get(field):
                    draft[field] = out[field]
        return reattempt_step(convo)

    # BLOCK: address: put real numbers back, check pincode with the TMS
    if intent == "address_update":
        # keep earlier parts: customer often fixes just the pincode in the next message
        draft = convo.setdefault("address_draft", {})
        for field in ("line1", "landmark", "pincode"):
            if out.get(field):
                draft[field] = unmask(out[field], secrets)
        line1, landmark, pincode = draft.get("line1"), draft.get("landmark", ""), draft.get("pincode", "")
        if not line1:
            return say(convo, "ask_address")
        if not re.fullmatch(r"\d{6}", pincode) or not tms.pincode_ok(pincode):
            return say(convo, "bad_pincode", pincode=pincode or "-")
        city = convo["ndr"]["address"]["city"]
        body = {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode}
        # summary says only "new address": it goes into the next LLM prompt, so no real numbers in it
        return ask_confirm(convo, "address", body, "new address", "confirm_address", "done_address", body)

    if intent == "prepaid":
        return ask_confirm(convo, "payment-mode", {"mode": "prepaid"}, "switch to online payment",
                           "confirm_prepaid", "done_prepaid", {})

    if intent == "rto":
        return ask_confirm(convo, "rto", {"reason": out.get("reason") or "customer declined"},
                           "return the order", "confirm_rto", "done_rto", {})

    if intent == "opt_out":
        return opt_out(convo)

    # BLOCK: no TMS write for these, just the right fixed reply
    if intent == "discount_request":
        return say(convo, "no_promise")
    if intent == "abuse":
        convo["status"] = "closed"
        return say(convo, "closed")
    if intent == "off_topic":
        return say(convo, "off_topic")
    if out.get("missing"):
        return say(convo, "missing", missing=out["missing"])
    return say(convo, "unclear")


# BLOCK: re-attempt: check date and slot ourselves (never trust the LLM), ask for whatever is missing
def reattempt_step(convo, confirm_key="confirm_reattempt"):
    draft = convo["reattempt_draft"]
    if draft.get("date") and draft["date"] not in [d.isoformat() for d in allowed_dates()]:
        draft.pop("date")
        return say(convo, "bad_date")
    if not draft.get("date"):
        return say(convo, "ask_date")
    d = datetime.fromisoformat(draft["date"]).date()
    if draft.get("slot") not in SLOT_END:
        return say(convo, "ask_slot", date=nice(d))
    if draft["slot"] not in open_slots(d):            # e.g. "today morning" at 3 pm
        draft.pop("slot")
        return say(convo, "slot_gone")
    fill = {"date": nice(d), "slot": draft["slot"]}
    return ask_confirm(convo, "reattempt", {"date": draft["date"], "slot": draft["slot"], "note": "rescheduled via chat"},
                       f"re-attempt on {draft['date']}, {draft['slot']}", confirm_key, "done_reattempt", fill)


# BLOCK: what the page should show under the latest bot card: Yes/No buttons, or the day + time picker
def ui(convo):
    if convo["status"] != "open":
        return None
    if convo["pending"]:
        return {"mode": "confirm", "buttons": list(BUTTONS)}
    if convo["ndr"]["reason_code"] == "ADDRESS_ISSUE":
        return None                       # a new slot doesn't fix a wrong address
    today = datetime.now(IST).date()
    days = []
    for d in allowed_dates():
        label = "Today" if d == today else "Tomorrow" if d == today + timedelta(1) else nice(d)
        days.append({"value": d.isoformat(), "label": label, "slots": open_slots(d)})
    return {"mode": "pick", "days": days}


# BLOCK: tell the LLM what we're in the middle of, so short replies ("shaam", "haan") make sense
def waiting_for(convo):
    if convo["pending"]:
        return "confirmation of " + convo["pending"]["summary"]
    draft = convo.get("reattempt_draft")
    if draft:
        return f"rest of a re-attempt: date {draft.get('date', 'not given yet')}, time {draft.get('slot', 'not given yet')}"
    return "nothing"


# BLOCK: remember what we're waiting on, and ask the customer to confirm it
def ask_confirm(convo, action, body, summary, confirm_key, done_key, fill):
    convo["pending"] = {"action": action, "body": body, "summary": summary, "done": done_key, "fill": fill}
    return say(convo, confirm_key, **fill)


def opt_out(convo):
    convo["status"] = "opted_out"                    # stop messaging even if the TMS call below fails
    try:
        tms.write(convo["ndr"]["awb"], "opt-out", {})
    except Exception as e:
        log.warning("TMS opt-out failed for %s: %s", convo["ndr"]["awb"], e)   # ponytail: desk must retry by hand
    return say(convo, "opted_out")
