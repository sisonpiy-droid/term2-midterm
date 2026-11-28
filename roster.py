"""Load one event roster (.xlsx) and say exactly what is wrong with it, if anything."""
import re

import openpyxl

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TRUE = {"yes", "y", "true", "1", "vip"}
FALSE = {"no", "n", "false", "0", ""}

# Accepted header spellings, compared after lower-casing and dropping non-letters.
GUEST_COLS = {
    "id": {"id", "guestid", "gid"},
    "name": {"name", "guestname", "fullname"},
    "email": {"email", "emailid", "emailaddress", "guestemail", "mail"},
    "vip": {"vip", "isvip", "vipyn", "vipstatus"},
}
EVENT_COLS = {
    "event_id": {"eventid", "id"},
    "event_name": {"eventname", "name"},
    "capacity": {"capacity", "venuecapacity", "maxcapacity", "seats"},
    "host_email": {"hostemail", "host", "hostemailid", "reporttoemail", "reportto"},
    "gap_min": {"remindergap", "reminderminutes", "remindergapminutes", "reminderaftermins",
                "minutesbeforereminder", "reminderafterminutes", "remindermins", "reminder"},
    "window_min": {"window", "rsvpwindow", "rsvpwindowminutes", "windowminutes", "rsvpclose",
                   "rsvpcloseminutes", "rsvpclosesafterminutes", "windowclosesminutes", "rsvpwindowmins"},
}


GUEST_HEADERS = ["Guest ID", "Name", "Email", "VIP"]
EVENT_HEADERS = ["Event ID", "Event Name", "Venue Capacity", "Host Email", "Reminder Gap (mins)",
                 "RSVP Window (mins)"]


def workbook(guests, event):
    """A roster workbook in the format load() reads. guests: rows of GUEST_HEADERS; event: one row."""
    wb = openpyxl.Workbook()
    gs = wb.active
    gs.title = "Guests"
    for row in [GUEST_HEADERS, *guests]:
        gs.append(row)
    es = wb.create_sheet("Event")
    es.append(EVENT_HEADERS)
    es.append(event)
    for ws in (gs, es):
        for col in "ABCDEF":
            ws.column_dimensions[col].width = 22
    return wb


def _norm(v):
    return re.sub(r"[^a-z]", "", str(v or "").lower())


def _find_sheet(wb, word, must_have):
    for ws in wb.worksheets:
        if word in ws.title.lower():
            return ws
    for ws in wb.worksheets:  # fall back to whichever sheet has the right headers
        headers = {_norm(c.value) for c in next(ws.iter_rows(max_row=1), [])}
        if must_have <= headers:
            return ws
    return None


def _columns(ws, spec, where, errors):
    headers = [_norm(c.value) for c in next(ws.iter_rows(max_row=1), [])]
    cols = {}
    for field, names in spec.items():
        hit = next((i for i, h in enumerate(headers) if h in names), None)
        if hit is None:  # loose match, e.g. "Reminder gap (mins)" -> "remindergapmins"
            hit = next((i for i, h in enumerate(headers) if any(h.startswith(n) for n in names)), None)
        if hit is None:
            errors.append(f"{where} sheet has no '{field.replace('_', ' ')}' column.")
        cols[field] = hit
    return cols


def _cell(row, i):
    v = row[i] if i is not None and i < len(row) else None
    return v.strip() if isinstance(v, str) else v


def _positive_int(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f == int(f) and f > 0 else None


def load(path_or_file):
    """Return (event, guests, errors, warnings). Use the roster only if errors is empty."""
    errors, warnings = [], []
    try:
        wb = openpyxl.load_workbook(path_or_file, data_only=True, read_only=True)
    except Exception:
        return None, [], ["The file is not a readable .xlsx workbook."], []

    gs = _find_sheet(wb, "guest", {"email"})
    es = _find_sheet(wb, "event", {"capacity"})
    if gs is None:
        errors.append("The Guests sheet is missing.")
    if es is None:
        errors.append("The Event sheet is missing.")

    event = None
    if es is not None:
        cols = _columns(es, EVENT_COLS, "Event", errors)
        rows = [r for r in es.iter_rows(min_row=2, values_only=True) if any(c not in (None, "") for c in r)]
        if not rows:
            errors.append("The Event sheet has no event row.")
        else:
            if len(rows) > 1:
                errors.append(f"The Event sheet should have one row, it has {len(rows)}.")
            r = rows[0]
            event = {f: _cell(r, i) for f, i in cols.items()}
            for f in ("event_id", "event_name", "host_email"):
                event[f] = str(event[f] or "").strip()
            if not event["event_id"]:
                errors.append("The event has no event ID.")
            if not event["host_email"]:
                errors.append("The event has no host email.")
            elif not EMAIL.match(event["host_email"]):
                errors.append(f"The host email '{event['host_email']}' is not a valid address.")
            for f, label in (("capacity", "venue capacity"), ("gap_min", "reminder gap (minutes)"),
                             ("window_min", "RSVP window (minutes)")):
                n = _positive_int(event[f])
                if n is None and cols[f] is not None:
                    errors.append(f"The {label} must be a whole number above 0, got '{event[f] or ''}'.")
                event[f] = n
            if event["gap_min"] and event["window_min"]:
                if event["window_min"] <= event["gap_min"]:
                    errors.append("The RSVP window closes before the first reminder is due "
                                  f"({event['window_min']} min window, {event['gap_min']} min gap).")
                if event["window_min"] > 120:
                    warnings.append(f"The RSVP window is {event['window_min']} min; the owner expects "
                                    "the final headcount within 2 hours.")

    guests = []
    if gs is not None:
        cols = _columns(gs, GUEST_COLS, "Guests", errors)
        ids, emails = set(), set()
        for n, r in enumerate(gs.iter_rows(min_row=2, values_only=True), start=2):
            if not any(c not in (None, "") for c in r):
                continue
            g = {f: _cell(r, i) for f, i in cols.items()}
            gid = str(g["id"] or "").strip()
            email = str(g["email"] or "").strip().lower()
            vip = _norm(g["vip"]) if not isinstance(g["vip"], bool) else str(g["vip"]).lower()
            label = gid or f"row {n}"
            if not gid:
                errors.append(f"Guests row {n} has no guest ID.")
            elif gid in ids:
                errors.append(f"Guest ID {gid} appears more than once.")
            if not email:
                errors.append(f"Guest {label} has no email.")
            elif not EMAIL.match(email):
                errors.append(f"Guest {label} has an invalid email '{email}'.")
            elif email in emails:
                errors.append(f"Guest {label} shares the email {email} with another guest.")
            if vip not in TRUE | FALSE:
                errors.append(f"Guest {label} has VIP value '{g['vip']}'; use Yes or No.")
            ids.add(gid)
            emails.add(email)
            guests.append({"guest_id": gid, "name": str(g["name"] or "").strip(), "email": email,
                           "vip": vip in TRUE})
        if not guests:
            errors.append("The guest list is empty.")
    return event, guests, errors, warnings
