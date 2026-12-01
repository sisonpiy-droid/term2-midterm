# Demo video guide: script, setup and checklist (target 3 min 50 s, hard limit 4 min)

The video must show the app working end to end, with the mails, explained in your own voice (20 marks).
The lines under **Say** are prompts. Read them once, then say them your own way.

---

## 1. What the video proves (every part, one place)

| # | Part of the brief | Where it is shown | Segment |
|---|---|---|---|
| 1 | The live link opens, no login | Home page in the browser | 1 |
| 2 | The Excel template and its two sheets | Template opened in Excel | 2 |
| 3 | An invalid file is rejected with a clear error, and no guest is emailed | Bad upload, then host's "Roster problem" mail, then an empty guest inbox | 3 |
| 4 | A valid file starts the run, every guest is invited once | Good upload, event page, invitation mail | 4, 5 |
| 5 | Every subject starts with `[EV-xx]` | Visible in every mail | all |
| 6 | Replies in free text are understood (yes, plus-ones, dietary, Hinglish) | Replies sent, event page updates | 6 |
| 7 | An unclear reply gets exactly one clarifying email | Dev says "maybe", clarifying mail arrives, Dev answers | 6 |
| 7b | Every clear yes gets a reply back (the system answers the replies) | Asha's and Dev's "Thank you for your reply" mails | 6 |
| 8 | A guest who declines or opts out is never emailed again | Esha's and Chitra's inboxes hold only the invitation | 9 |
| 9 | At most two reminders for guests who stay silent | Ben's inbox with two reminders | 7 |
| 10 | Plus-ones take seats, VIPs first, then reply order | Seats on the event page, final headcount | 6, 8 |
| 11 | A party that does not fit is waitlisted and told | Farid's "Waitlist update" mail | 9 |
| 12 | A silent VIP is escalated to the host only | `ESCALATION [G002]` in the host inbox | 8 |
| 13 | Final headcount in the exact format, with total and dietary counts | Host inbox, `Final headcount` mail | 8 |
| 14 | The caterer is never contacted | Last line of the final mail, plus you say it | 8, 11 |
| 15 | Scripts can use it (API) | `/docs`, `/api/events/EV-DEMO1/headcount` | 9, 10 |
| 16 | Public GitHub repo, same code deployed on Vercel, tests | GitHub, terminal (55 passed), Vercel deployment | 10 |

---

## 2. Prerequisites (do all of this before you press record)

### 2.1 Inboxes (the most important part)
A guest's reply is matched to the guest by the **address it is sent from**, so every address on the roster must be a
separate inbox that you can open and reply from. You need:

- **1 host inbox** (receives the Roster problem mail, the escalation and the final headcount).
- **5 guest inboxes** (6 if you can). Examples: your Gmail, your MESA school email, a second Gmail you create for this,
  a family member's or friend's inbox that you can open on camera with their permission.
- A `+tag` alias such as `name+g1@gmail.com` does **not** work for replying: Gmail sends it from `name@gmail.com`.
- Put each inbox in its own **Chrome profile** (or an InPrivate window) so you can switch with one click. Sign in
  to all of them before you start. Nothing but these inboxes should be visible on screen.

Guests reply to the system's own inbox (the invitation comes from **Basil & Brass Events**), simply by pressing **Reply**.
Keep the subject as it is: it contains `[EV-DEMO1]`.

### 2.2 Tools
| Need | Use | Why |
|---|---|---|
| Screen and voice recorder | **Clipchamp** (built into Windows 11, free) or **OBS Studio** | Records the whole screen and your microphone. Clipchamp also joins the two takes and exports 1080p. |
| Microphone | A headset or phone earbuds, in a quiet room | Clear voice matters more than anything else on screen. |
| Excel (or Google Sheets) | To open `basil_brass_guest_list.xlsx` | Segment 2. |
| Chrome with profiles | One profile per inbox, plus one for the app, GitHub and Vercel | Fast switching. |
| PowerShell | Open in the `term2-midterm` folder | Segment 10 (tests). |
| Windows focus mode | `Win + N`, Do not disturb on | No notification pop-ups in the video. |

