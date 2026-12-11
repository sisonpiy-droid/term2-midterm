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
import urllib.parse
from contextlib import closing
from email.message import EmailMessage


BRAND, BRAND_DARK, AMBER = "#1e5b45", "#154333", "#e2a22e"
COMPANY = "Basil & Brass Events"
# (subject prefix, small label above the title, words to drop from the front of the title)
KINDS = [
    ("Invitation", "You are invited", ""),
    ("Reminder", "RSVP reminder", "please rsvp for "),
    ("Please confirm your attendance", "One quick question", ""),
    ("Thank you for your reply", "RSVP received", ""),
    ("Waitlist update", "Waitlist update", ""),
    ("RSVP window closed", "RSVP window closed", ""),
]
WITH_DEADLINE = ("You are invited", "RSVP reminder", "One quick question")


def _heading(subject):
    """'[EV-01] Reminder: please RSVP for Harvest Dinner' -> ('RSVP reminder', 'Harvest Dinner')."""
    s = re.sub(r"^\s*\[[^\]]+\]\s*", "", subject or "")
    for kind, label, strip in KINDS:
        if s.startswith(kind + ":"):
            title = s[len(kind) + 1:].strip()
            if strip and title.lower().startswith(strip):
                title = title[len(strip):]
            return label, title
    return COMPANY, s


