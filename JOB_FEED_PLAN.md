# Job Feed Integration Plan

Integration plan for adding `job_feed.py` and `job_feed.json` to **Resume Matcher & In-Flight AI Analyzer** (`app.py` + `static/index.html`).

Work proceeds step by step, pausing after each step for review.

---

## Verified Vendor API Fields

Checked against each vendor's official public API documentation:

- **Greenhouse** — `GET https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}`
  - Single-job endpoint includes `content` natively as an HTML-escaped string (e.g. `&lt;p&gt;...`).
  - Unescape with `html.unescape()` and convert to clean plain text using stdlib `html.parser.HTMLParser`.
- **Lever** — `GET https://api.lever.co/v0/postings/{board}/{job_id}?mode=json`
  - `descriptionPlain` — combined opening and body as plain text (fallback: `openingPlain` + `descriptionBodyPlain`).
  - `lists[]` — array of `{ text, content }` where `content` is HTML (e.g. responsibilities/requirements).
  - `additionalPlain` — optional closing text as plain text.
- **Ashby** — `GET https://api.ashbyhq.com/posting-api/job-board/{board}`
  - No separate public single-job GET endpoint on the job-board posting API.
  - Fetch the board's `jobs` list, match by `id` (or `jobUrl` fallback, matching `job_feed.py`), and use `descriptionPlain` (fallback: HTML-to-text on `descriptionHtml`).

---

## Step 1 — Backend (`app.py`, `job_feed.py`, `.gitignore`, `job_feed.example.json`)

- Register `job_feed.router` in `app.py`.
- Add `html_to_text()` (stdlib `HTMLParser`) and `fetch_job_description(ats, board, job_id)` in `job_feed.py` using the verified vendor fields above.
- Extend the SQLite `jobs` table with an idempotent migration in `connect()` using `PRAGMA table_info(jobs)` + `ALTER TABLE jobs ADD COLUMN ...` (preserving all existing rows in `jobs.db`):
  - `track TEXT` (`"engineering"` or `"product"`)
  - `status TEXT NOT NULL DEFAULT 'new'` (`new`, `shortlisted`, `applied`, `interview`, `rejected`, `skipped`)
  - `match_score REAL`
- Switch `refresh()` from positional `INSERT` to explicit column names so existing and migrated schemas both work cleanly.
- Support per-track title lists in `job_feed.json` (`"tracks": { "engineering": [...], "product": [...] }`) with backward-compatible fallback to flat `"titles"`. Add `classify_track(title, cfg)`.
- Keep per-board error handling so one failing job board never stops a refresh.
- Add / update endpoints under `/api/jobs`:
  - `GET /api/jobs` — add optional `track` and `status` query filters (ordered `first_seen DESC`).
  - `GET /api/jobs/description?key=...` — fetch full plain-text description for one stored job (uses `?key=` query param so Ashby URL-based keys containing `/` do not break routing).
  - `PATCH /api/jobs?key=...` — validate and update `status` and/or `match_score` (0–100).
- Update `.gitignore` to ignore `resumes/`, `jobs.db`, and `job_feed.json`.
- Add `job_feed.example.json` (placeholder board only; no API keys or webhook URLs).
- Add tests with mocked API responses covering:
  - Greenhouse, Lever, and Ashby list parsing and plain-text description extraction
  - SQLite migration from the original 6-column `jobs.db` without losing rows
  - Track classification from per-track title lists
  - Resilience when one job board fails during refresh
  - Filtering by `track` and `status`, plus status/score updates

**Stop and review before Step 2.**

---

## Step 2 — Resumes (`app.py`)

- Add `GET /api/resumes/{track}` (validating `track` in `engineering`, `product`).
- Load `resumes/engineering.docx` or `resumes/product.docx` and reuse the existing `extract_text_from_upload()` helper.
- Return `{ track, filename, text, chars }`, or a clear `404` if the resume file does not exist.
- Add tests using generated temporary `.docx` files and verify missing-file handling.

**Stop and review before Step 3.**

---

## Step 3 — UI (`static/index.html`)

- Add **Analyzer** and **Job Feed** tabs while keeping all existing analyzer features (including 503 auto-retry countdown and exports) working with no new framework.
- In the **Job Feed** tab:
  - List jobs newest first (`first_seen DESC`).
  - Filters for `track` and `status`.
  - **Refresh now** button showing newly found jobs and any per-board errors.
  - External link to each posting (validated to `http://` / `https://`).
  - Inline status dropdown (`new`, `shortlisted`, `applied`, `interview`, `rejected`, `skipped`) and saved `match_score` display.
  - **Score this job** button that fetches the posting's description and the matching track resume, populates the Analyzer tab, runs the existing `/api/analyze-stream` flow, and saves `overall_match_score` via `PATCH /api/jobs` once the `result` event arrives.
- Never score automatically — only when **Score this job** is clicked.
- Escape all text coming from job boards (title, company, location, errors, URLs) before rendering.
- Validate inline JavaScript syntax with `node --check`.

**Stop and review before Step 4.**

---

## Step 4 — Scheduling & Documentation (`run_feed.bat`, `run_feed.sh`, `README.md`)

- Add `run_feed.bat` (Windows) and `run_feed.sh` (macOS/Linux) that use `.venv` and run `python job_feed.py`.
- Update `README.md` with:
  - `job_feed.json` format and `job_feed.example.json` reference
  - `resumes/engineering.docx` and `resumes/product.docx` placement
  - New `/api/jobs` and `/api/resumes/{track}` endpoints
  - Windows Task Scheduler and `cron` setup instructions
- Run the full mocked test suite and note anything that could not be verified live (live vendor APIs, Slack webhook delivery, Task Scheduler/cron execution, Gemini API scoring).

---

## Rules & Constraints

- Keep existing features working; add no new framework.
- Score only on explicit button click to control API cost.
- Keep `resumes/`, `jobs.db`, and `job_feed.json` gitignored; provide `job_feed.example.json`.
- Never commit API keys or webhook URLs.
- One failing job board must not stop a refresh.
- Work in order and stop after each step for review.

---

## Open Decisions to Confirm

1. **`job_feed.json` migration:** Update local `job_feed.json` from flat `"titles"` to `"tracks": { "engineering": [...], "product": [...] }` (keeping the 4 existing title strings)?
2. **Track precedence:** If a title matches both lists, check `engineering` first or `product` first? (Default proposal: `engineering` first.)
3. **Standalone `.env` loading:** Call optional `load_dotenv()` in `job_feed.py` so `ALERT_WEBHOOK_URL` is loaded from `.env` when run via `run_feed.bat` / `run_feed.sh`?
