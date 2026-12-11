import pathlib
import sys
import types
import unittest
from decimal import Decimal
from unittest.mock import patch

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from api.city_routes import _format_property
from api.populate_cities import (
    enrich_minneapolis_from_official_parcels_and_geocodes,
    sanitize_city_coordinates,
)
from api.shared_utils import sanitize_jurisdiction_coordinates


class _FakeCursor:
    def __init__(self, mn_rows):
        self._mn_rows = mn_rows
        self._fetchone = None
        self._fetchall = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        sql_s = str(sql)
        if "to_regclass('public.mn_properties')" in sql_s:
            self._fetchone = (True,)
            self._fetchall = []
        elif "FROM mn_properties" in sql_s:
            self._fetchall = list(self._mn_rows)
            self._fetchone = None
        else:
            self._fetchone = None
            self._fetchall = []

    def fetchone(self):
        return self._fetchone

    def fetchall(self):
        return self._fetchall


class _FakeConn:
    def __init__(self, mn_rows):
        self._mn_rows = mn_rows

    def cursor(self, *args, **kwargs):
        return _FakeCursor(self._mn_rows)

    def rollback(self):
        pass

    def commit(self):
        pass


class TestCoordinateSanitization(unittest.TestCase):
    def test_sanitize_jurisdiction_coordinates_rejects_sentinels_and_outliers(self):
        invalid = [
            (0.0, 0.0),
            (Decimal("0.0"), Decimal("0.0")),
            (-1.0, -1.0),
            (44.98, 0.0),
            (0.0, -93.23),
            (None, -93.23),
            (44.98, None),
            (float("nan"), -93.23),
            (44.98, float("inf")),
            (True, False),
            ("not-a-float", "-93.23"),
            # Outside Minneapolis bounds
            (41.88, -87.63),
            (44.80, -93.25),
            (44.98, -93.05),
        ]
        for lat, lon in invalid:
            with self.subTest(lat=lat, lon=lon):
                self.assertEqual(sanitize_jurisdiction_coordinates(lat, lon, "minneapolis"), (None, None))
                self.assertEqual(sanitize_city_coordinates(lat, lon, "minneapolis"), (None, None))

        self.assertEqual(
            sanitize_jurisdiction_coordinates(Decimal("44.989821"), Decimal("-93.234206"), "minneapolis"),
            (44.989821, -93.234206),
        )

    def test_city_routes_format_property_scrubs_sentinel_coords(self):
        bad_row = {
            "bbl": "2402924120043",
            "address": "1203 TALMAGE AVE SE",
            "latitude": Decimal("0.0"),
            "longitude": Decimal("0.0"),
        }
        formatted_bad = _format_property(bad_row, city="minneapolis")
        self.assertIsNone(formatted_bad["latitude"])
        self.assertIsNone(formatted_bad["longitude"])

        good_row = {
            "bbl": "2402924120043",
            "address": "1203 TALMAGE AVE SE",
            "latitude": Decimal("44.989821"),
            "longitude": Decimal("-93.234206"),
        }
        formatted_good = _format_property(good_row, city="minneapolis")
        self.assertEqual(formatted_good["latitude"], 44.989821)
        self.assertEqual(formatted_good["longitude"], -93.234206)

    def test_populate_cities_defines_minneapolis_enrichment_once(self):
        src = (REPO_ROOT / "api" / "populate_cities.py").read_text(encoding="utf-8")
        self.assertEqual(
            src.count("def enrich_minneapolis_from_official_parcels_and_geocodes("),
            1,
        )

    def test_enrich_minneapolis_from_official_parcels_and_credible_geocoder_only(self):
        mn_rows = [
            # Valid APN match
            ("MN-HEN-2402924120043", "1203 TALMAGE AVE S E", 450000, 1924, 44.989821, -93.234206),
            # Valid unit-suffixed address match
            ("MN-HEN-3302924330181", "1710 LAKE ST W UNIT A", 320000, 1915, 44.948648, -93.304008),
            # Bad sentinel coords in mn_properties must NOT be copied
            ("MN-HEN-9999999999999", "999 BAD ST", 100000, 1900, 0.0, 0.0),
        ]
        props = [
            {
                "bbl": "2402924120043",
                "address": "1203 TALMAGE AVE SE",
                "latitude": 0.0,
                "longitude": 0.0,
                "assessed_total": None,
                "year_built": None,
            },
            {
                "bbl": "3302924330179",
                "address": "1710 LAKE ST W",
                "latitude": 0.0,
                "longitude": 0.0,
                "assessed_total": None,
                "year_built": None,
            },
            {
                "bbl": "240292414AAAB",
                "address": "936 15TH AVE SE",
                "latitude": 0.0,
                "longitude": 0.0,
                "assessed_total": None,
                "year_built": None,
            },
            {
                "bbl": "9999999999999",
                "address": "999 BAD ST",
                "latitude": 0.0,
                "longitude": 0.0,
                "assessed_total": None,
                "year_built": None,
            },
        ]

        # Without geocoder: unmatched rows must stay None (never fabricated).
        no_geo_props = [dict(p) for p in props]
        stats_no_geo = enrich_minneapolis_from_official_parcels_and_geocodes(
            _FakeConn(mn_rows),
            properties=no_geo_props,
            allow_geocoder=False,
            update_db=False,
        )
        self.assertEqual(stats_no_geo["sanitized_bad_coords"], 4)
        self.assertEqual(stats_no_geo["coords_from_hennepin"], 2)
        self.assertEqual((no_geo_props[0]["latitude"], no_geo_props[0]["longitude"]), (44.989821, -93.234206))
        self.assertEqual(no_geo_props[0]["assessed_total"], 450000.0)
        self.assertEqual(no_geo_props[0]["year_built"], 1924)
        self.assertEqual((no_geo_props[1]["latitude"], no_geo_props[1]["longitude"]), (44.948648, -93.304008))
        self.assertIsNone(no_geo_props[2]["latitude"])
        self.assertIsNone(no_geo_props[2]["longitude"])
        self.assertIsNone(no_geo_props[3]["latitude"])

        # With mocked geocoder: credible in-bounds match is accepted; bogus match is rejected.
        fake_geo_mod = types.ModuleType("api.geocoding_utils")

        def _fake_census(query):
            if query.startswith("936 15TH AVE SE"):
                return (44.986107, -93.230296, "936 15TH AVE SE, MINNEAPOLIS, MN, 55414")
            return (0.0, 0.0, None)

        def _fake_nominatim(query):
            # Out-of-bounds return must be rejected by sanitize_city_coordinates
            return (41.88, -87.63, "999 BAD ST, CHICAGO, IL")

        fake_geo_mod.geocode_census = _fake_census
        fake_geo_mod.geocode_nominatim = _fake_nominatim
        fake_geo_mod.is_geocode_match_credible = lambda q, norm: bool(norm and "936" in norm)

        geo_props = [dict(p) for p in props]
        with patch.dict(sys.modules, {"api.geocoding_utils": fake_geo_mod}):
            stats_geo = enrich_minneapolis_from_official_parcels_and_geocodes(
                _FakeConn(mn_rows),
                properties=geo_props,
                allow_geocoder=True,
                update_db=False,
            )
        self.assertEqual(stats_geo["coords_from_geocoder"], 1)
        self.assertEqual((geo_props[2]["latitude"], geo_props[2]["longitude"]), (44.986107, -93.230296))
        self.assertIsNone(geo_props[3]["latitude"])
        self.assertIsNone(geo_props[3]["longitude"])

    def test_unify_minneapolis_into_mn_sanitizes_coords(self):
        src = (REPO_ROOT / "states" / "ingest_spot_bonus_states.py").read_text(encoding="utf-8")
        self.assertIn("sanitize_jurisdiction_coordinates", src)


if __name__ == "__main__":
    unittest.main()
