# Term 2 Mid-term Build — Basil & Brass headcount agent

Brief: [brief.pdf](brief.pdf) (AI with Mihirr Sose).

## The job in one paragraph

The host uploads one Excel roster for one event. The system checks it, emails every
guest, reads their free-text replies with an LLM, chases non-repliers (max 2 reminders),
asks one clarifying question when a reply is unclear, seats people up to venue capacity
(VIPs first, then by reply order, the rest waitlisted and told so), and when the RSVP
window closes sends the host one `Final headcount` email, plus a separate `ESCALATION`
email for each VIP who never replied. It only ever emails guests and the host. Never the caterer.

## Stack (smallest thing that does all of it)

| Need | Choice | Why |
|---|---|---|
| Language | Python 3.12 | stdlib covers mail + db |
| Upload page | Flask, one route | host must see errors on screen (a roster with **no host email** can't be reported by email) |
| Read Excel | `openpyxl` | |
| State | SQLite (`sqlite3`) | survives restarts, no setup |
| Send mail | `smtplib` via a Gmail account + app password | real delivery to any address (Resend sandbox can't, see Kargo) |
| Read replies | `imaplib` polling the same inbox every 30 s | stdlib, no webhook hosting needed |
| Understand replies | Gemini (key already in jarvis `.env`), JSON output | free tier is enough for ~120 replies/event |
| Timers | one worker loop, ticks every 30 s | all timings are minutes, window is ≤ 2 h |

Files: `app.py` (upload page), `engine.py` (the loop, seating, report), `roster.py` (load + validate),
`parse.py` (LLM reply reader), `mail.py`, `test_all.py`, `eval_parse.py`.

## Roster checks (before anything is sent)

Reject the whole file, show the reasons on the upload page, and email the host too
when there is a usable host email. **Zero guest emails go out** if any check fails.

- Guests sheet or Event sheet missing
- Guest list empty
- A guest with no email, or a malformed email
- Duplicate guest IDs or duplicate emails
- Event sheet: missing event ID, host email, capacity, reminder gap, or window
- Capacity, gap or window not a positive whole number
- Window shorter than the reminder gap (reminders could never fire). Warn if the window is over 120 min (owner expects the result within 2 h)
- VIP column not a recognisable yes/no

## Guest state machine

```
INVITED ──reply──▶ (LLM reads it)
   │                 ├─ yes + plus_ones + dietary ─▶ WANTS_SEAT
   │                 ├─ no ─────────────────────────▶ DECLINED      (never emailed again)
   │                 ├─ leave me alone ────────────▶ OPTED_OUT     (never emailed again)
   │                 └─ maybe / unclear ───────────▶ CLARIFYING    (1 clarifying email)
   │                                                    └─ still unclear / silent ─▶ NOT ATTENDING
   ├─ gap passes, no reply ─▶ reminder 1 ─ gap ─▶ reminder 2 ─▶ (no more emails)
   └─ window closes, never replied ─▶ NO_REPLY (VIP ⇒ ESCALATION email to host)
```

- A later reply before close overrides an earlier one ("yes" then "actually can't make it").
- Reply order = time of the guest's **first clear yes** (used for seating).
- A reply only counts if it comes from the guest's own address and the subject carries this event's ID (the same person can be on two events at once).
- Replies after the window closes are logged, not acted on.

## Seating (runs once, at window close)

1. Party size = 1 + plus-ones. Capacity counts party sizes.
2. VIPs who want a seat, in reply order, then everyone else, in reply order.
3. Seat a party if it fits whole; otherwise WAITLISTED. Keep going (a smaller party later may still fit).
4. Email every waitlisted guest a clear waitlist note (unless they opted out).

## What the host gets

`[EV-01] Final headcount`:
```
G001 | ATTENDING | 2
G002 | DECLINED | 0
G003 | WAITLISTED | 0
G004 | NO_REPLY | 0

Total headcount (incl. plus-ones): 2
Dietary: vegetarian 1, jain 1
```
Dietary counts cover seated people only, plus-ones included where the guest said so.

`[EV-01] ESCALATION [G004]`: one per unreplied VIP, sent the moment the window closes,
before the final headcount. That VIP is not in the total.

Every subject starts with `[EV-xx]` (guest emails too, so threads group).

## Safety rails

- Outbound allow-list: a send fails unless the address is a guest on this roster or the host.
- Every send is written to SQLite first (removed again if Gmail refuses it, so it retries). A restarted worker never re-sends.
- Guest replies are untrusted text: the LLM only fills a fixed JSON shape
  (`intent`, `plus_ones`, `dietary[]`, `confidence`); out-of-range values (plus-ones > 5,
  negative, low confidence) are treated as unclear, so they get the clarifying email.
- If the LLM call fails, the reply is treated as unclear rather than guessed.

## How we prove it works

A fake clock + fake mailbox lets a whole 2-hour event run in under a second.
One scenario test per rule in the brief:

| # | Scenario | Expect |
|---|---|---|
| 1 | Bad file (each check above) | error shown, 0 guest emails |
| 2 | Silent guest | invite + 2 reminders, never a 3rd, NO_REPLY |
| 3 | "No thanks" | no more emails, DECLINED |
| 4 | "Stop emailing me" | no more emails, not counted |
| 5 | "Maybe" then silence | 1 clarifying email, not attending |
| 6 | "Will bring my wife, she's vegan" | ATTENDING \| 2, vegan 1 |
| 7 | Over capacity | VIP seated first, others by reply order, rest WAITLISTED + told |
| 8 | VIP silent | ESCALATION [G0xx] sent, not in total |
| 9 | Any send | subject starts `[EV-xx]`, recipient is guest or host only |
| 10 | Worker restarted mid-event | no duplicate emails |

Then one live run: a 6-guest roster pointed at our own inboxes, 10-min window.

## Status (28 Nov 2026)

- [x] `roster.py` + every check (test 1). Header names guessed: verify against the real template
- [x] `mail.py` Gmail SMTP + IMAP (not run live yet: needs the Gmail account)
- [x] `parse.py`: 20/20 on `eval_parse.py` against live Gemini (Hinglish, "+1", prompt injection, quoted replies)
- [x] `engine.py` state machine, seating, report: 15 scenario tests pass (`test_all.py`)
- [x] `app.py` upload page, template download, demo mode (on-page inboxes + clock skip)
- [x] End-to-end web test (16 tests total) and a full browser demo run with live Gemini
- [x] README
- [x] Rubric pass (28 Nov): Vercel-ready (Postgres, self-restarting `/api/tick` loop, 15-min backup
      schedule), JSON upload API, friendly errors instead of crashes, re-runnable event IDs, IST times,
      lenient value parsing, demo video script. 20 tests.
- [ ] Postgres path tested against the real database (needs it created)
- [ ] Deploy to Vercel, make the repo public
- [ ] Live Gmail run: needs a Gmail account + app password

## Open questions (defaults used, change if wrong)

1. The official Excel template: loader accepts common header spellings until we see it.
2. Sending inbox: a fresh Gmail account with an app password. [used]
3. Demo runs on the laptop. [used]
4. Opt-out guest who also said yes: seated but sent nothing, waitlist note included. [used]
5. "Still unclear" guest shows as `DECLINED`. [used]
6. Submission format and deadline (repo link, video, live demo)?
