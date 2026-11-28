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
- `GMAIL_USER` and `GMAIL_APP_PASSWORD`: a Gmail account with 2-step verification on and an
  [app password](https://myaccount.google.com/apppasswords). Guests reply to this inbox.
- `GEMINI_API_KEY`: reads the replies. `GEMINI_MODEL` is optional (default `gemini-3.6-flash`).

## Run

```powershell
.venv\Scripts\python app.py
```

Open http://localhost:5000, upload a roster (try `sample_roster.xlsx` after putting real
inboxes in it: it has a 3-minute reminder gap and a 10-minute window). The page shows each
guest's state live and the final report once the window closes. The laptop must stay on until then.

## Tests

```powershell
.venv\Scripts\python test_all.py     # 15 scenario tests, fake clock + fake inbox, no network
.venv\Scripts\python eval_parse.py   # 20 real-world replies against the live model (20/20 on 28 Nov 2026)
```

## Files

| File | Does |
|---|---|
| `roster.py` | reads the .xlsx, lists everything wrong with it |
| `engine.py` | the whole RSVP loop: `tick()` runs every 30 s |
| `parse.py` | Gemini reply reader, validated into a fixed shape |
| `mail.py` | Gmail send (SMTP) and read (IMAP) |
| `app.py` | upload page + starts the loop |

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
