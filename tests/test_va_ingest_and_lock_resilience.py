#!/usr/bin/env python3
"""
Regression tests for:
  1. Virginia (`va`) VGIN LocalSchemas column mapping & blank/flag improvement guards
     (`_build_va_col_map`, `_column_has_numeric_values`, `_combine_imp_values`) and
     zero-lock `va_properties_staging` partition swap.
  2. Lock-free idempotency in `api/nationwide_schema.py::ensure_jurisdiction_partition`
     when `{jur}_*` partitions, defaults, and indexes already exist.
  3. Transaction lock release before heal subprocesses in
     `scripts/run_jurisdiction_battery.py::run_source_only_cmd`.
  4. Lock-timeout fallback resilience in `api/main.py::_calculate_completeness_matrix`
     so one locked partition cannot crash `/api/completeness`.
"""

import inspect
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
import psycopg2

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import api.main as api_main
import api.nationwide_schema as nationwide_schema
import scripts.run_jurisdiction_battery as battery
import states.ingest_statewide_parcels as statewide_ingest
import states.ingest_va_parcels as va_ingest


class TestVAVGINSchemaAndStaging(unittest.TestCase):
    def test_build_va_col_map_handles_mlnam_amname_and_vision_prc_ttl_variants(self):
        # Amherst County: MLNAM, MFNAM, ParcelAddr, MTOTB + MIMPRV
        amherst_fields = [
            "OBJECTID", "MAP", "GPIN", "MLNAM", "MFNAM", "ParcelAddr",
            "OwnerAddre", "OwnerAdd_1", "MTOTB", "MIMPRV", "MTOTLD", "MTOTPR",
            "MYRBLT", "MSELLP", "VGIN_QPID", "VGIN_Locality_Name",
        ]
        own_am = va_ingest._pick_col(amherst_fields, va_ingest.OWNER1_PRIORITY)
        self.assertEqual(own_am, "MLNAM")
        cmap_am = va_ingest._build_va_col_map(amherst_fields, own_am)
        self.assertEqual(cmap_am["own2"], "MFNAM")
        self.assertEqual(cmap_am["site_full"], "ParcelAddr")
        self.assertEqual(cmap_am["impval"], "MTOTB")
        self.assertEqual(cmap_am["impval_extra"], "MIMPRV")
        self.assertEqual(cmap_am["totval"], "MTOTPR")

        # King and Queen County: AMNAME, ParcelAddr, SumImprove, SumTotalVa
        kq_fields = [
            "Parcel_ID", "ParcelAddr", "OwnerAddre", "OwnerAdd_1", "AMNAME",
            "SumTotalVa", "SumImprove", "SumLandVal", "VGIN_QPID", "VGIN_Locality_Name",
        ]
        own_kq = va_ingest._pick_col(kq_fields, va_ingest.OWNER1_PRIORITY)
        self.assertEqual(own_kq, "AMNAME")
        cmap_kq = va_ingest._build_va_col_map(kq_fields, own_kq)
        self.assertEqual(cmap_kq["site_full"], "ParcelAddr")
        self.assertEqual(cmap_kq["impval"], "SumImprove")
        self.assertEqual(cmap_kq["totval"], "SumTotalVa")

        # New Kent County (Vision v8): SLH_IMPROV must NOT be treated as numeric improvement value
        nk_fields = [
            "GPIN", "OWN_NAME1", "OWN_NAME2", "REM_PRCL_L", "SLH_IMPROV",
            "PRC_TTL_AS", "PRC_TTL__1", "PRC_TTL__2", "PRC_TTL__3", "PRC_TTL__4", "PRC_TTL__5",
            "VGIN_QPID", "VGIN_Locality_Name",
        ]
        cmap_nk = va_ingest._build_va_col_map(nk_fields, "OWN_NAME1")
        self.assertEqual(cmap_nk["site_full"], "REM_PRCL_L")
        self.assertEqual(cmap_nk["impval"], "PRC_TTL__3")
        self.assertEqual(cmap_nk["lndval"], "PRC_TTL__4")
        self.assertEqual(cmap_nk["totval"], "PRC_TTL__5")
        self.assertNotIn("SLH_IMPROV", va_ingest.IMP_VAL_PRIORITY)

        # Powhatan County (Vision v7): PRC_TTL_AS = building, PRC_TTL__1 = land, PRC_TTL__3 = total
        pow_fields = [
            "GPIN", "REM_OWN_NA", "ParcelAddr", "PRC_TTL_AS", "PRC_TTL__1", "PRC_TTL__2", "PRC_TTL__3",
        ]
        cmap_pow = va_ingest._build_va_col_map(pow_fields, "REM_OWN_NA")
        self.assertEqual(cmap_pow["impval"], "PRC_TTL_AS")
        self.assertEqual(cmap_pow["impval_extra"], "PRC_TTL__2")
        self.assertEqual(cmap_pow["lndval"], "PRC_TTL__1")
        self.assertEqual(cmap_pow["totval"], "PRC_TTL__3")

        # Lexington City (Vision v7): PRC_TTL_AP = land, PRC_TTL__1 = building, PRC_TTL__3 = total
        lex_fields = [
            "OWN_NAME1", "REM_PRCL_L", "PRC_TTL_AP", "PRC_TTL__1", "PRC_TTL__2", "PRC_TTL__3",
        ]
        cmap_lex = va_ingest._build_va_col_map(lex_fields, "OWN_NAME1")
        self.assertEqual(cmap_lex["impval"], "PRC_TTL__1")
        self.assertEqual(cmap_lex["impval_extra"], "PRC_TTL__2")
        self.assertEqual(cmap_lex["lndval"], "PRC_TTL_AP")
        self.assertEqual(cmap_lex["totval"], "PRC_TTL__3")

    def test_blank_or_text_imp_column_does_not_trigger_vacant_pruning(self):
        # Pulaski & Radford have an all-blank BldgValue column; must NOT count as has_imp_col=True
        self.assertFalse(va_ingest._column_has_numeric_values(np.array([" ", "", None], dtype=object)))
        self.assertFalse(va_ingest._column_has_numeric_values(np.array(["V", "I", " "], dtype=object)))
        self.assertFalse(va_ingest._column_has_numeric_values(np.array([np.nan, np.nan], dtype=np.float64)))
        self.assertTrue(va_ingest._column_has_numeric_values(np.array([0.0, 125000.0], dtype=np.float64)))
        self.assertTrue(va_ingest._column_has_numeric_values(np.array(["0", "125000"], dtype=object)))

        self.assertEqual(va_ingest._combine_imp_values(180000.0, None), 180000.0)
        self.assertEqual(va_ingest._combine_imp_values(None, 25000.0), 25000.0)
        self.assertEqual(va_ingest._combine_imp_values(180000.0, 25000.0), 205000.0)
        self.assertIsNone(va_ingest._combine_imp_values(None, None))
        self.assertIsNone(va_ingest._combine_imp_values(0.0, 0.0))

    def test_ingest_virginia_uses_zero_lock_staging_swap(self):
        src = inspect.getsource(va_ingest.ingest_virginia)
        self.assertIn("va_properties_staging", src)
        self.assertIn("DETACH PARTITION public.va_properties", src)
        self.assertNotIn("TRUNCATE TABLE va_properties", src)

    def test_fetch_va_feed_with_db_fallback_preserves_existing_rows_on_outage(self):
        fake_cur = MagicMock()
        fake_cur.fetchall.return_value = [
            {"bbl": "VA-PRINCE_WILLIAM_COUNTY-1", "source_system": "VA_PRINCE_WILLIAM_CAMA"}
        ]
        fake_conn = MagicMock()
        fake_conn.cursor.return_value.__enter__.return_value = fake_cur

        def _failing_fetch():
            raise TimeoutError("gisweb.pwcva.gov timed out")

        rows = va_ingest._fetch_va_feed_with_db_fallback(
            fake_conn, "VA_PRINCE_WILLIAM_CAMA", _failing_fetch, min_live_rows=50_000
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["bbl"], "VA-PRINCE_WILLIAM_COUNTY-1")
        fake_conn.commit.assert_called_once()

    def test_arcgis_oid_minmax_falls_back_to_return_ids_only(self):
        ids_resp = MagicMock()
        ids_resp.json.return_value = {"objectIds": [10, 500, 250]}
        with (
            patch.object(
                statewide_ingest.requests,
                "get",
                side_effect=[TimeoutError("t1"), TimeoutError("t2"), TimeoutError("t3"), ids_resp],
            ),
            patch.object(statewide_ingest.time, "sleep"),
        ):
            lo, hi = statewide_ingest._arcgis_oid_minmax("https://example.invalid/query")
        self.assertEqual((lo, hi), (10, 500))


