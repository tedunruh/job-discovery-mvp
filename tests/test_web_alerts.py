"""SC-94: what an alert says, who gets a push or an email, and the move off ntfy (no network or database)."""
import os
import unittest
from datetime import datetime, timezone
from unittest import mock

from scheduler import checkin_push, run_collectors as rc, web_alerts

SUB = {"endpoint": "https://fcm.googleapis.com/x", "p256dh": "p", "auth": "a"}
JOB = {"company": "Northwind Health", "title": "Senior Product Designer", "url": "https://jobs.example/1", "token": "tk",
       "location": "Remote, US", "pay": {"min": 150000, "max": 188000, "currency": "USD", "period": "year"}}


def job(company, **kw):
    return dict(JOB, company=company, **kw)


class Words(unittest.TestCase):
    def test_one_job(self):
        self.assertEqual(web_alerts.new_jobs_message([JOB]), (
            "Senior Product Designer · Northwind Health", "Remote, US · $150k–$188k. I think this one fits.", "/a/tk?open=1"))

    def test_one_job_with_no_place_or_pay(self):
        self.assertEqual(web_alerts.new_jobs_message([job("X", location=None, pay=None, token=None)])[1:],
                         ("I think this one fits.", "/"))

    def test_several_jobs_are_one_push(self):
        title, body, path = web_alerts.new_jobs_message([job("Northwind Health"), job("Juniper Labs"), job("Fieldstone")])
        self.assertEqual((title, body, path), ("3 new roles that fit", "Northwind Health, Juniper Labs and Fieldstone.", "/a/tk?all=1"))
        self.assertEqual(web_alerts.new_jobs_message([job("A", token=None), job("B", token=None)])[2], "/")
        self.assertEqual(web_alerts.names([job(n) for n in "ABCDE"]), "A, B, C and 2 more.")

    def test_the_email_escapes_what_a_board_wrote(self):
        subject, text, body = web_alerts.email_content([job("A<b>", title="<script>x</script>")])
        self.assertEqual(subject, "1 new role that fits")
        self.assertNotIn("<script>", body)
        self.assertIn("/a/tk?open=1", text)


