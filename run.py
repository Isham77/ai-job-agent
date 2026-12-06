"""Job Agent - finds, scores, writes and helps apply.

  python run.py check            is my profile/resume ready to send?
  python run.py daily            find + score + letters + dashboard   (run once a day)
  python run.py daily --deep     same, but looks back 14 days with more results per search
  python run.py find [--deep] [--sites naukri,indeed,linkedin,careers,startups,bigco]
  python run.py score            AI-score jobs that passed the filter
  python run.py write [--redo]   write cover letters for the best matches
  python run.py apply [--only ID1,ID2]   open ready jobs one by one and fill the forms
  python run.py report           how effective is the agent? funnel, sources, skill gaps
  python run.py export           save all cover letters as text files in output/letters/
  python run.py recheck          remove ready jobs that have closed since they were found
  python run.py top [N]          list your top N priority jobs with links (default 20)
  python run.py tailor <jd.txt|URL>  tailored resume (PDF + Word) for one job, with changes and gaps
  python run.py cloud-daily      (cloud) morning search + Telegram digest
  python run.py bot              (cloud) answer your Telegram messages
  python run.py cloud-setup      one-time: connect Telegram + Gemini, save secrets to GitHub
  python run.py cloud-update     after changing your MAIN resume/profile: update the cloud copy
  python run.py telegram-local   one-time: laptop searches also send their best jobs to Telegram
  python run.py ai-local         one-time: save a long-lived Claude token + Gemini backup key on this laptop
  python run.py relay-setup      one-time: free Cloudflare relay so the Telegram bot replies within ~1 minute
  python run.py dashboard        rebuild output/dashboard.html and open it
  python run.py mark ID applied|skipped|later|interview|rejected|offer
"""
import os
import sys
import time
import webbrowser
from collections import Counter
from datetime import datetime
from pathlib import Path

import yaml
from dotenv import load_dotenv

from jobagent import apply, cloud, dashboard, match, recheck, sources, sources_extra, tailor
from jobagent.db import DB
from jobagent.llm import LLM

ROOT = Path(__file__).resolve().parent
DISCOVERED = ROOT / "data" / "discovered_companies.json"
sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def log(msg):
    print(msg, flush=True)


def load():
    import os
    load_dotenv(ROOT / ".env")
    cfg = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    prof_path = ROOT / "config" / "profile.yaml"
    if not prof_path.exists() and os.getenv("JOB_AGENT_PROFILE"):
        prof_path.write_text(os.environ["JOB_AGENT_PROFILE"], encoding="utf-8")  # cloud: profile from a secret
    if not prof_path.exists():
        sys.exit("No config/profile.yaml yet. Copy config/profile.example.yaml to config/profile.yaml and fill it in.")
    profile = yaml.safe_load(prof_path.read_text(encoding="utf-8"))
    cfg["_preferred_locations"] = profile.get("preferred_locations")
    if os.getenv("JOB_AGENT_LLM"):  # e.g. "gemini" in the cloud, where the Claude login isn't available
        cfg["llm"]["provider"], cfg["llm"]["fallback"] = os.environ["JOB_AGENT_LLM"], None
    return cfg, profile, DB(ROOT / "data" / "jobs.db")


def cmd_check(cfg, profile, db, args):
    probs = match.profile_problems(profile)
    llm = LLM(cfg["llm"], ROOT / "data")
    log(f"AI available: {', '.join(llm.available()) or 'NONE - see README'}")
    if probs:
        log("NOT READY TO APPLY - fix these first:")
        for p in probs:
            log(f"  - {p}")
    else:
        log("Profile and resume look ready to send.")
    return not probs


