"""Add a job posting by hand (e.g. found on LinkedIn) and score it.

Edit the block below, then run:  python3 add_job.py
"""
import os
from datetime import datetime, timezone

from botocore.exceptions import ClientError
from dotenv import load_dotenv

import scrap  # reuse score_job and get_users

load_dotenv()

# ---------------------------------------------------------------- edit me

USER_EMAIL = os.environ.get("USER_EMAIL", "")  # which user this is for: set it in .env
STATUS     = "new"                     # new / interested / applied / ...

JOB = {
    "id":       "https://karrier.nisz.hu/alkalmazasuzemelteto-webes",
    "link":     "https://karrier.nisz.hu/alkalmazasuzemelteto-webes",
    "title":    "Junior alkalmazásüzemeltető (webes)",
    "employer": "NISZ Zrt.",
    "location": "Budapest",
    "salary":   "",
    "source":   "LinkedIn",
}

DESCRIPTION = """
Feladatok

Webes portálok és alkalmazások napi szintű üzemeltetése, rendelkezésre állásuk biztosítása
Alkalmazások monitorozása és felügyelete (ELK stack, Grafana)
Incidenskezelés: hibák diagnosztizálása, egyeztetés fejlesztőkkel, javítás koordinálása és végrehajtása
Verziófrissítések, patch-ek telepítése, változáskezelési folyamatok végrehajtása
CMS-alapú rendszerek (Drupal, WordPress) üzemeltetése
CI/CD pipeline-ok kialakításában és működtetésében való részvétel (GitLab CI)
Automatizált tesztek és üzemeltetési szkriptek kidolgozásában közreműködés
Üzemeltetési és rendszerdokumentáció készítése, karbantartása
Projektek szakmai támogatása, együttműködés fejlesztői csapatokkal
Elvárások

Legalább 1-2 éves hasonló munkakörben szerzett tapasztalat
Linux rendszerek magabiztos kezelése (CLI, shell scripting)
LAMP stack (Linux, Apache, MySQL/MariaDB, PHP) üzemeltetési tapasztalat
CMS rendszerek (Drupal, WordPress) üzemeltetési ismerete
Monitoring eszközök használata (ELK stack, Grafana)
Angol nyelvű technikai dokumentáció értése
Előny

Kubernetes ismerete
Docker konténerek napi szintű használatában szerzett gyakorlat
CI/CD pipeline-ok kialakításában szerzett tapasztalat (GitLab CI, Jenkins)
Modern JavaScript keretrendszerek ismerete (React, Angular, Node.js)
Infrastruktúra, mint kód (IaC) eszközök ismerete (Ansible, Terraform)
Monitoring és log-menedzsment rendszerek mélyebb ismerete (Prometheus, Kibana)
Ticket- és verziókezelő rendszerek használata (Jira, GitLab)
ITIL alapismeretek
Nagyvállalati vagy közigazgatási IT környezetben szerzett tapasztalat
"""

# ---------------------------------------------------------------- run


def main():
    # Table names from the settings like the Lambda (F-19: they were hard-coded here).
    jobs_t = scrap.jobs_table()
    uj_t = scrap.user_jobs_table()

    now = datetime.now(timezone.utc).isoformat()
    lines = [line.strip() for line in DESCRIPTION.strip().split("\n") if line.strip()]

    if not USER_EMAIL:
        raise SystemExit("Set USER_EMAIL (in your settings file) to the email of the users row this job is for")
    user = next((u for u in scrap.get_users() if u.get("email") == USER_EMAIL), None)
    if user is None:
        raise SystemExit(f"No users row with email {USER_EMAIL!r}")

    # Running the script twice must not reset a status or first_seen (F-19: plain put_item did).
    if "Item" in uj_t.get_item(Key={"user_id": user["user_id"], "job_id": JOB["id"]}):
        raise SystemExit("already in this user's list; nothing changed")

    job = {
        **JOB,
        "description": lines,
        "published": "",
        "posted_at": now,
        "first_seen": now,
        "last_seen": now,
    }
    try:
        jobs_t.put_item(Item=job, ConditionExpression="attribute_not_exists(id)")
        print("saved to jobs:", job["title"])
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
        print("already in jobs, kept as it is:", job["title"])

    match = scrap.score_job(job, user.get("profile", ""))
    if match is None:
        raise SystemExit("not scored (Bedrock or parse failure, see above); user_jobs not written")
    print("score:", match["score"], "-", match["reason"])
    item = {
        "user_id": user["user_id"],
        "job_id": job["id"],
        "status": STATUS,
        "score": match["score"],
        "reason": match["reason"],
        "first_seen": now,
    }
    if match.get("red_flag"):
        print("RED FLAG:", match["red_flag"])
        item["red_flag"] = match["red_flag"]

    uj_t.put_item(Item=item, ConditionExpression="attribute_not_exists(job_id)")
    print("saved to user_jobs as:", STATUS)


if __name__ == "__main__":
    main()
