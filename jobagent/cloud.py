"""Cloud mode (GitHub Actions): daily digest to Telegram, and a Telegram bot that tailors your resume
to any job you send it. Personal data comes from GitHub secrets; nothing personal is printed to logs."""
import json
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

from . import ats, match, tailor
from .llm import LLM
from .telegram import Bot, esc

HELP = (
    "<b>🤖 Job agent - everything I can do</b>\n\n"
    "<b>📩 Every morning 7:00</b>\n"
    "I send the best NEW jobs (Fit = recruiter-style AI score, ATS = keyword match with your resume) + a file "
    "with a cover letter for each. Tap a link to apply in the Naukri / LinkedIn / Instahyre app.\n\n"
    "<b>📄 Tailored resume</b>\n"
    "Paste a job description (or a job link) here. In ~10-15 min you get: tailored resume PDF + editable Word, "
    "ATS before→after, what changed, gaps (with how to answer), cover letter, recruiter message.\n\n"
    "<b>✅ Track (numbers = from the last list I sent)</b>\n"
    "<code>applied 3</code> · <code>applied 1,4,5</code> · <code>interview 3</code> · <code>rejected 3</code> · "
    "<code>skip 3</code>\n"
    "From a laptop list (L-numbers) or any other job: <code>applied</code> + the job link\n\n"
    "<b>⚡ Commands</b> (also in the / menu)\n"
    "/top - best open jobs right now\n"
    "/resume - your MAIN resume PDF (to upload from your phone)\n"
    "/applied - jobs you've applied to\n"
    "/stats - applied · interviews · offers\n"
    "/guide - the daily routine\n"
    "/help - this message\n\n"
    "ℹ️ I check messages about every 10 minutes, so replies aren't instant."
)

GUIDE = (
    "<b>🗓 Daily routine (about 1 hour)</b>\n"
    "1. 7:00 - open my job list. Refresh your Naukri profile (re-save the headline).\n"
    "2. Apply to 8-12 jobs, top first: MAIN resume (/resume) + the letter from the file.\n"
    "3. For your top 2-3 jobs: paste the JD here → upload the tailored resume instead.\n"
    "4. After each: <code>applied N</code>.\n"
    "5. Send 2-3 referral requests on LinkedIn + message 1-2 recruiters.\n\n"
    "<b>📅 Weekly</b>\n"
    "• Sunday: deep search (GitHub → Actions → Daily job search → Run workflow → tick Deep).\n"
    "• 3 evenings: build skills (Docker, microservices, AWS, Redis, CI/CD). 30 min of DSA daily.\n"
    "• Targets: 50-60 applications, 10+ tailored, 10-15 referral requests a week.\n\n"
    "<b>🎯 Got an interview?</b> Send <code>interview N</code>, then ask the cloud chat "
    "(claude.ai/code, private repo) to prepare you."
)

COMMANDS = [
    {"command": "top", "description": "Best open jobs right now"},
    {"command": "resume", "description": "Get your MAIN resume PDF"},
    {"command": "applied", "description": "Jobs you've applied to"},
    {"command": "stats", "description": "Applied / interviews / offers"},
    {"command": "guide", "description": "Daily routine"},
    {"command": "help", "description": "Everything the bot can do"},
]
HELP_VERSION = 2


def bot_from_env():
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    return Bot(token, chat) if token and chat else None


def _state(root):
    p = root / "data" / "bot_state.json"
    return p, (json.loads(p.read_text()) if p.exists() else {"offset": 0, "last_list": []})


def compute_ats(db, profile, log):
    rtext = match.resume_text(profile["resume_pdf"])
    rows = db.where("score IS NOT NULL AND ats IS NULL")
    for j in rows:
        pct, _, _ = ats.ats_match(rtext, f"{j['title']} {j['description'] or ''}")
        db.con.execute("UPDATE jobs SET ats=? WHERE id=?", (pct, j["id"]))
    db.commit()
    log(f"  ATS keyword match computed for {len(rows)} jobs")


