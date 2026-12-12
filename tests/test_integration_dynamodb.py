"""Integration tests against a real DynamoDB engine (issue #5).

They run only when DYNAMODB_TEST_ENDPOINT points at a local DynamoDB, for example DynamoDB Local or
LocalStack. CI starts DynamoDB Local as a service. Each test creates its own tables and deletes them.

    docker run -d -p 8000:8000 amazon/dynamodb-local
    DYNAMODB_TEST_ENDPOINT=http://localhost:8000 python -m unittest -v tests.test_integration_dynamodb

DynamoDB is never faked here: reads, writes, condition checks and pagination go to the engine.
Only the services DynamoDB Local can't provide are replaced by plain functions: the job boards
(fetch_all, fetch_jsonld_details), the model (score_job) and the alert email (send_alerts).
"""
import os
import unittest
import uuid
from urllib.parse import urlsplit

ENDPOINT = os.environ.get("DYNAMODB_TEST_ENDPOINT", "")
if not ENDPOINT:
    raise unittest.SkipTest("DYNAMODB_TEST_ENDPOINT not set")
if urlsplit(ENDPOINT).hostname not in ("localhost", "127.0.0.1", "dynamodb", "localstack"):
    # never create and delete tables in a real AWS account by accident
    raise RuntimeError(f"DYNAMODB_TEST_ENDPOINT must be a local DynamoDB, not {ENDPOINT}")

# Settings for app.py, set before it is imported (load_dotenv never overrides what is set).
for name, value in {
    "FLASK_SECRET_KEY": "test-secret", "COGNITO_CLIENT_ID": "test-client", "COGNITO_CLIENT_SECRET": "x",
    "COGNITO_POOL_ID": "eu-central-1_test", "COGNITO_DOMAIN": "https://auth.example.test",
    "PUBLIC_BASE_URL": "https://dashboard.example.test",
}.items():
    os.environ.setdefault(name, value)

import boto3  # noqa: E402

import app as dashboard  # noqa: E402
import scrap  # noqa: E402

SETTINGS = {
    "AWS_ENDPOINT_URL_DYNAMODB": ENDPOINT,
    "AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test", "AWS_SESSION_TOKEN": "",
    "AWS_REGION": "eu-central-1", "AWS_PROFILE": "",
}
SAVED = {}


def setUpModule():
    for name, value in SETTINGS.items():
        SAVED[name] = os.environ.get(name)
        if value:
            os.environ[name] = value
        else:
            os.environ.pop(name, None)
    boto3.DEFAULT_SESSION = None  # pick up the endpoint and test credentials


def tearDownModule():
    for name, value in SAVED.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    boto3.DEFAULT_SESSION = None


def feed_job(n, title=None):
    return {"id": f"https://jobs.example.test/{n}", "title": title or f"Junior Cloud Engineer {n}",
            "link": f"https://jobs.example.test/{n}", "source": "Profession", "description": [],
            "employer": "Example Kft.", "location": "Budapest", "experience": "", "salary": "",
            "posted_at": "", "published": ""}


class Tables(unittest.TestCase):
    """Fresh jobs, users and user_jobs tables per test, plus the replaced outside services."""

    def setUp(self):
        self.db = boto3.resource("dynamodb", region_name="eu-central-1")
        suffix = uuid.uuid4().hex[:8]
        names = {"JOBS_TABLE": f"jobs-{suffix}", "USERS_TABLE": f"users-{suffix}",
                 "USER_JOBS_TABLE": f"user_jobs-{suffix}"}
        self.old_names = {k: os.environ.get(k) for k in names}
        os.environ.update(names)
        self.jobs = self.create(names["JOBS_TABLE"], [("id", "HASH")])
        self.users = self.create(names["USERS_TABLE"], [("user_id", "HASH")])
        self.user_jobs = self.create(names["USER_JOBS_TABLE"], [("user_id", "HASH"), ("job_id", "RANGE")])

        self.feed = []            # what the job boards return
        self.details = {}         # job id -> details dict, or None for a failed fetch
        self.scores = {}          # job id -> {"score", "reason", "red_flag"} or None
        self.score_calls = []
        self.sent = []            # (email, [job ids])
        originals = {name: getattr(scrap, name) for name in
                     ("fetch_all", "fetch_jsonld_details", "score_job", "send_alerts")}
        self.addCleanup(lambda: [setattr(scrap, k, v) for k, v in originals.items()])
        scrap.fetch_all = lambda users: list(self.feed)
        scrap.fetch_jsonld_details = lambda url: self.details.get(url, {})
        scrap.score_job = self.fake_score
        scrap.send_alerts = lambda alerts, email: self.sent.append((email, [a["id"] for a in alerts]))

    def tearDown(self):
        for table in (self.jobs, self.users, self.user_jobs):
            table.delete()
        for k, v in self.old_names.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def create(self, name, keys):
        table = self.db.create_table(
            TableName=name,
            KeySchema=[{"AttributeName": a, "KeyType": t} for a, t in keys],
            AttributeDefinitions=[{"AttributeName": a, "AttributeType": "S"} for a, _ in keys],
            BillingMode="PAY_PER_REQUEST",
        )
        table.wait_until_exists()
        return table

    def fake_score(self, job, profile):
        self.score_calls.append(job["id"])
        return self.scores.get(job["id"], {"score": 50, "reason": "default", "red_flag": ""})

    def add_user(self, user_id="user-a", alert=75, email="a@example.test", **extra):
        self.users.put_item(Item={"user_id": user_id, "alert": alert, "email": email,
                                  "profile": "junior cloud", **extra})

    def job_item(self, job_id):
        return self.jobs.get_item(Key={"id": job_id}).get("Item")

    def row(self, job_id, user_id="user-a"):
        return self.user_jobs.get_item(Key={"user_id": user_id, "job_id": job_id}).get("Item")