class TestNationwideSchemaAndBatteryLocks(unittest.TestCase):
    def test_ensure_jurisdiction_partition_skips_ddl_when_already_attached(self):
        fake_cur = MagicMock()
        fake_conn = MagicMock()
        fake_conn.cursor.return_value.__enter__.return_value = fake_cur

        with (
            patch.object(nationwide_schema, "ensure_opencorporates_tables"),
            patch.object(nationwide_schema, "ensure_nationwide_parent_tables"),
            patch.object(nationwide_schema, "_partition_has_default_and_indexes", return_value=True) as mock_chk,
        ):
            nationwide_schema.ensure_jurisdiction_partition(fake_conn, "va")

        self.assertEqual(mock_chk.call_count, 5)
        fake_cur.execute.assert_not_called()
        fake_conn.commit.assert_called_once()

    def test_run_source_only_cmd_commits_parent_conn_before_subprocess(self):
        fake_conn = MagicMock()
        fake_conn.closed = False
        events = []
        fake_conn.commit.side_effect = lambda: events.append("commit")

        proc_res = MagicMock(returncode=0, stdout="ok", stderr="")

        def _fake_run(*args, **kwargs):
            events.append("subprocess")
            return proc_res

        with patch.object(battery.subprocess, "run", side_effect=_fake_run):
            ok, out = battery.run_source_only_cmd(["echo", "ok"], "postgresql://x", release_conn=fake_conn)

        self.assertTrue(ok)
        self.assertEqual(out, "ok")
        self.assertEqual(events, ["commit", "subprocess"])