def cmd_find(cfg, profile, db, args):
    t0 = time.time()
    s = cfg["search"]
    if "--deep" in args:
        s["hours_old"] = s.get("deep_hours_old", 336)
        s["results_per_site"] = {k: int(v * 1.6) for k, v in (s.get("results_per_site") or {}).items()}
        for k in ("cutshort", "wellfound"):
            cfg[k]["pages_each"] = cfg[k].get("pages_each", 2) + 2
        cfg["instahyre"]["max_each"] = cfg["instahyre"].get("max_each", 105) * 2
        log(f"DEEP search: last {s['hours_old'] // 24} days, more results per search.")
    groups = {"naukri", "indeed", "linkedin", "careers", "startups", "bigco"}
    if "--sites" in args:
        groups = set(args[args.index("--sites") + 1].split(","))
    if "--abroad-only" in args:  # only the Gulf / Singapore / Malaysia / remote searches
        s["terms"] = []
        groups = {"linkedin", "indeed"}
    s["sites"] = [x for x in s["sites"] if x in groups]

    stats = sources_extra.Stats()
    known, added = sources_extra.discover(db, DISCOVERED)
    if added:
        log(f"Discovered {len(added)} new company career boards from earlier jobs: {', '.join(added[:12])}"
            f"{' ...' if len(added) > 12 else ''}")
    title_ok = lambda t: match.title_problem(t, cfg) is None

    stages = [n for n, on in (("job boards", bool(s["sites"])), ("startups", "startups" in groups),
                              ("careers", "careers" in groups), ("bigco", "bigco" in groups),
                              ("linkedin details", "linkedin" in s["sites"])) if on]
    stage = lambda name: f"[stage {stages.index(name) + 1}/{len(stages)}, {round((time.time() - t0) / 60, 1)} min] "

    jobs = []
    if s["sites"]:
        log(stage("job boards") + f"Job boards ({', '.join(s['sites'])}) - no login...")
        jobs += sources.from_job_boards(cfg, log, stats)
    if "startups" in groups:
        log(stage("startups") + "Startup boards (Cutshort, Wellfound, Instahyre)...")
        for fn in (sources_extra.cutshort, sources_extra.wellfound, sources_extra.instahyre):
            try:
                jobs += fn(cfg, log, stats)
            except Exception as e:
                stats.error(fn.__name__, e)
                log(f"  {fn.__name__} failed: {e}")
    if "careers" in groups:
        log(stage("careers") + "Company career boards (Greenhouse, Lever, Ashby)...")
        jobs += sources.from_career_boards(cfg, ROOT / "data" / "ats_cache.json", log, stats, known)
    if "bigco" in groups:
        log(stage("bigco") + "Big-company career systems (Workday, SmartRecruiters)...")
        jobs += sources_extra.big_company_boards(cfg, known, title_ok, log, stats)

    per = Counter()
    new = passed = 0
    seen = set()
    for j in jobs:
        if not j["title"] or not j["url"] or j["id"] in seen or db.exists(j):
            continue
        seen.add(j["id"])
        reason = match.quick_filter(j, cfg, profile)
        j["status"] = "filtered" if reason else "candidate"
        j["filter_reason"] = reason
        j["kw"] = match.keyword_score(j, cfg)
        db.insert(j)
        new += 1
        per[(j["site"], "new")] += 1
        if not reason:
            passed += 1
            per[(j["site"], "passed")] += 1
    db.commit()

    if "linkedin" in s["sites"]:
        log(stage("linkedin details") + "LinkedIn job descriptions...")
        sources_extra.enrich_linkedin(db, cfg, log, lambda j: match.quick_filter(j, cfg, profile))

    st = stats.as_dict()
    for site in set(list(st) + [k[0] for k in per]):
        st.setdefault(site, {"listings": 0, "errors": []})
        st[site]["new"] = per[(site, "new")]
        st[site]["passed"] = per[(site, "passed")]
    db.log_run("find", {"sources": st, "listings": len(jobs), "new": new, "passed": passed,
                        "minutes": round((time.time() - t0) / 60, 1), "deep": "--deep" in args})
    log(f"\nFound {len(jobs)} listings -> {new} new -> {passed} passed the quick filter "
        f"({round((time.time() - t0) / 60, 1)} min).")


def cmd_score(cfg, profile, db, args):
    log("AI scoring...")
    match.score_jobs(db, LLM(cfg["llm"], ROOT / "data"), cfg, profile, log)
    match.update_priorities(db, cfg)


def cmd_write(cfg, profile, db, args):
    log("Writing cover letters for the best matches...")
    match.update_priorities(db, cfg)
    match.write_letters(db, LLM(cfg["llm"], ROOT / "data"), cfg, profile, log, redo="--redo" in args)
    cmd_export(cfg, profile, db, args)


