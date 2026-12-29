"""SC-94: job alerts to a person's own devices (web push), and by email for someone with no device on (design SC-95).

One WebAlerts per collector run. It reads who has which devices once, sends pushes as alerts are delivered, and holds the
emails until the end so there is one per person per run. ntfy is unchanged and handled by scheduler/notify.py."""
import html
import os

import requests

import config
import webpush
from dashboard.pay_line import pay_line
from db.db import (count_alert_emails_today, delete_push_endpoint, delete_queued_alert_emails, get_conn,
                   get_push_subscriptions_by_user, get_queued_alert_emails, queue_alert_email, record_alert_email,
                   users_emailed_within)

RESEND_URL = "https://api.resend.com/emails"
DAILY_EMAIL_CAP = 50   # all people together. Sign-in links use the same account (100 a day on the free plan).
EMAIL_GAP_HOURS = 3    # at most one alert email per person in this long; roles found in between wait for the next one.


def emails_on():
    """The email backup is off until ALERT_EMAILS=1 is set, so nothing new is sent to anyone by surprise."""
    return os.environ.get("ALERT_EMAILS") == "1"


def short_pay(pay):
    """"$150k–$188k" for a yearly range in thousands; otherwise the job card's own pay line; "" for none."""
    if not pay:
        return ""
    low, high, currency, period = pay.get("min"), pay.get("max"), pay.get("currency"), pay.get("period")
    if currency == "USD" and period in (None, "year") and low and high and float(low) >= 10000 and float(low) != float(high):
        return f"${round(float(low) / 1000)}k–${round(float(high) / 1000)}k"
    return pay_line({"pay_min": low, "pay_max": high, "pay_currency": currency, "pay_period": period})


def names(postings):
    """"Northwind Health, Juniper Labs and Fieldstone." (at most three, then how many more)."""
    seen = list(dict.fromkeys(p["company"] for p in postings))
    if len(seen) > 3:
        return f"{', '.join(seen[:3])} and {len(seen) - 3} more."
    if len(seen) > 1:
        return f"{', '.join(seen[:-1])} and {seen[-1]}."
    return f"{seen[0]}."


def new_jobs_message(postings):
    """(title, body, path) for one push about these new jobs."""
    if len(postings) == 1:
        p = postings[0]
        details = " · ".join(x for x in ((p.get("location") or "").strip(), short_pay(p.get("pay"))) if x)
        body = f"{details}. I think this one fits." if details else "I think this one fits."
        return f"{p['title']} · {p['company']}", body, f"/a/{p['token']}?open=1" if p.get("token") else "/"
    token = next((p["token"] for p in postings if p.get("token")), None)  # the tap is counted; `all=1` lands on the list
    return f"{len(postings)} new roles that fit", names(postings), f"/a/{token}?all=1" if token else "/"


def checkin_message(items):
    if len(items) == 1:
        item = items[0]
        title = (f"Should I close your {item['company']} application?" if item["level"] >= 3
                 else f"Did you hear back from {item['company']}?")
        return title, f"You applied {item['days']} days ago. Tap to tell me."
    return f"Any word on {len(items)} applications?", names(items)