Screen: 1920 x 1080, browser zoom 125 percent so the text is readable on a phone. Close every other tab and hide the
bookmarks bar.

### 2.3 Files (two commands)
Replace the placeholders with your real addresses. Each must be different.

```powershell
cd C:\Users\sison\Desktop\coding\term2-midterm
.venv\Scripts\python make_demo_rosters.py HOST GUEST1 GUEST2 GUEST3 GUEST4 GUEST5 GUEST6
```

This writes `demo_bad.xlsx` (Dev's email is invalid, so it must be rejected) and `demo_good.xlsx` (the real run:
event `EV-DEMO1`, capacity 4, reminder gap 2 minutes, RSVP window 8 minutes). Only 5 guests? Leave out `GUEST6`
(Chitra) and say the "declines" rule out loud instead.

Roles in the roster:

| ID | Guest | VIP | What they do on camera | Expected result |
|---|---|---|---|---|
| G001 | Asha Rao | Yes | "Yes! I'll bring my husband, he's vegan." | ATTENDING, 2 seats, vegan |
| G002 | Ben Cole | Yes | Says nothing | NO_REPLY, plus an escalation to the host |
| G003 | Farid Khan | No | "haan aa raha hoon, 3 log hain hum, ek ko nut allergy hai" | WAITLISTED (a party of 3 does not fit) and told |
| G004 | Dev Patel | No | "maybe, let me check", then to the clarifying mail: "ok yes, just me" | ATTENDING, 1 seat |
| G005 | Esha Gupta | No | "Please stop emailing me." | DECLINED, never emailed again |
| G006 | Chitra Nair | No | "Sorry, can't make it." | DECLINED, never emailed again |

Expected Final headcount (check yours against this):

```
G001 | ATTENDING | 2
G002 | NO_REPLY | 0
G003 | WAITLISTED | 0
G004 | ATTENDING | 1
G005 | DECLINED | 0
G006 | DECLINED | 0

Total headcount (incl. plus-ones): 3
Venue capacity: 4
Guests: 2 attending, 2 declined, 1 waitlisted, 1 no reply
VIPs with no reply (see the separate ESCALATION emails): G002

Dietary requirements:
vegan: 1
```

### 2.4 Check the system, then rehearse once
1. Open https://term2-midterm.vercel.app/api/health. You want `"ok":true`, `"mode":"email"`,
   `"reply_reader_configured":true`, `"open_events":0`.
2. Do one **full dry run** with the same files, replying from the real inboxes, all the way to the final headcount.
   It costs about 20 emails (Gmail allows about 500 a day) and proves the reader, Gmail and your inboxes all work today.
3. First mail from a new sender can land in **Spam**. Look there, press **Not spam**, and it will not happen again.
4. The dry run leaves an event on the public home page. Re-uploading `EV-DEMO1` later is fine (it starts fresh and the
   old run is archived), but if you want the list clean, ask me and I will clear it before you record.
5. Never show: your Gmail app password, Vercel environment values, anyone else's private mail.

### 2.5 Time you need
About 10 min setup, 15 min dry run, 6 min for take 1, an 8 min wait, 3 min for take 2, 10 min to join, export and upload.

---

## 3. How to record: two takes, one video

The RSVP window is 8 minutes, so you cannot show the final mail in one continuous take of 4 minutes. Record two takes
and join them (Clipchamp: drag both clips on the timeline, export 1080p).

- **Take 1 (segments 1 to 7)**: live from the home page until Ben's second reminder arrives. Stop recording.
- **Wait** until about 8 minutes after you uploaded `demo_good.xlsx`. The window closes by itself.
- **Take 2 (segments 8 to 11)**: record the host inbox and the rest. Say "the window has now closed" at the start.

Speak at a calm pace, about 2 words per second. If a segment runs long, shorten the narration, never the mails.

---

## 4. The script

### Segment 1 | 0:00 to 0:15 | What it is  (Take 1)
**On screen:** https://term2-midterm.vercel.app, the home page. Scroll slowly past "Know exactly who is coming" and the numbers strip.
**Say:** "Hi, I'm Piyush. Basil & Brass Events organises client dinners, and one headcount in three came out wrong, which cost
the caterer's bill another 40 to 60 thousand rupees each time. I built an agent that takes the guest list, chases every
guest on email, and gives the host one reliable headcount. This is the live site, no login."

