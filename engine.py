"""The RSVP loop: invites, replies, reminders, clarifications, seating, host reports.

tick() is the whole system. app.py calls it every 20 s with a clock value, a mailbox and a
reply parser, so tests can run a 2-hour event in milliseconds with fakes.
"""
import hashlib
import json
import smtplib
import sqlite3
from collections import Counter
from datetime import datetime, timedelta, timezone

MAX_REMINDERS = 2
GUEST_TRIES = 10  # attempts (one per tick) at a guest's waitlist notice before giving up on it
IST = timezone(timedelta(hours=5, minutes=30))  # Basil & Brass is in Pune; servers run on UTC

# SQL here runs on both SQLite (local) and Postgres (Vercel): DOUBLE PRECISION, ON CONFLICT, no rowid.
SCHEMA = """
CREATE TABLE IF NOT EXISTS events(event_id TEXT PRIMARY KEY, name TEXT, capacity INT,
  host_email TEXT, gap_min INT, window_min INT, started_at DOUBLE PRECISION, closed INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS guests(event_id TEXT, guest_id TEXT, pos INT, name TEXT, email TEXT,
  vip INT, state TEXT DEFAULT 'NEW', no_contact INT DEFAULT 0, reminders INT DEFAULT 0,
  last_sent DOUBLE PRECISION, clarified INT DEFAULT 0, plus_ones INT DEFAULT 0, dietary TEXT DEFAULT '[]',
  yes_at DOUBLE PRECISION, final TEXT, seats INT DEFAULT 0, PRIMARY KEY(event_id, guest_id));
CREATE TABLE IF NOT EXISTS sent(event_id TEXT, key TEXT, to_addr TEXT, subject TEXT, body TEXT,
  at DOUBLE PRECISION, PRIMARY KEY(event_id, key));
CREATE TABLE IF NOT EXISTS inbox(msg_id TEXT PRIMARY KEY, event_id TEXT, guest_id TEXT,
  at DOUBLE PRECISION, sender TEXT, subject TEXT, body TEXT, parsed TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS demo_mail(id INTEGER PRIMARY KEY, dir TEXT, addr TEXT, subject TEXT,
  body TEXT, at DOUBLE PRECISION)
"""
# Guest states: NEW (invite not sent yet), INVITED (waiting), WANTS_SEAT, DECLINED,
# OPTED_OUT, CLARIFYING (one clarifying email sent), UNCLEAR (still unclear after it).
# no_contact=1 once a guest declines or asks to be left alone; it is never cleared.


class Row(dict):
    """Postgres row that reads like sqlite3.Row: row["col"] and row[0]."""
    def __getitem__(self, k):
        return tuple(self.values())[k] if isinstance(k, int) else super().__getitem__(k)


class Postgres:
    """Just enough of the sqlite3 connection API for this app, on psycopg."""

    def __init__(self, url):
        import psycopg
        self.c = psycopg.connect(url, autocommit=True, row_factory=lambda cur: (
            lambda values: Row(zip([d.name for d in cur.description], values))))
        self.tx = []

    def execute(self, sql, args=()):
        return self.c.execute(sql.replace("?", "%s"), args)

    def executemany(self, sql, rows):
        with self.c.cursor() as cur:
            cur.executemany(sql.replace("?", "%s"), rows)

    def __enter__(self):
        self.tx.append(self.c.transaction())
        self.tx[-1].__enter__()
        return self

    def __exit__(self, *exc):
        return self.tx.pop().__exit__(*exc)

    def close(self):
        self.c.close()


