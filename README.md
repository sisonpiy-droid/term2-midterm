# Basil & Brass: RSVP headcount agent

Term 2 mid-term build (AI with Mihirr Sose). Design notes: [PLAN.md](PLAN.md).

The host uploads one event's Excel roster. The system emails every guest, reads their
free-text replies with an LLM, sends up to 2 reminders, asks once when a reply is unclear,
seats people up to venue capacity (VIPs first, then reply order, the rest waitlisted and told), and
when the RSVP window closes emails the host `[EV-xx] Final headcount`, plus
`[EV-xx] ESCALATION [Gxxx]` for each VIP who never replied. It only emails guests and the host,
never the caterer.

## Verify it yourself (2 minutes)

| Check | How |
|---|---|
| The app is up and really sending email | `GET /api/health` shows `"mode":"email","ok":true` |
| Bad files are rejected, nobody emailed | `POST` a `.csv`, an empty file or a roster without a host email to `/api/upload`: `400` with a plain-language `errors` list |
| A good file starts the run | Download `/sample.xlsx`, replace the example emails with inboxes you can read, `POST` it: `200`, invitations arrive with subject `[EV-xx] Invitation: ...` |
| Replies are understood | Reply to an invitation in your own words; `GET /api/events/<id>` shows the state, plus-ones and dietary needs it read |
| Reminders, clarifying email, waitlist, escalation, final headcount | Use a short window (`reminder_gap_minutes` 2, `rsvp_window_minutes` 5) and watch the host inbox; the final email has one `G001 \| ATTENDING \| 2` line per guest |
| Every rule is tested | `python test_all.py` (59 tests) and `python eval_parse.py` (24 real replies); `/docs` maps each rule to its test |

Machine-readable description of all of this: `/api` (JSON), `/llms.txt` (plain text), `/docs` (page).
Live check on 30 Nov 2026: bad files rejected with nothing sent; a 4-guest event ran on production
with real Gmail (1 invitation and 2 reminders each, silent-VIP escalations, correct final headcount,
closed exactly on time); 12 differently-worded guest personas were read correctly.

## Use it

1. Open the app and click **Download the roster template**.
2. Fill in the **Guests** and **Event** sheets (the *Start here* sheet explains each field).
3. Upload it. If anything is wrong, the page lists every problem, the host is emailed the list,
   and no guest is contacted. Otherwise invitations go out straight away.
4. The page shows each guest's state live. When the window closes, the host gets the final
   headcount by email and it also appears on the page.

### The website

| Page | What it is |
|---|---|
| `/` | Home: what the tool does, how it works, the rules it never breaks, the upload form, your events, questions |
| `/docs`, `/api`, `/llms.txt` | The API described for people and for scripts, with each rule mapped to the test that proves it |
| `/events/<id>` | One event, live: countdown to close, seats taken, a filterable guest table, the final headcount (with a Copy button), dietary needs, and a feed of every email sent and reply read. It refreshes itself every few seconds until the event closes. |

Design notes: basil green with a single amber accent, light and dark themes that follow the system setting, system fonts (no third-party requests), no images or icons that aren't real content. Every text and background pairing passes WCAG AA contrast (most pass AAA). The layout works from phone width up, keyboard focus is always visible, status updates are announced to screen readers, and animation stops for anyone who has asked their system for reduced motion. Templates live in `templates/`, the page data is built in `views.py`.

Guests get a branded HTML email with a plain-text version alongside it: a header with the company name, the event title with a
"Please reply by" chip, numbered questions, a recorded-RSVP summary in the confirmation, a signed-off team name, a footer with the
reason they are receiving it and how to stop, hidden preview text, dark-mode support, and an Unsubscribe link (the
`List-Unsubscribe` header) that sends a "stop" reply the agent already understands. The host's emails (final headcount, escalation, file problems) are plain text only, so the headcount lines stay exactly machine-readable.

### For scripts (JSON API)

| Request | Response |
|---|---|
| `POST /api/upload` with the .xlsx as multipart form data (any field name, any filename), as the raw body, or as base64; or JSON `{"event": {...}, "guests": [...]}` | `200 {"ok": true, "status": "accepted", "event_id", "guests", "closes_at", "status_url", "warnings"}`, or `400 {"ok": false, "status": "rejected", "error", "errors": [...]}`. Also accepted at `/upload`, `/api/events`, `/api/rsvp`, `/api/roster`, `/` (from a script) and, for a script that guesses wrong, any other path. |
| `POST /api/reply` with `{event_id, guest_id or email, body}` | A reply sent over HTTP, read by the same reader under the same rules as an emailed one: `{ok, state, plus_ones, dietary, note}` |
| `POST /` with the file | the same page a person sees, with `400` on errors; add `?format=json` (or `Accept: application/json`) for the JSON above |
| `GET /api/events/<event_id>` | status, every guest's state and final result, `final_headcount` text, emails sent |
| `GET /template.xlsx`, `GET /sample.xlsx` | the blank template; a filled example (replace its emails before uploading: real emails are sent) |
| `GET /api`, `/llms.txt` | this service described as JSON / plain text |
| `GET /api/health` | `{ok, mode, open_events, seconds_since_last_tick, reply_reader_configured}`: no secrets |
| `GET /api/tick` | runs the RSVP loop (used internally; safe to call) |