### Segment 2 | 0:15 to 0:30 | The template
**On screen:** Click **Download template**. Open it in Excel. Show the *Start here* sheet, then the **Guests** sheet
(`guest_id, name, email, vip`) with the VIP dropdown, then the **Event** sheet (`event_id, event_name, venue_capacity,
host_email, reminder_gap_minutes, rsvp_window_minutes`).
**Say:** "The host fills in two sheets: the guests, and the event with the venue capacity, how long to wait between reminders
and how long the RSVP window stays open. The template checks emails and numbers as you type."

### Segment 3 | 0:30 to 0:55 | A bad file is rejected, nobody is emailed
**On screen:** Upload `demo_bad.xlsx` on the home page. The red box appears: "Not accepted. No guest was emailed" and
"Guest G004 (row 5) has an invalid email". Switch to the **host inbox**: open `[EV-DEMO1] Roster problem: nothing was sent`.
Switch to a **guest inbox**: nothing there.
**Say:** "First, a broken file. One guest has an invalid email. The site lists exactly what is wrong, the host gets the same list
by email, and no guest is contacted. Nothing starts until the file is clean."

### Segment 4 | 0:55 to 1:20 | A good file starts the run
**On screen:** Upload `demo_good.xlsx`. The green box says "EV-DEMO1 started". Click through to the event page: six guests
INVITED, the countdown to the close, seats 0 of 4.
**Say:** "Now the real file. The event starts, the window is eight minutes for the demo, capacity four seats. This page updates
by itself: every guest, their state, and every email sent. Let's see what the guests received."

### Segment 5 | 1:20 to 1:35 | The invitation mail
**On screen:** Guest inbox (Asha): open `[EV-DEMO1] Invitation: Harvest Table Dinner`. Show the header, the event title with the "Please reply by" chip,
the three numbered questions (are you coming, who are you bringing, dietary needs), the example reply and the footer.
Point at the subject starting with `[EV-DEMO1]`. Then open Asha's "Thank you for your reply" mail: it shows a small table of what was recorded.
**Say:** "Every guest gets one invitation, and every subject starts with the event ID. It asks three things: are you coming,
who are you bringing, and any dietary needs. They just reply in their own words."

### Segment 6 | 1:35 to 2:20 | Replies in plain words
**On screen:** Send the replies, one inbox at a time, pressing **Reply** on the invitation. Show two on camera in full, the rest quickly:
1. Asha: "Yes! I'll bring my husband, he's vegan."
2. Farid: "haan aa raha hoon, 3 log hain hum, ek ko nut allergy hai"
3. Dev: "maybe, let me check" (then open the clarifying mail `[EV-DEMO1] Please confirm your attendance` and answer "ok yes, just me")
4. Esha: "Please stop emailing me."
5. Chitra: "Sorry, can't make it."
Ben sends nothing. After Asha's and Dev's yes, open their inboxes again: each has a `[EV-DEMO1] Thank you for your reply` mail
(party size and dietary needs recorded). Esha and Chitra get no such mail. Then go back to the event page and show states
changing (about 30 seconds after each reply).
**Say:** "Guests answer however they like. An AI model reads each reply into a fixed shape: attending or not, how many plus-ones,
dietary needs. This one is Hinglish and it still works. Every clear yes gets an answer back that says what we recorded: Asha's party of two, her vegan
need. Dev said 'maybe', so he gets one clarifying email, only one, and when he answers it counts and he is thanked too. Esha asked us to stop, so she is never emailed again. If a guest stays unclear after the clarifying
email, they simply count as not attending."

### Segment 7 | 2:20 to 2:35 | Reminders
**On screen:** Ben's inbox: two `[EV-DEMO1] Reminder: please RSVP for Harvest Table Dinner` mails, the second one arriving
about 4 minutes after the upload. The event page shows Ben with 2 reminders. **Stop Take 1.**
**Say:** "Ben is a VIP who has not replied. Guests who stay silent get a reminder after the gap the host chose, and a second one,
never a third."

