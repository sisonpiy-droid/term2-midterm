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


LIMITS = {"capacity": 100_000, "gap_min": 10_080, "window_min": 10_080}  # a week is the longest sensible window
GUEST_HEADERS = ["guest_id", "name", "email", "vip"]  # the official template's headers
EVENT_HEADERS = ["event_id", "event_name", "venue_capacity", "host_email", "reminder_gap_minutes",
                 "rsvp_window_minutes"]


GUEST_ROWS = 300  # rows of the template that carry dropdowns and checks
GREEN, PALE, RED = "2F5D50", "FFF8E1", "FDE2E1"


def _help(ws, cells, title, text, kind=None, **kw):
    """Excel input hint (shown when the cell is selected) and, with kind, a hard check on typing."""
    from openpyxl.worksheet.datavalidation import DataValidation
    dv = DataValidation(type=kind, allow_blank=True, showInputMessage=True, showErrorMessage=bool(kind),
                        promptTitle=title[:32], prompt=text[:255], errorTitle=title[:32],
                        error=kw.pop("error", text)[:255], **kw)
    ws.add_data_validation(dv)
    dv.add(cells)


def workbook(guests=(), event=None):
    """The roster template, or a filled roster when guests/event are given (sample + tests).
    Sheets: Start here (instructions), Guests, Event. load() ignores Start here."""
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Font, PatternFill

    head = dict(font=Font(bold=True, color="FFFFFF"), fill=PatternFill("solid", fgColor=GREEN),
                alignment=Alignment(vertical="center"))
    wb = openpyxl.Workbook()

    st = wb.active
    st.title = "Start here"
    st.sheet_view.showGridLines = False
    st.column_dimensions["A"].width = 4
    st.column_dimensions["B"].width = 100
    lines = [
        ("Basil & Brass: guest list for one event", Font(bold=True, size=16, color=GREEN)),
        ("Fill in two sheets, save, and upload the file. Nothing is emailed until the file passes every check.", None),
        ("", None),
        ("1. Guests sheet: one row per guest", Font(bold=True, size=12)),
        ("Name and Email are required. Each email can appear only once.", None),
        ("VIP: pick Yes or No from the dropdown. Blank means No. VIPs get seats first if the venue fills up.", None),
        ("Guest ID: leave blank and guests are numbered G001, G002... by row. Or type your own IDs.", None),
        ("Don't add plus-ones as rows: guests tell us who they're bringing when they reply.", None),
        ("", None),
        ("2. Event sheet: fill row 2 only", Font(bold=True, size=12)),
        ("Event ID: short code such as EV-01. Every email subject starts with it, e.g. [EV-01] Final headcount.", None),
        ("Venue capacity: total seats, guests and their plus-ones together.", None),
        ("Host email: gets the Final headcount, any VIP escalation, and any problem with this file.", None),
        ("Reminder gap: minutes to wait before reminding a guest who hasn't replied (at most 2 reminders).", None),
        ("RSVP window: minutes from the invitations to the Final headcount. Keep it to 120 or less.", None),
        ("", None),
        ("Example Event row", Font(bold=True, size=12)),
        ("EV-01 | Client dinner | 80 | host@basilbrass.in | 30 | 120", Font(name="Consolas")),
        ("This sends reminders at 30 and 60 minutes and the final headcount 2 hours after upload.", None),
        ("", None),
        ("What guests and the host receive", Font(bold=True, size=12)),
        ("Guests: an invitation asking if they're coming, who they're bringing, and dietary needs; up to 2 "
         "reminders; one follow-up if their answer is unclear; a waitlist note if the venue is full.", None),
        ("Nobody who declines or asks to be left alone is emailed again. The caterer is never contacted.", None),
    ]
    for i, (text, font) in enumerate(lines, start=2):
        c = st.cell(i, 2, text)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        if font:
            c.font = font

    gs = wb.create_sheet("Guests")
    gs.append(GUEST_HEADERS)
    for row in guests:
        gs.append(row)
    for col, width in zip("ABCD", (12, 28, 36, 10)):
        gs.column_dimensions[col].width = width
    last = max(GUEST_ROWS, len(guests) + 1)
    _help(gs, f"A2:A{last}", "Guest ID (optional)", "Leave blank to number guests G001, G002... by row.")
    _help(gs, f"B2:B{last}", "Name", "Guest's name, used in their emails.")
    _help(gs, f"C2:C{last}", "Email (required)", "One email per guest. Must contain @.", "custom",
          formula1='ISNUMBER(SEARCH("@",C2))', error="That doesn't look like an email address.")
    _help(gs, f"D2:D{last}", "VIP", "Yes or No. Blank means No.", "list", formula1='"Yes,No"',
          error="Pick Yes or No.")
    gs.conditional_formatting.add(f"C2:C{last}", FormulaRule(  # same email twice
        formula=['AND(C2<>"",COUNTIF($C$2:$C$%d,C2)>1)' % last], fill=PatternFill("solid", fgColor=RED)))
    gs.conditional_formatting.add(f"C2:C{last}", FormulaRule(  # name but no email
        formula=['AND($B2<>"",$C2="")'], fill=PatternFill("solid", fgColor=RED)))

    es = wb.create_sheet("Event")
    es.append(EVENT_HEADERS)
    es.append(list(event) if event else [])
    for col, width in zip("ABCDEF", (12, 34, 16, 30, 20, 20)):
        es.column_dimensions[col].width = width
    for col in "ABCDEF":
        es[f"{col}2"].fill = PatternFill("solid", fgColor=PALE)
    _help(es, "A2", "Event ID", "Short code such as EV-01. Starts every email subject.")
    _help(es, "B2", "Event name", "Shown to guests, e.g. Client dinner, Koregaon Park.")
    _help(es, "C2", "Venue capacity", "Total seats, guests + plus-ones together.", "whole",
          operator="between", formula1="1", formula2="5000", error="A whole number of seats, 1 or more.")
    _help(es, "D2", "Host email", "Gets the Final headcount and any escalation.", "custom",
          formula1='ISNUMBER(SEARCH("@",D2))', error="That doesn't look like an email address.")
    _help(es, "E2", "Reminder gap (minutes)", "Minutes before reminding a guest who hasn't replied. Max 2 reminders.",
          "whole", operator="between", formula1="1", formula2="600", error="Whole minutes, 1 or more.")
    _help(es, "F2", "RSVP window (minutes)", "Minutes from invitations to the Final headcount. 120 or less.",
          "whole", operator="between", formula1="1", formula2="1440", error="Whole minutes, 1 or more.")

    for ws in (gs, es):
        for c in ws[1]:
            for k, v in head.items():
                setattr(c, k, v)
        ws.row_dimensions[1].height = 22
        ws.freeze_panes = "A2"
    gs.sheet_properties.tabColor = es.sheet_properties.tabColor = GREEN
    return wb


