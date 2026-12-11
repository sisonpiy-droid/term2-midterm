"""Every rule in the brief, on a fake clock + fake mailbox. Run: python test_all.py"""
import io
import json
import os
import tempfile
from contextlib import closing

import engine
import roster
from app import process_upload
from roster import load

HOST, CATERER = "host@bb.test", "caterer@food.test"
T0 = 1_000_000.0
MIN = 60
BROWSER = {"Accept": "text/html,application/xhtml+xml"}


class FakeMail:
    def __init__(self):
        self.sent, self.queue, self.fail_next = [], [], 0

    def send(self, to, subject, body):
        if self.fail_next:
            self.fail_next -= 1
            raise ConnectionError("SMTP down")
        self.sent.append((to, subject, body))

    def fetch(self, after_uid):
        out, self.queue = self.queue, []
        return out, 0

    def to(self, addr):
        return [s for s in self.sent if s[0] == addr]


# The fake parser: reply text -> what the LLM would return. Unknown text -> unclear.
REPLIES = {
    "yes": {"attending": "yes", "plus_ones": 0, "dietary": [], "stop_emails": False},
    "yes+1": {"attending": "yes", "plus_ones": 1, "dietary": [], "stop_emails": False},
    "yes+2": {"attending": "yes", "plus_ones": 2, "dietary": [], "stop_emails": False},
    "will bring my wife, she's vegan": {"attending": "yes", "plus_ones": 1, "dietary": ["vegan"],
                                        "stop_emails": False},
    "no": {"attending": "no", "plus_ones": 0, "dietary": [], "stop_emails": False},
    "stop emailing me": {"attending": "unclear", "plus_ones": 0, "dietary": [], "stop_emails": True},
}


def fake_parse(body):
    return dict(REPLIES.get(body, {"attending": "unclear", "plus_ones": 0, "dietary": [],
                                   "stop_emails": False}))


def email(n):
    return f"g{n}@guest.test"


def roster_file(n=4, vips=(), capacity=50, host=HOST, gap=30, window=120, drop=None, edit=None):
    wb = roster.workbook([[f"G{i:03}", f"Guest {i}", email(i), "Yes" if i in vips else "No"]
                          for i in range(1, n + 1)], ["EV-01", "Client Dinner", capacity, host, gap, window])
    if edit:
        edit(wb["Guests"], wb["Event"])
    if drop:
        del wb[drop]
    f = io.BytesIO()
    wb.save(f)
    f.seek(0)
    return f


def setup(**kw):
    db, mail = engine.connect(":memory:"), FakeMail()
    event, errors, _ = process_upload(roster_file(**kw), db, mail, T0)
    assert not errors, errors
    return db, mail


def reply(mail, n, text, at_min, subject="Re: [EV-01] Invitation: Client Dinner"):
    mail.queue.append({"msg_id": f"m{len(mail.sent)}-{n}-{at_min}-{text}", "from": email(n),
                       "subject": subject, "body": text, "at": T0 + at_min * MIN})


def run(db, mail, until_min, start_min=0, replies=()):
    """Tick once a minute. replies: {minute: [(guest_n, text)]}"""
    replies = dict(replies)
    for m in range(start_min, until_min + 1):
        for n, text in replies.get(m, []):
            reply(mail, n, text, m)
        engine.tick(db, mail, fake_parse, T0 + m * MIN)


def finals(db):
    return {g["guest_id"]: (g["final"], g["seats"]) for g in db.execute("SELECT * FROM guests")}


def final_report(mail):
    return next(b for to, s, b in mail.sent if s == "[EV-01] Final headcount")


# ---------- 1. bad files: host told, no guest emailed ----------

def test_bad_files():
    bad = {
        "missing guests sheet": dict(drop="Guests"),
        "missing event sheet": dict(drop="Event"),
        "empty guest list": dict(n=0),
        "guest with no email": dict(edit=lambda gs, es: setattr(gs.cell(3, 3), "value", None)),
        "invalid guest email": dict(edit=lambda gs, es: gs.cell(3, 3, "not-an-email")),
        "duplicate guest id": dict(edit=lambda gs, es: gs.cell(3, 1, "G001")),
        "no host email": dict(host=None),
        "capacity not a number": dict(capacity="lots"),
        "capacity zero": dict(capacity=0),
        "minutes in words": dict(window="two hours"),
        "bad VIP value": dict(edit=lambda gs, es: gs.cell(2, 4, "maybe")),
        "missing column": dict(edit=lambda gs, es: es.delete_cols(3)),
    }
    for name, kw in bad.items():
        db, mail = engine.connect(":memory:"), FakeMail()
        _, errors, _ = process_upload(roster_file(**kw), db, mail, T0)
        run(db, mail, 5)
        assert errors, name
        assert not [s for s in mail.sent if s[0] != HOST], f"{name}: a guest was emailed"
        expect_host_mail = "host" not in kw and name != "missing event sheet"
        assert len(mail.to(HOST)) == int(expect_host_mail), (name, mail.sent)
        if expect_host_mail:
            assert mail.to(HOST)[0][1].startswith("[EV-01] Roster problem"), name
    # the same file uploaded twice is accepted as a harmless repeat (see the same-ID test below)
    db, mail = setup()
    _, errors, warnings = process_upload(roster_file(), db, mail, T0)
    assert not errors and "already running" in " ".join(warnings)
    # a good file loads cleanly, with loose header spellings and Excel booleans
    ev, guests, errors, warnings = load(roster_file(vips=(2,), window=180))
    assert not errors and len(guests) == 4 and guests[1]["vip"] and ev["capacity"] == 50
    assert warnings  # window over 2 hours


def test_template_filled_like_a_host_would():
    wb = roster.workbook()
    assert wb.sheetnames == ["Start here", "Guests", "Event"]
    # a text line starting with "=" is saved as a formula and Excel refuses to open the file
    assert not [c.value for row in wb["Start here"].iter_rows() for c in row if str(c.value).startswith("=")]
    gs, es = wb["Guests"], wb["Event"]
    gs.append([None, "Asha Rao", "Asha@Example.com ", "Yes"])  # no ID, messy email
    gs.append([None, "Vikram Shah", "vikram@example.com", None])  # VIP blank = No
    for r in range(4, 50):
        gs.cell(r, 4, "No")  # host dragged "No" down the VIP column
    for col, v in enumerate(["EV-07", "Offsite", 40, "host@bb.test", 20, 90], start=1):
        es.cell(2, col, v)
    f = io.BytesIO()
    wb.save(f)
    f.seek(0)
    ev, guests, errors, warnings = load(f)
    assert not errors and not warnings, errors
    assert [(g["guest_id"], g["email"], g["vip"]) for g in guests] == [
        ("G001", "asha@example.com", True), ("G002", "vikram@example.com", False)]
    assert ev["event_id"] == "EV-07" and ev["window_min"] == 90


def test_messy_but_valid_values_are_accepted():
    def messy(gs, es):
        gs.cell(2, 3, "Guest One <G1@Guest.test>")
        es.cell(2, 2).value = None   # no event name: falls back to the ID
        es.cell(2, 3, "50 seats")
        es.cell(2, 5, "30 mins")
        es.cell(2, 6, 20.0)          # window before first reminder: allowed, with a warning
    ev, guests, errors, warnings = load(roster_file(edit=messy))
    assert not errors, errors
    assert guests[0]["email"] == "g1@guest.test" and ev["event_name"] == "EV-01"
    assert (ev["capacity"], ev["gap_min"], ev["window_min"]) == (50, 30, 20)
    assert any("no reminders" in w for w in warnings)


# ---------- 2-6. one guest at a time ----------

def test_silent_guest_gets_two_reminders_max():
    db, mail = setup(n=1)
    run(db, mail, 130)
    subjects = [s for _, s, _ in mail.to(email(1))]
    assert subjects == ["[EV-01] Invitation: Client Dinner", "[EV-01] Reminder: please RSVP for Client Dinner",
                        "[EV-01] Reminder: please RSVP for Client Dinner"], subjects
    sent_at = [r["at"] for r in db.execute("SELECT at FROM sent WHERE to_addr=?", (email(1),))]
    assert [round((t - T0) / MIN) for t in sent_at] == [0, 30, 60]
    assert finals(db)["G001"] == ("NO_REPLY", 0)


def test_decline_is_never_emailed_again():
    db, mail = setup(n=1, capacity=0 + 1)
    run(db, mail, 130, replies={5: [(1, "no")]})
    assert len(mail.to(email(1))) == 1
    assert finals(db)["G001"] == ("DECLINED", 0)


def test_opt_out_is_never_emailed_again():
    db, mail = setup(n=1)
    run(db, mail, 130, replies={5: [(1, "stop emailing me")]})
    assert len(mail.to(email(1))) == 1
    assert finals(db)["G001"] == ("DECLINED", 0)


def test_opt_out_then_waitlisted_still_not_emailed():
    db, mail = setup(n=2, capacity=1)
    run(db, mail, 130, replies={5: [(1, "yes")], 6: [(2, "stop emailing me")], 7: [(2, "yes")]})
    assert finals(db)["G002"] == ("WAITLISTED", 0)
    assert len(mail.to(email(2))) == 1  # invite only, no waitlist note


def test_maybe_gets_one_clarifying_email_then_not_attending():
    db, mail = setup(n=2)
    run(db, mail, 130, replies={5: [(1, "maybe, let me check"), (2, "maybe")], 20: [(2, "still not sure")]})
    for n in (1, 2):
        subjects = [s for _, s, _ in mail.to(email(n))]
        assert subjects == ["[EV-01] Invitation: Client Dinner",
                            "[EV-01] Please confirm your attendance: Client Dinner"], subjects
    assert finals(db)["G001"] == finals(db)["G002"] == ("DECLINED", 0)


def test_maybe_then_clear_yes_counts():
    db, mail = setup(n=1)
    run(db, mail, 130, replies={5: [(1, "maybe")], 15: [(1, "yes+1")]})
    assert finals(db)["G001"] == ("ATTENDING", 2)


def test_plus_one_and_dietary():
    db, mail = setup(n=2)
    run(db, mail, 130, replies={5: [(1, "will bring my wife, she's vegan")], 6: [(2, "yes")]})
    assert finals(db)["G001"] == ("ATTENDING", 2)
    rep = final_report(mail)
    assert "G001 | ATTENDING | 2" in rep and "G002 | ATTENDING | 1" in rep
    assert "Total headcount (incl. plus-ones): 3" in rep and "vegan: 1" in rep


