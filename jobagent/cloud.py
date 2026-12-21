"""Cloud mode (GitHub Actions): daily digest to Telegram, and a Telegram bot that tailors your resume
to any job you send it. Personal data comes from GitHub secrets; nothing personal is printed to logs.

Every job sent gets a PERMANENT number (cloud: #101, #102 ...; laptop: L101, L102 ...) and arrives as its
own message with buttons, so you can always see which jobs you applied to."""
import json
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

from . import ats, match, tailor
from .llm import LLM
from .telegram import Bot, buttons, esc

FIRST_NUMBER = 101  # numbering starts here so it never clashes with the old 1-12 daily lists

HELP = (
    "<b>🤖 Job agent - everything I can do</b>\n\n"
    "<b>📩 Every morning 7:00 (☁️ #numbers) and ~7:30 PM (💻 L-numbers)</b>\n"
    "I send the best NEW jobs, one message each, with a permanent number that never repeats "
    "(#101, #102 ... / L101, L102 ...). Fit = recruiter-style AI score, ATS = keyword match with your resume. "
    "Then ONE strong general cover letter (Java or Python, matching the day's jobs) + an HR message to edit.\n\n"
    "<b>✅ Track</b>\n"
    "Tap <b>✅ Applied</b> or <b>⏭ Not interested</b> under a job. Within ~1-2 min the message changes to "
    "\"✅ Applied · date\" so you can see at a glance what you've done. (↩ Undo if you tapped by mistake.)\n"
    "Or type, for one job or many at once:\n"
    "<code>applied 105</code> · <code>applied 105,108,110</code> · <code>applied [105,108]</code> · "
    "<code>applied 101-110</code> · <code>applied 101 to 110</code>\n"
    "Laptop jobs the same way with L: <code>applied L105</code> · <code>applied L101-L110</code> · "
    "<code>applied 105, L107</code>\n"
    "Same for <code>rejected</code>, <code>interview</code>, <code>offer</code>, <code>skip</code> (not interested) "
    "and <code>undo</code> (back to open), e.g. <code>rejected 101-104, L109</code>.\n"
    "Any job by link: <code>applied https://...</code>\n\n"
    "<b>📄 Tailored resume</b>\n"
    "Paste a job description (or a job link). In ~3-5 min: tailored resume PDF + editable Word, "
    "ATS before→after, what changed, gaps (with how to answer), cover letter, recruiter message.\n\n"
    "<b>⚡ Commands</b> (also in the / menu)\n"
    "/top - best open jobs you haven't applied to\n"
    "/resume - your MAIN resume PDF (to upload from your phone)\n"
    "/todo - jobs I sent that you haven't marked yet\n"
    "/applied - jobs you've applied to\n"
    "/stats - applied · interviews · offers\n"
    "/guide - the daily routine\n"
    "/extras - job-hunt ideas saved for later\n"
    "/help - this message\n\n"
    "ℹ️ Replies take about 1-2 minutes (longer during the 7 AM search). Anything else you type just gets "
    "a one-line hint."
)

GUIDE = (
    "<b>🗓 Daily routine (about 1 hour)</b>\n"
    "1. 7:00 - open the new jobs. Refresh your Naukri profile (re-save the headline).\n"
    "2. Apply to 8-12 jobs, highest first: MAIN resume (/resume) + today's general letter if the form asks.\n"
    "3. For your top 2-3 jobs: paste the JD here → upload the tailored resume instead.\n"
    "4. After each: tap ✅ Applied under that job.\n"
    "5. Send 2-3 referral requests on LinkedIn + message 1-2 recruiters.\n\n"
    "<b>📅 Weekly</b>\n"
    "• Sunday: deep search (GitHub → Actions → Daily job search → Run workflow → tick Deep).\n"
    "• 3 evenings: build skills (Docker, microservices, AWS, Redis, CI/CD). 30 min of DSA daily.\n"
    "• Targets: 50-60 applications, 10+ tailored, 10-15 referral requests a week.\n\n"
    "<b>🎯 Got an interview?</b> Tap/type <code>interview 105</code>, then ask the cloud chat "
    "(claude.ai/code, private repo) to prepare you."
)

