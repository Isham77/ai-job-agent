"""Quick filter -> AI score -> AI cover letter."""
import json
import re
from pathlib import Path

from .llm import LLMError, extract_json

INDIA = ["india", "bengaluru", "bangalore", "mangalore", "mangaluru", "hyderabad", "pune", "chennai",
         "mumbai", "delhi", "gurgaon", "gurugram", "noida", "kochi", "cochin", "trivandrum",
         "thiruvananthapuram", "mysore", "mysuru", "ahmedabad", "kolkata", "coimbatore", "jaipur",
         "indore", "chandigarh", "karnataka", "kerala", "remote", "anywhere"]
# sites that were already searched for India - only reject clearly foreign locations
BOARD_SITES = {"linkedin", "indeed", "naukri", "glassdoor", "cutshort", "instahyre", "workday", "smartrecruiters"}

# Abroad regions where employers commonly sponsor visas for Indian developers (see search.abroad in settings)
ABROAD = ["uae", "united arab emirates", "dubai", "abu dhabi", "sharjah", "ajman", "saudi", "riyadh", "jeddah",
          "dammam", "khobar", "qatar", "doha", "singapore", "malaysia", "kuala lumpur", "penang", "cyberjaya",
          "selangor", "petaling jaya"]
REMOTE_OK = ["worldwide", "anywhere", "global", "apac", "asia", "india"]
REMOTE_ELSEWHERE = ["united states", "usa", " us", "(us", "us)", "canada", "united kingdom", " uk", "europe", "emea",
                    "latam", "latin america", "germany", "australia", "new zealand", "mexico", "brazil"]


US_WORDS = ["united states", "usa", " us ", " us,", "(us", "us)", "u.s.", "new york", "san francisco", "seattle",
            "austin", "boston", "chicago", "los angeles", "denver", "atlanta", "dallas", "san jose", "palo alto",
            "mountain view", "sunnyvale", "remote - us", "remote, us", ", ca ", ", ny ", ", wa ", ", tx ", ", ma "]
SPONSORS = re.compile(r"visa sponsorship (is )?(available|offered|provided)|(will|can|able to) sponsor|"
                      r"sponsorship available|h-?1b (sponsorship|transfer)|relocation and visa", re.I)
NO_SPONSOR = re.compile(r"(no|not|unable to|cannot|can't|does not|do not)\s+(provide\s+|offer\s+)?(visa\s+)?sponsor|"
                        r"without (the need for )?sponsorship|must be (legally )?authori[sz]ed to work|"
                        r"us citizens? (only|required)|green card", re.I)


HIRES_INTL = re.compile(r"visa sponsorship|(will|can|able to) sponsor|sponsorship (is )?available|h-?1b|"
                        r"work from anywhere|anywhere in the world|hire (globally|internationally|worldwide)|"
                        r"open to (candidates|applicants) (from )?(anywhere|worldwide|globally|outside)|"
                        r"global(ly)? remote|remote[- ]first.{0,40}(global|worldwide|international)|"
                        r"international (candidates|applicants) (welcome|are welcome)|contractors? (worldwide|globally)|"
                        r"\bindia\b|relocation (support|assistance|package)", re.I)


def can_hire_from_india(job):
    """The JD itself shows a real path for someone in India: sponsorship, global remote, contractors, India, relocation."""
    desc = job.get("description") or ""
    return bool(HIRES_INTL.search(desc)) and not NO_SPONSOR.search(desc)


def is_us(job):
    return any(w in f" {(job.get('location') or '').lower()} " for w in US_WORDS)


def is_stretch(job):
    """Outside India and the chosen abroad regions, and not worldwide/APAC remote: US jobs and remote-elsewhere.
    These need work authorization, so they reach your phone only with a high fit (cloud.stretch_fit_min)."""
    loc = f" {(job.get('location') or '').lower()} "
    india = [w for w in INDIA if w not in ("remote", "anywhere")]
    if any(w in loc for w in india) or any(w in loc for w in ABROAD):
        return False
    if any(w in loc for w in REMOTE_OK) and not any(w in loc for w in REMOTE_ELSEWHERE):
        return False
    return is_us(job) or any(w in loc for w in REMOTE_ELSEWHERE)