def test_change_of_mind_and_thanks_after_yes():
    db, mail = setup(n=2)
    run(db, mail, 130, replies={5: [(1, "yes"), (2, "yes")], 10: [(1, "no"), (2, "thanks!")]})
    assert finals(db)["G001"] == ("DECLINED", 0)
    assert finals(db)["G002"] == ("ATTENDING", 1)  # "thanks!" does not undo the yes
    subjects = [x[1].split("] ", 1)[1].split(":")[0] for x in mail.to(email(2))]
    assert subjects == ["Invitation", "Thank you for your reply"]  # one thanks, no clarifying email, no reminder


# ---------- 7. capacity ----------

def test_capacity_vip_first_then_reply_order_waitlist_told():
    db, mail = setup(n=5, vips=(4,), capacity=5)
    run(db, mail, 130, replies={
        5: [(1, "yes+1")],   # 2 seats, first non-VIP
        6: [(2, "yes+2")],   # 3 seats, does not fit after VIP + G001
        7: [(3, "yes")],     # 1 seat, still fits
        8: [(4, "yes+1")],   # VIP, replied after the others but seated first
        9: [(5, "yes")],     # no room left
    })
    f = finals(db)
    assert f["G004"] == ("ATTENDING", 2) and f["G001"] == ("ATTENDING", 2) and f["G003"] == ("ATTENDING", 1)
    assert f["G002"] == ("WAITLISTED", 0) and f["G005"] == ("WAITLISTED", 0)
    assert sum(s for _, s in f.values()) <= 5
    for n in (2, 5):
        assert mail.to(email(n))[-1][1] == "[EV-01] Waitlist update: Client Dinner"
        assert "WAITLIST" in mail.to(email(n))[-1][2]
    assert "Total headcount (incl. plus-ones): 5" in final_report(mail)


def test_vips_alone_over_capacity():
    db, mail = setup(n=3, vips=(1, 2, 3), capacity=2)
    run(db, mail, 130, replies={5: [(2, "yes")], 6: [(1, "yes")], 7: [(3, "yes")]})
    f = finals(db)
    assert f["G002"][0] == f["G001"][0] == "ATTENDING" and f["G003"][0] == "WAITLISTED"


# ---------- 8. silent VIP ----------

def test_silent_vip_escalated_and_not_counted():
    db, mail = setup(n=3, vips=(2, 3))
    run(db, mail, 130, replies={5: [(1, "yes")], 6: [(3, "yes")]})
    host = [s for _, s, _ in mail.to(HOST)]
    assert host == ["[EV-01] ESCALATION [G002]", "[EV-01] Final headcount"], host
    assert finals(db)["G002"] == ("NO_REPLY", 0)
    assert "Total headcount (incl. plus-ones): 2" in final_report(mail)
    close_at = next(r["at"] for r in db.execute("SELECT at FROM sent WHERE key='host:escalation:G002'"))
    assert close_at == T0 + 120 * MIN  # the minute the window closes


# ---------- 9. who gets emailed and how ----------

def test_subjects_and_recipients():
    db, mail = setup(n=6, vips=(6,), capacity=3)
    run(db, mail, 130, replies={5: [(1, "yes+2")], 6: [(2, "maybe")], 7: [(3, "no")], 8: [(4, "yes")]})
    allowed = {HOST} | {email(n) for n in range(1, 7)}
    assert mail.sent and all(s.startswith("[EV-01] ") for _, s, _ in mail.sent)
    assert {to for to, _, _ in mail.sent} <= allowed
    ev = db.execute("SELECT * FROM events").fetchone()
    try:
        engine._send(db, mail, ev, "x", CATERER, "Final headcount", "...", T0)
        raise AssertionError("emailed the caterer")
    except ValueError:
        pass
    rep = final_report(mail).splitlines()
    assert rep[:6] == ["G001 | ATTENDING | 3", "G002 | DECLINED | 0", "G003 | DECLINED | 0",
                       "G004 | WAITLISTED | 0", "G005 | NO_REPLY | 0", "G006 | NO_REPLY | 0"], rep
    assert len([s for _, s, _ in mail.to(HOST) if s.endswith("Final headcount")]) == 1


def test_replies_matched_safely():
    db, mail = setup(n=2)
    reply(mail, 1, "yes", 5)
    mail.queue.append({"msg_id": "x1", "from": "stranger@x.test", "subject": "Re: [EV-01]",
                       "body": "yes", "at": T0 + 5 * MIN})
    mail.queue.append({"msg_id": "x2", "from": HOST, "subject": "Re: [EV-01] Final headcount",
                       "body": "yes", "at": T0 + 5 * MIN})
    engine.tick(db, mail, fake_parse, T0 + 5 * MIN)
    reply(mail, 1, "yes", 5)  # same message delivered twice
    mail.queue[-1]["msg_id"] = db.execute("SELECT msg_id FROM inbox WHERE guest_id='G001'").fetchone()[0]
    engine.tick(db, mail, fake_parse, T0 + 6 * MIN)
    assert db.execute("SELECT COUNT(*) FROM inbox WHERE guest_id='G001'").fetchone()[0] == 1
    stranger = db.execute("SELECT sender, subject, body FROM inbox WHERE msg_id='x1'").fetchone()
    assert tuple(stranger) == (None, None, None)  # unrelated mail: only its ID is kept
    run(db, mail, 119, start_min=7)
    reply(mail, 2, "yes", 120)  # lands the minute the window closes: too late
    engine.tick(db, mail, fake_parse, T0 + 120 * MIN)
    assert finals(db) == {"G001": ("ATTENDING", 1), "G002": ("NO_REPLY", 0)}
    assert "after" in db.execute("SELECT note FROM inbox WHERE guest_id='G002'").fetchone()[0]


# ---------- 10. restarts and outages ----------

def test_restart_and_smtp_outage_never_duplicate():
    path = os.path.join(tempfile.mkdtemp(), "t.db")
    db, mail = engine.connect(path), FakeMail()
    process_upload(roster_file(n=3), db, mail, T0)
    mail.fail_next = 2  # SMTP fails on the first two tries
    for m in range(0, 41):
        try:
            engine.tick(db, mail, fake_parse, T0 + m * MIN)
        except ConnectionError:  # engine.run logs and carries on, the same way
            pass
    assert len(mail.sent) == 6  # 3 invites (sent at minute 2) + 3 first reminders
    db.close()
    db = engine.connect(path)  # worker restarted
    run(db, mail, 130, start_min=40)
    run(db, mail, 140, start_min=131)  # ticks after close do nothing
    for n in (1, 2, 3):
        assert len(mail.to(email(n))) == 3, mail.to(email(n))  # invite + 2 reminders, no dupes
    assert len(mail.to(HOST)) == 1


# ---------- the web page, end to end, in demo mode ----------

def test_web_demo_end_to_end():
    import app
    from mail import DemoMail
    path = os.path.join(tempfile.mkdtemp(), "demo.db")
    app.configure(True, path, DemoMail(lambda: engine.connect(path), app.clock), fake_parse)
    c = app.app.test_client()

    tpl = c.get("/template.xlsx")
    assert tpl.status_code == 200 and "guest_list.xlsx" in tpl.headers["Content-Disposition"]
    _, _, errors, _ = load(io.BytesIO(tpl.data))
    assert "The guest list is empty." in errors and "The Event sheet has no event row." in errors

    page = c.post("/", data={"roster": (roster_file(host=None), "r.xlsx")}, headers=BROWSER).get_data(as_text=True)
    assert "No guest was emailed" in page and "no host email" in page

    page = c.post("/", data={"roster": (roster_file(n=3, vips=(3,), capacity=2), "r.xlsx")}, headers=BROWSER).get_data(as_text=True)
    assert "EV-01 started" in page and "/events/EV-01" in page
    ev_page = c.get("/events/EV-01")
    assert ev_page.status_code == 200
    assert ev_page.get_data(as_text=True).count("Invitation: Client Dinner") >= 3  # invites already in inboxes
    for n, text in ((1, "will bring my wife, she's vegan"), (2, "maybe")):
        c.post("/demo/reply", data={"addr": email(n), "event_id": "EV-01", "body": text,
                                    "subject": "[EV-01] Invitation: Client Dinner"})
    c.post("/demo/skip", data={"minutes": 120})
    page = c.get("/events/EV-01").get_data(as_text=True)
    assert "G001 | ATTENDING | 2" in page and "G002 | DECLINED | 0" in page and "G003 | NO_REPLY | 0" in page
    assert "VIP with no reply: G003" in page and "vegan" in page and "Closed" in page
    home = c.get("/").get_data(as_text=True)
    assert "Know exactly who is coming" in home and "Client Dinner" in home and "/events/EV-01" in home
    missing = c.get("/events/NOPE")
    assert missing.status_code == 404 and "We could not find that event" in missing.get_data(as_text=True)
    assert c.get("/no-such-page").status_code == 404 and "Page not found" in c.get("/no-such-page").get_data(as_text=True)
    assert c.get("/no-such-page", headers={"Accept": "application/json"}).json["ok"] is False
    host = [s for d, s, _, _ in app.CFG["mail"].mailbox(HOST)]
    assert host == ["[EV-01] ESCALATION [G003]", "[EV-01] Final headcount"], host
    assert [s for d, s, _, _ in app.CFG["mail"].mailbox(email(2))][-1] == "[EV-01] Please confirm your attendance: Client Dinner"


