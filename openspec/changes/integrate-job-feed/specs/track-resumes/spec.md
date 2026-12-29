# Spec Delta

## Purpose

Provides track-specific resume text loading from local `.docx` files so jobs classified as `engineering` or `product` can be scored against the matching resume without manual re-uploading.

## ADDED Requirements

### Requirement: Load resume text by track
The system SHALL expose `GET /api/resumes/{track}` to read `resumes/engineering.docx` for `track = "engineering"` and `resumes/product.docx` for `track = "product"`, reusing the existing document text extraction logic and returning `{ track, filename, text, chars }`.

#### Scenario: Engineering resume exists
- **WHEN** a client requests `GET /api/resumes/engineering` and `resumes/engineering.docx` contains readable text
- **THEN** the API responds with HTTP `200` containing `track: "engineering"`, `filename: "engineering.docx"`, extracted `text` (including table text), and `chars`

#### Scenario: Product resume exists
- **WHEN** a client requests `GET /api/resumes/product` and `resumes/product.docx` contains readable text
- **THEN** the API responds with HTTP `200` containing `track: "product"`, `filename: "product.docx"`, extracted `text`, and `chars`

#### Scenario: Unsupported track requested
- **WHEN** a client requests `GET /api/resumes/design` (any value other than `engineering` or `product`)
- **THEN** the API responds with HTTP `400` and does not access the filesystem

#### Scenario: Resume file missing or empty
- **WHEN** the requested track's `.docx` file does not exist or yields no readable text
- **THEN** the API responds with HTTP `404` (missing file) or HTTP `400` (empty/unreadable text) with a clear error message
