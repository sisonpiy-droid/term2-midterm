"""Gmail over SMTP (send) and IMAP (read replies). Needs GMAIL_USER + GMAIL_APP_PASSWORD."""
import email
import email.policy
import email.utils
import imaplib
import os
import re
import smtplib
import time
from contextlib import closing
from email.message import EmailMessage


class DemoMail:
    """No real email: sent and received mail live in a table and show on the web page.
    Used when GMAIL_USER is not set, so the whole flow can be tried in a browser."""

    mailbox_id = "demo"

    def __init__(self, connect, clock=time.time):
        self.connect, self.clock = connect, clock  # connect: () -> engine DB connection (has demo_mail)

    def _run(self, sql, args=()):
        with closing(self.connect()) as db, db:
            cur = db.execute(sql, args)
            rows = cur.fetchall() if sql.lstrip().startswith("SELECT") else []
            return [tuple(r[i] for i in range(len(r))) for r in rows]

    def send(self, to, subject, body):
        self._run("INSERT INTO demo_mail(dir,addr,subject,body,at) VALUES('out',?,?,?,?)",
                  (to, subject, body, self.clock()))

    def reply(self, sender, subject, body):
        self._run("INSERT INTO demo_mail(dir,addr,subject,body,at) VALUES('in',?,?,?,?)",
                  (sender.lower(), subject, body, self.clock()))

    def fetch(self, after_uid):
        rows = self._run("SELECT id, addr, subject, body, at FROM demo_mail WHERE dir='in' AND id>? "
                         "ORDER BY id", (after_uid or 0,))
        if after_uid is None:  # same contract as Gmail: first run skips what's already there
            return [], max((r[0] for r in rows), default=0)
        msgs = [{"msg_id": f"demo-{i}", "from": a, "subject": s, "body": b, "at": t} for i, a, s, b, t in rows]
        return msgs, max((r[0] for r in rows), default=after_uid)

    def mailbox(self, addr):
        return self._run("SELECT dir, subject, body, at FROM demo_mail WHERE addr=? ORDER BY id", (addr,))


class Gmail:
    def __init__(self, user=None, password=None):
        self.user = user or os.environ["GMAIL_USER"]
        self.password = (password or os.environ["GMAIL_APP_PASSWORD"]).replace(" ", "")
        self.mailbox_id = "gmail:" + self.user.lower()
        self.smtp = None  # kept open between sends: 120 invites shouldn't mean 120 logins

    def send(self, to, subject, body):
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = f"Basil & Brass Events <{self.user}>", to, subject
        msg.set_content(body)
        for attempt in (1, 2):
            try:
                if self.smtp is None:
                    self.smtp = smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30)
                    self.smtp.login(self.user, self.password)
                self.smtp.send_message(msg)
                return
            except (smtplib.SMTPException, OSError):
                self.smtp = None  # stale or dropped connection: reconnect once
                if attempt == 2:
                    raise

    def fetch(self, after_uid):
        """Inbox messages with UID > after_uid -> ([{msg_id, from, subject, body, at}], last_uid).
        after_uid None (first ever run) skips everything already in the inbox."""
        with imaplib.IMAP4_SSL("imap.gmail.com", timeout=30) as m:
            m.login(self.user, self.password)
            m.select("INBOX", readonly=True)  # readonly: opening Gmail in a browser can't hide replies
            uids = [int(u) for u in m.uid("SEARCH", None, "ALL")[1][0].split()]
            if after_uid is None:
                return [], max(uids, default=0)
            out, last = [], after_uid
            for uid in (u for u in uids if u > after_uid):
                raw = m.uid("FETCH", str(uid), "(RFC822)")[1][0][1]
                msg = email.message_from_bytes(raw, policy=email.policy.default)
                part = msg.get_body(preferencelist=("plain", "html"))
                body = part.get_content() if part else ""
                if part is not None and part.get_content_type() == "text/html":
                    body = re.sub(r"<[^>]+>", " ", body)
                try:
                    at = email.utils.parsedate_to_datetime(msg["Date"]).timestamp()
                except Exception:
                    at = time.time()
                out.append({"msg_id": msg["Message-ID"] or f"uid-{uid}",
                            "from": email.utils.parseaddr(msg["From"] or "")[1].lower(),
                            "subject": str(msg["Subject"] or ""), "body": body, "at": at})
                last = uid
            return out, last
