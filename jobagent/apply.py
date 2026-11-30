"""Hybrid applier.

Opens each ready job in a real browser window that remembers your logins.
- Greenhouse / Lever / Ashby / other plain forms: fills your details, uploads the
  resume and pastes the cover letter. Submits by itself only if
  auto_submit_career_pages is true AND every required field is filled.
- LinkedIn / Naukri / Indeed: opens the job; you click Apply / Easy Apply.
  The cover letter is already on your clipboard.
After each job you press a key in the terminal: a = applied, s = skip, l = later.
"""
import subprocess
from pathlib import Path

from .db import now

COLLECT_FIELDS = r"""
() => Array.from(document.querySelectorAll('input, textarea, select')).map((el, i) => {
  el.setAttribute('data-ja', String(i));   // stable handle so we fill the exact element we read
  const txt = (n) => (n && n.innerText || '').trim();
  let lab = '';
  const lb = el.getAttribute('aria-labelledby');
  if (lb) lab = lb.split(/\s+/).map(id => txt(document.getElementById(id))).join(' ');
  if (!lab && el.id) { try { lab = txt(document.querySelector(`label[for="${CSS.escape(el.id)}"]`)); } catch (e) {} }
  if (!lab) lab = txt(el.closest('label'));
  if (!lab) { const c = el.closest('.field, .application-question, .select, li, fieldset, div'); lab = txt(c && c.querySelector('label, legend, .application-label')); }
  const r = el.getBoundingClientRect();
  return {i, type: (el.type || 'text').toLowerCase(), tag: el.tagName.toLowerCase(), name: el.name || '',
          id: el.id || '', ph: el.placeholder || '', aria: el.getAttribute('aria-label') || '',
          role: el.getAttribute('role') || '', label: (lab || '').slice(0, 160),
          required: el.required || el.getAttribute('aria-required') === 'true',
          visible: !!(r.width || r.height), value: el.value || '',
          options: el.tagName === 'SELECT' ? Array.from(el.options).map(o => o.text.trim()) : []};
})
"""


LOGIN_SITES = ("linkedin", "naukri", "indeed", "glassdoor", "wellfound", "cutshort", "instahyre", "workday")
LOGIN_HELP = {
    "workday": "Workday asks you to create a free account per company the first time (use your own password).",
    "wellfound": "Log in to Wellfound, then click Apply - a short note works better than the full letter.",
    "instahyre": "Log in to Instahyre and click Apply / Interested.",
    "cutshort": "Log in to Cutshort and click Apply.",
}
CAREER_HELP = {
    "smartrecruiters": "Click \"I'm interested\" on the job page; when the form opens, press f here to fill it.",
}


def kind_of(url):
    u = (url or "").lower()
    for k in ("greenhouse", "lever.co", "ashbyhq", "smartrecruiters", "myworkdayjobs", "linkedin", "naukri",
              "indeed", "glassdoor", "wellfound", "cutshort", "instahyre"):
        if k in u:
            return {"lever.co": "lever", "myworkdayjobs": "workday"}.get(k, k)
    return "other"


def copy_to_clipboard(text):
    try:
        subprocess.run("clip", input=(text or "").encode("utf-16le"), check=False)
    except Exception:
        pass


def answer_for(text, profile, job):
    """Pick the value for a form field from its label text. None = leave it for you."""
    t = text.lower()
    india = any(w in (job.get("location") or "").lower() for w in (
        "india", "bengaluru", "bangalore", "hyderabad", "pune", "chennai", "mumbai", "delhi", "gurgaon",
        "gurugram", "noida", "kochi", "mangalore", "mangaluru", "karnataka", "kerala"))
    full = f"{profile['first_name']} {profile['last_name']}"
    rules = [  # (keywords, value) - first match wins; order matters
        (["gender", "race", "ethnic", "veteran", "disabilit", "pronoun"], None),  # voluntary: you decide
        (["legally", "authorized to work", "authorised to work", "eligible to work", "right to work"],
         "Yes" if india else None),
        (["sponsorship", "visa"], "No" if india else None),
        (["preferred first name", "preferred name"], profile["first_name"]),
        (["first name", "first_name", "firstname", "given name"], profile["first_name"]),
        (["last name", "last_name", "lastname", "surname", "family name"], profile["last_name"]),
        (["full name", "your name", "full_name"], full),
        (["email"], profile["email"]),
        (["phone", "mobile", "contact number"], profile["phone"]),
        (["linkedin"], profile.get("linkedin")),
        (["github"], profile.get("github")),
        (["portfolio", "website", "personal site"], profile.get("portfolio")),
        (["current ctc", "current salary", "current compensation", "current annual", "current fixed"],
         profile.get("current_ctc")),
        (["expected ctc", "expected salary", "expected compensation", "salary expectation", "desired salary",
          "desired annual salary", "annual salary", "salary requirement"], profile.get("expected_ctc")),
        (["notice", "start date", "joining", "when can you start", "available to start", "earliest"],
         profile.get("notice_period")),
        (["years of experience", "total experience", "experience (years)", "years experience",
          "how many years"], str(profile.get("years_experience"))),
        (["current company", "current employer", "most recent employer", "current organization"],
         profile.get("current_company")),
        (["city, state", "current city", "current location", "location (city)", "city", "location"],
         f"{profile.get('city')}, {profile.get('state', '')}, {profile.get('country')}".replace(", ,", ",")),
        (["country"], profile.get("country")),
    ]
    for keys, value in rules:
        if any(k in t for k in keys):
            return value
    return None


