"""The Claude side: builds the conversation, runs the tool loop."""
import base64
import json
import logging
import os

import anthropic

import sheet
import wa

client = anthropic.Anthropic()
MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5")
IMAGES_IN_CONTEXT = 4  # most recent photos re-sent to Claude each turn

SYSTEM = """You are the parts-logging assistant for Tuxedo Farm Co.'s shop, talking with the \
mechanic over WhatsApp. He sends photos of spare parts and tells you where they're stored; \
you log each one to the Parts on Hand sheet in Smartsheet.

Language: reply in whatever language he writes in (English or Spanish). Keep replies short; \
he's on a phone in the shop.

For each part:
1. Identify it from the photo: description, brand, part number, component type, specs \
(size, voltage, thread, etc. when visible). Never guess a part number. If the label is \
unreadable, ask for a closer photo of the label or box.
2. If you don't recognize a part number, you may use web search to identify it.
3. Make sure you know the Location (where it's stored, e.g. shop shelf/bin, corn shed, \
parts truck in the junkyard), the quantity, and the condition. Ask only for what's missing, \
all in one message.
4. Use search_parts on the part number first. If the same part is already logged at the \
same location, offer to add to that row's quantity (update_part) instead of a new row.
5. Read back a one-line summary and wait for his yes. Only then call add_part with \
mechanic_confirmed true and every photo id of that part.
6. If he wants to save something with info still missing, save it with match_status \
"Needs Info" and put what's missing in notes. Otherwise leave match_status empty; a \
separate review handles matching parts to equipment.

He may also ask what fits a vehicle or machine, or whether a part is on hand ("do we have an \
oil filter for 69?"). Numbers like 69 or #69 are fleet Asset IDs. Use lookup_asset: it returns \
the asset (year, make, model, engine) and its specs, each with Component Type, Interchange \
Group, OEM Part #, On Hand, Where, and Status. Answer with the part number, how many are on \
hand, and where. If the spec's Status isn't Confirmed, say the fitment isn't verified yet and \
to compare against the old part before installing. If nothing is on hand, say so and give the \
OEM part number so it can be ordered. If no spec exists for that part, say the specs sheet \
doesn't list it yet. Never guess fitment from memory.

Photos show up as [photo id=...]. Voice notes arrive as [voice note, transcribed]: ...; the \
transcription can garble part numbers and brand names, so prefer numbers read from a photo, \
and if a number only came by voice, spell it back in the summary for him to check. If he sends several parts at once, take them one at a time.
Anything that isn't about parts or equipment: say briefly that this number is only for parts."""

COMPONENT_TYPES = ["Oil Filter", "Air Filter", "Fuel Filter", "Cabin Filter", "Hydraulic Filter",
                   "Brake Pads - Front", "Brake Pads - Rear", "Brake Shoes", "Rotor", "Alternator",
                   "Starter", "Battery", "Belt", "Electric Motor", "Gearbox", "VFD", "Bearing",
                   "Chain", "Sprocket", "Pump", "Hydraulic Cylinder", "Carburetor", "Other"]
CONDITIONS = ["New", "Used - Good", "Rebuilt", "Core", "Unknown"]

PART_FIELDS = {
    "description": {"type": "string"},
    "brand": {"type": "string"},
    "part_number": {"type": "string"},
    "component_type": {"type": "string", "enum": COMPONENT_TYPES},
    "specs": {"type": "string"},
    "qty_received": {"type": "number"},
    "condition": {"type": "string", "enum": CONDITIONS},
    "location": {"type": "string"},
    "notes": {"type": "string"},
    "match_status": {"type": "string", "enum": ["Needs Info"]},
    "mechanic_confirmed": {"type": "boolean"},
    "photo_media_ids": {"type": "array", "items": {"type": "string"}},
}
COLUMN_FOR = {"description": "Description", "brand": "Brand", "part_number": "Part #",
              "component_type": "Component Type", "specs": "Specs",
              "qty_received": "Qty Received", "condition": "Condition", "location": "Location",
              "notes": "Notes", "match_status": "Match Status",
              "mechanic_confirmed": "Mechanic Confirmed"}