def connect(url="rsvp.db"):
    """A postgres:// URL (Vercel) or a SQLite file path (local, tests)."""
    if url.startswith(("postgres://", "postgresql://")):
        db = Postgres(url)
        for stmt in SCHEMA.replace("id INTEGER PRIMARY KEY", "id SERIAL PRIMARY KEY").split(";"):
            db.execute(stmt)
        return db
    db = sqlite3.connect(url, check_same_thread=False, timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def start_event(db, event, guests, now):
    """Store a validated roster. Invites go out on the next tick. Returns "new", "replaced" or "duplicate".
    The same event ID can be uploaded again at any time (e.g. a re-test): the very same roster while it is
    still running changes nothing and emails nobody twice; a different roster starts a fresh run and the
    earlier one is archived without a report, so replies and reports never mix."""
    eid = event["event_id"]
    old = db.execute("SELECT * FROM events WHERE event_id=?", (eid,)).fetchone()
    fp = hashlib.sha256(json.dumps([event, guests], sort_keys=True, default=str).encode()).hexdigest()
    if old and not old["closed"]:
        same = db.execute("SELECT v FROM meta WHERE k=?", (f"roster:{eid}",)).fetchone()
        if same and same["v"] == fp:
            return "duplicate"
    try:
        with db:
            if old:  # archive the earlier run under a new ID so replies and reports never mix
                archived = f"{eid}~{int(old['started_at'])}"
                db.execute("UPDATE events SET closed=1 WHERE event_id=?", (eid,))  # superseded: no report
                for table in ("events", "guests", "sent", "inbox"):
                    db.execute(f"UPDATE {table} SET event_id=? WHERE event_id=?", (archived, eid))
            db.execute("INSERT INTO events(event_id,name,capacity,host_email,gap_min,window_min,started_at)"
                       " VALUES(?,?,?,?,?,?,?)", (event["event_id"], event["event_name"], event["capacity"],
                       event["host_email"].lower(), event["gap_min"], event["window_min"], now))
            db.executemany("INSERT INTO guests(event_id,guest_id,pos,name,email,vip) VALUES(?,?,?,?,?,?)",
                           [(event["event_id"], g["guest_id"], i, g["name"], g["email"].lower(), int(g["vip"]))
                            for i, g in enumerate(guests)])
            db.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                       (f"roster:{eid}", fp))
        return "replaced" if old and not old["closed"] else "new"
    except Exception:
        if db.execute("SELECT 1 FROM events WHERE event_id=? AND closed=0", (eid,)).fetchone():
            # two uploads of the same ID at once: the database let only one through
            raise ValueError(f"Event {eid} is already collecting RSVPs. Use a new event ID, or wait for it to close.")
        raise


def _close_at(ev):
    return ev["started_at"] + ev["window_min"] * 60


def _clock(ts):
    return datetime.fromtimestamp(ts, IST).strftime("%I:%M %p IST").lstrip("0")


def _when(ts):
    """A time for a guest anywhere: the venue's IST, and the same moment in UTC."""
    return f"{_clock(ts)} ({datetime.fromtimestamp(ts, timezone.utc):%H:%M} UTC)"