def _fill_combo(frame, el, value):
    """React-select / autocomplete boxes: type, then click the VISIBLE suggestion that matches.
    Returns True only if an option was really chosen."""
    want = str(value).split(",")[0].strip()
    tries = [want] + (["Mangalore"] if want.lower() == "mangaluru" else [])
    for attempt in tries:
        el.click()
        el.fill("")
        el.type(attempt, delay=40)
        for _ in range(8):  # suggestions may load from the network
            frame.wait_for_timeout(500)
            opts = frame.locator('[role="option"]:visible')
            if opts.count():
                break
        texts = opts.all_inner_texts() if opts.count() else []
        exact = [k for k, t in enumerate(texts) if t.strip().lower() == attempt.lower()]
        part = [k for k, t in enumerate(texts) if attempt.lower() in t.lower()]
        pick = (exact or part or [None])[0]
        if pick is not None:
            opts.nth(pick).click()
            frame.wait_for_timeout(300)
            return True
        el.press("Escape")
    return False


def autofill(frame, profile, letter, job=None):
    job = job or {}
    try:
        fields = frame.evaluate(COLLECT_FIELDS)
    except Exception:
        return [], []
    filled, missing = [], []
    resume_done = False
    for f in fields:
        text = " ".join([f["label"], f["name"], f["id"], f["ph"], f["aria"]]).lower()
        el = frame.locator(f'[data-ja="{f["i"]}"]')
        try:
            if f["type"] == "file":
                if not resume_done and "cover" not in text:
                    el.set_input_files(profile["resume_pdf"])
                    resume_done = True
                    filled.append("resume")
                continue
            if f["type"] in ("hidden", "checkbox", "radio", "submit", "button", "search", "password"):
                continue
            if f["value"] or (not f["visible"] and f["tag"] != "select"):
                continue
            if f["tag"] == "textarea":
                if any(w in text for w in ("cover", "additional information", "comments", "why", "anything else",
                                           "tell us", "message")):
                    el.fill(letter)
                    filled.append("cover letter")
                elif f["required"]:
                    missing.append(f["label"] or f["name"])
                continue
            value = f"{profile['first_name']} {profile['last_name']}" if f["name"] == "name" else \
                answer_for(text, profile, job)
            if value in (None, "", "None"):
                if f["required"]:
                    missing.append(f["label"] or f["name"] or f["id"])
                continue
            label = (f["label"] or f["name"])[:30]
            if f["tag"] == "select":
                opts = [o for o in f["options"] if str(value).split(",")[0].lower() in o.lower()]
                if opts:
                    el.select_option(label=opts[0])
                    filled.append(label)
                elif f["required"]:
                    missing.append(f["label"])
            elif f["role"] == "combobox":
                if not f["visible"]:
                    continue
                if _fill_combo(frame, el, value):
                    filled.append(label)
                elif f["required"]:
                    missing.append(f["label"])
            else:
                el.fill(str(value))
                filled.append(label)
        except Exception:
            if f["required"]:
                missing.append(f["label"] or f["name"])
            continue
    # blank names are hidden helper inputs behind dropdowns, not real questions
    return filled, [m for m in missing if m and m.strip()]


def try_submit(page):
    for sel in ("button:has-text('Submit application')", "button:has-text('Submit Application')",
                "#submit_app", "button[type=submit]:has-text('Submit')"):
        btn = page.locator(sel)
        if btn.count():
            btn.first.click()
            page.wait_for_timeout(6000)
            body = page.inner_text("body").lower()
            return any(w in body for w in ("thank", "application has been", "received your application",
                                           "successfully submitted"))
    return False


def smartrecruiters_form_url(url):
    """Job page -> the direct application form (skips the 'I'm interested' click)."""
    import re
    import requests
    m = re.search(r"smartrecruiters\.com/([^/]+)/(\d+)", url or "")
    if not m:
        return url
    try:
        d = requests.get(f"https://api.smartrecruiters.com/v1/companies/{m.group(1)}/postings/{m.group(2)}",
                         timeout=20).json()
        if d.get("uuid"):
            return (f"https://jobs.smartrecruiters.com/oneclick-ui/company/{m.group(1)}/publication/"
                    f"{d['uuid']}?dcr_ci={m.group(1)}")
    except Exception:
        pass
    return url