class WhoGetsWhat(unittest.TestCase):
    def web(self, devices=None):
        return web_alerts.WebAlerts(devices or {}, {1: "a@example.test"})

    def test_a_device_gets_a_push_and_no_email(self):
        web = self.web({1: [SUB]})
        with mock.patch.dict(os.environ, {"ALERT_EMAILS": "1"}), \
             mock.patch.object(web_alerts.webpush, "send", return_value="sent") as send:
            web.new_jobs(1, [JOB])
        self.assertEqual((send.call_count, web.waiting), (1, {}))

    def test_no_device_waits_for_one_email_only_when_emails_are_on(self):
        web = self.web()
        with mock.patch.dict(os.environ, {"ALERT_EMAILS": ""}):
            web.new_jobs(1, [JOB])
        self.assertEqual(web.waiting, {})
        with mock.patch.dict(os.environ, {"ALERT_EMAILS": "1"}):
            web.new_jobs(1, [JOB])
            web.new_jobs(1, [job("Juniper Labs")])
        self.assertEqual(len(web.waiting[1]), 2)

    def finish(self, web, queued=None, recent=(), sent_today=0, cap="50", refuse=False):
        """web.finish() with the database faked: what was sent, held for later and forgotten."""
        alerts, names = [], ("get_queued_alert_emails", "users_emailed_within", "count_alert_emails_today",
                             "queue_alert_email", "delete_queued_alert_emails", "record_alert_email", "_send_email", "get_conn")
        returns = {"get_queued_alert_emails": queued or {}, "users_emailed_within": set(recent), "count_alert_emails_today": sent_today}
        with mock.patch.dict(os.environ, {"ALERT_EMAILS": "1", "RESEND_API_KEY": "test", "ALERT_EMAIL_DAILY_CAP": cap}):
            patches = {n: mock.patch.object(web_alerts, n) for n in names}
            fakes = {n: p.start() for n, p in patches.items()}
            try:
                for n, value in returns.items():
                    fakes[n].return_value = value
                if refuse:
                    fakes["_send_email"].side_effect = ValueError("refused")
                web.finish(alerts)
            finally:
                for p in patches.values():
                    p.stop()
        return fakes, alerts

    def test_the_daily_limit_holds_email_for_later(self):
        web = self.web()
        web.waiting = {1: [JOB]}
        fakes, alerts = self.finish(web, sent_today=2, cap="2")
        fakes["_send_email"].assert_not_called()
        self.assertEqual(fakes["queue_alert_email"].call_args.args[1:], (1, [JOB]))
        self.assertIn("limit", alerts[0])

    def test_one_email_every_three_hours_and_the_rest_waits(self):
        web = self.web()
        web.waiting = {1: [JOB]}
        fakes, alerts = self.finish(web, recent={1})
        fakes["_send_email"].assert_not_called()
        self.assertEqual(fakes["queue_alert_email"].call_args.args[1:], (1, [JOB]))
        self.assertEqual(alerts, [])

    def test_held_roles_go_out_with_the_next_email_even_on_a_quiet_run(self):
        held = job("Juniper Labs")
        fakes, _ = self.finish(self.web(), queued={1: ("a@example.test", [7], [held])})
        fakes["_send_email"].assert_called_once()
        self.assertIn("Juniper Labs", fakes["_send_email"].call_args.args[2])
        self.assertEqual(fakes["delete_queued_alert_emails"].call_args.args[1], [7])
        fakes["record_alert_email"].assert_called_once()

    def test_a_role_held_for_a_failing_device_survives_a_quiet_run(self):
        web = self.web({1: [SUB]})  # a new run: nothing says the push failed last time
        fakes, _ = self.finish(web, queued={1: ("a@example.test", [7], [JOB])}, recent={1})
        fakes["delete_queued_alert_emails"].assert_not_called()
        fakes["_send_email"].assert_not_called()

    def test_a_gone_device_is_forgotten_and_not_tried_again(self):
        web = self.web({1: [SUB]})
        with mock.patch.object(web_alerts.webpush, "send", return_value="gone") as send:
            web.new_jobs(1, [JOB])
            web.new_jobs(1, [JOB])
        self.assertEqual(send.call_count, 1)
        with mock.patch.object(web_alerts, "get_conn"), mock.patch.object(web_alerts, "delete_push_endpoint") as delete:
            web.finish([])
        self.assertEqual(delete.call_args.args[1], SUB["endpoint"])

    def test_a_dead_only_device_falls_back_to_email_and_keeps_every_role(self):
        web = self.web({1: [SUB]})
        with mock.patch.dict(os.environ, {"ALERT_EMAILS": "1"}), \
             mock.patch.object(web_alerts.webpush, "send", return_value="gone"):
            web.new_jobs(1, [JOB])
            web.new_jobs(1, [job("Juniper Labs")])
        self.assertEqual((len(web.waiting[1]), web.devices[1]), (2, []))
        fakes, _ = self.finish_with_devices_deleted(web)
        fakes["_send_email"].assert_called_once()

    def finish_with_devices_deleted(self, web):
        with mock.patch.object(web_alerts, "delete_push_endpoint"):
            return self.finish(web)

    def test_a_device_that_refuses_gets_the_email_instead(self):
        web = self.web({1: [SUB]})
        with mock.patch.dict(os.environ, {"ALERT_EMAILS": "1"}), \
             mock.patch.object(web_alerts.webpush, "send", return_value="failed"):
            web.new_jobs(1, [JOB])
        fakes, _ = self.finish(web)
        fakes["_send_email"].assert_called_once()

    def test_a_refused_email_keeps_every_role_and_waits(self):
        web, held = self.web(), job("Juniper Labs")
        web.waiting = {1: [JOB]}
        fakes, alerts = self.finish(web, queued={1: ("a@example.test", [7], [held])}, refuse=True)
        fakes["delete_queued_alert_emails"].assert_not_called()
        self.assertEqual(fakes["queue_alert_email"].call_args.args[1:], (1, [JOB]))
        fakes["record_alert_email"].assert_called_once()  # so it is not retried until the 3 hours are up
        self.assertIn("tried again", alerts[-1])

    def test_ntfy_still_goes_out_as_before(self):
        web = mock.Mock()
        with mock.patch.object(rc, "notify_new_postings", return_value=True) as ntfy:
            rc._deliver({1: {"ntfy_topic": "t", "postings": [JOB]}}, [], web)
        ntfy.assert_called_once()
        web.new_jobs.assert_called_once()


class Sending(unittest.TestCase):
    def test_an_unset_secret_still_sends_from_a_real_address(self):
        # A workflow passes an unset secret as "", which a default argument would not replace.
        with mock.patch.dict(os.environ, {"RESEND_API_KEY": "test", "RESEND_FROM": ""}), \
             mock.patch.object(web_alerts.requests, "post") as post:
            web_alerts._send_email("a@example.test", "s", "t", "h")
        self.assertIn("@resend.dev", post.call_args.kwargs["json"]["from"])


