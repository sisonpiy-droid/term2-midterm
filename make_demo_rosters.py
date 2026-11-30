"""Builds the two files for the demo video from YOUR real inbox addresses.

    python make_demo_rosters.py HOST GUEST1 GUEST2 GUEST3 GUEST4 GUEST5 [GUEST6]

Each address must be a separate inbox you can open (a reply has to come FROM the address on the roster).
Writes demo_bad.xlsx (one invalid email, so it is rejected) and demo_good.xlsx (the real run).
Roles: GUEST1 Asha (VIP, replies yes + husband), GUEST2 Ben (VIP, stays silent), GUEST3 Farid (Hinglish, party of 3),
GUEST4 Dev ("maybe", then yes), GUEST5 Esha ("stop emailing me"), GUEST6 Chitra (declines; optional)."""
import sys

import roster

NAMES = [("Asha Rao", "Yes"), ("Ben Cole", "Yes"), ("Farid Khan", "No"), ("Dev Patel", "No"),
         ("Esha Gupta", "No"), ("Chitra Nair", "No")]
EVENT = ["EV-DEMO1", "Harvest Table Dinner", 4, None, 2, 8]  # capacity 4, reminder gap 2 min, window 8 min


def main(argv):
    if len(argv) not in (6, 7):
        sys.exit(__doc__)
    host, guests = argv[0], argv[1:]
    seen = [a.lower() for a in argv]
    if len(set(seen)) != len(seen):
        sys.exit("Every address must be different: a guest's reply has to come from their own inbox.")
    rows = [[f"G{i + 1:03}", n, guests[i], vip] for i, (n, vip) in enumerate(NAMES[:len(guests)])]
    event = EVENT[:3] + [host] + EVENT[4:]
    roster.workbook(rows, event).save("demo_good.xlsx")
    bad = [r[:] for r in rows]
    bad[3][2] = "dev.patel-at-gmail"  # an invalid email: the file must be rejected and nobody emailed
    roster.workbook(bad, event).save("demo_bad.xlsx")
    print("Wrote demo_bad.xlsx and demo_good.xlsx for", EVENT[0])
    print("Expected result: Asha 2 seats, Dev 1 seat (3 of 4), Farid waitlisted (party of 3 does not fit),")
    print("Ben NO_REPLY + escalation, Esha and Chitra DECLINED. Dietary: vegan 1.")


if __name__ == "__main__":
    main(sys.argv[1:])
