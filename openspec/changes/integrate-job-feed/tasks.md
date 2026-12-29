# Tasks

## 1. Backend (`job_feed.py`, `app.py`, `.gitignore`, `job_feed.example.json`)

- [ ] 1.1 Add `resumes/`, `jobs.db`, and `job_feed.json` to `.gitignore`, create `job_feed.example.json` using `"tracks": { "engineering": [...], "product": [...] }` with a placeholder board (no keys or webhook URLs), and verify via `git status` that ignored paths are excluded while `job_feed.example.json` is visible.
- [ ] 1.2 Migrate local `job_feed.json` from flat `"titles"` to `"tracks": { "engineering": ["senior engineering manager", "senior manager, engineering"], "product": ["senior product manager", "technical product manager"] }` and verify valid JSON with all 4 existing title strings preserved.
- [ ] 1.3 Update `job_feed.py` to: (a) optionally call `load_dotenv(dotenv_path=BASE / ".env")`, (b) use `sqlite3.connect(DB, timeout=10)` and run an idempotent `PRAGMA table_info(jobs)` migration adding `track TEXT`, `status TEXT NOT NULL DEFAULT 'new'`, and `match_score REAL` without losing rows, (c) classify `track` from `tracks` with `engineering` taking precedence (falling back to flat `titles`), (d) switch `refresh()` to explicit column-list `INSERT OR IGNORE`, and (e) preserve per-board error isolation and notify-before-commit behavior.
- [ ] 1.4 Add stdlib `HTMLParser`-based `html_to_text()` and `fetch_job_description(ats, board, job_id)` in `job_feed.py` using verified Greenhouse (`content`), Lever (`descriptionPlain`, `lists[]`, `additionalPlain`), and Ashby (`descriptionPlain` / `descriptionHtml`) API fields.
- [ ] 1.5 Add/update `/api/jobs` endpoints in `job_feed.py` (`GET /api/jobs` with validated `track`, `status`, and `limit` filters ordered `first_seen DESC`; `GET /api/jobs/description?key=...`; `PATCH /api/jobs?key=...` validating `status` and `0–100` `match_score`) and register `job_feed.router` in `app.py`.
- [ ] 1.6 Add mocked tests in `tests/test_job_feed.py` covering Greenhouse/Lever/Ashby list parsing and plain-text descriptions (including Ashby URL-based keys containing `/`), 6-column `jobs.db` migration without data loss, track classification and precedence, legacy flat `titles` fallback, one-bad-board resilience, duplicate preservation, webhook notify-before-commit retry behavior, filters, and status/score updates; run tests and verify all pass. (Pause after Step 1 for user review.)

## 2. Resumes (`app.py`)

- [ ] 2.1 Add `GET /api/resumes/{track}` in `app.py` with an explicit allowlist (`engineering` → `resumes/engineering.docx`, `product` → `resumes/product.docx`), reusing `extract_text_from_upload()` and returning `{ track, filename, text, chars }`, `400` for invalid track or empty text, and `404` when the file is missing.
- [ ] 2.2 Add mocked/temp-file tests in `tests/test_job_feed.py` creating temporary `.docx` files (including table content) for both tracks plus missing-file, empty-file, and invalid-track cases; run tests and verify all pass. (Pause after Step 2 for user review.)

## 3. UI (`static/index.html`)

- [ ] 3.1 Add **Analyzer** and **Job Feed** tabs in `static/index.html` while keeping all existing Analyzer controls, model selector (`gemini-3.5-flash-lite` default / `gemini-2.5-pro` optional), live NDJSON stream progress with 503 auto-retry countdown, results dashboard, and exports intact with no new framework.
- [ ] 3.2 Build the **Job Feed** tab UI listing jobs newest first with `track` and `status` filter controls, **Refresh now** button (reporting new count and per-board errors), validated `http://`/`https://` external posting links, inline status dropdown calling `PATCH /api/jobs?key=...`, saved `match_score` badge, and HTML escaping (`escapeHtml()`) for all job-board text and error messages.
- [ ] 3.3 Extract `runAnalysis(jobContext = null)` from the existing submit handler and wire **Score this job** to fetch `GET /api/jobs/description?key=...` and `GET /api/resumes/{track}` (handling missing track resume or null legacy `track` cleanly without calling Gemini), switch to **Analyzer**, run the stream only on explicit click, and persist `overall_match_score` via `PATCH /api/jobs?key=...` on `result`.
- [ ] 3.4 Validate inline JavaScript in `static/index.html` with `node --check` and confirm XSS escaping and URL scheme validation cover every job-feed render path (plus run a quick sanity check that the existing Analyzer DOM IDs are preserved). (Pause after Step 3 for user review.)

## 4. Scheduling & Documentation (`run_feed.bat`, `run_feed.sh`, `README.md`)

- [ ] 4.1 Add `run_feed.bat` (Windows) and `run_feed.sh` (macOS/Linux) that resolve the project directory, use `.venv`, and execute `python job_feed.py`; verify script syntax and paths.
- [ ] 4.2 Update `README.md` to document `job_feed.json` / `job_feed.example.json`, `resumes/engineering.docx` and `resumes/product.docx`, all new `/api/jobs` and `/api/resumes/{track}` endpoints, the Lever US endpoint note, and step-by-step Windows Task Scheduler and `cron` setup using `run_feed.bat` and `run_feed.sh`.
- [ ] 4.3 Run the full mocked test suite (`python -m unittest discover -s tests -v`), verify `git status` excludes `resumes/`, `jobs.db`, `job_feed.json`, and `.env`, and report anything that could not be verified live (live ATS endpoints, Slack webhook delivery, Task Scheduler/cron execution, and Gemini API scoring).

## Workflow follow-up

- Archive the change (`openspec-archive-change`) once implementation and review are complete.
