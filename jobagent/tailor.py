"""Tailor the MAIN resume to one job description - truthfully.

Input : MAIN resume HTML + career facts + JD text (or a job link)
Output: tailored HTML -> one-page PDF + editable DOCX, plus a change list, gaps, ATS before/after,
        cover letter and a short recruiter message.
Guard : any tech skill that is in neither the MAIN resume nor the career facts is rejected.
"""
import json
import re
from pathlib import Path

import requests

from . import ats
from .llm import extract_json
from .sources import UA, clean_html

SYSTEM = (
    "You are an expert technical resume writer for the Indian job market. You tailor a resume to one job "
    "description so it passes ATS keyword screens and reads well to a recruiter - WITHOUT ever adding skills, "
    "tools, employers, numbers or experience that are not in the resume or the career facts."
)

RULES = """Rules:
1. Keep the exact HTML structure, CSS and section order of the MAIN resume. Change only text inside it.
2. Headline: use the JD's job title wording only if it truthfully describes the candidate.
3. Summary: rewrite (3-4 lines) around what this JD values, using only true facts.
4. Skills: put the JD's matching skills first, using the JD's own spelling (e.g. "REST APIs" vs "RESTful
   services"). Keep the "Currently learning" line; skills there may NOT be moved into the main skill lines.
5. Bullets: re-word existing bullets with the JD's terminology and move the most relevant ones up.
   Never invent achievements, numbers, tools or responsibilities.
6. If the JD wants something the candidate does not have, do not add it - list it under gaps.
   Honesty by omission: never state weaknesses, limits or "only from projects / not professionally" in the
   resume or the cover letter. Present true strengths confidently; caveats belong ONLY in the gaps list.
7. It must still fit on ONE A4 page: do not make it longer than the MAIN resume.
8. Plain text only inside tags: no emoji, no special symbols."""


def jd_from_db(db, url):
    """If the agent already found this job, reuse the description it saved (no web request needed)."""
    m = re.search(r"(\d{6,})", url or "")
    keys = [url.split("?")[0]] + ([m.group(1)] if m else [])
    for k in keys:
        rows = db.where("(url LIKE ? OR apply_url LIKE ?) AND length(description) > 300", (f"%{k}%", f"%{k}%"))
        if rows:
            j = rows[0]
            return f"{j['title']} at {j['company']} ({j['location']})\n{j['description']}"
    return ""


def fetch_jd(text_or_url, db=None):
    """Return JD text. Links: saved description if known, else LinkedIn's public job endpoint or the page."""
    s = (text_or_url or "").strip()
    if not re.match(r"https?://", s) or len(s.split()) > 3:
        return s
    url = s.split()[0]
    if db is not None:
        known = jd_from_db(db, url)
        if known:
            return known
    m = re.search(r"linkedin\.com/jobs/view/(?:[^/?]*-)?(\d+)", url)
    try:
        if m:
            r = requests.get(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{m.group(1)}", headers=UA, timeout=30)
            mm = re.search(r'show-more-less-html__markup[^>]*>(.*?)</div>', r.text, re.S)
            title = re.search(r"<h2[^>]*top-card-layout__title[^>]*>(.*?)</h2>", r.text, re.S)
            text = (clean_html(title.group(1)) + "\n" if title else "") + (clean_html(mm.group(1)) if mm else "")
        else:
            r = requests.get(url, headers=UA, timeout=30)
            body = re.sub(r"(?is)<(script|style|nav|footer|header)[^>]*>.*?</\1>", " ", r.text)
            text = clean_html(body)
    except Exception:
        return ""
    return text if len(text) > 300 else ""


def _resume_text(html):
    return clean_html(re.sub(r"(?is)<(style|title)[^>]*>.*?</\1>", " ", html))


def _parse(reply):
    m = re.search(r"<<<HTML\s*(.*?)\s*HTML>>>", reply, re.S)
    j = re.search(r"<<<JSON\s*(.*?)\s*JSON>>>", reply, re.S)
    if not m or not j:
        raise ValueError("reply missing HTML/JSON blocks")
    return m.group(1).strip(), extract_json(j.group(1))


def tailor(llm, main_html, facts, jd_text, profile, log=print):
    main_text = _resume_text(main_html)
    before, _, _ = ats.ats_match(main_text, jd_text)
    prompt = (f"MAIN RESUME (HTML):\n{main_html}\n\nCAREER FACTS (true background, may be used):\n{facts}\n\n"
              f"JOB DESCRIPTION:\n{jd_text[:7000]}\n\n{RULES}\n\n"
              "Reply in exactly this format:\n<<<HTML\n<the full tailored resume HTML document>\nHTML>>>\n"
              "<<<JSON\n{\"company\": str, \"role\": str, \"changes\": [\"what you changed and why, short\"], "
              "\"gaps\": [\"JD requirement the candidate lacks + one honest line on how to answer if asked\"], "
              "\"cover_letter\": \"120-170 words, true facts only, strengths only (no gaps, no 'currently learning'), "
              "ends with Regards and the candidate name\", "
              "\"recruiter_message\": \"2-3 lines for LinkedIn/WhatsApp\"}\nJSON>>>")
    for attempt in range(2):
        reply = llm.ask(SYSTEM, prompt, kind="write")
        html, meta = _parse(reply)
        added = ats.added_skills(main_text, _resume_text(html), facts)
        if not added:
            break
        log(f"  truth guard: removing invented skills {added} and retrying")
        prompt += (f"\n\nYour previous version added skills the candidate does not have: {', '.join(added)}. "
                   "Remove them completely and reply again in the same format.")
    else:
        meta.setdefault("gaps", []).insert(0, f"CHECK: wording mentions {', '.join(added)} - remove if not true")
    after, matched, missing = ats.ats_match(_resume_text(html), jd_text)
    meta.update(ats_before=before, ats_after=after, missing_keywords=missing, html=html)
    return meta


def render_pdf(html, out_pdf):
    """HTML -> PDF; shrinks the font slightly if it spills onto a second page. Returns page count."""
    from playwright.sync_api import sync_playwright
    from pypdf import PdfReader

    pages = 0
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        for size in (None, "9.9pt", "9.6pt"):
            h = html if not size else html.replace("</style>", f"body{{font-size:{size} !important}}</style>", 1)
            pg.set_content(h)
            pg.wait_for_timeout(300)
            pg.pdf(path=str(out_pdf), format="A4", prefer_css_page_size=True)
            pages = len(PdfReader(str(out_pdf)).pages)
            if pages == 1:
                break
        b.close()
    return pages


def to_docx(html, out_docx):
    """Editable Word copy of the resume (opens in Word / Pages on a phone)."""
    from bs4 import BeautifulSoup
    from docx import Document
    from docx.shared import Pt

    soup = BeautifulSoup(html, "html.parser")
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(10.5)
    for el in soup.body.find_all(["h1", "h2", "p", "div", "li"], recursive=True):
        if el.name in ("div", "p") and el.find(["p", "div", "ul"]):
            continue  # container - its children are handled
        text = " ".join(el.get_text(" ").split())
        if not text:
            continue
        if el.name == "h1":
            doc.add_heading(text, level=0)
        elif el.name == "h2":
            doc.add_heading(text, level=1)
        elif el.name == "li":
            doc.add_paragraph(text, style="List Bullet")
        elif el.find_parent("li") is None:
            para = doc.add_paragraph()
            run = para.add_run(text)
            run.bold = "sub" in (el.get("class") or []) or "row" in (el.get("class") or [])
    doc.save(str(out_docx))


def safe_name(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", s or "Job").strip("_")[:40] or "Job"
