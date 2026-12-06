# AI Job Agent

A Python agent that **finds software-developer jobs across India, ranks them against your resume with an LLM,
writes a tailored cover letter for each good match, and helps you apply**, while keeping the parts that can get
accounts banned (LinkedIn/Naukri "Easy Apply") in human hands.

One deep run checked **~10,000 listings from 8 sources and 60+ company career sites in under an hour**.
It found hundreds of relevant matches and wrote cover letters checked for invented claims.

## What it does

```
 SEARCH ───────────► FILTER ─────────► PRE-SCORE ───────► AI SCORE ─────────► LETTERS ──────► APPLY
 8 sources,          title, years,     keyword match     LLM reads JD +       tailored,        forms auto-filled
 60+ career sites    location, salary  (free, fast)      your resume, 0-100    fact-checked     on career pages
```

| Stage | How |
|---|---|
| **Search** | Naukri, Indeed, LinkedIn (guest, no login) via [JobSpy](https://github.com/speedyapply/JobSpy); Cutshort and Wellfound (embedded page data); Instahyre (public API); Greenhouse, Lever, Ashby, Workday and SmartRecruiters company boards (public JSON APIs) |
| **Auto-discovery** | Every apply link that points at a company's own Greenhouse/Lever/Ashby/Workday/SmartRecruiters board adds that company to the watch list, so coverage grows on its own |
| **Filter** | Drops senior titles, jobs asking more years than you have, non-India locations and below-minimum salaries |
| **Score** | A free keyword pre-score orders the queue; then an LLM scores each job 0-100 for shortlist likelihood and lists the skill gaps, in batches of 15 to keep usage low |
| **Prioritise** | Priority = AI score + preferred city / remote + freshness + salary outlook + direct-apply + recruiter email |
| **Write** | Cover letters and short pitches that use only facts from your resume (no admitted gaps, no invented skills) |
| **Apply** | Playwright opens each job in a browser that remembers your logins. On Greenhouse, Lever, Ashby and SmartRecruiters it fills fields, dropdowns and resume upload; on LinkedIn, Naukri and Instahyre you click Apply and paste the letter from your clipboard |
| **Track** | SQLite database, HTML dashboard (referral and recruiter search buttons), closed-job re-checks and an effectiveness report (funnel per source, skill gaps) |

## LLM without a paid API key

`jobagent/llm.py` runs the **Claude Code CLI in headless mode** (`claude -p --output-format json`) on your
existing Claude login, with a small model for scoring and a larger one for writing. Free fallback:
**Google Gemini** (`GEMINI_API_KEY` in `.env`).

## Quick start

```bash
pip install -r requirements.txt
python -m playwright install chromium
cp config/profile.example.yaml config/profile.yaml   # fill in your details (git-ignored)
python run.py check          # is the profile/resume ready?
python run.py daily          # search + score + letters + report + dashboard
python run.py top 20         # your top 20 jobs with apply links
python run.py apply          # go through them; forms filled where possible
```

| Command | What it does |
|---|---|
| `daily [--deep]` | Full pipeline; `--deep` looks back 14 days with more results per search |
| `find` / `score` / `write` | Individual stages |
| `top [N]` | Top N jobs by priority, with links |
| `apply [--only ID,ID]` | Browser-assisted applying (`f` = fill the page, `o` = open in your normal browser) |
| `recheck` | Drop jobs that have closed since they were found |
| `report` | Funnel per source, filter reasons, skill gaps, salary outlook |
| `dashboard` / `export` | HTML dashboard / cover letters as numbered text files |
| `mark ID applied\|interview\|offer\|rejected` | Track outcomes |

Everything is configured in `config/settings.yaml`: search terms, sites, company lists, filters, score
thresholds, usage caps and the daily apply limit.

## Cloud mode: daily jobs and resume tailoring on your phone

GitHub Actions runs the agent with no laptop needed, and a Telegram bot brings the results to your phone:

* **Every morning at 07:00 IST** (`.github/workflows/daily.yml`), it searches the last 3 days, scores the jobs, computes
  **ATS keyword match %** per job, writes letters, and sends you only jobs above both thresholds
  (`cloud.fit_min`, `cloud.ats_min`), e.g. `Fit 86 · ATS 86% · link`, plus a cover-letters file.
* **Send the bot any job description or job link** (`.github/workflows/bot.yml` checks every ~10 min). It replies
  with a **tailored resume (PDF + editable Word)**, ATS before→after, the changes made, the gaps it did *not* add
  (with how to answer if asked), a cover letter and a recruiter message.
* Every job gets a **permanent number** (cloud `#101, #102…`, laptop `L101…`) and arrives as its own message
  with **✅ Applied / ⏭ Not interested** buttons; a tapped job shows "✅ Applied · date" (with Undo).
  Typed commands also work: `applied 105`, `interview 105`, `/top`, `/applied`, `/stats`.

Privacy: your profile, resume source and career facts live in **GitHub secrets**. The job database is stored
between runs as an **encrypted** Actions cache. Nothing personal is committed or printed to the public logs.
Setup: `python run.py cloud-setup` (asks for your Telegram bot token and a free Gemini key, hidden as you type).
After editing your resume: `python run.py cloud-update`.

**Truthful tailoring:** `jobagent/tailor.py` uses only the MAIN resume and a private `career_facts.md`. A guard
rejects any tech skill that is in neither, and gaps are reported to you instead of being added.

## Project layout

```
run.py                     all commands
jobagent/sources.py        job boards + Greenhouse/Lever/Ashby
jobagent/sources_extra.py  Cutshort, Wellfound, Instahyre, Workday, SmartRecruiters, auto-discovery
jobagent/match.py          filters, keyword pre-score, LLM scoring, priority, cover letters
jobagent/llm.py            Claude CLI / Gemini access, JSON parsing with retry
jobagent/apply.py          Playwright form filling (stable field handles, React-select dropdowns)
jobagent/recheck.py        closed-job detection per site
jobagent/dashboard.py      static HTML dashboard
jobagent/db.py             SQLite storage and run history
resume/build.py            HTML -> one-page ATS-safe PDF resume builder
```

## Design choices

* **Human in the loop where it matters.** LinkedIn, Naukri and Indeed ban accounts that apply by bot, so
  the agent prepares everything and you click Apply. Auto-submit exists only for company career pages and is
  off by default.
* **Usage-aware AI.** Free filters and a keyword pre-score run before any LLM call. Scoring is batched and
  capped per run.
* **Truthful output.** Letters are generated only from the resume and profile, then checked for invented
  claims or admitted gaps before use.
* **Privacy.** Your profile, resumes, saved browser logins and the job database are git-ignored.

## Limits

Hirist, Foundit and Google Jobs block automated access. Workday applications need a per-company account.
Instahyre listings expose only skills, not full descriptions, so their scores are less precise.
