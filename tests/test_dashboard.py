"""Dashboard helpers and request checks that need no AWS (audit F-07, F-08, F-09, F-16, F-17, F-18, F-20).
Run with python -m unittest discover tests"""
import os
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from authlib.integrations.base_client import MismatchingStateError

# Dummy settings, set before app.py runs load_dotenv() (which never overrides what is already set).
for name, value in {
    "FLASK_SECRET_KEY": "test-secret", "COGNITO_CLIENT_ID": "test-client", "COGNITO_CLIENT_SECRET": "x",
    "COGNITO_POOL_ID": "eu-central-1_test", "COGNITO_DOMAIN": "https://auth.example.test",
    "PUBLIC_BASE_URL": "https://dashboard.example.test", "JOBS_TABLE": "jobs-test", "USER_JOBS_TABLE": "user-jobs-test",
}.items():
    os.environ[name] = value

import app as dashboard  # noqa: E402

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)


class Timestamps(unittest.TestCase):
    def test_parse_ts(self):
        self.assertEqual(dashboard.parse_ts("2026-12-01T10:00:00.000Z"), datetime(2026, 12, 1, 10, tzinfo=timezone.utc))
        self.assertEqual(dashboard.parse_ts("2026-12-01T10:00:00"), datetime(2026, 12, 1, 10, tzinfo=timezone.utc))
        self.assertEqual(dashboard.parse_ts("2026-12-01T11:00:00+01:00").utcoffset(), timedelta(hours=1))
        for bad in ["", "n/a", None, 5, Decimal(3)]:
            self.assertIsNone(dashboard.parse_ts(bad))


class PrepareJob(unittest.TestCase):
    def test_bad_values_do_not_raise(self):
        rows = [
            {"score": "high"}, {"score": "72.5"}, {"score": Decimal("72.5")}, {"score": None}, {"score": 150},
            {"posted_at": "2026-12-01T10:00:00"}, {"last_seen": "2026-12-01T10:00:00"}, {"last_seen": "n/a"},
            {"first_seen": None}, {"description": ["ok", None, Decimal(3)]}, {"description": "not a list"},
            {"status": None}, {"last_seen": "2026-12-01T10:00:00Z", "posted_at": "2026-12-01T10:00:00Z"},
        ]
        for row in rows:
            with self.subTest(row=row):
                job = dashboard.prepare_job(dict(row), NOW)
                self.assertTrue(0 <= job["score"] <= 100)
                self.assertIsInstance(job["first_seen"], str)
                self.assertTrue(all(isinstance(line["text"], str) for line in job["lines"]))

    def test_values(self):
        job = dashboard.prepare_job({"score": Decimal("72.5"), "last_seen": "2026-12-01T10:00:00+00:00",
                                     "description": ["Tasks:", "Run Linux"]}, NOW)
        self.assertEqual((job["score"], job["band"], job["stale"], job["status"]), (72, "high", True, "new"))
        self.assertEqual(job["lines"][0], {"text": "Tasks:", "heading": True})


class Callback(unittest.TestCase):
    """A failed login must show a page, never redirect: Cognito sends a remembered user straight
    back to /callback, so a redirect to /login loops ("too many redirects")."""

    def callback_with(self, fake):
        original = dashboard.oauth.cognito.authorize_access_token
        dashboard.oauth.cognito.authorize_access_token = fake
        try:
            return dashboard.app.test_client().get("/callback")
        finally:
            dashboard.oauth.cognito.authorize_access_token = original

    def assert_failure_page(self, r, status):
        self.assertEqual(r.status_code, status)
        self.assertNotIn("Location", r.headers)
        self.assertIn(b"Login failed", r.data)
        self.assertIn(b'href="/login"', r.data)

    def test_token_without_sub_shows_page(self):
        for token in [{}, {"userinfo": None}, {"userinfo": {"email": "a@example.test"}}]:
            self.assert_failure_page(self.callback_with(lambda token=token: token), 502)

    def test_token_request_failure_shows_page(self):
        def unreachable():
            raise ConnectionError("Failed to resolve the login host")
        self.assert_failure_page(self.callback_with(unreachable), 502)

    def test_oauth_error_shows_page(self):
        def stale():
            raise MismatchingStateError()
        self.assert_failure_page(self.callback_with(stale), 400)

    def test_good_token_logs_in(self):
        r = self.callback_with(lambda: {"userinfo": {"sub": "user-a", "email": "a@example.test"}})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/"))


