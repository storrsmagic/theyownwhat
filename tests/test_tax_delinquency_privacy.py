#!/usr/bin/env python3
"""
tests/test_tax_delinquency_privacy.py
=====================================
Verifies the strict business-owned-only privacy guardrail for municipal tax
delinquency data across shared helpers, PostgreSQL tables, and live API routes.
"""

import json
import os
import sys
import unittest
import urllib.request

import psycopg2
from psycopg2.extras import RealDictCursor

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from api.shared_utils import is_business_owned_parcel, looks_like_person_owner

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://user:password@localhost:5432/ctdata")
API_BASE = os.environ.get("API_BASE_URL", "http://ctdata_api:8000")


class TestTaxDelinquencyPrivacyAndIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url = DATABASE_URL
        if "@ctdata_db" in url and not os.path.exists("/.dockerenv"):
            url = url.replace("@ctdata_db", "@127.0.0.1")
        cls.conn = psycopg2.connect(url)

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "conn", None):
            cls.conn.close()

    def test_business_owned_parcel_classifier(self):
        """Individual owners, personal/family living trusts, estates, and public/religious entities must NEVER pass."""
        must_reject = [
            "",
            None,
            "JOHN SMITH",
            "BASKERVILLE JOANN",
            "LE JOHN HOANG & LE NANCY HA",
            "MUHAMMAD, ANNA AVON",
            "ANASTASIA PLESKUN LIVING TRUST DATED",
            "SMITH FAMILY REVOCABLE TRUST",
            "ESTATE OF JOHN DOE",
            "HEIRS OF MARY JANE",
            "CITY OF BALTIMORE",
            "ST MARY CATHOLIC CHURCH",
            "HOUSING AUTHORITY OF BALTIMORE CITY",
        ]
        for owner in must_reject:
            self.assertFalse(
                is_business_owned_parcel(owner),
                f"Expected non-business owner {owner!r} to be rejected from tax delinquency display",
            )

        must_accept = [
            "156 E 178 LLC",
            "MAGIC PROPERTY MANAGEMENT LLC",
            "NORTH AVE MARKET LLC",
            "WHITE CARR DEVELOPMENT GROUP, LLC, THE",
            "ACME REALTY CORP",
            "16 SE 2ND STREET DOWNTOWN & INVESTMENT LLC",
            "HARBOR HOLDINGS INC",
            "WESTSIDE APARTMENTS LP",
        ]
        for owner in must_accept:
            self.assertTrue(
                is_business_owned_parcel(owner),
                f"Expected corporate/business owner {owner!r} to pass business-owned parcel check",
            )

    def test_no_individual_owned_parcels_flagged_in_db(self):
        """Verify ZERO individual-owned parcels have tax_delinquent=TRUE in any enriched jurisdiction."""
        for city in ("baltimore", "nyc", "philadelphia", "miami", "fl", "ny"):
            with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
                if city == "ny":
                    cur.execute(
                        """
                        SELECT s.bbl, COALESCE(np.owner_name, nycp.owner_name) AS owner_name
                        FROM public.ny_bbl_stats s
                        LEFT JOIN public.ny_properties np ON np.bbl = s.bbl
                        LEFT JOIN public.nyc_properties nycp ON nycp.bbl = s.bbl
                        WHERE COALESCE(s.tax_delinquent, FALSE) = TRUE
                          AND (np.bbl IS NOT NULL OR nycp.bbl IS NOT NULL)
                        """
                    )
                else:
                    cur.execute(
                        f"""
                        SELECT p.bbl, p.owner_name
                        FROM public.{city}_bbl_stats s
                        JOIN public.{city}_properties p ON p.bbl = s.bbl
                        WHERE COALESCE(s.tax_delinquent, FALSE) = TRUE
                        """
                    )
                rows = cur.fetchall()
            self.assertGreater(
                len(rows), 0,
                f"Expected >0 business-owned tax-delinquent parcels in {city}_bbl_stats",
            )
            leaked_people = [
                r for r in rows
                if looks_like_person_owner(r["owner_name"] or "")
            ]
            self.assertEqual(
                leaked_people[:10], [],
                f"[{city}] Found {len(leaked_people)} individual-owned parcel(s) with tax_delinquent=TRUE: {leaked_people[:5]}",
            )

    def test_live_api_stats_and_business_only_flag(self):
        """Verify /api/{city}/stats exposes tax_delinquency with business_owned_only=True."""
        for city in ("baltimore", "nyc", "philadelphia", "miami", "fl", "ny"):
            req = urllib.request.urlopen(f"{API_BASE}/api/{city}/stats", timeout=75)
            payload = json.loads(req.read().decode("utf-8"))
            td = payload.get("tax_delinquency") or {}
            self.assertTrue(td.get("source_available"), f"[{city}] Expected tax_delinquency.source_available=True")
            self.assertTrue(td.get("business_owned_only"), f"[{city}] Expected tax_delinquency.business_owned_only=True")
            self.assertGreater(td.get("business_parcels_delinquent", 0), 0, f"[{city}] Expected >0 delinquent business parcels")
            self.assertIn("business-owned", (td.get("scope_note") or "").lower())


if __name__ == "__main__":
    unittest.main()
