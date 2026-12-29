"""Job feed: pull public ATS boards, store in SQLite, alert on new matches.

Run once:  python job_feed.py
Settings:  job_feed.json (companies, tracks, locations)
Alerts:    set ALERT_WEBHOOK_URL to a Slack incoming webhook (optional)
"""
import html
import json
import math
import os
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=Path(__file__).parent / ".env")
except ImportError:
    pass

BASE = Path(__file__).parent
CONFIG, DB = BASE / "job_feed.json", BASE / "jobs.db"
router = APIRouter(prefix="/api/jobs")

VALID_TRACKS = ("engineering", "product")
VALID_STATUSES = ("new", "shortlisted", "applied", "interview", "rejected", "skipped")

URLS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}",
}

DETAIL_URLS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}",
    "lever": "https://api.lever.co/v0/postings/{board}/{job_id}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{board}",
}


class _HTMLToTextParser(HTMLParser):
    """Lightweight stdlib HTML-to-plain-text converter preserving basic structure."""

    _BLOCK_TAGS = {
        "p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6",
        "tr", "ul", "ol", "section", "article", "header", "footer", "blockquote",
    }
    _SKIP_TAGS = {"script", "style"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._parts = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if t == "li":
            self._parts.append("\n- ")
        elif t in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in self._SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if t in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data):
        if not self._skip_depth:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self._parts)
        lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in raw.split("\n")]
        text = "\n".join(lines)
        return re.sub(r"\n{3,}", "\n\n", text).strip()


def html_to_text(raw_html: Optional[str]) -> str:
    """Unescape HTML entities (e.g., Greenhouse content) and convert markup to plain text."""
    if not raw_html:
        return ""
    parser = _HTMLToTextParser()
    parser.feed(html.unescape(raw_html))
    parser.close()
    return parser.get_text()


def parse(ats, data):
    """Return (id, title, location, url) for each posting."""
    if ats == "greenhouse":
        return [
            (
                str(j["id"]),
                j["title"],
                (j.get("location") or {}).get("name") or "",
                j["absolute_url"],
            )
            for j in data["jobs"]
        ]
    if ats == "lever":
        return [
            (
                j["id"],
                j["text"],
                (j.get("categories") or {}).get("location") or "",
                j["hostedUrl"],
            )
            for j in data
        ]
    return [
        (j.get("id") or j["jobUrl"], j["title"], j.get("location") or "", j["jobUrl"])
        for j in data["jobs"]
    ]


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "personal-job-feed"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def fetch_job_description(ats: str, board: str, job_id: str) -> str:
    """Fetch a single posting's full plain-text description from its vendor API."""
    if ats not in DETAIL_URLS:
        raise ValueError(f"Unsupported ATS: {ats}")

    board_q = urllib.parse.quote(board, safe="")
    job_id_q = urllib.parse.quote(job_id, safe="")

    if ats == "greenhouse":
        data = get_json(DETAIL_URLS["greenhouse"].format(board=board_q, job_id=job_id_q))
        return html_to_text(data.get("content") or "")

    if ats == "lever":
        data = get_json(DETAIL_URLS["lever"].format(board=board_q, job_id=job_id_q))
        sections = []
        main = (data.get("descriptionPlain") or "").strip()
        if not main:
            fallback_parts = [
                (data.get("openingPlain") or "").strip(),
                (data.get("descriptionBodyPlain") or "").strip(),
            ]
            main = "\n\n".join(p for p in fallback_parts if p)
        if main:
            sections.append(main)
        for item in data.get("lists") or []:
            heading = (item.get("text") or "").strip()
            body = html_to_text(item.get("content") or "")
            if heading and body:
                sections.append(f"{heading}\n{body}")
            elif heading or body:
                sections.append(heading or body)
        additional = (data.get("additionalPlain") or "").strip()
        if additional:
            sections.append(additional)
        return "\n\n".join(sections).strip()

    # Ashby public posting API has no separate single-job GET endpoint.
    data = get_json(DETAIL_URLS["ashby"].format(board=board_q))
    posting = None
    for j in data.get("jobs") or []:
        if str(j.get("id") or "") == job_id or (j.get("jobUrl") or "") == job_id:
            posting = j
            break
    if posting is None:
        raise LookupError(f"Posting '{job_id}' not found on Ashby board '{board}'.")
    plain = (posting.get("descriptionPlain") or "").strip()
    if plain:
        return plain
    return html_to_text(posting.get("descriptionHtml") or "")


def _has_keyword(text: str, words) -> bool:
    low = (text or "").lower()
    return any(w.lower() in low for w in (words or []))


def classify_track(title: str, cfg: dict) -> Optional[str]:
    """Return 'engineering' or 'product' using cfg['tracks'] (engineering takes precedence)."""
    tracks = cfg.get("tracks")
    if not isinstance(tracks, dict):
        return None
    for track in VALID_TRACKS:
        if _has_keyword(title, tracks.get(track) or []):
            return track
    return None


def matches(title, location, cfg):
    locations = cfg.get("locations") or []
    if locations and not _has_keyword(location, locations):
        return False
    if isinstance(cfg.get("tracks"), dict):
        return classify_track(title, cfg) is not None
    return _has_keyword(title, cfg.get("titles") or [])