EXTRAS = (
    "<b>📌 Saved for later - job-hunt extras</b>\n"
    "Ask Claude (laptop chat or cloud chat) 'do the extras' or name one. Suggested start: 1, 2, 4, 5.\n\n"
    "1. 🤝 Referral button under each job (people to ask + ready message)\n"
    "2. ✉️ Recruiter / HR message for each job you apply to\n"
    "3. 📧 Cold email drafts for startups\n"
    "4. ⏰ Follow-up reminders 5-7 days after applying\n"
    "5. ✅ Morning checklist + weekly progress report\n"
    "6. 🧾 Naukri and LinkedIn profile text (headline, summary, 50 key skills)\n"
    "7. 📝 Weekly LinkedIn post drafts about your projects\n"
    "8. 🧩 Daily DSA problem with hints\n"
    "9. 🎯 Interview prep and mock interviews per company\n"
    "10. 🎓 Study plans: HackerRank certificates, AWS Cloud Practitioner\n"
    "11. 🏗 Build the Transaction Ledger project together\n"
    "12. 📊 Results analysis after 20-30 applications"
)

COMMANDS = [
    {"command": "top", "description": "Best open jobs you haven't applied to"},
    {"command": "resume", "description": "Get your MAIN resume PDF"},
    {"command": "todo", "description": "Jobs sent but not marked yet"},
    {"command": "applied", "description": "Jobs you've applied to"},
    {"command": "stats", "description": "Applied / interviews / offers"},
    {"command": "guide", "description": "Daily routine"},
    {"command": "extras", "description": "Ideas saved for later (referrals, follow-ups...)"},
    {"command": "help", "description": "Everything the bot can do"},
]
HELP_VERSION = 5

STATUS_WORDS = {"applied": "✅ Applied", "skipped": "⏭ Not interested", "interview": "🎯 Interview",
                "rejected": "❌ Rejected", "offer": "🎉 Offer"}


def bot_from_env():
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    return Bot(token, chat) if token and chat else None


def _state(root):
    p = root / "data" / "bot_state.json"
    return p, (json.loads(p.read_text()) if p.exists() else {"offset": 0})


def relay_health(log, max_wait_min=30):
    """If a message has waited more than 30 min, the Cloudflare relay isn't waking the bot: warn on Telegram."""
    import time
    bot = bot_from_env()
    if not bot:
        return
    try:
        pending = bot._call("getUpdates", offset=0, timeout=0, limit=1)  # peek, doesn't mark as read
    except Exception:
        return
    if pending:
        msg = pending[0].get("message") or (pending[0].get("callback_query") or {}).get("message") or {}
        age = (time.time() - msg.get("date", time.time())) / 60
        if pending[0].get("message") and age > max_wait_min:
            bot.send("⚠️ <b>Heads-up:</b> a message of yours has waited "
                     f"{int(age)} min, so the instant relay may be broken. Replies will come with the next bot run. "
                     "On the laptop run <code>python run.py relay-setup</code> to fix it (or check that the GitHub "
                     "token hasn't expired).")
            log(f"  relay looks broken: oldest message waited {int(age)} min")


def compute_ats(db, profile, log):
    rtext = match.resume_text(profile["resume_pdf"])
    rows = db.where("score IS NOT NULL AND ats IS NULL")
    for j in rows:
        pct, _, _ = ats.ats_match(rtext, f"{j['title']} {j['description'] or ''}")
        db.con.execute("UPDATE jobs SET ats=? WHERE id=?", (pct, j["id"]))
    db.commit()
    log(f"  ATS keyword match computed for {len(rows)} jobs")


