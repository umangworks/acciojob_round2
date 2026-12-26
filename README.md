# NDR Rescue Agent (Dellivery)

When a cash-on-delivery parcel fails to deliver (an NDR), this agent chats with the customer in English, Hindi, Hinglish or Tamil, works out the fix, and writes it into Dellivery's TMS so the courier sees it on the next run. The NDR desk watches every chat in an ops console and can take over any of them.

**Live:** https://acciojob-round2-1.onrender.com
- Customer chat: `/chat/<AWB>`
- Ops console: `/admin/chats` (HTTP Basic)

How it is built and why: [ARCHITECTURE.md](ARCHITECTURE.md)

## Test logins
All customers here are made-up sandbox data.

**Ops console:** [https://acciojob-round2-1.onrender.com/admin/chats](https://acciojob-round2-1.onrender.com/admin/chats), username `ritu`, password `ndr-demo-2026`

**Customer chat:** no login, one link per shipment. One for each failure reason:

| Failure reason | Starts in | Link |
|---|---|---|
| Customer not reachable | Tamil | [DLV0C68100070](https://acciojob-round2-1.onrender.com/chat/DLV0C68100070) |
| Customer refused | Hindi | [DLV0C68100068](https://acciojob-round2-1.onrender.com/chat/DLV0C68100068) |
| Wrong address | Hindi | [DLV0C68100092](https://acciojob-round2-1.onrender.com/chat/DLV0C68100092) |
| Cash not ready | English | [DLV0C68100058](https://acciojob-round2-1.onrender.com/chat/DLV0C68100058) |
| Asked for a later delivery | English | [DLV0C68100101](https://acciojob-round2-1.onrender.com/chat/DLV0C68100101) |

A chat locks once it is finished. For a fresh one, change the last digits: any number from `DLV0C68100110` to `DLV0C68101999`.

## Feature status

| # | Feature | Status |
|---|---|---|
| M1 | Discovery note | In progress: [docs/discovery.md](docs/discovery.md) |
| M2 | TMS client: retries, backoff, rate limit, pages, no double booking | Done |
| M3 | Conversation agent: 5 failure reasons, 4 languages, confirms back, one reminder | Done |
| M4 | Write-back to the TMS, timeline per shipment | Done |
| M5 | Ops console: list, filters, takeover, metrics | Done |
| M6 | Safety: PII masked, no promises, STOP | Done, one gap: an address typed without a pincode can reach the LLM |
| G1 | Eval on the 300 samples, ₹ cost per rescue | Done |
| G2 | Config per brand | Not built, left out to finish the core flow |
| Bonus | Pincode check, replies in Hindi and Tamil script | Done |
| Bonus | Outbound voice call | Not built |

## What the agent can do
- **Re-attempt:** book a new day + slot (morning / afternoon / evening), up to 3 days ahead, no Sundays, never a slot that has already ended
- **Address fix:** take a corrected address, check the pincode with the TMS, confirm, write
- **Switch to prepaid:** move the order off cash on delivery
- **RTO:** send it back when the customer doesn't want it
- **STOP:** opt out at any point; the customer is never messaged again
- Hand off to the desk when it can't help, when a TMS write fails, or after a reminder goes unanswered

## How it works
```
customer ── chat.html ──> main.py ──> agent/pll.py ──> tms.py ──> TMS sandbox
                              │            │
desk ──── admin.html ─────────┤            └──> agent/llm.py (intent + fields only)
                              │
poller.py (every 15 min) ─────┴──> db.py ──> Neon Postgres
```
- **The code decides, the LLM only reads.** `agent/pll.py` is a state machine. The LLM (Cerebras `gpt-oss-120b`) only turns the customer's message into an intent and fields (date, slot, ...). Replies are fixed templates in 4 languages (`agent/replies.py`), so the bot can't promise refunds or discounts.
- **Buttons skip the LLM.** Day/slot picker and Yes/No are checked by code, which keeps cost near zero.
- **Addresses stay out of the LLM.** `agent/privacy.py` spots address messages and parses them locally; phone numbers are masked before any LLM call.
- **Flaky TMS handled in `tms.py`:** 30 req/min limit per key, retries on 429 / 5xx with backoff, and an `Idempotency-Key` on every write so a retry never double-books.
- **Poller (`poller.py`):** every 15 min reads open NDRs from page 1, starts a chat for any NDR attempted in the last 24h, sends one reminder after 60 min of silence, then hands to the desk.

## Ops console
Every chat with status (open / needs_human / human / done / closed / opted_out), filters by AWB / status / brand, full transcript, TMS timeline per shipment, and desk actions: take over, hand back, reply, mark resolved with an outcome. Ended chats (done / closed / opted_out) are locked.

Metrics: contacted, resolved, rescued %, RTO %, median time to resolve, AI spend, AI cost per rescue, cost per AI message.

## Results
`eval.py` replays the 300 sample conversations through the real logic and real LLM. TMS writes are recorded and compared with the expected answer, not sent: see [docs/eval_results.md](docs/eval_results.md).
- Outcome right: **300/300**
- Reply language matched: **300/300**
- LLM cost: **₹18.14** for 300 chats, **₹0.099 per rescued shipment** (target was under ₹10)

`test_pll.py` runs 12 checks against the real TMS sandbox with a fake LLM, including failures: TMS refuses a write, LLM down, STOP during desk takeover, double-tapped Confirm, lost write response, wrong TMS key.

## Eval endpoints
On when `EVAL_ENABLED=1`. Each conversation uses the TMS key the test bot sends.
- `POST /api/eval/conversations` `{"awb", "tms_api_key"}` → `{"conversation_id", "messages": [{"text"}]}`
- `POST /api/eval/conversations/{id}/messages` `{"text"}` → `{"messages": [{"text"}]}`

## Run locally
```
pip install -r requirements.txt
uvicorn main:app --reload
python test_pll.py      # sandbox checks
python eval.py          # 300-sample eval, writes docs/eval_results.md
```
Settings: copy [.env.example](.env.example) to `.env` and fill it in first.

## Stack
FastAPI + uvicorn on Render (free, Singapore), Neon Postgres (Singapore), plain HTML/JS, Cerebras `gpt-oss-120b`. One table: `conversations` (one row per chat, whole chat as JSON).

## Known gaps
- Tamil reply templates were AI-drafted and not checked by a native speaker (Hindi ones checked).
- Render free plan sleeps when idle; an outside cron pings `/health` every 10 min to keep the poller alive.

## AI usage log
I used Claude (Anthropic) through the whole build. I decided what to build and how it should behave, ran it, tested it and reviewed it. Claude wrote most of the code from my instructions.

| Day | What Claude did | What I did |
|---|---|---|
| 21 Dec | Wrote the first chat agent, TMS client and chat page | Wrote the discovery note. Chose my own web chat, a STOP button, and an LLM that only sorts messages into intents |
| 22 Dec | Added the database, split the agent into files | Set the folder structure and hosting |
| 23 Dec | Wrote the ops console, poller and reminder | Decided the desk rules: ended chats stay locked, resolving needs a real outcome. Tested the reminder live |
| 24 Dec | Wrote the eval endpoints, eval script and failure tests | Ran the 300-sample eval with the real LLM. Dropped per-brand config |
| 25 Dec | Cleaned up code, reused database connections | Went through the code line by line. Rewrote the poller loop to read every page each run |
| 26 Dec | Drafted this README and ARCHITECTURE.md | Checked the Hindi replies, reviewed the docs |

**Problems found in AI-written code, now fixed**
- The first eval run matched the customer's language in only 235 of 300 chats, because the LLM guessed it. Code now decides Hindi and Tamil from the script: 300 of 300.
- The poller remembered the last page it read. Closed NDRs shift the pages, so new ones could be missed.
- "Tomorrow" disappeared from the day picker after 11 PM.

**AI inside the product:** Cerebras `gpt-oss-120b` reads customer messages. It never writes a reply and never decides an action.
