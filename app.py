import io
import json
import os
import re
import time
from typing import List, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# File parsing
from pypdf import PdfReader
import docx as python_docx
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

# PDF generation
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, HRFlowable

# Google GenAI SDK (latest official SDK)
try:
    from google import genai
    from google.genai import errors as genai_errors
    from google.genai import types
    GENAI_AVAILABLE = True
except ImportError:
    genai_errors = None
    GENAI_AVAILABLE = False

import job_feed

DEFAULT_MAX_RETRIES = 3
RETRY_DELAY_SECONDS = 15

load_dotenv()

app = FastAPI(title="Resume Matcher & In-Flight AI Analyzer", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(job_feed.router)

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
RESUMES_DIR = os.path.join(os.path.dirname(__file__), "resumes")
TRACK_RESUMES = {
    "engineering": "engineering.docx",
    "product": "product.docx",
}
os.makedirs(STATIC_DIR, exist_ok=True)


# ---------------------------------------------------------------------------
# Helpers: Text extraction from uploaded resume
# ---------------------------------------------------------------------------
def extract_text_from_upload(filename: str, raw_bytes: bytes) -> str:
    lower = filename.lower()
    if lower.endswith(".pdf"):
        reader = PdfReader(io.BytesIO(raw_bytes))
        pages = [p.extract_text() or "" for p in reader.pages]
        return "\n".join(pages).strip()
    if lower.endswith(".docx"):
        d = python_docx.Document(io.BytesIO(raw_bytes))
        parts = [p.text for p in d.paragraphs if p.text.strip()]
        for table in d.tables:
            for row in table.rows:
                row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                if row_text:
                    parts.append(row_text)
        return "\n".join(parts).strip()
    if lower.endswith((".txt", ".md")):
        return raw_bytes.decode("utf-8", errors="replace").strip()
    raise HTTPException(status_code=400, detail="Unsupported file type. Upload a .pdf, .docx, .txt, or .md file.")


# ---------------------------------------------------------------------------
# Helpers: Gemini AI Client
# ---------------------------------------------------------------------------
def get_gemini_client(api_key_override: Optional[str] = None):
    if not GENAI_AVAILABLE:
        raise HTTPException(status_code=500, detail="google-genai package is not installed. Run: pip install google-genai")
    api_key = (api_key_override or os.getenv("GEMINI_API_KEY", "")).strip()
    if not api_key:
        raise HTTPException(
            status_code=400,
            detail="Missing Gemini API key. Paste it in the UI Settings box or set GEMINI_API_KEY in .env."
        )
    return genai.Client(api_key=api_key)


def _is_503_error(exc: Exception) -> bool:
    """Returns True when an exception represents a Gemini HTTP 503 / UNAVAILABLE error."""
    if GENAI_AVAILABLE and genai_errors is not None and isinstance(exc, genai_errors.APIError):
        if getattr(exc, "code", None) == 503:
            return True
        if str(getattr(exc, "status", "") or "").upper() == "UNAVAILABLE":
            return True
    msg = str(exc).upper()
    return bool(re.search(r"\b503\b", msg)) or "UNAVAILABLE" in msg


def _error_summary(exc: Exception) -> str:
    if GENAI_AVAILABLE and genai_errors is not None and isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        status = getattr(exc, "status", None)
        message = getattr(exc, "message", None)
        header = " ".join(str(x) for x in (code, status) if x).strip()
        if header and message:
            return f"{header}: {message}"
        return header or str(message or exc)
    return str(exc)


# ---------------------------------------------------------------------------
# API Models
# ---------------------------------------------------------------------------
class AnalyzeRequest(BaseModel):
    resume_text: str
    job_description: str
    api_key: Optional[str] = None
    model: Optional[str] = None
    max_retries: Optional[int] = None
    retry_delay_seconds: Optional[int] = None


class ExportRequest(BaseModel):
    filename_base: str = "Tailored_Resume"
    resume_markdown: str


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.get("/")
def serve_index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "has_env_key": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        "default_model": os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        "genai_available": GENAI_AVAILABLE,
    }


