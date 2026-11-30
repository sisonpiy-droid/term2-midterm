"""Upload page, JSON API and the RSVP loop. Same code locally and on Vercel.

Local:  python app.py -> http://localhost:5000 (a background thread ticks every 20 s)
Vercel: Flask app `app`; /api/tick keeps ticking for ~4 minutes, then calls itself again, for as
        long as any event is open. Uploads and page views start it; a schedule restarts it.

With GMAIL_USER/GMAIL_APP_PASSWORD it sends real email. Without them it runs in demo mode:
nothing leaves the server, every inbox is on the page, and the clock can be skipped ahead.
"""
import io
import json
import os
import threading
import time
import traceback
import urllib.request
from contextlib import closing

from flask import Flask, abort, jsonify, redirect, render_template, request, send_file, url_for

import engine
import roster
import docs
import views
from mail import DemoMail, Gmail
from parse import parse_reply, providers

HERE = os.path.dirname(os.path.abspath(__file__))
ON_VERCEL = bool(os.environ.get("VERCEL"))
EVERY = 20         # seconds between ticks
LOOP_BUDGET = 240  # seconds one /api/tick invocation keeps ticking (Vercel Hobby limit is 300)
LEASE = 120        # a running loop renews this every tick; a dead one stops blocking after this long
MAX_UPLOAD = 4 * 1024 * 1024  # Vercel rejects request bodies over 4.5 MB


def load_env(path=os.path.join(HERE, ".env")):
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            k, _, v = line.strip().partition("=")
            if k and not k.startswith("#"):
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


def process_upload(f, db, mail, now, filename=""):
    """Validate and start an event. On any problem: tell the host, email no guest."""
    ext = os.path.splitext(filename or "")[1].lower()
    if ext and ext not in (".xlsx", ".xlsm"):
        return None, [f"Please upload the Excel template as an .xlsx file (got a {ext} file)."], []
    event, guests, errors, warnings = roster.load(f)
    if not errors:
        try:
            engine.start_event(db, event, guests, now)
        except ValueError as e:
            errors.append(str(e))
    if errors:
        host = ((event or {}).get("host_email") or "").lower()
        if roster.EMAIL.match(host):
            eid = (event or {}).get("event_id") or "NO-EVENT-ID"
            problems = "\n".join(f"  - {e}" for e in errors)
            body = (f"Hello,\n\nWe could not start RSVP collection for {eid}, because the guest list "
                    f"has the following problems:\n\n{problems}\n\n"
                    "No invitations have been sent to any guest. Please correct the file and upload it again.\n\n"
                    "Warm regards,\nBasil & Brass Events")
            try:
                mail.send(host, f"[{eid}] Roster problem: nothing was sent", body)
            except Exception:
                traceback.print_exc()
                errors.append("We could not email the host about this either.")
    return event, errors, warnings


app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD
CFG = {"offset": 0.0}  # db_path, mail, parse, demo; offset = demo clock skip in seconds
LOCK = threading.Lock()  # one tick or upload at a time within this process
WAKE = threading.Event()  # local mode: wake the background loop now


def configure(demo, db_path, mail, parse=parse_reply):
    CFG.update(demo=demo, db_path=db_path, mail=mail, parse=parse, offset=0.0)


def configure_from_env():
    load_env()
    demo = not (os.environ.get("GMAIL_USER") and os.environ.get("GMAIL_APP_PASSWORD"))
    url = (os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
           or os.path.join("/tmp" if ON_VERCEL else HERE, "demo.db" if demo else "rsvp.db"))
    configure(demo, url, DemoMail(lambda: engine.connect(url), clock) if demo else Gmail())


@app.before_request
def _setup():
    if "db_path" not in CFG:
        configure_from_env()


def clock():
    return time.time() + CFG["offset"]


def db():
    return closing(engine.connect(CFG["db_path"]))