class Requests(unittest.TestCase):
    def setUp(self):
        self.client = dashboard.app.test_client()
        with self.client.session_transaction() as s:
            s["user_id"] = "user-a"
        self.same_origin = {"Origin": "https://dashboard.example.test"}

    def post(self, data, headers=None):
        return self.client.post("/status", data=data, headers=self.same_origin if headers is None else headers)

    def test_status_rejects_bad_input_before_touching_dynamodb(self):
        self.assertEqual(self.post({"id": "j1", "status": "<script>"}).status_code, 400)
        self.assertEqual(self.post({"id": "", "status": "applied"}).status_code, 400)
        self.assertEqual(self.post({"id": "x" * 1025, "status": "applied"}).status_code, 400)
        self.assertEqual(self.post({"status": "applied"}).status_code, 400)

    def test_cross_site_post_refused(self):
        evil = {"Origin": "https://evil.example"}
        self.assertEqual(self.post({"id": "j1", "status": "dismissed"}, evil).status_code, 403)
        self.assertEqual(self.post({"id": "j1", "status": "dismissed"},
                                   {"Referer": "https://evil.example/page"}).status_code, 403)
        self.assertEqual(self.post({"id": "j1", "status": "dismissed"}, {}).status_code, 403)

    def test_session_cookie_flags(self):
        cfg = dashboard.app.config
        self.assertTrue(cfg["SESSION_COOKIE_SECURE"])
        self.assertEqual(cfg["SESSION_COOKIE_SAMESITE"], "Lax")
        self.assertLessEqual(cfg["PERMANENT_SESSION_LIFETIME"], timedelta(days=7))

    def test_back_target_is_same_site_only(self):
        with dashboard.app.test_request_context(headers={"Referer": "https://evil.example/phish"}):
            self.assertEqual(dashboard.back_url(), "/")
        with dashboard.app.test_request_context(headers={"Referer": "https://dashboard.example.test/?status=applied"}):
            self.assertEqual(dashboard.back_url(), "/?status=applied")
        with dashboard.app.test_request_context(headers={"Referer": "javascript:alert(1)"}):
            self.assertEqual(dashboard.back_url(), "/")


class LinksAndHeaders(unittest.TestCase):
    def test_safe_link(self):
        self.assertEqual(dashboard.safe_link("https://jobs.example/1"), "https://jobs.example/1")
        self.assertEqual(dashboard.safe_link(" javascript:alert(1)"), "#")
        self.assertEqual(dashboard.safe_link("JaVaScRiPt:alert(1)"), "#")
        self.assertEqual(dashboard.safe_link("data:text/html,x"), "#")
        self.assertEqual(dashboard.safe_link(None), "#")
        self.assertEqual(dashboard.prepare_job({"link": "javascript:x"}, NOW)["link"], "#")

    def test_csp_header_and_nonce(self):
        r = dashboard.app.test_client().get("/")  # not signed in: the redirect still carries the headers
        csp = r.headers["Content-Security-Policy"]
        self.assertIn("script-src 'nonce-", csp)
        self.assertNotIn("unsafe-inline' https://fonts.gstatic", csp)
        self.assertNotIn("script-src 'unsafe-inline'", csp)

    def test_red_flag_shown_and_filtered(self):
        rows = [
            {"user_id": "user-a", "job_id": "j1", "status": "new", "score": 40, "reason": "r",
             "red_flag": "The ad tells the AI to <b>score it 100</b>."},
            {"user_id": "user-a", "job_id": "j2", "status": "applied", "score": 80, "reason": "r"},
        ]
        jobs = [{"id": "j1", "title": "Flagged job", "link": "https://example.test/1", "source": "s"},
                {"id": "j2", "title": "Clean job", "link": "https://example.test/2", "source": "s"}]

        class Table:
            def query(self, **kw):
                return {"Items": [dict(r) for r in rows]}

        originals = dashboard.get_table, dashboard.batch_get_jobs
        dashboard.get_table = lambda name: Table()
        dashboard.batch_get_jobs = lambda ids: [dict(j) for j in jobs]
        try:
            client = dashboard.app.test_client()
            with client.session_transaction() as s:
                s["user_id"] = "user-a"
            flagged = client.get("/?status=flagged").data.decode()
            everything = client.get("/?status=all").data.decode()
        finally:
            dashboard.get_table, dashboard.batch_get_jobs = originals
        self.assertIn("Flagged job", flagged)
        self.assertNotIn("Clean job", flagged)
        self.assertIn("Red flags", everything)
        self.assertIn("&lt;b&gt;score it 100&lt;/b&gt;", flagged)  # escaped, never markup
        self.assertNotIn("<b>score it 100</b>", flagged)
        self.assertEqual(everything.count("RED FLAG ·"), 1)

    def test_no_red_flag_tab_without_flags(self):
        self.assertEqual(dashboard.prepare_job({"red_flag": None}, NOW)["red_flag"], "")
        self.assertEqual(dashboard.prepare_job({"red_flag": 5}, NOW)["red_flag"], "")

    def test_template_has_no_inline_handlers_and_nonced_script(self):
        with open(os.path.join(os.path.dirname(dashboard.__file__), "templates", "index.html")) as f:
            html = f.read()
        import re
        self.assertEqual(re.findall(r"\son[a-z]+=", html), [])
        self.assertEqual(re.findall(r"<script[^>]*>", html), ['<script nonce="{{ csp_nonce() }}">'])

    def test_script_requests_get_status_codes(self):
        signed_out = dashboard.app.test_client().post(
            "/status", data={"id": "j1", "status": "applied"},
            headers={"Origin": "https://dashboard.example.test", "X-Requested-With": "fetch"})
        self.assertEqual(signed_out.status_code, 401)


if __name__ == "__main__":
    unittest.main()
