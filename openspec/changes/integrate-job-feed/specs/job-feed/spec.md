# Spec Delta

## Purpose

Fetches job postings from public Greenhouse, Lever, and Ashby boards, stores and migrates them in SQLite with track, status, and match score metadata, retrieves full plain-text descriptions on demand, and supports filtered listing, updates, and standalone scheduled refreshes with optional Slack alerts.

## ADDED Requirements

### Requirement: Refresh ingests matching postings and isolates board failures
The system SHALL fetch postings from each configured board in `job_feed.json` (Greenhouse, Lever, Ashby), filter postings by configured title and location rules, persist new unique postings with status `new` and their classified `track`, and continue processing remaining boards if one board fails.

#### Scenario: Successful refresh across multiple boards
- **WHEN** a refresh runs with valid Greenhouse, Lever, and Ashby board configurations
- **THEN** matching postings from each board are stored once (deduplicated by board, ATS, and posting ID), and the response includes the newly added jobs and an empty `errors` list

#### Scenario: One board fails during refresh
- **WHEN** one configured job board returns an HTTP error, timeout, or invalid payload while another configured board succeeds
- **THEN** postings from the healthy board are still ingested, the failing board error is recorded in `errors`, and the refresh completes without crashing

#### Scenario: Duplicate posting across refreshes
- **WHEN** a refresh encounters a posting whose unique key already exists in SQLite
- **THEN** the existing row (including its `status`, `match_score`, and `first_seen`) is preserved unchanged and not reported as new

### Requirement: Track classification from per-track title lists
The system SHALL assign each ingested job a `track` of `"engineering"` or `"product"` based on title keyword lists configured under `tracks` in `job_feed.json`, with `engineering` taking precedence when a title matches both lists. If `tracks` is absent, the system SHALL fall back to flat `titles` for matching.

#### Scenario: Title matches engineering track
- **WHEN** a posting title contains a keyword listed under `tracks.engineering` and not `tracks.product`
- **THEN** the job is stored with `track = "engineering"`

#### Scenario: Title matches product track
- **WHEN** a posting title contains a keyword listed under `tracks.product` and not `tracks.engineering`
- **THEN** the job is stored with `track = "product"`

#### Scenario: Title matches both engineering and product lists
- **WHEN** a posting title contains keywords from both `tracks.engineering` and `tracks.product`
- **THEN** the job is stored with `track = "engineering"`

#### Scenario: Legacy flat titles configuration
- **WHEN** `job_feed.json` contains flat `titles` without a `tracks` object
- **THEN** matching continues using `titles` without failing

### Requirement: Non-destructive SQLite schema migration
The system SHALL ensure the `jobs` table contains `track`, `status`, and `match_score` columns, migrating an existing 6-column `jobs.db` in place without losing any existing rows.

#### Scenario: Upgrading an existing jobs database
- **WHEN** the backend or standalone script opens an existing `jobs.db` that only has `key`, `company`, `title`, `location`, `url`, and `first_seen`
- **THEN** the `track`, `status` (defaulting to `"new"`), and `match_score` columns are added and all pre-existing rows remain intact

#### Scenario: Re-opening an already migrated database
- **WHEN** the system connects to a `jobs.db` that already has `track`, `status`, and `match_score`
- **THEN** no error occurs and existing data is unchanged

### Requirement: Filtered listing of stored jobs
The system SHALL serve stored jobs ordered newest first (`first_seen DESC`) via `GET /api/jobs` with optional `track`, `status`, and `limit` query filters.

#### Scenario: Filter by track and status
- **WHEN** a client requests `GET /api/jobs?track=product&status=shortlisted`
- **THEN** only jobs matching both `track = "product"` and `status = "shortlisted"` are returned, ordered newest first

#### Scenario: Invalid filter value
- **WHEN** a client requests `GET /api/jobs` with an unsupported `track` or `status` value
- **THEN** the API responds with HTTP `400` and a descriptive error message

### Requirement: Fetch full plain-text job description on demand
The system SHALL expose `GET /api/jobs/description?key=<job_key>` to retrieve the full posting description as plain text (HTML stripped and entities unescaped) for Greenhouse, Lever, and Ashby using each vendor's official public API fields.

#### Scenario: Greenhouse posting description
- **WHEN** the stored job is from Greenhouse
- **THEN** the system queries `GET https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}`, unescapes the `content` HTML field, converts it to plain text, and returns `{ key, description }`

#### Scenario: Lever posting description
- **WHEN** the stored job is from Lever
- **THEN** the system queries `GET https://api.lever.co/v0/postings/{board}/{job_id}?mode=json`, combines `descriptionPlain` (or `openingPlain` and `descriptionBodyPlain` if absent), each `lists[]` heading and HTML-stripped `content`, and `additionalPlain`, and returns `{ key, description }`

#### Scenario: Ashby posting description
- **WHEN** the stored job is from Ashby (including keys whose posting ID is a `jobUrl` containing slashes)
- **THEN** the system queries `GET https://api.ashbyhq.com/posting-api/job-board/{board}`, locates the posting matching `id` or `jobUrl`, reads `descriptionPlain` (falling back to HTML-stripped `descriptionHtml`), and returns `{ key, description }`

#### Scenario: Missing job key or upstream failure
- **WHEN** the requested `key` is not in SQLite or the vendor posting cannot be retrieved
- **THEN** the API returns HTTP `404` for a missing job/posting or HTTP `502` for an upstream fetch failure

### Requirement: Update job status and match score
The system SHALL expose `PATCH /api/jobs?key=<job_key>` to update a stored job's `status` and/or `match_score`, validating allowed status values (`new`, `shortlisted`, `applied`, `interview`, `rejected`, `skipped`) and numeric score range (`0` to `100`).

#### Scenario: Valid status and score update
- **WHEN** a client sends `PATCH /api/jobs?key=<job_key>` with `{ "status": "shortlisted", "match_score": 84 }`
- **THEN** the job row is updated in SQLite and the updated job record is returned

#### Scenario: Invalid status or out-of-range score
- **WHEN** a client sends an unknown `status` or a `match_score` below `0` or above `100`
- **THEN** the API responds with HTTP `400` or `422` and does not modify the stored row

### Requirement: Standalone scheduled execution and optional env alerting
The system SHALL allow `job_feed.py` to run standalone via `run_feed.bat` (Windows) and `run_feed.sh` (macOS/Linux) using `.venv`, loading `.env` optionally so `ALERT_WEBHOOK_URL` works when set in `.env`. Alerts SHALL be sent before committing newly ingested rows so failed notifications retry on the next run.

#### Scenario: Slack webhook alert succeeds
- **WHEN** `ALERT_WEBHOOK_URL` is configured (in the environment or `.env`) and new jobs are found
- **THEN** the webhook receives a JSON payload listing the new jobs and the new rows are committed to SQLite

#### Scenario: Slack webhook alert fails
- **WHEN** `ALERT_WEBHOOK_URL` delivery raises an error
- **THEN** the error is reported in `errors` and new rows are not committed so the next scheduled run retries alerting

### Requirement: Keep secrets, local databases, and personal configs out of version control
The repository `.gitignore` SHALL exclude `resumes/`, `jobs.db`, and `job_feed.json`, and the repository SHALL provide `job_feed.example.json` containing only placeholder board configuration with no API keys or webhook URLs.

#### Scenario: Local sensitive files remain untracked
- **WHEN** `resumes/`, `jobs.db`, and `job_feed.json` exist locally
- **THEN** Git ignores all three while `job_feed.example.json` is tracked as the safe template
