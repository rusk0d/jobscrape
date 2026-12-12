# jobscrape

A Python-based job scraping and matching system that aggregates job postings from multiple Hungarian job boards and uses AI to match them against user profiles.

<img width="1600" height="1000" alt="screenshot-rocks (2)" src="https://github.com/user-attachments/assets/204bc9fa-eb36-4620-837b-895a2b543be1" />




## Features

- **Multi-source job aggregation**: Fetches jobs from:
  - Profession.hu (RSS feeds)
  - No Fluff Jobs (RSS)
  - Randstad (sitemap scraping)
  - SmartRecruiters API
  
- **Intelligent job matching**: Uses Claude AI (via AWS Bedrock) to score job postings against user profiles
  
- **User preferences**: Customizable search keywords, inclusion/exclusion filters, and alert thresholds
  
- **Email notifications**: AWS SES integration to send matching jobs to users
  
- **Web interface**: Flask-based dashboard with Cognito authentication to track job status
  
- **Database persistence**: DynamoDB for job storage and user tracking

## Source Selection

About fifteen Hungarian job sources were evaluated. Four are used, chosen where the site publishes machine-readable data and permits automated access:

| Source | Access | Notes |
|--------|--------|-------|
| profession.hu | RSS | Allows `/allasok?rss$` in robots.txt; search-filtered feeds |
| nofluffjobs.com | RSS + JSON-LD | Whole board; filtered to Budapest |
| randstad.hu | Jobs sitemap | `changefreq: hourly`; title and location from URL slug |
| SmartRecruiters | Public JSON API | Found via public careers page API endpoints |

**Excluded sources:** cvonline, jobline, dreamjo.bs (no feed, client-rendered); jooble, careerjet, indeed (search paths disallowed or scraping prohibited by ToS); hays, manpower (job search paths explicitly disallowed).

**Pattern:** Job boards publish feeds because they want traffic. Aggregators and recruitment agencies block access, because job listings and candidate flow are their product.

## Setup

### Prerequisites
- Python 3.9+
- AWS account with:
  - DynamoDB tables (`jobs`, `users`, `user_jobs`)
  - Bedrock access (Claude model)
  - SES (for email)
  - Cognito (for web auth)
- AWS CLI configured with credentials

### Installation

1. **Clone the repository**
   ```bash
   git clone https://github.com/rusk0d/jobscrape.git
   cd jobscrape
   ```

2. **Install dependencies** (in a virtualenv: the tests need them too)
   ```bash
   python3 -m venv venv
   . venv/bin/activate
   pip install -r requirements.txt
   ```

3. **Configure environment**
   ```bash
   cp .env.example .env
   # Edit .env with your AWS credentials and Cognito settings
   ```

4. **Set up user profile**
   ```bash
   cp user.py.example user.py
   # Edit user.py with your user ID, email, search queries, and preferences
   # Create profile.txt with your CV or profile text
   python user.py  # Run to save user to DynamoDB
   ```

## Usage

### Run the job scraper
```bash
python scrap.py
```
This fetches jobs from all sources, saves new jobs to DynamoDB, enriches them with details, and sends alerts to matching users.

### Run as Lambda
The `lambda_handler()` function in `scrap.py` is designed to run as an AWS Lambda function (e.g., on a schedule via EventBridge).

### Web Dashboard
```bash
python -m flask --app app run
```
Visit `http://localhost:4999` to browse jobs and track status.

### Add Jobs Manually
```bash
# Edit add_job.py with job details, then:
python add_job.py
```

## Configuration

### Environment Variables
- `AWS_REGION`: AWS region (default: `eu-central-1`)
- `JOBS_TABLE`: DynamoDB table for job postings
- `USER_JOBS_TABLE`: DynamoDB table for user-job associations
- `USERS_TABLE`: DynamoDB table for user profiles
- `COMPANY_NAME`: SmartRecruiters company slug (optional: the source is skipped when unset)
- `MAX_JOBS_PER_RUN`: Jobs enriched and scored per Lambda run (default 60); the rest wait for the next run
- `SES_SOURCE_EMAIL`: Email address for sending alerts
- `COGNITO_*`: Cognito configuration for web auth
- `FLASK_SECRET_KEY`: Flask session secret
- `PUBLIC_BASE_URL`: The dashboard's public address, e.g. `https://jobs.example.com` (OAuth callback and logout redirect)
- `USER_EMAIL`: For `add_job.py`: the email of the users row a hand-added job is for

### User Configuration (user.py)
- `user_id`: Unique user identifier (UUID)
- `email`: User email for alerts
- `profile`: CV or profile text (loaded from `profile.txt`)
- `searches`: List of RSS feed URLs to monitor
- `include`: Keywords to prioritize in job titles
- `exclude`: Keywords to filter out
- `alert`: Score threshold for sending alerts (0-100)

## Architecture

```
scrap.py
├── fetch_*() functions: Download job postings from various sources
├── save_jobs(): Deduplicate and store jobs in DynamoDB
├── enrich(): Fetch detailed job descriptions
├── score_job(): Use Claude to score job fit
├── score_for_user(): Score all jobs for a user
├── send_alerts(): Email matching jobs to user
└── lambda_handler()/main(): Orchestrate the pipeline

app.py
├── Flask web app with Cognito OAuth
├── Display user's jobs with filtering and status tracking
└── Update job status (new → interested → applied → etc.)

add_job.py
└── Manual job entry for found-on-LinkedIn-style additions
```