def assign_numbers(db, rows):
    """Give each job a permanent number the first time it's sent (never reused, never reset)."""
    nxt = max(FIRST_NUMBER - 1, db.con.execute("SELECT coalesce(max(num), 0) FROM jobs").fetchone()[0]) + 1
    out = []
    for j in rows:
        if not j.get("num"):
            db.con.execute("UPDATE jobs SET num=? WHERE id=?", (nxt, j["id"]))
            j = dict(j, num=nxt)
            nxt += 1
        out.append(j)
    db.commit()
    return out


def posted_text(posted):
    """'2026-11-06' -> '06/11/2026 (3 days ago)'; sites that don't publish a date -> 'date not shown'."""
    try:
        d = date.fromisoformat((posted or "")[:10])
    except ValueError:
        return "date not shown by this site"
    age = (date.today() - d).days
    ago = "today" if age <= 0 else "yesterday" if age == 1 else f"{age} days ago"
    return f"{d:%d/%m/%Y} ({ago})"


def _job_text(j, prefix):
    sal = f" · {esc(j['salary'])}" if j.get("salary") else ""
    ats_txt = f"ATS {j['ats']}%" if j.get("ats") is not None else "ATS n/a"
    return (f"<b>{prefix}{j['num']} · {esc(j['title'])}</b>\n{esc(j['company'])} · {esc((j['location'] or '')[:45])}\n"
            f"Fit {j['score']} · {ats_txt}{sal} · {esc(j['site'])}\n"
            f"📅 Posted {posted_text(j.get('posted'))}\n"
            + ("🌎 Needs work authorization there - apply only if they hire from India (contract / sponsor)\n"
               if match.is_stretch(j) else "")
            + f"{j['apply_url'] or j['url']}")


def _job_buttons(prefix, num):
    tag = f"{prefix}{num}"
    return buttons([[("✅ Applied", f"applied|{tag}"), ("⏭ Not interested", f"skipped|{tag}")]])


def base_letter(root, rows=None):
    """ONE strong general cover letter for the day (no AI, no tokens): the combined Java + Python letter from the
    private config/base_letters.md, plus the HR message. Ismail edits the [brackets] per job."""
    p = Path(root) / "config" / "base_letters.md"
    if not p.exists():
        return None
    parts = {m.group(1).lower(): m.group(2).strip().strip("-").strip()
             for m in re.finditer(r"^## \d+\. (\w+)[^\n]*\n(.*?)(?=^## |\Z)", p.read_text(encoding="utf-8"), re.M | re.S)}
    if not parts.get("general"):
        return None
    text = ("<b>✉️ Today's cover letter (one for all jobs)</b>\nFill the [brackets] for the job, then paste.\n\n"
            + esc(parts["general"]))
    if parts.get("hr"):
        text += f"\n\n<b>HR / recruiter message</b>\n{esc(parts['hr'])}"
    return text[:4000]


def send_list(db, root, bot, rows, title, prefix="#", letter=False):
    """Header, then ONE message per job (permanent number + buttons), then (daily lists) one general letter."""
    if not rows:
        bot.send(f"<b>{title}</b>\nNo new jobs above your thresholds right now.")
        return
    rows = assign_numbers(db, rows)
    first, last = rows[0]["num"], rows[-1]["num"]
    bot.send(f"<b>{title}</b>\nJobs <b>{prefix}{first} – {prefix}{last}</b> below. Tap ✅ Applied under each one "
             "after you apply. Paste any JD here for a tailored resume.")
    for j in rows:
        bot.send(_job_text(j, prefix), markup=_job_buttons(prefix, j["num"]))
    if letter and (text := base_letter(root, rows)):
        bot.send(text)


def pick_digest(db, cfg):
    """Best new jobs passing both thresholds, with at most `max_per_site` from any one site so the list is
    varied. Jobs whose ATS % can't be computed (e.g. LinkedIn without a description) are allowed on fit alone."""
    c = cfg.get("cloud", {})
    rows = db.where("status IN ('ready','matched') AND notified IS NULL AND score>=? AND (ats IS NULL OR ats>=?) "
                    "ORDER BY priority DESC", (c.get("fit_min", 65), c.get("ats_min", 60)))
    per_site, out = {}, []
    for j in rows:
        if per_site.get(j["site"], 0) >= c.get("max_per_site", 4):
            continue
        if match.is_stretch(j) and ((j["score"] or 0) < c.get("stretch_fit_min", 80)
                                    or not match.can_hire_from_india(j)):
            continue  # US / remote-elsewhere: only strong matches whose JD shows Indians can be hired
        per_site[j["site"]] = per_site.get(j["site"], 0) + 1
        out.append(j)
        if len(out) >= c.get("top_n", 12):
            break
    return out


