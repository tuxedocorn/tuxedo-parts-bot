"""WhatsApp Cloud API: send text, mark read, download media."""
import os

import requests

GRAPH = f"https://graph.facebook.com/{os.environ.get('GRAPH_VERSION', 'v23.0')}"
EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}


def _headers():
    return {"Authorization": f"Bearer {os.environ['WA_TOKEN']}"}


def _phone_id():
    return os.environ["WA_PHONE_NUMBER_ID"]


def send_text(to, body):
    for i in range(0, len(body), 4000):  # WhatsApp caps text at 4096 chars
        r = requests.post(f"{GRAPH}/{_phone_id()}/messages", headers=_headers(), timeout=30,
                          json={"messaging_product": "whatsapp", "to": to, "type": "text",
                                "text": {"body": body[i:i + 4000]}})
        r.raise_for_status()


def mark_read(message_id):
    requests.post(f"{GRAPH}/{_phone_id()}/messages", headers=_headers(), timeout=15,
                  json={"messaging_product": "whatsapp", "status": "read",
                        "message_id": message_id})


def download_media(media_id):
    """Returns (bytes, mime, filename)."""
    meta = requests.get(f"{GRAPH}/{media_id}", headers=_headers(), timeout=30)
    meta.raise_for_status()
    info = meta.json()
    blob = requests.get(info["url"], headers=_headers(), timeout=60)
    blob.raise_for_status()
    mime = info.get("mime_type", "image/jpeg").split(";")[0]
    return blob.content, mime, f"{media_id}.{EXT.get(mime, 'jpg')}"
