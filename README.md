# Resume Matcher & In-Flight AI Analyzer

A lightweight local web application that analyzes a resume against a target job description using Google's Gemini API, streams the AI response live, displays a structured match dashboard, and exports an editable tailored resume as **DOCX**, **PDF**, or **Google Docs–ready HTML**.

## Features

- **Resume Upload & Text Extraction:** Upload `.pdf`, `.docx` (including table content), `.txt`, or `.md` files, or paste resume text directly.
- **In-Flight Streaming AI Analysis:** Streams live NDJSON events from the Gemini API (`google-genai` SDK) with a real-time stream log in the UI.
- **Structured Fit Dashboard:**
  - Overall match score ring and breakdown (**Required Qualifications**, **Keywords & ATS**, **Leadership & Scope**)
  - Executive summary verdict
  - Requirement match matrix (`Strong Match`, `Partial Match`, `Gap`) with evidence
  - Strengths, matched keywords, missing keywords, and prioritized gaps & fixes
- **Editable Tailored Resume & Multi-Format Export:** Edit the generated Markdown resume before exporting to:
  - **DOCX** (`.docx`) via `python-docx`
  - **PDF** (`.pdf`) via `reportlab`
  - **Google Docs–ready HTML** (`_GDoc.html`) designed to preserve headings, dividers, and bullets when opened in Google Docs
- **Integrated Job Feed (Greenhouse, Lever, Ashby):**
  - Pulls matching roles from public ATS boards into a local SQLite database (`jobs.db`) with non-destructive schema migration (`track`, `status`, `match_score`).
  - Classifies roles into `engineering` or `product` (`engineering` takes precedence if a title matches both lists) and isolates per-board errors so one failing board never stops a refresh.
  - Fetches full plain-text job descriptions on demand and loads track-specific resumes from `resumes/engineering.docx` and `resumes/product.docx`.
  - **Score this job** triggers Gemini scoring **only when clicked** (never automatically during refreshes) and saves the resulting score back to the job row.

## Project Structure

```text
resume_analyzer_app/
├── app.py                   # FastAPI backend, file parsing, Gemini streaming, exporters, resumes
├── job_feed.py              # ATS board ingestion, SQLite persistence/migration, /api/jobs router
├── job_feed.example.json    # Safe template for local job_feed.json config
├── static/
│   └── index.html           # Single-page frontend (Analyzer + Job Feed tabs, Tailwind CDN)
├── tests/
│   └── test_job_feed.py     # Mocked unit, API, migration, resume, and UI sanity tests
├── requirements.txt         # Python dependencies
├── start.bat / start.sh     # Web server launch scripts
├── run_feed.bat / run_feed.sh # Standalone scheduled job feed scripts
└── .gitignore
```

## Prerequisites

- **Python 3** (the existing local `.venv` uses Python 3.14)
- **Gemini API key** — either configured in a local `.env` file or pasted into the UI settings bar per browser session
- Internet access for Gemini API calls and Tailwind CSS (loaded via CDN in `static/index.html`)

## Configuration

Create a `.env` file in the project root (already ignored by `.gitignore`):

```env
GEMINI_API_KEY=your_api_key_here
GEMINI_MODEL=gemini-3.5-flash-lite
```

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `GEMINI_API_KEY` | No* | — | Gemini API key loaded by the backend. *Required unless supplied in the UI.* |
| `GEMINI_MODEL` | No | `gemini-3.5-flash-lite` | Default Gemini model (`gemini-3.5-flash-lite` or optional `gemini-2.5-pro` in the UI selector). |
| `ALERT_WEBHOOK_URL` | No | — | Optional Slack incoming webhook URL used by `job_feed.py` to notify on new matches. |

### Job Feed Configuration (`job_feed.json`)

Copy [job_feed.example.json](job_feed.example.json) to `job_feed.json` (gitignored) and add your target boards:

```json
{
  "companies": [
    { "ats": "greenhouse", "board": "replace-with-board-name" },
    { "ats": "lever", "board": "replace-with-site-name" },
    { "ats": "ashby", "board": "replace-with-board-name" }
  ],
  "tracks": {
    "engineering": ["senior engineering manager", "senior manager, engineering"],
    "product": ["senior product manager", "technical product manager"]
  },
  "locations": []
}
```

- Supported `ats` values: `greenhouse`, `lever`, `ashby`.
- Leave `locations` as `[]` to match all locations, or list substrings (e.g., `["remote", "san francisco"]`).
- If a title matches both `engineering` and `product`, **`engineering`** takes precedence.
- A legacy flat `"titles"` list is still accepted as a fallback when `"tracks"` is absent.
- **Note on Lever:** The current implementation queries the US endpoint (`https://api.lever.co`). EU Lever boards (`https://api.eu.lever.co`) are not yet configured.

