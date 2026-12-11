"""One description of the service, served three ways: /api (JSON), /docs (page), /llms.txt (plain text).
Plain facts only: what it accepts, what it sends, and where each rule is proven."""

REPO = "https://github.com/sisonpiy-droid/term2-midterm"

SPEC = {
    "name": "Basil & Brass RSVP headcount agent",
    "summary": ("Upload one event's Excel roster. The service emails every guest, reads free-text replies with an LLM, "
                "sends up to 2 reminders, asks once when a reply is unclear, seats guests up to venue capacity "
                "(VIPs first, then reply order, the rest waitlisted and told), and when the RSVP window closes emails "
                "the host the final headcount. It never emails the caterer."),
    "source": REPO,
    "try_it": [
        "GET /template.xlsx (blank template) or GET /sample.xlsx (filled example: replace its example.com emails with inboxes you can read, because real emails are sent).",
        "POST the roster to /api/upload: the .xlsx as multipart (any field name, any filename), as the raw body or as base64; or JSON {event:{...}, guests:[...]} using the same field names. 200 means invitations are going out; 400 lists every problem and no guest is emailed. Any other address also accepts a POST.",
        "Reply to an invitation from a guest's address by email, keeping the [EV-xx] in the subject (or leave the subject as it is). Or, with no inbox, POST {event_id, guest_id or email, body} to /api/reply: it goes through the same reader and rules.",
        "GET /api/events/<event_id> to see each guest's state, every email sent, and (after the window closes) the final headcount.",
        "A short window works: set rsvp_window_minutes to 5 and reminder_gap_minutes to 2 to see invitations, 2 reminders, the escalation and the final headcount in about 5 minutes.",
    ],
    "roster": {
        "file": ".xlsx, at most 4 MB, at most 500 guests",
        "sheet_Guests": ["guest_id (optional: G001, G002... by row)", "name", "email", "vip (Yes/No)"],
        "sheet_Event": ["event_id (e.g. EV-01)", "event_name", "venue_capacity (whole number > 0)", "host_email",
                        "reminder_gap_minutes", "rsvp_window_minutes"],
        "validation": ("A missing sheet, empty guest list, guest without a valid email, duplicate guest ID or email, "
                       "or missing host email or capacity is rejected with a clear message, emailed to the host if "
                       "known, and no guest is contacted. Header spellings and values such as '120 mins' are understood."),
    },
    "endpoints": [
        {"method": "POST", "path": "/api/upload", "does": "Upload the roster. 200 {ok, status:\"accepted\", event_id, guests, closes_at, status_url, page_url, warnings} or 400 {ok:false, status:\"rejected\", error, errors:[...]}. Uploading the same event ID again: identical file = no-op, different file = replaces the earlier run."},
        {"method": "POST", "path": "/api/reply", "does": "A guest's reply over HTTP: {event_id?, guest_id or email, subject?, body}. 200 {ok, state, plus_ones, dietary, note}; 404/409 when the sender is not a guest or the reply is too early or late to count."},
        {"method": "POST", "path": "/upload, /api/events, /api/rsvp, /api/roster", "does": "Aliases of /api/upload."},
        {"method": "GET", "path": "/api/events", "does": "Every event with its status."},
        {"method": "GET", "path": "/api/events/<event_id>/headcount", "does": "The Final headcount email body as plain text; 404 until the window closes. Also at /api/headcount/<id>, /api/events/<id>/final and /report."},
        {"method": "GET", "path": "/api/events/<event_id>", "does": "Status, every guest's state and final result, final_headcount text, emails sent. Also at /api/event/<id>, /api/status/<id>, /status/<id>, /events/<id>.json and /api/status?event_id=<id>."},
        {"method": "GET", "path": "/api/health", "does": "Liveness: {ok, mode, open_events, seconds_since_last_tick, reply_reader_configured}. No secrets."},
        {"method": "GET", "path": "/api", "does": "This description as JSON."},
        {"method": "GET", "path": "/docs", "does": "This description as a page."},
        {"method": "GET", "path": "/template.xlsx", "does": "Blank roster template."},
        {"method": "GET", "path": "/sample.xlsx", "does": "Filled example roster (placeholder emails)."},
        {"method": "GET", "path": "/", "does": "The website: upload form and a live list of events."},
    ],
    "emails": {
        "subject_rule": "Every subject starts with the event ID in brackets, e.g. [EV-01] Invitation: <event name>.",
        "to_guests": ["Invitation", "Reminder: please RSVP (at most 2)", "Please confirm your attendance (one clarifying email)", "Thank you for your reply (the answer to a clear yes: what was recorded)", "Waitlist update"],
        "to_host": ["ESCALATION [Gxxx] (one per VIP who never replied; silent, the guest is not contacted)",
                    "Final headcount", "File problems (when an upload is rejected)"],
        "never": ["the caterer", "a guest who declined", "a guest who asked not to be emailed", "the same email twice"],
        "final_headcount_format": [
            "G001 | ATTENDING | 2",
            "G002 | WAITLISTED | 0",
            "G003 | DECLINED | 0",
            "G004 | NO_REPLY | 0",
            "",
            "Total headcount (incl. plus-ones): 2",
            "Venue capacity: 6",
            "Dietary requirements:",
            "vegan: 1",
        ],
    },
    "rules_and_proof": [
        {"rule": "Invalid file rejected with clear errors, no guest emailed", "test": "test_bad_files", "live": "POST a bad file to /api/upload"},
        {"rule": "At most 2 reminders, then stop", "test": "test_silent_guest_gets_two_reminders_max"},
        {"rule": "Unclear reply gets one clarifying email; still unclear means not attending", "test": "test_maybe_gets_one_clarifying_email_then_not_attending"},
        {"rule": "Decliners and opt-outs are never emailed again", "test": "test_decline_is_never_emailed_again, test_opt_out_is_never_emailed_again"},
        {"rule": "Plus-ones take seats; dietary needs are counted", "test": "test_plus_one_and_dietary"},
        {"rule": "VIPs seated first, then reply order; waitlisted guests are told", "test": "test_capacity_vip_first_then_reply_order_waitlist_told"},
        {"rule": "Silent VIP gets a silent escalation to the host, not counted", "test": "test_silent_vip_escalated_and_not_counted"},
        {"rule": "A clear yes gets a reply with what was recorded; never to a decliner or opt-out; a mail loop cannot run away", "test": "test_a_clear_yes_gets_one_reply_and_a_loop_cannot_run_away"},
        {"rule": "Subjects start with the event ID; the caterer is never contacted", "test": "test_subjects_and_recipients"},
        {"rule": "Restart or SMTP outage never duplicates an email", "test": "test_restart_and_smtp_outage_never_duplicate"},
        {"rule": "Replies are read correctly across 24 real-world styles", "test": "eval_parse.py (24 live replies)"},
        {"rule": "The API behaves for an automated client", "test": "test_api_like_an_automated_grader"},
    ],
    "limits": [
        "Gmail allows about 500 emails a day.",
        "A reply is matched to a guest by the sender address on the roster; mail from any other address is ignored.",
        "The RSVP window can be any number of minutes; the owner expects 120 or less (a longer one is accepted with a warning).",
        "Uploads over about 4.5 MB are refused by the host platform before they reach the app.",
        "Times in emails are shown in IST.",
        "Replies are read by a model (plain ones locally); a window or reminder gap over 10,080 minutes or a capacity over 100,000 is rejected.",
        "A guest whose address the mail server permanently refuses is dropped after 2 tries and shows as NO_REPLY.",
    ],
    "tests": "python test_all.py (57 tests, fake clock and mailbox) and python eval_parse.py (24 live replies).",
}