def digest(db, cfg, root, log, rows=None, laptop=False):
    bot = bot_from_env()
    if not bot:
        log("  Telegram not configured - skipping digest")
        return
    if rows is None:
        rows = pick_digest(db, cfg)
    rows = [db.where("id=?", (j["id"],))[0] for j in rows]  # refresh (letters may have just been written)
    mix = {}
    for j in rows:
        mix[j["site"]] = mix.get(j["site"], 0) + 1
    log("  digest mix: " + (", ".join(f"{k} {v}" for k, v in mix.items()) or "none"))
    if laptop:
        send_list(db, root, bot, rows, f"💻 Laptop search - {len(rows)} jobs - {date.today():%d %b}", prefix="L", letter=True)
    else:
        send_list(db, root, bot, rows, f"☁️ {len(rows)} new jobs - {date.today():%d %b}", prefix="#", letter=True)
    for j in rows:
        db.con.execute("UPDATE jobs SET notified=? WHERE id=?", (str(date.today()), j["id"]))
    db.commit()
    log(f"  sent {len(rows)} jobs to Telegram")


def _ensure_browser():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception:
        subprocess.run([sys.executable, "-m", "playwright", "install", "--with-deps", "chromium"], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def tailor_and_send(jd_text, cfg, profile, root, bot, log):
    facts_p = root / "config" / "career_facts.md"
    facts = facts_p.read_text(encoding="utf-8") if facts_p.exists() else ""
    main_html = (root / "resume" / "resume_MAIN.html").read_text(encoding="utf-8")
    meta = tailor.tailor(LLM(cfg["llm"], root / "data"), main_html, facts, jd_text, profile, log)
    name = f"{profile['first_name']}_{profile['last_name']}_Resume_{tailor.safe_name(meta.get('company'))}"
    out = root / "output" / "tailored"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.html").write_text(meta["html"], encoding="utf-8")
    pdf, docx = out / f"{name}.pdf", out / f"{name}.docx"
    pages = 0
    try:
        _ensure_browser()
        pages = tailor.render_pdf(meta["html"], pdf)
    except Exception as e:
        log(f"  PDF failed: {str(e)[:80]}")
    tailor.to_docx(meta["html"], docx)
    summary = (f"<b>Tailored for {esc(meta.get('role'))} @ {esc(meta.get('company'))}</b>\n"
               f"ATS keyword match: <b>{meta.get('ats_before')}% → {meta.get('ats_after')}%</b>"
               + (f"  ⚠️ PDF is {pages} pages - trim in the Word file" if pages > 1 else "") + "\n\n"
               "<b>What changed</b>\n" + "\n".join(f"• {esc(c)}" for c in meta.get("changes", [])[:10]) + "\n\n"
               "<b>Gaps (not added - be ready if asked)</b>\n"
               + ("\n".join(f"• {esc(g)}" for g in meta.get("gaps", [])[:8]) or "• none") + "\n")
    if meta.get("missing_keywords"):
        summary += "\nJD keywords still missing: " + esc(", ".join(meta["missing_keywords"][:12]))
    bot.send(summary)
    if pdf.exists() and pages:
        bot.send_file(pdf, "Resume (PDF) - upload this")
    bot.send_file(docx, "Editable copy (Word) - change anything you like")
    bot.send(f"<b>Cover letter</b>\n{esc(meta.get('cover_letter'))}\n\n<b>Recruiter message</b>\n"
             f"{esc(meta.get('recruiter_message'))}")


STATUS_ALIASES = {"applied": "applied", "apply": "applied", "interview": "interview", "rejected": "rejected",
                  "reject": "rejected", "offer": "offer", "skip": "skipped", "skipped": "skipped",
                  "not interested": "skipped", "notinterested": "skipped", "ni": "skipped", "undo": "ready"}
BULK = re.compile(r"^(applied|apply|interview|rejected|reject|offer|skipped|skip|not interested|notinterested|ni|undo)"
                  r"\s*[:\-]?\s*(.+)$", re.I)


def parse_targets(text, limit=300):
    """Split '101, L105, [L101-L103], 110 to 112' into (cloud numbers, laptop numbers). None if not a number list."""
    t = text.lower()
    for ch in "#[]()":
        t = t.replace(ch, " ")
    t = re.sub(r"\s*(?:-|–|\bto\b)\s*", "-", t)
    cloud, lap = set(), set()
    for part in re.split(r"[,\s;]+", t):
        if not part:
            continue
        m = re.fullmatch(r"(l?)(\d+)-(l?)(\d+)", part)
        if m:
            a, b = sorted((int(m.group(2)), int(m.group(4))))
            (lap if (m.group(1) or m.group(3)) else cloud).update(range(a, min(b, a + limit) + 1))
            continue
        m = re.fullmatch(r"(l?)(\d+)", part)
        if not m:
            return None
        (lap if m.group(1) else cloud).add(int(m.group(2)))
    return (sorted(cloud), sorted(lap)) if (cloud or lap) else None


def _laptop_jobs():
    """L-number -> {u: link, t: title, c: company}, synced from the laptop after each laptop run."""
    try:
        return json.loads(os.getenv("LAPTOP_JOBS") or "{}")
    except ValueError:
        return {}


def parse_numbers(text, limit=300):
    """'101', '101,102 104', '[101,102,104]', '101-110', '#101 - #110', '101 to 110' -> sorted numbers."""
    t = text.lower().replace("#", " ").replace("[", " ").replace("]", " ").replace("(", " ").replace(")", " ")
    t = re.sub(r"\s*(?:-|–|to)\s*", "-", t)
    nums = set()
    for part in re.split(r"[,\s;]+", t):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)-(\d+)", part)
        if m:
            a, b = sorted((int(m.group(1)), int(m.group(2))))
            nums.update(range(a, min(b, a + limit) + 1))
        elif part.isdigit():
            nums.add(int(part))
        else:
            return None  # not a number list (e.g. a link) - let other handlers try
    return sorted(nums)


