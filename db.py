import os

import psycopg
from dotenv import load_dotenv
from psycopg.types.json import Jsonb

load_dotenv()
URL = os.environ["DATABASE_URL"]   # Neon Postgres, from .env / Render env vars


# BLOCK: one table, one row per chat. Whole convo dict kept as JSON, plus columns the ops console will filter on
def setup():
    with psycopg.connect(URL) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS conversations (
            awb text PRIMARY KEY, status text NOT NULL, outcome text, convo jsonb NOT NULL,
            started_at timestamptz NOT NULL DEFAULT now(), last_msg_at timestamptz, resolved_at timestamptz)""")


# BLOCK: load a chat by shipment number (None = never started)
def load(awb):
    with psycopg.connect(URL) as conn:
        row = conn.execute("SELECT convo FROM conversations WHERE awb = %s", (awb,)).fetchone()
    return row[0] if row else None


# BLOCK: save after every change. First save = insert, later saves = update. resolved_at set once, when chat stops being open
def save(convo):
    with psycopg.connect(URL) as conn:
        conn.execute("""INSERT INTO conversations (awb, status, outcome, convo, last_msg_at, resolved_at)
            VALUES (%(awb)s, %(status)s, %(outcome)s, %(convo)s, now(), CASE WHEN %(status)s <> 'open' THEN now() END)
            ON CONFLICT (awb) DO UPDATE SET status = EXCLUDED.status, outcome = EXCLUDED.outcome,
                convo = EXCLUDED.convo, last_msg_at = now(),
                resolved_at = COALESCE(conversations.resolved_at, CASE WHEN EXCLUDED.status <> 'open' THEN now() END)""",
            {"awb": convo["ndr"]["awb"], "status": convo["status"], "outcome": convo.get("outcome"), "convo": Jsonb(convo)})
