# Architecture

One Python app (FastAPI) on Render, one Postgres table on Neon. No queue, no second service.

**Main idea: the code decides, the LLM only reads.** The LLM turns a customer's message into an intent and a few fields (day, slot). Python code checks them, asks the customer to confirm, and only then writes to the TMS.

## Diagram

![Architecture diagram](docs/architecture.svg)

Top to bottom:
- **Blue:** who uses it
- **Purple:** where work starts, a web request or the poller's clock
- **Yellow:** the brain, all decisions
- **Green:** one file per outside service
- **Red:** outside services

Arrows show who calls whom. `main.py` and `poller.py` share one line because both use `pll.py`, `tms.py` and `db.py`.

| File | Job |
|---|---|
| `main.py` | Web routes: customer chat, desk console, eval endpoints |
| `poller.py` | Background clock: finds new NDRs, sends the one reminder |
| `agent/pll.py` | All decisions: what to ask, check, confirm, write |
| `agent/llm.py` | The only file that talks to the LLM |
| `agent/privacy.py` | Masks phone numbers and other long numbers, parses addresses without the LLM |
| `agent/slots.py` | Which dates and slots can still be booked |
| `agent/replies.py` | Fixed replies in English, Hinglish, Hindi, Tamil |
| `tms.py` | The only file that talks to the TMS |
| `db.py` | The only file that talks to the database |

## What happens to one failed delivery

1. The poller reads the open NDRs from the TMS and finds one that failed in the last 24 hours and has no chat yet.
2. It fetches the shipment. If the customer has opted out, no message is sent.
3. `pll.start()` picks the first question from the failure reason, in the customer's language.
4. The customer replies. Buttons and addresses are handled by code. Other text is masked and sent to the LLM.
5. Code checks the answer: date allowed, slot still open, pincode served.
6. The bot repeats the fix back. **Nothing is written until the customer confirms.**
7. `tms.py` writes it to the TMS. If that fails after 5 tries, the chat goes to the desk.
8. No reply for 60 minutes: one reminder. Still no reply: the chat goes to the desk.

## Data model

One table, `conversations`, one row per chat.

| Column | Type | Meaning |
|---|---|---|
| `awb` | text, primary key | Shipment number (`eval-<id>` for test bot chats) |
| `status` | text | See below |
| `outcome` | text | `reattempt`, `address`, `payment-mode`, `rto`, or `other` (desk only) |
| `convo` | jsonb | The whole chat: NDR copy, messages, language, what we are waiting for, LLM tokens used |
| `started_at` | timestamp | Chat created |
| `last_msg_at` | timestamp | Last save, used to find silent chats |
| `resolved_at` | timestamp | When the chat ended |

The chat is always loaded and saved whole, so it is one JSON value. The other columns are copies used for filters and metrics.

| Status | Meaning | Ended? |
|---|---|---|
| `open` | Bot is handling it | no |
| `needs_human` | Waiting for the desk | no |
| `human` | Desk took over, bot is quiet | no |
| `done` | Fix written, or the desk resolved it | yes |
| `closed` | Bot ended it politely (abuse) | yes |
| `opted_out` | Customer said STOP | yes |

The TMS stays the source of truth for the shipment. The console reads the shipment's timeline from the TMS when the desk asks for it.

## Handling a flaky TMS

- **30 requests a minute:** `tms.py` spaces calls 2 seconds apart, per key.
- **429, 500s, dropped connections:** up to 5 tries, waiting longer each time.
- **No double booking:** each write sends an `Idempotency-Key` built from shipment + action + details. A retry sends the same key, so the TMS ignores the repeat, even if the first response was lost.

## Trade-offs

| Chose | Instead of | Why | Cost |
|---|---|---|---|
| Polling every 15 min | Webhook | Dellivery's engineer said the webhook drops events | Contact can be up to about 17 min after the TMS shows the NDR |
| Reading every page each run | Remembering the last page | Closed NDRs shift the pages, so new ones could be missed | About 80 seconds of calls per run |
| Fixed reply templates | LLM-written replies | The bot can't promise a refund or discount | Replies sound less natural |
| Confirm before every fix is written | Booking straight away | A misread date never reaches the courier unseen | One extra tap |
| Own web chat | WhatsApp or Telegram | WhatsApp needs business approval; a Telegram bot can't message a customer first | Customer has to open a link |
| One JSON column | Separate messages table | One load, one save, simple code | Harder to search inside messages |
| Poller inside the web app | Separate worker | One free service to run | Only one copy of the app can run at a time |

## Known limits

- **Chats lock when they end.** A customer who notices a wrong day after confirming gets no reply there. The desk has to fix it in the TMS.
- **"Rescued" means the fix was booked**, not that the parcel was delivered.
- **Chat links are not sent out.** A real rollout would send them by SMS or WhatsApp.
- **The chat link has no login.** Anyone who has the shipment number can open the chat.
- **An address typed without a pincode can reach the LLM.** Address messages are spotted by their numbers: a 6-digit pincode, or any 3 to 6 digit number when we asked for an address. Without one, only the long numbers are masked.
- **Render's free plan sleeps**, so an outside cron job pings `/health` every 10 minutes.