def _set_status(db, job_id, status):
    fields = {"status": status}
    if status == "applied":
        fields["applied_at"] = str(date.today())
    db.update(job_id, **fields)


def _ranges(nums, p="#"):
    """[101,102,103,105] -> '#101-#103, #105'"""
    out, nums = [], sorted(nums)
    i = 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(f"{p}{nums[i]}" if i == j else f"{p}{nums[i]}-{p}{nums[j]}")
        i = j + 1
    return ", ".join(out)


def mark_by_link(db, url, status, title="", company=""):
    """Track a job by its link - works even if it came from a laptop list the cloud never saw."""
    from .sources import make_id
    m = re.search(r"(\d{6,})", url)
    keys = [url.split("?")[0]] + ([m.group(1)] if m else [])
    for k in keys:
        rows = db.where("url LIKE ? OR apply_url LIKE ?", (f"%{k}%", f"%{k}%"))
        if rows:
            j = rows[0]
            _set_status(db, j["id"], status)
            return f"Marked <b>{esc(j['title'])}</b> @ {esc(j['company'])} as {status}."
    host = re.sub(r"^https?://(www\.)?", "", url).split("/")[0]
    jid = make_id(url, "", "")
    db.insert({"id": jid, "site": "manual", "title": title or f"Job from {host}", "company": company or host,
               "location": "", "url": url, "apply_url": url, "description": "", "status": status})
    db.commit()
    if status == "applied":
        db.update(jid, applied_at=str(date.today()))
    return f"Saved <b>{esc(title or host)}</b> as {status}."