@app.post("/api/extract-resume")
async def extract_resume(file: UploadFile = File(...)):
    raw = await file.read()
    text = extract_text_from_upload(file.filename or "resume.txt", raw)
    if not text:
        raise HTTPException(status_code=400, detail="Could not extract readable text from the uploaded file.")
    return {"filename": file.filename, "text": text, "chars": len(text)}


@app.get("/api/resumes/{track}")
def get_track_resume(track: str):
    """Loads the configured .docx resume for the given track (engineering or product)."""
    filename = TRACK_RESUMES.get(track)
    if filename is None:
        allowed = ", ".join(TRACK_RESUMES.keys())
        raise HTTPException(status_code=400, detail=f"Unsupported track '{track}'. Must be one of: {allowed}.")
    resume_path = os.path.join(RESUMES_DIR, filename)
    if not os.path.isfile(resume_path):
        raise HTTPException(
            status_code=404,
            detail=f"Resume file not found for track '{track}': resumes/{filename}.",
        )
    with open(resume_path, "rb") as fh:
        raw_bytes = fh.read()
    text = extract_text_from_upload(filename, raw_bytes)
    if not text:
        raise HTTPException(
            status_code=400,
            detail=f"Could not extract readable text from resumes/{filename}.",
        )
    return {"track": track, "filename": filename, "text": text, "chars": len(text)}


