"""Turn whatever a client sends into the roster workbook the loader reads.

Accepted, in this order: an .xlsx as a multipart file (any field name, any filename), as the raw request
body, or as base64 text; or JSON that describes the event and guests (nested, flat, or a list of rows).
Everything ends up as the same workbook, so there is one set of checks for every way in."""
import base64
import io
import json
import re

import roster

B64_KEYS = {"file", "content", "data", "xlsx", "filebase64", "base64", "roster", "workbook", "attachment"}
GUEST_LIST_KEYS = {"guests", "guestlist", "attendees", "invitees", "guest", "rows"}
EVENT_KEYS = {"event", "eventdetails", "eventinfo", "eventdata"}
NOTHING = ("No guest list found. Send the .xlsx file (multipart with any field name, or as the raw request "
           "body), or JSON with an event object and a guests list.")


def _norm(key):
    return re.sub(r"[^a-z]", "", str(key).lower())


def is_xlsx(data):
    return data[:2] == b"PK"  # an .xlsx is a zip file


def _b64(value):
    if not isinstance(value, str) or len(value) < 40:
        return None
    value = value.split(",", 1)[1] if value.startswith("data:") else value
    try:
        data = base64.b64decode(re.sub(r"\s+", "", value))
    except Exception:
        return None
    return data if is_xlsx(data) else None


def _record(d, cols):
    """One dict with any spelling of the keys -> {canonical name: value}."""
    out = {}
    for key, value in d.items():
        n = _norm(key)
        for canon, names in cols.items():
            if n in names and canon not in out:
                out[canon] = value
    return out


def _vip(v):
    return "Yes" if str(v).strip().lower() in {"yes", "y", "true", "1", "vip", "t"} else "No"


def _guest_rows(guests):
    if isinstance(guests, dict):  # {"G001": {...}} keyed by ID
        guests = [{"guest_id": k, **v} if isinstance(v, dict) else v for k, v in guests.items()]
    if not isinstance(guests, list):
        return None
    rows, header = [], None
    for g in guests:
        if isinstance(g, dict):
            r = _record(g, roster.GUEST_COLS)
            rows.append([r.get("id"), r.get("name"), r.get("email"), _vip(r.get("vip"))])
        elif isinstance(g, (list, tuple)):
            cells = list(g)
            if header is None and any(_norm(c) in roster.GUEST_COLS["email"] for c in cells):
                header = [next((k for k, names in roster.GUEST_COLS.items() if _norm(c) in names), None) for c in cells]
                continue
            r = {h: c for h, c in zip(header, cells)} if header else dict(zip(("id", "name", "email", "vip"), cells))
            rows.append([r.get("id"), r.get("name"), r.get("email"), _vip(r.get("vip"))])
        else:
            return None
    return rows


def from_payload(payload):
    """A parsed JSON value -> (xlsx bytes, None) or (None, error)."""
    if isinstance(payload, str):
        data = _b64(payload)
        return (data, None) if data else (None, NOTHING)
    if isinstance(payload, list):  # a bare list of guests has no event details
        return None, "The event details are missing. Send an event object next to the guests list."
    if not isinstance(payload, dict):
        return None, NOTHING
    by_name = {_norm(k): v for k, v in payload.items()}
    for key in B64_KEYS & set(by_name):
        data = _b64(by_name[key])
        if data:
            return data, None
    guests = next((by_name[k] for k in GUEST_LIST_KEYS if k in by_name), None)
    rows = _guest_rows(guests) if guests is not None else None
    if rows is None:
        return None, NOTHING
    ev = next((by_name[k] for k in EVENT_KEYS if isinstance(by_name.get(k), (dict, list))), payload)
    if isinstance(ev, list) and ev and isinstance(ev[0], dict):
        ev = ev[0]
    if not isinstance(ev, dict):
        return None, "The event details are missing. Send an event object next to the guests list."
    e = _record(ev, roster.EVENT_COLS)
    try:
        wb = roster.workbook(rows, [e.get("event_id"), e.get("event_name"), e.get("capacity"),
                                    e.get("host_email"), e.get("gap_min"), e.get("window_min")])
        buf = io.BytesIO()
        wb.save(buf)
    except Exception:
        return None, "The guests or event details could not be read. Use plain text and numbers."
    return buf.getvalue(), None


def _json(raw):
    try:
        return json.loads(raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw)
    except Exception:
        return None


def extract(req):
    """A Flask request -> (xlsx bytes, filename for the extension check, errors)."""
    candidates = []  # raw bytes that might be a workbook or JSON
    for f in req.files.values():
        data = f.read()
        if data:
            candidates.append((data, f.filename or ""))
    body = req.get_data() if not req.files else b""
    if body:
        candidates.append((body, ""))
    for data, name in candidates:
        if is_xlsx(data):
            return data, "roster.xlsx", []  # a misnamed or unnamed workbook is still a workbook
        stripped = data.lstrip(b"\xef\xbb\xbf \r\n\t")
        if stripped[:1] in (b"{", b"["):
            parsed = _json(stripped)
            if parsed is not None:
                data, err = from_payload(parsed)
                return (data, "roster.xlsx", []) if data else (None, "", [err])
        text = data.strip()
        if len(text) > 40 and not name:  # base64 sent as the whole body
            decoded = _b64(text.decode("utf-8", "ignore"))
            if decoded:
                return decoded, "roster.xlsx", []
    if candidates:
        return candidates[0][0], candidates[0][1], []  # let the loader explain what is wrong with it
    fields = {}
    for key in req.form:
        raw = req.form.get(key, "")
        fields[key] = _json(raw) if raw.strip()[:1] in ("{", "[") else raw
    if fields:
        data, err = from_payload(fields)
        if data:
            return data, "roster.xlsx", []
        return None, "", [err]
    return None, "", ["No file received. Upload the guest list as an .xlsx file."]