def location_problem(job, cfg):
    """None if the job is in India, a chosen abroad region, remote you can do from India - or a US job with a
    real chance (US remote, or US onsite that offers visa sponsorship). Those 'stretch' jobs need a high fit."""
    loc = f" {(job.get('location') or '').lower()} "
    desc = (job.get("description") or "")[:6000]
    india = [w for w in INDIA if w not in ("remote", "anywhere")]
    if any(w in loc for w in india) or any(w in loc for w in ABROAD):
        return None
    if "remote" in loc or "anywhere" in loc or "worldwide" in loc:
        if NO_SPONSOR.search(desc) and any(w in loc for w in REMOTE_ELSEWHERE + US_WORDS):
            return "remote, but only for people already allowed to work there"
        return None  # worldwide/APAC remote, or US/other remote kept as a stretch (high bar later)
    if is_us(job):
        if SPONSORS.search(desc) and not NO_SPONSOR.search(desc):
            return None  # US onsite that says it sponsors visas
        return "US job without visa sponsorship"
    if not loc.strip() and job["site"] in BOARD_SITES:
        return None  # searched for India / abroad already, location just not given
    if job["site"] in BOARD_SITES and "india" in desc.lower():
        return None
    return "outside your regions"

PLACEHOLDER = re.compile(r"\[(add|job title|start|what you|a result|one line|your part|a real|degree|"
                         r"college|years|certifications)[^\]]*\]|you@example\.com|00000 00000", re.I)


# ----------------------------------------------------------------- profile
def resume_text(path):
    """Text of the resume - from the PDF, or from the HTML source (used in the cloud)."""
    try:
        if str(path).lower().endswith((".html", ".htm")):
            from .sources import clean_html
            raw = Path(path).read_text(encoding="utf-8")
            return clean_html(re.sub(r"(?is)<(style|title)[^>]*>.*?</\1>", " ", raw))
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(path).pages)
    except Exception as e:
        return f"(could not read resume: {e})"


def profile_problems(profile):
    """Things that must be fixed before any application is sent."""
    probs = []
    for f in ("email", "phone", "linkedin"):
        if not str(profile.get(f) or "").strip():
            probs.append(f"profile.yaml: '{f}' is empty")
    pdf = Path(profile.get("resume_pdf", ""))
    if not pdf.exists():
        probs.append(f"resume PDF not found: {pdf}")
    else:
        hits = sorted(set(m.group(0) for m in PLACEHOLDER.finditer(resume_text(pdf))))
        if hits:
            probs.append(f"resume still has {len(hits)} template placeholders, e.g. " + ", ".join(hits[:4]))
    return probs


def candidate_summary(profile):
    keep = {k: profile.get(k) for k in ("years_experience", "current_title", "current_company",
                                        "city", "target_roles", "preferred_locations",
                                        "expected_ctc", "notice_period")}
    text = PLACEHOLDER.sub("", resume_text(profile["resume_pdf"]))
    return (f"RESUME (template gaps removed):\n{text.strip()}\n\nEXTRA NOTES FROM CANDIDATE:\n"
            f"{profile.get('extra_notes', '')}\n\nPREFERENCES:\n{json.dumps(keep)}")


# ------------------------------------------------------------ quick filter
YEARS = re.compile(r"(\d{1,2})\s*(?:\+|plus)?\s*(?:-|–|to)?\s*(?:\d{1,2})?\s*\+?\s*(?:years|yrs|year)", re.I)


def min_years_required(text):
    nums = [int(m.group(1)) for m in YEARS.finditer(text or "") if 0 < int(m.group(1)) <= 15]
    return min(nums) if nums else None


def title_problem(title, cfg):
    f = cfg["filters"]
    t = f" {(title or '').lower()} "
    if not any(w in t for w in f["title_must_match"]):
        return "title not a dev role"
    bad = next((w for w in f["title_exclude"] if w in t), None)
    if bad:
        return f"title has '{bad.strip()}'"
    return None


def keyword_score(job, cfg):
    """Cheap, free pre-score: how many of your skills the job mentions."""
    text = f" {job['title']} {job.get('description') or ''} ".lower()
    return sum(1 for k in cfg.get("skill_keywords", []) if re.search(rf"(?<![a-z]){re.escape(k.lower())}(?![a-z])", text))


def quick_filter(job, cfg, profile):
    """Return None if the job passes, else a short reason."""
    f = cfg["filters"]
    reason = title_problem(job["title"], cfg)
    if reason:
        return reason
    if any(c.lower() in job["company"].lower() for c in f.get("exclude_companies") or [] if c):
        return "excluded company"
    reason = location_problem(job, cfg)
    if reason:
        return reason
    yrs = min_years_required(job.get("experience") or "") or min_years_required(job["description"])
    if yrs and yrs > f["max_years_required"]:
        return f"asks {yrs}+ years"
    floor = profile.get("expected_ctc_min_lpa")
    if job.get("max_lpa") and floor and job["max_lpa"] < floor:
        return f"pays max {job['max_lpa']} LPA"
    return None


def _ask_json(llm, system, prompt, kind, log, tries=2):
    """Ask the AI and parse JSON; retry once if the reply is malformed."""
    for attempt in range(1, tries + 1):
        try:
            return extract_json(llm.ask(system, prompt, kind=kind))
        except (LLMError, ValueError) as e:
            if attempt == tries:
                log(f"  {kind} batch failed after {tries} tries ({str(e)[:80]}) - will retry next run")
                return None
            prompt += "\n\nIMPORTANT: reply with valid JSON only - no comments, no trailing commas."