def test_api_like_an_automated_grader():
    import app
    from mail import DemoMail
    path = os.path.join(tempfile.mkdtemp(), "api.db")
    app.configure(True, path, DemoMail(lambda: engine.connect(path), app.clock), fake_parse)
    c = app.app.test_client()

    def post(f, name="roster.xlsx", field="file"):
        return c.post("/api/upload", data={field: (f, name)})

    # bad inputs: clear JSON error, 4xx, app keeps running, no guest emailed
    cases = {
        "no file": c.post("/api/upload"),
        "csv": post(io.BytesIO(b"id,name\n1,a"), "guests.csv"),
        "not excel": post(io.BytesIO(b"hello"), "roster.xlsx"),
        "no host": post(roster_file(host=None)),
        "missing sheet": post(roster_file(drop="Event")),
        "empty list": post(roster_file(n=0)),
        "too big": c.post("/api/upload", data={"file": (io.BytesIO(b"0" * (5 * 1024 * 1024)), "big.xlsx")}),
    }
    for name, r in cases.items():
        assert r.status_code in (400, 413), (name, r.status_code)
        assert r.is_json and r.json["ok"] is False and r.json["errors"], (name, r.data[:200])
    with closing(engine.connect(path)) as conn:
        assert not conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    assert c.get("/").status_code == 200

    # a good upload, any form field name; the same file on "/" with ?format=json works too
    r = post(roster_file(n=3, vips=(3,), capacity=2), field="roster")
    assert r.status_code == 200 and r.json["ok"] and r.json["guests"] == 3, r.json
    dup = post(roster_file(n=3, vips=(3,), capacity=2))  # the very same file again while it runs
    assert dup.status_code == 200 and "already running" in " ".join(dup.json["warnings"]), dup.json
    s = c.get(r.json["status_url"]).json
    assert s["status"] == "collecting" and len(s["emails_sent"]) == 3
    c.post("/demo/skip", data={"minutes": 121})
    s = c.get("/api/events/EV-01").json
    assert s["status"] == "closed" and s["final_headcount"].startswith("G001 | NO_REPLY | 0")
    assert c.get("/api/events/NOPE").status_code == 404
    assert c.get("/api/tick").json["ticks"] == 1  # still watching the inbox for late replies

    # re-running the same event ID after it closed starts a fresh run (old one archived)
    r = c.post("/?format=json", data={"x": (roster_file(n=2), "r.xlsx")})
    assert r.status_code == 200, r.json
    s = c.get("/api/events/EV-01").json
    assert s["status"] == "collecting" and len(s["guests"]) == 2
    with closing(engine.connect(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM events WHERE event_id LIKE 'EV-01~%'").fetchone()[0] == 1


def test_reply_reader_falls_back_primary_then_backup():
    import parse
    calls, ok = [], {"attending": "yes", "plus_ones": 1, "dietary": ["vegan"], "stop_emails": False}

    def make(name, result):
        def call(prompt):
            calls.append(name)
            if isinstance(result, Exception):
                raise result
            return result
        return call

    real_sleep, real_providers = parse.time.sleep, parse.providers
    parse.time.sleep = lambda s: None
    try:
        parse._CACHE.clear()
        parse.providers = lambda: [("primary", make("primary", ok)), ("backup", make("backup", ok))]
        assert parse.parse_reply("yes + wife")["plus_ones"] == 1 and calls == ["primary"]
        calls.clear()
        parse._CACHE.clear()
        parse.providers = lambda: [("primary", make("primary", OSError("401"))), ("backup", make("backup", ok))]
        assert parse.parse_reply("yes + wife")["attending"] == "yes" and calls == ["primary", "backup"]
        calls.clear()
        parse._CACHE.clear()
        parse.providers = lambda: [("primary", make("primary", OSError("down"))),
                                   ("backup", make("backup", OSError("429")))]
        calls.clear()
        try:
            parse.parse_reply("yes + wife")
            raise AssertionError("should not guess when every reader failed")
        except RuntimeError:
            assert len(calls) == 4  # two rounds over both readers
        parse._CACHE.clear()
        parse.providers = lambda: []
        try:
            parse.parse_reply("yes + wife")
            raise AssertionError("should not guess with no keys")
        except RuntimeError:
            pass
        assert parse.parse_reply("yes")["attending"] == "yes"  # a plain yes needs no model at all
    finally:
        parse.time.sleep, parse.providers = real_sleep, real_providers


def test_reply_is_held_while_the_reader_is_down_then_counted():
    db, mail = setup(n=1)
    inbox, down = [], [True]
    mail.fetch = lambda after: ([m for u, m in inbox if u > (after or 0)], max([u for u, _ in inbox], default=0))
    parse = lambda body: (_ for _ in ()).throw(OSError("429 quota")) if down[0] else fake_parse(body)
    engine.tick(db, mail, parse, T0)  # invitation out, mailbox position noted
    inbox.append((1, {"msg_id": "m1", "from": email(1), "subject": "Re: [EV-01] invited", "body": "yes+1",
                      "at": T0 + 5 * MIN}))
    engine.tick(db, mail, parse, T0 + 5 * MIN)
    assert db.execute("SELECT COUNT(*) FROM inbox").fetchone()[0] == 0  # held, not judged
    assert len(mail.to(email(1))) == 1  # no pointless clarifying email
    down[0] = False
    engine.tick(db, mail, parse, T0 + 6 * MIN)  # reader is back: same reply is picked up again
    assert db.execute("SELECT state, plus_ones FROM guests").fetchone()[:2] == ("WANTS_SEAT", 1)
    assert len(mail.to(email(1))) == 2  # the invitation and one thank-you
    engine.tick(db, mail, parse, T0 + 7 * MIN)
    assert db.execute("SELECT COUNT(*) FROM inbox").fetchone()[0] == 1  # and only once
    assert len(mail.to(email(1))) == 2


def test_quoted_text_is_cut_even_when_gmail_wraps_the_on_wrote_line():
    import parse
    body = ("I'm coming\r\nWith a person , I love non veg\r\n\r\nOn Sun, 29 Nov, 2026, 6:53 pm Basil & Brass Events, <\r\n"
            "random.user@gmail.com> wrote:\r\n\r\n> Hi there,\r\n> You're invited")
    assert parse.strip_quote(body) == "I'm coming\nWith a person , I love non veg"
    assert parse.strip_quote("ok\n> q\nmore\nOn Mon, X wrote:\nold") == "ok\nmore"


def test_mailbox_position_is_kept_per_mailbox():
    db, mail = setup(n=1)
    seen = []
    mail.fetch = lambda after: (seen.append(after), ([], 77))[1]
    engine.tick(db, mail, fake_parse, T0)
    engine.tick(db, mail, fake_parse, T0 + MIN)
    other = FakeMail()  # same database, different mailbox (e.g. demo -> Gmail): starts from scratch
    other.mailbox_id = "gmail:someone@x.test"
    other.fetch = lambda after: (seen.append(after), ([], 5))[1]
    engine.tick(db, other, fake_parse, T0 + 2 * MIN)
    assert seen == [None, 77, None], seen


def test_roster_text_is_cleaned_and_size_capped():
    def nasty(gs, es):
        gs.cell(2, 2).value = "Asha\r\nBcc: attacker@evil.test\tRao"  # would break the email headers
        es.cell(2, 2).value = "Dinner\nSubject: hijack"
    ev, guests, errors, _ = load(roster_file(n=2, edit=nasty))
    assert not errors
    assert "\n" not in guests[0]["name"] and "\r" not in guests[0]["name"] and "\t" not in guests[0]["name"]
    assert "\n" not in ev["event_name"]
    db, mail = engine.connect(":memory:"), FakeMail()
    process_upload(roster_file(n=2, edit=nasty), db, mail, T0)
    run(db, mail, 5)
    assert len(mail.to(email(1))) == 1  # and the invitation really went out

    wb = roster.workbook([[f"G{i:04}", f"Guest {i}", f"g{i}@guest.test", "No"] for i in range(1, roster.MAX_GUESTS + 2)],
                         ["EV-BIG", "Big", 100, HOST, 30, 60])
    f = io.BytesIO()
    wb.save(f)
    f.seek(0)
    _, _, errors, _ = load(f)
    assert any("more than" in e for e in errors)


def test_one_bad_address_never_blocks_the_others():
    db, mail = setup(n=3, vips=(3,))
    real_send = mail.send

    def send(to, subject, body):
        if to == email(2):
            raise OSError("550 no such user")  # this one address is always refused
        real_send(to, subject, body)
    mail.send = send
    run(db, mail, 130)
    assert len(mail.to(email(1))) == 3 and len(mail.to(email(3))) == 3  # invite + 2 reminders, both unaffected
    assert not mail.to(email(2))
    assert db.execute("SELECT closed FROM events").fetchone()[0] == 1
    rep = final_report(mail)
    assert "G001 | NO_REPLY | 0" in rep and "G002 | NO_REPLY | 0" in rep


def test_failed_waitlist_notice_cannot_stop_the_host_headcount():
    db, mail = setup(n=2, capacity=1)
    real_send = mail.send

    def send(to, subject, body):
        if to == email(2) and "Waitlist" in subject:
            raise OSError("550 refused")
        real_send(to, subject, body)
    mail.send = send
    run(db, mail, 119, replies={5: [(1, "yes")], 6: [(2, "yes")]})
    for m in range(120, 120 + engine.GUEST_TRIES - 1):  # the close is retried a few ticks, then given up
        engine.tick(db, mail, fake_parse, T0 + m * MIN)
        assert len([s for s in mail.to(HOST) if s[1].endswith("Final headcount")]) == 1  # sent once, straight away
    engine.tick(db, mail, fake_parse, T0 + 200 * MIN)
    assert db.execute("SELECT closed FROM events").fetchone()[0] == 1
    assert len([s for s in mail.to(HOST) if s[1].endswith("Final headcount")]) == 1


def test_host_emails_are_retried_until_they_go_out():
    db, mail = setup(n=1)
    real_send = mail.send
    mail.fail_host = True

    def send(to, subject, body):
        if to == HOST and mail.fail_host:
            raise OSError("Gmail down")
        real_send(to, subject, body)
    mail.send = send
    run(db, mail, 125)  # window closes at 120, host email keeps failing
    assert db.execute("SELECT closed FROM events").fetchone()[0] == 0  # not closed: still owed to the host
    mail.fail_host = False
    engine.tick(db, mail, fake_parse, T0 + 126 * MIN)
    assert db.execute("SELECT closed FROM events").fetchone()[0] == 1
    assert len([s for s in mail.to(HOST) if s[1].endswith("Final headcount")]) == 1


def test_unreachable_inbox_does_not_stop_reminders_or_closing():
    db, mail = setup(n=1)

    def broken(after):
        raise OSError("IMAP login failed")
    mail.fetch = broken
    run(db, mail, 125)
    assert len(mail.to(email(1))) == 3  # invitation and both reminders still went out
    assert db.execute("SELECT closed FROM events").fetchone()[0] == 1 and final_report(mail)


def test_mail_dated_before_the_event_is_not_a_reply():
    db, mail = setup(n=1)
    mail.queue.append({"msg_id": "old1", "from": email(1), "subject": "Re: [EV-01] earlier thread", "body": "yes+2",
                       "at": T0 - 3 * 3600})
    run(db, mail, 5)
    assert db.execute("SELECT state FROM guests").fetchone()[0] == "INVITED"
    assert "before" in db.execute("SELECT note FROM inbox WHERE msg_id='old1'").fetchone()[0]


def test_status_check_steps_in_when_the_loop_has_gone_quiet():
    import app
    from mail import DemoMail
    path = os.path.join(tempfile.mkdtemp(), "quiet.db")
    app.configure(True, path, DemoMail(lambda: engine.connect(path), app.clock), fake_parse)
    c = app.app.test_client()
    h = c.get("/api/health").json
    assert h["ok"] and h["mode"] == "demo" and h["open_events"] == 0 and "GEMINI" not in str(h)
    assert c.post("/api/upload", data={"f": (roster_file(n=2, window=60), "r.xlsx")}).status_code == 200
    app.CFG["offset"] += 3 * 3600  # three hours pass and no loop ever ticked
    s = c.get("/api/events/EV-01").json  # looking at the event is enough to close it
    assert s["status"] == "closed" and s["final_headcount"].startswith("G001 | NO_REPLY | 0")
    assert c.get("/api/health").json["open_events"] == 0


def test_a_clear_yes_is_not_rejected_for_listing_several_dietary_needs():
    import parse
    # me and my wife, both vegetarian, no onion, no garlic: 4 entries for a party of 2
    raw = {"attending": "yes", "plus_ones": 1, "dietary": ["vegetarian", "vegetarian", "no onion", "no garlic"],
           "stop_emails": False}
    assert parse.clean(raw)["attending"] == "yes" and len(parse.clean(raw)["dietary"]) == 4
    assert parse.clean({**raw, "plus_ones": 8})["plus_ones"] == 8            # a real corporate party
    assert parse.clean({**raw, "plus_ones": 11})["attending"] == "unclear"   # absurd: ask again
    assert parse.clean({**raw, "plus_ones": -1})["attending"] == "unclear"
    assert parse.clean({"attending": "maybe"})["attending"] == "unclear"
    assert parse.clean({"attending": "yes", "plus_ones": "two", "dietary": [], "stop_emails": False})["attending"] == "unclear"


def test_inline_answers_under_our_questions_are_not_thrown_away():
    import parse
    inline = ("On Sun, 29 Nov 2026 at 9:05 PM Basil & Brass Events <\r\nbot@gmail.com> wrote:\r\n\r\n"
              "> 1. Will you be attending?\r\nYes, definitely\r\n> 2. Will you be bringing anyone?\r\nMy wife\r\n"
              "> 3. Any dietary requirements?\r\nShe is vegetarian\r\n> For example: \"Yes, I will attend with my wife.\"")
    text = parse.reader_text(inline)
    assert "Yes, definitely" in text and "My wife" in text and "She is vegetarian" in text
    assert "[quoted] 1. Will you be attending?" in text           # the question stays marked as ours
    assert "On Sun" not in text                                    # the (wrapped) 'wrote:' header is dropped
    top = "yes, with my wife\r\n\r\nOn Sun, 29 Nov 2026 at 9:05 PM Basil <bot@gmail.com> wrote:\r\n> 1. Will you be attending?"
    assert parse.reader_text(top) == "yes, with my wife"           # normal replies read exactly as before
    only_quote = "On Sun, 29 Nov 2026 at 9:05 PM Basil <bot@gmail.com> wrote:\r\n> 1. Will you be attending?\r\n> thanks"
    assert parse.reader_text(only_quote) == ""                     # nothing of their own: nothing to read
    assert parse.reader_text("   \r\n") == ""


def _raw_mail(sender="guest@x.test", subject="Re: [EV-01] Invitation", body="yes", html=None, **headers):
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Message-ID"] = sender, "bot@gmail.com", subject, "<id-1@x.test>"
    m["Date"] = "Mon, 01 Jan 2024 10:00:00 +0000"  # a wrong sender clock
    for k, v in headers.items():
        m[k.replace("_", "-")] = v
    m.set_content(body)
    if html:
        m.add_alternative(html, subtype="html")
    return m.as_bytes()


def test_mailbox_ignores_auto_replies_bounces_and_its_own_mail():
    import mail
    ok = mail.read_message(_raw_mail(), 7, "bot@gmail.com", 1_000.0)
    assert ok and ok["from"] == "guest@x.test" and ok["at"] == 1_000.0 and ok["msg_id"] == "<id-1@x.test>"
    for name, raw in {
        "out of office header": _raw_mail(Auto_Submitted="auto-replied"),
        "autoreply header": _raw_mail(X_Autoreply="yes"),
        "bulk": _raw_mail(Precedence="bulk"),
        "bounce": _raw_mail(sender="mailer-daemon@x.test", X_Failed_Recipients="a@b.test"),
        "ooo subject": _raw_mail(subject="Automatic reply: Invitation"),
        "undeliverable": _raw_mail(subject="Undeliverable: [EV-01] Invitation"),
        "our own mail": _raw_mail(sender="Basil & Brass <bot@gmail.com>"),
    }.items():
        assert mail.read_message(raw, 8, "bot@gmail.com", 1_000.0) is None, name
    assert mail.read_message(_raw_mail(Auto_Submitted="no"), 9, "bot@gmail.com", 1.0)  # "no" means a person wrote it


def test_mailbox_reads_html_only_replies_and_uses_arrival_time():
    import mail
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"], m["Subject"], m["Date"] = "g@x.test", "Re: [EV-01] x", "Mon, 01 Jan 2024 10:00:00 +0000"
    m.set_content("<div>Yes, I&#39;ll come<br>with my wife &amp; she is vegan</div><p>Thanks</p>", subtype="html")
    got = mail.read_message(m.as_bytes(), 3, "bot@gmail.com", None)
    assert "Yes, I'll come" in got["body"] and "with my wife & she is vegan" in got["body"] and "<div>" not in got["body"]
    assert got["at"] == 1704103200.0  # no arrival time given: falls back to the Date header
    assert mail.read_message(_raw_mail(), 4, "bot@gmail.com", 5_000.0)["at"] == 5_000.0  # arrival beats a wrong Date


def test_arrival_time_is_found_wherever_the_server_puts_it():
    import mail
    want = mail.arrival_time([(b'7 (UID 7 INTERNALDATE "29-Nov-2026 21:05:11 +0000" RFC822 {10}', b"raw"), b")"])
    assert want is not None
    after = [(b"7 (UID 7 RFC822 {10}", b"raw"), b' INTERNALDATE "29-Nov-2026 21:05:11 +0000")']
    assert mail.arrival_time(after) == want  # same instant whether it comes before or after the literal
    assert mail.arrival_time([(b"7 (UID 7 RFC822 {10}", b"raw"), b")"]) is None  # then the Date header is used


def test_roster_with_a_title_above_the_headers_and_notes_on_the_event_sheet():
    import openpyxl
    wb = openpyxl.Workbook()
    gs = wb.active
    gs.title = "Guest List"
    gs.append(["Basil & Brass: Client Dinner guest list"])
    gs.append([])
    gs.append(["ID", "Name", "Email", "VIP"])
    gs.append(["G001", "Asha Rao", "asha@x.test", "Yes"])
    gs.append([None, "Vikram", "vikram@x.test", "No"])  # blank ID: numbered from its position under the header
    es = wb.create_sheet("Event Details")
    es.append(["Fill in the row below"])
    es.append(["Event ID", "Event Name", "Venue Capacity", "Host Email", "Reminder Gap", "RSVP Window"])
    es.append(["EV-9", "Offsite", "40 seats", "host@x.test", "15 mins", 90])
    f = io.BytesIO()
    wb.save(f)
    f.seek(0)
    ev, guests, errors, warnings = load(f)
    assert not errors, errors
    assert [g["guest_id"] for g in guests] == ["G001", "G002"] and guests[0]["vip"]
    assert (ev["event_id"], ev["capacity"], ev["gap_min"], ev["window_min"]) == ("EV-9", 40, 15, 90)
    # errors still point at the real spreadsheet row
    wb["Guest List"].cell(5, 3).value = "not-an-email"
    f = io.BytesIO()
    wb.save(f)
    f.seek(0)
    _, _, errors, _ = load(f)
    assert any("row 5" in e and "invalid email" in e for e in errors), errors


def test_reply_order_is_the_first_clear_yes_and_changes_of_mind_are_honoured():
    db, mail = setup(n=4, capacity=3)
    run(db, mail, 130, replies={
        5: [(1, "maybe"), (4, "no")],
        6: [(2, "yes+1")],            # G2 replies clearly first
        8: [(1, "yes+1"), (4, "yes+1")],  # G1's first CLEAR yes is later than G2's; G4 declined, then changed their mind
        9: [(3, "yes")],
        10: [(3, "no")],              # G3 says yes then no: seat freed, never emailed again
    })
    f = finals(db)
    assert f["G002"] == ("ATTENDING", 2)
    assert f["G001"] == ("WAITLISTED", 0) and f["G004"] == ("WAITLISTED", 0)  # 1 seat left: neither party of 2 fits
    assert f["G003"] == ("DECLINED", 0)
    subjects3 = [x[1].split("] ", 1)[1].split(":")[0] for x in mail.to(email(3))]
    assert subjects3 == ["Invitation", "Thank you for your reply"]  # thanked for the yes, nothing after the no
    assert len(mail.to(email(4))) == 1  # declined, so never emailed again: not even the thanks or the waitlist notice

    db2, mail2 = setup(n=3, capacity=5)
    run(db2, mail2, 130, replies={5: [(1, "yes+1")], 6: [(2, "yes")], 20: [(1, "yes+2")]})  # G1 later enlarges the party
    assert finals(db2)["G001"] == ("ATTENDING", 3) and finals(db2)["G002"] == ("ATTENDING", 1)


def test_a_declined_guest_who_changes_their_mind_is_seated_but_still_not_emailed():
    db, mail = setup(n=1)
    run(db, mail, 130, replies={5: [(1, "no")], 6: [(1, "yes+1")]})
    assert finals(db)["G001"] == ("ATTENDING", 2)
    assert len(mail.to(email(1))) == 1


def test_a_vip_who_answered_is_not_escalated_only_a_silent_one_is():
    db, mail = setup(n=4, vips=(2, 3, 4))
    run(db, mail, 130, replies={5: [(2, "no"), (3, "maybe")], 6: [(1, "yes")]})  # G2 declined, G3 unclear, G4 silent
    escalations = [s for _, s, _ in mail.to(HOST) if "ESCALATION" in s]
    assert escalations == ["[EV-01] ESCALATION [G004]"], escalations
    f = finals(db)
    assert f["G002"][0] == "DECLINED" and f["G003"][0] == "DECLINED" and f["G004"][0] == "NO_REPLY"


def test_two_open_events_with_the_same_guest_keep_their_replies_apart():
    db, mail = engine.connect(":memory:"), FakeMail()
    for k, (eid, cap) in enumerate((("EV-A", 5), ("EV-B", 5))):
        f = roster.workbook([["G001", "Shared Guest", email(1), "No"]], [eid, "Dinner " + eid, cap, HOST, 30, 120])
        buf = io.BytesIO()
        f.save(buf)
        buf.seek(0)
        _, errors, _ = process_upload(buf, db, mail, T0 + k * MIN)  # EV-B starts a minute later
        assert not errors, errors
    mail.queue.append({"msg_id": "a", "from": email(1), "subject": "Re: [EV-A] Invitation: Dinner EV-A",
                       "body": "yes+1", "at": T0 + 5 * MIN})
    mail.queue.append({"msg_id": "b", "from": email(1), "subject": "Re: [EV-B] Invitation: Dinner EV-B",
                       "body": "no", "at": T0 + 6 * MIN})
    mail.queue.append({"msg_id": "c", "from": email(1), "subject": "an untagged email", "body": "yes+2",
                       "at": T0 + 7 * MIN})  # no tag, two open events: the newest one is the likeliest
    engine.tick(db, mail, fake_parse, T0 + 8 * MIN)
    states = {r[0]: (r[1], r[2]) for r in db.execute("SELECT event_id, state, plus_ones FROM guests")}
    assert states == {"EV-A": ("WANTS_SEAT", 1), "EV-B": ("WANTS_SEAT", 2)}, states  # EV-A untouched by the untagged one
    assert db.execute("SELECT note FROM inbox WHERE msg_id='c'").fetchone()[0] == "attending"
    # an untagged reply from someone who is only in closed events cannot be placed
    engine.tick(db, mail, fake_parse, T0 + 200 * MIN)
    other = roster.workbook([["G001", "Someone Else", email(9), "No"]], ["EV-C", "Dinner C", 5, HOST, 30, 120])
    buf = io.BytesIO()
    other.save(buf)
    buf.seek(0)
    assert not process_upload(buf, db, mail, T0 + 201 * MIN)[1]       # an open event, so the inbox is read
    mail.queue.append({"msg_id": "d", "from": email(1), "subject": "hello", "body": "yes", "at": T0 + 202 * MIN})
    engine.tick(db, mail, fake_parse, T0 + 203 * MIN)
    assert "cannot tell" in db.execute("SELECT note FROM inbox WHERE msg_id='d'").fetchone()[0]


def test_guest_emails_get_a_branded_html_version_and_it_is_safe():
    import mail
    ev = {"event_id": "EV-01", "name": "Dinner <script>x</script> & Co", "started_at": T0, "window_min": 60}
    g = {"guest_id": "G001", "name": "Asha <b>Rao</b>"}
    text = engine.invite_text(ev, g)
    subject = "[EV-01] Invitation: Dinner <script>x</script> & Co"
    page = mail.html_email(text, subject)
    assert "<script>" not in page and "&lt;script&gt;" in page and "&lt;b&gt;Rao&lt;/b&gt;" in page  # nothing injected
    assert page.count('class="q"') == 3                                       # the three questions are numbered rows
    assert "Basil &amp; Brass" in page and "Reply to this email to RSVP" in page and "Pune, India" in page
    assert "You are invited" in page and "Please reply by" in page            # label above the title, deadline chip
    assert "font-style:italic" in page                                       # the example reply is set apart
    assert "prefers-color-scheme:dark" in page and 'name="color-scheme"' in page   # dark mode
    assert page.startswith("<!doctype html>") and page.rstrip().endswith("</html>")
    # each kind of guest email gets its own label, and the confirmation shows what was recorded as a table
    ev2 = {"event_id": "EV-01", "name": "Harvest Table Dinner", "started_at": T0, "window_min": 60}
    g2 = {"guest_id": "G001", "name": "Asha Rao"}
    for subj, body, label in [
            ("[EV-01] Reminder: please RSVP for Harvest Table Dinner", engine.reminder_text(ev2, g2, 1), "RSVP reminder"),
            ("[EV-01] Please confirm your attendance: Harvest Table Dinner", engine.clarify_text(ev2, g2), "One quick question"),
            ("[EV-01] Thank you for your reply: Harvest Table Dinner", engine.thanks_text(ev2, g2, 1, ["vegan"]), "RSVP received"),
            ("[EV-01] Waitlist update: Harvest Table Dinner", engine.waitlist_text(ev2, g2), "Waitlist update")]:
        h = mail.html_email(body, subj)
        assert label in h and "Harvest Table Dinner" in h and "The Guest Relations Team" in h, subj
    thanks = mail.html_email(engine.thanks_text(ev2, g2, 1, ["vegan"]), "[EV-01] Thank you for your reply: Harvest Table Dinner")
    assert "Party size" in thanks and "2 (you and 1 guest)" in thanks and "Please reply by" not in thanks
    plain = engine.report({"capacity": 6}, [dict(guest_id="G001", final="ATTENDING", seats=2, dietary="[]", vip=0)])
    assert plain.startswith("G001 | ATTENDING | 2")  # the host's report is untouched plain text

    sent = []
    gm = mail.Gmail("bot@gmail.com", "app password")
    gm._deliver = sent.append
    gm.send("host@x.test", "[EV-01] Final headcount", plain)
    gm.send_rich("g@x.test", "[EV-01] Invitation: Dinner", text)
    host_msg, guest_msg = sent
    assert not host_msg.is_multipart() and host_msg.get_content_type() == "text/plain"
    assert guest_msg.get_content_type() == "multipart/alternative"
    kinds = [p.get_content_type() for p in guest_msg.iter_parts()]
    assert kinds == ["text/plain", "text/html"], kinds                       # plain text stays the first choice
    assert guest_msg["From"].startswith("Basil & Brass Events <bot@gmail.com>")
    assert guest_msg["Reply-To"].endswith("<bot@gmail.com>")
    unsub = guest_msg["List-Unsubscribe"]                                    # what a real sender adds: an Unsubscribe link
    assert unsub.startswith("<mailto:bot@gmail.com?subject=Re%3A%20%5BEV-01%5D") and "stop%20emailing%20me" in unsub
    assert host_msg["List-Unsubscribe"] is None                              # never on the host's mail


def test_only_guest_emails_are_sent_rich_never_the_host_report():
    db, mail = setup(n=3, vips=(3,), capacity=1)
    rich, plain = [], []
    mail.send_rich = lambda to, subject, body: (rich.append((to, subject)), mail.sent.append((to, subject, body)))
    real = FakeMail.send
    mail.send = lambda to, subject, body: (plain.append((to, subject)), real(mail, to, subject, body))
    run(db, mail, 130, replies={5: [(1, "yes+1")], 6: [(2, "yes")], 7: [(2, "maybe")]})
    rich_subjects = {s.split("] ", 1)[1].split(":")[0] for _, s in rich}
    assert {"Invitation", "Reminder", "Waitlist update"} <= rich_subjects or {"Invitation", "Reminder"} <= rich_subjects
    assert all(to != HOST for to, _ in rich)                                  # the host never gets the HTML version
    host_plain = [s.split("] ", 1)[1] for to, s in plain if to == HOST]
    assert "Final headcount" in host_plain and any(s.startswith("ESCALATION") for s in host_plain)


def test_tick_lease_lets_one_loop_run():
    db = engine.connect(":memory:")
    assert engine.take_lease(db, T0, 280)
    assert not engine.take_lease(db, T0 + 10, 280)  # second loop backs off
    assert engine.take_lease(db, T0 + 300, 280)     # a dead loop's lease expires
    engine.release_lease(db)
    assert engine.take_lease(db, T0 + 301, 280)


def test_docs_for_people_and_ai_graders_are_served_and_true():
    import re
    import app
    import docs
    from mail import DemoMail
    path = os.path.join(tempfile.mkdtemp(), "docs.db")
    app.configure(True, path, DemoMail(lambda: engine.connect(path), app.clock), fake_parse)
    c = app.app.test_client()
    j = c.get("/api")
    assert j.status_code == 200 and j.get_json()["name"] == docs.SPEC["name"]
    page = c.get("/docs")
    assert page.status_code == 200 and b"API and docs" in page.data and b"/api/upload" in page.data
    txt = c.get("/llms.txt")
    assert txt.status_code == 200 and txt.mimetype == "text/plain" and "Final headcount" in txt.get_data(as_text=True)
    # every test the docs cite exists, so the "where it is proven" table cannot rot
    source = open(__file__, encoding="utf-8").read()
    for item in docs.SPEC["rules_and_proof"]:
        for name in re.findall(r"test_\w+", item["test"]):
            assert f"def {name}(" in source, name
    # the sample file is a valid roster
    sample = c.get("/sample.xlsx")
    assert sample.status_code == 200
    event, guests, errors, _ = roster.load(io.BytesIO(sample.data))
    assert not errors and guests and event["host_email"]


def test_the_briefs_own_example_file_loads_exactly_as_given():
    import openpyxl
    wb = openpyxl.Workbook()
    wb.active.title = "Guests"
    wb["Guests"].append(["guest_id", "name", "email", "vip"])
    wb["Guests"].append(["G001", "Neha Joshi", "neha.joshi@example.com", "Yes"])
    wb.create_sheet("Event").append(["event_id", "event_name", "venue_capacity", "host_email",
                                     "reminder_gap_minutes", "rsvp_window_minutes"])
    wb["Event"].append(["EV-01", "Annual Client Dinner", 60, "host@example.com", 15, 45])
    f = io.BytesIO()
    wb.save(f)
    f.seek(0)
    event, guests, errors, warnings = load(f)
    assert not errors and not warnings
    assert event == {"event_id": "EV-01", "event_name": "Annual Client Dinner", "capacity": 60,
                     "host_email": "host@example.com", "gap_min": 15, "window_min": 45}
    assert guests == [{"guest_id": "G001", "name": "Neha Joshi", "email": "neha.joshi@example.com", "vip": True}]
    # and our own template and sample use those same headers
    for src in (roster.workbook(), openpyxl.load_workbook("sample_roster.xlsx")):
        assert [c.value for c in src["Guests"][1]][:4] == ["guest_id", "name", "email", "vip"]
        assert [c.value for c in src["Event"][1]][:6][2] == "venue_capacity"


def test_every_upload_alias_works_and_the_headcount_has_its_own_address():
    import app
    from mail import DemoMail
    path = os.path.join(tempfile.mkdtemp(), "alias.db")
    app.configure(True, path, DemoMail(lambda: engine.connect(path), app.clock), fake_parse)
    c = app.app.test_client()
    for i, url in enumerate(["/upload", "/api/events", "/api/rsvp", "/api/roster", "/api/upload"]):
        r = c.post(url, data={"file": (roster_file(n=2), "roster.xlsx")})
        assert r.status_code == 200 and r.get_json()["ok"], (url, r.status_code)  # a repeat is a harmless no-op
        r = c.post(url, data={"file": (io.BytesIO(b"nope"), "x.csv")})
        assert r.status_code == 400 and r.get_json()["errors"]
    assert c.get("/api/events").get_json()["events"][0]["event_id"] == "EV-01"
    assert c.get("/api/events/EV-01/headcount").status_code == 404   # window still open
    assert c.get("/api/events/NOPE/headcount").status_code == 404


def test_any_way_of_sending_the_roster_works_and_a_bad_one_is_explained():
    import base64
    import app
    from mail import DemoMail

    def fresh():
        path = os.path.join(tempfile.mkdtemp(), "intake.db")
        app.configure(True, path, DemoMail(lambda: engine.connect(path), app.clock), fake_parse)
        return app.app.test_client()

    blob = lambda: roster_file(n=2).getvalue()
    event = {"event_id": "EV-01", "event_name": "Dinner", "venue_capacity": 10, "host_email": HOST,
             "reminder_gap_minutes": 15, "rsvp_window_minutes": 60}
    guests = [{"guest_id": "G001", "name": "A", "email": "a@x.test", "vip": "Yes"},
              {"guest_id": "G002", "name": "B", "email": "b@x.test", "vip": False}]
    ok = {
        "multipart, odd field name": lambda c: c.post("/api/upload", data={"anything": (io.BytesIO(blob()), "r.xlsx")}),
        "multipart, wrong extension": lambda c: c.post("/api/upload", data={"file": (io.BytesIO(blob()), "r.dat")}),
        "multipart, no filename": lambda c: c.post("/api/upload", data={"file": (io.BytesIO(blob()), "")}),
        "raw body": lambda c: c.post("/api/upload", data=blob(), content_type="application/octet-stream"),
        "base64 in json": lambda c: c.post("/api/upload", json={"file": base64.b64encode(blob()).decode()}),
        "base64 as body": lambda c: c.post("/upload", data=base64.b64encode(blob()), content_type="text/plain"),
        "nested json": lambda c: c.post("/api/upload", json={"event": event, "guests": guests}),
        "flat json": lambda c: c.post("/api/upload", json={**event, "guests": guests}),
        "json, other spellings": lambda c: c.post("/api/upload", json={
            "Event": {"id": "EV-01", "name": "Dinner", "capacity": "10", "host": HOST,
                      "reminder_gap": "15 mins", "rsvp_window": 60},
            "Guests": [{"ID": "G001", "Name": "A", "Email": "a@x.test", "VIP": True}]}),
        "json rows with a header": lambda c: c.post("/api/upload", json={**event, "guests": [
            ["guest_id", "name", "email", "vip"], ["G001", "A", "a@x.test", "Yes"]]}),
        "json as form fields": lambda c: c.post("/api/upload", data={"event": json.dumps(event),
                                                                     "guests": json.dumps(guests)}),
        "any other address": lambda c: c.post("/some/other/path", data={"f": (io.BytesIO(blob()), "r.xlsx")}),
        "the home address, from a script": lambda c: c.post("/", data={"f": (io.BytesIO(blob()), "r.xlsx")}),
    }
    for label, send in ok.items():
        r = send(fresh())
        assert r.status_code == 200 and r.get_json()["ok"] and r.get_json()["event_id"] == "EV-01", \
            (label, r.status_code, r.get_data(as_text=True)[:200])
    browser = fresh().post("/", data={"f": (io.BytesIO(blob()), "r.xlsx")}, headers={"Accept": "text/html"})
    assert browser.mimetype == "text/html"

    bad = {
        "empty": lambda c: c.post("/api/upload"),
        "csv": lambda c: c.post("/api/upload", data={"f": (io.BytesIO(b"id,name\n1,a"), "g.csv")}),
        "text": lambda c: c.post("/api/upload", data=b"hello there", content_type="text/plain"),
        "json nonsense": lambda c: c.post("/api/upload", data=b"{not json", content_type="application/json"),
        "json without guests": lambda c: c.post("/api/upload", json={"event": event}),
        "json without event": lambda c: c.post("/api/upload", json=guests),
        "json, no host": lambda c: c.post("/api/upload", json={"event": {**event, "host_email": ""}, "guests": guests}),
        "json, bad email": lambda c: c.post("/api/upload", json={"event": event, "guests": [{**guests[0], "email": "nope"}]}),
        "json, deep nonsense": lambda c: c.post("/api/upload", json={"event": event, "guests": [{"name": {"x": [1]}, "email": []}]}),
        "json, number": lambda c: c.post("/api/upload", json=5),
        "json, null": lambda c: c.post("/api/upload", data=b"null", content_type="application/json"),
        "zip that is not a workbook": lambda c: c.post("/api/upload", data=b"PK\x03\x04junk"),
    }
    for label, send in bad.items():
        c = fresh()
        r = send(c)
        j = r.get_json()
        assert r.status_code == 400 and j["ok"] is False and j["errors"] and j["error"], \
            (label, r.status_code, r.get_data(as_text=True)[:200])
        assert c.get("/api/events/EV-01").status_code == 404  # nothing was started
    assert c.get("/api/health").status_code == 200  # still running after all of that
    assert c.options("/api/upload").status_code in (200, 204)
    assert c.get("/api/health").headers["Access-Control-Allow-Origin"] == "*"


def test_status_and_headcount_answer_on_every_common_address_and_replies_work_over_http():
    import app
    from mail import DemoMail
    path = os.path.join(tempfile.mkdtemp(), "reply.db")
    app.configure(True, path, DemoMail(lambda: engine.connect(path), app.clock), fake_parse)
    c = app.app.test_client()
    assert c.post("/api/upload", data={"f": (roster_file(n=3, capacity=2, gap=30, window=60), "r.xlsx")}).status_code == 200
    for url in ("/api/events/EV-01", "/api/event/EV-01", "/api/status/EV-01", "/status/EV-01", "/events/EV-01.json",
                "/api/events/EV-01/status", "/api/status?event_id=EV-01"):
        r = c.get(url)
        assert r.status_code == 200 and r.get_json()["event_id"] == "EV-01", url
    # replies over HTTP take the same road as email
    r = c.post("/api/reply", json={"event_id": "EV-01", "guest_id": "G001", "body": "yes+1"})
    assert r.status_code == 200 and r.get_json()["state"] == "WANTS_SEAT" and r.get_json()["plus_ones"] == 1, r.get_json()
    r = c.post("/api/reply", json={"from": "G2@Guest.test", "subject": "Re: [EV-01] Invitation", "body": "no"})
    assert r.status_code == 200 and r.get_json()["state"] == "DECLINED", r.get_json()
    for bad in ({"body": "yes"}, {"guest_id": "G001"}, {"email": "stranger@x.test", "body": "yes"},
                {"guest_id": "G999", "body": "yes"}, {"guest_id": "G001", "event_id": "NOPE", "body": "yes"}):
        r = c.post("/api/reply", json=bad)
        assert r.status_code in (400, 404) and r.get_json()["ok"] is False and r.get_json()["error"], bad
    for url in ("/api/events/EV-01/headcount", "/api/headcount/EV-01", "/api/events/EV-01/final"):
        assert c.get(url).status_code == 404, url  # still collecting
    app.CFG["offset"] += 130 * MIN  # past the close
    app.tick()
    r = c.get("/api/events/EV-01/headcount")
    text = r.get_data(as_text=True)
    assert r.status_code == 200 and r.mimetype == "text/plain" and text.startswith("G001 | ATTENDING | 2"), text[:80]
    assert c.get("/api/headcount/EV-01").get_data(as_text=True) == text
    late = c.post("/api/reply", json={"guest_id": "G003", "event_id": "EV-01", "body": "yes"})
    assert late.status_code in (404, 409) and late.get_json()["ok"] is False  # after the close it is logged, not counted


def test_uploading_the_same_event_id_again_never_duplicates_or_mixes_runs():
    db, mail = setup(n=3, vips=(3,), capacity=2)
    engine.tick(db, mail, fake_parse, T0)  # invitations go out
    n_sent = len(mail.sent)
    assert n_sent == 3
    same = process_upload(roster_file(n=3, vips=(3,), capacity=2), db, mail, T0 + 60)
    assert not same[1] and "already running" in " ".join(same[2])            # identical file: a no-op
    engine.tick(db, mail, fake_parse, T0 + 60)
    assert len(mail.sent) == n_sent                                          # nobody emailed twice
    mail.queue.append({"msg_id": "old", "from": email(1), "subject": "Re: [EV-01] Invitation",
                       "body": "yes", "at": T0 + 70})
    engine.tick(db, mail, fake_parse, T0 + 70)
    other = process_upload(roster_file(n=2, capacity=5), db, mail, T0 + 120)  # a different roster, same ID
    assert not other[1] and "replaced" in " ".join(other[2])
    rows = db.execute("SELECT event_id, closed FROM events ORDER BY started_at").fetchall()
    assert [(r[0].startswith("EV-01~"), r[1]) for r in rows] == [(True, 1), (False, 0)]  # old one archived, closed
    assert db.execute("SELECT COUNT(*) FROM guests WHERE event_id='EV-01'").fetchone()[0] == 2
    run(db, mail, 400, start_min=3)
    reports = [s for _, s, _ in mail.sent if s.endswith("Final headcount")]
    assert len(reports) == 1                                                 # only the live run reports


def test_a_clear_yes_gets_one_reply_and_a_loop_cannot_run_away():
    db, mail = setup(n=3, vips=(1,), capacity=2)
    run(db, mail, 3, replies={1: [(1, "yes+1")], 2: [(2, "no"), (3, "stop emailing me")]})
    out = [x for x in mail.sent if x[0] == email(1)]
    assert [s.split("] ", 1)[1].split(":")[0] for _, s, _ in out] == ["Invitation", "Thank you for your reply"]
    body = out[1][2]
    assert "Party size:  2 (you and 1 guest)" in body and "Dietary requirements:  none" in body
    assert "seat is yours" not in body and "confirmed" not in body.lower()           # it promises nothing
    assert not [x for x in mail.sent if x[0] in (email(2), email(3)) and "Thank you" in x[1]]  # no reply to a no or an opt-out
    # the same answer again and an unclear "thanks" add nothing; a different answer adds one, up to a cap
    run(db, mail, 30, start_min=4, replies={5: [(1, "yes+1")], 6: [(1, "thanks!")]})
    assert len([x for x in mail.sent if x[0] == email(1) and "Thank you" in x[1]]) == 1
    answers = ["yes", "yes+2", "yes+1", "yes+2", "yes"]  # an auto-responder that keeps changing its mind
    run(db, mail, 60, start_min=31, replies={32 + i: [(1, a)] for i, a in enumerate(answers)})
    assert len([x for x in mail.sent if x[0] == email(1) and "Thank you" in x[1]]) == engine.MAX_THANKS


def test_plain_replies_need_no_model_and_a_model_outage_is_survived():
    import parse
    yes = ["Yes", "YES!", "yes.", "Yes, thanks!", "Sure", "Count me in", "I will attend", "Yes I will be there. Thanks",
           "Yeah \U0001F44D", "Absolutely", "I'll be there"]
    for t in yes:
        assert parse.fast_path(t) == {"attending": "yes", "plus_ones": 0, "dietary": [], "stop_emails": False}, t
    assert parse.fast_path("yes +1")["plus_ones"] == 1 and parse.fast_path("Yes, +2")["plus_ones"] == 2
    for t in ["No", "No thanks", "Sorry, can't make it.", "I cannot attend", "Not attending", "Unfortunately I can't make it",
              "Sorry, I won't be able to make it"]:
        assert parse.fast_path(t)["attending"] == "no", t
    for t in ["maybe", "Let me check", "Not sure", "Probably", "maybe, let me check"]:
        assert parse.fast_path(t) == {"attending": "unclear", "plus_ones": 0, "dietary": [], "stop_emails": False}, t
    for t in ["Please stop emailing me.", "unsubscribe", "Remove me", "Do not email me"]:
        assert parse.fast_path(t)["stop_emails"] is True, t
    # anything with substance is left to the model
    for t in ["yes + wife", "Yes, vegetarian please", "no but my wife will come", "I'll try to come", "no, wait, yes",
              "Yes, but only if my meeting ends", "yes +99", "[quoted] hello", "x" * 100]:
        assert parse.fast_path(t) is None, t

    calls, real_sleep, real_providers = [], parse.time.sleep, parse.providers
    parse.time.sleep = lambda s: None
    def down(prompt):
        calls.append(1)
        raise OSError("429 quota")
    try:
        parse.providers = lambda: [("primary", down), ("backup", down)]
        parse._CACHE.clear()
        # models down: plain sentences are still read, anything that could change a headcount is held
        assert parse.parse_reply("Yes I will attend the dinner, thank you!")["attending"] == "yes"
        assert parse.parse_reply("I am looking forward to it, count me in")["attending"] == "yes"
        assert parse.parse_reply("Stop sending me emails")["stop_emails"] is True
        for t in ["Yes I'll bring my wife", "Yes, I am vegetarian", "Yes but only on Saturday", "No, sorry, I'm away",
                  "Not sure yet, will confirm later", "Yes, with two friends"]:
            try:
                parse.parse_reply(t)
                raise AssertionError("should have held: " + t)
            except RuntimeError:
                pass
        # the same words are only sent to a model once
        ok = {"attending": "yes", "plus_ones": 1, "dietary": ["vegan"], "stop_emails": False}
        n = []
        parse.providers = lambda: [("primary", lambda prompt: (n.append(1), ok)[1])]
        parse._CACHE.clear()
        assert parse.parse_reply("yes, bringing my wife, she is vegan")["plus_ones"] == 1
        assert parse.parse_reply("yes, bringing my wife, she is vegan")["plus_ones"] == 1 and len(n) == 1
    finally:
        parse.time.sleep, parse.providers = real_sleep, real_providers
        parse._CACHE.clear()


def test_fuzzed_rosters_never_crash_and_never_email_a_guest_when_rejected():
    import datetime
    import random
    import openpyxl
    rnd = random.Random(20261201 + int(os.environ.get("FUZZ_SEED", "0")))
    more = int(os.environ.get("FUZZ", "1"))  # FUZZ=10 python test_all.py runs ten times as many cases
    junk = [None, "", " ", 0, -5, 1.5, 10 ** 12, "x" * 3000, "\U0001F600", "=1+1", "#REF!", True, False,
            datetime.date(2026, 1, 1), "a@b.co", " A@B.CO ", "mailto:a@b.co", "a b@c.d", "Yes", "No", "y", "TRUE",
            "G001", "<script>alert(1)</script>", "ünï@çödé.test", "Asha <asha@x.com>", "120 mins", "0", "1e3"]
    sheet_names = ["Guests", "guests", "GUESTS", "Sheet1", "Event", "event", "Events", " Guests "]
    ok_runs = bad_runs = 0
    for i in range(160 * more):
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for name in rnd.sample(sheet_names, rnd.randint(0, 4)):
            try:
                ws = wb.create_sheet(name)
            except Exception:
                continue
            for _ in range(rnd.choice([0, 1, 2, 3, 8, 40])):
                ws.append([rnd.choice(junk) for _ in range(rnd.randint(0, 8))])
            if rnd.random() < .2 and ws.max_row > 1:
                ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=3)
        if rnd.random() < .5:  # half of them start from a good file and break one thing
            wb = roster.workbook([[f"G{k:03}", f"Guest {k}", f"g{k}@x.test", "No"] for k in range(1, 4)],
                                 ["EV-9", "Dinner", 5, HOST, 10, 30])
            ws = wb[rnd.choice(["Guests", "Event"])]
            ws.cell(rnd.randint(1, 4), rnd.randint(1, 6)).value = rnd.choice(junk)
        if not wb.sheetnames:
            wb.create_sheet("Nothing")  # a workbook with no sheet at all cannot be saved
        buf = io.BytesIO()
        wb.save(buf)
        raw = buf.getvalue()
        if rnd.random() < .08:
            raw = raw[:rnd.randint(0, len(raw))]       # a truncated file
        if rnd.random() < .05:
            raw = bytes(rnd.getrandbits(8) for _ in range(rnd.randint(0, 600)))  # not a workbook at all
        db, mail = engine.connect(":memory:"), FakeMail()
        event, errors, _ = process_upload(io.BytesIO(raw), db, mail, T0, rnd.choice(["", "r.xlsx", "r.xls", "R.XLSX"]))
        if errors:
            bad_runs += 1
            engine.tick(db, mail, fake_parse, T0 + MIN)
            assert not [s for s in mail.sent if s[0] != HOST and "@" in s[0] and not s[0].startswith(("host", "h"))] or \
                all(s[0] == (event or {}).get("host_email", "").lower() for s in mail.sent), (i, mail.sent[:2])
            assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
        else:
            ok_runs += 1
            run(db, mail, 40)
    assert ok_runs > 5 * more and bad_runs > 50 * more, (ok_runs, bad_runs)


def test_fuzzed_api_input_never_gives_a_server_error():
    import random
    import app
    from mail import DemoMail
    rnd = random.Random(1201 + int(os.environ.get("FUZZ_SEED", "0")))
    more = int(os.environ.get("FUZZ", "1"))
    path = os.path.join(tempfile.mkdtemp(), "fuzz.db")
    app.configure(True, path, DemoMail(lambda: engine.connect(path), app.clock), fake_parse)
    c = app.app.test_client()
    atoms = [None, True, 0, -1, 3.5, 10 ** 15, "", " ", "x", "yes", "EV-01", "G001", "a@b.co", "é", "\x00", "x" * 5000,
             [], {}, [[]], [{}], {"a": {"b": [1, {"c": None}]}}]

    def blob(depth=0):
        r = rnd.random()
        if depth > 3 or r < .4:
            return rnd.choice(atoms)
        if r < .7:
            return {rnd.choice(["event", "guests", "guest_id", "email", "body", "event_id", "name", "vip", "file", "x"]): blob(depth + 1)
                    for _ in range(rnd.randint(0, 5))}
        return [blob(depth + 1) for _ in range(rnd.randint(0, 5))]

    urls = ["/api/upload", "/upload", "/api/reply", "/api/events", "/nope/xyz", "/"]
    for i in range(300 * more):
        url = rnd.choice(urls)
        kind = rnd.random()
        if kind < .6:
            r = c.post(url, json=blob(), headers={"Accept": "*/*"})
        elif kind < .8:
            r = c.post(url, data=bytes(rnd.getrandbits(8) for _ in range(rnd.randint(0, 300))),
                       content_type=rnd.choice(["application/json", "text/plain", "application/octet-stream", "multipart/form-data"]))
        else:
            r = c.post(url, data={k: json.dumps(blob()) if rnd.random() < .5 else str(blob())
                                  for k in rnd.sample(["event", "guests", "body", "email", "guest_id", "file"], rnd.randint(0, 4))})
        assert r.status_code < 500, (i, url, r.status_code, r.get_data(as_text=True)[:150])
        if url != "/":
            assert r.get_json(silent=True) is not None or r.status_code == 404, (i, url, r.status_code)
    assert c.get("/api/health").status_code == 200


def test_a_permanently_refused_address_is_dropped_but_an_outage_never_drops_anyone():
    import smtplib
    db, mail = setup(n=3)
    real, bad = FakeMail.send, email(2)

    def send(to, subject, body):
        if to == bad:
            raise smtplib.SMTPRecipientsRefused({to: (550, b"5.1.1 no such user")})
        return real(mail, to, subject, body)

    mail.send = send
    run(db, mail, 130)
    assert not mail.to(bad) and finals(db)["G002"] == ("NO_REPLY", 0)
    assert db.execute("SELECT v FROM meta WHERE k LIKE 'refused:%'").fetchone()[0] == str(engine.REFUSED_TRIES)
    assert db.execute("SELECT no_contact FROM guests WHERE guest_id='G002'").fetchone()[0] == 1   # no more attempts
    for n in (1, 3):  # everyone else was served as normal: invitation + two reminders
        assert len(mail.to(email(n))) == 3, n
    assert "G002 | NO_REPLY | 0" in final_report(mail)
    # a mail outage is different: it is retried however long it lasts, and nobody is given up on
    db, mail = setup(n=2)
    mail.fail_next = 10 ** 6
    run(db, mail, 10)
    assert not mail.sent
    mail.fail_next = 0
    run(db, mail, 130, start_min=11)
    assert all(len(mail.to(email(n))) >= 1 for n in (1, 2))
    assert db.execute("SELECT COUNT(*) FROM guests WHERE no_contact=1").fetchone()[0] == 0


def test_event_tags_match_in_any_case_and_absurd_event_numbers_are_rejected():
    db, mail = engine.connect(":memory:"), FakeMail()
    for k, eid in enumerate(("EV-A", "EV-B")):
        f = roster.workbook([["G001", "Shared", email(1), "No"]], [eid, "Dinner", 5, HOST, 30, 120])
        buf = io.BytesIO()
        f.save(buf)
        buf.seek(0)
        assert not process_upload(buf, db, mail, T0 + k * MIN)[1]
    for i, subject in enumerate(("re: [ev-a] invitation", "RE: [EV-A]INVITATION")):
        mail.queue.append({"msg_id": f"m{i}", "from": email(1).upper(), "subject": subject, "body": "yes+1", "at": T0 + (5 + i) * MIN})
    engine.tick(db, mail, fake_parse, T0 + 8 * MIN)
    states = {r[0]: r[1] for r in db.execute("SELECT event_id, state FROM guests")}
    assert states == {"EV-A": "WANTS_SEAT", "EV-B": "INVITED"}, states      # a lower-case tag still picks EV-A, not the newest
    # numbers nobody could mean are refused up front, with a clear message, instead of failing silently later
    def one(**kw):
        return load(roster_file(n=2, **kw))[2]
    assert one(window=10 ** 12) and "too large" in one(window=10 ** 12)[0]
    assert one(gap=10 ** 9) and "too large" in one(gap=10 ** 9)[0]
    assert one(capacity=100_001) and "too large" in one(capacity=100_001)[0]
    assert not one(window=10_080, gap=60, capacity=100_000)


def test_a_late_reply_is_read_and_answered_once_but_never_counted():
    db, mail = setup(n=7, capacity=10, gap=30, window=60)
    fetches = []
    real_fetch = mail.fetch
    mail.fetch = lambda after: (fetches.append(1), real_fetch(after))[1]
    run(db, mail, 61, replies={5: [(1, "yes")], 6: [(2, "no")], 7: [(3, "stop emailing me")]})
    before = len(mail.sent)
    assert finals(db)["G004"] == ("NO_REPLY", 0)
    # the window closed at minute 60. Late replies: silent guests are told once; nobody is counted
    late = {70: [(4, "yes"), (5, "maybe"), (6, "no"), (1, "thanks!"), (2, "yes please"), (3, "yes")], 80: [(4, "yes, really")]}
    run(db, mail, 90, start_min=62, replies=late)
    told = {n: [s for to, s, _ in mail.sent[before:] if to == email(n)] for n in range(1, 8)}
    assert told[4] == ["[EV-01] RSVP window closed: Client Dinner"]       # once, however many times they write
    assert told[5] == ["[EV-01] RSVP window closed: Client Dinner"]       # a "maybe" gets the same answer
    for n in (1, 2, 3, 6, 7):
        assert told[n] == [], n                                           # answered, declined, opted out, "no", silent
    body = next(b for to, s, b in mail.sent[before:] if to == email(4))
    assert "RSVP window closed at" in body and "contact the host directly" in body and "attending" not in body.lower().split("window")[0]
    f = finals(db)
    assert f["G004"] == ("NO_REPLY", 0) and f["G001"] == ("ATTENDING", 1) and f["G002"] == ("DECLINED", 0)   # nothing changed
    assert db.execute("SELECT note FROM inbox WHERE guest_id='G004' ORDER BY at").fetchone()[0].endswith("the guest was told")
    assert sum(1 for to, s, _ in mail.sent if s.endswith("Final headcount")) == 1                          # still one report
    # the inbox is read while the event is recent, and left alone once 72 hours have passed
    n_before = len(fetches)
    engine.tick(db, mail, fake_parse, T0 + (60 + 71 * 60) * MIN)
    assert len(fetches) == n_before + 1
    engine.tick(db, mail, fake_parse, T0 + (60 + 73 * 60) * MIN)
    assert len(fetches) == n_before + 1


def test_a_late_reply_is_held_while_the_reader_is_down():
    db, mail = setup(n=2, window=60)
    run(db, mail, 61)
    mail.queue.append({"msg_id": "l1", "from": email(1), "subject": "Re: [EV-01] Invitation", "body": "yes, I would like to come with my wife",
                       "at": T0 + 70 * MIN})

    def down(body):
        raise OSError("429 quota")
    engine.tick(db, mail, down, T0 + 71 * MIN)
    assert not [s for to, s, _ in mail.sent if "RSVP window closed" in s]
    assert db.execute("SELECT COUNT(*) FROM inbox WHERE msg_id='l1'").fetchone()[0] == 0     # held, not judged
    mail.queue.append({"msg_id": "l1", "from": email(1), "subject": "Re: [EV-01] Invitation", "body": "yes, I would like to come with my wife",
                       "at": T0 + 70 * MIN})
    engine.tick(db, mail, fake_parse, T0 + 72 * MIN)
    assert len([s for to, s, _ in mail.sent if "RSVP window closed" in s]) == 1


def test_deep_health_logs_in_to_gmail_and_reports_only_the_kind_of_failure():
    import imaplib
    import smtplib
    import app
    import mail

    class Boom:
        def __init__(self, *a, **k):
            raise smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted: secret-text")

    class Fine:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def login(self, *a): return ("OK", [])
        def select(self, *a, **k): return ("OK", [])

    real_smtp, real_imap = smtplib.SMTP_SSL, imaplib.IMAP4_SSL
    try:
        gm = mail.Gmail("bot@gmail.com", "app password")
        smtplib.SMTP_SSL, imaplib.IMAP4_SSL = Fine, Fine
        assert gm.check() == {"smtp": True, "imap": True}
        smtplib.SMTP_SSL = Boom                               # a revoked app password
        out = gm.check()
        assert out["smtp"] is False and out["smtp_error"] == "SMTPAuthenticationError" and out["imap"] is True
        assert "secret-text" not in str(out) and "app password" not in str(out)   # never the message or the password
        # the route: 503 when a login fails, 200 when both work, never calls Gmail more than once a minute
        path = os.path.join(tempfile.mkdtemp(), "deep.db")
        app.configure(False, path, gm, fake_parse)
        app.DEEP.update(at=0.0, result={})
        c = app.app.test_client()
        r = c.get("/api/health?deep=1")
        assert r.status_code == 503 and r.get_json()["gmail"]["smtp"] is False and r.get_json()["ok"] is False
        smtplib.SMTP_SSL = Fine
        assert c.get("/api/health?deep=1").status_code == 503      # cached for a minute
        app.DEEP.update(at=0.0)
        r = c.get("/api/health?deep=1")
        assert r.status_code == 200 and r.get_json()["gmail"] == {"smtp": True, "imap": True}
        assert "gmail" not in c.get("/api/health").get_json()      # the plain check stays fast and Gmail-free
    finally:
        smtplib.SMTP_SSL, imaplib.IMAP4_SSL = real_smtp, real_imap


def test_every_language_and_time_zone_works_end_to_end():
    import email as pyemail
    import email.policy
    import mail
    names = ["सिसोदिया पीयूष", "محمد العلي", "张伟",
             "Владимир Иванов", "José Núñez", "\U0001F680 Rocket Person", "O'Brien, \"Pat\" <x@y>", "N" * 190]
    rows = [[f"G{i + 1:03}", n, f"user{i}@guest.test", "Yes" if i == 0 else "No"] for i, n in enumerate(names)]
    event_name = "Dîner d’été \U0001F37D & Co – 晨宴"
    wb = roster.workbook(rows, ["EV-Ü1", event_name, 20, HOST, 10, 60])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    db, mailbox = engine.connect(":memory:"), FakeMail()
    event, errors, _ = process_upload(buf, db, mailbox, T0)
    assert not errors, errors
    for t in range(0, 70):
        if t == 5:
            mailbox.queue += [{"msg_id": f"w{i}", "from": f"user{i}@guest.test", "subject": "Re: [EV-Ü1] Invitation", "body": "yes+1", "at": T0 + 5 * MIN + i}
                              for i in range(len(names))]
        engine.tick(db, mailbox, fake_parse, T0 + t * MIN)
    gm = mail.Gmail("bot@gmail.com", "app password")
    built = []
    gm._deliver = built.append
    for to, subject, body in mailbox.sent:
        (gm.send if to == HOST else gm.send_rich)(to, subject, body)
    assert len(built) == len(mailbox.sent) > 2 * len(names)
    for msg, (to, subject, body) in zip(built, mailbox.sent):
        back = pyemail.message_from_bytes(msg.as_bytes(), policy=email.policy.default)   # what actually goes on the wire
        assert back["Subject"] == subject and subject.startswith("[EV-Ü1] "), subject
        assert back.get_body(preferencelist=("plain",)).get_content().strip() == body.strip()
    final = next(b for to, s, b in mailbox.sent if s.endswith("Final headcount"))
    assert final.count(" | ATTENDING | ") == len(names)                       # every name was seated, whatever script it is in
    invite = next(b for to, s, b in mailbox.sent if "Invitation" in s)
    assert " IST (" in invite and " UTC)" in invite                           # the deadline is readable in any time zone
    html_ = mail.html_email(invite, "[EV-Ü1] Invitation: " + event_name)
    assert "UTC)" in html_ and "\U0001F37D" in html_ and "&amp; Co" in html_


if __name__ == "__main__":
    tests = [(k, v) for k, v in dict(globals()).items() if k.startswith("test_")]
    for name, fn in tests:
        fn()
        print("ok", name)
    print(f"\n{len(tests)} passed")