def _job_lines(i, j, prefix=""):
    sal = f" · {esc(j['salary'])}" if j.get("salary") else ""
    ats_txt = f"ATS {j['ats']}%" if j.get("ats") is not None else "ATS n/a"
    return (f"<b>{prefix}{i}. {esc(j['title'])}</b>\n{esc(j['company'])} · {esc((j['location'] or '')[:40])}\n"
            f"Fit {j['score']} · {ats_txt}{sal} · {esc(j['site'])}\n{j['apply_url'] or j['url']}\n")


def send_list(db, root, bot, rows, title, st=None, prefix="", footer=None):
    """Send a numbered job list; remembers it so 'applied 3' refers to this list.
    Pass the bot's in-memory state (st) when called from poll(), so it isn't overwritten afterwards."""
    path, saved = _state(root)
    st = st if st is not None else saved
    st["last_list"] = [j["id"] for j in rows]
    path.write_text(json.dumps(st))
    if not rows:
        bot.send(f"<b>{title}</b>\nNo new jobs above your thresholds today.")
        return
    bot.send(f"<b>{title}</b>\n\n" + "\n".join(_job_lines(i, j, prefix) for i, j in enumerate(rows, 1))
             + "\n" + (footer or "Reply <code>applied 2</code> after applying. Send me any JD for a tailored resume."))
    letters = [j for j in rows if j.get("cover_letter")]
    if letters:
        out = root / "output" / f"cover_letters_{date.today()}.txt"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n\n".join(
            f"{prefix}{i}. {j['title']} @ {j['company']}\n{j['apply_url'] or j['url']}\n\n{j['cover_letter']}\n\n"
            f"Short pitch: {j.get('pitch') or ''}\n" + "-" * 50
            for i, j in enumerate(rows, 1) if j.get("cover_letter")), encoding="utf-8")
        bot.send_file(out, "Cover letters for these jobs (same numbers)")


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
    if laptop:  # laptop list: numbered L1, L2... and tracked by link (the cloud bot can't see the laptop's list)
        send_list(db, root, bot, rows, f"💻 Laptop search - {len(rows)} jobs - {date.today():%d %b}", prefix="L",
                  footer="To track these, reply <code>applied</code> + the job link "
                         "(e.g. <code>applied https://...</code>). Send me any JD for a tailored resume.")
    else:
        send_list(db, root, bot, rows, f"{len(rows)} new jobs for you - {date.today():%d %b}")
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