def email_content(postings):
    """(subject, text, html) for the one email a person with no device gets after a run."""
    count = len(postings)
    subject = "1 new role that fits" if count == 1 else f"{count} new roles that fit"
    heading = f"I found {subject}."
    base = config.BASE_URL
    footer = "You're getting this because alerts aren't on for any of your devices. Turn them on in Settings and these emails stop."
    lines, rows = [heading, ""], []
    for p in postings:
        link = f"{base}/a/{p['token']}?open=1" if p.get("token") else p["url"]
        where = " · ".join(x for x in ((p.get("location") or "").strip(), pay_line(
            {"pay_min": (p.get("pay") or {}).get("min"), "pay_max": (p.get("pay") or {}).get("max"),
             "pay_currency": (p.get("pay") or {}).get("currency"), "pay_period": (p.get("pay") or {}).get("period")})) if x)
        lines += [p["company"], p["title"]] + ([where] if where else []) + [link, ""]
        rows.append(
            '<div style="padding:14px 0; border-top:1px solid #e2e0db;">'
            f'<p style="margin:0; font-size:13px; color:#5f5e5a;">{html.escape(p["company"])}</p>'
            f'<p style="margin:0; font-size:17px; font-weight:600;"><a href="{html.escape(link)}" '
            f'style="color:#355447; text-decoration:underline;">{html.escape(p["title"])}</a></p>'
            f'<p style="margin:0; font-size:14px; line-height:1.5; color:#5f5e5a;">{html.escape(where)}</p></div>')
    lines += [f"See them in Scout: {base}/", "", footer, f"{base}/?settings=1"]
    body = (
        '<!DOCTYPE html><html lang="en"><body style="margin:0; padding:0; background:#efeeea;">'
        f'<div style="display:none; max-height:0; overflow:hidden;">{html.escape(names(postings))}</div>'
        '<div style="background:#efeeea; font-family:\'Albert Sans\',Helvetica,Arial,sans-serif; font-weight:500; '
        'padding:24px 16px 40px; text-align:left;"><div style="max-width:600px; margin:0 auto;">'
        '<div style="background:#fefdfd; border:1px solid #e2e0db; border-radius:12px; padding:32px;">'
        '<h1 style="margin:0 0 16px; font-family:Fraunces,Georgia,\'Times New Roman\',serif; font-weight:400; '
        f'font-size:30px; line-height:1.2; color:#292824;">{html.escape(heading)}</h1>{"".join(rows)}'
        f'<p style="margin:16px 0;"><a href="{html.escape(base)}/" style="display:inline-block; background:#355447; '
        'color:#faf9f7; text-decoration:none; font-size:16px; font-weight:600; padding:14px 24px; border-radius:8px;">'
        'See them in Scout</a></p><p style="margin:0; font-size:14px; line-height:1.5; color:#5f5e5a;">'
        'Each title opens the role in Scout. I send one of these after a search finds something new, never one per job.'
        '</p></div><p style="margin:16px 0 0; padding:0 8px; font-size:14px; line-height:1.5; color:#5f5e5a;">'
        "You're getting this because alerts aren't on for any of your devices. Turn them on in "
        f'<a href="{html.escape(base)}/?settings=1" style="color:#355447;">Settings</a> and these emails stop.</p>'
        '</div></div></body></html>')
    return subject, "\n".join(lines), body


def _send_email(to, subject, text, body):
    resp = requests.post(RESEND_URL, headers={"Authorization": f"Bearer {os.environ['RESEND_API_KEY']}"}, timeout=10,
                         json={"from": os.environ.get("RESEND_FROM") or "Scout <onboarding@resend.dev>", "to": [to],
                               "subject": subject, "text": text, "html": body})
    resp.raise_for_status()


