# Basil & Brass: RSVP headcount agent

Term 2 mid-term build (AI with Mihirr Sose). Brief: [brief.pdf](brief.pdf). Design: [PLAN.md](PLAN.md).

The host uploads one event's Excel roster. The system emails every guest, reads their
free-text replies with Gemini, sends up to 2 reminders, asks once when a reply is unclear,
seats people up to venue capacity (VIPs first, then reply order, the rest waitlisted and told), and
when the RSVP window closes emails the host `[EV-xx] Final headcount`, plus
`[EV-xx] ESCALATION [Gxxx]` for each VIP who never replied. It only emails guests and the host.

## Setup

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env   # then fill it in
```

`.env` needs:
- `GEMINI_API_KEY`: reads the replies. `GEMINI_MODEL` is optional (default `gemini-3.6-flash`).
- `GMAIL_USER` and `GMAIL_APP_PASSWORD` for real email: a Gmail account with 2-step verification
  on and an [app password](https://myaccount.google.com/apppasswords). Guests reply to this inbox.
  **Leave them empty for demo mode.**

## Run

```powershell
.venv\Scripts\python app.py
```

Open http://localhost:5000, download the roster template or upload `sample_roster.xlsx`
(8 guests, 2 VIPs, capacity 6, 3-minute reminder gap, 10-minute window).

**The roster template** (`roster_template.xlsx`, also on the page) opens on a *Start here* sheet
explaining every field with an example. In Excel it has:
- a Yes/No dropdown for VIP
- warnings when an email has no @, or when a capacity or minute value isn't a whole number
- red highlights for a repeated email, or a name with no email
- hints that pop up when you click a cell
- a frozen header row
- the Event row to fill shaded yellow

Guest IDs can be left blank: guests are numbered G001, G002… by row.

**Demo mode** (no Gmail in `.env`): nothing leaves the laptop. Every guest's inbox and the host's
inbox are on the page, you can type a reply as any guest (Gemini reads it for real), and the
`+5 / +30 / +60 / +120 min` buttons move the clock forward so reminders, the escalation and the
final headcount happen in seconds. Demo data is in `demo.db`; delete it to start fresh.

**Gmail mode**: real email, replies read every 30 s. The laptop must stay on until the window closes.

## Tests

```powershell
.venv\Scripts\python test_all.py     # 16 tests: every rule on a fake clock + the web page end to end
.venv\Scripts\python eval_parse.py   # 20 real-world replies against the live model (20/20 on 28 Nov 2026)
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
| `roster.py` | reads the .xlsx, lists everything wrong with it |
| `engine.py` | the whole RSVP loop: `tick()` runs every 30 s |
| `parse.py` | Gemini reply reader, validated into a fixed shape |
| `mail.py` | Gmail send (SMTP) and read (IMAP), plus the demo mailbox |
| `app.py` | upload page, demo inboxes, template download, runs the loop |

## Decisions the brief left open

- A guest still unclear after the clarifying email shows as `DECLINED | 0`.
- A guest who asks to be left alone gets no more email of any kind, waitlist note included.
- A party (guest + plus-ones) is seated whole or not at all. If a big party doesn't fit, a smaller
  one that replied later can still take the remaining seats.
- A later clear reply overrides an earlier one. A vague follow-up ("thanks!") doesn't undo a clear one.
- Reply order is the time of the guest's first clear yes.
- Replies after the window closes are logged and ignored.

## Known limits

- The official template wasn't available: the loader accepts common header spellings
  ("Guest ID", "Email", "VIP", "Venue Capacity", "Host Email", "Reminder Gap (mins)",
  "RSVP Window (mins)"…). Check it against the real template.
- One process on one machine. If it crashes between logging an email and Gmail accepting it,
  that one email is lost rather than sent twice.
- The upload page has no login: run it locally only.
- Gmail allows about 500 emails a day, enough for one or two events at a time.