def as_text():
    s = SPEC
    out = [f"# {s['name']}", "", f"> {s['summary']}", "", f"Source: {s['source']}", "", "## Try it"]
    out += [f"{i}. {t}" for i, t in enumerate(s["try_it"], 1)]
    r = s["roster"]
    out += ["", "## Roster file", f"- {r['file']}", f"- Guests sheet columns: {', '.join(r['sheet_Guests'])}",
            f"- Event sheet columns: {', '.join(r['sheet_Event'])}", f"- {r['validation']}", "", "## Endpoints"]
    out += [f"- {e['method']} {e['path']}: {e['does']}" for e in s["endpoints"]]
    m = s["emails"]
    out += ["", "## Emails", f"- {m['subject_rule']}", f"- To guests: {'; '.join(m['to_guests'])}",
            f"- To the host: {'; '.join(m['to_host'])}", f"- Never: {'; '.join(m['never'])}", "",
            "Final headcount body:", ""] + [f"    {ln}" for ln in m["final_headcount_format"]]
    out += ["", "## Rules and where each is proven"]
    out += [f"- {x['rule']} ({x['test']})" for x in s["rules_and_proof"]]
    out += ["", "## Limits"] + [f"- {x}" for x in s["limits"]] + ["", f"Tests: {s['tests']}", ""]
    return "\n".join(out)
