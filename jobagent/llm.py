"""AI access without a paid API key.

claude : runs the Claude Code program that comes with the Claude desktop app,
         using your normal Claude login (counts against your plan's usage).
gemini : Google's free Gemini API tier. Put GEMINI_API_KEY=... in the .env file.
"""
import glob
import json
import os
import re
import shutil
import subprocess

import requests


class LLMError(Exception):
    pass


def find_claude(override=None):
    if override and os.path.exists(override):
        return override
    p = shutil.which("claude")
    if p:
        return p
    pats = [r"%LOCALAPPDATA%\Claude-Data\*\claude-code\*\*\claude.exe",
            r"%LOCALAPPDATA%\AnthropicClaude\**\claude.exe",
            r"%USERPROFILE%\.local\bin\claude.exe"]
    hits = []
    for pat in pats:
        hits += glob.glob(os.path.expandvars(pat), recursive=True)
    return max(hits, key=os.path.getmtime) if hits else None


class LLM:
    def __init__(self, cfg, workdir):
        self.cfg = cfg
        self.workdir = str(workdir)
        self.claude = find_claude(cfg.get("claude_path"))

    def available(self):
        names = []
        if self.claude:
            names.append("claude")
        if os.getenv("GEMINI_API_KEY"):
            names.append("gemini")
        return names

    def ask(self, system, prompt, kind="score"):
        order = [self.cfg.get("provider", "claude"), self.cfg.get("fallback")]
        errors = []
        for prov in [p for p in order if p and p != "none"]:
            try:
                if prov == "claude":
                    model = self.cfg.get(f"claude_{kind}_model", "haiku")
                    return self._claude(system, prompt, model)
                if prov == "gemini":
                    return self._gemini(system, prompt)
            except Exception as e:
                errors.append(f"{prov}: {str(e)[:200]}")
        raise LLMError("; ".join(errors) or "no AI provider configured")

    def _claude(self, system, prompt, model):
        if not self.claude:
            raise LLMError("Claude program not found")
        cmd = [self.claude, "-p", "--output-format", "json", "--model", model,
               "--system-prompt", system, "--tools", "", "--max-turns", "1"]
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=600, cwd=self.workdir)
        try:
            data = json.loads(r.stdout)
        except json.JSONDecodeError:
            raise LLMError((r.stderr or r.stdout or "no output")[:300])
        if data.get("is_error"):
            raise LLMError(str(data.get("result"))[:300])
        return data.get("result", "")

    def _gemini(self, system, prompt):
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise LLMError("GEMINI_API_KEY not set in .env")
        import time
        # main model first, then backups (the "lite" models have higher free daily limits)
        models = list(dict.fromkeys([os.getenv("GEMINI_MODEL") or self.cfg.get("gemini_model", "gemini-2.5-flash"),
                                     "gemini-flash-latest", "gemini-2.5-flash",
                                     "gemini-flash-lite-latest", "gemini-2.5-flash-lite"]))
        dead = self.__dict__.setdefault("_gemini_dead", set())  # retired or out of daily quota for this run
        last = ""
        for model in [m for m in models if m not in dead]:
            for attempt in range(5):
                wait = 8 - (time.time() - getattr(self, "_last_gemini", 0))  # free tier: keep under ~8 calls/min
                if wait > 0:
                    time.sleep(wait)
                self._last_gemini = time.time()
                try:
                    r = requests.post(
                        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                        json={"systemInstruction": {"parts": [{"text": system}]},
                              "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                              "generationConfig": {"temperature": 0.4}},
                        timeout=240,
                    )
                except requests.RequestException as e:  # network hiccup - wait and retry
                    last = f"{model}: {type(e).__name__}"
                    time.sleep(15)
                    continue
                if r.status_code == 200:
                    try:
                        parts = r.json()["candidates"][0]["content"]["parts"]
                        return "".join(p.get("text", "") for p in parts)
                    except (KeyError, IndexError, ValueError):
                        last = f"{model}: empty reply"
                        continue
                last = f"{model}: HTTP {r.status_code}: {r.text[:160]}"
                if r.status_code == 404:
                    dead.add(model)  # model name retired
                    break
                if r.status_code == 429 and ("PerDay" in r.text or "per day" in r.text.lower()):
                    dead.add(model)  # daily free quota used up - switch to the next model
                    break
                if r.status_code == 429:
                    time.sleep(60)  # per-minute limit - wait a minute
                    continue
                if r.status_code in (500, 502, 503, 504):
                    time.sleep(30 * (attempt + 1))  # Google busy - back off
                    continue
                raise LLMError(last)
        raise LLMError(last or "Gemini unavailable")


def extract_json(text):
    """Pull the first JSON array/object out of a model reply."""
    text = re.sub(r"```(?:json)?", "", text)
    starts = [i for i in (text.find("["), text.find("{")) if i >= 0]
    if not starts:
        raise LLMError("no JSON in reply")
    start = min(starts)
    end = max(text.rfind("]"), text.rfind("}"))
    return json.loads(text[start:end + 1])