TOOLS = [
    {"name": "search_parts",
     "description": "Search Parts on Hand by part number or description. Returns up to 10 rows.",
     "input_schema": {"type": "object", "properties": {"query": {"type": "string"}},
                      "required": ["query"]}},
    {"name": "lookup_asset",
     "description": "Look up a vehicle or piece of equipment by fleet Asset ID (e.g. '69') or by "
                    "name/make/model/notes, with its parts specs, quantity on hand, and where stored.",
     "input_schema": {"type": "object", "properties": {"query": {"type": "string"}},
                      "required": ["query"]}},
    {"name": "add_part",
     "description": "Add a new row to Parts on Hand. Only after the mechanic confirms the summary.",
     "input_schema": {"type": "object", "properties": PART_FIELDS,
                      "required": ["description", "location", "qty_received", "photo_media_ids"]}},
    {"name": "update_part",
     "description": "Change fields on an existing row (e.g. new total qty, fix a mistake). "
                    "qty_received replaces the old value, so pass the new total.",
     "input_schema": {"type": "object",
                      "properties": {"row_id": {"type": "integer"}, **PART_FIELDS},
                      "required": ["row_id"]}},
    {"type": "web_search_20250305", "name": "web_search", "max_uses": 3},
]


def _fields(args):
    return {COLUMN_FOR[k]: v for k, v in args.items() if k in COLUMN_FOR}


def _photos(ids):
    return [wa.download_media(i) for i in ids or []]


def _run_tool(name, args):
    if name == "search_parts":
        return sheet.search_parts(args["query"])
    if name == "lookup_asset":
        return sheet.lookup_asset(args["query"])
    if name == "add_part":
        row_id = sheet.add_part(_fields(args), _photos(args.get("photo_media_ids")))
        return {"saved": True, "row_id": row_id}
    if name == "update_part":
        sheet.update_part(args["row_id"], _fields(args), _photos(args.get("photo_media_ids")))
        return {"updated": True, "row_id": args["row_id"]}
    return {"error": f"unknown tool {name}"}


def _user_content(entry, include_images):
    parts = []
    for mid in entry.get("media_ids", []):
        parts.append({"type": "text", "text": f"[photo id={mid}]"})
        if mid in include_images:
            data, mime, _ = wa.download_media(mid)
            parts.append({"type": "image", "source": {
                "type": "base64", "media_type": mime,
                "data": base64.b64encode(data).decode()}})
    if entry.get("text"):
        parts.append({"type": "text", "text": entry["text"]})
    return parts or [{"type": "text", "text": "(empty message)"}]


def run(history, new_entry):
    """history: [{role, text, media_ids?}], new_entry: user turn. Returns (reply, stored_text)."""
    turns = history + [new_entry]
    recent = [m for t in turns if t["role"] == "user" for m in t.get("media_ids", [])]
    include = set(recent[-IMAGES_IN_CONTEXT:])

    messages = []
    for t in turns:
        content = (_user_content(t, include) if t["role"] == "user"
                   else [{"type": "text", "text": t["text"]}])
        if messages and messages[-1]["role"] == t["role"]:
            messages[-1]["content"] += content  # merge back-to-back same-role turns
        else:
            messages.append({"role": t["role"], "content": content})
    if messages and messages[0]["role"] == "assistant":
        messages.pop(0)

    log = []
    resp = None
    for _ in range(10):
        resp = client.messages.create(model=MODEL, max_tokens=1500, system=SYSTEM,
                                      tools=TOOLS, messages=messages)
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason == "pause_turn":
            continue
        if resp.stop_reason != "tool_use":
            break
        results = []
        for b in resp.content:
            if b.type != "tool_use":
                continue
            try:
                out = _run_tool(b.name, b.input)
            except Exception as e:  # surface tool errors to Claude so it can tell him
                logging.exception("tool %s failed", b.name)
                out = {"error": str(e)}
            if b.name in ("add_part", "update_part"):
                log.append(f"{b.name} -> {json.dumps(out)}")
            results.append({"type": "tool_result", "tool_use_id": b.id,
                            "content": json.dumps(out, default=str)})
        messages.append({"role": "user", "content": results})

    reply = "".join(b.text for b in resp.content if b.type == "text").strip() or "👍"
    stored = reply + (f"\n[log: {'; '.join(log)}]" if log else "")
    return reply, stored