class CheckIns(unittest.TestCase):
    NOW = datetime(2026, 12, 28, 18, 0, tzinfo=timezone.utc)

    def candidate(self, topic):
        return {"user_id": 1, "posting_id": 5, "ntfy_topic": topic, "checkin_pushed_on": None, "company_name": "Juniper Labs",
                "title": "Designer", "stage": "waiting", "posting_status": "open", "heard_at": None,
                "heard_not_yet_at": None, "close_not_yet_at": None, "checkin_pushes": 0,
                "applied_at": datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)}

    def test_someone_off_ntfy_is_reached_on_their_device(self):
        web = mock.Mock(devices={1: [SUB]})
        web.push.return_value = True
        with mock.patch.object(checkin_push, "get_checkin_candidates", return_value=[self.candidate(None)]), \
             mock.patch.object(checkin_push, "ensure_alert_token", return_value="tk"), \
             mock.patch.object(checkin_push, "notify_checkins") as ntfy, \
             mock.patch.object(checkin_push, "mark_checkins_pushed") as mark:
            checkin_push.send(mock.Mock(), {}, [], now=self.NOW, web=web)
        ntfy.assert_not_called()
        mark.assert_called_once()
        self.assertEqual(web.push.call_args.args[1:], ("Did you hear back from Juniper Labs?",
                                                       "You applied 7 days ago. Tap to tell me.", "/a/tk/checkin"))


class WhoIsEmailed(unittest.TestCase):
    def test_someone_still_on_ntfy_is_never_emailed_as_well(self):
        users = [{"id": 1, "email": "a@example.test", "ntfy_topic": "t"}, {"id": 2, "email": "b@example.test", "ntfy_topic": None}]
        with mock.patch.object(web_alerts.webpush, "configured", return_value=False), \
             mock.patch.dict(web_alerts.os.environ, {"ALERT_EMAILS": "1"}):
            web = web_alerts.WebAlerts.load(mock.Mock(), users)
            web.new_jobs(1, [JOB])
            web.new_jobs(2, [JOB])
        self.assertEqual(list(web.waiting), [2])


class DeviceOnlyCheckins(unittest.TestCase):
    def send(self, topic):
        web = mock.Mock(devices={1: [SUB]})
        web.push.return_value = False
        with mock.patch.object(checkin_push, "get_checkin_candidates", return_value=[CheckIns().candidate(topic)]), \
             mock.patch.object(checkin_push, "ensure_alert_token", return_value="tk"), \
             mock.patch.object(checkin_push, "notify_checkins", return_value=False), \
             mock.patch.object(checkin_push, "mark_checkins_pushed") as sent, \
             mock.patch.object(checkin_push, "mark_checkin_tried") as tried:
            checkin_push.send(mock.Mock(), {}, [], now=CheckIns.NOW, web=web)
        return sent.call_count, tried.call_count

    def test_a_refusing_device_is_tried_once_a_day_and_ntfy_every_run(self):
        self.assertEqual(self.send(None), (0, 1))
        self.assertEqual(self.send("t"), (0, 0))


class AlertLink(unittest.TestCase):
    def open(self, signed_in_as):
        from dashboard import app as dapp
        client = dapp.app.test_client()
        client.set_cookie(dapp.SESSION_COOKIE, "s")
        with mock.patch.object(dapp, "get_conn"), mock.patch.object(dapp, "log_event"), \
             mock.patch.object(dapp, "get_alert_target", return_value=(1, 5, "https://jobs.example/1")), \
             mock.patch.object(dapp, "get_session_user", return_value=(signed_in_as, False)):
            return client.get("/a/tk?open=1").headers["Location"]

    def test_your_own_alert_opens_inside_scout_and_anyone_else_goes_to_the_posting(self):
        self.assertTrue(self.open(1).endswith("/?job=5"))
        self.assertEqual(self.open(2), "https://jobs.example/1")

    def test_one_push_for_several_jobs_goes_to_the_list_and_names_no_job(self):
        from dashboard import app as dapp
        client = dapp.app.test_client()
        with mock.patch.object(dapp, "get_conn"), mock.patch.object(dapp, "log_event") as log, \
             mock.patch.object(dapp, "get_alert_target", return_value=(1, 5, "https://jobs.example/1")):
            where = client.get("/a/tk?all=1").headers["Location"]
        self.assertTrue(where.endswith("/"), where)
        self.assertEqual(log.call_args.args[1:], (1, "opened_alert", None))


if __name__ == "__main__":
    unittest.main()
