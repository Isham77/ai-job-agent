"""One-time setup of the free Cloudflare relay that wakes the Telegram bot within ~1 minute.

  python run.py relay-setup

Steps it runs (you only log in to Cloudflare in the browser and paste a GitHub token, hidden):
  1. wrangler login        (opens the browser once)
  2. wrangler deploy       (uploads cloudflare/relay.js; checks Telegram once a minute)
  3. wrangler secret put   TELEGRAM_BOT_TOKEN (taken from .env) and GITHUB_TOKEN (you paste it)
  4. test: open the relay's URL and show what it sees
"""
import getpass
import os
import re
import shutil
import subprocess
import sys

import requests

WR = ["--yes", "wrangler@4"]


def _npx():
    p = shutil.which("npx") or shutil.which("npx.cmd")
    if not p:
        sys.exit("Node.js (npx) not found. Install Node.js from nodejs.org, then run this again.")
    return p


def run(root, log=print):
    cf = root / "cloudflare"
    npx = _npx()
    env = dict(os.environ)

    log("1/4 Cloudflare login (a browser window opens - sign in and click Allow)...")
    who = subprocess.run([npx, *WR, "whoami"], cwd=cf, capture_output=True, text=True, env=env)
    if "not authenticated" in (who.stdout + who.stderr).lower() or who.returncode != 0:
        subprocess.run([npx, *WR, "login"], cwd=cf, env=env, check=False)
    else:
        log("   already logged in")

    log("2/4 Uploading the relay to Cloudflare...")
    dep = subprocess.run([npx, *WR, "deploy"], cwd=cf, env=env, text=True, capture_output=True)
    print(dep.stdout[-1500:], dep.stderr[-800:])
    if dep.returncode != 0:
        sys.exit("Upload failed (see above). If it asks you to create a workers.dev subdomain, open "
                 "dash.cloudflare.com → Workers & Pages once, then run this again.")
    url = next(iter(re.findall(r"https://[\w.-]+\.workers\.dev", dep.stdout)), "")

    log("3/4 Saving the two secrets in Cloudflare (encrypted)...")
    tg = os.getenv("TELEGRAM_BOT_TOKEN")
    if not tg:
        sys.exit("TELEGRAM_BOT_TOKEN missing in .env - run: python run.py telegram-local")
    ght = getpass.getpass("   Paste your GitHub fine-grained token (hidden): ").strip()
    if not ght:
        sys.exit("No GitHub token entered.")
    chk = requests.get("https://api.github.com/repos/Isham77/ai-job-agent/actions/workflows",
                       headers={"Authorization": f"Bearer {ght}", "Accept": "application/vnd.github+json"},
                       timeout=30)
    if chk.status_code != 200:
        sys.exit(f"That GitHub token can't read the repo's workflows (HTTP {chk.status_code}). "
                 "Check: repository = ai-job-agent, permission Actions = Read and write.")
    for name, val in (("TELEGRAM_BOT_TOKEN", tg), ("GITHUB_TOKEN", ght)):
        r = subprocess.run([npx, *WR, "secret", "put", name], cwd=cf, input=val, text=True,
                           capture_output=True, env=env)
        log(f"   {name}: {'saved' if r.returncode == 0 else 'FAILED ' + r.stderr[-200:]}")

    log("4/4 Testing the relay...")
    if url:
        try:
            log("   " + requests.get(url, timeout=60).text.replace("\n", " "))
        except Exception as e:
            log(f"   couldn't reach {url}: {e}")
        log(f"\nDone. Relay URL: {url}\nFrom now on the bot wakes up within about a minute of a message or button tap.")
    else:
        log("\nDone, but I couldn't read the relay URL from the upload output. It still runs every minute.")