def _norm(v):
    return re.sub(r"[^a-z]", "", str(v or "").lower())


def _find_sheet(wb, word, must_have):
    for ws in wb.worksheets:
        if word in ws.title.lower():
            return ws
    for ws in wb.worksheets:  # fall back to whichever sheet has the right headers
        for r in ws.iter_rows(max_row=HEADER_SCAN, values_only=True):
            if must_have <= {_norm(c) for c in r}:
                return ws
    return None


HEADER_SCAN = 15  # the header row may sit under a title or a few notes


def _table(ws, spec):
    """(header row number, normalized headers, [(sheet row number, values)] below them). The header
    is the first of the top rows that names at least two expected columns, so a title or notes
    above it do no harm. Row 1 if none qualifies (the error then names what's missing)."""
    rows = []
    for n, r in enumerate(ws.iter_rows(values_only=True), start=1):
        if n > MAX_SCAN_ROWS:
            break
        rows.append((n, r))

    def score(r):
        hs = [h for h in (_norm(c) for c in r) if h]
        return sum(1 for names in spec.values() if any(h in names or any(h.startswith(k) for k in names) for h in hs))

    for i, (n, r) in enumerate(rows[:HEADER_SCAN]):
        if score(r) >= 2:
            return n, [_norm(c) for c in r], rows[i + 1:]
    first = rows[0][1] if rows else ()
    return 1, [_norm(c) for c in first], rows[1:]


def _columns(headers, spec, where, errors, optional=()):
    cols = {}
    for field, names in spec.items():
        hit = next((i for i, h in enumerate(headers) if h in names), None)
        if hit is None:  # loose match, e.g. "Reminder gap (mins)" -> "remindergapmins"
            hit = next((i for i, h in enumerate(headers) if any(h.startswith(n) for n in names)), None)
        if hit is None and field not in optional:
            errors.append(f"{where} sheet has no '{field.replace('_', ' ')}' column.")
        cols[field] = hit
    return cols


