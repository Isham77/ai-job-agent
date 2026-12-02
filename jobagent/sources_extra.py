"""Extra job sources: startup boards (Cutshort, Wellfound, Instahyre), big-company
career systems (Workday, SmartRecruiters), LinkedIn description enrichment and
automatic discovery of new company career boards."""
import json
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import quote

import requests

from .sources import UA, _job, clean_html

INDIA_WORDS = ("india", "bengaluru", "bangalore", "mangalore", "mangaluru", "hyderabad", "pune", "chennai",
               "mumbai", "delhi", "gurgaon", "gurugram", "noida", "kochi", "trivandrum", "mysore", "mysuru",
               "ahmedabad", "kolkata", "coimbatore", "jaipur", "karnataka", "kerala")


ABROAD_WORDS = ("uae", "united arab emirates", "dubai", "abu dhabi", "saudi", "riyadh", "jeddah", "qatar", "doha",
                "singapore", "malaysia", "kuala lumpur", "remote")


def in_india(text):
    """True for India - and for the chosen abroad regions / remote (name kept for compatibility)."""
    t = (text or "").lower()
    return any(w in t for w in INDIA_WORDS) or any(w in t for w in ABROAD_WORDS)


class Stats:
    """Per-source counters and errors for the effectiveness report."""

    def __init__(self):
        self.src = defaultdict(lambda: {"listings": 0, "errors": []})

    def add(self, site, n):
        self.src[site]["listings"] += n

    def error(self, site, msg):
        self.src[site]["errors"].append(str(msg)[:160])

    def as_dict(self):
        return {k: dict(v) for k, v in self.src.items()}


def _html(url):
    r = requests.get(url, headers=UA, timeout=40)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    return r.text


def _next_data(html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        raise RuntimeError("page has no embedded data (layout changed or blocked)")
    return json.loads(m.group(1))


# ------------------------------------------------------------------ Cutshort
def cutshort(cfg, log, stats):
    c = cfg.get("cutshort") or {}
    out = []
    for slug in c.get("pages", []):
        got = 0
        for page in range(1, c.get("pages_each", 2) + 1):
            url = f"https://cutshort.io/jobs/{slug}" + (f"?page={page}" if page > 1 else "")
            try:
                qs = _next_data(_html(url))["props"]["pageProps"]["dehydratedState"]["queries"]
                jobs = []
                for q in qs:
                    pdata = (((q.get("state") or {}).get("data") or {}).get("data") or {}).get("pageData") or {}
                    jobs = pdata.get("jobs") or jobs
            except Exception as e:
                stats.error("cutshort", f"{slug} p{page}: {e}")
                break
            if not jobs:
                break
            for j in jobs:
                sal = j.get("salaryRange") or {}
                salary, max_lpa = "", None
                if sal.get("max") and (sal.get("currency") or "INR") == "INR":
                    max_lpa = round(sal["max"] / 1e5, 1)
                    salary = f"{round((sal.get('min') or 0) / 1e5, 1)}-{max_lpa} LPA"
                exp = j.get("expRange") or {}
                experience = f"{exp.get('min')}-{exp.get('max')} Yrs" if exp.get("min") is not None else ""
                loc = j.get("locationsText") or ", ".join(j.get("locations") or [])
                rt = j.get("remoteType") or ""
                if "remote" in rt and "not" not in rt:
                    loc += " (Remote)"
                desc = "Skills: " + ", ".join(j.get("allSkills") or []) + "\n" + clean_html(j.get("sanitizedComment"))
                out.append(_job("cutshort", j.get("headline"), (j.get("companyDetails") or {}).get("name", ""),
                                loc, j.get("publicUrl"), j.get("publicUrl"), desc, salary, max_lpa, experience))
                got += 1
            time.sleep(1.5)
        log(f"  cutshort  {slug:45} {got} jobs")
        stats.add("cutshort", got)
    return out


# ----------------------------------------------------------------- Wellfound
_INR_L = re.compile(r"₹\s*([\d.]+)\s*L", re.I)


def wellfound(cfg, log, stats):
    w = cfg.get("wellfound") or {}
    out = []
    for path in w.get("pages", []):
        got = 0
        for page in range(1, w.get("pages_each", 2) + 1):
            url = f"https://wellfound.com/role/{path}" + (f"?page={page}" if page > 1 else "")
            try:
                st = _next_data(_html(url))["props"]["pageProps"]["apolloState"]["data"]
            except Exception as e:
                stats.error("wellfound", f"{path} p{page}: {e}")
                break
            n_before = got
            for key, s in st.items():
                if not key.startswith("StartupResult"):
                    continue
                for ref in s.get("highlightedJobListings") or []:
                    j = st.get(ref.get("__ref", ""))
                    if not j:
                        continue
                    comp = j.get("compensation") or ""
                    lakhs = [float(x) for x in _INR_L.findall(comp)]
                    max_lpa = max(lakhs) if lakhs else None
                    lo, hi = j.get("yearsExperienceMin"), j.get("yearsExperienceMax")
                    experience = f"{lo}-{hi} Yrs" if lo is not None else ""
                    loc = ", ".join(j.get("locationNames") or [])
                    if j.get("remote"):
                        loc = (loc + " (Remote: " + ", ".join(j.get("acceptedRemoteLocationNames") or ["anywhere"]) + ")").strip()
                    posted = ""
                    if j.get("liveStartAt"):
                        posted = datetime.fromtimestamp(j["liveStartAt"], timezone.utc).strftime("%Y-%m-%d")
                    jurl = f"https://wellfound.com/jobs/{j['id']}-{j.get('slug', '')}"
                    desc = f"Startup: {s.get('name')} - {s.get('highConcept', '')} ({s.get('companySize', '')})\n" \
                           f"Compensation: {comp}\n{j.get('description', '')}"
                    out.append(_job("wellfound", j.get("title"), s.get("name", ""), loc, jurl, jurl, desc,
                                    comp if comp else "", max_lpa, experience, posted))
                    got += 1
            if got == n_before:
                break
            time.sleep(2)
        log(f"  wellfound {path:45} {got} jobs")
        stats.add("wellfound", got)
    return out


# ----------------------------------------------------------------- Instahyre
def instahyre(cfg, log, stats):
    ih = cfg.get("instahyre") or {}
    out = []
    base = "https://www.instahyre.com/api/v1/job_search"
    for q in ih.get("queries", []):
        got = 0
        for off in range(0, ih.get("max_each", 105), 35):
            url = f"{base}?{q}&location={quote(ih.get('location', 'Bangalore'))}&years={ih.get('years', 2)}&limit=35&offset={off}"
            try:
                r = requests.get(url, headers=UA, timeout=30)
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}")
                objs = r.json().get("objects") or []
            except Exception as e:
                stats.error("instahyre", f"{q}: {e}")
                break
            for o in objs:
                emp = o.get("employer") or {}
                desc = (f"Skills: {', '.join(o.get('keywords') or [])}\nCompany: {emp.get('company_name')} - "
                        f"{emp.get('instahyre_note_short') or emp.get('company_tagline') or ''} "
                        f"(~{emp.get('employee_count')} employees, founded {emp.get('company_founded')})\n"
                        f"Instahyre lists this for about {ih.get('years', 2)} years of experience.")
                out.append(_job("instahyre", o.get("title"), emp.get("company_name", ""), o.get("locations", ""),
                                o.get("public_url"), o.get("public_url"), desc))
                got += 1
            if len(objs) < 35:
                break
            time.sleep(1.5)
        log(f"  instahyre {q:45} {got} jobs")
        stats.add("instahyre", got)
    return out


