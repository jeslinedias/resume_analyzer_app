"""Job feed: pull public ATS boards, store in SQLite, alert on new matches.

Run once:  python job_feed.py
Settings:  job_feed.json (companies, titles, locations)
Alerts:    set ALERT_WEBHOOK_URL to a Slack incoming webhook (optional)
"""
import json
import os
import sqlite3
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter

BASE = Path(__file__).parent
CONFIG, DB = BASE / "job_feed.json", BASE / "jobs.db"
router = APIRouter(prefix="/api/jobs")

URLS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}",
}


def parse(ats, data):
    """Return (id, title, location, url) for each posting."""
    if ats == "greenhouse":
        return [(str(j["id"]), j["title"], (j.get("location") or {}).get("name") or "",
                 j["absolute_url"]) for j in data["jobs"]]
    if ats == "lever":
        return [(j["id"], j["text"], (j.get("categories") or {}).get("location") or "",
                 j["hostedUrl"]) for j in data]
    return [(j.get("id") or j["jobUrl"], j["title"], j.get("location") or "", j["jobUrl"])
            for j in data["jobs"]]


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "personal-job-feed"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def matches(title, location, cfg):
    has = lambda text, words: any(w.lower() in text.lower() for w in words)
    return has(title, cfg["titles"]) and (not cfg["locations"] or has(location, cfg["locations"]))


def connect():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    con.execute("""CREATE TABLE IF NOT EXISTS jobs(key TEXT PRIMARY KEY, company TEXT,
        title TEXT, location TEXT, url TEXT, first_seen TEXT)""")
    return con


def notify(jobs):
    hook = os.getenv("ALERT_WEBHOOK_URL")
    if not hook or not jobs:
        return
    text = "\n".join(f"{j['company']}: {j['title']} ({j['location']}) {j['url']}" for j in jobs)
    req = urllib.request.Request(hook, json.dumps({"text": text}).encode(),
                                 {"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=20).close()


@router.post("/refresh")
def refresh():
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    new, errors = [], []
    con = connect()
    for c in cfg["companies"]:
        try:
            rows = parse(c["ats"], get_json(URLS[c["ats"]].format(c["board"])))
        except Exception as exc:  # one bad board must not stop the run
            errors.append(f"{c['board']}: {exc}")
            continue
        for job_id, title, location, url in rows:
            if not matches(title, location, cfg):
                continue
            cur = con.execute("INSERT OR IGNORE INTO jobs VALUES (?,?,?,?,?,?)",
                              (f"{c['ats']}:{c['board']}:{job_id}", c["board"],
                               title, location, url, now))
            if cur.rowcount:
                new.append(dict(company=c["board"], title=title, location=location, url=url))
    try:
        notify(new)
        con.commit()  # saved only after the alert goes out, so failures retry
    except Exception as exc:
        errors.append(f"alert: {exc}")
    con.close()
    return {"new": new, "errors": errors}


@router.get("")
def latest(limit: int = 100):
    con = connect()
    rows = con.execute("SELECT * FROM jobs ORDER BY first_seen DESC LIMIT ?", (limit,)).fetchall()
    con.close()
    return [dict(r) for r in rows]


if __name__ == "__main__":
    print(json.dumps(refresh(), indent=2))
