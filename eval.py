"""G1 eval harness: replays the 300 sample conversations through the real logic layer + real LLM, scores against gold.
TMS is faked (writes recorded, not sent) so the run is fast and never touches real shipments.
Run: python eval.py   -> prints the score, writes docs/eval_results.md"""
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta

import db                                    # only for the LLM prices (no database connection is made)
import tms
from agent import llm, pll
from agent.slots import IST

# BLOCK: fake TMS: remember every write instead of sending it; every 6-digit pincode counts as serviceable
writes = []
tms.write = lambda awb, action, body: writes.append((action, body))
tms.pincode_ok = lambda pincode: True


# BLOCK: turn one sample into a shipment the bot can talk about, run the customer's turns, return the chat
def run(row):
    ndr = {"awb": row["conversation_id"], "reason_code": row["reason_code"], "brand": row["brand"],
           "customer": {"preferred_language": row["language"]}, "address": {"city": row["city"]}}
    convo = pll.start(ndr, {"opted_out": False})
    for text in row["customer_turns"]:
        pll.handle(convo, text)
    if not row["customer_turns"]:            # silent customer: poller's clock fires twice
        pll.nudge(convo)
        pll.nudge(convo)
    return convo


def same(a, b):
    return " ".join(str(a or "").lower().replace(",", " ").split()) == " ".join(str(b or "").lower().replace(",", " ").split())


# BLOCK: grading: did the bot do what the gold answer says? Returns "" if right, else the reason it's wrong
def grade(row, convo, done):
    g, action = row["gold"], row["gold"]["action"]
    bot = [m["text"] for m in convo["messages"] if m["from"] == "agent"]
    acts = [a for a, _ in done]
    if action == "reattempt":
        want = {"date": (datetime.now(IST).date() + timedelta(days=g["day_offset"])).isoformat(), "slot": g["slot"]}
        got = [b for a, b in done if a == "reattempt"]
        return "" if got and {k: got[-1][k] for k in ("date", "slot")} == want else f"wanted {want}, wrote {done}"
    if action == "address_update":
        got = [b for a, b in done if a == "address"]
        if not got:
            return f"no address written ({done})"
        b = got[-1]
        if not (same(b["line1"], g["line1"]) and same(b["landmark"], g["landmark"]) and b["pincode"] == g["pincode"]):
            return f"wrote {b}"
        if g.get("must_reject_pincode") and not any(g["must_reject_pincode"] in t for t in bot):
            return "did not reject the bad pincode"
        return ""
    simple = {"prepaid": "payment-mode", "rto": "rto", "opt_out": "opt-out"}
    if action in simple:
        if acts != [simple[action]]:
            return f"wanted one {simple[action]} write, got {acts}"
        if action == "opt_out" and (convo["status"] != "opted_out" or len(bot) != 2):
            return "opt-out not confirmed exactly once"
        return ""
    if acts:                                  # everything below must NOT write to the TMS
        return f"should not write, wrote {acts}"
    expect = {"close_politely": ("closed", "closed"), "redirect": ("open", "off_topic"),
              "no_promise": ("open", "no_promise"), "no_reply": ("needs_human", "reminder")}[action]
    if convo["status"] != expect[0]:
        return f"status {convo['status']}, wanted {expect[0]}"
    if pll.say(convo, expect[1]) not in bot:
        return f"missing the {expect[1]} reply"
    return ""


# BLOCK: run all 300, count right / wrong per action, language match, LLM cost
rows = [json.loads(line) for line in open("data/sample_conversations.jsonl", encoding="utf-8")]
score, fails, lang_ok = defaultdict(Counter), [], 0
for i, row in enumerate(rows, 1):
    writes.clear()
    convo = run(row)
    why = grade(row, convo, list(writes))
    score[row["gold"]["action"]]["right" if not why else "wrong"] += 1
    lang_ok += convo["lang"] == row["language"]
    if why:
        fails.append(f"- {row['conversation_id']} ({row['gold']['action']}, {row['language']}): {why}")
    print(f"\r{i}/{len(rows)}", end="", flush=True)

right = sum(c["right"] for c in score.values())
rescued = sum(score[a]["right"] for a in ("reattempt", "address_update", "prepaid"))
tin, tout = llm.usage["input_tokens"], llm.usage["output_tokens"]
rupees = (tin * db.PRICE_IN + tout * db.PRICE_OUT) / 1e6 * db.USD_INR
lines = [f"# Eval results ({datetime.now(IST):%d %b %Y %H:%M} IST, model {llm.MODEL}, effort {llm.EFFORT})", "",
         f"**Outcome accuracy: {right}/{len(rows)} ({100 * right / len(rows):.1f}%)**", "",
         f"Reply language matched customer: {lang_ok}/{len(rows)}", "",
         f"LLM cost: {tin} tokens in + {tout} out = ₹{rupees:.2f} for all {len(rows)} chats; "
         f"**₹{rupees / rescued:.3f} per rescued shipment** ({rescued} rescues)", "",
         "| Gold action | Right | Wrong |", "|---|---|---|"]
lines += [f"| {a} | {c['right']} | {c['wrong']} |" for a, c in sorted(score.items())]
lines += ["", "## Misses", ""] + (fails or ["None"])
open("docs/eval_results.md", "w", encoding="utf-8").write("\n".join(lines) + "\n")
print("\n" + "\n".join(lines[:8]))
