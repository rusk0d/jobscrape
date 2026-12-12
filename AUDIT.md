# jobscrape audit 1 (2026-12-11)

## Scope, commit range, methods

- **Scope:** this repo only. There are no audit notes (`.claude/audit.md`), so there was no ssh, no AWS access and no host access.
- **Code covered:** `scrap.py`, `app.py`, `templates/index.html`, `add_job.py`, `user.py.example`, `requirements.txt` and `tests/`. Secret files were not opened.
- **Commit range:** this is the first audit, so it covers the whole history: `d41336f..ca7067f`.
- **Docs read:** README.md and CLAUDE.md, plus the open GitHub issues #1–#10, used for cross-reference only.

**Methods.** All harnesses are throwaway and live in the session scratchpad, not the repo.

1. **Permission matrix of the dashboard.** Every route × session state (none, valid, another user) × input variant (missing, empty or oversize fields, a status outside `STATUSES`, a job the user doesn't own, a cross-origin POST). It ran against `app.py` with Flask `test_client`, an in-memory DynamoDB fake that keeps UpdateItem's upsert behaviour and key limits, and stubbed Authlib.
2. **Malformed-output and injection property tests of the scoring path.** A stubbed Bedrock client fed `score_job` and `score_for_user` string, null, float, list and out-of-range scores, other fence styles, prose, empty content blocks, and job descriptions containing prompt injection.
3. **Failure injection on the Lambda orchestration.** Each `fetch_*` was given missing fields, timeouts and non-JSON bodies. `enrich` got unusual JSON-LD shapes. SES rejections, a user without an email, and a Bedrock outage were also simulated. For each, a second run checked whether the lost work is ever retried.
4. **Dependency CVE scan:** `pip-audit -r requirements.txt`.
5. **Live source probe.** Read-only public GETs through the real `fetch_*` functions: whether each source still returns jobs and whether detail pages still carry JobPosting JSON-LD.

**Commands run, with results:**
- `python3 -m unittest discover tests` with system Python 3.14: **error**, `ModuleNotFoundError: feedparser`, because no venv is set up.
- The same command in a scratch venv built from `requirements.txt`: **2 tests, OK**.
- `pip-audit -r requirements.txt`: **no known vulnerabilities**.
- Live probe:
  - No Fluff Jobs: 16 jobs after the filter.
  - Randstad: 10 jobs. All 369 sitemap slugs use `budapest` as the location.
  - Profession (2 of the searches): 27 jobs.
  - Detail pages have JobPosting JSON-LD (4/4 on No Fluff Jobs, 4/4 on Randstad, and the Profession page sampled).
  - SmartRecruiters with the default company: `totalFound 0`.

## Status of previous findings

None: this is the first audit.

## Findings

| ID | Sev | Type | Title |
|---|---|---|---|
| F-01 | high | Bug | Jobs are marked seen before they are scored or alerted; any later failure loses them for good |
| F-02 | high | Bug | One failing source or malformed entry aborts the whole run |
| F-03 | high | Bug | Model output is never validated: odd replies crash the run or store scores that break the dashboard |
| F-04 | medium | Bug | `enrich` drops jobs whose details can't be fetched and crashes on unusual JSON-LD |
| F-05 | medium | Bug | One user's SES rejection or missing email stops alerts and scoring for every later user |
| F-06 | medium | Design risk | Model output keys override job fields in the alert email (prompt-injection path) |
| F-07 | medium | Design risk | No CSRF protection on `POST /status`; session cookie lacks Secure/SameSite and outlives logout |
| F-08 | medium | Bug | `/status` accepts any status and any job id, and creates rows |
| F-09 | medium | Bug | One bad stored value makes the whole dashboard return 500 |
| F-10 | medium | Bug | `batch_get_item` UnprocessedKeys are ignored, so jobs vanish from the dashboard |
| F-11 | medium | Design risk | Lambda 15-minute limit on larger batches (Unverified) |
| F-12 | medium | Design risk | Personal email and personal hostname committed to a public repo |
| F-13 | medium | Bug | SmartRecruiters source returns nothing with the default company and reads only the first 100 postings |
| F-14 | low | Design risk | `feedparser.parse(url)` has no timeout, and failed feeds look empty |
| F-15 | low | Bug | EXCLUDE entries with capitals never match; nofluff and Randstad don't apply EXCLUDE |
| F-16 | low | Design risk | Scraped `link` is rendered as an href without a scheme check (Unverified) |
| F-17 | low | Bug | Open redirect through the Referer header after `/status` |
| F-18 | low | Bug | `/callback` returns 500 on an unexpected token shape |
| F-19 | low | Bug | `add_job.py` ignores table env vars and overwrites existing rows |
| F-20 | low | Bug | Dashboard JS: selectors built from raw ids; bulk actions ignore failures |
| F-21 | low | Design risk | Dead code and an unrelated 40 KB `index.html` in the repo root |
| F-22 | low | Design risk | Tests cover only the title filter and don't run without a manual venv |

Counts: **0 blocker, 3 high, 10 medium, 9 low.**

---

### F-01. Jobs are marked seen before they are scored or alerted (high, Bug)

**Where**
- `scrap.py:195-215`: `save_jobs` writes the job, which is what makes it "seen".
- `scrap.py:421-426`: enrich, score and alert run afterwards.
- `scrap.py:282-294`: a Bedrock or parse failure returns `{}`.
- `scrap.py:367-374`: that `{}` is stored as score 0.

**Reproduction.** Scratchpad harness `pipeline/t3_orchestration.py`, sections C, D and G:
- **C, enrich crashes on job 2 of 3.** Run 1 leaves 3 jobs saved and 0 user_jobs. Run 2 prints `found 3, new 0` and makes 0 Bedrock calls.
- **D, SES rejects user 1.** User 2 is never scored, in this run or later.
- **G, Bedrock outage.** Every job is stored as score 0. Run 2, with Bedrock back, still has scores `[0, 0]` and sends no email.

**Why it matters.** The only definition of "new" is "not yet in the jobs table". Any failure after `save_jobs` loses those jobs for good: an exception, a Bedrock throttle, a parse failure or a Lambda timeout. This goes against CLAUDE.md's "log but don't crash". Issue #1 touches on it.

**Fix**
1. Record progress on the job (`pipeline: saved → enriched → scored`). At the start of each run, pick up the jobs that are not yet `scored`.
2. On a Bedrock or parse failure, return `None` and write nothing, so the job is retried. Never store a placeholder 0.

### F-02. One failing source or malformed entry aborts the whole run (high, Bug)

**Where**
- `scrap.py:420` and `:433`: the four sources are joined in one expression.
- `fetch_profession`, `scrap.py:77,81,84`: `entry.title`, `.id` and `.published`.
- `fetch_nofluffjobs`, `scrap.py:128,135`: `entry.summary` and `.published`.
- `fetch_randstad`, `scrap.py:90`: no try around the request.
- `fetch_smartrecruiters`, `scrap.py:140-165`: `.json()`, `p['location']['city'].lower()`, `p['releasedDate']`, and `.get("experienceLevel", {}).get` (which fails on null).

**Reproduction.** `pipeline/t2_fetchers.py` showed 12 crash cases, including: an entry with no pubDate, guid or title; an entry with no summary; a ReadTimeout or ConnectTimeout; a null or missing city; a null experienceLevel; and a non-JSON body. In `t3` section E, one source raising means 0 jobs are saved.

**Why it matters.** A single bad feed entry stops every source. It keeps happening on each scheduled run until the code changes.

**Fix**
- Call each source in its own `try/except` that logs the error and uses `[]` for that source.
- Inside the fetchers, read fields safely: `entry.get(...)`, `(p.get("location") or {}).get("city") or ""`.
- Skip a bad entry with a try/except around each entry.

### F-03. Model output is never validated (high, Bug)

**Where**
- `scrap.py:286-294`: `json.loads` accepts any JSON type, and `result["content"][0]["text"]` is outside the try.
- `scrap.py:371,376`: the score is stored first, then compared.
- `app.py:138`: the dashboard reads the stored score.

**Reproduction.** `pipeline/t1_scoring.py`, threshold 75:

| Model reply | What happens |
|---|---|
| `{"score":"85"}`, `{"score":"high"}`, `{"score":null}` | Stored, then `TypeError` on `>=` aborts the run. `"high"` also makes the dashboard return 500 (F-09). |
| `{"score":82.5}` | `TypeError: Float types are not supported` from `put_item` |
| A JSON list, or a bare number | `AttributeError` on `.get` |
| Bedrock reply with empty `content` | `IndexError` |
| Bedrock content block that isn't text | `KeyError: 'text'` |
| ` ```JSON ` (capitals), a preamble before the fence, JSON followed by a note, or prose | `PARSE FAILED`, stored as 0 for good (F-01) |
| score 150 or -5 | Stored as is; 150 also triggers an alert |

**Why it matters.** One unusual Haiku reply stops scoring and alerting for every remaining job and user in the run. Combined with F-01, that work never comes back.

**Fix.** Write a `parse_score(text)` that:
- extracts the first `{...}`,
- requires a dict,
- converts with `int(round(float(score)))` inside a try,
- clamps the result to 0-100,
- keeps only `score` and `reason`, with `reason` truncated to about 300 characters,
- returns `None` on failure. `None` means: don't store and don't alert (see F-01).

Move the content access inside the try.

### F-04. `enrich` drops jobs without details and crashes on unusual JSON-LD (medium, Bug)

**Where**
- `scrap.py:329-330`: `if not details: continue`.
- `scrap.py:184-191`: `node.get`, `hiringOrganization.get`, and `html_to_lines` on a non-string.
- `scrap.py:307-313`: the same pattern for SmartRecruiters details.

**Reproduction**
- `t3` section A: a job whose page has no JSON-LD is saved but never scored, and run 2 prints `new 0`.
- `t3` section B: a string `hiringOrganization`, a string inside `@graph`, a top-level list of strings, or a dict `description` all raise outside the try. An `@type` given as a list (`["JobPosting"]`) is not recognised.

**Why it matters.** All three HTML sources carry JSON-LD today (live probe, 4/4 sampled on each). So the drop happens mainly on a timeout or a layout change, and each such job is lost silently and for good.

**Fix**
- When details fail, score the job on its title and feed data. Keep "fetch failed, retry later" separate from "no JSON-LD, score without a description".
- Add `isinstance` guards.
- Wrap each job's enrich step in try/except.

### F-05. One user's SES rejection or missing email stops every later user (medium, Bug)

**Where:** `scrap.py:398` (`send_email` has no try) and `scrap.py:426` (`user["email"]`; `user["user_id"]` at `:368`).

**Reproduction:** `t3` section D (an SES `MessageRejected`) and section F (a users row without `email`, which raises `KeyError` and aborts the run).

**Why it matters:** users who come later in the scan are never scored or alerted, and F-01 makes that permanent.

**Fix:** check each user record before using it, and wrap each user's `score_for_user` and `send_alerts` in try/except with a log line.

### F-06. Model output keys override job fields in the alert email (medium, Design risk)

**Where**
- `scrap.py:377`: `alerts.append({**job, **match})`.
- `scrap.py:248-271`: the prompt. The untrusted description comes after the output-format instruction, with no delimiters and no system prompt, and the title has no length limit.

**Reproduction.** `t1`: a stubbed reply `{"score":95,"reason":"Perfect","link":"https://attacker.example/apply","employer":"Trusted Bank"}` produced an SES body containing that link and employer.

**Unverified:** whether Haiku 4.5 actually follows an injected "respond with …" in a job description. A handful of injected descriptions sent to Bedrock would confirm it. That costs a little and needs AWS access.

**Why it matters:** a job ad's author can raise their own score and, through the merge, change the link the user is told to click.

**Fix**
- Merge only the allowed keys: `{**job, "score": s, "reason": r}`.
- Put the instructions in `system`.
- Wrap the posting in `<job_posting>` tags marked as data.
- Truncate title, employer and location.

### F-07. No CSRF protection on `POST /status`; weak session cookie settings (medium, Design risk)

**Where:** `app.py:13-14` (no session config), `app.py:166-174`, and `templates/index.html:478` and `:644-648` (no token).

**Reproduction.** `flask/harness.py`:
- A POST with `Origin` and `Referer` set to `https://evil.test` returned 302, and the job's status changed to `dismissed`.
- The cookie is `session=…; HttpOnly; Path=/`, with `SESSION_COOKIE_SECURE=False` and `SAMESITE=None`.
- A cookie captured before `/logout` still returns 200 afterwards. Flask sessions live on the client for 31 days.

**Why it matters.** Firefox and Safari don't default cookies to Lax. Any page the user visits can therefore dismiss or alter jobs, hiding them from the default "new" tab. With F-08, it can also create rows.

**Fix**
- Set `SESSION_COOKIE_SECURE=True`, `SESSION_COOKIE_SAMESITE="Lax"`, and a shorter `PERMANENT_SESSION_LIFETIME`.
- Check `Origin` against the dashboard's own origin, or add a CSRF token to the form and to the bulk `fetch`.

### F-08. `/status` accepts any status and any job id, and creates rows (medium, Bug)

**Where:** `app.py:168-173`. `UpdateItem` upserts, and nothing is checked against `STATUSES` or existing rows.

**Reproduction** (`flask/harness.py` and `harness2.py`):

| Request | Result |
|---|---|
| A status outside `STATUSES` | Stored. The row then appears in no tab except "All". |
| `id=does-not-exist` | Creates an orphan row |
| An id that only another user was matched to | Creates a row, and that job appears on this user's dashboard |
| An empty id, or one over 1024 bytes | 500 |

Cross-user writes were *not* possible: `user_id` always comes from the signed session.

**Fix**
- Return 400 unless `status in STATUSES` and the id is 1–1024 bytes long.
- Add `ConditionExpression="attribute_exists(job_id)"`; when it fails, return 404.

### F-09. One bad stored value makes the whole dashboard return 500 (medium, Bug)

**Where:** `app.py:84-87`, `:138`, `:143`, `:147` and `:158`.

**Reproduction** (`flask/harness.py`, section 6). Each of these values, stored in a single row, gives a 500 for the user's entire dashboard:
- a score of `'high'` or `'72.5'`, stored as a string
- a naive `posted_at` or `last_seen`
- a `last_seen` that isn't a date
- `first_seen=None`
- `None` or a `Decimal` inside `description`

The only path that writes these values today is F-03 (a string score). No writer currently produces naive dates.

**Unverified:** a `last_seen` ending in `Z` would also give a 500 on Python < 3.11. That depends on the dashboard host's Python version.

**Fix**
- Add a tolerant `parse_ts()` that accepts `Z`, makes naive datetimes UTC, and returns `None` on error.
- Convert the score safely.
- Convert description lines with `str(l)`, skipping `None`.
- Sort by `j.get("first_seen") or ""`.

### F-10. `batch_get_item` UnprocessedKeys are ignored (medium, Bug)

**Where:** `app.py:119-124`.

**Reproduction:** the harness returned half of 10 keys as unprocessed. The page loaded with 200 and said "5 tracked", with no error.

**Why it matters:** under throttling, or near the 16 MB response limit (descriptions are large), jobs disappear at random and the counts are wrong. CLAUDE.md asks for batch operations to be handled properly.

**Fix:** retry `UnprocessedKeys` with backoff, and log any keys still missing.

### F-11. Lambda 15-minute limit on larger batches (medium, Design risk, Unverified)

**Where**
- `scrap.py:173` and `:297`: 1 s sleep per job.
- `scrap.py:203-214`: `get_item` + `put_item` per job, not batched.
- `scrap.py:424-425`: Bedrock calls run one after another for every user × job pair.

**Estimate:** 200 new jobs × 2 users comes to about 900–2400 s, depending on assumed latency (`t3` section H). The Lambda maximum is 900 s.

**Why it matters:** a first run, a backlog after an outage, or a new user can hit the limit. With F-01, the unfinished part is lost.

**To confirm:** the configured timeout and the `REPORT Duration` lines in CloudWatch.

**Fix**
- Cap the batch per run and use F-01's status to carry the rest over.
- Stop cleanly when `context.get_remaining_time_in_millis()` runs low.
- Batch the DynamoDB writes.

### F-12. Personal email and personal hostname in a public repo (medium, Design risk)

**Where**
- `add_job.py:15`: a personal Gmail address as the default `USER_EMAIL`, committed in `88ba3e1`.
- `app.py:30` and `:97`: the dashboard's personal hostname, hard-coded in the logout and callback URLs.
- `app.py:20`: the Cognito region is hard-coded (`eu-central-1`), contrary to CLAUDE.md's region rule.

**Evidence:** `gh repo view` reports the repo as **PUBLIC**.

**Why it matters:** the owner's rule is that public repos contain no hostnames or personal details. CLAUDE.md also forbids hard-coded emails.

**Fix**
- Move both into env vars, for example `PUBLIC_BASE_URL` and a required `USER_EMAIL`.
- Rewriting history to remove them is the owner's call.

### F-13. SmartRecruiters returns nothing with the default company and reads only 100 postings (medium, Bug)

**Where:** `scrap.py:140-145`, `:323`, `:418` and `:431`.

**Reproduction**
- A public GET for the default company today returns `totalFound 0`. As the code stands, the source contributes nothing.
- `t2` with `totalFound=250` sent one request and got 100 postings. There is no `offset` loop.

**Unverified:** whether production sets a different `COMPANY_NAME`. Checking the Lambda's environment variables would confirm it.

**Fix**
- Confirm the company identifier.
- Paginate with `offset` until `totalFound`.
- Log the count when it is zero.

### F-14. `feedparser.parse(url)` has no timeout, and failed feeds look empty (low, Design risk)

**Where:** `scrap.py:75` and `:124`. feedparser's `http.py` calls `opener.open()` with no timeout.

**Reproduction:** in `t2`, an HTML 503 page gave `[]` with `bozo=False`, and nothing was logged.

**Unverified:** an actual hang against a stalled server.

**Fix:** fetch with `requests.get(url, timeout=15)` and `raise_for_status()`, pass the result to `feedparser.parse(resp.content)`, and log the entry count per feed.

### F-15. EXCLUDE entries with capitals never match (low, Bug)

**Where:** `scrap.py:37`. `"Sales & Guest Relations Representative"` and `"Breakfast"` are compared against lower-cased titles at `:78` and `:151`.

**Reproduction:** in `t2`, both titles were kept.

**Also:** No Fluff Jobs and Randstad don't apply EXCLUDE at all.

**Fix:** lower-case and `fold()` the list, and apply it in every fetcher.

### F-16. Scraped `link` rendered as an href without a scheme check (low, Design risk, Unverified)

**Where:** `templates/index.html:477`.

**Reproduction:** `link='javascript:alert(document.cookie)'` renders as is. Autoescape doesn't check the scheme. There is no CSP.

**Unverified:** whether a click runs the script, given `target="_blank"`. It also needs a compromised feed. Clicking such a link in Firefox and in Chrome would confirm it.

**Fix:** only allow `http` and `https` links (use `#` otherwise), and add a CSP.

### F-17. Open redirect through the Referer header (low, Bug)

**Where:** `app.py:174`.

**Reproduction:** a POST with `Referer: https://evil.test/phish` gave `302 → https://evil.test/phish`.

**Fix:** redirect to `url_for("index")`, or only accept a same-host referrer.

### F-18. `/callback` returns 500 on an unexpected token shape (low, Bug)

**Where:** `app.py:57-58`.

**Reproduction:** a token without `userinfo`, or a `userinfo` without `sub`, gives a 500.

**Fix:** treat missing data as a failed login (redirect to `/login` and log it), and call `session.clear()` before setting the identity.

### F-19. `add_job.py` ignores table env vars and overwrites existing rows (low, Bug)

**Where**
- `add_job.py:67-68`: the table names `"jobs"` and `"user_jobs"` are hard-coded.
- `:73`: `next()` raises a bare `StopIteration` when no user matches.
- `:83` and `:89`: plain `put_item`. Re-adding a job resets the user's status to `new` and changes `first_seen`.
- `:86`: the same unchecked score as F-03.

**Fix**
- Use `os.environ["JOBS_TABLE"]` and `os.environ["USER_JOBS_TABLE"]`.
- Give a clear error when no user matches.
- Use a conditional put.

### F-20. Dashboard JS: selectors from raw ids; bulk actions ignore failures (low, Bug)

**Where**
- `templates/index.html:609` and `:627`: `'.job[data-id="' + id + '"]'`. An id containing `"` throws a SyntaxError, which aborts that checkbox's handler. Not run in a real browser.
- `:643-651`: there is no `res.ok` check and no `.catch`. A failure, or an expired session (a CORS-blocked redirect), does nothing visible. This is open issue #8.

**Fix**
- Use `box.closest('.job')`, or `CSS.escape`.
- Check `r.ok`, use `redirect: 'manual'`, and show an error.

### F-21. Dead code and an unrelated root `index.html` (low, Design risk)

- **Root `index.html`.** The 40 KB `index.html` in the repo root is an "AIF-C01 // Study Hub" page. It was committed with the Flask app in `541e222`, is not used by jobscrape, and is published in a public repo.
- **Open issue #7** (escapeHtml) refers to this file, not to the dashboard template.
- **Dead code:**
  - `SEARCHES` (`scrap.py:21-34`) is unused, because Profession is read only from users' `searches`.
  - `include` (`scrap.py:350`) is computed but never used.
  - The template's `last_scrape` (`templates/index.html:422`) is never passed in.

**Fix:** remove the stray file and the dead code, and close #7 as not applicable.

### F-22. Tests cover only the title filter and need a manual venv (low, Design risk)

**Where:** `tests/test_title_filter.py` is the only test.

**Evidence:** `python3 -m unittest discover tests` fails with `ModuleNotFoundError: feedparser` unless a venv with `requirements.txt` is set up. There are no tests for the pipeline, for `app.py`, or for `parse_score`, despite CLAUDE.md's testing standard. Issues #5 and #10 track this.

**Fix**
- Add pure-code tests for `parse_score`, the fetcher field handling and `parse_ts` (none of these need AWS).
- Document `python -m venv venv && pip install -r requirements.txt` in the README.

## Fix plan

### I can do alone (code + tests on a branch; nothing deployed)

1. **F-03:** `parse_score` with tests. Do this first, because F-01 relies on it.
2. **F-01:** pipeline status on jobs, retry of jobs not yet scored, no placeholder 0. Together with **F-05**, per-user try/except.
3. **F-02** and **F-04:** per-source and per-entry error isolation, JSON-LD guards, scoring without details.
4. **F-06:** allowed-key merge, system prompt, delimited posting.
5. **F-09**, **F-10**, **F-18:** dashboard hardening (`parse_ts`, safe score, UnprocessedKeys retry, callback guard).
6. **F-07**, **F-08**, **F-17:** cookie flags, Origin/CSRF check, `/status` validation with a condition expression, safe redirect.
7. **F-14**, **F-15**, **F-16**, **F-20:** feed timeout and logging, EXCLUDE fix, link scheme filter and CSP, JS selector and bulk error handling.
8. **F-19**, **F-21**, **F-22:** `add_job.py` cleanup, remove dead code and the stray `index.html`, more tests and README setup steps.
9. **F-12, code part:** move the hostname and email defaults into env vars. The README and `.env.example` get the new variable names.
10. **F-11, code part:** batch cap and remaining-time check (after F-01).

### Needs you

- **N-1 (F-12):** decide whether to rewrite git history (force-push) to remove the email and hostname from the public repo, and set the new env vars (for example `PUBLIC_BASE_URL`) on the dashboard host.
- **N-2 (F-13):** in the AWS console, check the Lambda's `COMPANY_NAME` and whether SmartRecruiters returns any jobs for it.
- **N-3 (F-11):** in the AWS console, check the Lambda's configured timeout and the recent CloudWatch `REPORT Duration` values.
- **N-4 (F-06):** OK a small paid Bedrock test with injected descriptions, to confirm whether Haiku follows them.
- **N-5 (F-07, F-09):** tell me the dashboard host's Python version and whether its reverse proxy serves plain HTTP. Also whether the Cognito user pool allows self sign-up; if it does, anyone can log in and use F-08.
- **N-6:** deploy the Lambda and the dashboard after the fixes are merged.
- **N-7:** decide on GitHub issues #1–#10: close or link the ones these findings cover (#1 → F-01/F-02, #3 → F-08, #7 → F-21, #8 → F-20).