@app.post("/api/analyze-stream")
def analyze_stream(req: AnalyzeRequest):
    """Streams live in-flight AI analysis events (NDJSON) + final structured result."""
    if not req.resume_text.strip() or not req.job_description.strip():
        raise HTTPException(status_code=400, detail="Both resume text and job description are required.")

    client = get_gemini_client(req.api_key)
    model_name = (req.model or os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")).strip()

    prompt = f"""You are an expert ATS & Executive Resume Strategist following the Resume Rebuilder framework.
Analyze the candidate's RESUME against the TARGET JOB DESCRIPTION carefully.
Do NOT invent fictitious experience, metrics, or qualifications. Preserve the candidate's authentic voice.

Return ONLY valid JSON with this exact schema (no markdown fences, no extra commentary):
{{
  "overall_match_score": 0,
  "score_breakdown": {{
    "required_qualifications": 0,
    "keywords_and_ats": 0,
    "leadership_and_scope": 0
  }},
  "summary_verdict": "2-3 sentence executive review of fit and positioning.",
  "requirement_matrix": [
    {{
      "requirement": "Short summary of JD requirement",
      "status": "Strong Match | Partial Match | Gap",
      "score": 0,
      "evidence": "Brief evidence from resume or what is missing"
    }}
  ],
  "strengths": ["Bullet 1", "Bullet 2"],
  "gaps_and_fixes": [
    {{
      "gap": "Missing keyword or skill gap",
      "priority": "High | Medium | Low",
      "recommendation": "Actionable truthful fix to close the gap"
    }}
  ],
  "matched_keywords": ["kw1", "kw2"],
  "missing_keywords": ["kw3", "kw4"],
  "tailored_resume_markdown": "Complete, clean, ATS-friendly Markdown resume using # Name, subtitle line, contact line, ## Professional Summary, ## Professional Experience (### Company | Location, **Title | Dates**, and - bullets), ## Core Competencies & Technical Skills, ## Education & Certifications. Use Action Verb + Context/Tools + Quantified Outcome."
}}

TARGET JOB DESCRIPTION:
{req.job_description}

CANDIDATE RESUME:
{req.resume_text}
"""

    max_retries = DEFAULT_MAX_RETRIES if req.max_retries is None else max(0, min(10, req.max_retries))
    retry_delay = RETRY_DELAY_SECONDS if req.retry_delay_seconds is None else max(1, min(60, req.retry_delay_seconds))
    max_attempts = max_retries + 1

    def event_generator():
        for attempt in range(1, max_attempts + 1):
            accumulated = []
            total_chars = 0
            received_first_chunk = False

            if attempt > 1:
                yield json.dumps({
                    "type": "reset",
                    "attempt": attempt,
                    "max_attempts": max_attempts,
                    "message": f"Starting retry attempt {attempt} of {max_attempts} to build the complete output...",
                }) + "\n"

            yield json.dumps({
                "type": "status",
                "phase": "connecting",
                "attempt": attempt,
                "max_attempts": max_attempts,
                "message": (
                    f"Connected to {model_name}. Starting in-flight analysis (attempt {attempt}/{max_attempts})..."
                    if attempt == 1
                    else f"Reconnecting to {model_name} (attempt {attempt}/{max_attempts})..."
                ),
            }) + "\n"

            try:
                response_stream = client.models.generate_content_stream(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        temperature=0.25,
                        response_mime_type="application/json",
                    ),
                )
                for chunk in response_stream:
                    text = getattr(chunk, "text", None) or ""
                    if text:
                        if not received_first_chunk:
                            received_first_chunk = True
                            yield json.dumps({
                                "type": "status",
                                "phase": "streaming",
                                "attempt": attempt,
                                "max_attempts": max_attempts,
                                "message": f"Receiving live output from {model_name} (attempt {attempt}/{max_attempts})...",
                            }) + "\n"
                        accumulated.append(text)
                        total_chars += len(text)
                        yield json.dumps({
                            "type": "chunk",
                            "delta": text,
                            "attempt": attempt,
                            "max_attempts": max_attempts,
                            "chars": total_chars,
                        }) + "\n"

                full_text = "".join(accumulated).strip()
                if not full_text:
                    raise ValueError("AI returned an empty response.")

                yield json.dumps({
                    "type": "status",
                    "phase": "parsing",
                    "attempt": attempt,
                    "max_attempts": max_attempts,
                    "chars": total_chars,
                    "message": f"Validating structured JSON ({total_chars:,} characters)...",
                }) + "\n"

                # Strip accidental code fences if any
                if full_text.startswith("```"):
                    full_text = re.sub(r"^```(?:json)?\s*", "", full_text)
                    full_text = re.sub(r"\s*```$", "", full_text)

                parsed = json.loads(full_text)
                yield json.dumps({
                    "type": "result",
                    "data": parsed,
                    "attempt": attempt,
                    "max_attempts": max_attempts,
                    "total_chars": total_chars,
                }) + "\n"
                return
            except json.JSONDecodeError as e:
                yield json.dumps({
                    "type": "error",
                    "attempt": attempt,
                    "max_attempts": max_attempts,
                    "message": f"AI returned invalid JSON: {str(e)}",
                    "raw": "".join(accumulated)[:2000],
                }) + "\n"
                return
            except Exception as e:
                if _is_503_error(e):
                    reason = _error_summary(e)
                    if attempt < max_attempts:
                        dropped_note = (
                            f" Discarded {total_chars:,} partial characters so the next attempt builds a complete result."
                            if total_chars > 0
                            else ""
                        )
                        yield json.dumps({
                            "type": "status",
                            "phase": "retrying",
                            "attempt": attempt,
                            "max_attempts": max_attempts,
                            "dropped_chars": total_chars,
                            "message": f"Gemini returned 503 ({reason}). Retrying in {retry_delay}s...{dropped_note}",
                        }) + "\n"
                        for remaining in range(retry_delay, 0, -1):
                            yield json.dumps({
                                "type": "retry_wait",
                                "attempt": attempt,
                                "next_attempt": attempt + 1,
                                "max_attempts": max_attempts,
                                "remaining": remaining,
                                "total_delay": retry_delay,
                                "dropped_chars": total_chars,
                                "reason": reason,
                                "message": f"503 received — retrying attempt {attempt + 1}/{max_attempts} in {remaining}s...",
                            }) + "\n"
                            time.sleep(1)
                        continue
                    yield json.dumps({
                        "type": "error",
                        "status_code": 503,
                        "attempt": attempt,
                        "max_attempts": max_attempts,
                        "message": f"Gemini returned 503 on all {max_attempts} attempts ({reason}). Please try again shortly or switch models.",
                    }) + "\n"
                    return

                yield json.dumps({
                    "type": "error",
                    "status_code": getattr(e, "code", None) if (GENAI_AVAILABLE and genai_errors is not None and isinstance(e, genai_errors.APIError)) else None,
                    "attempt": attempt,
                    "max_attempts": max_attempts,
                    "message": _error_summary(e),
                }) + "\n"
                return

    return StreamingResponse(
        event_generator(),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------------------------------------------------------
# Export Generators: DOCX, PDF, and Google Docs-ready (.docx / .html)
# ---------------------------------------------------------------------------
def _safe_filename(name: str, ext: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_-]+", "_", name.strip()).strip("_") or "Tailored_Resume"
    return f"{clean}.{ext}"


def build_docx_bytes(markdown_text: str) -> bytes:
    doc = python_docx.Document()
    for section in doc.sections:
        section.top_margin = Inches(0.5)
        section.bottom_margin = Inches(0.5)
        section.left_margin = Inches(0.6)
        section.right_margin = Inches(0.6)

    navy = RGBColor(31, 78, 121)
    dark = RGBColor(40, 40, 40)
    muted = RGBColor(95, 95, 95)

    def add_bottom_border(p):
        pPr = p._p.get_or_add_pPr()
        pBdr = parse_xml(
            f'<w:pBdr {nsdecls("w")}>'
            f'  <w:bottom w:val="single" w:sz="8" w:space="2" w:color="1F4E79"/>'
            f'</w:pBdr>'
        )
        pPr.append(pBdr)

    def add_inline_formatted(paragraph, text, base_size=9.5, base_color=dark):
        # Support **bold** segments
        tokens = re.split(r"(\*\*.*?\*\*)", text)
        for tok in tokens:
            if not tok:
                continue
            if tok.startswith("**") and tok.endswith("**"):
                r = paragraph.add_run(tok[2:-2])
                r.bold = True
            else:
                r = paragraph.add_run(tok)
            r.font.name = "Calibri"
            r.font.size = Pt(base_size)
            r.font.color.rgb = base_color

    lines = markdown_text.splitlines()
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("# "):
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(2)
            r = p.add_run(line[2:].strip())
            r.bold = True
            r.font.name = "Calibri"
            r.font.size = Pt(18)
            r.font.color.rgb = navy
        elif line.startswith("## "):
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(9)
            p.paragraph_format.space_after = Pt(3)
            p.paragraph_format.keep_with_next = True
            r = p.add_run(line[3:].strip().upper())
            r.bold = True
            r.font.name = "Calibri"
            r.font.size = Pt(10.5)
            r.font.color.rgb = navy
            add_bottom_border(p)
        elif line.startswith("### "):
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(5)
            p.paragraph_format.space_after = Pt(1)
            p.paragraph_format.keep_with_next = True
            r = p.add_run(line[4:].strip())
            r.bold = True
            r.font.name = "Calibri"
            r.font.size = Pt(10)
            r.font.color.rgb = dark
        elif line.startswith(("- ", "* ")):
            p = doc.add_paragraph(style="List Bullet")
            p.paragraph_format.left_indent = Inches(0.22)
            p.paragraph_format.first_line_indent = Inches(-0.14)
            p.paragraph_format.space_before = Pt(0.5)
            p.paragraph_format.space_after = Pt(1.5)
            p.paragraph_format.line_spacing = 1.08
            add_inline_formatted(p, line[2:].strip(), base_size=9.2, base_color=dark)
        else:
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(0.5)
            p.paragraph_format.space_after = Pt(2)
            if "|" in line and "@" in line:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                add_inline_formatted(p, line, base_size=9.0, base_color=muted)
            else:
                add_inline_formatted(p, line, base_size=9.2, base_color=dark)

    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf.read()


def build_pdf_bytes(markdown_text: str) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=letter,
        topMargin=0.48 * 72,
        bottomMargin=0.48 * 72,
        leftMargin=0.55 * 72,
        rightMargin=0.55 * 72,
    )
    styles = getSampleStyleSheet()
    navy = colors.HexColor("#1F4E79")
    dark = colors.HexColor("#282828")
    muted = colors.HexColor("#5A5A5A")

    s_name = ParagraphStyle("Name", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=17, textColor=navy, alignment=1, spaceAfter=3)
    s_h2 = ParagraphStyle("H2", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=10.5, textColor=navy, spaceBefore=9, spaceAfter=2)
    s_h3 = ParagraphStyle("H3", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=9.5, textColor=dark, spaceBefore=5, spaceAfter=1)
    s_body = ParagraphStyle("Body", parent=styles["Normal"], fontName="Helvetica", fontSize=8.8, textColor=dark, leading=11.5, spaceAfter=2)
    s_center = ParagraphStyle("Center", parent=s_body, alignment=1, textColor=muted, fontSize=8.5)
    s_bullet = ParagraphStyle("Bullet", parent=s_body, leftIndent=14, firstLineIndent=-8, spaceAfter=1.8)

    def md_inline_to_xml(text: str) -> str:
        safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return re.sub(r"\*\*(.*?)\*\*", r"<b>\1</b>", safe)

    story = []
    for raw_line in markdown_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("# "):
            story.append(Paragraph(md_inline_to_xml(line[2:].strip()), s_name))
        elif line.startswith("## "):
            story.append(Paragraph(md_inline_to_xml(line[3:].strip().upper()), s_h2))
            story.append(HRFlowable(width="100%", thickness=0.8, color=navy, spaceAfter=3))
        elif line.startswith("### "):
            story.append(Paragraph(md_inline_to_xml(line[4:].strip()), s_h3))
        elif line.startswith(("- ", "* ")):
            story.append(Paragraph("• " + md_inline_to_xml(line[2:].strip()), s_bullet))
        else:
            style = s_center if ("|" in line and "@" in line) else s_body
            story.append(Paragraph(md_inline_to_xml(line), style))

    doc.build(story)
    buf.seek(0)
    return buf.read()


