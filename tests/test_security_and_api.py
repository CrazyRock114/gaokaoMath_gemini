#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
tests/test_security_and_api.py
Live HTTP security, RFC compliance, and API contract tests against server.py
and api/index.py using ephemeral ThreadingHTTPServer instances on port 0.
Strictly read-only; zero external dependencies beyond Python stdlib.
"""

import concurrent.futures
import http.client
import io
import json
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

import server
import api.index as vercel_api
from gaokao_core.composer import VALID_PRESETS, compose_paper
from gaokao_core.db import get_db, get_schema_info
from gaokao_core.repository import NotFoundError, get_question_by_uid, get_similar_question
from gaokao_core.serializer import clean_text_for_markdown, serialize_question


def _start_ephemeral_server(handler_cls):
    class _QuietHandler(handler_cls):
        def log_message(self, format, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
    host, port = httpd.server_address
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, thread, host, port


def _stop_ephemeral_server(httpd, thread):
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)


def _raw_request(host, port, method, target, body=None, headers=None):
    """Use http.client so '..' segments are sent verbatim (like curl --path-as-is)."""
    conn = http.client.HTTPConnection(host, port, timeout=10)
    try:
        hdrs = dict(headers or {})
        if body is not None:
            hdrs.setdefault("Content-Type", "application/json")
            hdrs.setdefault("Content-Length", str(len(body)))
        conn.request(method, target, body=body, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, raw
    finally:
        conn.close()


class TestSecurityAndAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd, cls.thread, cls.host, cls.port = _start_ephemeral_server(server.GaokaoMathHandler)

    @classmethod
    def tearDownClass(cls):
        _stop_ephemeral_server(cls.httpd, cls.thread)

    def req(self, method, target, body=None, headers=None):
        return _raw_request(self.host, self.port, method, target, body=body, headers=headers)

    def assertNoLeak(self, raw_bytes):
        text = raw_bytes.decode("utf-8", errors="replace")
        self.assertNotIn("Traceback (most recent call last)", text)
        self.assertNotIn(str(WORKSPACE), text)

    # ------------------------------------------------------------------
    # 1. Path Traversal & Header Spoofing Defense
    # ------------------------------------------------------------------
    def test_path_traversal_blocked(self):
        vectors = [
            "/img_repaint//etc/hosts",
            "/img_repaint/../../server.py",
            "/img/../../server.py",
            "/img/../../../../../../etc/passwd",
            "/../question_bank/gaokao_math.db",
            "/../server.py",
            "/../../../../../../etc/passwd",
            "/%2e%2e/server.py",
            "/img/%2e%2e/%2e%2e/server.py",
        ]
        for path in vectors:
            with self.subTest(path=path):
                status, _, raw = self.req("GET", path)
                self.assertIn(status, (400, 403, 404), f"Traversal allowed on {path}: HTTP {status}")
                self.assertNotIn(b"GaokaoMathHandler", raw)
                self.assertNotIn(b"root:x:", raw)
                self.assertNotIn(b"SQLite format 3", raw)
                self.assertNoLeak(raw)

    def test_spoofed_routing_headers_ignored(self):
        status, _, raw = self.req("GET", "/api/stats", headers={"X-Matched-Path": "/../server.py"})
        self.assertEqual(status, 200)
        self.assertNotIn(b"GaokaoMathHandler", raw)
        data = json.loads(raw.decode("utf-8"))
        self.assertIn("meta", data)

        status2, _, raw2 = self.req("GET", "/", headers={"X-Matched-Path": "/img_repaint//etc/hosts"})
        self.assertEqual(status2, 200)
        self.assertNotIn(b"127.0.0.1\tlocalhost", raw2)

        status3, _, raw3 = self.req("GET", "/api/health", headers={"X-Forwarded-Uri": "/../server.py"})
        self.assertEqual(status3, 200)
        self.assertEqual(json.loads(raw3.decode("utf-8")).get("status"), "ok")

    def test_directory_probe_no_path_leak(self):
        status, _, raw = self.req("GET", "/img/2020")
        self.assertIn(status, (400, 403, 404))
        self.assertNoLeak(raw)

    # ------------------------------------------------------------------
    # 2. Query Bounds, Body Size Cap & Clean 400/413 Responses
    # ------------------------------------------------------------------
    def test_limit_negative_clamped_not_full_dump(self):
        status, _, raw = self.req("GET", "/api/questions?limit=-1")
        self.assertEqual(status, 200)
        self.assertLess(len(raw), 1_000_000, "limit=-1 dumped huge payload")
        data = json.loads(raw.decode("utf-8"))
        self.assertLessEqual(len(data.get("questions", [])), 100)
        self.assertGreaterEqual(len(data.get("questions", [])), 1)

        status2, _, raw2 = self.req("GET", "/api/questions?limit=99999")
        self.assertEqual(status2, 200)
        self.assertLessEqual(len(json.loads(raw2.decode("utf-8")).get("questions", [])), 100)

    def test_negative_offset_clamped_or_rejected(self):
        status, _, raw = self.req("GET", "/api/questions?offset=-50&limit=5")
        self.assertIn(status, (200, 400))
        self.assertNoLeak(raw)
        if status == 200:
            data = json.loads(raw.decode("utf-8"))
            self.assertLessEqual(len(data.get("questions", [])), 5)

    def test_invalid_query_params_return_400_cleanly(self):
        bad_urls = [
            "/api/questions?year_min=abc",
            "/api/questions?year_max=xyz",
            "/api/questions?limit=notanint",
            "/api/questions?offset=notanint",
            "/api/papers?year=abc",
            "/api/questions?sort=invalid_sort_xyz",
            "/api/questions?has_image=maybe",
        ]
        for url in bad_urls:
            with self.subTest(url=url):
                status, _, raw = self.req("GET", url)
                self.assertEqual(status, 400, f"Expected 400 for {url}, got {status}")
                self.assertNoLeak(raw)
                parsed = json.loads(raw.decode("utf-8"))
                self.assertIn("error", parsed)

    def test_bad_json_and_non_dict_post_return_400(self):
        for payload in (b"{not valid json", b"[1, 2, 3]", b'"string"', b""):
            with self.subTest(payload=payload):
                status, _, raw = self.req("POST", "/api/compose", body=payload)
                self.assertEqual(status, 400, f"Expected 400 for payload={payload!r}, got {status}")
                self.assertNoLeak(raw)
                self.assertIn("error", json.loads(raw.decode("utf-8")))

    def test_oversized_post_body_returns_413(self):
        oversized = b'{"preset":"new_gaokao_standard","pad":"' + (b"a" * 70000) + b'"}'
        status, _, raw = self.req("POST", "/api/compose", body=oversized)
        self.assertEqual(status, 413)
        self.assertNoLeak(raw)

    def test_negative_content_length_returns_400(self):
        raw_req = (
            b"POST /api/compose HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Type: application/json\r\n"
            b"Content-Length: -1\r\n"
            b"Connection: close\r\n\r\n"
        )
        with socket.create_connection((self.host, self.port), timeout=5) as sock:
            sock.sendall(raw_req)
            chunks = []
            while True:
                buf = sock.recv(4096)
                if not buf:
                    break
                chunks.append(buf)
        resp_text = b"".join(chunks).decode("utf-8", errors="replace")
        self.assertTrue(resp_text.startswith("HTTP/1.1 400") or resp_text.startswith("HTTP/1.0 400"), resp_text[:200])
        self.assertNotIn("Traceback", resp_text)

    # ------------------------------------------------------------------
    # 3. RFC 9110 HEAD, jsDelivr Redirect Safety & CORS Scoping
    # ------------------------------------------------------------------
    def test_head_returns_zero_body_bytes(self):
        for path in ("/api/stats", "/api/health", "/", "/style.css"):
            with self.subTest(path=path):
                status, hdrs, raw = self.req("HEAD", path)
                self.assertEqual(status, 200)
                self.assertEqual(len(raw), 0, f"HEAD {path} returned {len(raw)} body bytes")
                self.assertGreater(int(hdrs.get("content-length", "0")), 0, f"HEAD {path} missing positive Content-Length")

    def test_jsdelivr_redirect_rejects_open_redirect_payloads(self):
        payloads = [
            "/img/../../../../../../evil/repo@main/x.html",
            "/img_repaint/../../../../../../evil/repo@main/x.html",
            "/img/foo/../../../evil/repo@main/x.html",
            "/img/https://evil.example/x.png",
        ]
        for path in payloads:
            with self.subTest(path=path):
                status, headers, raw = self.req("GET", path)
                self.assertIn(status, (400, 403, 404), f"Open redirect risk on {path}: {status} -> {headers.get('location')}")
                self.assertNotIn("location", headers)
                self.assertNoLeak(raw)

    def test_cors_scoped_to_api_only(self):
        for api_path in ("/api/health", "/api/stats", "/api/catalog"):
            with self.subTest(api_path=api_path):
                status, headers, _ = self.req("GET", api_path)
                self.assertEqual(status, 200)
                self.assertEqual(headers.get("access-control-allow-origin"), "*")

        for static_path in ("/", "/style.css", "/app.js"):
            with self.subTest(static_path=static_path):
                status, headers, _ = self.req("GET", static_path)
                self.assertEqual(status, 200)
                self.assertNotIn("access-control-allow-origin", headers, f"CORS leaked onto static file {static_path}")

    # ------------------------------------------------------------------
    # 4. Core Endpoints & All 5 Compose Presets
    # ------------------------------------------------------------------
    def test_core_get_endpoints(self):
        # Static root
        st, hdrs, raw = self.req("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn(b"<!DOCTYPE html", raw[:200])

        # Health
        st, _, raw = self.req("GET", "/api/health")
        self.assertEqual(st, 200)
        health = json.loads(raw.decode("utf-8"))
        self.assertEqual(health.get("status"), "ok")
        self.assertGreater(health.get("papers", 0), 700)
        self.assertGreater(health.get("questions", 0), 15000)

        # Stats & Analysis (plus ETag 304 check)
        st, hdrs, raw = self.req("GET", "/api/stats")
        self.assertEqual(st, 200)
        stats = json.loads(raw.decode("utf-8"))
        self.assertIn("meta", stats)
        self.assertIn("overview", stats)
        self.assertIn("year_trends", stats)
        self.assertIn("province_distribution", stats)
        self.assertIn("etag", hdrs, "/api/stats must include ETag header")
        st304, _, raw304 = self.req("GET", "/api/stats", headers={"If-None-Match": hdrs["etag"]})
        self.assertEqual(st304, 304)
        self.assertEqual(len(raw304), 0)

        st, _, _ = self.req("GET", "/api/analysis")
        self.assertEqual(st, 200)

        # Catalog
        st, _, raw = self.req("GET", "/api/catalog")
        self.assertEqual(st, 200)
        cat = json.loads(raw.decode("utf-8"))
        meta = cat.get("metadata", {})
        for key in ("provinces", "tracks", "categories", "sections", "years"):
            self.assertIn(key, meta, f"/api/catalog metadata missing {key}")
            self.assertTrue(len(meta[key]) > 0, f"/api/catalog metadata.{key} is empty")

        # Papers (all + paginated + no internal file_path leak)
        st, _, raw = self.req("GET", "/api/papers?limit=5&offset=0")
        self.assertEqual(st, 200)
        papers_data = json.loads(raw.decode("utf-8"))
        self.assertGreaterEqual(papers_data.get("total", 0), 775)
        self.assertEqual(len(papers_data.get("papers", [])), 5)
        for p in papers_data["papers"]:
            self.assertNotIn("file_path", p)

        # Single Paper
        st, _, raw = self.req("GET", "/api/paper?id=P-2024-new_gaokao_paper_1")
        self.assertEqual(st, 200)
        paper_detail = json.loads(raw.decode("utf-8"))
        self.assertEqual(paper_detail["paper"]["year"], 2024)
        self.assertEqual(len(paper_detail["questions"]), 19)

        st404, _, _ = self.req("GET", "/api/paper?id=DOES_NOT_EXIST_999")
        self.assertEqual(st404, 404)

        # Questions search (filters, has_image=0/1, sort)
        kw = urllib.parse.quote("导数")
        st, _, raw = self.req("GET", f"/api/questions?keyword={kw}&limit=5&sort=year_desc")
        self.assertEqual(st, 200)
        qdata = json.loads(raw.decode("utf-8"))
        self.assertGreater(qdata.get("total", 0), 0)
        self.assertLessEqual(len(qdata.get("questions", [])), 5)

        st, _, raw_no_img = self.req("GET", "/api/questions?has_image=0&limit=5")
        self.assertEqual(st, 200)
        no_img_qs = json.loads(raw_no_img.decode("utf-8")).get("questions", [])
        self.assertGreater(len(no_img_qs), 0, "Expected non-empty has_image=0 questions")
        for q in no_img_qs:
            self.assertFalse(q.get("has_image"))

        st, _, raw_img = self.req("GET", "/api/questions?has_image=1&limit=5")
        self.assertEqual(st, 200)
        img_qs = json.loads(raw_img.decode("utf-8")).get("questions", [])
        self.assertGreater(len(img_qs), 0, "Expected non-empty has_image=1 questions")
        for q in img_qs:
            self.assertTrue(q.get("has_image"))

        # Single question
        st, _, raw = self.req("GET", "/api/question?uid=GK-2024-new_gaokao_paper_1-01")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw.decode("utf-8"))["uid"], "GK-2024-new_gaokao_paper_1-01")

        # Similar question endpoint
        st, _, raw = self.req(
            "GET",
            "/api/question/similar?uid=GK-2024-new_gaokao_paper_1-01&exclude=GK-2024-new_gaokao_paper_1-02",
        )
        self.assertEqual(st, 200)
        sim = json.loads(raw.decode("utf-8"))
        self.assertIn("question", sim)
        self.assertNotIn(
            sim["question"]["uid"],
            ("GK-2024-new_gaokao_paper_1-01", "GK-2024-new_gaokao_paper_1-02"),
        )

    def test_compose_all_five_presets(self):
        # 1. new_gaokao_standard
        body = json.dumps({"preset": "new_gaokao_standard", "seed": 42}).encode("utf-8")
        st, _, raw = self.req("POST", "/api/compose", body=body)
        self.assertEqual(st, 200)
        c1 = json.loads(raw.decode("utf-8"))
        self.assertEqual(c1["total_questions"], 19)
        self.assertEqual(c1["total_score"], 150)

        # 2. high_order_focus
        body = json.dumps({"preset": "high_order_focus", "seed": 42}).encode("utf-8")
        st, _, raw = self.req("POST", "/api/compose", body=body)
        self.assertEqual(st, 200)
        c2 = json.loads(raw.decode("utf-8"))
        self.assertGreater(c2["total_questions"], 0)
        self.assertEqual(c2["total_score"], sum(q["score"] for q in c2["questions"]))
        self.assertIn("压轴", c2["paper_title"])

        # 3. full_paper
        body = json.dumps({"preset": "full_paper", "paper_id": "P-2024-new_gaokao_paper_1"}).encode("utf-8")
        st, _, raw = self.req("POST", "/api/compose", body=body)
        self.assertEqual(st, 200)
        c3 = json.loads(raw.decode("utf-8"))
        self.assertEqual(c3["total_questions"], 19)
        self.assertIn("2024", c3["paper_title"])
        self.assertNotEqual(c3["paper_title"], "2026年高考数学全真模拟预测试卷")

        # 4. timed_objective
        body = json.dumps({"preset": "timed_objective", "seed": 42}).encode("utf-8")
        st, _, raw = self.req("POST", "/api/compose", body=body)
        self.assertEqual(st, 200)
        c4 = json.loads(raw.decode("utf-8"))
        self.assertEqual(c4["total_questions"], 14)
        self.assertEqual(c4["total_score"], 73)

        # 5. topic_drill
        body = json.dumps({"preset": "topic_drill", "category": "函数与导数", "count": 6, "seed": 42}).encode("utf-8")
        st, _, raw = self.req("POST", "/api/compose", body=body)
        self.assertEqual(st, 200)
        c5 = json.loads(raw.decode("utf-8"))
        self.assertEqual(c5["total_questions"], 6)
        self.assertEqual(c5["total_score"], sum(q["score"] for q in c5["questions"]))
        for q in c5["questions"]:
            self.assertEqual(q["category"], "函数与导数")


class TestVercelAPIOnlyHandler(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd, cls.thread, cls.host, cls.port = _start_ephemeral_server(vercel_api.handler)

    @classmethod
    def tearDownClass(cls):
        _stop_ephemeral_server(cls.httpd, cls.thread)

    def test_api_index_does_not_expose_static_files(self):
        for path in ("/", "/index.html", "/app.js", "/style.css", "/../server.py", "/img/../../server.py"):
            with self.subTest(path=path):
                st, _, raw = _raw_request(self.host, self.port, "GET", path)
                self.assertIn(st, (400, 403, 404), f"API-only handler served static path {path}: HTTP {st}")
                self.assertNotIn(b"<!DOCTYPE html", raw)
                self.assertNotIn(b"GaokaoMathHandler", raw)

    def test_api_index_serves_api_and_merges_route_query_params(self):
        st, _, raw = _raw_request(self.host, self.port, "GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw.decode("utf-8")).get("status"), "ok")

        # Vercel __route__ rewrite must preserve extra query parameters like year=2026
        st2, _, raw2 = _raw_request(self.host, self.port, "GET", "/api/index.py?__route__=papers&year=2026")
        self.assertEqual(st2, 200)
        data = json.loads(raw2.decode("utf-8"))
        self.assertGreater(data.get("total", 0), 0)
        for p in data.get("papers", []):
            self.assertEqual(p["year"], 2026)

        # Reject non-allowlisted __route__
        st3, _, raw3 = _raw_request(self.host, self.port, "GET", "/api/index.py?__route__=../../server.py")
        self.assertIn(st3, (400, 403, 404))
        self.assertNotIn(b"GaokaoMathHandler", raw3)


class TestM1BackendRegressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd, cls.thread, cls.host, cls.port = _start_ephemeral_server(server.GaokaoMathHandler)

    @classmethod
    def tearDownClass(cls):
        _stop_ephemeral_server(cls.httpd, cls.thread)

    def req(self, method, target, body=None, headers=None):
        return _raw_request(self.host, self.port, method, target, body=body, headers=headers)

    def test_get_schema_info_temp_and_memory_db_isolated_from_global(self):
        with closing(get_db()) as real_conn:
            real_schema = get_schema_info(real_conn)
            self.assertTrue(real_schema["has_fts"])
            self.assertTrue(real_schema["has_question_type"])
            self.assertTrue(real_schema["has_section_tag"])

        ddl = (
            "CREATE TABLE papers (paper_id TEXT PRIMARY KEY, year INT, province TEXT, paper_name TEXT, "
            "track TEXT, paper_type TEXT, file_path TEXT, total_questions INT, total_score INT);"
            "CREATE TABLE questions (uid TEXT PRIMARY KEY, paper_id TEXT, year INT, province TEXT, "
            "paper_name TEXT, track TEXT, paper_type TEXT, section TEXT, question_number INT, body TEXT, "
            "options_json TEXT, answer TEXT, solution TEXT, images_json TEXT, has_image INT, "
            "primary_category TEXT, subtags_json TEXT, methods_json TEXT, difficulty TEXT, score INT, "
            "adaptation_json TEXT);"
        )

        # In-memory DB without optional columns/FTS must not use cached global schema
        with closing(sqlite3.connect(":memory:")) as mem_conn:
            mem_conn.executescript(ddl)
            mem_schema = get_schema_info(mem_conn)
            self.assertFalse(mem_schema["has_fts"])
            self.assertFalse(mem_schema["has_question_type"])
            self.assertFalse(mem_schema["has_section_tag"])

        # Temp-file DB without optional columns/FTS must stay isolated and not poison global DB cache
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = Path(tmpdir) / "minimal.db"
            with closing(sqlite3.connect(str(tmp_db))) as tmp_conn:
                tmp_conn.executescript(ddl)
                tmp_conn.commit()
                tmp_schema = get_schema_info(tmp_conn)
                self.assertFalse(tmp_schema["has_fts"])
                self.assertFalse(tmp_schema["has_question_type"])
                self.assertFalse(tmp_schema["has_section_tag"])

        with closing(get_db()) as real_conn2:
            real_schema2 = get_schema_info(real_conn2)
            self.assertTrue(real_schema2["has_fts"])
            self.assertTrue(real_schema2["has_question_type"])
            self.assertTrue(real_schema2["has_section_tag"])

    def test_get_similar_question_seed_determinism_and_no_obsolete_leakage(self):
        ddl = (
            "CREATE TABLE papers (paper_id TEXT PRIMARY KEY, year INT, province TEXT, paper_name TEXT, "
            "track TEXT, paper_type TEXT, file_path TEXT, total_questions INT, total_score INT);"
            "CREATE TABLE questions (uid TEXT PRIMARY KEY, paper_id TEXT, year INT, province TEXT, "
            "paper_name TEXT, track TEXT, paper_type TEXT, section TEXT, question_number INT, body TEXT, "
            "options_json TEXT, answer TEXT, solution TEXT, images_json TEXT, has_image INT, "
            "primary_category TEXT, subtags_json TEXT, methods_json TEXT, difficulty TEXT, score INT, "
            "adaptation_json TEXT);"
        )
        base_rows = [
            ("U-SRC", "P1", 2024, "全国", "卷1", "新高考", "全国卷", "解答题", 1, "原题题干", "[]", "", "详细解析", "[]", 0, "数列", "[]", "[]", "中档", 15, "{}"),
            ("U-CAND-A", "P1", 2023, "全国", "卷1", "新高考", "全国卷", "解答题", 2, "候选A", "[]", "", "详细解析A", "[]", 0, "数列", "[]", "[]", "中档", 15, "{}"),
            ("U-CAND-B", "P1", 2023, "全国", "卷1", "新高考", "全国卷", "解答题", 3, "候选B", "[]", "", "详细解析B", "[]", 0, "数列", "[]", "[]", "中档", 15, "{}"),
            ("U-CAND-C", "P1", 2023, "全国", "卷1", "新高考", "全国卷", "解答题", 4, "候选C", "[]", "", "详细解析C", "[]", 0, "数列", "[]", "[]", "中档", 15, "{}"),
            # Obsolete candidates that must NEVER be selected
            ("U-OBS-1", "P1", 2020, "全国", "卷1", "理科", "全国卷", "选做题", 5, "选做内容", "[]", "", "解析", "[]", 0, "数列", "[]", "[]", "中档", 10, "{}"),
            ("U-OBS-2", "P1", 2020, "全国", "卷1", "理科", "全国卷", "选考题", 6, "选考内容", "[]", "", "解析", "[]", 0, "数列", "[]", "[]", "中档", 10, "{}"),
            ("U-OBS-3", "P1", 2020, "江苏", "卷1", "理科", "自主命题", "附加题", 7, "附加内容", "[]", "", "解析", "[]", 0, "数列", "[]", "[]", "中档", 10, "{}"),
            ("U-OBS-4", "P1", 2020, "全国", "卷1", "理科", "全国卷", "解答题", 8, "选修4-4坐标系与参数方程", "[]", "", "解析", "[]", 0, "数列", "[]", "[]", "中档", 10, "{}"),
            ("U-OBS-5", "P1", 2020, "全国", "卷1", "理科", "全国卷", "解答题", 9, "不等式选讲证明", "[]", "", "解析", "[]", 0, "数列", "[]", "[]", "中档", 10, "{}"),
        ]
        insert_sql = "INSERT INTO questions VALUES (" + ",".join(["?"] * 21) + ")"

        with closing(sqlite3.connect(":memory:")) as conn_fwd, closing(sqlite3.connect(":memory:")) as conn_rev:
            conn_fwd.row_factory = sqlite3.Row
            conn_rev.row_factory = sqlite3.Row
            conn_fwd.executescript(ddl)
            conn_rev.executescript(ddl)
            conn_fwd.executemany(insert_sql, base_rows)
            conn_rev.executemany(insert_sql, list(reversed(base_rows)))

            for seed in (1, 42, 999):
                r1 = get_similar_question(conn_fwd, "U-SRC", seed=seed)["question"]
                r2 = get_similar_question(conn_rev, "U-SRC", seed=seed)["question"]
                self.assertEqual(r1["uid"], r2["uid"], f"Seed {seed} varied across row insertion orders")
                self.assertIn(r1["uid"], {"U-CAND-A", "U-CAND-B", "U-CAND-C"})

            # Excluding all valid candidates must raise NotFoundError instead of leaking obsolete questions
            with self.assertRaises(NotFoundError):
                get_similar_question(conn_fwd, "U-SRC", exclude=["U-CAND-A", "U-CAND-B", "U-CAND-C"], seed=42)

    def test_overlong_64bit_int_query_params_return_400(self):
        huge = "99999999999999999999999"
        neg_huge = "-99999999999999999999999"
        urls = [
            f"/api/questions?year={huge}",
            f"/api/questions?year_min={neg_huge}",
            f"/api/questions?year_max={huge}",
            f"/api/questions?limit={huge}",
            f"/api/questions?offset={huge}",
            f"/api/papers?year={huge}",
            f"/api/papers?limit={huge}",
            f"/api/question/similar?uid=GK-2024-new_gaokao_paper_1-01&seed={huge}",
        ]
        for url in urls:
            with self.subTest(url=url):
                st, _, raw = self.req("GET", url)
                self.assertEqual(st, 400, f"Expected 400 for >64-bit int on {url}, got {st}")
                self.assertIn("error", json.loads(raw.decode("utf-8")))
                self.assertNotIn(b"Traceback", raw)

    def test_compose_non_string_and_float_params_return_400(self):
        bad_bodies = [
            {"preset": 123},
            {"preset": "topic_drill", "category": ["数列"]},
            {"preset": "topic_drill", "category": "数列", "difficulty": 123},
            {"preset": "new_gaokao_standard", "seed": 1.5},
            {"preset": "new_gaokao_standard", "seed": True},
            {"preset": "topic_drill", "category": "数列", "count": 6.5},
            {"preset": "new_gaokao_standard", "allow_old_syllabus": "maybe"},
        ]
        for payload in bad_bodies:
            with self.subTest(payload=payload):
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                st, _, raw = self.req("POST", "/api/compose", body=body)
                self.assertEqual(st, 400, f"Expected 400 for compose payload {payload}, got {st}")
                self.assertIn("error", json.loads(raw.decode("utf-8")))
                self.assertNotIn(b"Traceback", raw)

    def test_serializer_non_numeric_score_and_escaped_dollar(self):
        for bad_score in ("invalid", "abc", None, True, ""):
            q = serialize_question({"uid": "TEST-1", "section": "单选题", "score": bad_score})
            self.assertEqual(q["score"], 5)

        # Even backslashes (\\$) mean escaped backslash followed by opening math delimiter $
        self.assertEqual(clean_text_for_markdown(r"前面\\$\R$后面"), r"前面\\$\mathbb{R}$后面")
        # Odd backslash (\$5) is an escaped literal dollar sign, not math mode
        self.assertEqual(clean_text_for_markdown(r"价格\$5且\R"), r"价格\$5且\R")

    def test_options_nonexistent_api_returns_405(self):
        st_bad, _, _ = self.req("OPTIONS", "/api/nonexistent")
        self.assertEqual(st_bad, 405)

        st_static, _, _ = self.req("OPTIONS", "/")
        self.assertEqual(st_static, 405)

        st_ok, hdrs_ok, raw_ok = self.req("OPTIONS", "/api/health")
        self.assertEqual(st_ok, 200)
        self.assertEqual(hdrs_ok.get("content-length"), "0")
        self.assertEqual(hdrs_ok.get("access-control-allow-origin"), "*")
        self.assertEqual(len(raw_ok), 0)

    def test_serve_file_broken_pipe_does_not_emit_404_after_200(self):
        class _BrokenBodyWriter(io.BytesIO):
            def write(self, b):
                raise BrokenPipeError("client disconnected")

        handler = object.__new__(server.GaokaoMathHandler)
        handler.command = "GET"
        handler.headers = {}
        handler.close_connection = False
        handler.request_version = "HTTP/1.1"
        handler.requestline = "GET /style.css HTTP/1.1"
        handler.client_address = ("127.0.0.1", 12345)
        handler.wfile = _BrokenBodyWriter()

        sent_statuses = []
        plain_errors = []

        def fake_send_response(code, message=None):
            sent_statuses.append(code)

        handler.send_response = fake_send_response
        handler.send_header = lambda k, v: None
        handler.end_headers = lambda: None
        handler.send_plain_error = lambda status, msg, **kw: plain_errors.append((status, msg))

        handler.serve_file(WORKSPACE / "public" / "style.css")
        self.assertEqual(sent_statuses, [200])
        self.assertEqual(plain_errors, [])
        self.assertTrue(handler.close_connection)

    def test_double_encoded_image_path_returns_404(self):
        for path in ("/img/foo%252Fbar.png", "/img_repaint/foo%252Fbar.png"):
            with self.subTest(path=path):
                st, hdrs, raw = self.req("GET", path)
                self.assertEqual(st, 404, f"Expected 404 for double-encoded path {path}, got {st}")
                self.assertNotIn("location", hdrs)
                self.assertNotIn(b"Traceback", raw)


class TestM2HTTPContractExpansion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd, cls.thread, cls.host, cls.port = _start_ephemeral_server(server.GaokaoMathHandler)
        cls.api_httpd, cls.api_thread, cls.api_host, cls.api_port = _start_ephemeral_server(vercel_api.handler)

    @classmethod
    def tearDownClass(cls):
        _stop_ephemeral_server(cls.httpd, cls.thread)
        _stop_ephemeral_server(cls.api_httpd, cls.api_thread)

    def req(self, method, target, body=None, headers=None):
        return _raw_request(self.host, self.port, method, target, body=body, headers=headers)

    def api_req(self, method, target, body=None, headers=None):
        return _raw_request(self.api_host, self.api_port, method, target, body=body, headers=headers)

    def _raw_socket_request(self, raw_bytes):
        with socket.create_connection((self.host, self.port), timeout=5) as sock:
            sock.sendall(raw_bytes)
            chunks = []
            while True:
                buf = sock.recv(4096)
                if not buf:
                    break
                chunks.append(buf)
        return b"".join(chunks).decode("utf-8", errors="replace")

    def test_options_preflight_comprehensive(self):
        for route in ("/api/health", "/api/compose", "/api/questions", "/api/question/similar", "/api/catalog"):
            with self.subTest(route=route):
                st, hdrs, raw = self.req("OPTIONS", route)
                self.assertEqual(st, 200)
                self.assertEqual(hdrs.get("content-length"), "0")
                self.assertEqual(hdrs.get("access-control-allow-origin"), "*")
                self.assertIn("POST", hdrs.get("access-control-allow-methods", ""))
                self.assertIn("If-None-Match", hdrs.get("access-control-allow-headers", ""))
                self.assertEqual(len(raw), 0)

        # Vercel entrypoint __route__ OPTIONS
        st_v, hdrs_v, raw_v = self.api_req("OPTIONS", "/api/index.py?__route__=compose")
        self.assertEqual(st_v, 200)
        self.assertEqual(hdrs_v.get("access-control-allow-origin"), "*")
        self.assertEqual(len(raw_v), 0)

        for rejected in ("/api/unknown_route_xyz", "/", "/style.css", "/img/foo.png"):
            with self.subTest(rejected=rejected):
                st, hdrs, _ = self.req("OPTIONS", rejected)
                self.assertEqual(st, 405)
                self.assertNotIn("access-control-allow-origin", hdrs)

    def test_catalog_and_stats_etag_304_strong_and_weak(self):
        st, hdrs, raw = self.req("GET", "/api/catalog")
        self.assertEqual(st, 200)
        etag = hdrs.get("etag")
        self.assertTrue(etag)
        self.assertIn("max-age=300", hdrs.get("cache-control", ""))
        self.assertGreater(len(raw), 0)

        # Strong match
        st304, hdrs304, raw304 = self.req("GET", "/api/catalog", headers={"If-None-Match": etag})
        self.assertEqual(st304, 304)
        self.assertEqual(len(raw304), 0)
        self.assertEqual(hdrs304.get("etag"), etag)

        # Weak match
        weak_etag = f"W/{etag}"
        st304_w, _, raw304_w = self.req("GET", "/api/catalog", headers={"If-None-Match": weak_etag})
        self.assertEqual(st304_w, 304)
        self.assertEqual(len(raw304_w), 0)

        # Weak match on /api/stats
        st_s, hdrs_s, _ = self.req("GET", "/api/stats")
        self.assertEqual(st_s, 200)
        st_s304, _, raw_s304 = self.req("GET", "/api/stats", headers={"If-None-Match": f'W/{hdrs_s["etag"]}'})
        self.assertEqual(st_s304, 304)
        self.assertEqual(len(raw_s304), 0)

    def test_paper_detail_and_similar_aliases(self):
        st1, _, raw1 = self.req("GET", "/api/paper?id=P-2024-new_gaokao_paper_1")
        st2, _, raw2 = self.req("GET", "/api/paper_detail?paper_id=P-2024-new_gaokao_paper_1")
        self.assertEqual(st1, 200)
        self.assertEqual(st2, 200)
        self.assertEqual(json.loads(raw1.decode("utf-8")), json.loads(raw2.decode("utf-8")))

        st_a, _, raw_a = self.req("GET", "/api/question/similar?uid=GK-2024-new_gaokao_paper_1-01&seed=77")
        st_b, _, raw_b = self.req("GET", "/api/similar?uid=GK-2024-new_gaokao_paper_1-01&seed=77")
        self.assertEqual(st_a, 200)
        self.assertEqual(st_b, 200)
        self.assertEqual(json.loads(raw_a.decode("utf-8")), json.loads(raw_b.decode("utf-8")))

    def test_single_question_400_404_200(self):
        for bad_url in ("/api/question", "/api/question?uid=%20%20"):
            st, _, raw = self.req("GET", bad_url)
            self.assertEqual(st, 400)
            self.assertIn("error", json.loads(raw.decode("utf-8")))

        st404, _, raw404 = self.req("GET", "/api/question?uid=DOES_NOT_EXIST_999")
        self.assertEqual(st404, 404)
        self.assertIn("error", json.loads(raw404.decode("utf-8")))

        st200, _, raw200 = self.req("GET", "/api/question?uid=GK-2024-new_gaokao_paper_1-01")
        self.assertEqual(st200, 200)
        q = json.loads(raw200.decode("utf-8"))
        self.assertEqual(q["uid"], "GK-2024-new_gaokao_paper_1-01")
        for key in ("paper_id", "year", "section", "question_type", "body", "options", "answer", "solution", "score"):
            self.assertIn(key, q)

    def test_similar_question_errors_exclude_and_seed_determinism(self):
        for bad_url in (
            "/api/question/similar",
            "/api/question/similar?uid=GK-2024-new_gaokao_paper_1-01&seed=abc",
            "/api/question/similar?uid=GK-2024-new_gaokao_paper_1-01&seed=1.5",
        ):
            with self.subTest(url=bad_url):
                st, _, _ = self.req("GET", bad_url)
                self.assertEqual(st, 400)

        st404, _, _ = self.req("GET", "/api/question/similar?uid=DOES_NOT_EXIST_999")
        self.assertEqual(st404, 404)

        # Deterministic seed + repeated & comma-separated exclude
        st1, _, raw1 = self.req(
            "GET",
            "/api/question/similar?uid=GK-2024-new_gaokao_paper_1-01&seed=123",
        )
        self.assertEqual(st1, 200)
        first_uid = json.loads(raw1.decode("utf-8"))["question"]["uid"]

        st2, _, raw2 = self.req(
            "GET",
            "/api/question/similar?uid=GK-2024-new_gaokao_paper_1-01&seed=123",
        )
        self.assertEqual(st2, 200)
        self.assertEqual(json.loads(raw2.decode("utf-8"))["question"]["uid"], first_uid)

        st3, _, raw3 = self.req(
            "GET",
            f"/api/question/similar?uid=GK-2024-new_gaokao_paper_1-01&exclude={first_uid},GK-2024-new_gaokao_paper_1-02&exclude=GK-2024-new_gaokao_paper_1-03&seed=123",
        )
        self.assertEqual(st3, 200)
        picked_uid = json.loads(raw3.decode("utf-8"))["question"]["uid"]
        self.assertNotIn(picked_uid, {first_uid, "GK-2024-new_gaokao_paper_1-02", "GK-2024-new_gaokao_paper_1-03"})

    def test_compose_404_cases(self):
        for payload in (
            {"preset": "full_paper", "paper_id": "P-DOES-NOT-EXIST-999"},
            {"preset": "topic_drill", "category": "不存在的专题XYZ"},
        ):
            with self.subTest(payload=payload):
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                st, _, raw = self.req("POST", "/api/compose", body=body)
                self.assertEqual(st, 404)
                self.assertIn("error", json.loads(raw.decode("utf-8")))

    def test_post_non_compose_routes_and_content_length_validation(self):
        for route in ("/api/health", "/api/questions", "/api/unknown"):
            with self.subTest(route=route):
                st, hdrs, _ = self.req("POST", route, body=b"{}")
                self.assertEqual(st, 404)
                self.assertEqual(hdrs.get("access-control-allow-origin"), "*")

        st_non_api, hdrs_non_api, _ = self.req("POST", "/", body=b"{}")
        self.assertEqual(st_non_api, 404)
        self.assertNotIn("access-control-allow-origin", hdrs_non_api)

        bad_raw_requests = [
            b"POST /api/compose HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: abc\r\nConnection: close\r\n\r\n{}",
            b"POST /api/compose HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n{}",
            b"POST /api/compose HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: 2\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}",
            b"POST /api/compose HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        ]
        for raw_req in bad_raw_requests:
            resp_text = self._raw_socket_request(raw_req)
            self.assertTrue(
                resp_text.startswith("HTTP/1.1 400") or resp_text.startswith("HTTP/1.0 400"),
                f"Expected HTTP 400, got: {resp_text[:120]}",
            )

    def test_trailing_slashes_on_api_routes(self):
        st_h, _, raw_h = self.req("GET", "/api/health/")
        self.assertEqual(st_h, 200)
        self.assertEqual(json.loads(raw_h.decode("utf-8"))["status"], "ok")

        st_p, _, raw_p = self.req("GET", "/api/papers/?limit=2")
        self.assertEqual(st_p, 200)
        self.assertEqual(len(json.loads(raw_p.decode("utf-8"))["papers"]), 2)

    def test_local_static_etag_304_cdn_redirect_and_case_insensitive_image(self):
        # 1. Static file ETag 304 without CORS
        st, hdrs, raw = self.req("GET", "/style.css")
        self.assertEqual(st, 200)
        self.assertNotIn("access-control-allow-origin", hdrs)
        etag = hdrs.get("etag")
        self.assertTrue(etag)
        st304, hdrs304, raw304 = self.req("GET", "/style.css", headers={"If-None-Match": etag})
        self.assertEqual(st304, 304)
        self.assertEqual(len(raw304), 0)
        self.assertNotIn("access-control-allow-origin", hdrs304)

        # 2. 307 CDN redirect on missing image (both /img/ and /img_repaint/)
        for sub, rel in (("img", "nonexistent_dir/missing_fig_999.png"), ("img_repaint", "nonexistent_dir/missing_fig_999.png")):
            st_r, hdrs_r, raw_r = self.req("GET", f"/{sub}/{rel}")
            self.assertEqual(st_r, 307)
            self.assertEqual(hdrs_r.get("location"), f"{server.CDN_BASE_URL}/{sub}/{rel}")
            self.assertNotIn("access-control-allow-origin", hdrs_r)
            self.assertEqual(len(raw_r), 0)

        # 3. Case-insensitive image lookup against real IMAGE_CASE_MAP
        self.assertGreater(len(server.IMAGE_CASE_MAP), 0)
        sample_rel = next(iter(server.IMAGE_CASE_MAP.values()))
        swapped_rel = sample_rel.upper()
        st_i, hdrs_i, raw_i = self.req("GET", f"/img/{swapped_rel}")
        self.assertEqual(st_i, 200)
        self.assertNotIn("access-control-allow-origin", hdrs_i)
        expected_bytes = (server.IMG_DIR / sample_rel).read_bytes()
        self.assertEqual(raw_i, expected_bytes)


class TestR4DeploymentAndSQLiteContract(unittest.TestCase):
    def test_sqlite_ro_journal_integrity_fk_indexes_and_fts(self):
        with closing(get_db()) as conn:
            journal = conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
            self.assertEqual(journal, "delete")

            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            self.assertEqual(integrity, "ok")

            fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
            self.assertEqual(len(fk_errors), 0)

            index_names = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL"
                ).fetchall()
            }
            expected_indexes = {
                "idx_papers_year_prov",
                "idx_questions_filter",
                "idx_questions_paper_num",
                "idx_questions_province",
                "idx_questions_section",
            }
            self.assertTrue(expected_indexes.issubset(index_names), f"Missing indexes: {expected_indexes - index_names}")

            fts_hits = conn.execute(
                "SELECT uid FROM questions_fts WHERE questions_fts MATCH '导数' LIMIT 3"
            ).fetchall()
            self.assertGreater(len(fts_hits), 0)

    def test_api_index_subclasses_api_only_handler(self):
        self.assertTrue(issubclass(vercel_api.handler, server.GaokaoAPIHandler))
        self.assertFalse(issubclass(vercel_api.handler, server.GaokaoMathHandler))

    def test_vercel_json_rewrites_align_with_allowed_routes(self):
        cfg = json.loads((WORKSPACE / "vercel.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg.get("version"), 2)
        self.assertEqual(cfg.get("functions", {}).get("api/index.py", {}).get("maxDuration"), 10)

        rewrites = cfg.get("rewrites", [])
        rewrite_map = {r["source"]: r["destination"] for r in rewrites}
        self.assertEqual(rewrite_map.get("/img/(.*)"), f"{server.CDN_BASE_URL}/img/$1")
        self.assertEqual(rewrite_map.get("/img_repaint/(.*)"), f"{server.CDN_BASE_URL}/img_repaint/$1")
        self.assertEqual(rewrite_map.get("/api/(.*)"), "/api/index.py?__route__=$1")

        api_rewrites = [r for r in rewrites if r["source"].startswith("/api/")]
        self.assertEqual(api_rewrites[-1]["source"], "/api/(.*)")
        for r in api_rewrites[:-1]:
            dest = r["destination"]
            parsed = urllib.parse.urlsplit(dest)
            self.assertEqual(parsed.path, "/api/index.py")
            qs = urllib.parse.parse_qs(parsed.query)
            route_val = qs.get("__route__", [""])[0]
            self.assertIn(route_val, server.ALLOWED_API_ROUTES, f"vercel.json route {route_val!r} not in ALLOWED_API_ROUTES")

    def test_vercelignore_and_zero_third_party_requirements(self):
        ignore_lines = {
            line.strip()
            for line in (WORKSPACE / ".vercelignore").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        for required_exclude in (
            "普通高考/",
            "春季高考/",
            "latex_source/",
            "data_overrides/",
            "scripts/",
            "tests/",
            "docs/",
            "node_modules/",
        ):
            self.assertIn(required_exclude, ignore_lines)

        req_lines = [
            line.strip()
            for line in (WORKSPACE / "requirements.txt").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertEqual(req_lines, [], f"Expected zero third-party runtime dependencies, found: {req_lines}")


class TestM3LazyInitAndParity(unittest.TestCase):
    def test_lazy_image_case_map_cold_start_and_concurrent_access(self):
        probe_code = """