def handle_button(db, bot, cq, log):
    """A tap on ✅ Applied / ⏭ Not interested / ↩ Undo under a job message."""
    data = cq.get("data") or ""
    msg = cq.get("message") or {}
    if str((msg.get("chat") or {}).get("id")) != bot.chat_id:
        return
    status, _, tag = data.partition("|")
    text = msg.get("text") or ""
    lines = text.split("\n")
    base = "\n".join(l for l in lines if not l.startswith(tuple(w.split(" ")[0] for w in STATUS_WORDS.values())))
    url = next((w for w in re.findall(r"https?://\S+", text)), "")
    head = lines[0] if lines else ""
    title = head.split(" · ", 1)[1] if " · " in head else head
    company = lines[1].split(" · ")[0] if len(lines) > 1 else ""
    if not url:
        bot.answer(cq.get("id"), "Couldn't read this job's link")
        return
    if status == "undo":
        mark_by_link(db, url, "ready", title, company)
        bot.edit(msg["message_id"], base.strip(), _job_buttons(*re.match(r"^(L|#)?(\d+)$", tag).groups())
                 if re.match(r"^(L|#)?\d+$", tag) else None)
        bot.answer(cq.get("id"), "Undone")
        return
    mark_by_link(db, url, status, title, company)
    label = STATUS_WORDS.get(status, status)
    bot.edit(msg["message_id"], f"{base.strip()}\n\n{label} · {date.today():%d %b}",
             buttons([[("↩ Undo", f"undo|{tag}")]]))
    bot.answer(cq.get("id"), f"{label}")
    log(f"  button: {status}")