## DynamoDB Schema

### jobs table
```
- id (PK): Unique job posting ID (URL or hash)
- title, link, location, salary, employer
- source: Where the job came from (Profession, No Fluff Jobs, etc.)
- description: Array of description lines
- posted_at, first_seen, last_seen: Timestamps
- pipeline: "saved" until every user is scored on the job, then "scored" (missing on older items = finished)
- attempts: Lambda runs that worked on the job; it is finished after 3 either way
- scored_for: user_ids already scored, so a retried job never alerts a user twice
```

### user_jobs table
```
- user_id (PK), job_id (SK): Composite key
- status: Job status (new, interested, applied, interviewing, rejected, dismissed)
- score: AI match score (0-100)
- reason: Why Claude scored it this way
- first_seen: When job was first seen
```

### users table
```
- user_id (PK): User UUID
- email: User email
- profile: CV/profile text
- searches: List of RSS URLs to monitor
- include/exclude: Filter keywords
- alert: Score threshold
```

## Roadmap

- [ ] Support more job sources (LinkedIn, Indeed, Stack Overflow)
- [ ] Implement job de-duplication across sources
- [ ] Add job description caching to reduce API calls
- [ ] Create admin dashboard for managing users and sources
- [ ] Add Slack notifications as alternative to email
- [ ] Implement job trending and market analysis
- [ ] Support other languages beyond Hungarian

## Development

Run the unit tests (pure code, no AWS or network needed) inside the virtualenv:

```bash
python -m unittest discover tests
```

They cover the title filter, the model reply parser, the scoring request, the source parsers on
malformed input and the dashboard's helpers and request checks.

### Integration tests

`tests/test_integration_dynamodb.py` runs the scraper pipeline and the dashboard against a real
DynamoDB engine: retries, conditional writes, pagination and status changes. It is skipped unless
`DYNAMODB_TEST_ENDPOINT` points at a local DynamoDB, and refuses any other endpoint, so it can't
touch real tables. Each test creates and deletes its own tables. The job boards, the model and the
alert email are replaced by plain functions; every DynamoDB call goes to the engine.

```bash
docker run -d -p 8000:8000 amazon/dynamodb-local
DYNAMODB_TEST_ENDPOINT=http://localhost:8000 python -m unittest -v tests.test_integration_dynamodb
```

LocalStack works too. Its free community image is archived; the current image needs a (free)
account token.

### Code checks

```bash
pip install -r requirements-dev.txt
ruff check .
mypy
```

Settings are in `pyproject.toml`. `pre-commit install` adds ruff as a local git hook (optional).

### CI

`.github/workflows/tests.yml` runs on every pull request and every push to `main`:
- unit tests on Python 3.12 (the dashboard host) and 3.14 (the Lambda runtime);
- ruff and mypy;
- the integration tests against DynamoDB Local.

### Automatic Lambda deploys

`.github/workflows/deploy-lambda.yml` builds the Lambda zip (`scrap.py` plus
`requirements-lambda.txt`), runs the unit tests and uploads it after every merge to `main` that
changes `scrap.py`, or by hand from the Actions tab. It does nothing until the repository secret
`AWS_DEPLOY_ROLE_ARN` is set. GitHub signs in through OIDC, so no AWS keys are stored in GitHub. The
role ARN is a secret rather than a variable because it contains the AWS account ID and the Actions
logs of a public repo are public; the account ID is also masked in the logs.

One-time setup in AWS:
1. IAM → Identity providers: add `token.actions.githubusercontent.com` (OpenID Connect, audience
   `sts.amazonaws.com`).
2. IAM → Roles: a role trusted by that provider, limited to this repository's `production`
   environment, allowed only
   `lambda:UpdateFunctionCode`, `lambda:GetFunction` (used by the "wait until updated" step) and
   `lambda:GetFunctionConfiguration` on the jobscrape function. GitHub sends an immutable subject
   with the owner and repository IDs, so the trust condition is `sub` =
   `repo:<owner>@<owner id>/jobscrape@<repo id>:environment:production`. The exact prefix is shown by
   `gh api repos/<owner>/jobscrape/actions/oidc/customization/sub`; the older
   `repo:<owner>/jobscrape:...` form is refused.
3. GitHub → Settings → Environments: a `production` environment whose deployment branches are
   limited to `main`, so no other branch can use the role.
4. GitHub → Settings → Secrets and variables → Actions → Secrets: `AWS_DEPLOY_ROLE_ARN` = the
   role's ARN. Optional variables: `AWS_REGION` (default `eu-central-1`), `LAMBDA_FUNCTION_NAME`
   (default `jobscrape`).

The dashboard is still deployed by hand: that needs sudo on its host.

This is a personal tool for job matching. The codebase is available for reference, learning, or adaptation to other job markets.

If you're building something similar:
- See [CLAUDE.md](CLAUDE.md) for code standards and architecture decisions
- Never commit `.env`, `user.py`, or `profile.txt`—use `.env.example` and `user.py.example` as templates
- Test with real AWS resources, not mocks (see the code review issues for details)
- Check [GitHub issues](https://github.com/rusk0d/jobscrape/issues) for known limitations and performance improvements

## License

MIT

## Support

For issues, feature requests, or questions, please open a GitHub issue.
