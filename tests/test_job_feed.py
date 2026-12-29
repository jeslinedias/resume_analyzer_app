import json
import sqlite3
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import app as app_mod
import job_feed


class JobFeedTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmpdir.name)
        self.db_path = self.tmp_path / "jobs.db"
        self.cfg_path = self.tmp_path / "job_feed.json"
        self.orig_db = job_feed.DB
        self.orig_cfg = job_feed.CONFIG
        job_feed.DB = self.db_path
        job_feed.CONFIG = self.cfg_path
        self.client = TestClient(app_mod.app)

    def tearDown(self):
        job_feed.DB = self.orig_db
        job_feed.CONFIG = self.orig_cfg
        self.tmpdir.cleanup()

    def _write_cfg(self, cfg: dict):
        self.cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

    # ------------------------------------------------------------------
    # Schema migration tests
    # ------------------------------------------------------------------
    def test_migrate_legacy_six_column_db_preserves_rows(self):
        con = sqlite3.connect(self.db_path)
        con.execute(
            """CREATE TABLE jobs(
                key TEXT PRIMARY KEY,
                company TEXT,
                title TEXT,
                location TEXT,
                url TEXT,
                first_seen TEXT
            )"""
        )
        con.execute(
            "INSERT INTO jobs VALUES (?,?,?,?,?,?)",
            (
                "greenhouse:acme:101",
                "acme",
                "Senior Engineering Manager",
                "Remote",
                "https://boards.greenhouse.io/acme/jobs/101",
                "2026-01-01T00:00:00+00:00",
            ),
        )
        con.commit()
        con.close()

        # First open triggers migration
        migrated = job_feed.connect()
        cols = {r["name"] for r in migrated.execute("PRAGMA table_info(jobs)").fetchall()}
        row = dict(migrated.execute("SELECT * FROM jobs").fetchone())
        migrated.close()

        self.assertTrue({"track", "status", "match_score"}.issubset(cols))
        self.assertEqual(row["key"], "greenhouse:acme:101")
        self.assertEqual(row["status"], "new")
        self.assertIsNone(row["track"])
        self.assertIsNone(row["match_score"])

        # Re-opening already migrated DB is idempotent
        again = job_feed.connect()
        count = again.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        again.close()
        self.assertEqual(count, 1)

    # ------------------------------------------------------------------
    # Track classification & config fallback tests
    # ------------------------------------------------------------------
    def test_track_classification_and_precedence(self):
        cfg = {
            "tracks": {
                "engineering": ["engineering manager"],
                "product": ["product manager"],
            },
            "locations": [],
        }
        self.assertEqual(job_feed.classify_track("Senior Engineering Manager", cfg), "engineering")
        self.assertEqual(job_feed.classify_track("Senior Product Manager", cfg), "product")
        # Matches both -> engineering takes precedence
        self.assertEqual(
            job_feed.classify_track("Engineering Manager / Product Manager", cfg),
            "engineering",
        )
        self.assertIsNone(job_feed.classify_track("Account Executive", cfg))

    def test_legacy_flat_titles_fallback(self):
        cfg = {"titles": ["senior product manager"], "locations": ["remote"]}
        self.assertTrue(job_feed.matches("Senior Product Manager", "Remote - US", cfg))
        self.assertFalse(job_feed.matches("Senior Product Manager", "New York, NY", cfg))
        self.assertIsNone(job_feed.classify_track("Senior Product Manager", cfg))

    # ------------------------------------------------------------------
    # Vendor list parsing & refresh resilience tests
    # ------------------------------------------------------------------
    def test_refresh_multi_board_dedup_and_error_isolation(self):
        self._write_cfg(
            {
                "companies": [
                    {"ats": "greenhouse", "board": "gh-ok"},
                    {"ats": "lever", "board": "bad-board"},
                    {"ats": "ashby", "board": "ashby-ok"},
                ],
                "tracks": {
                    "engineering": ["engineering manager"],
                    "product": ["product manager"],
                },
                "locations": [],
            }
        )

        gh_payload = {
            "jobs": [
                {
                    "id": 1001,
                    "title": "Senior Engineering Manager",
                    "location": {"name": "Remote"},
                    "absolute_url": "https://boards.greenhouse.io/gh-ok/jobs/1001",
                },
                {
                    "id": 1002,
                    "title": "Recruiter",
                    "location": {"name": "Remote"},
                    "absolute_url": "https://boards.greenhouse.io/gh-ok/jobs/1002",
                },
            ]
        }
        ashby_payload = {
            "jobs": [
                {
                    "title": "Technical Product Manager",
                    "location": "San Francisco",
                    "jobUrl": "https://jobs.ashbyhq.com/ashby-ok/role-abc",
                }
            ]
        }

        def fake_get_json(url):
            if "gh-ok" in url:
                return gh_payload
            if "bad-board" in url:
                raise urllib.error.HTTPError(url, 500, "Server Error", hdrs=None, fp=None)
            if "ashby-ok" in url:
                return ashby_payload
            raise AssertionError(f"Unexpected URL: {url}")

        with patch.object(job_feed, "get_json", side_effect=fake_get_json):
            res = self.client.post("/api/jobs/refresh")

        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(len(body["new"]), 2)
        self.assertEqual(len(body["errors"]), 1)
        self.assertIn("bad-board", body["errors"][0])

        # Update status & score on one job, then refresh again to confirm preservation
        gh_key = "greenhouse:gh-ok:1001"
        patch_res = self.client.patch(
            "/api/jobs",
            params={"key": gh_key},
            json={"status": "shortlisted", "match_score": 88.5},
        )
        self.assertEqual(patch_res.status_code, 200)

        with patch.object(job_feed, "get_json", side_effect=fake_get_json):
            res2 = self.client.post("/api/jobs/refresh")

        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2.json()["new"], [])

        stored = self.client.get("/api/jobs", params={"track": "engineering"}).json()
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["status"], "shortlisted")
        self.assertEqual(stored[0]["match_score"], 88.5)

    def test_notify_failure_prevents_commit_so_next_run_retries(self):
        self._write_cfg(
            {
                "companies": [{"ats": "greenhouse", "board": "acme"}],
                "tracks": {"engineering": ["engineering manager"], "product": []},
                "locations": [],
            }
        )
        payload = {
            "jobs": [
                {
                    "id": 77,
                    "title": "Engineering Manager",
                    "location": {"name": "Remote"},
                    "absolute_url": "https://boards.greenhouse.io/acme/jobs/77",
                }
            ]
        }

        with (
            patch.object(job_feed, "get_json", return_value=payload),
            patch.object(job_feed, "notify", side_effect=RuntimeError("webhook down")),
        ):
            r1 = job_feed.refresh()

        self.assertEqual(len(r1["new"]), 1)
        self.assertTrue(any("alert:" in e for e in r1["errors"]))
        self.assertEqual(self.client.get("/api/jobs").json(), [])

        with (
            patch.object(job_feed, "get_json", return_value=payload),
            patch.object(job_feed, "notify") as mock_notify,
        ):
            r2 = job_feed.refresh()

        mock_notify.assert_called_once()
        self.assertEqual(r2["errors"], [])
        self.assertEqual(len(self.client.get("/api/jobs").json()), 1)

    # ------------------------------------------------------------------
    # Plain-text description fetching (Greenhouse, Lever, Ashby)
    # ------------------------------------------------------------------
    def _insert_job(self, key, ats_company, title, track="engineering", status="new", first_seen="2026-01-02T00:00:00+00:00"):
        con = job_feed.connect()
        con.execute(
            """INSERT INTO jobs (key, company, title, location, url, first_seen, track, status, match_score)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (key, ats_company, title, "Remote", "https://example.com/job", first_seen, track, status, None),
        )
        con.commit()
        con.close()

    def test_greenhouse_description_unescapes_html(self):
        key = "greenhouse:stripe:44444"
        self._insert_job(key, "stripe", "Engineering Manager")
        gh_detail = {
            "id": 44444,
            "content": "Lead platform.&lt;p&gt;Build &amp; scale systems.&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Python&lt;/li&gt;&lt;li&gt;FastAPI&lt;/li&gt;&lt;/ul&gt;&lt;script&gt;evil()&lt;/script&gt;",
        }
        with patch.object(job_feed, "get_json", return_value=gh_detail) as mock_get:
            res = self.client.get("/api/jobs/description", params={"key": key})

        self.assertEqual(res.status_code, 200)
        mock_get.assert_called_once_with("https://boards-api.greenhouse.io/v1/boards/stripe/jobs/44444")
        desc = res.json()["description"]
        self.assertIn("Lead platform.", desc)
        self.assertIn("Build & scale systems.", desc)
        self.assertIn("- Python", desc)
        self.assertNotIn("<p>", desc)
        self.assertNotIn("evil()", desc)

    def test_lever_description_combines_plain_lists_and_additional(self):
        key = "lever:acme:abc-123"
        self._insert_job(key, "acme", "Senior Product Manager", track="product")
        lever_detail = {
            "descriptionPlain": "Join our product team.",
            "lists": [
                {"text": "Requirements", "content": "<ul><li>5+ years PM</li><li>SQL</li></ul>"},
            ],
            "additionalPlain": "Equal opportunity employer.",
        }
        with patch.object(job_feed, "get_json", return_value=lever_detail) as mock_get:
            res = self.client.get("/api/jobs/description", params={"key": key})

        self.assertEqual(res.status_code, 200)
        mock_get.assert_called_once_with("https://api.lever.co/v0/postings/acme/abc-123?mode=json")
        desc = res.json()["description"]
        self.assertIn("Join our product team.", desc)
        self.assertIn("Requirements\n- 5+ years PM\n- SQL", desc)
        self.assertIn("Equal opportunity employer.", desc)

    def test_lever_description_falls_back_to_opening_and_body_plain(self):
        key = "lever:acme:def-456"
        self._insert_job(key, "acme", "Senior Product Manager", track="product")
        lever_detail = {
            "descriptionPlain": "",
            "openingPlain": "Opening line.",
            "descriptionBodyPlain": "Body text.",
        }
        with patch.object(job_feed, "get_json", return_value=lever_detail):
            res = self.client.get("/api/jobs/description", params={"key": key})

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["description"], "Opening line.\n\nBody text.")

    def test_ashby_description_handles_url_key_with_slashes(self):
        job_url = "https://jobs.ashbyhq.com/acme/886ca0b2"
        key = f"ashby:acme:{job_url}"
        self._insert_job(key, "acme", "Product Manager", track="product")
        ashby_board = {
            "jobs": [
                {
                    "title": "Product Manager",
                    "jobUrl": job_url,
                    "descriptionPlain": "",
                    "descriptionHtml": "<p>Build <strong>great</strong> products.</p>",
                }
            ]
        }
        with patch.object(job_feed, "get_json", return_value=ashby_board) as mock_get:
            res = self.client.get("/api/jobs/description", params={"key": key})

        self.assertEqual(res.status_code, 200)
        mock_get.assert_called_once_with("https://api.ashbyhq.com/posting-api/job-board/acme")
        self.assertEqual(res.json()["description"], "Build great products.")

    def test_description_missing_key_and_upstream_failure(self):
        res_missing = self.client.get("/api/jobs/description", params={"key": "greenhouse:nope:1"})
        self.assertEqual(res_missing.status_code, 404)

        key = "greenhouse:acme:999"
        self._insert_job(key, "acme", "EM")
        with patch.object(job_feed, "get_json", side_effect=RuntimeError("network down")):
            res_err = self.client.get("/api/jobs/description", params={"key": key})
        self.assertEqual(res_err.status_code, 502)

    # ------------------------------------------------------------------
    # Filtering & PATCH validation tests
    # ------------------------------------------------------------------
    def test_filters_ordering_and_patch_validation(self):
        self._insert_job("greenhouse:a:1", "a", "EM", track="engineering", status="new", first_seen="2026-01-01T00:00:00+00:00")
        self._insert_job("greenhouse:b:2", "b", "PM", track="product", status="shortlisted", first_seen="2026-01-03T00:00:00+00:00")
        self._insert_job("greenhouse:c:3", "c", "PM 2", track="product", status="new", first_seen="2026-01-02T00:00:00+00:00")

        all_jobs = self.client.get("/api/jobs").json()
        self.assertEqual([j["key"] for j in all_jobs], ["greenhouse:b:2", "greenhouse:c:3", "greenhouse:a:1"])

        filtered = self.client.get("/api/jobs", params={"track": "product", "status": "shortlisted"}).json()
        self.assertEqual([j["key"] for j in filtered], ["greenhouse:b:2"])

        self.assertEqual(self.client.get("/api/jobs", params={"track": "design"}).status_code, 400)
        self.assertEqual(self.client.get("/api/jobs", params={"status": "ghosted"}).status_code, 400)

        # Invalid updates
        self.assertEqual(self.client.patch("/api/jobs", params={"key": "greenhouse:a:1"}, json={}).status_code, 400)
        self.assertEqual(
            self.client.patch("/api/jobs", params={"key": "greenhouse:a:1"}, json={"status": "invalid"}).status_code,
            400,
        )
        self.assertEqual(
            self.client.patch("/api/jobs", params={"key": "greenhouse:a:1"}, json={"match_score": 150}).status_code,
            422,
        )
        self.assertEqual(
            self.client.patch("/api/jobs", params={"key": "greenhouse:a:1"}, json={"match_score": -1}).status_code,
            422,
        )
        self.assertEqual(
            self.client.patch("/api/jobs", params={"key": "greenhouse:missing:0"}, json={"status": "applied"}).status_code,
            404,
        )

        # Valid update & clearing score to null
        ok = self.client.patch(
            "/api/jobs",
            params={"key": "greenhouse:a:1"},
            json={"status": "applied", "match_score": 91},
        )
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["status"], "applied")
        self.assertEqual(ok.json()["match_score"], 91.0)

        cleared = self.client.patch(
            "/api/jobs",
            params={"key": "greenhouse:a:1"},
            json={"match_score": None},
        )
        self.assertEqual(cleared.status_code, 200)
        self.assertIsNone(cleared.json()["match_score"])


class TrackResumesTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.resumes_dir = Path(self.tmpdir.name) / "resumes"
        self.resumes_dir.mkdir()
        self.orig_resumes_dir = app_mod.RESUMES_DIR
        app_mod.RESUMES_DIR = str(self.resumes_dir)
        self.client = TestClient(app_mod.app)

    def tearDown(self):
        app_mod.RESUMES_DIR = self.orig_resumes_dir
        self.tmpdir.cleanup()

    def _write_docx(self, filename: str, paragraphs, table_rows=None):
        import docx as python_docx

        doc = python_docx.Document()
        for p in paragraphs:
            doc.add_paragraph(p)
        if table_rows:
            table = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
            for r_idx, row in enumerate(table_rows):
                for c_idx, val in enumerate(row):
                    table.cell(r_idx, c_idx).text = val
        doc.save(self.resumes_dir / filename)

    def test_engineering_and_product_resumes_with_tables(self):
        self._write_docx(
            "engineering.docx",
            ["Jane Doe - Engineering Manager"],
            table_rows=[["Python", "Distributed Systems"]],
        )
        self._write_docx(
            "product.docx",
            ["Jane Doe - Senior Product Manager"],
        )

        eng = self.client.get("/api/resumes/engineering")
        self.assertEqual(eng.status_code, 200)
        eng_body = eng.json()
        self.assertEqual(eng_body["track"], "engineering")
        self.assertEqual(eng_body["filename"], "engineering.docx")
        self.assertIn("Engineering Manager", eng_body["text"])
        self.assertIn("Python | Distributed Systems", eng_body["text"])
        self.assertEqual(eng_body["chars"], len(eng_body["text"]))

        prod = self.client.get("/api/resumes/product")
        self.assertEqual(prod.status_code, 200)
        prod_body = prod.json()
        self.assertEqual(prod_body["track"], "product")
        self.assertEqual(prod_body["filename"], "product.docx")
        self.assertIn("Senior Product Manager", prod_body["text"])

    def test_invalid_track_missing_file_and_empty_docx(self):
        with patch.object(app_mod.os.path, "isfile") as mock_isfile:
            bad = self.client.get("/api/resumes/design")
        self.assertEqual(bad.status_code, 400)
        mock_isfile.assert_not_called()

        missing = self.client.get("/api/resumes/engineering")
        self.assertEqual(missing.status_code, 404)

        self._write_docx("product.docx", [""])
        empty = self.client.get("/api/resumes/product")
        self.assertEqual(empty.status_code, 400)


class FrontendSanityTestCase(unittest.TestCase):
    def test_inline_js_syntax_ids_and_xss_helpers(self):
        import re
        import shutil
        import subprocess

        html = (Path(__file__).resolve().parent.parent / "static" / "index.html").read_text(encoding="utf-8")
        match = re.search(r"<script>(.*)</script>", html, re.S)
        self.assertIsNotNone(match)
        js = match.group(1)

        node = shutil.which("node")
        if node:
            check = subprocess.run([node, "--check"], input=js, text=True, capture_output=True)
            self.assertEqual(check.returncode, 0, check.stderr)

            esc_fn = re.search(r"function escapeHtml\(str\) \{.*?\n    \}", js, re.S).group(0)
            url_fn = re.search(r"function safeHttpUrl\(rawUrl\) \{.*?\n    \}", js, re.S).group(0)
            probe = (
                esc_fn
                + "\n"
                + url_fn
                + "\n"
                + "const assert = require('assert');\n"
                + "assert.strictEqual(safeHttpUrl('javascript:alert(1)'), null);\n"
                + "assert.strictEqual(safeHttpUrl('data:text/html,hi'), null);\n"
                + "assert.strictEqual(safeHttpUrl('https://boards.greenhouse.io/acme/jobs/1'), 'https://boards.greenhouse.io/acme/jobs/1');\n"
                + "assert.strictEqual(safeHttpUrl('http://example.com/job'), 'http://example.com/job');\n"
                + "assert(!escapeHtml('<script>alert(1)</script>').includes('<'));\n"
                + "assert(!escapeHtml(\"a'b\").includes(\"'\"));\n"
            )
            sec = subprocess.run([node], input=probe, text=True, capture_output=True)
            self.assertEqual(sec.returncode, 0, sec.stderr + sec.stdout)

        required_ids = [
            "connStatus", "apiKeyInput", "modelSelect", "exportName",
            "resumeFile", "uploadInfo", "resumeText", "jdText", "clearBtn",
            "analyzeBtn", "cancelBtn", "streamStatus", "streamBox", "streamLog",
            "resultsSection", "tabAnalyzerBtn", "tabJobFeedBtn",
            "analyzerTabPanel", "jobFeedTabPanel", "feedTrackFilter",
            "feedStatusFilter", "refreshFeedBtn", "feedCount", "feedNotice",
            "feedTableBody", "activeJobBanner", "activeJobLabel", "clearActiveJobBtn",
        ]
        for dom_id in required_ids:
            self.assertIn(f'id="{dom_id}"', html, f"Missing id={dom_id}")

        feed_slice = js[js.index("function loadJobs()"):js.index("async function saveJobScore")]
        for line in feed_slice.splitlines():
            if "innerHTML" in line:
                self.assertTrue('= ""' in line or "escapeHtml(" in line, f"Unsafe innerHTML: {line}")


if __name__ == "__main__":
    unittest.main()