def cmd_top(cfg, profile, db, args):
    """Print your top-priority ready jobs with links (default 20)."""
    n = int(args[0]) if args and args[0].isdigit() else 20
    match.update_priorities(db, cfg)
    rows = db.where("status='ready' ORDER BY priority DESC LIMIT ?", (n,))
    log(f"Top {len(rows)} jobs to apply to (priority = AI score + location, freshness, salary bonuses):\n")
    for i, j in enumerate(rows, 1):
        log(f"{i:3}. [{j['priority']:5.1f} | score {j['score']}] {j['title'][:55]} @ {j['company'][:28]}")
        log(f"      {j['location'][:40]} | {j['salary'] or 'salary not listed'} | {j['site']}")
        log(f"      {j['apply_url'] or j['url']}")
    log("\nCover letters: output/letters/ (same order).  Done one?  python run.py mark ID applied")


def send_laptop_digest(cfg, profile, db):
    """Send the laptop search's best jobs (with letters) to Telegram as an L-numbered list."""
    log("Sending the best jobs to Telegram...")
    cloud.compute_ats(db, profile, log)
    match.update_priorities(db, cfg)
    picked = cloud.pick_digest(db, cfg)
    match.write_letters(db, LLM(cfg["llm"], ROOT / "data"), cfg, profile, log, ids=[j["id"] for j in picked])
    cloud.digest(db, cfg, ROOT, log, picked, laptop=True)
    from jobagent import setup_cloud
    setup_cloud.push_laptop_jobs(db, log)  # lets the cloud bot understand "applied L105"


def cmd_relay_setup(cfg, profile, db, args):
    """One-time: deploy the free Cloudflare relay so the Telegram bot answers within ~1 minute."""
    from jobagent import relay_setup
    relay_setup.run(ROOT, log)


def cmd_ai_local(cfg, profile, db, args):
    """One-time: save a long-lived Claude token and/or a Gemini backup key in .env (this laptop only)."""
    import getpass
    env = ROOT / ".env"
    lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
    vals = {}
    tok = getpass.getpass("Paste the Claude token from 'claude setup-token' (hidden, Enter to skip): ").strip()
    if tok:
        vals["CLAUDE_CODE_OAUTH_TOKEN"] = tok
    key = getpass.getpass("Paste your Gemini API key as a backup (hidden, Enter to skip): ").strip()
    if key:
        vals["GEMINI_API_KEY"] = key
    if not vals:
        sys.exit("Nothing entered - nothing changed.")
    lines = [l for l in lines if l.split("=", 1)[0] not in vals] + [f"{k}={v}" for k, v in vals.items()]
    env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ.update(vals)
    log(f"Saved {', '.join(vals)} to .env (git-ignored, stays on this laptop). Testing...")
    llm = LLM(cfg["llm"], ROOT / "data")
    for prov in (["claude"] if "CLAUDE_CODE_OAUTH_TOKEN" in vals else []) + (["gemini"] if "GEMINI_API_KEY" in vals else []):
        try:
            reply = llm._claude("Be concise.", "Reply with exactly: OK", "haiku") if prov == "claude" else \
                llm._gemini("Be concise.", "Reply with exactly: OK")
            log(f"  {prov}: works ({reply.strip()[:20]})")
        except Exception as e:
            log(f"  {prov}: FAILED - {str(e)[:150]}")


def cmd_telegram_local(cfg, profile, db, args):
    """One-time: let laptop searches send results to your Telegram bot (saved only in .env on this laptop)."""
    import getpass
    import requests
    from jobagent.telegram import Bot, find_chat_id
    token = getpass.getpass("Paste your Telegram bot token (hidden): ").strip()
    me = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=30).json()
    if not me.get("ok"):
        sys.exit("That token didn't work - copy it again from @BotFather.")
    log(f"Bot found: @{me['result']['username']}. Now send 'hi' to it in Telegram... waiting")
    chat = None
    for _ in range(60):
        chat, _name = find_chat_id(token)
        if chat:
            break
        time.sleep(3)
    if not chat:
        sys.exit("Didn't see your message - send 'hi' to the bot and run this again.")
    env = ROOT / ".env"
    lines = [l for l in (env.read_text(encoding="utf-8").splitlines() if env.exists() else [])
             if not l.startswith(("TELEGRAM_BOT_TOKEN=", "TELEGRAM_CHAT_ID="))]
    lines += [f"TELEGRAM_BOT_TOKEN={token}", f"TELEGRAM_CHAT_ID={chat}"]
    env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    Bot(token, chat).send("💻 Laptop connected - laptop searches will send their best jobs here too.")
    log("Saved to .env (git-ignored, stays on this laptop). Laptop 'daily' runs now send results to Telegram.")