# ---------------------------------------------------------------- scoring
SCORE_SYSTEM = (
    "You are a strict, honest technical recruiter in India. You score how likely a candidate is "
    "to get shortlisted for each job. Reply with JSON only, no prose."
)


def _job_brief(j, n=1800):
    return {"id": j["id"], "title": j["title"], "company": j["company"], "location": j["location"],
            "salary": j.get("salary") or "not listed", "experience": j.get("experience") or "",
            "description": re.sub(r"\s+", " ", j["description"])[:n]}


def fair_mix(jobs):
    """Order jobs round-robin across sites (each site's best keyword matches first), so one site with
    keyword-dense listings (e.g. Instahyre's short skill lists) can't crowd out all the others."""
    by_site = {}
    for j in sorted(jobs, key=lambda j: (j.get("kw") or 0), reverse=True):
        by_site.setdefault(j["site"], []).append(j)
    queues = sorted(by_site.values(), key=lambda q: -(q[0].get("kw") or 0))
    out = []
    while any(queues):
        for q in queues:
            if q:
                out.append(q.pop(0))
    return out


def score_jobs(db, llm, cfg, profile, log):
    jobs = db.where("status='candidate'")
    if not jobs:
        log("  nothing new to score")
        return
    # best keyword matches first; cap per run so your Claude allowance isn't drained
    jobs = fair_mix(jobs)
    cap = cfg["llm"].get("max_score_per_run", 300)
    if len(jobs) > cap:
        log(f"  {len(jobs)} waiting; scoring {cap} now (a fair mix of every site, best keyword matches first), "
            "rest next run")
        jobs = jobs[:cap]
    mix = {}
    for j in jobs:
        mix[j["site"]] = mix.get(j["site"], 0) + 1
    log("  scoring mix: " + ", ".join(f"{k} {v}" for k, v in sorted(mix.items(), key=lambda x: -x[1])))
    summary = candidate_summary(profile)
    size = cfg["llm"]["score_batch_size"]
    min_score = cfg["llm"]["min_score"]
    yrs = profile.get("years_experience", 2)
    places = ", ".join(profile.get("preferred_locations") or ["anywhere in India"])
    roles = ", ".join(profile.get("target_roles") or ["software developer"])
    pay = profile.get("expected_ctc_min_lpa")
    pay_rule = (f"The candidate wants {pay}+ LPA (expected {profile.get('expected_ctc', '')}): product companies, "
                "funded startups and MNC product teams are likely; large IT service companies rarely pay that at "
                f"{yrs} years, so mark salary_fit unlikely and lower the score by about 15. ") if pay else ""
    for i in range(0, len(jobs), size):
        batch = jobs[i:i + size]
        prompt = (
            f"CANDIDATE\n{summary}\n\nJOBS\n{json.dumps([_job_brief(j) for j in batch], ensure_ascii=False)}\n\n"
            "For EVERY job return an object: {\"id\": str, \"score\": 0-100, \"reason\": \"max 18 words\", "
            "\"missing\": [\"key skills the job wants that the candidate lacks\"], "
            "\"salary_fit\": \"likely|unlikely|unknown\"}.\n"
            f"Target roles: {roles}. If the notes say the candidate is not looking for frontend-only roles, "
            "score jobs that are purely frontend/UI (React/Angular/Vue only) below 40.\n"
            f"Scoring: stack and role match matter most; the candidate has about {yrs} years, so roles needing up "
            f"to {yrs + 2} years fit; preferred locations: {places}; other Indian cities are fine. {pay_rule}"
            "Jobs OUTSIDE India: the candidate is an Indian citizen and needs an employer-sponsored work visa "
            "(Gulf, Singapore and Malaysia employers commonly sponsor). If the JD says no sponsorship, must already "
            "have work authorization, citizens/residents only or local candidates only, score below 35. US jobs and "
            "US/UK/EU-only remote roles: score 80+ only if the JD shows they hire from India (contractors, 'work from "
            "anywhere', international hiring, or visa sponsorship); otherwise score below 40. Remote roles "
            "that can be done from India are fine. Judge foreign salaries in their own currency (e.g. AED 10k+ or "
            "SGD 4.5k+ a month is good for 2 years). "
            "Be honest; do not inflate. Return a JSON array only."
        )
        results = _ask_json(llm, SCORE_SYSTEM, prompt, "score", log)
        if results is None:
            continue
        by_id = {str(r.get("id")): r for r in results if isinstance(r, dict)}
        for j in batch:
            r = by_id.get(j["id"])
            if not r:
                continue
            score = int(r.get("score") or 0)
            db.update(j["id"], score=score, score_reason=r.get("reason", ""),
                      missing=", ".join(r.get("missing") or []), salary_fit=r.get("salary_fit", ""),
                      status="matched" if score >= min_score else "low")
        n = min(i + size, len(jobs))
        log(f"  scored {n}/{len(jobs)} ({n * 100 // len(jobs)}%)")