def fill_page(page, profile, job):
    filled, missing = [], []
    for fr in page.frames:
        f1, m1 = autofill(fr, profile, job["cover_letter"], job)
        filled += f1
        missing += m1
    print(f"  filled ({len(filled)}): {', '.join(filled) or 'nothing recognised on this page'}")
    if missing:
        print(f"  you need to answer: {'; '.join(m[:60] for m in missing[:8])}")
    return filled, missing


def run(db, cfg, profile, root, log, only=None):
    from playwright.sync_api import sync_playwright

    limit = cfg["apply"]["daily_limit"] - db.applied_today()
    if limit <= 0:
        log(f"Daily limit of {cfg['apply']['daily_limit']} reached. Come back tomorrow.")
        return
    if only:
        marks = ",".join("?" * len(only))
        queue = db.where(f"id IN ({marks})", tuple(only))
        queue.sort(key=lambda j: only.index(j["id"]))
    else:
        queue = db.where("status IN ('ready','later') ORDER BY status='later', coalesce(priority, score) DESC LIMIT ?",
                         (limit,))
    if not queue:
        log("No jobs ready. Run:  python run.py daily")
        return
    auto = cfg["apply"].get("auto_submit_career_pages", False)
    log(f"{len(queue)} jobs to go through (limit left today: {limit}). Browser opening...")
    log("Log in to LinkedIn / Naukri yourself the first time - the browser remembers it.\n")

    with sync_playwright() as p:
        prof_dir = str(root / "data" / "browser-profile")
        try:
            ctx = p.chromium.launch_persistent_context(prof_dir, headless=False, channel="chrome",
                                                       chromium_sandbox=True, no_viewport=True,
                                                       args=["--start-maximized"])
        except Exception:
            ctx = p.chromium.launch_persistent_context(prof_dir, headless=False, chromium_sandbox=True,
                                                       no_viewport=True)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        for n, job in enumerate(queue, 1):
            url = job["apply_url"] or job["url"]
            kind = kind_of(url)
            print("\n" + "=" * 70)
            print(f"[{n}/{len(queue)}] {job['title']}  @ {job['company']}   score {job['score']}")
            print(f"  {job['location']} | {job['salary'] or 'salary not listed'} | via {job['site']}")
            print(f"  why: {job['score_reason']}")
            if job["missing"]:
                print(f"  gaps: {job['missing']}")
            if job.get("emails"):
                print(f"  recruiter email in the post: {job['emails']}  (dashboard has a ready-made email)")
            print(f"  referral: dashboard -> 'Find referrers' for {job['company']} (referrals get far more replies)")
            copy_to_clipboard(job["cover_letter"])
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(2500)
                if kind == "lever" and "/apply" not in page.url:
                    page.goto(page.url.rstrip("/") + "/apply", wait_until="domcontentloaded")
                    page.wait_for_timeout(1500)
            except Exception as e:
                print(f"  could not open page: {str(e)[:80]}")

            if kind in LOGIN_SITES:
                print("  -> " + LOGIN_HELP.get(kind, "Click Apply / Easy Apply in the browser.")
                      + " Cover letter is on your clipboard (Ctrl+V).")
            else:
                if kind in CAREER_HELP:
                    print("  -> " + CAREER_HELP[kind])
                filled, missing = fill_page(page, profile, job)
                if auto and kind in ("greenhouse", "lever", "ashby", "smartrecruiters") and filled and not missing:
                    if try_submit(page):
                        db.update(job["id"], status="applied", applied_at=now(), notes="auto-submitted")
                        print("  SUBMITTED automatically.")
                        continue
                    print("  auto-submit didn't confirm - please check the page.")
                else:
                    print("  -> Check the form, answer anything left, then click Submit yourself.")

            print("  tip: f = fill the form that opened after you clicked Apply;"
                  " o = open in your normal browser if this site refuses this window")
            while True:
                c = input("  [a]pplied  [s]kip  [l]ater  [f]ill  [o]pen normally  [q]uit > ").strip().lower()[:1]
                if c == "o":
                    import webbrowser
                    webbrowser.open(job["url"])
                    print("  opened in your normal browser - cover letter is on your clipboard (Ctrl+V)")
                    continue
                if c == "f":
                    try:
                        page = ctx.pages[-1]  # the form may have opened in a new tab
                        fill_page(page, profile, job)
                    except Exception as e:
                        print(f"  could not fill: {str(e)[:80]}")
                    continue
                if c in ("a", "s", "l", "q"):
                    break
            if c == "q":
                break
            db.update(job["id"], status={"a": "applied", "s": "skipped", "l": "later"}[c],
                      applied_at=now() if c == "a" else None)
        ctx.close()
    log(f"Done. Applied today: {db.applied_today()}")