def _send(db, mail, ev, key, to, subject, body, now, rich=False):
    """Send at most once per (event, key). Only ever to this event's guests or its host."""
    allowed = {ev["host_email"]} | {r[0] for r in db.execute(
        "SELECT email FROM guests WHERE event_id=?", (ev["event_id"],))}
    if to not in allowed:
        raise ValueError(f"Refusing to email {to}: not a guest or the host of {ev['event_id']}.")
    subject = f"[{ev['event_id']}] {subject}"
    with db:
        cur = db.execute("INSERT INTO sent VALUES(?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                         (ev["event_id"], key, to, subject, body, now))
    if cur.rowcount == 0:
        return False  # already sent before (e.g. the worker restarted)
    try:  # guests get the branded HTML version when the mailbox can send one; the host always gets plain text
        (mail.send_rich if rich and hasattr(mail, "send_rich") else mail.send)(to, subject, body)
    except Exception:
        with db:
            db.execute("DELETE FROM sent WHERE event_id=? AND key=?", (ev["event_id"], key))
        raise  # retried next tick
    return True


def _update(db, g, **fields):
    with db:
        db.execute(f"UPDATE guests SET {', '.join(f'{k}=?' for k in fields)} "
                   "WHERE event_id=? AND guest_id=?", (*fields.values(), g["event_id"], g["guest_id"]))


# ---------- emails ----------

SIGNATURE = "Warm regards,\nBasil & Brass Events"

QUESTIONS = (
    "  1. Will you be attending?\n"
    "  2. Will you be bringing anyone? If so, how many people?\n"
    "  3. Do you, or anyone you bring, have any dietary requirements?"
)
EXAMPLE = 'For example: "Yes, I will attend with my wife. She is vegetarian."'
OPT_OUT = ("If you would prefer not to receive further emails about this event, "
           "please let us know and we will not contact you again.")


def _dear(g):
    return f"Dear {g['name'] or 'Guest'},"


GUEST_SIGNATURE = "Warm regards,\nThe Guest Relations Team\nBasil & Brass Events, Pune"  # guests only; the host's mails keep SIGNATURE


def invite_text(ev, g):
    return (f"{_dear(g)}\n\n"
            f"You are warmly invited to {ev['name']}, hosted by Basil & Brass Events. "
            "We would be delighted to have you with us.\n\n"
            "To help us plan, please reply to this email and let us know:\n\n"
            f"{QUESTIONS}\n\n{EXAMPLE}\n\n"
            f"Please reply by {_when(_close_at(ev))}. "
            "Seating is limited, and replies received after this time cannot be included.\n\n"
            f"{OPT_OUT}\n\n{GUEST_SIGNATURE}")


def reminder_text(ev, g, n):
    intro = (f"This is a gentle reminder about {ev['name']}: we have not yet received your reply, "
             "and we would love to know whether we can count on you.")
    if n >= MAX_REMINDERS:
        intro += " This is our final reminder."
    return (f"{_dear(g)}\n\n{intro}\n\n"
            "It only takes a moment. Please reply to this email and let us know:\n\n"
            f"{QUESTIONS}\n\n{EXAMPLE}\n\n"
            f"Please reply by {_when(_close_at(ev))}, when RSVPs close.\n\n"
            f"{OPT_OUT}\n\n{GUEST_SIGNATURE}")


def clarify_text(ev, g):
    return (f"{_dear(g)}\n\n"
            f"Thank you for getting back to us about {ev['name']}. "
            "We were not able to tell for certain whether you will be attending, and we want to get it right.\n\n"
            "Could you please reply once more with a clear answer to the following:\n\n"
            "  1. Will you be attending? (yes or no)\n"
            "  2. If yes, will you be bringing anyone, and how many people?\n"
            "  3. Do you, or anyone you bring, have any dietary requirements?\n\n"
            f"If we do not receive a clear answer by {_when(_close_at(ev))}, "
            "we will have to record you as not attending.\n\n"
            f"{GUEST_SIGNATURE}")


def thanks_text(ev, g, plus_ones, dietary):
    """The reply to a clear yes: what we recorded and what happens next. It promises no seat."""
    party = 1 + plus_ones
    who = "just you" if plus_ones == 0 else f"you and {plus_ones} {'guest' if plus_ones == 1 else 'guests'}"
    return (f"{_dear(g)}\n\n"
            f"Thank you for your reply regarding {ev['name']}. We have recorded your RSVP as follows:\n\n"
            f"  Attending:  yes\n"
            f"  Party size:  {party} ({who})\n"
            f"  Dietary requirements:  {', '.join(dietary) if dietary else 'none'}\n\n"
            "Seats are allocated in the order replies arrive, with VIP guests first. If the event reaches "
            "capacity we will tell you straight away, so there is nothing more you need to do. "
            "If anything changes, simply reply to this email and we will update your RSVP.\n\n"
            f"{GUEST_SIGNATURE}")


def late_text(ev, g):
    return (f"{_dear(g)}\n\n"
            f"Thank you for getting back to us about {ev['name']}.\n\n"
            f"We are sorry to say that the RSVP window closed at {_when(_close_at(ev))}, and the final headcount "
            "has already been sent to the host, so we were not able to include your reply. "
            "If you would still like to attend, please contact the host directly.\n\n"
            "Thank you for your understanding.\n\n"
            f"{GUEST_SIGNATURE}")


def waitlist_text(ev, g):
    return (f"{_dear(g)}\n\n"
            f"Thank you for your reply regarding {ev['name']}, and for your interest in joining us.\n\n"
            "We are sorry to tell you that the event has now reached full capacity, so you have been "
            "placed on the WAITLIST. Your attendance is not confirmed at this time.\n\n"
            "Should a seat become available, the host will contact you directly. "
            "Thank you for your understanding.\n\n"
            f"{GUEST_SIGNATURE}")


def escalation_text(ev, g):
    return ("Hello,\n\n"
            f"Action needed: VIP guest {g['guest_id']} has not replied to the invitation for {ev['name']}, "
            "and the RSVP window has now closed.\n\n"
            f"  Guest:  {g['name']} ({g['guest_id']})\n"
            f"  Email:  {g['email']}\n"
            f"  Event:  {ev['name']}\n\n"
            "This guest is NOT included in the final headcount. Whether to hold a seat for them is your "
            "decision; you may wish to contact them directly.\n\n"
            f"{SIGNATURE}")


def report(ev, guests):
    """The Final headcount body. guests: rows with final, seats, dietary, vip, in roster order.
    The guest lines come first, exactly as the brief specifies, with the summary below them."""
    lines = [f"{g['guest_id']} | {g['final']} | {g['seats']}" for g in guests]
    diet = Counter(d for g in guests if g["final"] == "ATTENDING" for d in json.loads(g["dietary"]))
    total = sum(g["seats"] for g in guests)
    count = lambda status: sum(1 for g in guests if g["final"] == status)
    out = "\n".join(lines) + f"\n\nTotal headcount (incl. plus-ones): {total}\n"
    out += f"Venue capacity: {ev['capacity']}\n"
    out += (f"Guests: {count('ATTENDING')} attending, {count('DECLINED')} declined, "
            f"{count('WAITLISTED')} waitlisted, {count('NO_REPLY')} no reply\n")
    silent_vips = [g["guest_id"] for g in guests if g["vip"] and g["final"] == "NO_REPLY"]
    if silent_vips:
        out += f"VIPs with no reply (see the separate ESCALATION emails): {', '.join(silent_vips)}\n"
    out += "\nDietary requirements:\n"
    out += "\n".join(f"{k}: {v}" for k, v in sorted(diet.items())) if diet else "None reported"
    out += ("\n\nThis summary was generated automatically when the RSVP window closed. "
            "No message has been sent to the caterer.\n\n" + SIGNATURE + "\n")
    return out


# ---------- the loop ----------

def seat(guests, capacity):
    """{guest_id: (final, seats)}. VIPs first, then reply order; a party is seated whole or waitlisted."""
    out = {}
    for g in guests:
        if g["state"] in ("NEW", "INVITED"):
            out[g["guest_id"]] = ("NO_REPLY", 0)
        elif g["state"] != "WANTS_SEAT":
            out[g["guest_id"]] = ("DECLINED", 0)  # declined, opted out, or still unclear
    left = capacity
    wanting = [g for g in guests if g["state"] == "WANTS_SEAT"]
    for g in sorted(wanting, key=lambda g: (not g["vip"], g["yes_at"], g["pos"])):
        size = 1 + g["plus_ones"]
        if size <= left:  # a smaller party further down may still fit, so keep going
            out[g["guest_id"]], left = ("ATTENDING", size), left - size
        else:
            out[g["guest_id"]] = ("WAITLISTED", 0)
    return out


def _match(db, msg):
    """Which (event, guest) a reply belongs to, or (None, reason)."""
    rows = db.execute("SELECT g.*, e.closed, e.started_at, e.window_min FROM guests g "
                      "JOIN events e USING(event_id) WHERE g.email=?", ((msg["from"] or "").strip().lower(),)).fetchall()
    if not rows:
        return None, "sender is not a guest"
    subject = msg["subject"].lower()
    tagged = [r for r in rows if f"[{r['event_id']}]".lower() in subject]
    pool = tagged or [r for r in rows if not r["closed"]]
    if len(pool) > 1:  # no event tag and the guest is in several open events: the newest is the likeliest
        pool = [max(pool, key=lambda r: (r["started_at"], r["event_id"]))]
    if not pool:
        return None, "cannot tell which event this reply is for"
    return pool[0], None


def handle_reply(db, mail, parse, msg, now):
    if db.execute("SELECT 1 FROM inbox WHERE msg_id=?", (msg["msg_id"],)).fetchone():
        return
    g, note = _match(db, msg)
    parsed = None
    if g is not None and (g["closed"] or msg["at"] >= _close_at(g)):
        note = "arrived after the RSVP window closed"
        if g["state"] in ("NEW", "INVITED", "CLARIFYING", "UNCLEAR") and not g["no_contact"]:
            try:
                p = parse(msg["body"])
            except Exception as e:  # reader down: hold it, read it again next tick
                print(f"late reply from {g['guest_id']} held, reader unavailable: {e}")
                return False
            if p["attending"] != "no" and not p["stop_emails"]:  # a "no" or "stop" needs no answer
                ev = db.execute("SELECT * FROM events WHERE event_id=?", (g["event_id"],)).fetchone()
                _attempt(db, mail, ev, f"{g['guest_id']}:late", g["email"], f"RSVP window closed: {ev['name']}",
                         late_text(ev, g), now, rich=True)
                note += "; the guest was told"
    elif g is not None and msg["at"] < g["started_at"] - 120:
        note = "dated before this event started"  # e.g. an old email from the same address, not a reply
    elif g is not None:
        try:
            parsed = parse(msg["body"])
        except Exception as e:  # reader down (quota, outage): don't judge the reply, retry next tick
            print(f"reply from {g['guest_id']} held, reader unavailable: {e}")
            return False
        note = _apply(db, mail, g, parsed, msg["at"], now)
    keep = g is not None  # the inbox may be someone's personal Gmail: store nothing of unrelated mail
    with db:
        db.execute("INSERT INTO inbox VALUES(?,?,?,?,?,?,?,?,?)",
                   (msg["msg_id"], g and g["event_id"], g and g["guest_id"], msg["at"],
                    msg["from"] if keep else None, msg["subject"] if keep else None,
                    msg["body"][:5000] if keep else None, parsed and json.dumps(parsed), note))


def _apply(db, mail, g, p, at, now):
    no_contact = 1 if p["stop_emails"] or g["no_contact"] else 0
    if p["attending"] == "yes":
        _update(db, g, state="WANTS_SEAT", plus_ones=p["plus_ones"], dietary=json.dumps(p["dietary"]),
                yes_at=g["yes_at"] or at, no_contact=no_contact)
        if not no_contact:
            _thank(db, mail, g, p, now)
        return "attending"
    if p["attending"] == "no":
        _update(db, g, state="DECLINED", plus_ones=0, dietary="[]", yes_at=None, no_contact=1)
        return "declined"
    # unclear
    if g["state"] in ("WANTS_SEAT", "DECLINED"):
        _update(db, g, no_contact=no_contact)  # e.g. "thanks!" after a yes: keep the clear answer
        return "unclear, kept earlier answer"
    if p["stop_emails"]:
        _update(db, g, state="OPTED_OUT", no_contact=1)
        return "asked not to be emailed"
    if g["clarified"] or g["no_contact"]:
        _update(db, g, state="UNCLEAR")
        return "still unclear after clarifying: not attending"
    ev = db.execute("SELECT * FROM events WHERE event_id=?", (g["event_id"],)).fetchone()
    _send(db, mail, ev, f"{g['guest_id']}:clarify", g["email"], f"Please confirm your attendance: {ev['name']}",
          clarify_text(ev, g), now, rich=True)
    _update(db, g, state="CLARIFYING", clarified=1, last_sent=now)
    return "unclear: clarifying email sent"


MAX_THANKS = 3  # per guest: a mail loop (an auto-responder answering every mail) can never run away


def _thank(db, mail, g, p, now):
    """Answer a clear yes. One mail per distinct answer, at most MAX_THANKS per guest, never to a guest who
    declined or asked to be left alone, and a failed send never blocks reading the reply."""
    ev = db.execute("SELECT * FROM events WHERE event_id=?", (g["event_id"],)).fetchone()
    done = db.execute("SELECT COUNT(*) FROM sent WHERE event_id=? AND key LIKE ?",
                      (g["event_id"], f"{g['guest_id']}:thanks:%")).fetchone()[0]
    if done >= MAX_THANKS:
        return
    key = f"{g['guest_id']}:thanks:{p['plus_ones']}:{'|'.join(sorted(p['dietary']))}"
    _attempt(db, mail, ev, key, g["email"], f"Thank you for your reply: {ev['name']}",
             thanks_text(ev, g, p["plus_ones"], p["dietary"]), now, rich=True)


REFUSED_TRIES = 2  # a mail server saying "no such recipient" twice is not going to change its mind


def _refused(e):
    """True when the mail server permanently refused the recipient (5xx), as opposed to an outage or a 4xx."""
    return (isinstance(e, smtplib.SMTPRecipientsRefused) and bool(e.recipients)
            and all(500 <= int(v[0]) < 600 for v in e.recipients.values()))


def _attempt(db, mail, ev, key, to, subject, body, now, rich=False):
    """_send, but a failure is logged and returned (False) instead of stopping everything behind it.
    A guest whose address is permanently refused is dropped after REFUSED_TRIES, so one bad address can
    neither use up every tick nor keep hammering the mail server. Outages are never counted: they retry."""
    try:
        _send(db, mail, ev, key, to, subject, body, now, rich)
        return True
    except Exception as e:
        print(f"[{ev['event_id']}] could not send {key} to {to}: {e!r}")
        if _refused(e) and to != ev["host_email"]:
            k = f"refused:{ev['event_id']}:{to}"
            n = _meta_int(db, k) + 1
            with db:
                db.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(n)))
                if n >= REFUSED_TRIES:
                    db.execute("UPDATE guests SET no_contact=1 WHERE event_id=? AND email=?", (ev["event_id"], to))
                    print(f"[{ev['event_id']}] {to} was refused {n} times: no more attempts")
        return False