# ------------------------------------------------------------------- Workday
def workday(entry, terms, title_ok, stats):
    """entry looks like 'hp.wd5/ExternalCareerSite'."""
    host, site = entry.split("/", 1)
    tenant = host.split(".")[0]
    base = f"https://{host}.myworkdayjobs.com"
    api = f"{base}/wday/cxs/{tenant}/{site}"
    hdr = {**UA, "Accept": "application/json", "Content-Type": "application/json"}
    seen, out = set(), []
    for term in terms:
        r = requests.post(api + "/jobs", json={"appliedFacets": {}, "limit": 20, "offset": 0,
                                               "searchText": f"{term} India"}, headers=hdr, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        for p in r.json().get("jobPostings") or []:
            path, title = p.get("externalPath"), p.get("title", "")
            if not path or path in seen or not title_ok(title):
                continue
            seen.add(path)
            loc = p.get("locationsText", "")
            if "location" not in loc.lower() and not in_india(loc):
                continue  # "2 Locations" needs the detail page to decide
            try:
                info = requests.get(api + path, headers=hdr, timeout=30).json().get("jobPostingInfo") or {}
            except Exception:
                continue
            locs = ", ".join([info.get("location") or loc] + (info.get("additionalLocations") or []))
            if not in_india(locs):
                continue
            url = info.get("externalUrl") or f"{base}/en-US/{site}{path}"
            out.append(_job("workday", title, tenant, locs, url, url, clean_html(info.get("jobDescription")),
                            posted=(info.get("startDate") or "")[:10]))
            time.sleep(0.5)
        time.sleep(0.8)
    return out


# ----------------------------------------------------------- SmartRecruiters
def smartrecruiters(company, terms, title_ok, stats):
    base = f"https://api.smartrecruiters.com/v1/companies/{company}/postings"
    seen, out = set(), []
    for term in terms:
        r = requests.get(f"{base}?q={quote(term)}&country=in&limit=100", headers=UA, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        for p in r.json().get("content") or []:
            pid, title = p.get("id"), p.get("name", "")
            if not pid or pid in seen or not title_ok(title):
                continue
            seen.add(pid)
            try:
                d = requests.get(f"{base}/{pid}", headers=UA, timeout=30).json()
            except Exception:
                continue
            secs = ((d.get("jobAd") or {}).get("sections") or {})
            desc = "\n".join(clean_html((secs.get(k) or {}).get("text")) for k in
                             ("jobDescription", "qualifications", "additionalInformation"))
            loc = (p.get("location") or {}).get("fullLocation", "")
            url = d.get("postingUrl") or f"https://jobs.smartrecruiters.com/{company}/{pid}"
            out.append(_job("smartrecruiters", title, (p.get("company") or {}).get("name", company), loc, url,
                            d.get("applyUrl") or url, desc, posted=(p.get("releasedDate") or "")[:10]))
            time.sleep(0.4)
    return out


def big_company_boards(cfg, discovered, title_ok, log, stats):
    terms = cfg.get("career_search_terms") or ["java", "python", "backend", "full stack", "software engineer"]
    out = []
    todo = [(kind, fn, e) for kind, fn in (("workday", workday), ("smartrecruiters", smartrecruiters))
            for e in dict.fromkeys((cfg.get(kind) or []) + discovered.get(kind, []))]
    t0 = time.time()
    for i, (kind, fn, e) in enumerate(todo, 1):
        try:
            jobs = fn(e, terms, title_ok, stats)
            out += jobs
            stats.add(kind, len(jobs))
            note = f"{len(jobs)} relevant India jobs"
        except Exception as ex:
            stats.error(kind, f"{e}: {ex}")
            note = f"skipped ({str(ex)[:40]})"
        eta = (time.time() - t0) / i * (len(todo) - i) / 60
        log(f"  [{i}/{len(todo)}] {kind:15} {e:38} {note}   (~{eta:.0f} min left)")
    return out


# ------------------------------------------------------- LinkedIn enrichment
def enrich_linkedin(db, cfg, log, requalify):
    """Fetch full descriptions only for LinkedIn jobs that passed the title filter."""
    rows = db.where("site='linkedin' AND status='candidate' AND (description IS NULL OR length(description)<200)")
    rows = rows[: cfg["search"].get("linkedin_enrich_max", 80)]
    if not rows:
        return
    log(f"  fetching {len(rows)} LinkedIn descriptions slowly (to avoid blocks)...")
    done = blocked = 0
    for j in rows:
        m = re.search(r"/view/(?:[^/]*-)?(\d+)", j["url"])
        if not m:
            continue
        try:
            r = requests.get(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{m.group(1)}",
                             headers=UA, timeout=30)
        except Exception:
            continue
        if r.status_code == 429:
            blocked += 1
            if blocked >= 3:
                log("  LinkedIn is rate-limiting; the rest will be fetched next run.")
                break
            time.sleep(60)
            continue
        if r.status_code != 200:
            continue
        mm = re.search(r'show-more-less-html__markup[^>]*>(.*?)</div>', r.text, re.S)
        crit = re.findall(r'description__job-criteria-text[^>]*>\s*(.*?)\s*<', r.text, re.S)
        desc = clean_html(mm.group(1)) if mm else ""
        if crit:
            desc = f"Seniority/type: {', '.join(c.strip() for c in crit)}\n" + desc
        if desc:
            j["description"] = desc
            reason = requalify(j)
            db.update(j["id"], description=desc, status="filtered" if reason else "candidate", filter_reason=reason)
            done += 1
            if done % 10 == 0:
                log(f"    LinkedIn descriptions {done}/{len(rows)}")
        time.sleep(cfg["search"].get("linkedin_enrich_pause", 4))
    log(f"  LinkedIn descriptions fetched: {done}")


# ---------------------------------------------------------- auto-discovery
PATTERNS = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)")),
    ("lever", re.compile(r"jobs\.lever\.co/([A-Za-z0-9_.-]+)")),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)")),
    ("workday", re.compile(r"https?://([a-z0-9-]+\.wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)")),
    ("smartrecruiters", re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9_-]+)")),
]


def discover(db, path):
    """Learn new company career boards from the apply links of jobs already found."""
    known = json.loads(path.read_text()) if path.exists() else {}
    added = []
    for row in db.con.execute("SELECT url, apply_url FROM jobs"):
        for link in row:
            for kind, rx in PATTERNS:
                m = rx.search(link or "")
                if not m:
                    continue
                key = f"{m.group(1)}/{m.group(2)}" if kind == "workday" else m.group(1)
                if key.lower() in ("embed", "jobs", "job", "en-us"):
                    continue
                lst = known.setdefault(kind, [])
                if key not in lst:
                    lst.append(key)
                    added.append(f"{kind}:{key}")
    path.write_text(json.dumps(known, indent=1))
    return known, added