import concurrent.futures
import json
import api.index
import server

assert "IMAGE_CASE_MAP" not in server.__dict__, "IMAGE_CASE_MAP eagerly populated"
assert "IMAGE_REPAINT_CASE_MAP" not in server.__dict__, "IMAGE_REPAINT_CASE_MAP eagerly populated"
assert server._image_case_map is None
assert server._image_repaint_case_map is None

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    img_futs = [pool.submit(server.get_image_case_map) for _ in range(8)]
    rep_futs = [pool.submit(server.get_image_repaint_case_map) for _ in range(8)]
    img_maps = [f.result() for f in img_futs]
    rep_maps = [f.result() for f in rep_futs]

assert len({id(m) for m in img_maps}) == 1
assert len({id(m) for m in rep_maps}) == 1
assert len(img_maps[0]) > 0
assert len(rep_maps[0]) > 0
assert server.IMAGE_CASE_MAP is img_maps[0]
assert server.IMAGE_REPAINT_CASE_MAP is rep_maps[0]
print(json.dumps({"img": len(img_maps[0]), "repaint": len(rep_maps[0])}))
"""
        proc = subprocess.run(
            [sys.executable, "-c", probe_code],
            cwd=str(WORKSPACE),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, f"Subprocess failed:\n{proc.stderr}")
        counts = json.loads(proc.stdout.strip())
        self.assertGreater(counts["img"], 0)
        self.assertGreater(counts["repaint"], 0)

    def test_compose_and_similar_projection_hydration_parity(self):
        preset_cases = [
            {"preset": "new_gaokao_standard", "seed": 42},
            {"preset": "high_order_focus", "seed": 42},
            {"preset": "full_paper", "paper_id": "P-2024-new_gaokao_paper_1", "seed": 42},
            {"preset": "timed_objective", "seed": 42},
            {"preset": "topic_drill", "category": "函数与导数", "count": 6, "seed": 42},
        ]
        self.assertEqual({c["preset"] for c in preset_cases}, set(VALID_PRESETS))

        with closing(get_db()) as conn:
            for params in preset_cases:
                with self.subTest(preset=params["preset"]):
                    res_a = compose_paper(conn, params)
                    res_b = compose_paper(conn, params)
                    self.assertEqual(res_a, res_b)
                    self.assertGreater(len(res_a["questions"]), 0)
                    for q in res_a["questions"]:
                        self.assertIsInstance(q["options"], list)
                        self.assertIsInstance(q["subtags"], list)
                        self.assertIsInstance(q["methods"], list)
                        self.assertIsInstance(q["adaptation"], dict)
                        self.assertIsInstance(q["images"], list)
                        self.assertGreater(len(q["subtags"]), 0)
                        if params["preset"] not in ("new_gaokao_standard", "timed_objective"):
                            direct = get_question_by_uid(conn, q["uid"])
                            for field in ("options", "subtags", "methods", "adaptation", "images"):
                                self.assertEqual(q[field], direct[field])

            sim_a = get_similar_question(conn, "GK-2024-new_gaokao_paper_1-01", seed=42)
            sim_b = get_similar_question(conn, "GK-2024-new_gaokao_paper_1-01", seed=42)
            self.assertEqual(sim_a, sim_b)
            sq = sim_a["question"]
            direct_sq = get_question_by_uid(conn, sq["uid"])
            for field in ("options", "subtags", "methods", "adaptation", "images"):
                self.assertEqual(sq[field], direct_sq[field])
            self.assertIsInstance(sq["options"], list)
            self.assertIsInstance(sq["subtags"], list)
            self.assertIsInstance(sq["methods"], list)
            self.assertIsInstance(sq["adaptation"], dict)
            self.assertIsInstance(sq["images"], list)


if __name__ == "__main__":
    unittest.main()
