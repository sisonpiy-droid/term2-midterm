"""Gmail over SMTP (send) and IMAP (read replies). Needs GMAIL_USER + GMAIL_APP_PASSWORD."""
import email
import email.policy
import email.utils
import imaplib
import os
import re
import smtplib
import time
from email.message import EmailMessage


class Gmail:
    def __init__(self, user=None, password=None):
        self.user = user or os.environ["GMAIL_USER"]
        self.password = password or os.environ["GMAIL_APP_PASSWORD"]

    def send(self, to, subject, body):
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.user, to, subject
        msg.set_content(body)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
            s.login(self.user, self.password)
            s.send_message(msg)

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
