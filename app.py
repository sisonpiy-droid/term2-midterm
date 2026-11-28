"""Upload page + the background RSVP loop. Run: python app.py, open http://localhost:5000"""
import io
import os
import threading
import time

from flask import Flask, render_template_string, request

import engine
import roster


def load_env(path=".env"):
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            k, _, v = line.strip().partition("=")
            if k and not k.startswith("#"):
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


def process_upload(f, db, mail, now):
    """Validate and start an event. On any problem: tell the host, email no guest."""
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
            body = ("Your guest list was not accepted, and no guest has been emailed.\n\n"
                    + "\n".join(f"- {e}" for e in errors) + "\n\nPlease fix the file and upload it again.")
            try:
                mail.send(host, f"[{eid}] Roster problem: nothing was sent", body)
            except Exception:
                errors.append("We could not email the host about this either.")
    return event, errors, warnings


PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width">
<title>Basil & Brass RSVP</title>
<style>body{font:15px system-ui;max-width:900px;margin:24px auto;padding:0 16px;color:#222}
table{border-collapse:collapse;width:100%;margin:8px 0 24px}td,th{border-bottom:1px solid #ddd;
padding:4px 6px;text-align:left}.err{color:#b00020}.ok{color:#0a7a3d}.warn{color:#9a6700}
pre{background:#f5f5f5;padding:12px;white-space:pre-wrap}</style>
<h1>Basil & Brass: guest list upload</h1>
<form method=post enctype=multipart/form-data><input type=file name=roster accept=.xlsx required>
<button>Upload and start RSVPs</button></form>
{% if errors %}<h3 class=err>Not accepted. No guest was emailed.</h3>
<ul class=err>{% for e in errors %}<li>{{ e }}</li>{% endfor %}</ul>{% endif %}
{% if started %}<h3 class=ok>{{ started }} started. Invitations go out within 30 seconds.</h3>{% endif %}
{% for w in warnings %}<p class=warn>{{ w }}</p>{% endfor %}
{% for ev in events %}<h2>{{ ev.event_id }}: {{ ev.name }} {{ "(closed)" if ev.closed else "" }}</h2>
<p>Capacity {{ ev.capacity }} · host {{ ev.host_email }} · reminder every {{ ev.gap_min }} min ·
window {{ ev.window_min }} min</p>
<table><tr><th>ID<th>Name<th>VIP<th>State<th>Plus-ones<th>Dietary<th>Reminders<th>Final</tr>
{% for g in guests[ev.event_id] %}<tr><td>{{ g.guest_id }}<td>{{ g.name }}<td>{{ "VIP" if g.vip else "" }}
<td>{{ g.state }}<td>{{ g.plus_ones }}<td>{{ g.dietary }}<td>{{ g.reminders }}
<td>{{ g.final or "" }} {{ g.seats if g.final else "" }}</tr>{% endfor %}</table>
{% if reports[ev.event_id] %}<pre>{{ reports[ev.event_id] }}</pre>{% endif %}{% endfor %}"""

app = Flask(__name__)
STATE = {}


@app.route("/", methods=["GET", "POST"])
def index():
    db, errors, warnings, started = STATE["db"], [], [], None
    if request.method == "POST":
        f = request.files.get("roster")
        event, errors, warnings = process_upload(io.BytesIO(f.read()), db, STATE["mail"], time.time())
        started = None if errors else event["event_id"]
    events = db.execute("SELECT * FROM events ORDER BY started_at DESC").fetchall()
    guests = {e["event_id"]: db.execute("SELECT * FROM guests WHERE event_id=? ORDER BY pos",
                                        (e["event_id"],)).fetchall() for e in events}
    reports = {e["event_id"]: (db.execute("SELECT body FROM sent WHERE event_id=? AND key='host:final'",
                                          (e["event_id"],)).fetchone() or [None])[0] for e in events}
    return render_template_string(PAGE, errors=errors, warnings=warnings, started=started,
                                  events=events, guests=guests, reports=reports)


if __name__ == "__main__":
    load_env()
    from mail import Gmail
    from parse import parse_reply
    STATE["db"], STATE["mail"] = engine.connect(os.environ.get("DB_PATH", "rsvp.db")), Gmail()
    worker_db = engine.connect(os.environ.get("DB_PATH", "rsvp.db"))
    threading.Thread(target=engine.run, args=(worker_db, STATE["mail"], parse_reply), daemon=True).start()
    app.run(port=int(os.environ.get("PORT", 5000)))
