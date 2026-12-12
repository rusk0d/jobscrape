"""Dashboard helpers and request checks that need no AWS (audit F-09, F-18).
Run with python -m unittest discover tests"""
import os
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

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
                self.assertTrue(all(isinstance(l["text"], str) for l in job["lines"]))

    def test_values(self):
        job = dashboard.prepare_job({"score": Decimal("72.5"), "last_seen": "2026-12-01T10:00:00+00:00",
                                     "description": ["Tasks:", "Run Linux"]}, NOW)
        self.assertEqual((job["score"], job["band"], job["stale"], job["status"]), (72, "high", True, "new"))
        self.assertEqual(job["lines"][0], {"text": "Tasks:", "heading": True})


class Callback(unittest.TestCase):
    def test_callback_without_sub_goes_to_login(self):
        original = dashboard.oauth.cognito.authorize_access_token
        try:
            for token in [{}, {"userinfo": None}, {"userinfo": {"email": "a@example.test"}}]:
                dashboard.oauth.cognito.authorize_access_token = lambda token=token: token
                r = dashboard.app.test_client().get("/callback")
                self.assertEqual(r.status_code, 302)
                self.assertTrue(r.headers["Location"].endswith("/login"))
        finally:
            dashboard.oauth.cognito.authorize_access_token = original


if __name__ == "__main__":
    unittest.main()