def poll(db, cfg, profile, root, log):
    bot = bot_from_env()
    if not bot:
        log("Telegram not configured")
        return
    path, st = _state(root)
    if st.get("help_version") != HELP_VERSION:  # new features: refresh the / menu and tell you once
        try:
            bot._call("setMyCommands", commands=json.dumps(COMMANDS))
            bot.send(HELP)
            st["help_sent_this_run"] = True
        except Exception:
            pass
        st["help_version"] = HELP_VERSION
        path.write_text(json.dumps(st))
    updates = bot.updates(st.get("offset", 0))
    for u in updates:
        st["offset"] = u["update_id"] + 1
        path.write_text(json.dumps(st))
        if u.get("callback_query"):
            try:
                handle_button(db, bot, u["callback_query"], log)
            except Exception as e:
                log(f"  button error: {type(e).__name__}")
            continue
        msg = u.get("message") or {}
        if str(msg.get("chat", {}).get("id")) != bot.chat_id:
            continue  # only ever talk to you
        text = (msg.get("text") or "").strip()
        if not text:
            continue  # pins, stickers, photos and other service notices: stay quiet
        low = text.lower()
        log("  handling a message")  # never log the content
        try:
            mb = BULK.match(text)
            targets = parse_targets(mb.group(2)) if mb else None
            mu = re.match(r"^(applied|interview|rejected|offer|skip|skipped)\s+(https?://\S+)", text, re.I)
            if low in ("/start", "/help", "help", "hi", "hello"):
                if not st.get("help_sent_this_run"):
                    bot.send(HELP)
                    st["help_sent_this_run"] = True
            elif low in ("/guide", "guide"):
                bot.send(GUIDE)
            elif low in ("/extras", "extras"):
                bot.send(EXTRAS)
            elif low in ("/resume", "resume"):
                bot.send("Making your MAIN resume PDF... (about a minute)")
                html = (root / "resume" / "resume_MAIN.html").read_text(encoding="utf-8")
                out = root / "output" / f"{profile['first_name']}_{profile['last_name']}_Resume.pdf"
                out.parent.mkdir(parents=True, exist_ok=True)
                _ensure_browser()
                tailor.render_pdf(html, out)
                bot.send_file(out, "Your MAIN resume. Save it to Files to upload from job apps.")
            elif low in ("/applied", "applied"):
                rows = db.where("status IN ('applied','interview','offer') ORDER BY applied_at DESC LIMIT 40")
                bot.send("<b>Your applications</b>\n" + ("\n".join(
                    f"• {('#' + str(j['num']) + ' ') if j.get('num') else ''}{esc(j['title'])} @ {esc(j['company'])}"
                    f" - {j['status']} ({(j['applied_at'] or '')[:10]})"
                    for j in rows) or "None marked yet. Tap ✅ Applied under a job after applying."))
            elif mu:
                status = {"skip": "skipped"}.get(mu.group(1).lower(), mu.group(1).lower())
                bot.send(mark_by_link(db, mu.group(2), status))
            elif targets:
                status = STATUS_ALIASES[mb.group(1).lower()]
                word = "back to open" if status == "ready" else status
                cloud_nums, lap_nums = targets
                done, missing, ldone, lmissing = [], [], [], []
                for n in cloud_nums:
                    rows = db.where("num=?", (n,))
                    if rows:
                        _set_status(db, rows[0]["id"], status)
                        done.append(n)
                    else:
                        missing.append(n)
                laptop = _laptop_jobs()
                for n in lap_nums:
                    e = laptop.get(str(n))
                    if e:
                        mark_by_link(db, e["u"], status, e.get("t", ""), e.get("c", ""))
                        ldone.append(n)
                    else:
                        lmissing.append(n)
                parts = []
                if done or ldone:
                    marked = ", ".join(x for x in (_ranges(done), _ranges(ldone, "L")) if x)
                    parts.append(f"Marked {len(done) + len(ldone)} job(s) as {word}: {marked}.")
                if missing:
                    parts.append(f"Not found: {_ranges(missing)}.")
                if lmissing:
                    parts.append(f"Not found: {_ranges(lmissing, 'L')}"
                                 + (" (the laptop list syncs after each laptop run)." if not laptop else "."))
                bot.send(" ".join(parts) or "Nothing to mark.")
            elif low == "/top":
                rows = db.where("status IN ('ready','matched') AND score>=? ORDER BY priority DESC LIMIT 10",
                                (cfg.get("cloud", {}).get("fit_min", 65),))
                send_list(db, root, bot, rows, "Your best open jobs right now", prefix="#")
            elif low in ("/todo", "todo", "/pending", "pending"):
                rows = db.where("status IN ('ready','matched') AND num IS NOT NULL ORDER BY num LIMIT 60")
                bot.send("<b>Sent to you but not marked yet</b>\n" + ("\n".join(
                    f"#{j['num']} · {esc(j['title'][:50])} @ {esc(j['company'][:30])}" for j in rows)
                    or "Nothing pending - every job I sent is marked. 👍"))
            elif low == "/stats":
                q = lambda s: db.con.execute("SELECT count(*) FROM jobs WHERE status=?", (s,)).fetchone()[0]
                bot.send(f"Applied {q('applied')} · Interviews {q('interview')} · Offers {q('offer')} · "
                         f"Not interested {q('skipped')} · Still open {q('ready') + q('matched')}")
            elif len(text) > 150 or re.match(r"https?://", text):
                bot.send("Got it - tailoring your resume to this job. About 2-4 minutes...")
                jd = tailor.fetch_jd(text, db)
                if not jd:
                    bot.send("I couldn't read that link (some sites block it). Please paste the job description text.")
                else:
                    tailor_and_send(jd, cfg, profile, root, bot, log)
            else:  # not a command, link or job description: a short hint, not the whole help
                bot.send("I didn't catch that. Paste a job description or a job link for a tailored resume, "
                         "use the buttons under a job, or send /help to see everything I can do.")
        except Exception as e:
            log(f"  error: {type(e).__name__}")
            bot.send(f"Sorry, something went wrong ({esc(type(e).__name__)}). Try again in a few minutes.")
    st.pop("help_sent_this_run", None)
    path.write_text(json.dumps(st))
    if updates:
        bot.updates(st["offset"])  # confirm them with Telegram so they aren't seen again
    log(f"  processed {len(updates)} Telegram updates")
