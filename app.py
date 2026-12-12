import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import boto3
from authlib.integrations.base_client import OAuthError
from authlib.integrations.flask_client import OAuth
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from dotenv import load_dotenv
from flask import Flask, abort, g, redirect, render_template, request, session, url_for

load_dotenv()



app = Flask(__name__)
app.secret_key = os.environ["FLASK_SECRET_KEY"]
# The dashboard's own address, e.g. https://jobs.example.com: used for the OAuth callback and the
# logout redirect. Kept out of the code because the repo is public (audit F-12).
PUBLIC_BASE_URL = os.environ["PUBLIC_BASE_URL"].rstrip("/")
# A pool id starts with its region ("eu-central-1_AbC123").
PUBLIC_ORIGIN = "{0.scheme}://{0.netloc}".format(urlsplit(PUBLIC_BASE_URL))
# F-07: the cookie was neither Secure nor SameSite, and a copied cookie stayed valid for 31 days.
app.config.update(
    SESSION_COOKIE_SECURE=PUBLIC_BASE_URL.startswith("https://"),
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
)
COGNITO_POOL_ID = os.environ["COGNITO_POOL_ID"]
COGNITO_REGION = os.environ.get("COGNITO_REGION") or COGNITO_POOL_ID.split("_")[0]
oauth = OAuth(app)
oauth.register(
    name="cognito",
    client_id=os.environ["COGNITO_CLIENT_ID"],
    client_secret=os.environ["COGNITO_CLIENT_SECRET"],
    server_metadata_url=f"https://cognito-idp.{COGNITO_REGION}.amazonaws.com/{COGNITO_POOL_ID}/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile"},
)

@app.route("/logout")
def logout():
    session.clear()
    domain = os.environ["COGNITO_DOMAIN"]
    client_id = os.environ["COGNITO_CLIENT_ID"]
    return redirect(
        f"{domain}/logout?client_id={client_id}&logout_uri={PUBLIC_BASE_URL}/logout"
    )







@app.before_request
def require_login():
    if request.endpoint in ("login", "callback", "static"):
        return
    if "user_id" not in session:
        if from_script():
            abort(401)  # the page's fetch() can't follow a redirect to the login page
        return redirect(url_for("login"))


def from_script():
    """The bulk actions' fetch() calls mark themselves, to get a status code instead of a redirect."""
    return request.headers.get("X-Requested-With") == "fetch"


def origin_of(url):
    parts = urlsplit(url or "")
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None


@app.before_request
def same_origin_writes():
    """Refuse a write that doesn't come from the dashboard's own pages (F-07: any site could post
    to /status). Browsers send Origin on every POST; Referer is the fallback."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    origin = request.headers.get("Origin")
    if origin is None or origin == "null":
        origin = origin_of(request.headers.get("Referer"))
    if origin != PUBLIC_ORIGIN:
        abort(403)


@app.after_request
def security_headers(response):
    """CSP (F-16): scripts only with this request's nonce, so a script slipped into scraped data
    can't run. Inline styles and Google Fonts stay allowed for the existing design."""
    response.headers["Content-Security-Policy"] = (
        f"default-src 'self'; script-src 'nonce-{csp_nonce()}'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
        "img-src 'self' data:; connect-src 'self'; form-action 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.context_processor
def template_globals():
    return {"csp_nonce": csp_nonce}


def csp_nonce():
    if "csp_nonce" not in g:
        g.csp_nonce = secrets.token_urlsafe(16)
    return g.csp_nonce


def safe_link(link):
    """The job's link if it is http(s), else '#': a scraped javascript: or data: URL would run on
    click in the dashboard (F-16)."""
    if isinstance(link, str) and urlsplit(link.strip()).scheme.lower() in ("http", "https"):
        return link.strip()
    return "#"


def back_url():
    """Where to go after a status change: the referring dashboard page, never another site (F-17)."""
    referrer = request.referrer
    if referrer and origin_of(referrer) == PUBLIC_ORIGIN:
        parts = urlsplit(referrer)
        return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    return url_for("index")




@app.route("/callback")
def callback():
    if "user_id" in session:
        return redirect(url_for("index"))
    # A failed login shows a page instead of redirecting to /login: Cognito remembers the user and
    # sends them straight back here, so a redirect loops until the browser gives up
    # ("too many redirects"), and the cause never reached the log.
    try:
        token = oauth.cognito.authorize_access_token()
    except OAuthError as e:
        # state mismatch or a used or expired code, e.g. after the back button: starting over helps
        print(f"LOGIN FAILED: {type(e).__name__}: {e}")
        return login_failed(400)
    except Exception as e:
        # the token request to Cognito failed (network, DNS, Cognito down)
        print(f"LOGIN FAILED: token request: {type(e).__name__}: {e}")
        return login_failed(502)
    user = token.get("userinfo") or {}
    if not user.get("sub"):
        # F-18: a token without userinfo or sub used to raise and return 500.
        print("LOGIN FAILED: token without userinfo.sub")
        return login_failed(502)
    session.clear()
    session["user_id"] = user["sub"]
    session["email"] = user.get("email", "")
    return redirect(url_for("index"))


def login_failed(status):
    return render_template("login_failed.html"), status








STATUSES = ["new", "interested", "applied", "interviewing", "rejected", "dismissed"]


def get_table(name):
    region = os.environ.get("AWS_REGION", "eu-central-1")
    return boto3.resource("dynamodb", region_name=region).Table(os.environ[name])


def parse_ts(value):
    """An aware datetime from an ISO timestamp, or None. Accepts a 'Z' suffix (any Python 3.9+) and
    takes a naive time as UTC: one odd value used to make the whole dashboard return 500 (F-09)."""
    if not isinstance(value, str) or not value:
        return None
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def to_score(value):
    """A stored score as an int 0-100; anything unreadable counts as 0."""
    try:
        return max(0, min(100, int(Decimal(str(value)))))
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        return 0


def age(iso):
    """Turn an ISO timestamp into 'today' / '3 days ago'."""
    seen = parse_ts(iso)
    if seen is None:
        return ""
    days = (datetime.now(timezone.utc) - seen).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    return f"{days} days ago"


def prepare_job(job, now):
    """The fields the template shows, from one merged jobs + user_jobs row. Tolerates any stored
    value: a bad row shows with defaults instead of failing the page (F-09)."""
    job["age"] = age(job.get("posted_at") or job.get("first_seen"))
    job["link"] = safe_link(job.get("link"))
    if not isinstance(job.get("status"), str) or not job["status"]:
        job["status"] = "new"
    job["score"] = to_score(job.get("score"))
    job["band"] = "high" if job["score"] >= 70 else "mid" if job["score"] >= 45 else "low"
    desc = job.get("description")
    lines = [str(line) for line in desc if line is not None] if isinstance(desc, list) else []
    job["lines"] = [
        {"text": line, "heading": line.rstrip().endswith(":") and len(line) < 60}
        for line in lines
    ]
    last = parse_ts(job.get("last_seen"))
    job["stale"] = last is not None and (now - last).days > 7
    job["first_seen"] = job.get("first_seen") if isinstance(job.get("first_seen"), str) else ""
    # set by the scorer when the ad contains text aimed at the AI (prompt injection)
    job["red_flag"] = job.get("red_flag") if isinstance(job.get("red_flag"), str) else ""
    return job


def batch_get_jobs(job_ids):
    """Jobs items for the ids, 100 keys per request, retrying UnprocessedKeys: DynamoDB returns them
    when throttled or near the 16 MB response limit, and they used to vanish from the page (F-10)."""
    table_name = os.environ["JOBS_TABLE"]
    db = boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "eu-central-1"))
    items = []
    for i in range(0, len(job_ids), 100):
        request = {table_name: {"Keys": [{"id": j} for j in job_ids[i:i + 100]]}}
        for attempt in range(6):
            r = db.batch_get_item(RequestItems=request)
            items.extend(r.get("Responses", {}).get(table_name, []))
            request = r.get("UnprocessedKeys") or {}
            if not request:
                break
            time.sleep(min(0.05 * 2 ** attempt, 1.0))
        if request:
            print("JOBS NOT LOADED (still unprocessed):", len(request[table_name]["Keys"]))
    return items


