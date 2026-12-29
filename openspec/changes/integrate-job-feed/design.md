# Design

## Context

The repository is a single-process FastAPI app (`app.py`) serving a single-page vanilla JS + Tailwind CDN frontend (`static/index.html`). The user added standalone `job_feed.py` (defining an `APIRouter(prefix="/api/jobs")`, SQLite persistence in `jobs.db`, and Slack webhook alerting via `ALERT_WEBHOOK_URL`) and `job_feed.json`. See `proposal.md` for motivation and `specs/` for behavioral requirements.

## Goals / Non-Goals

**Goals:**
- Integrate `job_feed.py` cleanly into `app.py` with zero new dependencies and no frontend framework.
- Keep `job_feed.py` runnable standalone (`python job_feed.py`) for scheduled execution via `run_feed.bat` / `run_feed.sh`.
- Fetch accurate full plain-text descriptions using verified Greenhouse, Lever, and Ashby public API schemas.
- Migrate existing `jobs.db` rows safely without data loss.
- Keep Gemini API spend strictly user-initiated (**Score this job** click only).

**Non-Goals:**
- Automatic/background scoring of newly discovered jobs.
- Adding a frontend build step, ORM, migration library (e.g., Alembic), or HTML parsing package (e.g., BeautifulSoup).
- Changing the Gemini retry protocol or DOCX/PDF/Google Docs exporters.

## Decisions

### 1. Query-parameter `?key=` for single-job endpoints
- **Choice:** Use `GET /api/jobs/description?key=<job_key>` and `PATCH /api/jobs?key=<job_key>` instead of `/api/jobs/{job_key}/description`.
- **Rationale:** `job_feed.py` constructs Ashby keys as `ashby:{board}:{j.get("id") or j["jobUrl"]}`. When `id` is absent, `jobUrl` contains `/` and `:`, which breaks single-segment path parameters across Starlette/Uvicorn/proxies even when URL-encoded. Query parameters handle arbitrary keys reliably.
- **Alternative considered:** Adding a surrogate integer `id` column. Rejected to keep existing `key TEXT PRIMARY KEY` compatibility clean across `jobs.db` migrations and standalone refreshes.

### 2. Vendor description extraction via stdlib `html.parser`
- **Choice:** Implement a compact `_HTMLToTextParser(HTMLParser)` helper in `job_feed.py` that inserts newlines on block/list tags (`p`, `br`, `li`, `div`, `h1`–`h6`, `tr`), prefixes list items with `- `, skips `script`/`style`, and collapses excessive blank lines.
- **Vendor endpoints & fields (verified from official docs):**
  - **Greenhouse:** `GET https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}` → `html.unescape(data.get("content") or "")` → `_HTMLToTextParser`.
  - **Lever:** `GET https://api.lever.co/v0/postings/{board}/{job_id}?mode=json` → `descriptionPlain` (fallback: `openingPlain` + `descriptionBodyPlain`), then each item in `lists` as `{text}\n{html_to_text(content)}`, then `additionalPlain`.
  - **Ashby:** `GET https://api.ashbyhq.com/posting-api/job-board/{board}` → locate matching posting in `data["jobs"]` by `str(j.get("id") or "") == job_id` or `j.get("jobUrl") == job_id` → `descriptionPlain` (fallback: `html_to_text(descriptionHtml)`).
- **Alternative considered:** Adding `beautifulsoup4` / `lxml`. Rejected to keep `requirements.txt` unchanged.

### 3. Idempotent SQLite migration in `connect()`
- **Choice:** Run `PRAGMA table_info(jobs)` in `connect()` and execute `ALTER TABLE jobs ADD COLUMN ...` only for missing columns (`track TEXT`, `status TEXT NOT NULL DEFAULT 'new'`, `match_score REAL`), then commit. Switch `refresh()` from positional `INSERT OR IGNORE INTO jobs VALUES (...)` to explicit column names.
- **Rationale:** Works identically on fresh databases, old 6-column databases, and already-migrated databases without external migration tools.

### 4. Track classification and config format
- **Choice:** Support `"tracks": { "engineering": [...], "product": [...] }` in `job_feed.json` with `engineering` checked before `product` when a title matches both lists. If `"tracks"` is absent, fall back to flat `"titles"` (matching with `track = None`).
- **Local migration:** Update the gitignored local `job_feed.json` to move the existing 4 title strings into `"tracks": { "engineering": ["senior engineering manager", "senior manager, engineering"], "product": ["senior product manager", "technical product manager"] }`.
- **Example file:** Commit `job_feed.example.json` using the new `"tracks"` structure and placeholder board name.

### 5. Track resume endpoint reuses `extract_text_from_upload()`
- **Choice:** Add `GET /api/resumes/{track}` in `app.py` with an explicit allowlist `{"engineering": "engineering.docx", "product": "product.docx"}`, reading bytes from `BASE / "resumes" / filename` and passing them to the existing `extract_text_from_upload(filename, raw_bytes)`.
- **Rationale:** Guarantees identical text extraction (paragraphs + tables) with uploaded files and eliminates path traversal risk via allowlist mapping.

### 6. Click-to-score reuses the existing Analyzer submission flow
- **Choice:** Extract the analysis run inside `static/index.html` into a reusable `async function runAnalysis(jobContext = null)`. Clicking **Run In-Flight AI Analysis** passes `null`; clicking **Score this job** fetches description + matching track resume, fills `#resumeText` and `#jdText`, switches to the **Analyzer** tab, and calls `runAnalysis({ key, company, title })`. When the `result` event arrives and `jobContext` is set, the UI sends `PATCH /api/jobs?key=...` with `{ match_score: score }` and refreshes the Job Feed state.
- **XSS safety:** Reuse and apply `escapeHtml()` to all job-board text (including error banners) and add a `safeHttpUrl(url)` check allowing only `http:` / `https:` URLs before rendering anchor tags.

### 7. Standalone `.env` loading
- **Choice:** Call `load_dotenv()` inside a `try/except ImportError` block near the top of `job_feed.py` (with `dotenv_path=BASE / ".env"` so it works regardless of working directory under Task Scheduler/cron).
- **Rationale:** Ensures `ALERT_WEBHOOK_URL` configured in `.env` works during scheduled runs while keeping `job_feed.py` resilient if imported without `python-dotenv`.

## Risks / Trade-offs

- **Ashby board payload size** → Ashby's public job-board API returns all postings on the board for description lookup. Fetching only when the user clicks **Score this job** keeps traffic rare and avoids background load.
- **Lever EU vs US instances** → Current `job_feed.py` targets `api.lever.co` (US). Document this limitation; EU boards (`api.eu.lever.co`) can be added later if needed.
- **Legacy `jobs.db` rows have `track = NULL`** → On **Score this job**, if a migrated row has no `track`, the UI prompts the user to select `engineering` or `product` (or defaults to manual resume input) rather than failing silently.
- **SQLite concurrent writes (web UI vs scheduled `job_feed.py`)** → Keep `sqlite3.connect(DB, timeout=10)` so brief locks during overlapping refreshes wait cleanly instead of failing immediately.
- **Local `job_feed.json` and `ALERT_WEBHOOK_URL` safety** → Add `resumes/`, `jobs.db`, and `job_feed.json` to `.gitignore` before running or committing anything that might create them.
