from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

import db
import tms
from agent import pll

app = FastAPI()
db.setup()   # create the table if it's not there yet


@app.get("/health")
def health():
    return {"status": "ok"}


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
