"""End-to-end check of the logic layer against the real TMS sandbox, with a fake LLM.
Fake LLM = answers we'd expect from the real one, so this tests PLL + TMS, not the prompt.
Run: python test_pll.py"""
import tms
from agent import llm, pll, replies, slots

# BLOCK: fake LLM: message -> what a correct LLM would return
day_after = slots.allowed_dates()[2].isoformat() if len(slots.allowed_dates()) > 2 else None
FAKE = {
    "Main ghar pe nahi tha, parso subah theek hai": {"intent": "reattempt", "language": "hinglish", "date": day_after, "slot": "morning"},
    "Address galat hai. Flat [NUM1], Shanti Apartments, Sector 21, SBI ATM ke paas, pincode [PIN1]":
        {"intent": "address_update", "language": "hinglish", "line1": "Flat [NUM1], Shanti Apartments, Sector 21", "landmark": "SBI ATM", "pincode": "[PIN1]"},
    "Sorry, [PIN1] hai": {"intent": "address_update", "language": "hinglish", "pincode": "[PIN1]"},
    "Haan sahi hai": {"intent": "confirm_yes", "language": "hinglish"},
    "Discount do toh le lunga": {"intent": "discount_request", "language": "hinglish"},
}
seen_by_llm = []


def fake_classify(prompt, message):
    seen_by_llm.append(message)
    return FAKE[message]


llm.classify = fake_classify

# BLOCK: pick one shipment per failure reason from the sandbox
by_reason = {}
for n in tms.call("GET", "/v1/ndr", params={"status": "open", "page": 2, "per_page": 50})["data"]:
    by_reason.setdefault(n["reason_code"], n)


def chat(reason, *turns):
    convo = pll.start(by_reason[reason], tms.get_shipment(by_reason[reason]["awb"]))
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
assert not any("302" in m or "411021" in m for m in seen_by_llm)  # LLM never saw real numbers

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

print("all PLL checks passed")