def _chase(db, mail, ev, now):
    """Invitations and reminders. One guest's failing address never holds up the others."""
    for g in db.execute("SELECT * FROM guests WHERE event_id=? AND state IN ('NEW','INVITED') "
                        "AND no_contact=0 ORDER BY pos", (ev["event_id"],)).fetchall():
        if g["state"] == "NEW":
            if _attempt(db, mail, ev, f"{g['guest_id']}:invite", g["email"], f"Invitation: {ev['name']}",
                        invite_text(ev, g), now, rich=True):
                _update(db, g, state="INVITED", last_sent=now)
        elif g["reminders"] < MAX_REMINDERS and now >= g["last_sent"] + ev["gap_min"] * 60:
            n = g["reminders"] + 1
            if _attempt(db, mail, ev, f"{g['guest_id']}:reminder{n}", g["email"],
                        f"Reminder: please RSVP for {ev['name']}", reminder_text(ev, g, n), now, rich=True):
                _update(db, g, reminders=n, last_sent=now)


def _meta_int(db, key):
    row = db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
    return int(row[0]) if row else 0


def close_event(db, mail, ev, now):
    """Safe to re-run after a crash or outage: results are recomputed the same way, sends are keyed.
    The host's emails (escalations, final headcount) are retried every tick until they go out.
    A guest's waitlist notice is tried up to GUEST_TRIES times, then given up so it cannot keep
    the event open."""
    eid = ev["event_id"]
    guests = db.execute("SELECT * FROM guests WHERE event_id=? ORDER BY pos", (eid,)).fetchall()
    host_ok = True
    for g in guests:  # straight away, before anything else
        if g["vip"] and g["state"] in ("NEW", "INVITED"):
            host_ok &= _attempt(db, mail, ev, f"host:escalation:{g['guest_id']}", ev["host_email"],
                                f"ESCALATION [{g['guest_id']}]", escalation_text(ev, g), now)
    for gid, (final, seats) in seat(guests, ev["capacity"]).items():
        with db:
            db.execute("UPDATE guests SET final=?, seats=? WHERE event_id=? AND guest_id=?",
                       (final, seats, eid, gid))
    guests = db.execute("SELECT * FROM guests WHERE event_id=? ORDER BY pos", (eid,)).fetchall()
    guest_failed = False
    for g in guests:
        if g["final"] == "WAITLISTED" and not g["no_contact"]:
            guest_failed |= not _attempt(db, mail, ev, f"{g['guest_id']}:waitlist", g["email"],
                                         f"Waitlist update: {ev['name']}", waitlist_text(ev, g), now, rich=True)
    host_ok &= _attempt(db, mail, ev, "host:final", ev["host_email"], "Final headcount", report(ev, guests), now)
    if guest_failed:
        key = f"close_tries:{eid}"
        tries = _meta_int(db, key) + 1
        with db:
            db.execute("INSERT INTO meta VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, str(tries)))
        if tries < GUEST_TRIES:
            host_ok = False  # try the waitlist notices again next tick
    if host_ok:
        with db:
            db.execute("UPDATE events SET closed=1 WHERE event_id=?", (eid,))


def open_events(db):
    return db.execute("SELECT COUNT(*) FROM events WHERE closed=0").fetchone()[0]


LATE_HOURS = 72  # replies that arrive after an event closed are still read (and answered) for this long


def watching(db, now):
    """Events that still need the inbox read: open ones, and ones that closed recently, so that a late
    reply is never left unanswered just because nothing is running any more."""
    return db.execute("SELECT COUNT(*) FROM events WHERE closed=0 OR started_at + window_min * 60 > ?",
                      (now - LATE_HOURS * 3600,)).fetchone()[0]


def take_lease(db, now, seconds):
    """Only one ticking loop at a time (Vercel can start several). True if we got it."""
    with db:
        db.execute("INSERT INTO meta VALUES('lease', '0') ON CONFLICT(k) DO NOTHING")
        cur = db.execute("UPDATE meta SET v=? WHERE k='lease' AND CAST(v AS DOUBLE PRECISION) < ?",
                         (str(now + seconds), now))
    return cur.rowcount == 1


def renew_lease(db, now, seconds):
    with db:
        db.execute("UPDATE meta SET v=? WHERE k='lease'", (str(now + seconds),))


def last_tick_age(db, now):
    """Seconds since any loop last completed a tick (None if never)."""
    row = db.execute("SELECT v FROM meta WHERE k='last_tick'").fetchone()
    return None if not row else now - float(row[0])


def release_lease(db):
    with db:
        db.execute("UPDATE meta SET v='0' WHERE k='lease'")


def tick(db, mail, parse, now):
    if not watching(db, now):
        return  # nothing open and nothing recently closed: don't even log in to the inbox
    key = "last_uid:" + getattr(mail, "mailbox_id", "mailbox")  # a position in one mailbox means nothing in another
    row = db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
    try:
        msgs, last = mail.fetch(int(row[0]) if row else None)
    except Exception as e:  # inbox unreachable: reminders and closing must still happen on time
        print(f"inbox unavailable, replies will be read on a later tick: {e!r}")
        msgs, last = [], None
    held = False
    for msg in sorted(msgs, key=lambda m: m["at"]):
        if handle_reply(db, mail, parse, msg, now) is False:
            held = True
            break  # keep the order: this reply and everything after it are fetched again next tick
    if not held and last is not None:
        with db:
            db.execute("INSERT INTO meta VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, str(last)))
    for ev in db.execute("SELECT * FROM events WHERE closed=0").fetchall():
        try:  # one event's trouble must not stop the others
            if now >= _close_at(ev):
                close_event(db, mail, ev, now)
            else:
                _chase(db, mail, ev, now)
        except Exception as e:
            print(f"[{ev['event_id']}] tick failed, will retry: {e!r}")
    with db:
        db.execute("INSERT INTO meta VALUES('last_tick', ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (str(now),))