def connect():
    con = sqlite3.connect(DB, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute(
        """CREATE TABLE IF NOT EXISTS jobs(
            key TEXT PRIMARY KEY,
            company TEXT,
            title TEXT,
            location TEXT,
            url TEXT,
            first_seen TEXT,
            track TEXT,
            status TEXT NOT NULL DEFAULT 'new',
            match_score REAL
        )"""
    )
    cols = {row["name"] for row in con.execute("PRAGMA table_info(jobs)").fetchall()}
    migrated = False
    if "track" not in cols:
        con.execute("ALTER TABLE jobs ADD COLUMN track TEXT")
        migrated = True
    if "status" not in cols:
        con.execute("ALTER TABLE jobs ADD COLUMN status TEXT NOT NULL DEFAULT 'new'")
        migrated = True
    if "match_score" not in cols:
        con.execute("ALTER TABLE jobs ADD COLUMN match_score REAL")
        migrated = True
    if migrated:
        con.commit()
    return con


def notify(jobs):
    hook = os.getenv("ALERT_WEBHOOK_URL")
    if not hook or not jobs:
        return
    text = "\n".join(f"{j['company']}: {j['title']} ({j['location']}) {j['url']}" for j in jobs)
    req = urllib.request.Request(
        hook,
        json.dumps({"text": text}).encode(),
        {"Content-Type": "application/json"},
    )
    urllib.request.urlopen(req, timeout=20).close()


class JobUpdate(BaseModel):
    status: Optional[str] = None
    match_score: Optional[float] = Field(default=None, ge=0, le=100)


@router.post("/refresh")
def refresh():
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    new, errors = [], []
    con = connect()
    try:
        for c in cfg["companies"]:
            try:
                rows = parse(c["ats"], get_json(URLS[c["ats"]].format(c["board"])))
            except Exception as exc:  # one bad board must not stop the run
                errors.append(f"{c['board']}: {exc}")
                continue
            for job_id, title, location, url in rows:
                if not matches(title, location, cfg):
                    continue
                track = classify_track(title, cfg)
                key = f"{c['ats']}:{c['board']}:{job_id}"
                cur = con.execute(
                    """INSERT OR IGNORE INTO jobs
                       (key, company, title, location, url, first_seen, track, status, match_score)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (key, c["board"], title, location, url, now, track, "new", None),
                )
                if cur.rowcount:
                    new.append(
                        dict(
                            key=key,
                            company=c["board"],
                            title=title,
                            location=location,
                            url=url,
                            track=track,
                            status="new",
                        )
                    )
        try:
            notify(new)
            con.commit()  # saved only after the alert goes out, so failures retry
        except Exception as exc:
            errors.append(f"alert: {exc}")
    finally:
        con.close()
    return {"new": new, "errors": errors}


@router.get("")
def latest(
    limit: int = Query(default=100, ge=1, le=500),
    track: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
):
    if track is not None and track not in VALID_TRACKS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid track '{track}'. Must be one of: {', '.join(VALID_TRACKS)}.",
        )
    if status is not None and status not in VALID_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status '{status}'. Must be one of: {', '.join(VALID_STATUSES)}.",
        )

    clauses, params = [], []
    if track is not None:
        clauses.append("track = ?")
        params.append(track)
    if status is not None:
        clauses.append("status = ?")
        params.append(status)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)

    con = connect()
    try:
        rows = con.execute(
            f"SELECT * FROM jobs {where} ORDER BY first_seen DESC LIMIT ?",
            params,
        ).fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows]


@router.get("/description")
def job_description(key: str = Query(...)):
    con = connect()
    try:
        row = con.execute("SELECT key FROM jobs WHERE key = ?", (key,)).fetchone()
    finally:
        con.close()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Job '{key}' not found.")

    parts = key.split(":", 2)
    if len(parts) != 3 or not all(parts):
        raise HTTPException(status_code=400, detail=f"Malformed job key: '{key}'.")
    ats, board, job_id = parts

    try:
        description = fetch_job_description(ats, board, job_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise HTTPException(status_code=404, detail=f"Posting '{job_id}' not found on {ats} ({board}).")
        raise HTTPException(status_code=502, detail=f"Upstream {ats} error ({exc.code}): {exc.reason}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch description from {ats}: {exc}")

    return {"key": key, "description": description}


@router.patch("")
def update_job(key: str = Query(...), payload: JobUpdate = ...):
    fields = payload.model_fields_set
    if not fields:
        raise HTTPException(status_code=400, detail="Provide at least one field to update: status or match_score.")

    updates, params = [], []
    if "status" in fields:
        if payload.status is None or payload.status not in VALID_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid status '{payload.status}'. Must be one of: {', '.join(VALID_STATUSES)}.",
            )
        updates.append("status = ?")
        params.append(payload.status)

    if "match_score" in fields:
        if payload.match_score is not None and not math.isfinite(payload.match_score):
            raise HTTPException(status_code=400, detail="match_score must be a finite number between 0 and 100.")
        updates.append("match_score = ?")
        params.append(payload.match_score)

    con = connect()
    try:
        existing = con.execute("SELECT key FROM jobs WHERE key = ?", (key,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Job '{key}' not found.")
        params.append(key)
        con.execute(f"UPDATE jobs SET {', '.join(updates)} WHERE key = ?", params)
        con.commit()
        updated = con.execute("SELECT * FROM jobs WHERE key = ?", (key,)).fetchone()
    finally:
        con.close()
    return dict(updated)


if __name__ == "__main__":
    print(json.dumps(refresh(), indent=2))