def mark_by_link(db, url, status):
    """Track a job by its link - works even if it came from a laptop list the cloud never saw."""
    from .sources import make_id
    m = re.search(r"(\d{6,})", url)
    keys = [url.split("?")[0]] + ([m.group(1)] if m else [])
    for k in keys:
        rows = db.where("url LIKE ? OR apply_url LIKE ?", (f"%{k}%", f"%{k}%"))
        if rows:
            j = rows[0]
            fields = {"status": status}
            if status == "applied":
                fields["applied_at"] = str(date.today())
            db.update(j["id"], **fields)
            return f"Marked <b>{esc(j['title'])}</b> @ {esc(j['company'])} as {status}."
    host = re.sub(r"^https?://(www\.)?", "", url).split("/")[0]
    jid = make_id(url, "", "")
    db.insert({"id": jid, "site": "manual", "title": f"Job from {host}", "company": host, "location": "",
               "url": url, "apply_url": url, "description": "", "status": status})
    db.commit()
    if status == "applied":
        db.update(jid, applied_at=str(date.today()))
    return f"Saved that job link as {status} (it wasn't in my list, so I recorded it by link)."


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
        msg = u.get("message") or {}
        if str(msg.get("chat", {}).get("id")) != bot.chat_id:
            continue  # only ever talk to you
        text = (msg.get("text") or "").strip()
        low = text.lower()
        log("  handling a message")  # never log the content
        try:
            m = re.match(r"^(applied|interview|rejected|skip|skipped)\s+([\d,\s]+)$", low)
            mu = re.match(r"^(applied|interview|rejected|skip|skipped)\s+(https?://\S+)", text, re.I)
            ml = re.match(r"^(applied|interview|rejected|skip|skipped)\s+l\d", low)
            if low in ("/start", "/help", "help", "hi", "hello"):
                if not (st.get("help_sent_this_run")):
                    bot.send(HELP)
                    st["help_sent_this_run"] = True
            elif low in ("/guide", "guide"):
                bot.send(GUIDE)
            elif low in ("/resume", "resume"):
                bot.send("Making your MAIN resume PDF... (about a minute)")
                html = (root / "resume" / "resume_MAIN.html").read_text(encoding="utf-8")
                out = root / "output" / f"{profile['first_name']}_{profile['last_name']}_Resume.pdf"
                out.parent.mkdir(parents=True, exist_ok=True)
                _ensure_browser()
                tailor.render_pdf(html, out)
                bot.send_file(out, "Your MAIN resume. Save it to Files to upload from job apps.")
            elif low in ("/applied", "applied"):
                rows = db.where("status IN ('applied','interview','offer') ORDER BY applied_at DESC LIMIT 30")
                bot.send("<b>Your applications</b>\n" + ("\n".join(
                    f"• {esc(j['title'])} @ {esc(j['company'])} - {j['status']} ({(j['applied_at'] or '')[:10]})"
                    for j in rows) or "None marked yet. Reply <code>applied N</code> after applying."))
            elif mu:
                status = {"skip": "skipped"}.get(mu.group(1).lower(), mu.group(1).lower())
                bot.send(mark_by_link(db, mu.group(2), status))
            elif ml:
                bot.send("L-numbers are from a laptop list. Reply with the job link instead, e.g. "
                         "<code>applied https://...</code>, and I'll track it.")
            elif m:
                status = {"skip": "skipped"}.get(m.group(1), m.group(1))
                nums = [int(n) for n in re.findall(r"\d+", m.group(2))]
                ids = st.get("last_list", [])
                done = []
                for n in nums:
                    if 1 <= n <= len(ids):
                        fields = {"status": status}
                        if status == "applied":
                            fields["applied_at"] = str(date.today())
                        db.update(ids[n - 1], **fields)
                        done.append(str(n))
                bot.send(f"Marked {', '.join(done) or 'nothing'} as {status}." if done else
                         "Those numbers aren't in the last list. Send /top to see it again.")
            elif low == "/top":
                rows = db.where("status IN ('ready','matched') AND score>=? ORDER BY priority DESC LIMIT 10",
                                (cfg.get("cloud", {}).get("fit_min", 65),))
                send_list(db, root, bot, rows, "Your best open jobs right now", st)
            elif low == "/stats":
                q = lambda s: db.con.execute("SELECT count(*) FROM jobs WHERE status=?", (s,)).fetchone()[0]
                bot.send(f"Applied {q('applied')} · Interviews {q('interview')} · Offers {q('offer')} · "
                         f"Ready {q('ready') + q('matched')}")
            elif len(text) > 150 or re.match(r"https?://", text):
                bot.send("Got it - tailoring your resume to this job. About 2-4 minutes...")
                jd = tailor.fetch_jd(text, db)
                if not jd:
                    bot.send("I couldn't read that link (some sites block it). Please paste the job description text.")
                else:
                    tailor_and_send(jd, cfg, profile, root, bot, log)
            else:
                bot.send(HELP)
        except Exception as e:
            log(f"  error: {type(e).__name__}")
            bot.send(f"Sorry, something went wrong ({esc(type(e).__name__)}). Try again in a few minutes.")
    st.pop("help_sent_this_run", None)
    path.write_text(json.dumps(st))
    if updates:
        bot.updates(st["offset"])  # confirm them with Telegram so they aren't seen again
    log(f"  processed {len(updates)} Telegram updates")
