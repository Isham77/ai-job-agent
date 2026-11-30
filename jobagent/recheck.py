"""Check whether ready jobs are still open, so you don't waste time on closed ones.

Reliable checks exist for Instahyre, LinkedIn, Greenhouse, Lever, Ashby,
SmartRecruiters and Workday. Naukri / Indeed / Cutshort / Wellfound pages block
or hide this, so those are left as they are (and very old ones are flagged).
"""
import re
import time
from datetime import date

import requests

from .sources import UA


def _status(url):
    try:
        r = requests.get(url, headers=UA, timeout=25, allow_redirects=True)
        return r.status_code, r.url, r.text
    except Exception:
        return None, url, ""


def is_open(job):
    """True = still open, False = closed, None = can't tell."""
    site, url = job["site"], job["url"] or ""
    if site == "instahyre":
        m = re.search(r"job-(\d+)-", url)
        if not m:
            return None
        code, _, _ = _status(f"https://www.instahyre.com/api/v1/job_search/{m.group(1)}")
        return None if code is None else code == 200
    if site == "linkedin":
        m = re.search(r"/view/(?:[^/]*-)?(\d+)", url)
        if not m:
            return None
        code, _, text = _status(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{m.group(1)}")
        if code == 404:
            return False
        if code != 200:
            return None
        return "No longer accepting applications" not in text
    if site == "smartrecruiters":
        m = re.search(r"smartrecruiters\.com/([^/]+)/(\d+)", url)
        if not m:
            return None
        code, _, text = _status(f"https://api.smartrecruiters.com/v1/companies/{m.group(1)}/postings/{m.group(2)}")
        if code == 404:
            return False
        return None if code != 200 else '"active":false' not in text.replace(" ", "")
    if site in ("greenhouse", "lever", "ashby", "workday"):
        code, final, _ = _status(url)
        if code is None:
            return None
        if code in (404, 410) or "error=true" in final:
            return False
        return code == 200
    return None


def recheck(db, log, statuses=("ready", "matched", "later")):
    marks = ",".join("?" * len(statuses))
    jobs = db.where(f"status IN ({marks})", statuses)
    closed = unknown = still = old = 0
    t0 = time.time()
    for i, j in enumerate(jobs, 1):
        state = is_open(j)
        if state is False:
            db.update(j["id"], status="closed", filter_reason=f"no longer open (checked {date.today()})")
            closed += 1
        elif state is True:
            still += 1
        else:
            unknown += 1
            try:
                if (date.today() - date.fromisoformat((j.get("posted") or "")[:10])).days > 45:
                    old += 1
            except ValueError:
                pass
        if i % 20 == 0 or i == len(jobs):
            eta = (time.time() - t0) / i * (len(jobs) - i) / 60
            log(f"  checked {i}/{len(jobs)} - closed so far {closed}  (~{eta:.0f} min left)")
        time.sleep(1.5 if j["site"] == "linkedin" else 0.4)
    log(f"Still open: {still} | closed and removed: {closed} | can't check (Naukri/Indeed/etc.): {unknown}"
        + (f", of which {old} were posted 45+ days ago - likely filled" if old else ""))
    return closed