class WebAlerts:
    def __init__(self, devices=None, emails=None):
        self.devices = devices or {}   # user_id -> [subscription]
        self.emails = emails or {}     # user_id -> address
        self.waiting = {}              # user_id -> postings for the end-of-run email
        self.gone = set()
        self.failed = 0

    @classmethod
    def load(cls, conn, users):
        """Never stops a run: with no key, or no table yet, there are simply no devices."""
        devices = {}
        if webpush.configured():
            try:
                devices = get_push_subscriptions_by_user(conn)
            except Exception as e:  # noqa: BLE001
                conn.rollback()
                print(f"reading alert devices failed: {type(e).__name__}")
        # Someone still on ntfy already gets every alert there, so is never emailed as well.
        return cls(devices, {u["id"]: u.get("email") for u in users if not u.get("ntfy_topic")})

    def wants(self, user_id):
        """Does a new job for this person need a private link for a push or an email?"""
        return user_id in self.devices or (emails_on() and bool(self.emails.get(user_id)))

    def push(self, user_id, title, body, path):
        """Send to every device this person turned on. True if at least one took it."""
        sent = False
        for sub in list(self.devices.get(user_id, ())):
            result = webpush.send(sub, title, body, path)
            if result == "sent":
                sent = True
            elif result == "gone":
                self.gone.add(sub["endpoint"])
                self.devices[user_id] = [s for s in self.devices[user_id] if s["endpoint"] != sub["endpoint"]]
            else:
                self.failed += 1
        return sent

    def new_jobs(self, user_id, postings):
        if not postings:
            return
        if self.devices.get(user_id):
            if self.push(user_id, *new_jobs_message(postings)):
                return
        if emails_on() and self.emails.get(user_id):  # no device, or none took it: the email backup
            self.waiting.setdefault(user_id, []).extend(postings)

    def finish(self, health_alerts):
        """At the end of a run: send the emails that are due and forget devices that are gone. Never raises."""
        if not (self.waiting or self.gone or self.failed or emails_on()):
            return
        if self.failed:
            health_alerts.append(f"Web push failed {self.failed} time(s) this run.")
            self.failed = 0
        try:
            conn = get_conn()
            try:
                for endpoint in self.gone:
                    delete_push_endpoint(conn, endpoint)
                conn.commit()
                self.gone = set()
                self._send_emails(conn, health_alerts)
            finally:
                conn.close()
        except Exception as e:  # noqa: BLE001
            print(f"finishing alerts failed: {type(e).__name__}")
            health_alerts.append(f"Alert emails or device clean-up failed this run: {type(e).__name__}.")

    def _send_emails(self, conn, health_alerts):
        """One email per person, at most every EMAIL_GAP_HOURS. Roles that have to wait are kept in alert_email_queue."""
        if not emails_on() and not self.waiting:
            return
        if not os.environ.get("RESEND_API_KEY"):
            if self.waiting:
                health_alerts.append("Alert emails are on but the collector has no RESEND_API_KEY.")
                self.waiting = {}
            return
        queued = get_queued_alert_emails(conn)
        if not (self.waiting or queued):
            conn.commit()
            return
        cap = int(os.environ.get("ALERT_EMAIL_DAILY_CAP") or DAILY_EMAIL_CAP)
        sent_today, recent = count_alert_emails_today(conn), users_emailed_within(conn, EMAIL_GAP_HOURS)
        failed, over_cap = 0, 0
        for user_id in sorted(set(self.waiting) | set(queued)):
            fresh = self.waiting.pop(user_id, [])
            address, held_ids, held = queued.get(user_id) or (self.emails.get(user_id), [], [])
            # A held role stays until it is emailed, even if the person has a device: it is held because that device did
            # not take it. Turning alerts on clears the queue (dashboard/alerts.py).
            if not address:
                delete_queued_alert_emails(conn, held_ids)
            elif user_id in recent or sent_today >= cap:
                over_cap += 1 if fresh and user_id not in recent else 0
                queue_alert_email(conn, user_id, fresh)
            else:
                try:
                    _send_email(address, *email_content(held + fresh))
                except Exception as e:  # noqa: BLE001 - never print the address
                    print(f"alert email failed: {type(e).__name__}")
                    failed += 1 if fresh else 0
                    queue_alert_email(conn, user_id, fresh)  # nothing is lost: it goes with the next try
                else:
                    delete_queued_alert_emails(conn, held_ids)
                # A try counts, sent or refused, so a refusal waits 3 hours instead of being retried every run.
                record_alert_email(conn, user_id)
                sent_today += 1
            conn.commit()
        if failed:
            health_alerts.append(f"Alert email failed for {failed} person(s) this run; it is tried again in {EMAIL_GAP_HOURS} hours.")
        if over_cap:
            health_alerts.append(f"Alert email limit of {cap} a day reached: {over_cap} person(s) waiting.")
