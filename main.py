import os
import secrets
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel

import db
import poller
import tms
from agent import pll
from agent.slots import now

app = FastAPI()
db.setup()      # create the table if it's not there yet
poller.start()  # background: new NDRs -> chats, reminders


@app.get("/health")
def health():
    return {"status": "ok"}


# BLOCK: home page: asks visitors to read the README for the chat addresses
@app.get("/", response_class=HTMLResponse)
def home_page():
    return Path("home.html").read_text(encoding="utf-8")


# BLOCK: the chat page the customer sees
@app.get("/chat/{awb}", response_class=HTMLResponse)
def chat_page(awb: str):
    return Path("chat.html").read_text(encoding="utf-8")


# BLOCK: open (or reopen) a conversation: from the database if we've seen it, else look up the failed delivery and PLL writes the first message
def get_convo(awb):
    convo = db.load(awb)
    if convo:
        return convo
    ndr = tms.get_ndr(awb)
    if not ndr:
        raise HTTPException(404, "No failed delivery found for this shipment")
    convo = pll.start(ndr, tms.get_shipment(awb))   # shipment tells us if they opted out before
    db.save(convo)
    return convo


# BLOCK: what the page gets back: status, all messages, and which buttons/picker to show
def view(convo):
    return {"status": convo["status"], "messages": convo["messages"], "ui": pll.ui(convo)}


@app.get("/api/chat/{awb}")
def read_chat(awb: str):
    return view(get_convo(awb))


class Message(BaseModel):
    text: str
    pick: dict | None = None    # {"date": "2026-12-23", "slot": "evening"} when the picker was used


# BLOCK: customer sends a message (typed, button or picker) -> PLL handles it -> return the new view
@app.post("/api/chat/{awb}")
def send_message(awb: str, msg: Message):
    convo = get_convo(awb)
    pll.handle(convo, msg.text, msg.pick)
    db.save(convo)
    return view(convo)


# ---------------- ops console (desk) ----------------

# BLOCK: password gate: browser asks once, any username, password = ADMIN_PASSWORD env var
basic = HTTPBasic()


def desk_only(creds: HTTPBasicCredentials = Depends(basic)):
    if not secrets.compare_digest(creds.password, os.environ["ADMIN_PASSWORD"]):
        raise HTTPException(401, "Wrong password", headers={"WWW-Authenticate": "Basic"})


@app.get("/admin/chats", response_class=HTMLResponse, dependencies=[Depends(desk_only)])
def admin_page():
    return Path("admin.html").read_text(encoding="utf-8")


# BLOCK: list of all chats + the metrics bar
@app.get("/api/admin/chats", dependencies=[Depends(desk_only)])
def admin_list():
    return {"chats": db.list_chats(), "metrics": db.metrics()}


# BLOCK: one chat in full: messages + shipment details (desk may see name/phone/address to call the customer)
@app.get("/api/admin/chats/{awb}", dependencies=[Depends(desk_only)])
def admin_chat(awb: str):
    convo = db.load(awb)
    if not convo:
        raise HTTPException(404, "No chat for this shipment")
    return convo


# BLOCK: shipment's live state + timeline from TMS (asked only when the desk clicks, so refreshes don't eat the rate limit)
@app.get("/api/admin/chats/{awb}/timeline", dependencies=[Depends(desk_only)])
def admin_timeline(awb: str):
    try:
        return tms.get_shipment(awb)
    except Exception:
        raise HTTPException(502, "TMS not answering, try again")


# BLOCK: desk buttons: take over (bot goes quiet), hand back to bot, mark resolved
DESK_STATUS = {"takeover": "human", "handback": "open", "resolve": "done"}
ENDED = ("done", "closed", "opted_out")
OUTCOMES = ("reattempt", "address", "payment-mode", "rto", "other")


class DeskAction(BaseModel):
    action: str            # takeover / handback / resolve
    outcome: str | None = None


@app.post("/api/admin/chats/{awb}/status", dependencies=[Depends(desk_only)])
def admin_status(awb: str, act: DeskAction):
    convo = admin_chat(awb)
    # BLOCK: ended chats are final: done (fixed), closed (bot said goodbye), opted out (STOP). Desk acts on the rest only
    if convo["status"] in ENDED or act.action not in DESK_STATUS:
        raise HTTPException(400, "Chat ended")
    convo["status"] = DESK_STATUS[act.action]
    convo["pending"] = None
    if act.action == "resolve" and act.outcome not in OUTCOMES:
        raise HTTPException(400, "Pick an outcome")
    if act.action == "resolve":
        convo["outcome"] = act.outcome            # ponytail: desk does the TMS change itself; console only records it
    db.save(convo)
    return convo


# BLOCK: desk types a reply: shows in the customer's chat like a bot card; taking over happens automatically
class DeskReply(BaseModel):
    text: str


@app.post("/api/admin/chats/{awb}/reply", dependencies=[Depends(desk_only)])
def admin_reply(awb: str, msg: DeskReply):
    convo = admin_chat(awb)
    if convo["status"] in ENDED:
        raise HTTPException(400, "Chat ended: customer can't be messaged on it")
    convo["status"] = "human"
    convo["messages"].append({"from": "agent", "by": "desk", "text": msg.text, "at": now()})
    db.save(convo)
    return convo


# ---------------- eval hooks (judges' test bot), on only when EVAL_ENABLED=1 ----------------

# BLOCK: exact shapes from the brief. Test bot brings its own TMS key; we use it for every TMS call in that conversation
def eval_on():
    if os.environ.get("EVAL_ENABLED") != "1":
        raise HTTPException(404, "Not found")


class EvalStart(BaseModel):
    awb: str
    tms_api_key: str


class EvalMessage(BaseModel):
    text: str


def agent_texts(messages):
    return [{"text": m["text"]} for m in messages if m["from"] == "agent"]


@app.post("/api/eval/conversations", dependencies=[Depends(eval_on)])
def eval_start(body: EvalStart):
    tms.use_key(body.tms_api_key)
    ndr = tms.get_ndr(body.awb)
    if not ndr:
        raise HTTPException(404, "No failed delivery found for this shipment")
    convo = pll.start(ndr, tms.get_shipment(body.awb))
    convo["id"], convo["eval_key"] = "eval-" + uuid.uuid4().hex, body.tms_api_key   # key kept so later turns write to their TMS
    db.save(convo)
    return {"conversation_id": convo["id"], "messages": agent_texts(convo["messages"])}


# BLOCK: customer turn -> PLL (TMS write happens inside, before we answer) -> only the new bot messages back
@app.post("/api/eval/conversations/{conversation_id}/messages", dependencies=[Depends(eval_on)])
def eval_message(conversation_id: str, msg: EvalMessage):
    convo = db.load(conversation_id) if conversation_id.startswith("eval-") else None
    if not convo:
        raise HTTPException(404, "No such conversation")
    tms.use_key(convo["eval_key"])
    seen = len(convo["messages"])
    pll.handle(convo, msg.text)
    db.save(convo)
    return {"messages": agent_texts(convo["messages"][seen:])}
