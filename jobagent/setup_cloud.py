"""One-time cloud setup, run on your laptop:  python run.py cloud-setup

Asks for your Telegram bot token and Gemini key (hidden as you type), finds your Telegram chat, and saves
everything as encrypted GitHub secrets. Nothing secret is printed or written to the repo."""
import getpass
import os
import secrets
import shutil
import subprocess
import time
from pathlib import Path

import requests
import yaml

from .telegram import Bot, find_chat_id

REPO = "Isham77/ai-job-agent"


def _gh():
    for p in (shutil.which("gh"), r"C:\Program Files\GitHub CLI\gh.exe"):
        if p and Path(p).exists():
            return p
    raise SystemExit("GitHub CLI not found. Install it and run: gh auth login")


def _set_secret(gh, name, value):
    r = subprocess.run([gh, "secret", "set", name, "--repo", REPO], input=value.encode("utf-8"),
                       capture_output=True)
    if r.returncode != 0:
        raise SystemExit(f"Could not save secret {name}: {r.stderr.decode()[:200]}")
    print(f"  saved secret {name}")


def run(root):
    gh = _gh()
    print("== Cloud setup for", REPO, "==\n")

    token = getpass.getpass("1) Paste your Telegram bot token from @BotFather (hidden): ").strip()
    me = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=30).json()
    if not me.get("ok"):
        raise SystemExit("That token didn't work. Copy it again from @BotFather.")
    print(f"   bot found: @{me['result']['username']}")
    print(f"2) Open Telegram, find @{me['result']['username']}, press START (or send 'hi'). Waiting...")
    chat_id = None
    for _ in range(60):
        chat_id, name = find_chat_id(token)
        if chat_id:
            print(f"   connected to your chat ({name})")
            break
        time.sleep(3)
    if not chat_id:
        raise SystemExit("Didn't see your message. Send 'hi' to the bot and run this again.")

    key = getpass.getpass("3) Paste your free Gemini API key from aistudio.google.com/apikey (hidden): ").strip()
    t = requests.get("https://generativelanguage.googleapis.com/v1beta/models", headers={"x-goog-api-key": key},
                     timeout=30)
    if t.status_code != 200:
        raise SystemExit("That Gemini key didn't work. Create a new one and try again.")
    print("   Gemini key works")

    print("4) Saving encrypted GitHub secrets...")
    profile = yaml.safe_load((root / "config" / "profile.yaml").read_text(encoding="utf-8"))
    profile["resume_pdf"] = "resume/resume_MAIN.html"  # in the cloud the resume is read from its HTML source
    facts = root / "config" / "career_facts.md"
    _set_secret(gh, "TELEGRAM_BOT_TOKEN", token)
    _set_secret(gh, "TELEGRAM_CHAT_ID", str(chat_id))
    _set_secret(gh, "GEMINI_API_KEY", key)
    _set_secret(gh, "JOB_AGENT_PROFILE", yaml.safe_dump(profile, allow_unicode=True, sort_keys=False))
    _set_secret(gh, "RESUME_HTML", (root / "resume" / "resume_MAIN.html").read_text(encoding="utf-8"))
    _set_secret(gh, "CAREER_FACTS", facts.read_text(encoding="utf-8") if facts.exists() else "")
    letters = root / "config" / "base_letters.md"  # the one general letter sent with each daily list
    if letters.exists():
        _set_secret(gh, "BASE_LETTERS", letters.read_text(encoding="utf-8"))
    _set_secret(gh, "DATA_KEY", secrets.token_urlsafe(32))

    Bot(token, chat_id).send("✅ <b>Job agent connected.</b>\nYou'll get the best new jobs every morning at 7:00. "
                             "Send /help to see what I can do, or paste a job description for a tailored resume.")
    print("\nDone! A test message was sent to your Telegram.")
    if input("Run the first job search now? [Y/n] ").strip().lower() in ("", "y", "yes"):
        subprocess.run([gh, "workflow", "run", "daily.yml", "--repo", REPO])
        print("Started. Watch it at https://github.com/" + REPO + "/actions  (about 30-60 minutes)")


