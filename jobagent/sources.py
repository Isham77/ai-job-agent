"""Where jobs come from: job boards (no login) and company career boards."""
import hashlib
import html
import json
import re
import time

import requests

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"}


def make_id(url, title, company):
    if url:
        base, _, query = url.partition("?")
        # keep only the query parts that identify the job (Indeed uses ?jk=...)
        keep = "&".join(p for p in query.split("&") if p.split("=")[0] in ("jk", "id", "jobId", "gh_jid"))
        key = (base.rstrip("/") + ("?" + keep if keep else "")).lower()
    else:
        key = f"{title}|{company}".lower()
    return hashlib.sha1(key.encode()).hexdigest()[:12]


def clean_html(s):
    s = html.unescape(s or "")
    s = re.sub(r"<(br|/p|/li|/h\d)[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"[ \t]+", " ", s)
    return re.sub(r"\n\s*\n+", "\n", s).strip()


def _num(x):
    try:
        f = float(x)
        return None if f != f else f
    except (TypeError, ValueError):
        return None


def _str(x):
    if x is None:
        return ""
    if isinstance(x, float) and x != x:
        return ""
    return str(x)


def _lpa(amount, interval):
    if amount is None:
        return None
    mult = {"yearly": 1, "monthly": 12, "weekly": 52, "daily": 260, "hourly": 2080}.get(
        (interval or "yearly").lower(), 1)
    return round(amount * mult / 1e5, 1)


def _job(site, title, company, location, url, apply_url, desc, salary="", max_lpa=None,
         experience="", posted=""):
    return {
        "id": make_id(url, title, company), "site": site, "title": (title or "").strip(),
        "company": (company or "").strip(), "location": (location or "").strip(), "url": url,
        "apply_url": apply_url or url, "description": desc or "", "salary": salary,
        "max_lpa": max_lpa, "experience": experience, "posted": posted,
    }


# ---------------------------------------------------------------- job boards
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def find_emails(*texts):
    found = []
    for t in texts:
        if isinstance(t, (list, tuple)):
            t = " ".join(map(str, t))
        for e in EMAIL.findall(_str(t)):
            e = e.strip(".").lower()
            if not re.search(r"noreply|no-reply|example\.|\.(png|jpg|jpeg|gif|webp)$|sentry|wixpress", e) and e not in found:
                found.append(e)
    return ", ".join(found[:3])


def from_job_boards(cfg, log, stats=None, abroad=True):
    """India searches (sites x locations x terms) plus, if configured, abroad searches
    (Gulf, Singapore/Malaysia, remote worldwide, Bayt) with a shorter list of terms."""
    from jobspy import scrape_jobs

    s = cfg["search"]
    out = []
    per_site = s.get("results_per_site") or {}
    locations = s.get("locations") or [s.get("location", "India")]

    # task = (site, term, location, indeed country, remote-only)
    tasks = [(site, term, loc, "India", False) for site in s["sites"] for loc in locations for term in s["terms"]]
    if abroad:
        for a in s.get("abroad") or []:
            for site in a.get("sites", []):
                if site != "bayt" and site not in s["sites"]:
                    continue  # e.g. "--sites naukri" run: skip abroad LinkedIn/Indeed
                for term in s.get("abroad_terms") or s["terms"]:
                    tasks.append((site, term, a.get("location", ""), a.get("country", "India"), a.get("remote", False)))

    def fetch(site, term, loc, country, remote):
        kw = dict(site_name=[site], search_term=term,
                  results_wanted=per_site.get(site, s.get("results_per_search", 25)), hours_old=s["hours_old"],
                  country_indeed=country, linkedin_fetch_description=s.get("linkedin_full_descriptions", False),
                  verbose=0)
        if loc:
            kw["location"] = loc
        if remote:
            kw["is_remote"] = True
        return scrape_jobs(**kw)

    total = len(tasks)
    done = 0
    t0 = time.time()
    for site, term, loc, country, remote in tasks:
            for _once in (0,):
                done += 1
                if done > 1 and done % 6 == 1:
                    eta = (time.time() - t0) / (done - 1) * (total - done + 1) / 60
                    log(f"  -- searches {done - 1}/{total} done, ~{eta:.0f} min left --")
                try:
                    df = fetch(site, term, loc, country, remote)
                    if site == "linkedin" and len(df) == 0:
                        # LinkedIn rate-limits guests; wait and try once more
                        time.sleep(s.get("linkedin_retry_wait", 45))
                        df = fetch(site, term, loc, country, remote)
                        if len(df) == 0 and stats:
                            stats.error("linkedin", f"blocked/empty: {term} @ {loc}")
                except Exception as e:  # one site failing must not stop the rest
                    log(f"  {site:8} {term:22} failed: {str(e)[:90]}")
                    if stats:
                        stats.error(site, f"{term} @ {loc}: {e}")
                    continue
                if stats:
                    stats.add(site, len(df))
                for r in df.to_dict("records"):
                    cur = _str(r.get("currency")).upper()
                    lo, hi = _num(r.get("min_amount")), _num(r.get("max_amount"))
                    iv = _str(r.get("interval"))
                    salary, max_lpa = "", None
                    if hi or lo:
                        if cur in ("", "INR"):
                            max_lpa = _lpa(hi or lo, iv)
                            salary = f"{_lpa(lo, iv) or '?'}-{max_lpa} LPA"
                        else:
                            salary = f"{cur} {lo or '?'}-{hi or '?'} {iv}"
                    url = _str(r.get("job_url"))
                    desc = _str(r.get("description"))
                    if r.get("skills") is not None and _str(r.get("skills")):
                        desc = f"Skills: {_str(r.get('skills'))}\n{desc}"
                    j = _job(
                        site, _str(r.get("title")), _str(r.get("company")), _str(r.get("location")),
                        url, _str(r.get("job_url_direct")) or url, desc,
                        salary, max_lpa, _str(r.get("experience_range")), _str(r.get("date_posted"))[:10],
                    )
                    j["emails"] = find_emails(r.get("emails"), desc)
                    out.append(j)
                log(f"  {site:8} {(loc or country)[:12]:12} {term:24} {len(df)} jobs")
                time.sleep(s.get("linkedin_pause_seconds", 15) if site == "linkedin" else s.get("pause_seconds", 2))
    return out


# ------------------------------------------------------ company career boards
def _get(url):
    try:
        r = requests.get(url, headers=UA, timeout=25)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


def _greenhouse(slug):
    d = _get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
    if not d or not d.get("jobs"):
        return None
    name = slug
    return [_job("greenhouse", j.get("title"), name, (j.get("location") or {}).get("name", ""),
                 j.get("absolute_url"), j.get("absolute_url"), clean_html(j.get("content")),
                 posted=(j.get("updated_at") or "")[:10]) for j in d["jobs"]]


def _lever(slug):
    d = _get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    if not isinstance(d, list) or not d:
        return None
    out = []
    for j in d:
        cat = j.get("categories") or {}
        loc = cat.get("location") or ", ".join(cat.get("allLocations") or [])
        desc = (j.get("descriptionPlain") or "") + "\n" + "\n".join(
            f"{l.get('text')}: {clean_html(l.get('content'))}" for l in j.get("lists") or [])
        posted = time.strftime("%Y-%m-%d", time.localtime((j.get("createdAt") or 0) / 1000))
        out.append(_job("lever", j.get("text"), slug, loc, j.get("hostedUrl"), j.get("applyUrl"),
                        desc, posted=posted))
    return out


def _ashby(slug):
    d = _get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true")
    if not d or not d.get("jobs"):
        return None
    out = []
    for j in d["jobs"]:
        loc = j.get("location") or ""
        if j.get("isRemote"):
            loc = f"{loc} (Remote)".strip()
        out.append(_job("ashby", j.get("title"), slug, loc, j.get("jobUrl"), j.get("applyUrl"),
                        j.get("descriptionPlain") or clean_html(j.get("descriptionHtml")),
                        posted=(j.get("publishedAt") or "")[:10]))
    return out


ATS = {"greenhouse": _greenhouse, "lever": _lever, "ashby": _ashby}


def from_career_boards(cfg, cache_path, log, stats=None, discovered=None):
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    out, found, missing = [], [], []
    entries = list(cfg.get("ats_companies") or [])
    for kind in ("greenhouse", "lever", "ashby"):
        entries += [f"{kind}:{slug}" for slug in (discovered or {}).get(kind, [])
                    if slug not in entries and f"{kind}:{slug}" not in entries]
    for entry in entries:
        if ":" in entry:
            kind, slug = entry.split(":", 1)
            order = [kind]
        else:
            slug = entry
            order = [cache[slug]] if cache.get(slug) in ATS else list(ATS)
        jobs = None
        for kind in order:
            jobs = ATS[kind](slug)
            if jobs:
                cache[slug] = kind
                break
        if jobs:
            found.append(f"{slug}({kind}:{len(jobs)})")
            out.extend(jobs)
            if stats:
                stats.add(kind, len(jobs))
        else:
            missing.append(slug)
    cache_path.write_text(json.dumps(cache, indent=1))
    log(f"  career boards found ({len(found)}): {', '.join(found) or 'none'}")
    if missing:
        log(f"  not on Greenhouse/Lever/Ashby (skipped): {', '.join(missing)}")
    return out