def tick():
    with LOCK, db() as conn:
        engine.tick(conn, CFG["mail"], CFG["parse"], clock())


def loop():
    """Local mode only."""
    while True:
        try:
            tick()
        except Exception:
            traceback.print_exc()  # e.g. Gmail down: every send is keyed, the next tick picks up
        WAKE.wait(3 if CFG["demo"] else EVERY)
        WAKE.clear()


def kick(base):
    """Vercel: start /api/tick in its own invocation and don't wait for it to finish."""
    try:
        urllib.request.urlopen(base.rstrip("/") + "/api/tick", timeout=3)
    except Exception:
        pass  # a timeout is expected: the loop is now running on its own


def wake():
    if ON_VERCEL:
        kick(request.url_root)
    else:
        WAKE.set()


def wants_json():
    return (request.path.startswith("/api/") or request.args.get("format") == "json"
            or request.accept_mimetypes.best == "application/json")


def event_status(conn, eid):
    ev = conn.execute("SELECT * FROM events WHERE event_id=?", (eid,)).fetchone()
    if not ev:
        return None
    guests = conn.execute("SELECT * FROM guests WHERE event_id=? ORDER BY pos", (eid,)).fetchall()
    sent = conn.execute("SELECT * FROM sent WHERE event_id=? ORDER BY at, key", (eid,)).fetchall()
    return {
        "event_id": eid, "name": ev["name"], "capacity": ev["capacity"], "host_email": ev["host_email"],
        "status": "closed" if ev["closed"] else "collecting",
        "closes_at": engine._clock(engine._close_at(ev)),
        "guests": [{"guest_id": g["guest_id"], "name": g["name"], "vip": bool(g["vip"]), "state": g["state"],
                    "plus_ones": g["plus_ones"], "dietary": json.loads(g["dietary"]),
                    "reminders": g["reminders"], "final": g["final"], "seats": g["seats"]} for g in guests],
        "final_headcount": next((s["body"] for s in sent if s["key"] == "host:final"), None),
        "emails_sent": [{"to": s["to_addr"], "subject": s["subject"]} for s in sent],
    }


def upload_from_request():
    f = next(iter(request.files.values()), None)
    data, name = (f.read(), f.filename) if f else (request.get_data(), "")
    if not data:
        return None, ["No file received. Upload the guest list as an .xlsx file."], []
    with LOCK, db() as conn:
        event, errors, warnings = process_upload(io.BytesIO(data), conn, CFG["mail"], clock(), name)
    if not errors:
        if CFG["demo"]:
            tick()  # demo inboxes fill at once
        else:
            wake()  # invitations go out from the loop
    return event, errors, warnings


STALE = 60  # seconds without a completed tick before a status check steps in


def refresh():
    """Called when someone views an event. Normally a no-op: the loop is ticking. If the loop has
    gone quiet (a dropped hand-over, a crashed run), run a tick right here, so a due email or a
    result never waits on it, and restart the background loop."""
    try:
        with db() as conn:
            age = engine.last_tick_age(conn, clock())
            if not engine.open_events(conn) or (age is not None and age < STALE):
                return
            if not engine.take_lease(conn, clock(), STALE + 30):
                return  # a loop holds the lease and is working
        try:
            tick()
        finally:
            with db() as conn:
                engine.release_lease(conn)
        if ON_VERCEL:
            kick(request.url_root)
    except Exception:
        traceback.print_exc()  # a status page must never fail because of this