Files that aren't `.xlsx`, are over 4 MB, are missing a sheet, or have an empty guest list, a guest
without an email, or no host email all get a clear error. The app keeps running.

## The roster template

`roster_template.xlsx` (also downloadable from the app) opens on a *Start here* sheet. In Excel it has:
- a Yes/No dropdown for VIP
- warnings when an email has no @, or a capacity or minute value isn't a whole number
- red highlights for a repeated email, or a name with no email
- hints that pop up when you click a cell, a frozen header row, and the Event row shaded yellow

Guest IDs can be left blank: guests are numbered G001, G002… by row. Values like `120 mins`,
`50 seats` and `Asha <asha@x.com>` are understood.

## How it runs on Vercel

A Vercel function can't stay up for 2 hours, and on the Hobby plan schedules run at most every
15 minutes. So `/api/tick` checks the inbox and sends what's due every 20 seconds for about
4 minutes, then calls itself again. It keeps going while any event is open and stops when none
are. Uploads and page views start it. A 15-minute schedule (`vercel.json`) restarts it if it ever
stops. Looking at an event (the page or `/api/events/<id>`) also steps in: if no loop has ticked
for a minute, it runs a tick right there and restarts the loop, so a due email or a final headcount
never waits on the background loop. A database lease makes sure only one loop runs at a time, and
every email is recorded before it's sent, so overlaps and restarts never send anything twice.

### What it survives

- One guest's address being refused never holds up the other guests or the host's headcount.
- The host's emails (escalation, final headcount) are retried every cycle until they are sent.
- Gmail's inbox being unreachable doesn't stop reminders or closing: replies are read on a later cycle.
- The reply reader (LLM) being down or out of quota doesn't misjudge a reply: it's held and retried.
- Names, IDs and event names are cleaned of line breaks and control characters (they would break email headers); lists over 500 guests are refused.
- Mail dated before an event started, or after it closed, is never counted as a reply.
- Out-of-office auto-replies, bounces and the system's own mail are ignored, so an auto-reply can't use up a guest's one clarifying email. Replies are ordered by when they *arrived* at the inbox, not by the sender's clock.
- A guest who answers inline, under our numbered questions, is read correctly. The example answer quoted from our own invitation never counts as theirs, and a reply with nothing of their own is "unclear".
- One person can list several dietary needs ("vegetarian, no onion"), and a party of up to 10 plus-ones is accepted.
- The roster's header row can sit under a title or notes (the first 15 rows are scanned), and errors name the real spreadsheet row.

### Edge cases and how they are decided

| Situation | Result |
|---|---|
| Guest says "maybe", then later gives a clear yes | Seated by the time of the clear yes, not the first email |
| Guest says yes, then no | Declined; their seat goes to someone waitlisted; never emailed again |
| Declined guest later says yes | Seated, but still never emailed again (not even a waitlist notice) |
| Guest enlarges their party after saying yes | The new size counts; their place in the reply order is kept |
| A vague follow-up ("thanks!") after a clear answer | The clear answer stands |
| Party doesn't fit in the seats left | Waitlisted; a smaller party that replied later can still take the remaining seats |
| VIP declined, or answered unclearly | Not escalated: only a VIP who never replied is |
| Same person invited to two open events | Replies are matched by the `[EV-xx]` tag; an untagged reply that could belong to either is not guessed |
| Reply arrives after the window closes, or is dated before the event started | Logged, not counted |
| Reply reader (LLM) is down or out of quota | The reply is held and retried, never judged |

State lives in Postgres (`DATABASE_URL`) on Vercel and in SQLite locally.

Vercel environment variables: `DATABASE_URL`, `GMAIL_USER`, `GMAIL_APP_PASSWORD`, and `OPENROUTER_API_KEY` and/or `GEMINI_API_KEY`.
The reply reader tries OpenRouter first and falls back to Gemini, so one working key is enough; with neither, every reply counts as unclear.
Without the Gmail pair the app runs in demo mode (below).

## Run locally

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env   # add OPENROUTER_API_KEY and/or GEMINI_API_KEY; Gmail is optional
.venv\Scripts\python app.py
```

Open http://localhost:5000 and upload `sample_roster.xlsx` (8 guests, 2 VIPs, capacity 6,
3-minute reminder gap, 10-minute window).

**Demo mode** (no Gmail in `.env`): nothing is sent. Every guest's and the host's inbox is on the
page, you can type a reply as any guest (the LLM reads it for real), and the `+5 / +30 / +60 /
+120 min` buttons move the clock forward so reminders, the escalation and the final headcount
happen in seconds. Delete `demo.db` to start fresh.

## Tests

```powershell
.venv\Scripts\python test_all.py     # 59 tests: every rule on a fake clock, bad inputs, failures, the web page and API
.venv\Scripts\python eval_parse.py   # 24 real-world replies against the live model
```

A full demo run (sample roster, 6 replies typed in, including Hinglish and a "maybe" that was
then clarified, clock skipped past close) produced exactly the expected 16 emails and this report:

```
G001 | ATTENDING | 2
G002 | ATTENDING | 2
G003 | WAITLISTED | 0
G004 | NO_REPLY | 0
G005 | NO_REPLY | 0
G006 | DECLINED | 0
G007 | DECLINED | 0
G008 | ATTENDING | 1

