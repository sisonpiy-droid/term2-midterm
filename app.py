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

from flask import Flask, abort, jsonify, redirect, render_template_string, request, send_file

import engine
import roster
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
        events = [dict(e) for e in conn.execute("SELECT * FROM events ORDER BY started_at DESC LIMIT 20")]
        for e in events:
            e["closes"] = engine._clock(engine._close_at(e))
            e["guests"] = [{**g, "diet": ", ".join(json.loads(g["dietary"]))} for g in conn.execute(
                "SELECT * FROM guests WHERE event_id=? ORDER BY pos", (e["event_id"],))]
            e["sent"] = conn.execute("SELECT * FROM sent WHERE event_id=? ORDER BY at, key",
                                     (e["event_id"],)).fetchall()
            e["report"] = next((s["body"] for s in e["sent"] if s["key"] == "host:final"), None)
            e["inbox"] = conn.execute("SELECT * FROM inbox WHERE event_id=? ORDER BY at",
                                      (e["event_id"],)).fetchall()
            if CFG["demo"]:
                people = [(e["host_email"], "Host")] + [(g["email"], f"{g['guest_id']} {g['name']}")
                                                       for g in e["guests"]]
                e["boxes"] = []
                for a, label in people:
                    box = CFG["mail"].mailbox(a)
                    last = [subj for d, subj, _, _ in box if d == "out"]
                    e["boxes"].append({"addr": a, "label": label, "mail": box, "subject": last[-1] if last else ""})
    return render_template_string(
        PAGE, errors=errors, warnings=warnings, started=started, events=events, demo=CFG["demo"],
        now=engine._clock(clock()), offset=int(CFG["offset"] // 60), clock=engine._clock,
        gemini=bool(os.environ.get("OPENROUTER_API_KEY") or os.environ.get("GEMINI_API_KEY")), sender=os.environ.get("GMAIL_USER")), \
        (400 if errors else 200)


def upload_json(event, errors, warnings):
    if errors:
        return jsonify(ok=False, event_id=(event or {}).get("event_id"), errors=errors,
                       message="Not accepted. No guest was emailed."), 400
    with db() as conn:
        status = event_status(conn, event["event_id"])
    return jsonify(ok=True, event_id=event["event_id"], warnings=warnings, guests=len(status["guests"]),
                   closes_at=status["closes_at"], status_url=f"/api/events/{event['event_id']}",
                   message="Accepted. Invitations are going out."), 201


@app.post("/api/upload")
def api_upload():
    return upload_json(*upload_from_request())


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
    return redirect(f"/#{request.form.get('event_id', '')}")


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
    return redirect("/")


@app.get("/template.xlsx")
def template():
    f = io.BytesIO()
    roster.workbook().save(f)
    f.seek(0)
    return send_file(f, as_attachment=True, download_name="basil_brass_guest_list.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.errorhandler(413)
def too_big(_):
    msg = "That file is too large. The guest list should be an .xlsx under 4 MB."
    return (jsonify(ok=False, errors=[msg]), 413) if wants_json() else (msg, 413)


@app.errorhandler(Exception)
def crashed(e):
    if hasattr(e, "code") and hasattr(e, "description"):  # 404, 405...: Flask's own response
        return e
    traceback.print_exc()
    msg = "Something went wrong on our side. Nothing was lost; please try again."
    return (jsonify(ok=False, errors=[msg]), 500) if wants_json() else (msg, 500)


PAGE = """<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Basil & Brass RSVP</title>
<style>
:root{--bg:#fbfaf7;--fg:#1d1d1b;--muted:#6b6860;--line:#e4e0d6;--card:#fff;--accent:#2f5d50;
--err:#b3261e;--warn:#8a5a00;--ok:#2f6b3a;--chip:#f0ede5}
@media (prefers-color-scheme:dark){:root{--bg:#161614;--fg:#ecebe6;--muted:#a19e95;--line:#33322e;
--card:#1f1f1c;--accent:#8fc1ae;--err:#ff8a80;--warn:#e8b45a;--ok:#8fd19e;--chip:#2a2a26}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}
main{max-width:1040px;margin:0 auto;padding:24px 16px 64px}h1{font-size:24px;margin:0 0 4px}
h2{font-size:19px;margin:0}.muted{color:var(--muted)}a{color:var(--accent)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin:16px 0}
.banner{border-left:4px solid var(--accent)}.err{color:var(--err)}.warn{color:var(--warn)}.ok{color:var(--ok)}
button{background:var(--accent);color:var(--bg);border:0;border-radius:6px;padding:7px 12px;font:inherit;cursor:pointer}
button.ghost{background:transparent;color:var(--accent);border:1px solid var(--accent)}
form.inline{display:inline}.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:14px}
td,th{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left;vertical-align:top;white-space:nowrap}
th{color:var(--muted);font-weight:500}.chip{background:var(--chip);border-radius:99px;padding:1px 8px;font-size:12px}
pre{background:var(--chip);padding:12px;border-radius:8px;white-space:pre-wrap;font-size:13px;margin:8px 0}
details{margin:8px 0}summary{cursor:pointer;color:var(--accent)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:12px}
.box{border:1px solid var(--line);border-radius:8px;padding:10px}.mail{border-top:1px dashed var(--line);padding:6px 0}
.mail b{font-size:13px}textarea{width:100%;min-height:56px;font:inherit;background:var(--bg);color:var(--fg);
border:1px solid var(--line);border-radius:6px;padding:6px}
</style><main>
<h1>Basil & Brass: guest list and headcount</h1>
<p class=muted>Upload one event's roster. Guests are emailed, chased and counted; the host gets the final headcount when the RSVP window closes.</p>

{% if demo %}<div class="card banner"><b>Demo mode.</b> No real email is sent: every guest's inbox is shown
below and you can reply as them. Add <code>GMAIL_USER</code> and <code>GMAIL_APP_PASSWORD</code> to <code>.env</code> for real email.
<div class=row style="margin-top:8px">Clock: <b>{{ now }}</b>{% if offset %} <span class=muted>(skipped ahead {{ offset }} min)</span>{% endif %}
{% for m in [5, 30, 60, 120] %}<form class=inline method=post action=/demo/skip><input type=hidden name=minutes value={{ m }}>
<button class=ghost>+{{ m }} min</button></form>{% endfor %}</div></div>
{% else %}<div class="card banner">Sending real email from <b>{{ sender }}</b>. Replies are read from that inbox every 30 seconds.</div>{% endif %}
{% if not gemini %}<div class="card err">No reply-reader key is set (<code>OPENROUTER_API_KEY</code> or <code>GEMINI_API_KEY</code>), so replies are held unread until one is added.</div>{% endif %}

<div class=card><form method=post enctype=multipart/form-data class=row>
<input type=file name=roster accept=.xlsx required aria-label="Roster file"><button>Upload and start RSVPs</button>
<a href=/template.xlsx>Download the roster template</a></form>
{% if errors %}<h3 class=err>Not accepted. No guest was emailed.</h3>
<ul class=err>{% for e in errors %}<li>{{ e }}</li>{% endfor %}</ul>{% endif %}
{% if started %}<p class=ok><b>{{ started }} started.</b> Invitations have gone out.</p>{% endif %}
{% for w in warnings %}<p class=warn>{{ w }}</p>{% endfor %}</div>

{% for ev in events %}<section class=card id="{{ ev.event_id }}">
<div class=row><h2>{{ ev.event_id }} · {{ ev.name }}</h2>
<span class=chip>{{ "closed" if ev.closed else "RSVPs close " + ev.closes }}</span></div>
<p class=muted>Capacity {{ ev.capacity }} · host {{ ev.host_email }} · reminder after {{ ev.gap_min }} min (max 2) · window {{ ev.window_min }} min</p>
<div class=scroll><table><tr><th>ID<th>Name<th>VIP<th>State<th>Plus-ones<th>Dietary<th>Reminders<th>Final</tr>
{% for g in ev.guests %}<tr><td>{{ g.guest_id }}<td>{{ g.name }}<td>{{ "VIP" if g.vip else "" }}
<td><span class=chip>{{ g.state }}</span>{{ " · no more email" if g.no_contact else "" }}
<td>{{ g.plus_ones if g.state == "WANTS_SEAT" else "" }}<td>{{ g.diet }}
<td>{{ g.reminders }}<td>{{ (g.final ~ " | " ~ g.seats) if g.final else "" }}</tr>{% endfor %}</table></div>
{% if ev.report %}<h3>Final headcount sent to the host</h3><pre>{{ ev.report }}</pre>{% endif %}
<details><summary>Emails sent ({{ ev.sent|length }})</summary><div class=scroll><table>
{% for s in ev.sent %}<tr><td>{{ clock(s.at) }}<td>{{ s.to_addr }}<td>{{ s.subject }}</tr>{% endfor %}</table></div></details>
<details><summary>Replies read ({{ ev.inbox|length }})</summary><div class=scroll><table>
{% for m in ev.inbox %}<tr><td>{{ clock(m.at) }}<td>{{ m.guest_id }}<td style="white-space:normal">{{ m.body[:200] }}<td>{{ m.note }}</tr>{% endfor %}</table></div></details>
{% if demo %}<details {{ "" if ev.closed else "open" }}><summary>Inboxes (demo)</summary><div class=grid>
{% for b in ev.boxes %}<div class=box><b>{{ b.label }}</b><div class=muted style="font-size:12px">{{ b.addr }}</div>
{% for d, subj, body, at in b.mail %}<div class=mail><b>{{ "Replied: " if d == "in" else "" }}{{ subj }}</b>
<span class=muted style="font-size:12px"> {{ clock(at) }}</span>
<details><summary>Read</summary><pre>{{ body }}</pre></details></div>{% endfor %}
{% if b.label != "Host" and b.mail and not ev.closed %}<form method=post action=/demo/reply>
<input type=hidden name=addr value="{{ b.addr }}"><input type=hidden name=event_id value="{{ ev.event_id }}">
<input type=hidden name=subject value="{{ b.subject }}">
<textarea name=body placeholder="Reply as this guest, e.g. 'will bring my wife, she is vegan'"></textarea>
<button>Send reply</button></form>{% endif %}</div>{% endfor %}</div></details>{% endif %}
</section>{% endfor %}
</main></html>"""


if __name__ == "__main__":
    configure_from_env()
    threading.Thread(target=loop, daemon=True).start()
    print(f"{'DEMO mode (no real email)' if CFG['demo'] else 'Gmail mode'}, database "
          f"{CFG['db_path'].split('@')[-1]}: http://localhost:{os.environ.get('PORT', 5000)}")
    app.run(port=int(os.environ.get("PORT", 5000)), threaded=True)