def common():
    """What every page's header and demo banner need."""
    return dict(demo=CFG["demo"], now=engine._clock(clock()), offset=int(CFG["offset"] // 60))


def page_error(code, title, message):
    try:
        return render_template("error.html", title=title, message=message, **common()), code
    except Exception:  # never let the error page itself be the thing that fails
        traceback.print_exc()
        return f"{title}. {message}", code


@app.route("/", methods=["GET", "POST"])
def index():
    errors, warnings, started = [], [], None
    if request.method == "POST":
        event, errors, warnings = upload_from_request()
        started = None if errors else event["event_id"]
        if wants_json():
            return upload_json(event, errors, warnings)
    else:
        refresh()
    with db() as conn:
        now = clock()
        events = [views.event_view(conn, e, now, light=True) for e in conn.execute(
            "SELECT * FROM events ORDER BY started_at DESC LIMIT 20").fetchall()]
    return render_template("index.html", errors=errors, warnings=warnings, started=started,
                           events=events, **common()), (400 if errors else 200)


@app.get("/events/<path:eid>")
def event_page(eid):
    refresh()
    with db() as conn:
        e = conn.execute("SELECT * FROM events WHERE event_id=?", (eid,)).fetchone()
        if not e:
            return page_error(404, "We could not find that event",
                              "Check the event ID, or upload a guest list to start a new one.")
        view = views.event_view(conn, e, clock())
    if CFG["demo"]:  # demo mode: every inbox is on the page
        people = [(view["host"], "Host")] + [(g["email"], f"{g['id']} {g['name']}") for g in view["guests"]]
        view["boxes"] = []
        for addr, label in people:
            box = CFG["mail"].mailbox(addr)
            sent = [subj for d, subj, _, _ in box if d == "out"]
            view["boxes"].append({"addr": addr, "label": label, "mail": box, "subject": sent[-1] if sent else ""})
    return render_template("event.html", ev=view, **common())


def upload_json(event, errors, warnings):
    if errors:
        return jsonify(ok=False, event_id=(event or {}).get("event_id"), errors=errors,
                       message="Not accepted. No guest was emailed."), 400
    with db() as conn:
        status = event_status(conn, event["event_id"])
    return jsonify(ok=True, event_id=event["event_id"], warnings=warnings, guests=len(status["guests"]),
                   closes_at=status["closes_at"], status_url=f"/api/events/{event['event_id']}",
                   page_url=url_for("event_page", eid=event["event_id"]),
                   message="Accepted. Invitations are going out."), 201


@app.post("/api/upload")
@app.post("/upload")  # the same endpoint under the other names a test script might try
@app.post("/api/events")
@app.post("/api/rsvp")
@app.post("/api/roster")
def api_upload():
    return upload_json(*upload_from_request())


@app.get("/api/events")
def api_events():
    refresh()
    with db() as conn:
        ids = [r["event_id"] for r in conn.execute("SELECT event_id FROM events ORDER BY started_at DESC LIMIT 50")]
        return jsonify(ok=True, events=[event_status(conn, i) for i in ids])


@app.get("/api/events/<eid>/headcount")
def api_headcount(eid):
    """Just the Final headcount email body, as plain text. 404 while the window is still open."""
    refresh()
    with db() as conn:
        status = event_status(conn, eid)
    if not status or not status["final_headcount"]:
        return jsonify(ok=False, error="No final headcount yet." if status else f"No event {eid}."), 404
    return status["final_headcount"], 200, {"Content-Type": "text/plain; charset=utf-8"}


@app.get("/api/events/<eid>")
def api_event(eid):
    refresh()
    with db() as conn:
        status = event_status(conn, eid)
    return (jsonify(status), 200) if status else (jsonify(ok=False, error=f"No event {eid}."), 404)


@app.get("/api/health")
def health():
    """For monitoring and for a quick 'is it really working' check. Booleans only: no secrets."""
    try:
        with db() as conn:
            age = engine.last_tick_age(conn, clock())
            open_events = engine.open_events(conn)
    except Exception:
        traceback.print_exc()
        return jsonify(ok=False, error="database unreachable"), 503
    return jsonify(ok=True, mode="demo" if CFG["demo"] else "email", open_events=open_events,
                   seconds_since_last_tick=None if age is None else round(age),
                   reply_reader_configured=bool(providers()))


@app.route("/api/tick", methods=["GET", "POST"])
def api_tick():
    """Tick for up to LOOP_BUDGET seconds, then hand over to a fresh invocation if work remains."""
    start = time.time()
    with db() as conn:
        if not engine.open_events(conn):
            return jsonify(ok=True, ticks=0, note="no open events")
        if not engine.take_lease(conn, start, LEASE):
            return jsonify(ok=True, ticks=0, note="a loop is already running")
    ticks, more = 0, True
    try:
        while more and time.time() - start < LOOP_BUDGET:
            try:
                tick()
            except Exception:
                traceback.print_exc()
            ticks += 1
            with db() as conn:
                more = bool(engine.open_events(conn))
                engine.renew_lease(conn, time.time(), LEASE)  # a dead loop frees its slot within LEASE seconds
            if more:
                time.sleep(EVERY)
    finally:
        with db() as conn:
            engine.release_lease(conn)
    if more and ON_VERCEL:
        kick(request.url_root)
    return jsonify(ok=True, ticks=ticks, open_events=more)


@app.post("/demo/reply")
def demo_reply():
    if not CFG["demo"]:
        abort(404)
    body = request.form.get("body", "").strip()
    if body:
        CFG["mail"].reply(request.form["addr"], "Re: " + request.form.get("subject", ""), body)
        tick()
    eid = request.form.get("event_id", "")
    return redirect(url_for("event_page", eid=eid) if eid else url_for("index"))


@app.post("/demo/skip")
def demo_skip():
    if not CFG["demo"]:
        abort(404)
    try:
        minutes = min(max(int(request.form.get("minutes", 5)), 1), 240)
    except ValueError:
        minutes = 5
    for _ in range(minutes):  # 1-minute steps so reminders land on time
        CFG["offset"] += 60
        tick()
    nxt = request.form.get("next", "")
    return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("index"))


@app.get("/template.xlsx")
def template():
    f = io.BytesIO()
    roster.workbook().save(f)
    f.seek(0)
    return send_file(f, as_attachment=True, download_name="basil_brass_guest_list.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/sample.xlsx")
def sample():
    return send_file(os.path.join(os.path.dirname(os.path.abspath(__file__)), "sample_roster.xlsx"),
                     as_attachment=True, download_name="sample_guest_list.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api")
def api_index():
    return jsonify(docs.SPEC)


@app.get("/docs")
def docs_page():
    return render_template("docs.html", spec=docs.SPEC, **common())


@app.get("/llms.txt")
def llms():
    return docs.as_text(), 200, {"Content-Type": "text/plain; charset=utf-8"}


@app.errorhandler(404)
def not_found(_):
    if wants_json():
        return jsonify(ok=False, errors=["That address does not exist."]), 404
    return page_error(404, "Page not found", "That page does not exist. The home page has everything you need.")


@app.errorhandler(413)
def too_big(_):
    msg = "That file is too large. The guest list should be an .xlsx under 4 MB."
    if wants_json():
        return jsonify(ok=False, errors=[msg]), 413
    return page_error(413, "That file is too large", msg)


@app.errorhandler(Exception)
def crashed(e):
    if hasattr(e, "code") and hasattr(e, "description"):  # 405 and friends: Flask's own response
        return e
    traceback.print_exc()
    msg = "Something went wrong on our side. Nothing was lost; please try again."
    if wants_json():
        return jsonify(ok=False, errors=[msg]), 500
    return page_error(500, "Something went wrong", msg)


if __name__ == "__main__":
    configure_from_env()
    app.jinja_env.auto_reload = True  # local runs pick up template edits
    threading.Thread(target=loop, daemon=True).start()
    print(f"{'DEMO mode (no real email)' if CFG['demo'] else 'Gmail mode'}, database "
          f"{CFG['db_path'].split('@')[-1]}: http://localhost:{os.environ.get('PORT', 5000)}")
    app.run(port=int(os.environ.get("PORT", 5000)), threaded=True)
