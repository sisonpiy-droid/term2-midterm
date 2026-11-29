"""Gmail over SMTP (send) and IMAP (read replies). Needs GMAIL_USER + GMAIL_APP_PASSWORD."""
import email
import html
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


AUTO_SUBJECT = re.compile(r"(?i)^\s*(re:\s*)?(automatic reply|auto[- ]?reply|autoreply|out of office|"
                          r"undeliverable|delivery status notification|mail delivery)")


def is_automatic(msg):
    """Out-of-office replies, bounces and mailing-list noise are not a guest's answer."""
    if str(msg["Auto-Submitted"] or "no").strip().lower() != "no":
        return True
    if msg["X-Autoreply"] or msg["X-Autorespond"] or msg["X-Failed-Recipients"]:
        return True
    if str(msg["Precedence"] or "").strip().lower() in ("bulk", "junk", "auto_reply", "list"):
        return True
    return bool(AUTO_SUBJECT.match(str(msg["Subject"] or "")))


def arrival_time(parts):
    """When the server received the mail (IMAP INTERNALDATE) as epoch seconds, or None. Looks in every
    piece of the FETCH response, since a server may put it before or after the message literal."""
    for p in parts:
        found = imaplib.Internaldate2tuple(p[0] if isinstance(p, tuple) else p)
        if found:
            return time.mktime(found)
    return None


def read_message(raw, uid, own_address, received=None):
    """Raw RFC822 bytes -> {msg_id, from, subject, body, at}, or None for mail that can't be a reply:
    our own sent mail, automatic replies and bounces. `at` is when the mail ARRIVED (IMAP INTERNALDATE),
    not the sender's Date header, which can be wrong by hours."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    sender = email.utils.parseaddr(str(msg["From"] or ""))[1].lower()
    if sender == own_address.lower() or is_automatic(msg):
        return None
    part = msg.get_body(preferencelist=("plain", "html"))
    body = part.get_content() if part else ""
    if part is not None and part.get_content_type() == "text/html":
        body = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", body)
        body = html.unescape(re.sub(r"<[^>]+>", " ", body))
    at = received
    if at is None:
        try:
            at = email.utils.parsedate_to_datetime(str(msg["Date"])).timestamp()
        except Exception:
            at = time.time()
    return {"msg_id": str(msg["Message-ID"] or f"uid-{uid}"), "from": sender,
            "subject": str(msg["Subject"] or ""), "body": body, "at": at}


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
                try:
                    parts = [p for p in m.uid("FETCH", str(uid), "(INTERNALDATE RFC822)")[1] if p]
                    raw = parts[0][1]  # the message itself is the literal of the first part
                    received = arrival_time(parts)
                    got = read_message(raw, uid, self.user, received)
                    if got:
                        out.append(got)
                except Exception as e:  # one unreadable message must not block every reply behind it
                    print(f"skipping unreadable message uid {uid}: {e!r}")
                last = uid
            return out, last
