"""Upload page + the background RSVP loop. Run: python app.py, open http://localhost:5000

With GMAIL_USER/GMAIL_APP_PASSWORD in .env it sends real email. Without them it runs in demo
mode: nothing leaves the laptop, every guest's inbox is on the page, you reply as any guest and
can skip the clock ahead to see reminders and the final headcount.
"""
import io
import json
import os
import threading
import time
import traceback
from contextlib import closing

from flask import Flask, abort, redirect, render_template_string, request, send_file

import engine
import roster
from mail import DemoMail, Gmail
from parse import parse_reply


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


app = Flask(__name__)
CFG = {"offset": 0.0}  # db_path, mail, parse, demo; offset = demo clock skip in seconds
LOCK = threading.Lock()  # one tick or upload at a time


def clock():
    return time.time() + CFG["offset"]


def db():
    return closing(engine.connect(CFG["db_path"]))


def tick():
    with LOCK, db() as conn:
        engine.tick(conn, CFG["mail"], CFG["parse"], clock())


def loop(every):
    while True:
        try:
            tick()
        except Exception:
            traceback.print_exc()  # e.g. Gmail down: every send is keyed, the next tick picks up
        time.sleep(every)


def configure(demo, db_path, mail, parse=parse_reply):
    CFG.update(demo=demo, db_path=db_path, mail=mail, parse=parse, offset=0.0)


@app.route("/", methods=["GET", "POST"])
def index():
    errors, warnings, started = [], [], None
    if request.method == "POST":
        f = request.files.get("roster")
        if not f or not f.filename:
            errors = ["Choose an .xlsx file first."]
        else:
            with LOCK, db() as conn:
                event, errors, warnings = process_upload(io.BytesIO(f.read()), conn, CFG["mail"], clock())
            if not errors:
                started = event["event_id"]
                tick()  # invitations go out now, not in 30 s
    with db() as conn:
        events = [dict(e) for e in conn.execute("SELECT * FROM events ORDER BY started_at DESC")]
        for e in events:
            e["closes"] = engine._clock(engine._close_at(e))
            e["guests"] = [{**g, "diet": ", ".join(json.loads(g["dietary"]))} for g in conn.execute(
                "SELECT * FROM guests WHERE event_id=? ORDER BY pos", (e["event_id"],))]
            e["sent"] = conn.execute("SELECT * FROM sent WHERE event_id=? ORDER BY at, rowid",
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
        gemini=bool(os.environ.get("GEMINI_API_KEY")), sender=os.environ.get("GMAIL_USER"))


@app.post("/demo/reply")
def demo_reply():
    if not CFG["demo"]:
        abort(404)
    body = request.form.get("body", "").strip()
    if body:
        CFG["mail"].reply(request.form["addr"], "Re: " + request.form["subject"], body)
        tick()
    return redirect(f"/#{request.form['event_id']}")


@app.post("/demo/skip")
def demo_skip():
    if not CFG["demo"]:
        abort(404)
    step = 60 * min(max(int(request.form.get("minutes", 5)), 1), 240)
    # ponytail: jumps in 1-minute steps so reminders land on time; fine for <=240 min
    for _ in range(step // 60):
        CFG["offset"] += 60
        tick()
    return redirect("/")


@app.get("/template.xlsx")
def template():
    wb = roster.workbook(
        [["G001", "Asha Rao", "asha@example.com", "Yes"], ["G002", "Vikram Shah", "vikram@example.com", "No"]],
        ["EV-01", "Client dinner, Koregaon Park", 80, "host@example.com", 30, 120])
    f = io.BytesIO()
    wb.save(f)
    f.seek(0)
    return send_file(f, as_attachment=True, download_name="roster_template.xlsx")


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
{% if not gemini %}<div class="card err">GEMINI_API_KEY is not set, so every reply will count as unclear. Add it to <code>.env</code>.</div>{% endif %}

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
    here = os.path.dirname(os.path.abspath(__file__))
    load_env(os.path.join(here, ".env"))
    demo = not (os.environ.get("GMAIL_USER") and os.environ.get("GMAIL_APP_PASSWORD"))
    path = os.environ.get("DB_PATH", os.path.join(here, "demo.db" if demo else "rsvp.db"))
    configure(demo, path, DemoMail(path, clock) if demo else Gmail())
    threading.Thread(target=loop, args=(3 if demo else 30,), daemon=True).start()
    print(f"{'DEMO mode (no real email)' if demo else 'Gmail mode'}: http://localhost:{os.environ.get('PORT', 5000)}")
    app.run(port=int(os.environ.get("PORT", 5000)), threaded=True)
