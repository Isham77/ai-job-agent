import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(
  id TEXT PRIMARY KEY,
  site TEXT, title TEXT, company TEXT, location TEXT,
  url TEXT, apply_url TEXT, description TEXT,
  salary TEXT, max_lpa REAL, experience TEXT,
  posted TEXT, found_at TEXT,
  status TEXT DEFAULT 'new',
  filter_reason TEXT,
  score INTEGER, score_reason TEXT, missing TEXT, salary_fit TEXT,
  cover_letter TEXT, pitch TEXT,
  applied_at TEXT, notes TEXT
);
CREATE TABLE IF NOT EXISTS runs(
  ts TEXT, kind TEXT, stats TEXT
);
"""
NEW_COLUMNS = {"emails": "TEXT", "priority": "REAL", "kw": "INTEGER", "ats": "INTEGER", "notified": "TEXT", "num": "INTEGER"}

# status flow:
#   filtered            removed by the quick filter (title / experience / location / salary)
#   candidate           passed the quick filter, waiting for AI scoring
#   low                 AI score below min_score
#   matched             good score, no cover letter yet
#   ready               good score + cover letter, waiting to be applied
#   applied / skipped / later


def now():
    return datetime.now().isoformat(timespec="seconds")


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(path)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)
        have = {r[1] for r in self.con.execute("PRAGMA table_info(jobs)")}
        for col, typ in NEW_COLUMNS.items():
            if col not in have:
                self.con.execute(f"ALTER TABLE jobs ADD COLUMN {col} {typ}")
        self.con.commit()

    def log_run(self, kind, stats):
        import json
        self.con.execute("INSERT INTO runs VALUES(?,?,?)", (now(), kind, json.dumps(stats)))
        self.con.commit()

    def runs(self, kind=None, limit=10):
        import json
        q = "SELECT ts, kind, stats FROM runs" + (" WHERE kind=?" if kind else "") + " ORDER BY ts DESC LIMIT ?"
        args = (kind, limit) if kind else (limit,)
        return [(ts, k, json.loads(s)) for ts, k, s in self.con.execute(q, args)]

    def exists(self, job):
        row = self.con.execute(
            "SELECT 1 FROM jobs WHERE id=? OR (lower(title)=lower(?) AND lower(company)=lower(?))",
            (job["id"], job["title"], job["company"]),
        ).fetchone()
        return row is not None

    def insert(self, job):
        cols = ["id", "site", "title", "company", "location", "url", "apply_url", "description",
                "salary", "max_lpa", "experience", "posted", "status", "filter_reason", "emails", "kw"]
        vals = [job.get(c) for c in cols]
        self.con.execute(
            f"INSERT OR IGNORE INTO jobs({','.join(cols)},found_at) VALUES({','.join('?' * len(cols))},?)",
            vals + [now()],
        )

    def update(self, job_id, **fields):
        sets = ",".join(f"{k}=?" for k in fields)
        self.con.execute(f"UPDATE jobs SET {sets} WHERE id=?", list(fields.values()) + [job_id])
        self.con.commit()

    def where(self, sql, params=()):
        return [dict(r) for r in self.con.execute(f"SELECT * FROM jobs WHERE {sql}", params)]

    def all(self):
        return [dict(r) for r in self.con.execute("SELECT * FROM jobs ORDER BY found_at DESC")]

    def applied_today(self):
        day = datetime.now().strftime("%Y-%m-%d")
        return self.con.execute(
            "SELECT count(*) FROM jobs WHERE status='applied' AND applied_at LIKE ?", (day + "%",)
        ).fetchone()[0]

    def commit(self):
        self.con.commit()