def cmd_cloud_daily(cfg, profile, db, args):
    """Cloud morning run: search (3 days), score, ATS %, letters, then send the best to Telegram."""
    c = cfg.get("cloud", {})
    if os.getenv("GITHUB_EVENT_NAME") == "schedule":  # GitHub's own (often late) schedule is only a backup
        from datetime import timedelta
        ist_today = (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()
        last = db.runs("find", 1)
        if last and (datetime.fromisoformat(last[0][0]) + timedelta(hours=5, minutes=30)).date() == ist_today:
            log("Today's search already ran (started on time by the relay) - this late backup run skips.")
            return
    cloud.relay_health(log)
    cfg["llm"]["max_score_per_run"] = c.get("max_score", 150)
    cfg["llm"]["score_batch_size"] = c.get("score_batch_size", 20)  # fewer, bigger AI calls on the free tier
    cmd_find(cfg, profile, db, args)
    cmd_score(cfg, profile, db, args)
    cloud.compute_ats(db, profile, log)
    match.update_priorities(db, cfg)
    picked = cloud.pick_digest(db, cfg)  # choose today's list first, then write letters only for those
    log(f"Writing cover letters for the {len(picked)} jobs being sent...")
    match.write_letters(db, LLM(cfg["llm"], ROOT / "data"), cfg, profile, log, ids=[j["id"] for j in picked])
    cloud.digest(db, cfg, ROOT, log, picked)
    cmd_report(cfg, profile, db, args)


def cmd_bot(cfg, profile, db, args):
    """Check Telegram for your messages (applied 3 / a JD to tailor) and reply."""
    cloud.poll(db, cfg, profile, ROOT, log)


def cmd_tailor(cfg, profile, db, args):
    """Tailor the MAIN resume to a JD on this laptop:  python run.py tailor jd.txt  (or a job URL)."""
    if not args:
        sys.exit("usage: python run.py tailor <jd.txt | job URL>")
    src = args[0]
    text = Path(src).read_text(encoding="utf-8") if Path(src).exists() else " ".join(args)
    jd = tailor.fetch_jd(text, db)
    if not jd:
        sys.exit("Couldn't read that link - save the JD text to a file and pass the file instead.")
    facts_p = ROOT / "config" / "career_facts.md"
    facts = facts_p.read_text(encoding="utf-8") if facts_p.exists() else ""
    meta = tailor.tailor(LLM(cfg["llm"], ROOT / "data"), (ROOT / "resume" / "resume_MAIN.html").read_text(encoding="utf-8"),
                         facts, jd, profile, log)
    name = f"resume_{tailor.safe_name(meta.get('company'))}"
    (ROOT / "resume" / f"{name}.html").write_text(meta["html"], encoding="utf-8")
    pdf = ROOT / "resume" / f"{profile['first_name']}_{profile['last_name']}_Resume_{tailor.safe_name(meta.get('company'))}.pdf"
    pages = tailor.render_pdf(meta["html"], pdf)
    tailor.to_docx(meta["html"], pdf.with_suffix(".docx"))
    nl = "\n"
    log(f"{nl}Tailored for {meta.get('role')} @ {meta.get('company')}")
    log(f"ATS keyword match: {meta.get('ats_before')}% -> {meta.get('ats_after')}%   pages: {pages}")
    log("Changes:" + "".join(f"{nl}  - {c}" for c in meta.get("changes", [])))
    log("Gaps (not added):" + "".join(f"{nl}  - {g}" for g in (meta.get("gaps") or ["none"])))
    log(f"Missing JD keywords: {', '.join(meta.get('missing_keywords', [])) or 'none'}")
    log(f"{nl}Files: {pdf}{nl}       {pdf.with_suffix('.docx')}")
    log(f"{nl}Cover letter:{nl}{meta.get('cover_letter')}{nl}{nl}Recruiter message:{nl}{meta.get('recruiter_message')}")


def cmd_cloud_setup(cfg, profile, db, args):
    """One-time: connect Telegram + Gemini and save them (and your resume/profile) as GitHub secrets."""
    from jobagent import setup_cloud
    setup_cloud.run(ROOT)


def cmd_cloud_update(cfg, profile, db, args):
    """After editing your MAIN resume, profile or career facts: send the new versions to the cloud."""
    from jobagent import setup_cloud
    setup_cloud.update_resume(ROOT)


def cmd_recheck(cfg, profile, db, args):
    log("Checking which ready/matched jobs are still open...")
    recheck.recheck(db, log)


def cmd_export(cfg, profile, db, args):
    """Save every ready cover letter as a text file in output/letters/ (best first)."""
    import re as _re
    out = ROOT / "output" / "letters"
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.txt"):
        old.unlink()
    rows = db.where("status IN ('ready','later') AND cover_letter IS NOT NULL ORDER BY coalesce(priority, score) DESC")
    for rank, j in enumerate(rows, 1):
        safe = _re.sub(r'[<>:"/\\|?*\r\n]+', " ", f"{j['company']} - {j['title']}").strip()[:90]
        body = (f"{j['title']} @ {j['company']}\n{j['location']} | {j['salary'] or 'salary not listed'} | via {j['site']}\n"
                f"Apply: {j['apply_url'] or j['url']}\nScore {j['score']} | priority {j['priority']} | {j['score_reason']}\n"
                + (f"Recruiter email: {j['emails']}\n" if j.get("emails") else "")
                + "\n" + "-" * 60 + "\n\n" + j["cover_letter"].strip() + "\n\n" + "-" * 60
                + f"\nShort pitch (for 'why you?' boxes / recruiter messages):\n{j.get('pitch') or ''}\n")
        (out / f"{rank:03d} {safe}.txt").write_text(body, encoding="utf-8")
    log(f"Exported {len(rows)} cover letters to {out}")


def cmd_dashboard(cfg, profile, db, args, open_it=True):
    match.update_priorities(db, cfg)
    p = dashboard.build(db, ROOT / "output" / "dashboard.html", datetime.now().strftime("%d %b %Y, %H:%M"),
                        profile)
    log(f"Dashboard: {p}")
    if open_it and "--no-open" not in args:
        webbrowser.open(p.as_uri())


def cmd_daily(cfg, profile, db, args):
    cmd_find(cfg, profile, db, args)
    cmd_score(cfg, profile, db, args)
    cmd_write(cfg, profile, db, args)
    cmd_report(cfg, profile, db, args)
    cmd_dashboard(cfg, profile, db, args)
    if os.getenv("TELEGRAM_BOT_TOKEN") and "--no-telegram" not in args:
        send_laptop_digest(cfg, profile, db)
    probs = match.profile_problems(profile)
    if probs:
        log("\nReminder - before applying, fix: " + "; ".join(probs))


def cmd_apply(cfg, profile, db, args):
    if not cmd_check(cfg, profile, db, args):
        log("\nApplying is blocked until the items above are fixed (so no company sees a half-done resume).")
        return
    match.update_priorities(db, cfg)
    only = args[args.index("--only") + 1].split(",") if "--only" in args else None
    apply.run(db, cfg, profile, ROOT, log, only=only)
    cmd_dashboard(cfg, profile, db, args, open_it=False)


def cmd_report(cfg, profile, db, args):
    q = lambda sql, *a: db.con.execute(sql, a).fetchone()[0]
    min_score = cfg["llm"]["min_score"]
    log("\n" + "=" * 72 + "\nEFFECTIVENESS REPORT\n" + "=" * 72)
    total = q("SELECT count(*) FROM jobs")
    log(f"Jobs in database: {total}")
    log(f"  removed by quick filter : {q('SELECT count(*) FROM jobs WHERE status=?', 'filtered')}")
    log(f"  waiting for AI score    : {q('SELECT count(*) FROM jobs WHERE status=?', 'candidate')}")
    log(f"  scored                  : {q('SELECT count(*) FROM jobs WHERE score IS NOT NULL')}")
    log(f"  good match (>= {min_score})      : {q('SELECT count(*) FROM jobs WHERE score>=?', min_score)}")
    log(f"  strong match (>= 65)    : {q('SELECT count(*) FROM jobs WHERE score>=65')}")
    log(f"  letter ready            : {q('SELECT count(*) FROM jobs WHERE status=?', 'ready')}")
    for st in ("applied", "interview", "offer", "rejected"):
        log(f"  {st:24}: {q('SELECT count(*) FROM jobs WHERE status=?', st)}")

    log("\nBy source (all time):  found -> passed filter -> scored -> good match")
    rows = db.con.execute(
        "SELECT site, count(*), sum(status!='filtered'), sum(score IS NOT NULL), sum(score>=?), "
        "round(avg(score),0) FROM jobs GROUP BY site ORDER BY sum(score>=?) DESC, count(*) DESC",
        (min_score, min_score)).fetchall()
    for site, n, p, s, g, a in rows:
        log(f"  {site:16} {n:6} -> {p or 0:5} -> {s or 0:5} -> {g or 0:4}   avg score {a if a is not None else '-'}")

    runs = db.runs("find", 1)
    if runs:
        ts, _, r = runs[0]
        log(f"\nLast search ({ts}, {r.get('minutes')} min{', deep' if r.get('deep') else ''}): "
            f"{r['listings']} listings, {r['new']} new, {r['passed']} passed")
        for site, v in sorted(r["sources"].items(), key=lambda kv: -kv[1].get("passed", 0)):
            errs = v.get("errors") or []
            flag = f"   PROBLEMS: {len(errs)} (e.g. {errs[0][:80]})" if errs else ""
            log(f"  {site:16} listings {v.get('listings', 0):5}  new {v.get('new', 0):5}  passed {v.get('passed', 0):4}{flag}")

    log("\nWhy jobs were filtered out (top reasons):")
    for reason, n in db.con.execute(
            "SELECT CASE WHEN filter_reason LIKE 'asks %' THEN 'asks more years than you have' "
            "WHEN filter_reason LIKE 'title has%' THEN 'senior / non-dev title' "
            "WHEN filter_reason LIKE 'pays max%' THEN 'listed salary below your minimum' "
            "ELSE filter_reason END r, count(*) FROM jobs WHERE status='filtered' GROUP BY r ORDER BY 2 DESC LIMIT 6"):
        log(f"  {n:6}  {reason}")

    gaps = Counter()
    for (m,) in db.con.execute("SELECT missing FROM jobs WHERE score>=35 AND missing IS NOT NULL AND missing!=''"):
        for g in m.split(","):
            g = g.strip().lower()
            if g and "year" not in g and "experience" not in g and len(g) < 40:
                gaps[g] += 1
    if gaps:
        log("\nSkill gaps holding you back (missing in jobs scoring 35+):")
        for g, n in gaps.most_common(12):
            log(f"  {n:4} jobs want  {g}")
    sal = db.con.execute("SELECT salary_fit, count(*) FROM jobs WHERE score>=? GROUP BY 1", (min_score,)).fetchall()
    if sal:
        log("\nSalary outlook for good matches: " + ", ".join(f"{k or 'unknown'} {n}" for k, n in sal))
    log("=" * 72)


def cmd_mark(cfg, profile, db, args):
    allowed = ("applied", "skipped", "later", "ready", "interview", "rejected", "offer")
    if len(args) < 2 or args[1] not in allowed:
        log("usage: python run.py mark ID " + "|".join(allowed))
        return
    fields = {"status": args[1]}
    if args[1] == "applied":
        fields["applied_at"] = datetime.now().isoformat(timespec="seconds")
    db.update(args[0], **fields)
    log("ok")


COMMANDS = {"check": cmd_check, "find": cmd_find, "score": cmd_score, "write": cmd_write,
            "daily": cmd_daily, "apply": cmd_apply, "dashboard": cmd_dashboard, "mark": cmd_mark,
            "report": cmd_report, "export": cmd_export, "recheck": cmd_recheck, "top": cmd_top, "cloud-daily": cmd_cloud_daily, "bot": cmd_bot,
            "tailor": cmd_tailor, "cloud-setup": cmd_cloud_setup, "cloud-update": cmd_cloud_update,
            "telegram-local": cmd_telegram_local, "ai-local": cmd_ai_local, "relay-setup": cmd_relay_setup}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(0)
    cfg, profile, db = load()
    COMMANDS[sys.argv[1]](cfg, profile, db, sys.argv[2:])