def _cell(row, i):
    v = row[i] if i is not None and i < len(row) else None
    return v.strip() if isinstance(v, str) else v


def _positive_int(v):
    """120, 120.0, "120", "120 mins" -> 120. Anything else (0, -5, 2.5, "two hours") -> None."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(?:m|min|mins|minutes?|pax|seats|people)?\s*", str(v or ""), re.I)
    if isinstance(v, bool) or not m:
        return None
    f = float(m.group(1))
    return int(f) if f == int(f) and f > 0 else None


MAX_GUESTS = 500       # events here have 40-120 guests; far more is almost certainly a mistake
MAX_SCAN_ROWS = 5000   # never walk a million formatted-but-blank rows


def _text(v, limit=100):
    """One plain line. Line breaks and control characters become spaces: in a name or event
    name they would otherwise break the email headers and stop every email from sending."""
    return re.sub(r"[\x00-\x1f\x7f  ]+|\s{2,}", " ", str(v if v is not None else "")).strip()[:limit]


def _email(v):
    """'Asha <ASHA@x.com>' or 'mailto:asha@x.com ' -> 'asha@x.com'; otherwise the trimmed text."""
    s = str(v or "").strip().lower()
    m = re.search(r"[^\s<>:;,]+@[^\s<>;,]+\.[a-z]{2,}", s)
    return m.group(0) if m else s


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
        _, headers, body = _table(es, EVENT_COLS)
        cols = _columns(headers, EVENT_COLS, "Event", errors)
        rows = [r for _, r in body if any(c not in (None, "") for c in r)]
        if not rows:
            errors.append("The Event sheet has no event row.")
        else:
            if len(rows) > 1:
                errors.append(f"The Event sheet should have one row, it has {len(rows)}.")
            r = rows[0]
            event = {f: _cell(r, i) for f, i in cols.items()}
            event["event_id"] = _text(event["event_id"], 40)
            event["event_name"] = _text(event["event_name"])
            event["host_email"] = _email(event["host_email"])
            event["event_name"] = event["event_name"] or event["event_id"]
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
                    errors.append(f"The {label} must be a whole number above 0, got '{'' if event[f] is None else event[f]}'.")
                elif n is not None and n > LIMITS[f]:  # an absurd value would make every later step fail silently
                    errors.append(f"The {label} is {n}, which is too large. The most allowed is {LIMITS[f]}.")
                    n = None
                event[f] = n
            if event["gap_min"] and event["window_min"]:
                if event["window_min"] <= event["gap_min"]:
                    warnings.append("The RSVP window closes before the first reminder is due "
                                    f"({event['window_min']} min window, {event['gap_min']} min gap), "
                                    "so no reminders will be sent.")
                if event["window_min"] > 120:
                    warnings.append(f"The RSVP window is {event['window_min']} min; the owner expects "
                                    "the final headcount within 2 hours.")

    guests = []
    if gs is not None:
        header_row, headers, body = _table(gs, GUEST_COLS)
        cols = _columns(headers, GUEST_COLS, "Guests", errors, optional={"id"})
        ids, emails = set(), set()
        for n, r in body:
            g = {f: _cell(r, i) for f, i in cols.items()}
            if all(g[f] in (None, "") for f in ("id", "name", "email")):
                continue  # blank row (a VIP value alone, e.g. a pre-filled "No", is not a guest)
            if len(guests) >= MAX_GUESTS:
                errors.append(f"The guest list has more than {MAX_GUESTS} guests. Please split it into separate events.")
                break
            gid = _text(g["id"], 40) or f"G{n - header_row:03}"  # blank ID: number by row
            email = _email(g["email"])
            vip = _norm(g["vip"]) if not isinstance(g["vip"], bool) else str(g["vip"]).lower()
            label = f"{gid} (row {n})"
            if gid in ids:
                errors.append(f"Guest ID {gid} appears more than once (row {n}).")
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
            guests.append({"guest_id": gid, "name": _text(g["name"]), "email": email,
                           "vip": vip in TRUE})
        if not guests:
            errors.append("The guest list is empty.")
    return event, guests, errors, warnings
