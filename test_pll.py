"""End-to-end check of the logic layer against the real TMS sandbox, with a fake LLM.
Fake LLM = answers we'd expect from the real one, so this tests PLL + TMS, not the prompt.
Run: python test_pll.py"""
import httpx

import tms
from agent import llm, pll, privacy, replies, slots

# BLOCK: fake LLM: message -> what a correct LLM would return
day_after = slots.allowed_dates()[-1].isoformat()   # latest allowed day: works at any hour, any weekday
FAKE = {
    "Main ghar pe nahi tha, parso subah theek hai": {"intent": "reattempt", "language": "hinglish", "date": day_after, "slot": "morning"},
    "Thanks": {"intent": "unclear", "language": "en"},
    "Haan sahi hai": {"intent": "confirm_yes", "language": "hinglish"},
    "Discount do toh le lunga": {"intent": "discount_request", "language": "hinglish"},
}
seen_by_llm = []


def fake_classify(prompt, message):
    seen_by_llm.append(message)
    return FAKE[message]


llm.classify = fake_classify

# BLOCK: every test gets a brand-new shipment from the sandbox, so runs never trip over each other's writes
def fresh_ndr(reason):
    return tms.call("POST", "/v1/sandbox/ndr", body={"reason_code": reason, "language": "hinglish", "customer_name": "Test"})


def chat(reason, *turns):
    ndr = fresh_ndr(reason)
    convo = pll.start(ndr, tms.get_shipment(ndr["awb"]))
    for t in turns:
        if isinstance(t, dict):                      # a picker tap
            pll.handle(convo, "picked", t)
        else:
            pll.handle(convo, t)
    for m in convo["messages"]:
        print(f"  {m['from']:>8}: {m['text']}")
    return convo


print("1. re-attempt")
c = chat("CUSTOMER_NOT_REACHABLE", "Main ghar pe nahi tha, parso subah theek hai", "Haan sahi hai")
assert c["status"] == "done"
assert tms.call("GET", f"/v1/shipments/{c['ndr']['awb']}")["next_attempt"] == {"date": day_after, "slot": "morning"}

print("2. address with wrong 5-digit pincode, then corrected")
c = chat("ADDRESS_ISSUE", "Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 41102",
         "Sorry, 411021 hai", "Haan sahi hai")
assert c["status"] == "done"
assert "41102" in c["messages"][2]["text"]                       # rejected the 5-digit one
assert tms.call("GET", f"/v1/shipments/{c['ndr']['awb']}")["address"]["pincode"] == "411021"
assert not any("Shanti" in m or "302" in m or "411021" in m for m in seen_by_llm)  # address never reached the LLM

print("3. discount -> no promise, no write")
c = chat("CUSTOMER_REFUSED", "Discount do toh le lunga")
assert c["status"] == "open"

print("4. STOP -> opt-out, then silence")
c = chat("COD_NOT_READY", "STOP", "hello?")
assert c["status"] == "opted_out" and c["messages"][-1]["from"] == "customer"
assert tms.call("GET", f"/v1/shipments/{c['ndr']['awb']}")["opted_out"] is True

print("5. picker: a faked date is refused, then tomorrow + evening, then the Yes button")
c = chat("FUTURE_DELIVERY_REQUESTED", {"date": "2030-01-01", "slot": "evening"},
         {"date": slots.tomorrow(), "slot": "evening"}, "Confirm")
assert c["messages"][2]["text"].startswith(replies.REPLIES[c["lang"]]["bad_date"].split("{")[0])  # refused
assert c["status"] == "done"
assert tms.call("GET", f"/v1/shipments/{c['ndr']['awb']}")["next_attempt"] == {"date": slots.tomorrow(), "slot": "evening"}

# ---------------- failure tests (M6) ----------------

print("6. address splitter: pincode, landmark, line1 (no LLM)")
a = privacy.parse_address("Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 41102")
assert a == {"line1": "Flat 302, Shanti Apartments, Sector 21", "landmark": "SBI ATM", "pincode": "41102"}, a
assert privacy.parse_address("Sorry, 411021 hai") == {"line1": None, "landmark": None, "pincode": "411021"}
assert privacy.parse_address("12 MG Road near Metro station 560001")["landmark"] == "Metro station"

print("6b. language: script wins, short replies don't flip it")
assert pll.pick_language("हाँ, सही है", "hinglish", "en") == "hi"
assert pll.pick_language("ஆம், சரி", "en", "hinglish") == "ta"
assert pll.pick_language("Haan sahi hai", "hi", "hinglish") == "hinglish"
assert pll.pick_language("Main ghar pe nahi tha, parso subah theek hai", "hi", "en") == "hinglish"
assert pll.pick_language("I was travelling, deliver day after tomorrow", "en", "hinglish") == "en"

print("7. TMS refuses the write -> handoff message, desk queue, no crash")
real_write = tms.write
tms.write = lambda *a: (_ for _ in ()).throw(Exception("TMS down"))
c = chat("CUSTOMER_NOT_REACHABLE", "Main ghar pe nahi tha, parso subah theek hai", "Confirm")
tms.write = real_write
assert c["status"] == "needs_human" and c["pending"] is None

print("8. LLM down -> 'unclear' reply, chat stays open")
llm.classify = lambda p, m: {"intent": "unclear"}             # what llm.py returns after 2 failed tries
c = chat("CUSTOMER_NOT_REACHABLE", "kuch bhi")
llm.classify = fake_classify
assert c["status"] == "open" and c["messages"][-1]["from"] == "agent"

print("9. STOP while the desk has the chat -> still opts out (legal)")
c = chat("CUSTOMER_REFUSED")
c["status"] = "human"
pll.handle(c, "stop")
assert c["status"] == "opted_out"
assert tms.get_shipment(c["ndr"]["awb"])["opted_out"] is True

print("10. Confirm tapped twice -> one write only")
c = chat("FUTURE_DELIVERY_REQUESTED", {"date": slots.tomorrow(), "slot": "morning"}, "Confirm", "Confirm")
events = [e for e in tms.get_shipment(c["ndr"]["awb"])["timeline"] if e["event"] == "REATTEMPT_SCHEDULED"]
assert len(events) == 1, events

print("11. TMS loses the response to a write that worked -> retry with same key -> still one booking")
real_request, lost = httpx.request, []
def lossy(method, url, **kw):
    r = real_request(method, url, **kw)
    if method == "POST" and not lost:
        lost.append(1)
        raise httpx.ReadTimeout("response lost")              # write landed, we never heard back
    return r
httpx.request = lossy
c = chat("CUSTOMER_NOT_REACHABLE", "Main ghar pe nahi tha, parso subah theek hai", "Confirm")
httpx.request = real_request
assert c["status"] == "done" and lost
events = [e for e in tms.get_shipment(c["ndr"]["awb"])["timeline"] if e["event"] == "REATTEMPT_SCHEDULED"]
assert len(events) == 1, events

print("12. wrong TMS key (eval bot's key is bad) -> error, not a silent success")
tms.use_key("tms_wrong")
try:
    tms.get_ndr(c["ndr"]["awb"])
    raise AssertionError("bad key accepted")
except httpx.HTTPStatusError as e:
    assert e.response.status_code == 401
tms.use_key(tms.KEY)

print("all PLL checks passed")