### Segment 8 | 2:35 to 3:10 | The window closes: the host's mails  (Take 2)
**On screen:** Host inbox. Open `[EV-DEMO1] ESCALATION [G002]`, then `[EV-DEMO1] Final headcount`. Point at: one line per guest
in the format `G001 | ATTENDING | 2`, the total including plus-ones (3), capacity (4), the guest counts, the dietary list
(vegan: 1), and the last line "No message has been sent to the caterer."
**Say:** "The window has closed. The host gets two kinds of mail. Because Ben is a silent VIP, there is a separate escalation,
and he is left out of the count so the host decides. Then the final headcount: one line per guest, the total with plus-ones,
and the dietary counts. Asha and her husband take two seats, Dev one. Farid's party of three would not fit in the seat left,
so he is waitlisted, and his nut allergy is not counted. VIPs are seated first, then guests in the order they replied. And the
caterer is never contacted."

### Segment 9 | 3:10 to 3:25 | Waitlist, declined guests, the page and the API
**On screen:** Farid's inbox: `[EV-DEMO1] Waitlist update`. Esha's and Chitra's inboxes: only the invitation. The event page now
shows "closed" and the same final headcount. Open `https://term2-midterm.vercel.app/api/events/EV-DEMO1/headcount` (plain text).
Briefly show `/docs`.
**Say:** "Farid was told he is on the waitlist. Esha and Chitra declined, and they got nothing more. The same result is on the
page and over the API, with a documented upload endpoint so another system can use this too."

### Segment 10 | 3:25 to 3:50 | Under the hood: code, tests, deployment
**On screen:** GitHub repo (public): files and the README's "Verify it yourself" table. Terminal: run
`.venv\Scripts\python test_all.py`, it ends with `55 passed` in about 10 seconds. Vercel dashboard: the production deployment
from the `main` branch, same commit as GitHub. Then the `/api/health` page.
**Say:** "It is a Python app on Vercel, with Gmail for sending and reading mail, a Postgres database, and Gemini for reading
replies. Every email is recorded before it is sent, so a restart can never send one twice. There are 55 automated tests for
every rule, a public GitHub repo, and Vercel deploys straight from it, so what you see live is the code in the repo."

### Segment 11 | 3:50 to 4:00 | Wrap up
**On screen:** Back on the home page, hero visible.
**Say:** "So: upload one Excel file, guests reply in plain words, and the host gets one reliable headcount, with no caterer
involved and nobody chased by hand. Thanks for watching."

---

## 5. If something goes wrong while recording

| Problem | Do this |
|---|---|
| An invitation is not in the inbox | Check **Spam** and press **Not spam**. The loop sends within about 20 seconds. |
| A reply does not change the page | Wait up to a minute (the system reads the inbox every 20 seconds). Make sure you pressed **Reply** from the same address that is on the roster. |
| The state stays INVITED for one guest after a minute | You replied from a different address than the roster. Reply again from the correct inbox. |
| `reply_reader_configured` is false or replies are never read | The reply reader's key is out of quota. Tell me before recording and I will fix it. |
| Wrong or missing reminder | The first one comes 2 minutes after the upload, the second after 4 (the gap you set). A guest who has already replied gets none. |
| You made a mistake mid-take | Stop, upload `demo_good.xlsx` again. If the event is still open with the same file, nothing changes; to restart cleanly use a new event ID or wait for it to close. |

## 6. After recording
1. Export 1080p from Clipchamp. Check the length is under 4 minutes and the voice is clear.
2. Upload to **YouTube as Unlisted**, or to **Google Drive with "Anyone with the link: Viewer"**.
3. Open the link in a **private window** while signed out. If it asks you to log in, the video scores 0, so fix the sharing first.
4. Submit four links, each checked in a private window: the app (https://term2-midterm.vercel.app), the GitHub repo
   (https://github.com/sisonpiy-droid/term2-midterm), the Vercel deployment (same app link), and the video.
5. Add a short text next to the video link, in case it cannot be watched: "Shows the upload with a bad then a good file,
   invitations, free-text replies including Hinglish, one clarifying email, reminders, a waitlist notice, the VIP escalation
   and the final headcount email, then the code, 55 passing tests and the Vercel deployment."