### Track-Specific Resumes

Place your `.docx` resumes in the gitignored `resumes/` folder so **Score this job** can auto-load the matching resume:

- `resumes/engineering.docx` — used for jobs with `track = "engineering"`
- `resumes/product.docx` — used for jobs with `track = "product"`

## Running the App

### Windows

```bat
start.bat
```

This creates/activates `.venv`, installs dependencies from `requirements.txt`, opens `http://127.0.0.1:8000`, and starts Uvicorn with `--reload`.

### macOS / Linux

```bash
chmod +x start.sh
./start.sh
```

Then open `http://127.0.0.1:8000` in your browser.

### Manual Setup

```bash
python -m venv .venv
# Activate .venv, then:
pip install -r requirements.txt
uvicorn app:app --host 127.0.0.1 --port 8000 --reload
```

## API Endpoints

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/` | Serves the frontend (`static/index.html`). |
| `GET` | `/api/health` | Returns backend status, `has_env_key`, `default_model`, and `genai_available`. |
| `POST` | `/api/extract-resume` | Accepts a multipart file upload (`.pdf`, `.docx`, `.txt`, `.md`) and returns `{ filename, text, chars }`. |
| `POST` | `/api/analyze-stream` | Accepts `{ resume_text, job_description, api_key?, model? }` and streams NDJSON events (`status`, `chunk`, `result`, `error`). |
| `POST` | `/api/export/docx` | Accepts `{ filename_base, resume_markdown }` and returns a `.docx` download. |
| `POST` | `/api/export/pdf` | Accepts `{ filename_base, resume_markdown }` and returns a `.pdf` download. |
| `POST` | `/api/export/gdoc` | Accepts `{ filename_base, resume_markdown }` and returns a `_GDoc.html` download. |
| `GET` | `/api/jobs` | Lists stored jobs newest first (`first_seen DESC`). Optional query params: `track`, `status`, `limit`. |
| `POST` | `/api/jobs/refresh` | Refreshes all configured ATS boards in `job_feed.json`, isolates per-board errors, optionally notifies Slack before commit, and returns `{ new, errors }`. |
| `GET` | `/api/jobs/description?key=<job_key>` | Fetches the full plain-text description from Greenhouse, Lever, or Ashby for one stored job. |
| `PATCH` | `/api/jobs?key=<job_key>` | Updates a stored job's `status` (`new`, `shortlisted`, `applied`, `interview`, `rejected`, `skipped`) and/or `match_score` (`0`–`100`). |
| `GET` | `/api/resumes/{track}` | Loads and extracts text from `resumes/engineering.docx` or `resumes/product.docx`. |

## Scheduling the Job Feed

Both scripts resolve the repository directory automatically, use `.venv`, and run `python job_feed.py` (which optionally loads `.env` so `ALERT_WEBHOOK_URL` works unattended).

### Windows Task Scheduler (`run_feed.bat`)

1. Open **Task Scheduler** → **Create Task…**.
2. **General:** Name it e.g. `Resume Analyzer Job Feed`.
3. **Triggers:** Click **New…** → choose **Daily** (or repeat every e.g. 2–4 hours under *Advanced settings → Repeat task every*).
4. **Actions:** Click **New…** → **Start a program**:
   - **Program/script:** `C:\Jesline\Projects\resume_analyzer_app\run_feed.bat`
   - **Start in:** `C:\Jesline\Projects\resume_analyzer_app`
5. Click **OK** to save. Right-click the task and choose **Run** once to verify it updates `jobs.db` without errors.

### macOS / Linux (`cron` + `run_feed.sh`)

Make the script executable once:

```bash
chmod +x /path/to/resume_analyzer_app/run_feed.sh
```

Then edit your crontab (`crontab -e`) and add a schedule (example: every 2 hours):

```cron
0 */2 * * * /path/to/resume_analyzer_app/run_feed.sh >> /path/to/resume_analyzer_app/job_feed.log 2>&1
```

## Running Tests

```bash
python -m unittest discover -s tests -v
```

*(Uses `.venv` Python; all external ATS, Slack, and Gemini behavior is mocked — no live API keys required.)*

## Usage Notes

- **Google Docs Export:** Upload the downloaded `*_GDoc.html` file to Google Drive, right-click it, and select **Open with → Google Docs** to keep headings, borders, and bullets intact.
- **Export Markdown Subset:** The DOCX, PDF, and HTML generators handle `#`, `##`, `###` headings, `- ` / `* ` bullets, `**bold**` inline formatting, and centered contact lines (lines containing both `|` and `@`).
- **Local Development Defaults:** CORS is configured with `allow_origins=["*"]` for local use. Avoid exposing this server publicly without tightening CORS and security settings.
