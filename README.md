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

## Project Structure

```text
resume_analyzer_app/
├── app.py              # FastAPI backend, file parsing, Gemini streaming, exporters
├── static/
│   └── index.html      # Single-page frontend (Tailwind CSS CDN + vanilla JS)
├── requirements.txt    # Python dependencies
├── start.bat           # Windows launch script (creates/uses .venv and opens browser)
├── start.sh            # macOS/Linux launch script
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

## Usage Notes

- **Google Docs Export:** Upload the downloaded `*_GDoc.html` file to Google Drive, right-click it, and select **Open with → Google Docs** to keep headings, borders, and bullets intact.
- **Export Markdown Subset:** The DOCX, PDF, and HTML generators handle `#`, `##`, `###` headings, `- ` / `* ` bullets, `**bold**` inline formatting, and centered contact lines (lines containing both `|` and `@`).
- **Local Development Defaults:** CORS is configured with `allow_origins=["*"]` for local use. Avoid exposing this server publicly without tightening CORS and security settings.