def update_resume(root):
    """After changing your MAIN resume or career facts: push the new versions to the cloud."""
    gh = _gh()
    profile = yaml.safe_load((root / "config" / "profile.yaml").read_text(encoding="utf-8"))
    profile["resume_pdf"] = "resume/resume_MAIN.html"
    _set_secret(gh, "JOB_AGENT_PROFILE", yaml.safe_dump(profile, allow_unicode=True, sort_keys=False))
    _set_secret(gh, "RESUME_HTML", (root / "resume" / "resume_MAIN.html").read_text(encoding="utf-8"))
    facts = root / "config" / "career_facts.md"
    _set_secret(gh, "CAREER_FACTS", facts.read_text(encoding="utf-8") if facts.exists() else "")
    letters = root / "config" / "base_letters.md"  # the one general letter sent with each daily list
    if letters.exists():
        _set_secret(gh, "BASE_LETTERS", letters.read_text(encoding="utf-8"))
    sync_private(root, profile)
    print("Cloud now uses your latest MAIN resume, profile and career facts.")


def push_laptop_jobs(db, log=print, keep=300):
    """Send the laptop's numbered jobs (L-numbers) to the cloud as a private GitHub secret, so the Telegram bot
    understands 'applied L105' / 'applied L101-L110'. Only number, link, title and company are sent."""
    import json
    try:
        gh = _gh()
    except SystemExit:
        log("  (GitHub CLI not found - laptop numbers not synced to the cloud)")
        return
    rows = db.where("num IS NOT NULL ORDER BY num DESC LIMIT ?", (keep,))
    data = {str(j["num"]): {"u": j["apply_url"] or j["url"], "t": (j["title"] or "")[:60],
                            "c": (j["company"] or "")[:40]} for j in rows}
    blob = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    while len(blob.encode("utf-8")) > 45000 and data:  # GitHub secrets max out at 48 KB
        data.pop(min(data, key=int))
        blob = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    r = subprocess.run([gh, "secret", "set", "LAPTOP_JOBS", "--repo", REPO], input=blob.encode("utf-8"),
                       capture_output=True)
    log(f"  laptop job numbers synced to the cloud ({len(data)} jobs)" if r.returncode == 0 else
        f"  could not sync laptop numbers: {r.stderr.decode()[:120]}")


def sync_private(root, cloud_profile):
    """Copy the latest personal files into private/ and push them to the private repo for the cloud chat."""
    priv = root / "private"
    if not (priv / ".git").exists():
        return
    shutil.copy(root / "resume" / "resume_MAIN.html", priv / "resume" / "resume_MAIN.html")
    pdf = Path(yaml.safe_load((root / "config" / "profile.yaml").read_text(encoding="utf-8"))["resume_pdf"])
    if pdf.exists():
        shutil.copy(pdf, priv / "resume" / pdf.name)
    facts = root / "config" / "career_facts.md"
    if facts.exists():
        shutil.copy(facts, priv / "config" / "career_facts.md")
    (priv / "config" / "profile.yaml").write_text(yaml.safe_dump(cloud_profile, allow_unicode=True, sort_keys=False),
                                                 encoding="utf-8")
    git = ["git", "-C", str(priv)]
    subprocess.run(git + ["add", "-A"], check=False)
    if subprocess.run(git + ["diff", "--cached", "--quiet"]).returncode != 0:
        subprocess.run(git + ["commit", "-q", "-m", "Update resume / career facts / profile"], check=False)
        subprocess.run(git + ["pull", "-q", "--rebase"], check=False)
        subprocess.run(git + ["push", "-q"], check=False)
        print("  private repo updated (cloud chat sees the new files)")
