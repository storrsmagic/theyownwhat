import datetime as dt
import json
import os
import re
import subprocess
import sys
import unittest
from contextlib import contextmanager
from html import unescape as html_unescape
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET

from PIL import Image
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import api.seo_routes as seo_routes


def _load_frontend_seo_routes():
    script = (
        "import { SEO_ROUTES, DATASET_PATHS } from './frontend/src/seo/routes.js';"
        "console.log(JSON.stringify({ SEO_ROUTES, DATASET_PATHS }));"
    )
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=str(REPO_ROOT),
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(proc.stdout)


class _FakeCursor:
    def __init__(self, kv_rows, status_row):
        self._kv_rows = kv_rows
        self._status_row = status_row
        self._mode = None

    def execute(self, sql, params=None):
        if "FROM kv_cache" in sql:
            self._mode = "kv"
        elif "FROM data_source_status" in sql:
            self._mode = "status"
        else:
            self._mode = None

    def fetchall(self):
        if self._mode == "kv":
            return self._kv_rows
        return []

    def fetchone(self):
        if self._mode == "status":
            return self._status_row
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakeConn:
    def __init__(self, kv_rows, status_row):
        self._kv_rows = kv_rows
        self._status_row = status_row

    def cursor(self):
        return _FakeCursor(self._kv_rows, self._status_row)