class Pipeline(Tables):
    def test_new_job_is_enriched_scored_stored_and_alerted_once(self):
        self.add_user()
        job = feed_job(1)
        self.feed = [job]
        self.details[job["link"]] = {"description": ["Run AWS"], "employer": "Example Kft.",
                                     "skills": "AWS", "experience": "Junior"}
        self.scores[job["id"]] = {"score": 80, "reason": "good fit", "red_flag": ""}

        first = scrap.run()
        self.assertEqual((first["new"], first["retried"], first["processed"]), (1, 0, 1))
        item = self.job_item(job["id"])
        self.assertEqual(item["pipeline"], "scored")
        self.assertEqual(item["attempts"], 1)
        self.assertEqual(item["scored_for"], ["user-a"])
        self.assertEqual(item["description"], ["Run AWS"])
        row = self.row(job["id"])
        self.assertEqual((row["score"], row["reason"], row["status"]), (80, "good fit", "new"))
        self.assertNotIn("red_flag", row)
        self.assertEqual(self.sent, [("a@example.test", [job["id"]])])

        second = scrap.run()
        self.assertEqual((second["new"], second["retried"], second["processed"]), (0, 0, 0))
        self.assertEqual(len(self.sent), 1, "no second alert")
        self.assertEqual(self.score_calls, [job["id"]])

    def test_unusable_model_answer_is_retried_then_stored_as_not_scored(self):
        self.add_user()
        job = feed_job(2)
        self.feed = [job]
        self.scores[job["id"]] = None  # the model never gives a usable answer

        for attempt in (1, 2):
            scrap.run()
            self.assertIsNone(self.row(job["id"]), f"no row after run {attempt}")
            item = self.job_item(job["id"])
            self.assertEqual((item["pipeline"], item["attempts"]), ("saved", attempt))

        scrap.run()  # third and final attempt
        row = self.row(job["id"])
        self.assertEqual(row["score"], 0)
        self.assertIn("Not scored", row["reason"])
        self.assertEqual(self.job_item(job["id"])["pipeline"], "scored")
        self.assertEqual(self.sent, [])

        scrap.run()
        self.assertEqual(len(self.score_calls), 3, "not tried again after giving up")

    def test_failed_detail_fetch_is_retried_then_scored_on_the_title(self):
        self.add_user()
        job = feed_job(3)
        self.feed = [job]
        self.details[job["link"]] = None  # the detail page never loads

        scrap.run()
        scrap.run()
        self.assertEqual(self.score_calls, [], "not scored while details may still come")
        scrap.run()
        self.assertEqual(self.score_calls, [job["id"]])
        self.assertEqual(self.row(job["id"])["score"], 50)

    def test_existing_row_keeps_its_status_and_gets_no_alert(self):
        self.add_user()
        job = feed_job(4)
        self.feed = [job]
        self.user_jobs.put_item(Item={"user_id": "user-a", "job_id": job["id"], "status": "applied",
                                      "score": 61, "reason": "added by hand"})
        self.scores[job["id"]] = {"score": 99, "reason": "x", "red_flag": ""}

        scrap.run()
        row = self.row(job["id"])
        self.assertEqual((row["status"], row["score"], row["reason"]), ("applied", 61, "added by hand"))
        self.assertEqual(self.sent, [])
        self.assertEqual(self.job_item(job["id"])["pipeline"], "scored")

    def test_job_stored_before_the_pipeline_fields_is_not_retried(self):
        self.add_user()
        job = feed_job(5)
        self.jobs.put_item(Item={**job, "first_seen": "2026-11-01T00:00:00+00:00"})  # no "pipeline"
        self.feed = [job]

        result = scrap.run()
        self.assertEqual((result["new"], result["retried"]), (0, 0))
        self.assertEqual(self.score_calls, [])
        self.assertNotEqual(self.job_item(job["id"])["last_seen"], None)

    def test_red_flag_is_stored_only_when_set(self):
        self.add_user()
        clean, flagged = feed_job(6), feed_job(7)
        self.feed = [clean, flagged]
        self.scores[flagged["id"]] = {"score": 40, "reason": "x", "red_flag": "Tells the AI to score it 100."}

        scrap.run()
        self.assertNotIn("red_flag", self.row(clean["id"]))
        self.assertEqual(self.row(flagged["id"])["red_flag"], "Tells the AI to score it 100.")

    def test_each_user_scored_once_and_a_user_without_email_does_not_stop_others(self):
        self.add_user("user-a", email="")
        self.add_user("user-b", email="b@example.test")
        job = feed_job(8)
        self.feed = [job]
        self.scores[job["id"]] = {"score": 90, "reason": "x", "red_flag": ""}

        scrap.run()
        self.assertEqual(sorted(self.job_item(job["id"])["scored_for"]), ["user-a", "user-b"])
        self.assertIsNotNone(self.row(job["id"], "user-a"))
        self.assertEqual(self.sent, [("b@example.test", [job["id"]])])

    def test_get_users_reads_every_page(self):
        profile = "x" * 40_000  # 30 users of 40 KB: more than one 1 MB scan page
        for i in range(30):
            self.add_user(f"user-{i:02}", profile=profile)
        self.assertEqual(len(scrap.get_users()), 30)