def build_gdoc_html_bytes(markdown_text: str) -> bytes:
    """Clean semantic HTML that imports directly into Google Docs with formatting intact."""
    html_parts = [
        "<!DOCTYPE html><html><head><meta charset='utf-8'>",
        "<style>",
        "body{font-family:Calibri,Arial,sans-serif;font-size:10pt;color:#282828;max-width:780px;margin:24px auto;line-height:1.35;}",
        "h1{color:#1F4E79;text-align:center;font-size:18pt;margin:0 0 4px 0;}",
        "h2{color:#1F4E79;font-size:11pt;text-transform:uppercase;border-bottom:1.5px solid #1F4E79;padding-bottom:2px;margin:14px 0 6px 0;}",
        "h3{color:#282828;font-size:10pt;margin:8px 0 2px 0;}",
        "p{margin:2px 0 4px 0;}",
        "p.center{text-align:center;color:#5A5A5A;font-size:9.5pt;}",
        "ul{margin:2px 0 6px 18px;padding:0;}",
        "li{margin:2px 0;}",
        "</style></head><body>",
    ]
    in_list = False

    def inline(t: str) -> str:
        s = t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return re.sub(r"\*\*(.*?)\*\*", r"<strong>\1</strong>", s)

    for raw_line in markdown_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(("- ", "* ")):
            if not in_list:
                html_parts.append("<ul>")
                in_list = True
            html_parts.append(f"<li>{inline(line[2:].strip())}</li>")
            continue
        if in_list:
            html_parts.append("</ul>")
            in_list = False
        if line.startswith("# "):
            html_parts.append(f"<h1>{inline(line[2:].strip())}</h1>")
        elif line.startswith("## "):
            html_parts.append(f"<h2>{inline(line[3:].strip())}</h2>")
        elif line.startswith("### "):
            html_parts.append(f"<h3>{inline(line[4:].strip())}</h3>")
        elif "|" in line and "@" in line:
            html_parts.append(f"<p class='center'>{inline(line)}</p>")
        else:
            html_parts.append(f"<p>{inline(line)}</p>")

    if in_list:
        html_parts.append("</ul>")
    html_parts.append("</body></html>")
    return "\n".join(html_parts).encode("utf-8")


@app.post("/api/export/docx")
def export_docx(req: ExportRequest):
    data = build_docx_bytes(req.resume_markdown)
    fname = _safe_filename(req.filename_base, "docx")
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.post("/api/export/pdf")
def export_pdf(req: ExportRequest):
    data = build_pdf_bytes(req.resume_markdown)
    fname = _safe_filename(req.filename_base, "pdf")
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.post("/api/export/gdoc")
def export_gdoc(req: ExportRequest):
    """Exports a Google Docs-ready .html file (preserves headings, borders, and bullets in Google Drive)."""
    data = build_gdoc_html_bytes(req.resume_markdown)
    fname = _safe_filename(req.filename_base + "_GDoc", "html")
    return StreamingResponse(
        io.BytesIO(data),
        media_type="text/html; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
