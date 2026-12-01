"""WhatsApp webhook for the Tuxedo parts bot (runs on Cloud Run)."""
import hashlib
import hmac
import json
import logging
import os
import time

from fastapi import FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse

import agent
import store
import transcribe
import wa

logging.basicConfig(level=logging.INFO)
app = FastAPI()

ALLOWED = {n.strip() for n in os.environ.get("ALLOWED_NUMBERS", "").split(",") if n.strip()}
DEBOUNCE_SECONDS = float(os.environ.get("DEBOUNCE_SECONDS", "4"))
UNSUPPORTED = {
    "video": "[sent a video; the bot can't watch those yet]",
}


@app.get("/webhook")
def verify(request: Request):
    p = request.query_params
    if p.get("hub.mode") == "subscribe" and p.get("hub.verify_token") == os.environ["WA_VERIFY_TOKEN"]:
        return PlainTextResponse(p.get("hub.challenge", ""))
    return Response(status_code=403)


def _signature_ok(raw, header):
    expected = "sha256=" + hmac.new(os.environ["WA_APP_SECRET"].encode(), raw,
                                    hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header or "")


@app.post("/webhook")
async def receive(request: Request):
    raw = await request.body()
    if not _signature_ok(raw, request.headers.get("x-hub-signature-256")):
        return Response(status_code=403)
    payload = json.loads(raw)
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            for msg in change.get("value", {}).get("messages", []):
                await run_in_threadpool(handle, msg)
    return {"ok": True}


def _to_entry(msg):
    t = msg.get("type")
    e = {"id": msg["id"], "ts": int(msg.get("timestamp", time.time())), "media_ids": []}
    if t == "text":
        e["text"] = msg["text"]["body"]
    elif t == "audio":
        e["text"] = _voice_text(msg["audio"]["id"])
    elif t == "image":
        e["media_ids"] = [msg["image"]["id"]]
        e["text"] = msg["image"].get("caption", "")
    else:
        e["text"] = UNSUPPORTED.get(t, f"[sent a {t} message the bot can't read]")
    return e


def _voice_text(media_id):
    try:
        data, _, _ = wa.download_media(media_id)
        text = transcribe.transcribe(data)
    except Exception:
        logging.exception("transcription failed")
        return "[sent a voice note that couldn't be transcribed; it may be over 1 minute]"
    if not text:
        return "[sent a voice note, but no words could be made out]"
    return f"[voice note, transcribed]: {text}"


def handle(msg):
    phone = msg["from"]
    if ALLOWED and phone not in ALLOWED:
        return  # not on the list: ignore, store nothing
    if not store.first_time(msg["id"]):
        return  # Meta retry
    wa.mark_read(msg["id"])
    store.add_pending(phone, _to_entry(msg))

    # Wait briefly so a burst (3 photos + a caption) becomes one turn, answered once.
    time.sleep(DEBOUNCE_SECONDS)
    if not store.is_latest(phone, msg["id"]):
        return  # a newer message will process the whole burst

    history, pending = store.take(phone)
    if not pending:
        return
    turn = {"role": "user",
            "text": "\n".join(p["text"] for p in pending if p.get("text")),
            "media_ids": [m for p in pending for m in p.get("media_ids", [])]}
    try:
        reply, stored = agent.run(history, turn)
    except Exception:
        logging.exception("agent failed for %s", phone)
        wa.send_text(phone, "Something went wrong on my end. Try again in a minute. / "
                            "Algo falló de mi lado. Inténtalo de nuevo en un minuto.")
        return
    wa.send_text(phone, reply)
    store.save(phone, history + [turn, {"role": "assistant", "text": stored}])