def html_email(text, subject=""):
    """One of our plain-text guest emails as a branded HTML email. Tables and inline styles, because mail
    clients ignore style sheets; a small <style> adds dark mode where it is supported. Every piece of text
    from the plain version is escaped, nothing else is interpolated."""
    esc = html.escape
    label, title = _heading(subject)
    blocks = text.strip().replace("\r\n", "\n").split("\n\n")
    deadline = re.search(r"\b\d{1,2}:\d{2} [AP]M IST(?: \(\d{2}:\d{2} UTC\))?", text)
    preheader = ""
    parts = []
    for i, block in enumerate(blocks):
        lines = block.split("\n")
        if all(re.match(r"\s+\d\.\s", ln) for ln in lines):  # the numbered questions
            rows = "".join(
                '<tr class="q"><td width="34" valign="top" style="padding:0 0 12px"><div class="badge" style="width:26px;'
                f'height:26px;line-height:26px;border-radius:13px;background:#e2efe8;color:{BRAND_DARK};font-weight:700;'
                f'font-size:13px;text-align:center">{re.match(r"\s+(\d)", ln).group(1)}</div></td>'
                f'<td valign="top" class="ink" style="padding:2px 0 12px;font-size:16px;line-height:1.5;color:#13201a">'
                f'{esc(re.sub(r"^\s+\d\.\s", "", ln))}</td></tr>' for ln in lines)
            parts.append(f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
                         f'style="margin:6px 0 10px">{rows}</table>')
        elif all(re.match(r"\s{2}[A-Za-z][A-Za-z ]*:\s{2}\S", ln) for ln in lines):  # "  Label:  value" summary
            rows = "".join(
                f'<tr><td class="muted rb" style="padding:11px 16px;border-top:{"0" if k == 0 else "1px solid #dbe3dd"};'
                f'font-size:14px;color:#52625a">{esc(ln.split(":", 1)[0].strip())}</td>'
                f'<td class="ink rb" align="right" style="padding:11px 16px;'
                f'border-top:{"0" if k == 0 else "1px solid #dbe3dd"};font-size:15px;font-weight:600;color:#13201a">'
                f'{esc(ln.split(":", 1)[1].strip())}</td></tr>' for k, ln in enumerate(lines))
            parts.append('<table role="presentation" width="100%" cellpadding="0" cellspacing="0" class="box" '
                         'style="margin:6px 0 22px;border:1px solid #dbe3dd;border-radius:12px;border-collapse:separate;'
                         f'background:#f6f8f5;overflow:hidden">{rows}</table>')
        elif block.startswith("For example:"):
            parts.append(f'<div class="tint" style="margin:6px 0 22px;padding:14px 18px;background:#f6f8f5;'
                         f'border-left:3px solid {AMBER};border-radius:0 10px 10px 0;font-style:italic;color:#3d4d44;'
                         f'font-size:15px;line-height:1.55">{esc(block[len("For example:"):].strip())}</div>')
        elif block.startswith("Warm regards,"):
            rest = "".join(f'<div class="muted" style="font-size:14px;color:#52625a">{esc(ln)}</div>' for ln in lines[2:])
            parts.append(f'<div style="margin-top:30px;font-size:16px"><div class="ink" style="color:#26352d">{esc(lines[0])}'
                         f'</div><div class="ink" style="margin-top:2px;font-weight:700;color:#13201a">{esc(lines[1])}</div>'
                         f'{rest}</div>' if len(lines) > 1 else f"<p>{esc(block)}</p>")
        else:
            if i == 1 and not preheader:
                preheader = re.split(r"(?<=[.!?])\s", " ".join(lines))[0][:140]
            parts.append('<p class="ink" style="margin:0 0 18px;font-size:16px;line-height:1.6;color:#26352d">'
                         + "<br>".join(esc(ln) for ln in lines) + "</p>")
    chip = ""
    if deadline and label in WITH_DEADLINE:
        chip = (f'<div class="chip" style="display:inline-block;margin-top:16px;padding:7px 14px;border-radius:999px;'
                f'background:#fbf0d8;color:#6b4a0c;font-size:13px;font-weight:700">Please reply by {esc(deadline.group(0))}</div>')
    pre = esc(preheader) + "&nbsp;&zwnj;" * 40
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        '<meta name="color-scheme" content="light dark"><meta name="supported-color-schemes" content="light dark">'
        f'<title>{esc(title or COMPANY)}</title><style>'
        '@media (prefers-color-scheme:dark){.bg{background:#0e1612!important}.card{background:#141f1a!important;border-color:#24342c!important}'
        '.ink{color:#e7efe9!important}.muted{color:#9bb0a5!important}.tint,.box{background:#101a15!important;border-color:#24342c!important}'
        '.badge{background:#17291f!important;color:#a9dfc3!important}.chip{background:#2b2410!important;color:#f3cf85!important}'
        '.rule{border-color:#24342c!important}.rb{border-top-color:#24342c!important}.eb{color:#7cc4a1!important}}'
        '</style></head>'
        '<body class="bg" style="margin:0;padding:0;background:#eef2ee;font-family:-apple-system,\'Segoe UI\',Roboto,Helvetica,Arial,sans-serif">'
        f'<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent;font-size:1px;line-height:1px">{pre}</div>'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" class="bg" style="background:#eef2ee">'
        '<tr><td align="center" style="padding:28px 12px 36px">'
        '<table role="presentation" width="600" cellpadding="0" cellspacing="0" class="card" style="max-width:600px;width:100%;'
        'background:#ffffff;border:1px solid #dbe3dd;border-radius:16px;border-collapse:separate;overflow:hidden">'
        f'<tr><td height="4" style="height:4px;line-height:4px;font-size:0;background:{AMBER}">&nbsp;</td></tr>'
        f'<tr><td style="padding:22px 34px;background:{BRAND}"><span style="font-size:21px;font-weight:700;letter-spacing:-.01em;'
        f'color:#ffffff">Basil &amp; Brass</span> <span style="font-size:12px;font-weight:700;letter-spacing:.18em;color:{AMBER};'
        'text-transform:uppercase;padding-left:6px">Events</span></td></tr>'
        '<tr><td style="padding:34px 34px 6px">'
        f'<div class="eb" style="font-size:12px;font-weight:700;letter-spacing:.16em;text-transform:uppercase;color:{BRAND}">{esc(label)}</div>'
        f'<div class="ink" style="margin-top:8px;font-size:28px;line-height:1.2;font-weight:700;letter-spacing:-.02em;color:#13201a">'
        f'{esc(title)}</div>{chip}</td></tr>'
        '<tr><td style="padding:22px 34px 0"><div class="rule" style="border-top:1px solid #dbe3dd"></div></td></tr>'
        f'<tr><td style="padding:24px 34px 34px">{"".join(parts)}</td></tr>'
        '</table>'
        '<table role="presentation" width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%">'
        '<tr><td class="muted" align="center" style="padding:20px 18px 0;font-size:12px;line-height:1.6;color:#6d7d75">'
        f'You are receiving this email because you were invited to {esc(title or "an event")} by {esc(COMPANY)}.<br>'
        'Reply to this email to RSVP. Please keep the subject line as it is, so we can match your answer to the event.<br>'
        'To stop hearing from us about this event, reply &ldquo;stop&rdquo; and we will not contact you again.<br>'
        f'<span style="display:inline-block;margin-top:8px">{esc(COMPANY)} &middot; Client dinners and offsites &middot; Pune, India</span>'
        '</td></tr></table>'
        '</td></tr></table></body></html>')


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
        """Plain text only. Used for the host's emails, which must stay exactly machine-readable."""
        self._deliver(self._build(to, subject, body))

    def send_rich(self, to, subject, body):
        """Plain text plus a branded HTML version. Used for the emails guests read."""
        self._deliver(self._build(to, subject, body, html_email(body, subject)))

    def _build(self, to, subject, body, html_body=None):
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = f"Basil & Brass Events <{self.user}>", to, subject
        msg["Reply-To"] = f"Basil & Brass Events <{self.user}>"
        msg.set_content(body)
        if html_body:
            msg.add_alternative(html_body, subtype="html")
            # what a real sender adds to bulk-style mail: clients show an "Unsubscribe" link, and using it sends a
            # reply that says "stop" under this event's own subject, which the agent already understands
            stop = urllib.parse.quote
            msg["List-Unsubscribe"] = (f"<mailto:{self.user}?subject={stop('Re: ' + subject)}"
                                       f"&body={stop('Please stop emailing me.')}>")
        return msg

    def _deliver(self, msg):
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

    def check(self):
        """Can we log in to Gmail right now, for sending (SMTP) and for reading (IMAP)? Nothing is sent or read.
        Used by /api/health?deep=1. Only the kind of failure is reported, never a message or a secret."""
        out = {}
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as s:
                s.login(self.user, self.password)
            out["smtp"] = True
        except Exception as e:
            out["smtp"], out["smtp_error"] = False, type(e).__name__
        try:
            with imaplib.IMAP4_SSL("imap.gmail.com", timeout=15) as m:
                m.login(self.user, self.password)
                m.select("INBOX", readonly=True)
            out["imap"] = True
        except Exception as e:
            out["imap"], out["imap_error"] = False, type(e).__name__
        return out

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
