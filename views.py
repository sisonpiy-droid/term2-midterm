"""What the pages show: database rows turned into plain dicts for the templates."""
import json
from collections import Counter

import engine
from parse import strip_quote

# How a guest's state reads on screen, and which filter group and colour it belongs to.
STATE_LABEL = {"NEW": "Not invited yet", "INVITED": "Waiting for reply", "WANTS_SEAT": "Coming",
               "DECLINED": "Declined", "OPTED_OUT": "Asked not to be emailed", "CLARIFYING": "Clarifying",
               "UNCLEAR": "Unclear"}
FINAL_LABEL = {"ATTENDING": "Attending", "WAITLISTED": "Waitlisted", "DECLINED": "Declined", "NO_REPLY": "No reply"}
GROUP_TONE = {"coming": "yes", "waitlist": "wait", "declined": "no", "waiting": "idle"}


def _group(g, final, closed):
    """coming / waitlist / declined / waiting. While RSVPs are open, someone still being asked is 'waiting'."""
    if closed:
        return {"ATTENDING": "coming", "WAITLISTED": "waitlist", "DECLINED": "declined"}.get(final, "waiting")
    if g["state"] == "WANTS_SEAT":
        return "waitlist" if final == "WAITLISTED" else "coming"
    return "declined" if g["state"] in ("DECLINED", "OPTED_OUT", "UNCLEAR") else "waiting"


def event_view(conn, e, now, light=False):
    """Everything a page needs about one event. light=True skips the activity feed and emails."""
    eid, closed = e["event_id"], bool(e["closed"])
    rows = conn.execute("SELECT * FROM guests WHERE event_id=? ORDER BY pos", (eid,)).fetchall()
    projected = engine.seat(rows, e["capacity"])  # what the seating would be if the window closed right now
    guests, diet = [], Counter()
    for g in rows:
        final, seats = (g["final"], g["seats"]) if closed else projected[g["guest_id"]]
        group = _group(g, final, closed)
        if final == "ATTENDING":
            diet.update(json.loads(g["dietary"]))
        label = FINAL_LABEL.get(final, "") if closed else (
            "Coming" if group == "coming" else "Waitlisted" if group == "waitlist" else STATE_LABEL.get(g["state"], g["state"]))
        guests.append({
            "id": g["guest_id"], "name": g["name"] or "Guest", "email": g["email"], "vip": bool(g["vip"]),
            "group": group, "tone": GROUP_TONE[group], "label": label,
            "party": (1 + g["plus_ones"]) if group in ("coming", "waitlist") else 0, "seats": seats,
            "diet": ", ".join(json.loads(g["dietary"])), "reminders": g["reminders"], "final": final if closed else None,
            "no_contact": bool(g["no_contact"]),
        })
    count = lambda grp: sum(1 for x in guests if x["group"] == grp)
    view = {
        "id": eid, "name": e["name"], "capacity": e["capacity"], "host": e["host_email"],
        "gap": e["gap_min"], "window": e["window_min"], "closed": closed,
        "closes": engine._clock(engine._close_at(e)), "seconds_left": max(0, int(engine._close_at(e) - now)),
        "guests": guests, "total": len(guests), "coming": count("coming"), "waitlist": count("waitlist"),
        "waiting": count("waiting"), "declined": count("declined"),
        "seats": sum(x["seats"] for x in guests), "diet": sorted(diet.items()),
        "meter": min(100, round(100 * sum(x["seats"] for x in guests) / e["capacity"])) if e["capacity"] else 0,
        "vip_silent": [x["id"] for x in guests if x["vip"] and closed and x["final"] == "NO_REPLY"],
    }
    if light:
        return view
    sent = conn.execute("SELECT * FROM sent WHERE event_id=? ORDER BY at, key", (eid,)).fetchall()
    names = {x["email"]: x["name"] for x in guests}
    names[e["host_email"]] = "the host"
    activity = [{"at": s["at"], "when": engine._clock(s["at"]), "kind": "sent",
                 "text": f"{s['subject'].split('] ', 1)[-1]} sent to {names.get(s['to_addr'], s['to_addr'])}"} for s in sent]
    by_id = {x["id"]: x for x in guests}
    for m in conn.execute("SELECT * FROM inbox WHERE event_id=? ORDER BY at", (eid,)).fetchall():
        who = by_id.get(m["guest_id"], {}).get("name", m["guest_id"])
        activity.append({"at": m["at"], "when": engine._clock(m["at"]), "kind": "reply",
                         "text": f"Reply from {who}", "quote": strip_quote(m["body"] or "")[:200], "note": m["note"]})
    view["activity"] = sorted(activity, key=lambda a: a["at"], reverse=True)[:80]
    view["sent"] = sent
    view["report"] = next((s["body"] for s in sent if s["key"] == "host:final"), None)
    return view
