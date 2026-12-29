# Proposal

## Why

The repository already contains a standalone `job_feed.py` script and `job_feed.json` config, but they are not connected to the FastAPI backend or the single-page frontend. Manually copying job descriptions and matching them against the right engineering or product resume creates unnecessary friction and slows down triage. Integrating the job feed directly into the app lets the user refresh boards, filter and track postings, fetch full descriptions on demand, and score selected jobs with the matching resume while keeping Gemini API costs strictly user-triggered.

## What Changes

- Register `job_feed.router` inside `app.py` so job feed endpoints are served by the main FastAPI application.
- Add plain-text job description fetching for Greenhouse, Lever, and Ashby using each vendor's official public API fields.
- Extend the SQLite `jobs` table with idempotent migration (preserving all existing rows in `jobs.db`) to store `track` (`engineering` or `product`), `status` (`new`, `shortlisted`, `applied`, `interview`, `rejected`, `skipped`), and `match_score`.
- Migrate local `job_feed.json` to per-track title lists (`"tracks": { "engineering": [...], "product": [...] }`) with backward-compatible fallback to flat `"titles"`; classify `track` with `engineering` taking precedence if a title matches both lists.
- Add optional `load_dotenv()` loading in `job_feed.py` so `ALERT_WEBHOOK_URL` works from `.env` during standalone scheduled runs.
- Add endpoints to filter stored jobs by `track` and `status`, fetch a single posting's full plain-text description, and update a job's `status` and/or `match_score`.
- Add track-specific resume loading (`resumes/engineering.docx`, `resumes/product.docx`) reusing the existing text extraction logic in `app.py`.
- Add a **Job Feed** tab to `static/index.html` with newest-first listing, track/status filters, **Refresh now**, external posting links, inline status selection, saved match score display, and a **Score this job** button that loads the description and matching resume into the existing Analyzer flow and saves `overall_match_score` on completion. All text from job boards is escaped before rendering.
- Never score jobs automatically; Gemini analysis runs only when the user clicks **Score this job** (or runs the Analyzer manually).
- Add `run_feed.bat` and `run_feed.sh` using `.venv` to run `job_feed.py`, and document Windows Task Scheduler and `cron` setup in `README.md`.
- Update `.gitignore` to ignore `resumes/`, `jobs.db`, and `job_feed.json`, and add `job_feed.example.json` without any API keys or webhook URLs.
- Add mocked unit and API tests covering vendor parsing, plain-text description extraction, SQLite migration, track classification, per-board error isolation, filtering, status/score updates, and track resume loading.

## Capabilities

### New Capabilities
- `job-feed`: Pulls postings from public ATS boards (Greenhouse, Lever, Ashby), persists and migrates jobs with track/status/match score in SQLite, supports filtering, standalone refresh with optional Slack webhook alerting, plain-text description fetching, status/score updates, and per-board error isolation.
- `track-resumes`: Loads track-specific `.docx` resumes (`engineering` and `product`) from `resumes/` by reusing the existing upload text extractor.
- `job-feed-ui`: Adds a Job Feed tab to the frontend with filters, refresh, posting links, inline status/score tracking, safe escaping of job-board text, and explicit click-to-score integration with the existing Analyzer flow.

### Modified Capabilities
<!-- None — this is the first OpenSpec change in the repository. -->

## Impact

- **Backend:** `app.py` (register router, add resume endpoint), `job_feed.py` (schema migration, track classification, description fetching, filtering, update endpoint, optional `load_dotenv()`).
- **Frontend:** `static/index.html` (tabbed layout, Job Feed UI, click-to-score wiring, HTML escaping; existing Analyzer and 503 retry behavior preserved; no new framework).
- **Config & Hygiene:** `.gitignore`, new `job_feed.example.json`, local `job_feed.json` (gitignored, migrated to `"tracks"`).
- **Scheduling & Docs:** new `run_feed.bat`, `run_feed.sh`, updated `README.md`.
- **Tests:** new mocked test module (using existing `fastapi.testclient` / `unittest.mock`; no new dependencies required).