class TestSeoSitemapAndMetadata(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = _load_frontend_seo_routes()
        cls.seo_routes = data["SEO_ROUTES"]
        cls.dataset_paths = data["DATASET_PATHS"]

    def test_canonical_sitemap_parity_and_xml_well_formed(self):
        frontend_paths = [r["path"] for r in self.seo_routes]
        backend_paths = [p for p, _ in seo_routes.CANONICAL_SITEMAP_ROUTES]
        self.assertEqual(frontend_paths, backend_paths)
        self.assertEqual(len(backend_paths), 22)

        sample_dates = {p: "2026-12-08" for p in backend_paths}
        xml_str = seo_routes.build_sitemap_xml(lastmods=sample_dates)
        root = ET.fromstring(xml_str)
        ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        urls = root.findall("sm:url", ns)
        self.assertEqual(len(urls), 22)
        locs = [u.find("sm:loc", ns).text for u in urls]
        self.assertEqual(locs, [f"https://theyownwhat.net{p}" for p in backend_paths])
        for u in urls:
            lastmod = u.find("sm:lastmod", ns).text
            self.assertRegex(lastmod, r"^\d{4}-\d{2}-\d{2}$")

    def test_fetch_jurisdiction_lastmods_and_db_fallback(self):
        kv_rows = [
            ("city_stats:v2:ny", dt.datetime(2026, 12, 5, 12, 0, tzinfo=dt.timezone.utc)),
            ("city_stats:v2:fl", dt.datetime(2026, 12, 7, 10, 0, tzinfo=dt.timezone.utc)),
            ("landing_snapshot:v1", dt.datetime(2026, 12, 6, 8, 0, tzinfo=dt.timezone.utc)),
        ]
        status_row = (
            dt.datetime(2026, 12, 8, 6, 0, tzinfo=dt.timezone.utc),
            dt.datetime(2026, 12, 4, 6, 0, tzinfo=dt.timezone.utc),
        )

        def fake_gen():
            yield _FakeConn(kv_rows, status_row)

        with patch.object(seo_routes, "get_db_connection", fake_gen), patch.object(
            seo_routes, "_utc_today", return_value=dt.date(2026, 12, 9)
        ):
            dates = seo_routes._fetch_jurisdiction_lastmods()
            self.assertEqual(dates["/ny"], "2026-12-05")
            self.assertEqual(dates["/fl"], "2026-12-07")
            self.assertEqual(dates["/ct"], "2026-12-08")
            self.assertEqual(dates["/"], "2026-12-08")

        def broken_gen():
            raise RuntimeError("DB down")
            yield  # pragma: no cover

        with patch.object(seo_routes, "get_db_connection", broken_gen):
            seo_routes._CACHED_XML = None
            seo_routes._CACHED_AT = 0.0
            xml_str = seo_routes.get_cached_sitemap_xml(force_refresh=True)
            root = ET.fromstring(xml_str)
            self.assertEqual(len(root), 22)

    def test_fastapi_sitemap_endpoint(self):
        from fastapi import FastAPI

        app = FastAPI()
        app.include_router(seo_routes.router)
        client = TestClient(app)
        with patch.object(
            seo_routes,
            "_fetch_jurisdiction_lastmods",
            return_value={p: "2026-12-09" for p, _ in seo_routes.CANONICAL_SITEMAP_ROUTES},
        ):
            seo_routes._CACHED_XML = None
            seo_routes._CACHED_AT = 0.0
            resp = client.get("/api/sitemap.xml")
            self.assertEqual(resp.status_code, 200)
            self.assertIn("application/xml", resp.headers.get("content-type", ""))
            self.assertEqual(resp.headers.get("cache-control"), "public, max-age=3600")
            root = ET.fromstring(resp.text)
            self.assertEqual(len(root), 22)

    def test_prerendered_dist_html_files(self):
        dist_dir = REPO_ROOT / "frontend" / "dist"
        self.assertTrue(dist_dir.is_dir(), "frontend/dist must exist")

        titles = set()
        for route in self.seo_routes:
            html_path = dist_dir / route["file"]
            self.assertTrue(html_path.is_file(), f"Missing prerendered file: {html_path}")
            html = html_path.read_text(encoding="utf-8")

            title_match = re.search(r"<title>(.*?)</title>", html, re.S)
            self.assertIsNotNone(title_match, route["file"])
            title_text = title_match.group(1)
            self.assertNotIn(title_text, titles, f"Duplicate title on {route['file']}")
            titles.add(title_text)

            desc_match = re.search(r'<meta\s+name="description"\s+content="([^"]*)"', html)
            self.assertIsNotNone(desc_match, route["file"])
            self.assertLessEqual(len(desc_match.group(1)), 165, route["file"])
            self.assertGreaterEqual(len(desc_match.group(1)), 80, route["file"])

            kw_match = re.search(r'<meta\s+name="keywords"\s+content="([^"]*)"', html)
            self.assertIsNotNone(kw_match, route["file"])
            kw_content = html_unescape(kw_match.group(1))
            self.assertIn("find real owner behind LLC", kw_content, route["file"])
            self.assertIn("shell company landlord lookup", kw_content, route["file"])
            if route["key"] != "LANDING":
                self.assertIn(f"{route['name']} LLC owner lookup", kw_content, route["file"])

            expected_canonical = f"https://theyownwhat.net{route['path']}"
            self.assertIn(f'<link rel="canonical" href="{expected_canonical}" />', html)
            self.assertIn('<meta property="og:image" content="https://theyownwhat.net/og-image.png" />', html)
            self.assertIn('<meta name="twitter:card" content="summary_large_image" />', html)

            ld_match = re.search(
                r'<script\s+type="application/ld\+json"\s+id="seo-jsonld">(.*?)</script>',
                html,
                re.S,
            )
            self.assertIsNotNone(ld_match, route["file"])
            ld = json.loads(ld_match.group(1))
            nodes = ld.get("@graph", [])
            types = {node.get("@type") for node in nodes}
            if route["key"] == "LANDING":
                self.assertTrue({"WebSite", "Organization", "DataCatalog"}.issubset(types))
                for node in nodes:
                    if node.get("@type") in {"WebSite", "DataCatalog"}:
                        self.assertIn("find real owner behind LLC", node.get("keywords", []))
            else:
                self.assertTrue({"Dataset", "WebPage", "BreadcrumbList"}.issubset(types))
                for node in nodes:
                    if node.get("@type") == "Dataset":
                        self.assertIn("find real owner behind LLC", node.get("keywords", []))

            root_match = re.search(r'<div id="root">(.*?)</div>', html, re.S)
            self.assertIsNotNone(root_match, route["file"])
            root_html = root_match.group(1)
            self.assertIn("<h1", root_html)
            self.assertIn('href="/ct"', root_html)

        not_found = (dist_dir / "404.html").read_text(encoding="utf-8")
        self.assertIn('<meta name="robots" content="noindex, nofollow" />', not_found)
        self.assertNotIn('<meta name="keywords"', not_found)
        self.assertNotIn('<link rel="canonical"', not_found)

    def test_public_assets_and_manifest(self):
        pub_dir = REPO_ROOT / "frontend" / "public"
        self.assertTrue((pub_dir / "favicon.ico").is_file())
        self.assertTrue((pub_dir / "favicon.svg").is_file())
        self.assertTrue((pub_dir / "robots.txt").is_file())
        self.assertFalse((pub_dir / "vite.svg").exists())

        with Image.open(pub_dir / "og-image.png") as im:
            self.assertEqual(im.size, (1200, 630))
        with Image.open(pub_dir / "apple-touch-icon.png") as im:
            self.assertEqual(im.size, (180, 180))

        manifest = json.loads((pub_dir / "site.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual(manifest["name"], "they own WHAT??")
        self.assertEqual(manifest["start_url"], "/")
        self.assertEqual(len(manifest["icons"]), 2)

    def test_nginx_conf_redirects_and_canonical_slugs(self):
        nginx_text = (REPO_ROOT / "nginx.conf").read_text(encoding="utf-8")
        for legacy, target in [
            ("/nyc", "/ny"),
            ("/boston", "/ma"),
            ("/miami", "/fl"),
            ("/chicago", "/il"),
            ("/minneapolis", "/mn"),
        ]:
            self.assertIn(f"return 301 {target}$is_args$args;", nginx_text)
            self.assertIn(legacy.lstrip("/"), nginx_text)

        canonical_slugs = sorted(
            {r["path"].lstrip("/") for r in self.seo_routes if r["path"] != "/"}
        )
        for slug in canonical_slugs:
            self.assertIn(slug, nginx_text)


if __name__ == "__main__":
    unittest.main()
