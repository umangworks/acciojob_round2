# NDR Rescue Agent (Dellivery)

When a cash-on-delivery parcel fails to deliver (an NDR), this agent chats with the customer in English, Hindi, Hinglish or Tamil, works out the fix, and writes it into Dellivery's TMS so the courier sees it on the next run. The NDR desk watches every chat in an ops console and can take over any of them.

**Live:** https://acciojob-round2-1.onrender.com
- Customer chat: `/chat/<AWB>`
- Ops console: `/admin/chats` (HTTP Basic, password = `ADMIN_PASSWORD`)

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
`eval.py` replays the 300 sample conversations through the real logic and real LLM (TMS faked): see [docs/eval_results.md](docs/eval_results.md).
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
`.env` (not committed):
```
TMS_BASE_URL=   TMS_API_KEY=
LLM_BASE_URL=   LLM_API_KEY=   LLM_MODEL=
DATABASE_URL=   ADMIN_PASSWORD=
EVAL_ENABLED=1  # only where the test bot should reach
```
Optional: `POLL_MINUTES` (15), `REMIND_AFTER_MINUTES` (60), `LLM_REASONING_EFFORT` (low), `LLM_USD_PER_M_IN` / `_OUT`, `USD_INR`.

## Stack
FastAPI + uvicorn on Render (free, Singapore), Neon Postgres (Singapore), plain HTML/JS, Cerebras `gpt-oss-120b`. One table: `conversations` (one row per chat, whole chat as JSON).

## Known gaps
- Helpline number in replies (1800-000-000) is a placeholder.
- Tamil reply templates were AI-drafted and not checked by a native speaker (Hindi ones checked).
- Render free plan sleeps when idle; an outside cron pings `/health` every 10 min to keep the poller alive.
