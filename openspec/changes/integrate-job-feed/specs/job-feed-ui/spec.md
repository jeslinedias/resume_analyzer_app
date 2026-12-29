# Spec Delta

## Purpose

Adds a Job Feed tab to the existing single-page frontend so users can browse, filter, refresh, triage, and explicitly click to score discovered jobs using the existing Gemini streaming analyzer without introducing any frontend framework.

## ADDED Requirements

### Requirement: Tabbed navigation preserves existing Analyzer behavior
The frontend SHALL provide **Analyzer** and **Job Feed** tabs while preserving all existing Analyzer functionality (file upload, model selector defaulting to `gemini-3.5-flash-lite`, live NDJSON stream progress with 503 auto-retry countdown, results dashboard, and DOCX/PDF/Google Docs exports).

#### Scenario: Switching between tabs
- **WHEN** the user switches from **Analyzer** to **Job Feed** and back to **Analyzer**
- **THEN** existing inputs and analysis results in the **Analyzer** tab remain intact

### Requirement: Job Feed listing, filtering, and manual refresh
The **Job Feed** tab SHALL display stored jobs newest first with controls to filter by `track` (`All`, `engineering`, `product`) and `status` (`All`, `new`, `shortlisted`, `applied`, `interview`, `rejected`, `skipped`), a **Refresh now** button, external links to each posting, inline status dropdowns, and saved `match_score` indicators.

#### Scenario: Refresh now triggers board ingestion
- **WHEN** the user clicks **Refresh now**
- **THEN** the UI calls `POST /api/jobs/refresh`, displays the count of newly discovered jobs and any per-board errors, and reloads the job list

#### Scenario: Filtering jobs
- **WHEN** the user changes the track or status filter
- **THEN** the UI fetches `GET /api/jobs` with the selected filter parameters and updates the displayed list

#### Scenario: Updating job status inline
- **WHEN** the user selects a new status from a job row's dropdown
- **THEN** the UI sends `PATCH /api/jobs?key=...` with the new status and reflects the saved value

### Requirement: Explicit click-to-score integration with no automatic scoring
The system SHALL trigger Gemini analysis for a job posting ONLY when the user clicks **Score this job**, never automatically during refresh or page load.

#### Scenario: Scoring a job end-to-end
- **WHEN** the user clicks **Score this job** on a job row
- **THEN** the UI fetches the job's plain-text description (`GET /api/jobs/description?key=...`) and matching track resume (`GET /api/resumes/{track}`), populates the **Analyzer** tab inputs, switches to the **Analyzer** tab, runs the existing `/api/analyze-stream` flow, and saves `overall_match_score` back to the job via `PATCH /api/jobs?key=...` when the `result` event completes

#### Scenario: Missing track resume when scoring
- **WHEN** the user clicks **Score this job** and the matching track resume file is missing
- **THEN** the UI displays a clear error message, does not call `/api/analyze-stream`, and leaves the job's saved score unchanged

### Requirement: Safe rendering of untrusted job-board content
The frontend SHALL HTML-escape all text originating from external job boards (title, company, location, error messages, and attributes) and restrict rendered posting links to `http://` or `https://` URLs.

#### Scenario: Malicious HTML in job title or location
- **WHEN** a job row contains `<script>alert(1)</script>` or HTML markup in its title, company, or location
- **THEN** it is rendered as literal text and never executed or interpreted as HTML

#### Scenario: Non-HTTP posting URL
- **WHEN** a job row's `url` uses a non-HTTP scheme such as `javascript:`
- **THEN** the UI does not render it as a clickable link
