# Demo video script (about 4 minutes)

Record the screen and talk over it in your own words. The lines below are prompts, not a script
to read out.

**Before recording**
- Make a copy of `sample_roster.xlsx`. Change the guest emails to 4–5 inboxes you can open
  (your own, friends', or `you+g1@gmail.com`-style aliases). Make one of them a VIP who will
  NOT reply. Set the host email to an inbox you can show. Use a new event ID (e.g. `EV-DEMO1`),
  reminder gap `2`, window `8`.
- Have the live app, the host inbox and one or two guest inboxes open in tabs.

| Time | Show | Say |
|---|---|---|
| 0:00 | The home page, then the brief | Basil & Brass gets the headcount wrong for 1 event in 3, and each time the caterer over-orders by ₹40–60k. The goal: upload a guest list, get a reliable headcount and dietary summary back, with nobody chasing guests. |
| 0:25 | Download the template, open it in Excel | The template explains itself: VIP dropdown, email checks, red highlights for repeated emails. |
| 0:50 | Upload a broken file (delete the host email) | The page lists exactly what's wrong, and no guest gets anything. Show the JSON from `/api/upload` too, if you like. |
| 1:10 | Upload the real roster | Invitations go out at once. Every subject starts with the event ID. |
| 1:25 | A guest inbox: reply "will bring my wife, she's vegetarian" | Replies are in plain words; Gemini reads them into a fixed shape and anything doubtful counts as unclear. |
| 1:45 | Another guest: reply "maybe, let me check" | An unclear reply gets exactly one clarifying email. Reply to it clearly, or leave it. |
| 2:05 | Another guest: reply "please stop emailing me" | They're never emailed again. |
| 2:15 | The event page (it updates by itself) | Each guest's state updates live: reminders sent, plus-ones, dietary. |
| 2:35 | Wait for close (or cut) | When the window closes: the silent VIP triggers `ESCALATION [Gxxx]` to the host, waitlisted guests are told, and the host gets the final headcount. |
| 3:00 | Host inbox: Final headcount | One line per guest in the exact format, total including plus-ones, dietary counts. The caterer is never contacted. |
| 3:20 | Code / README | How it runs on Vercel: a loop that keeps itself going, Postgres for state, every email recorded so nothing is sent twice; 46 automated tests. |
| 3:45 | | Wrap up. |

Tip: if you don't want to wait for the window, record the opening on the live site with an
8-minute window, then cut straight to the final emails.