# --------------------------------------------------------------- priority
DIRECT_APPLY = {"greenhouse", "lever", "ashby", "smartrecruiters"}


ALIASES = {"bengaluru": "bangalore", "bangalore": "bengaluru", "mangaluru": "mangalore", "mangalore": "mangaluru",
           "gurugram": "gurgaon", "gurgaon": "gurugram", "mumbai": "bombay", "chennai": "madras"}


def _preferred_cities(cfg):
    cities = set()
    for place in cfg.get("_preferred_locations") or ["Bengaluru"]:
        w = place.split("(")[0].strip().lower()
        if w and "remote" not in w and "anywhere" not in w:
            cities.add(w)
            if w in ALIASES:
                cities.add(ALIASES[w])
    return cities


def priority(j, cfg):
    """AI score adjusted for what makes an application more likely to pay off."""
    if j.get("score") is None:
        return None
    p = float(j["score"])
    loc = (j.get("location") or "").lower()
    if any(w in loc for w in _preferred_cities(cfg)):
        p += 6
    elif "remote" in loc:
        p += 4
    try:
        from datetime import date
        age = (date.today() - date.fromisoformat((j.get("posted") or "")[:10])).days
        p += 5 if age <= 2 else 2 if age <= 7 else -3 if age > 21 else 0
    except ValueError:
        pass
    p += {"likely": 5, "unlikely": -6}.get(j.get("salary_fit") or "", 0)
    if j.get("max_lpa") and j["max_lpa"] >= 12:
        p += 4
    if j.get("site") in DIRECT_APPLY:
        p += 2
    if j.get("emails"):
        p += 2
    return round(p, 1)


def update_priorities(db, cfg):
    for j in db.where("score IS NOT NULL"):
        db.con.execute("UPDATE jobs SET priority=? WHERE id=?", (priority(j, cfg), j["id"]))
    db.commit()


# ----------------------------------------------------------- cover letters
WRITE_SYSTEM = (
    "You write short, specific job applications for an Indian software developer. Use ONLY facts "
    "found in the candidate's resume and notes. Never invent employers, numbers, degrees, dates or "
    "skills. Never output placeholders or brackets. Plain, confident, human English. JSON only."
)


def write_letters(db, llm, cfg, profile, log, redo=False, ids=None):
    if ids is not None:  # only these jobs (e.g. the ones about to be sent to Telegram) that still lack a letter
        if not ids:
            log("  no jobs need a letter")
            return
        jobs = db.where(f"id IN ({','.join('?' * len(ids))}) AND cover_letter IS NULL", tuple(ids))
    else:
        status = "status IN ('matched','ready')" if redo else "status='matched'"
        jobs = db.where(f"{status} ORDER BY coalesce(priority, score) DESC LIMIT ?", (cfg["llm"]["max_letters_per_run"],))
    if not jobs:
        log("  no matched jobs need a letter")
        return
    summary = candidate_summary(profile)
    name = f"{profile['first_name']} {profile['last_name']}"
    size = cfg["llm"]["write_batch_size"]
    for i in range(0, len(jobs), size):
        batch = jobs[i:i + size]
        prompt = (
            f"CANDIDATE ({name})\n{summary}\n\nJOBS\n"
            f"{json.dumps([_job_brief(j, 2500) for j in batch], ensure_ascii=False)}\n\n"
            "For EVERY job return {\"id\": str, \"cover_letter\": str, \"pitch\": str}.\n"
            "cover_letter: 120-180 words, starts 'Dear Hiring Team,', names the company and role, links 2-3 "
            f"real things from the resume to what this job needs, ends with 'Regards,\\n{name}'. "
            "No generic filler like 'I am writing to express my interest'. Focus only on real strengths: "
            "do NOT mention skills the candidate lacks, years below the job's ask, or anything he hasn't "
            "done (no 'I have not used X', no 'I have less experience'). Just leave gaps out.\n"
            "pitch: 2 sentences for 'Why are you a good fit?' boxes or a recruiter message.\n"
            "Return a JSON array only."
        )
        results = _ask_json(llm, WRITE_SYSTEM, prompt, "write", log)
        if results is None:
            continue
        by_id = {str(r.get("id")): r for r in results if isinstance(r, dict)}
        for j in batch:
            r = by_id.get(j["id"])
            if r and r.get("cover_letter"):
                db.update(j["id"], cover_letter=r["cover_letter"].strip(),
                          pitch=(r.get("pitch") or "").strip(), status="ready")
        log(f"  wrote {min(i + size, len(jobs))}/{len(jobs)}")
