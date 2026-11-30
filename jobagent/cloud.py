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
    "<b>Job agent bot</b>\n"
    "• Every morning you get the best new jobs (Fit = recruiter-style AI score, ATS = keyword match).\n"
    "• <b>Send a job description</b> (paste the text, or a LinkedIn/company job link) and I'll reply with a "
    "tailored resume (PDF + editable Word), the changes, gaps, a cover letter and a recruiter message.\n"
    "• <code>applied 3</code> / <code>applied 1,4</code> - mark jobs from the last list\n"
    "• <code>interview 3</code>, <code>rejected 3</code>, <code>skip 3</code>\n"
    "• /top - today's best jobs again   • /stats - your numbers"
)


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


def _job_lines(i, j):
    sal = f" · {esc(j['salary'])}" if j.get("salary") else ""
    ats_txt = f"ATS {j['ats']}%" if j.get("ats") is not None else "ATS n/a"
    return (f"<b>{i}. {esc(j['title'])}</b>\n{esc(j['company'])} · {esc((j['location'] or '')[:40])}\n"
            f"Fit {j['score']} · {ats_txt}{sal} · {esc(j['site'])}\n{j['apply_url'] or j['url']}\n")


def send_list(db, root, bot, rows, title):
    path, st = _state(root)
    st["last_list"] = [j["id"] for j in rows]
    path.write_text(json.dumps(st))
    if not rows:
        bot.send(f"<b>{title}</b>\nNo new jobs above your thresholds today.")
        return
    bot.send(f"<b>{title}</b>\n\n" + "\n".join(_job_lines(i, j) for i, j in enumerate(rows, 1))
             + "\nReply <code>applied 2</code> after applying. Send me any JD for a tailored resume.")
    letters = [j for j in rows if j.get("cover_letter")]
    if letters:
        out = root / "output" / f"cover_letters_{date.today()}.txt"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n\n".join(
            f"{i}. {j['title']} @ {j['company']}\n{j['apply_url'] or j['url']}\n\n{j['cover_letter']}\n\n"
            f"Short pitch: {j.get('pitch') or ''}\n" + "-" * 50
            for i, j in enumerate(rows, 1) if j.get("cover_letter")), encoding="utf-8")
        bot.send_file(out, "Cover letters for these jobs (same numbers)")


def digest(db, cfg, root, log):
    bot = bot_from_env()
    if not bot:
        log("  Telegram not configured - skipping digest")
        return
    c = cfg.get("cloud", {})
    rows = db.where("status IN ('ready','matched') AND notified IS NULL AND score>=? AND coalesce(ats,0)>=? "
                    "ORDER BY priority DESC LIMIT ?", (c.get("fit_min", 65), c.get("ats_min", 60), c.get("top_n", 12)))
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


def poll(db, cfg, profile, root, log):
    bot = bot_from_env()
    if not bot:
        log("Telegram not configured")
        return
    path, st = _state(root)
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
            if low in ("/start", "/help", "help"):
                bot.send(HELP)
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
                send_list(db, root, bot, rows, "Your best open jobs right now")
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
    if updates:
        bot.updates(st["offset"])  # confirm them with Telegram so they aren't seen again
    log(f"  processed {len(updates)} Telegram updates")