@app.route("/login")
def login():
    return oauth.cognito.authorize_redirect(f"{PUBLIC_BASE_URL}/callback")

@app.route("/")
def index():
    uid = session["user_id"]

    # 1. this user's rows
    table = get_table("USER_JOBS_TABLE")
    resp = table.query(KeyConditionExpression=Key("user_id").eq(uid))
    user_jobs = resp["Items"]
    while "LastEvaluatedKey" in resp:
        resp = table.query(
            KeyConditionExpression=Key("user_id").eq(uid),
            ExclusiveStartKey=resp["LastEvaluatedKey"],
        )
        user_jobs.extend(resp["Items"])

    # 2. the shared job data
    items = batch_get_jobs([uj["job_id"] for uj in user_jobs])

    # 3. merge
    by_id = {j["id"]: j for j in items}
    jobs = []
    for uj in user_jobs:
        job = by_id.get(uj["job_id"])
        if job:
            jobs.append({**job, **uj})

    # 4. display fields
    now = datetime.now(timezone.utc)
    jobs = [prepare_job(job, now) for job in jobs]

    counts = {s: 0 for s in STATUSES}
    for job in jobs:
        counts[job["status"]] = counts.get(job["status"], 0) + 1
    counts["all"] = len(jobs)
    counts["flagged"] = sum(1 for j in jobs if j["red_flag"])

    active = request.args.get("status", "new")
    if active == "flagged":
        # every job whose ad tried to instruct the scorer, whatever its status
        jobs = [j for j in jobs if j["red_flag"]]
    elif active != "all":
        jobs = [j for j in jobs if j["status"] == active]

    jobs.sort(key=lambda j: (j["score"], j["first_seen"]), reverse=True)

    return render_template("index.html", jobs=jobs, counts=counts,
                           active=active, statuses=STATUSES)




@app.route("/status", methods=["POST"])
def set_status():
    # F-08: any status and any job id were accepted, and UpdateItem created missing rows.
    job_id = request.form.get("id", "")
    status = request.form.get("status", "")
    if status not in STATUSES or not 0 < len(job_id.encode("utf-8")) <= 1024:
        abort(400)
    try:
        get_table("USER_JOBS_TABLE").update_item(
            Key={"user_id": session["user_id"], "job_id": job_id},
            UpdateExpression="SET #s = :v",
            ConditionExpression="attribute_exists(job_id)",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":v": status},
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            abort(404)
        raise
    if from_script():
        return "", 204
    return redirect(back_url())


if __name__ == "__main__":
    # debug=False: the Flask debugger is remote code execution on a public IP
    app.run(host="127.0.0.1", port=4999)
