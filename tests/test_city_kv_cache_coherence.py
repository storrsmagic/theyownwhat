#!/usr/bin/env python3
"""Regression tests for city/state kv_cache freshness, L1 RAM hygiene, and standalone city warming."""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import api.city_routes as city_routes
import api.db as db_module
import api.landing_cache as landing_cache


class TestCityKvCacheCoherence(unittest.TestCase):
    def tearDown(self):
        city_routes._stats_cache.clear()
        city_routes._stats_ts.clear()
        city_routes._networks_cache.clear()
        city_routes._networks_ts.clear()

    def test_parse_top_nets_cache_key_roundtrip(self):
        self.assertEqual(
            landing_cache._parse_top_nets_cache_key(
                "city_top_nets:v4:boston:total_violations:5:1:0:all", "boston"
            ),
            {
                "limit": 5,
                "min_buildings": 1,
                "sort_by": "code_cases",
                "include_institutional": False,
                "owner_typology": None,
            },
        )
        self.assertEqual(
            landing_cache._parse_top_nets_cache_key(
                "city_top_nets:v4:baltimore:building_count:15:2:1:corporate_multifamily",
                "baltimore",
            ),
            {
                "limit": 15,
                "min_buildings": 2,
                "sort_by": "buildings",
                "include_institutional": True,
                "owner_typology": "corporate_multifamily",
            },
        )
        self.assertIsNone(
            landing_cache._parse_top_nets_cache_key(
                "city_top_nets:v4:boston:building_count:15:2:0:all", "baltimore"
            )
        )
        self.assertIsNone(landing_cache._parse_top_nets_cache_key("city_stats:v2:boston", "boston"))

    def test_stale_kv_cache_entries_do_not_poison_l1_ram_cache(self):
        stale_stats = {"pluto_lots": 183438, "networks": 121903}
        stale_nets = [{"network_key": "n1", "display_name": "OLD LLC"}]

        with (
            patch.object(city_routes, "_kv_get", side_effect=[(stale_stats, False), (stale_nets, False)]),
            patch.object(city_routes, "_spawn_kv_refresh") as mock_spawn,
        ):
            got_stats = city_routes.city_stats("boston")
            got_nets = city_routes.city_top_networks("boston", limit=15, min_buildings=2, sort_by="buildings")

        self.assertEqual(got_stats, stale_stats)
        self.assertEqual(got_nets, stale_nets)
        self.assertEqual(mock_spawn.call_count, 2)
        self.assertNotIn("city_stats:v2:boston", city_routes._stats_cache)
        self.assertNotIn("city_top_nets:v4:boston:building_count:15:2:0:all", city_routes._networks_cache)

    def test_using_connection_bypasses_db_pool_and_resets_on_error(self):
        fake_cur = MagicMock()
        fake_cur.fetchall.return_value = [{"ok": 1}]
        fake_conn = MagicMock()
        fake_conn.cursor.return_value.__enter__.return_value = fake_cur

        with patch.object(db_module, "db_pool", None):
            with city_routes.using_connection(fake_conn):
                rows = city_routes._query("SELECT 1 AS ok")
            self.assertEqual(rows, [{"ok": 1}])
            self.assertIsNone(city_routes._active_conn_var.get())

            try:
                with city_routes.using_connection(fake_conn):
                    raise RuntimeError("boom")
            except RuntimeError:
                pass
            self.assertIsNone(city_routes._active_conn_var.get())

    def test_invalidate_and_refresh_city_caches_updates_stats_and_existing_top_nets(self):
        fake_cur = MagicMock()
        fake_cur.fetchall.return_value = [
            ("city_top_nets:v4:boston:total_violations:5:1:0:all",),
            ("city_top_nets:v4:boston:building_count:15:2:0:all",),
        ]
        fake_cur.fetchone.return_value = (1,)
        fake_conn = MagicMock()
        fake_conn.cursor.return_value.__enter__.return_value = fake_cur

        with (
            patch.object(city_routes, "city_stats", return_value={"pluto_lots": 184552}) as mock_stats,
            patch.object(city_routes, "city_top_networks", return_value=[]) as mock_nets,
        ):
            summary = landing_cache.invalidate_and_refresh_city_caches(fake_conn, "BOSTON")

        self.assertEqual(summary["cities"], ["boston"])
        self.assertEqual(summary["stats_refreshed"], ["boston"])
        self.assertEqual(summary["top_nets_refreshed"], {"boston": 2})
        mock_stats.assert_called_once_with("boston", force_refresh=True)
        self.assertEqual(mock_nets.call_count, 2)
        mock_nets.assert_any_call(
            "boston",
            force_refresh=True,
            limit=5,
            min_buildings=1,
            sort_by="code_cases",
            include_institutional=False,
            owner_typology=None,
        )
        executed_sql = "\n".join(str(call.args[0]) for call in fake_cur.execute.call_args_list)
        self.assertIn("UPDATE kv_cache", executed_sql)
        self.assertIn("NOW() - INTERVAL '25 hours'", executed_sql)

    def test_ingestion_and_enrichment_pipelines_wire_kv_cache_refresh(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for rel_path in (
            "api/populate_cities.py",
            "states/ingest_statewide_parcels.py",
            "ma/ingest_massgis.py",
            "updater/enrich_city_enforcement.py",
            "updater/enrich_dc_licenses.py",
            "updater/enrich_baltimore_registrations.py",
            "updater/nightly_network_optimizer.py",
        ):
            with open(os.path.join(root, rel_path), "r", encoding="utf-8") as f:
                src = f.read()
            self.assertIn("invalidate_and_refresh_city_caches", src, f"{rel_path} missing eager city cache refresh")

        with open(os.path.join(root, "states", "ingest_statewide_parcels.py"), "r", encoding="utf-8") as f:
            state_src = f.read()
        self.assertIn("city_stats:v2:{jur}", state_src)
        self.assertIn("city_top_nets:%:{jur}:%", state_src)

        with open(os.path.join(root, "scripts", "rebuild_all_with_opencorporates.py"), "r", encoding="utf-8") as f:
            oc_src = f.read()
        self.assertIn("city_stats:v2:{jur_slug}", oc_src)
        self.assertIn("city_top_nets:%:{jur_slug}:%", oc_src)

        with open(os.path.join(root, "api", "landing_cache.py"), "r", encoding="utf-8") as f:
            landing_src = f.read()
        self.assertIn("standalone_cities", landing_src)
        self.assertIn("landing_prefixes = set(DATASET_KEY_TO_CITY_PREFIX.values())", landing_src)

    def test_realign_enrichment_keys_after_city_rebuild_sql_and_safety(self):
        import api.populate_cities as populate_cities

        fake_cur = MagicMock()
        # Call sequence per table:
        # 1) to_regclass(miami_networks) -> True
        # 2) to_regclass(network_web_enrichment) -> True; fetchall -> 1 orphan
        # 3) miami_networks WHERE network_key = ANY(...) -> empty (orphaned)
        # 4) miami_networks WHERE bbl_list && ... -> matches new key
        # 5) to_regclass(network_owner_typology) -> True; fetchall -> empty
        fake_cur.fetchone.side_effect = [(True,), (True,), (True,)]
        fake_cur.fetchall.side_effect = [
            [("network_miami_1679190332600", "D R HORTON INC")],
            [],
            [("network_miami_1679190332500", "D R HORTON INC", ["D R HORTON INC"], ["1679190332600", "1679190332500"])],
            [],
        ]
        fake_conn = MagicMock()
        fake_conn.cursor.return_value.__enter__.return_value = fake_cur

        stats = populate_cities.realign_enrichment_keys_after_city_rebuild(fake_conn, "MIAMI")
        self.assertEqual(stats, {"web_realigned": 1, "typology_realigned": 0})
        fake_cur.executemany.assert_called_once()
        sql, params = fake_cur.executemany.call_args.args
        self.assertIn("UPDATE network_web_enrichment", sql)
        self.assertEqual(params, [("network_miami_1679190332500", "miami", "network_miami_1679190332600")])
        self.assertEqual(populate_cities.realign_enrichment_keys_after_city_rebuild(fake_conn, "bad-city!"), {})


if __name__ == "__main__":
    unittest.main()