class TestCompletenessMatrixResilience(unittest.TestCase):
    def test_completeness_falls_back_per_city_on_lock_timeout(self):
        executed = []

        class FakeCursor:
            def __init__(self):
                self._mode = None
                self._city_val = None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, sql, params=None):
                s = " ".join(str(sql).split())
                executed.append(s)
                if "to_regclass" in s:
                    tbl = str((params or [""])[0])
                    self._mode = ("reg", tbl in ("public.ar_properties", "public.va_properties"))
                elif "UNION ALL" in s:
                    raise psycopg2.errors.LockNotAvailable("canceling statement due to lock timeout")
                elif "FROM va_properties" in s:
                    raise psycopg2.errors.LockNotAvailable("canceling statement due to lock timeout")
                elif "FROM ar_properties" in s:
                    self._mode = ("ar",)
                elif "FROM data_source_status" in s:
                    self._mode = ("ds",)
                elif "SET LOCAL lock_timeout" in s:
                    self._mode = ("noop",)
                else:
                    self._mode = ("empty",)

            def fetchone(self):
                if not self._mode:
                    return None
                if self._mode[0] == "reg":
                    return {"exists": self._mode[1]}
                if self._mode[0] == "ar":
                    return {
                        "town": "AR",
                        "total_properties": 2139431,
                        "with_photos": 0,
                        "with_cama": 0,
                        "with_coords": 2139431,
                        "with_owner": 2139431,
                        "with_year_built": 0,
                        "with_living_area": 0,
                    }
                return None

            def fetchall(self):
                if self._mode and self._mode[0] == "ds":
                    return [
                        {
                            "source_name": "AR",
                            "source_type": "state_dataset",
                            "external_last_updated": None,
                            "last_refreshed_at": None,
                            "refresh_status": "success",
                            "details": {"properties_count": 2139431},
                        }
                    ]
                return []

        fake_conn = MagicMock()
        fake_conn.cursor.return_value = FakeCursor()

        with patch.object(api_main, "_get_or_compute_ct_prop_stats", return_value=[]):
            res = api_main._calculate_completeness_matrix(fake_conn)

        self.assertGreaterEqual(fake_conn.rollback.call_count, 2)
        towns = [r.get("municipality") for r in res.get("sources", [])]
        self.assertIn("AR", towns)


if __name__ == "__main__":
    unittest.main()
