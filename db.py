import os

from dotenv import load_dotenv
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

load_dotenv()
URL = os.environ["DATABASE_URL"]   # Neon Postgres, from .env / Render env vars
# BLOCK: keep a few DB connections open and reuse them. Opening a fresh one (TLS + login) costs ~1s per query
pool = ConnectionPool(URL, min_size=1, max_size=4, check=ConnectionPool.check_connection)


# BLOCK: one table, one row per chat. Whole convo dict kept as JSON, plus columns the ops console will filter on
def setup():
    with pool.connection() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS conversations (
            awb text PRIMARY KEY, status text NOT NULL, outcome text, convo jsonb NOT NULL,
            started_at timestamptz NOT NULL DEFAULT now(), last_msg_at timestamptz, resolved_at timestamptz)""")


# BLOCK: load a chat by shipment number (None = never started)
def load(awb):
    with pool.connection() as conn:
        row = conn.execute("SELECT convo FROM conversations WHERE awb = %s", (awb,)).fetchone()
    return row[0] if row else None


# BLOCK: save after every change. Key = shipment number, or "eval-..." for test-bot chats (one shipment can be tested many times). First save = insert, later saves = update. resolved_at set once, when the chat really ends (done / closed / opted out)
def save(convo):
    with pool.connection() as conn:
        conn.execute("""INSERT INTO conversations (awb, status, outcome, convo, last_msg_at, resolved_at)
            VALUES (%(awb)s, %(status)s, %(outcome)s, %(convo)s, now(), CASE WHEN %(status)s IN ('done', 'closed', 'opted_out') THEN now() END)
            ON CONFLICT (awb) DO UPDATE SET status = EXCLUDED.status, outcome = EXCLUDED.outcome,
                convo = EXCLUDED.convo, last_msg_at = now(),
                resolved_at = COALESCE(conversations.resolved_at, CASE WHEN EXCLUDED.status IN ('done', 'closed', 'opted_out') THEN now() END)""",
            {"awb": convo.get("id") or convo["ndr"]["awb"], "status": convo["status"], "outcome": convo.get("outcome"), "convo": Jsonb(convo)})


# BLOCK: ops console list: one line per chat, waiting-for-desk chats first, then newest activity
def list_chats():
    with pool.connection() as conn:
        rows = conn.execute("""SELECT awb, status, outcome, convo->'ndr'->>'brand', convo->'ndr'->>'reason_code',
                convo->>'lang', started_at, last_msg_at, jsonb_array_length(convo->'messages'), resolved_at
            FROM conversations WHERE awb NOT LIKE 'eval-%%' ORDER BY status = 'needs_human' DESC, last_msg_at DESC""").fetchall()
    keys = ["awb", "status", "outcome", "brand", "reason", "lang", "started_at", "last_msg_at", "messages", "resolved_at"]
    return [dict(zip(keys, r)) for r in rows]


# BLOCK: LLM price (Cerebras gpt-oss-120b, USD per million tokens, Cerebras pricing page 23 Dec) and exchange rate
PRICE_IN = float(os.environ.get("LLM_USD_PER_M_IN", "0.35"))
PRICE_OUT = float(os.environ.get("LLM_USD_PER_M_OUT", "0.75"))
USD_INR = float(os.environ.get("USD_INR", "86"))


# BLOCK: metrics: contacted (bot sent a message), resolved, rescued (delivery saved), RTO, median minutes to resolve, LLM tokens
def metrics():
    with pool.connection() as conn:
        r = conn.execute("""SELECT
                count(*) FILTER (WHERE jsonb_array_length(convo->'messages') > 0),
                count(*) FILTER (WHERE resolved_at IS NOT NULL),
                count(*) FILTER (WHERE outcome IN ('reattempt', 'address', 'payment-mode')),
                count(*) FILTER (WHERE outcome = 'rto'),
                round((percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM resolved_at - started_at) / 60)
                       FILTER (WHERE resolved_at IS NOT NULL))::numeric),
                coalesce(sum((convo->'tokens'->>'in')::int), 0), coalesce(sum((convo->'tokens'->>'out')::int), 0),
                coalesce(sum((convo->'tokens'->>'calls')::int), 0)
            FROM conversations WHERE awb NOT LIKE 'eval-%%'""").fetchone()   # test-bot chats don't count
    contacted, resolved, rescued, rto, median, tin, tout, calls = r
    pct = lambda n: round(100 * n / contacted) if contacted else 0
    # BLOCK: cost per rescue = LLM spend on ALL chats (failed ones too) / rescued shipments
    rupees = (tin * PRICE_IN + tout * PRICE_OUT) / 1e6 * USD_INR
    return {"contacted": contacted, "resolved": resolved, "rescued": rescued, "rescued_pct": pct(rescued),
            "rto_pct": pct(rto), "median_minutes_to_resolve": median,
            "llm_rupees": round(rupees, 4), "rupees_per_rescue": round(rupees / rescued, 4) if rescued else None,
            "llm_calls": calls, "tokens_in": tin, "tokens_out": tout, "rupees_per_call": round(rupees / calls, 4) if calls else None}


# BLOCK: chats where the bot spoke last and the customer has been quiet for a while (for the reminder)
def silent_chats(quiet_for):
    with pool.connection() as conn:
        rows = conn.execute("""SELECT convo FROM conversations WHERE status = 'open' AND awb NOT LIKE 'eval-%%' AND last_msg_at < now() - %s
            AND convo->'messages'->-1->>'from' = 'agent'""", (quiet_for,)).fetchall()
    return [r[0] for r in rows]
