"""Conversation state in Firestore: dedupe, debounce, history."""
import os
import time

from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore

db = firestore.Client()
SESSION_HOURS = float(os.environ.get("SESSION_HOURS", "3"))
MAX_HISTORY = 30


def first_time(msg_id):
    """False if Meta already delivered this message (webhook retry)."""
    try:
        db.collection("wa_seen").document(msg_id).create({"t": time.time()})
        return True
    except AlreadyExists:
        return False


def add_pending(phone, entry):
    db.collection("conversations").document(phone).set(
        {"pending": firestore.ArrayUnion([entry]), "last_msg_id": entry["id"]}, merge=True)


def is_latest(phone, msg_id):
    doc = db.collection("conversations").document(phone).get()
    return doc.exists and doc.to_dict().get("last_msg_id") == msg_id


def take(phone):
    """Returns (history, pending) and clears pending. History resets after a quiet spell."""
    ref = db.collection("conversations").document(phone)
    d = ref.get().to_dict() or {}
    history = d.get("history", [])
    if time.time() - d.get("updated", 0) > SESSION_HOURS * 3600:
        history = []
    pending = sorted(d.get("pending", []), key=lambda e: e.get("ts", 0))
    ref.set({"pending": []}, merge=True)
    return history, pending


def save(phone, history):
    db.collection("conversations").document(phone).set(
        {"history": history[-MAX_HISTORY:], "updated": time.time()}, merge=True)
