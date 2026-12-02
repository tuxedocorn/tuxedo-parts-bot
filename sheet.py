"""Smartsheet access for the Parts on Hand sheet."""
import os
import re

import requests

API = "https://api.smartsheet.com/2.0"
SHEET_ID = os.environ.get("PARTS_SHEET_ID", "7657426452172676")
ASSETS_SHEET_ID = os.environ.get("ASSETS_SHEET_ID", "4420739097907076")
SPECS_SHEET_ID = os.environ.get("SPECS_SHEET_ID", "4796196548988804")

# Columns the bot may write. Formula columns (Part # Normalized, Interchange Group,
# Qty Used, On Hand, Fits Assets, Where Label) and Processed are never touched.
WRITABLE = {
    "Description", "Brand", "Part #", "Component Type", "Specs", "Qty Received",
    "Condition", "Location", "Match Status", "Mechanic Confirmed", "Notes",
}
SHOW = ["Description", "Brand", "Part #", "Component Type", "Qty Received",
        "On Hand", "Condition", "Location"]

_columns = None


def _headers():
    return {"Authorization": f"Bearer {os.environ['SMARTSHEET_TOKEN']}"}


def columns():
    global _columns
    if _columns is None:
        r = requests.get(f"{API}/sheets/{SHEET_ID}/columns", headers=_headers(),
                         params={"includeAll": "true"}, timeout=30)
        r.raise_for_status()
        _columns = {c["title"]: c["id"] for c in r.json()["data"]}
    return _columns


def _cells(fields):
    cols = columns()
    return [{"columnId": cols[k], "value": v, "strict": False}
            for k, v in fields.items()
            if k in WRITABLE and v not in (None, "")]


def _norm(s):
    return re.sub(r"[^A-Z0-9]", "", str(s).upper())


def _read(sheet_id):
    """All rows of a sheet as dicts keyed by column title (display values)."""
    r = requests.get(f"{API}/sheets/{sheet_id}", headers=_headers(), timeout=60)
    r.raise_for_status()
    data = r.json()
    titles = {c["id"]: c["title"] for c in data["columns"]}
    return [{"row_id": row["id"],
             **{titles[c["columnId"]]: c.get("displayValue", c.get("value"))
                for c in row["cells"] if c.get("value") is not None}}
            for row in data.get("rows", [])]


def lookup_asset(query):
    """Find vehicles/equipment by Asset ID ("69", "#69") or by name, make, model,
    VIN or notes ("E-450", "John's Silverado"), with each one's parts specs."""
    q = str(query).strip().lstrip("#").strip()
    assets = _read(ASSETS_SHEET_ID)
    hits = [a for a in assets if str(a.get("Asset ID", "")).strip() == q]
    if not hits:
        nq = _norm(q)
        hits = [a for a in assets if nq and nq in _norm(" ".join(
            str(a.get(k, "")) for k in ("Name", "Make", "Model", "VIN / Serial", "Notes")))]
    hits = hits[:6]
    if not hits:
        return {"found": 0, "note": "No asset matches. Asset IDs are the fleet numbers."}
    specs = _read(SPECS_SHEET_ID)
    out = []
    for a in hits:
        aid = str(a.get("Asset ID", "")).strip()
        a.pop("row_id", None)
        a["specs"] = [{k: v for k, v in sp.items() if k not in ("row_id", "Asset ID")}
                      for sp in specs if str(sp.get("Asset ID", "")).strip() == aid]
        out.append(a)
    return {"found": len(out), "assets": out}


def search_parts(query):
    """Find rows whose text contains the query (ignoring spaces, dashes, case)."""
    r = requests.get(f"{API}/sheets/{SHEET_ID}", headers=_headers(), timeout=60)
    r.raise_for_status()
    data = r.json()
    titles = {c["id"]: c["title"] for c in data["columns"]}
    q = _norm(query)
    hits = []
    for row in data.get("rows", []):
        rec = {titles[c["columnId"]]: c.get("displayValue", c.get("value"))
               for c in row["cells"] if c.get("value") is not None}
        if q and q in _norm(" ".join(str(v) for v in rec.values())):
            hits.append({"row_id": row["id"], **{k: rec.get(k) for k in SHOW if k in rec}})
    return hits[:10]


def add_part(fields, photos):
    """Add a row, then attach photos. photos = [(bytes, mime, filename)]."""
    r = requests.post(f"{API}/sheets/{SHEET_ID}/rows", headers=_headers(),
                      json=[{"toBottom": True, "cells": _cells(fields)}], timeout=30)
    r.raise_for_status()
    row_id = r.json()["result"][0]["id"]
    for data, mime, name in photos:
        _attach(row_id, data, mime, name)
    return row_id


def update_part(row_id, fields, photos=()):
    cells = _cells(fields)
    if cells:
        r = requests.put(f"{API}/sheets/{SHEET_ID}/rows", headers=_headers(),
                         json=[{"id": row_id, "cells": cells}], timeout=30)
        r.raise_for_status()
    for data, mime, name in photos:
        _attach(row_id, data, mime, name)


def _attach(row_id, data, mime, name):
    h = {**_headers(), "Content-Type": mime,
         "Content-Disposition": f'attachment; filename="{name}"',
         "Content-Length": str(len(data))}
    r = requests.post(f"{API}/sheets/{SHEET_ID}/rows/{row_id}/attachments",
                      headers=h, data=data, timeout=60)
    r.raise_for_status()