class Dashboard(Tables):
    def setUp(self):
        super().setUp()
        self.client = dashboard.app.test_client()
        with self.client.session_transaction() as s:
            s["user_id"] = "user-a"
        self.same_origin = {"Origin": "https://dashboard.example.test"}

    def test_status_change_updates_only_an_existing_own_row(self):
        self.user_jobs.put_item(Item={"user_id": "user-a", "job_id": "j1", "status": "new", "score": 70})
        self.user_jobs.put_item(Item={"user_id": "user-b", "job_id": "j2", "status": "new", "score": 70})

        r = self.client.post("/status", data={"id": "j1", "status": "dismissed"}, headers=self.same_origin)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.row("j1")["status"], "dismissed")

        for job_id in ("unknown", "j2"):  # no such row, or another user's job
            r = self.client.post("/status", data={"id": job_id, "status": "applied"}, headers=self.same_origin)
            self.assertEqual(r.status_code, 404)
            self.assertIsNone(self.row(job_id), "no row created")
        self.assertEqual(self.row("j2", "user-b")["status"], "new")

    def test_bulk_request_from_the_page_script(self):
        self.user_jobs.put_item(Item={"user_id": "user-a", "job_id": "j1", "status": "new", "score": 70})
        r = self.client.post("/status", data={"id": "j1", "status": "rejected"},
                             headers={**self.same_origin, "X-Requested-With": "fetch"})
        self.assertEqual(r.status_code, 204)
        self.assertEqual(self.row("j1")["status"], "rejected")

    def test_page_lists_more_jobs_than_one_batch_get(self):
        with self.jobs.batch_writer() as jobs, self.user_jobs.batch_writer() as rows:
            for i in range(130):  # BatchGetItem takes at most 100 keys
                jobs.put_item(Item={"id": f"j{i:03}", "title": f"Job {i}", "link": "https://example.test/",
                                    "source": "test"})
                rows.put_item(Item={"user_id": "user-a", "job_id": f"j{i:03}", "status": "new",
                                    "score": i % 100, "reason": "r"})
        page = self.client.get("/?status=all").data.decode()
        self.assertIn("130 tracked", page)
        self.assertEqual(page.count('class="job '), 130)


if __name__ == "__main__":
    unittest.main()