Total headcount (incl. plus-ones): 5
Venue capacity: 6

Dietary requirements:
jain: 2
vegetarian: 1
```
G004 is a silent VIP, so the host also got `[EV-01] ESCALATION [G004]`. G003's party of 2 didn't
fit the 1 seat left, so she was waitlisted and told.

## Files

| File | Does |
|---|---|
| `roster.py` | reads the .xlsx and lists everything wrong with it; builds the template |
| `engine.py` | the whole RSVP loop (`tick()`), seating, the report; SQLite or Postgres |
| `parse.py` | LLM reply reader (OpenRouter, then Gemini as backup), validated into a fixed shape |
| `mail.py` | Gmail send (SMTP) and read (IMAP), plus the demo mailbox |
| `app.py` | the routes, the JSON API, the self-restarting loop |
| `docs.py` | one description of the service, served as `/api`, `/docs` and `/llms.txt` |
| `views.py` | turns database rows into what the pages show |
| `templates/` | the website: `base.html` (design system), `index.html`, `event.html`, `error.html` |
| `vercel.json` | the 15-minute schedule that restarts the loop if it stops |

## Decisions the brief left open

- A guest who sends a clear yes gets one reply (`Thank you for your reply`) saying what was recorded: party size and
  dietary needs. It promises no seat. It is never sent to a guest who declined or asked to be left alone, a repeat of
  the same answer adds nothing, and at most 3 are sent per guest, so an automatic responder cannot start a mail loop.
- Plain replies ("Yes", "No", "maybe", "stop emailing me", "yes +2") are read locally, without a model call. Everything
  else goes to the model, and the same words are only sent once. If every model is down, a narrow rule set reads a plain
  yes or a stop request; anything that could change a headcount (a plus-one, a diet, a doubt) is held and read later.
  A model whose key is rejected is skipped for an hour instead of being tried on every reply.
- A reply is matched by the `[EV-xx]` tag in its subject (any letter case). With no tag, it goes to the guest's only open
  event, or to the newest one if the guest is in several. The sender address is matched ignoring case.
- A guest whose address the mail server permanently refuses is dropped after 2 tries (shown as `NO_REPLY`). Outages are
  never counted against anyone: they are retried.
- Absurd values are rejected up front: a window or reminder gap over 10,080 minutes (a week), or a capacity over 100,000.
- Anyone, anywhere: deadlines in guest emails show IST and the same moment in UTC, names and event titles in any script work in
  subjects and bodies, the page works without JavaScript and on a very slow link (an upload whose answer is lost can simply be
  sent again: the same file is never processed twice), and the countdown ignores the visitor's own clock.
- `GET /api/health?deep=1` also logs in to Gmail for sending and reading (nothing is sent or read) and returns 503 if either
  fails, so a revoked app password shows up at once. It reports only the kind of failure, and checks at most once a minute.
- A reply that arrives after the window has closed is never counted (the final headcount has already gone out). The inbox is
  still read for 72 hours after a close, and a guest who had not answered in time gets one polite note that the window has
  closed and that they should contact the host. A guest who declined, opted out or had already answered gets nothing.
- A guest still unclear after the clarifying email shows as `DECLINED | 0`.
- A guest who asks to be left alone gets no more email of any kind, waitlist note included.
- A party (guest + plus-ones) is seated whole or not at all. If a big party doesn't fit, a smaller
  one that replied later can still take the remaining seats.
- A later clear reply overrides an earlier one. A vague follow-up ("thanks!") doesn't undo a clear one.
- Reply order is the time of the guest's first clear yes.
- Replies after the window closes are logged and ignored.
- Uploading an event ID again is always accepted. The very same file while the event runs changes
  nothing and emails nobody twice. A different file replaces the earlier run, which is archived
  without a report. After a close, the same ID starts a fresh run and the old one is kept, archived.
- A window shorter than the reminder gap is allowed, with a warning that no reminders will go out.
- Times in emails are shown in IST.

## Known limits

- The template uses the brief's own headers (`guest_id, name, email, vip` and `event_id, event_name,
  venue_capacity, host_email, reminder_gap_minutes, rsvp_window_minutes`). The loader also accepts
  common other spellings ("Guest ID", "Venue Capacity", "RSVP Window (mins)"…).
- If the app stops between recording an email and Gmail accepting it, that one email is lost
  rather than sent twice.
- Gmail allows about 500 emails a day, enough for a few events of 120 guests.
- A reply is matched to a guest by the sender address on the roster. Mail from any other address (a forwarded reply, another alias) is ignored.
- Vercel refuses request bodies over about 4.5 MB before they reach the app; the app's own limit is 4 MB and 500 guests.
- The event pages are public (no login, by design), so anyone with a link can see an event's guests.
