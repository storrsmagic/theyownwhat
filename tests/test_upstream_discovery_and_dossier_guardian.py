import unittest
from unittest.mock import MagicMock, patch

import requests

from api.new_source_scout import analyze_joinability_and_cross_jdx
from api.upstream_discovery import (
    _hunt_arcgis_same_server,
    _hunt_ckan_catalog,
    _hunt_socrata_catalog,
    _match_schema_fields,
    diagnose_upstream_endpoint,
    rewrite_url_with_overrides,
)


def _mock_resp(status_code=200, json_data=None, text="", url="https://example.gov/data", headers=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.url = url
    resp.headers = headers or {"Content-Type": "application/json"}
    if json_data is not None:
        resp.json.return_value = json_data
        resp.text = text or str(json_data)
    else:
        resp.json.side_effect = ValueError("No JSON")
        resp.text = text
    return resp


class TestUpstreamDiscoveryAndGuardian(unittest.TestCase):
    def test_diagnose_vendor_migration_redirect(self):
        sess = MagicMock()
        sess.get.return_value = _mock_resp(
            status_code=200,
            text="<html>ActDataScout Search</html>",
            url="https://www.actdatascout.com/RealProperty/Connecticut/WestHartford",
        )
        diag = diagnose_upstream_endpoint(
            {
                "source_key": "CT_MUNI_WEST_HARTFORD",
                "kind": "portal",
                "url": "https://gis.vgsi.com/westhartfordct/Default.aspx",
            },
            session=sess,
        )
        self.assertFalse(diag["ok"])
        self.assertEqual(diag["failure_class"], "platform_vendor_migration")
        self.assertIn("ActDataScout", diag["diagnosis"])

    def test_diagnose_cloudflare_waf_never_bypasses_and_identifies_blocker(self):
        sess = MagicMock()
        sess.get.return_value = _mock_resp(
            status_code=403,
            text="<html><title>Just a moment...</title></html>",
            url="https://gis.county.gov/arcgis/rest/services/Parcels/FeatureServer/0?f=json",
            headers={"Server": "cloudflare", "cf-mitigated": "challenge"},
        )
        diag = diagnose_upstream_endpoint(
            {
                "source_key": "TEST_WAF_SOURCE",
                "kind": "arcgis",
                "url": "https://gis.county.gov/arcgis/rest/services/Parcels/FeatureServer/0",
            },
            session=sess,
        )
        self.assertFalse(diag["ok"])
        self.assertEqual(diag["failure_class"], "waf_or_antibot_challenge")
        self.assertIn("Cloudflare", diag["diagnosis"])

    def test_diagnose_arcgis_retired_and_same_server_replacement_hunt(self):
        old_url = "https://gis.county.gov/arcgis/rest/services/Auditor/TaxParcels_2025/FeatureServer/0"
        new_url = "https://gis.county.gov/arcgis/rest/services/Auditor/TaxParcels_Current/FeatureServer/0"

        def fake_get(url, **kwargs):
            if "TaxParcels_2025/FeatureServer/0" in url:
                return _mock_resp(
                    200,
                    json_data={"error": {"code": 400, "message": "Service Auditor/TaxParcels_2025/FeatureServer not found"}},
                    url=url,
                )
            if url.endswith("rest/services?f=json"):
                return _mock_resp(200, json_data={"folders": ["Auditor"], "services": []}, url=url)
            if url.endswith("rest/services/Auditor?f=json"):
                return _mock_resp(
                    200,
                    json_data={
                        "services": [
                            {"name": "Auditor/TaxParcels_Current", "type": "FeatureServer"},
                        ]
                    },
                    url=url,
                )
            if url.endswith("TaxParcels_Current/FeatureServer?f=json"):
                return _mock_resp(200, json_data={"layers": [{"id": 0, "name": "Parcels"}]}, url=url)
            if url.endswith("TaxParcels_Current/FeatureServer/0?f=json"):
                return _mock_resp(
                    200,
                    json_data={
                        "name": "TaxParcels_Current",
                        "type": "Feature Layer",
                        "editingInfo": {"lastEditDate": 1796688000000},
                        "fields": [{"name": "PARCEL_ID"}, {"name": "OWNER_NAME"}],
                    },
                    url=url,
                )
            if url.endswith("TaxParcels_Current/FeatureServer/0/query"):
                return _mock_resp(200, json_data={"count": 145200}, url=url)
            return _mock_resp(404, text="Not found", url=url)

        sess = MagicMock()
        sess.get.side_effect = fake_get
        spec = {
            "source_key": "COUNTY_PARCELS_TEST",
            "label": "County Auditor Tax Parcels",
            "kind": "arcgis",
            "url": old_url,
            "expected_fields": ["PARCELID", "OWNERNME1"],
        }

        diag = diagnose_upstream_endpoint(spec, session=sess)
        self.assertFalse(diag["ok"])
        self.assertEqual(diag["failure_class"], "endpoint_moved_or_retired")

        cands = _hunt_arcgis_same_server(sess, spec, diag)
        self.assertEqual(len(cands), 1)
        best = cands[0]
        self.assertEqual(best["url"], new_url)
        self.assertTrue(best["same_authority"])
        self.assertEqual(best["row_count"], 145200)
        self.assertEqual(best["field_mapping"]["PARCELID"], "PARCEL_ID")
        self.assertEqual(best["field_mapping"]["OWNERNME1"], "OWNER_NAME")
        self.assertGreaterEqual(best["confidence"], 0.90)

    def test_socrata_and_ckan_catalog_discovery(self):
        # Socrata replacement discovery when old 4x4 view is retired
        sess_soc = MagicMock()

        def fake_soc_get(url, params=None, **kwargs):
            if "api.us.socrata.com" in url:
                return _mock_resp(
                    200,
                    json_data={
                        "results": [
                            {
                                "resource": {"id": "abcd-1234", "name": "Code Enforcement Violations"},
                                "metadata": {"domain": "data.cincinnati-oh.gov"},
                            }
                        ]
                    },
                    url=url,
                )
            if "abcd-1234.json" in url:
                return _mock_resp(
                    200,
                    json_data={
                        "name": "Cincinnati Code Enforcement Violations",
                        "rowsUpdatedAt": 1796600000,
                        "columns": [{"fieldName": "address"}, {"fieldName": "status"}],
                    },
                    url=url,
                )
            return _mock_resp(404, url=url)

        sess_soc.get.side_effect = fake_soc_get
        soc_cands = _hunt_socrata_catalog(
            sess_soc,
            {
                "source_key": "CINCINNATI_CODE_ENFORCEMENT",
                "label": "Cincinnati Code Enforcement Violations",
                "kind": "socrata",
                "url": "https://data.cincinnati-oh.gov/api/views/cncm-znd6.json",
                "expected_fields": ["address", "status"],
            },
        )
        self.assertEqual(len(soc_cands), 1)
        self.assertEqual(soc_cands[0]["resource_id"], "abcd-1234")
        self.assertGreaterEqual(soc_cands[0]["confidence"], 0.90)

        # CKAN new fiscal-year resource discovery inside same package
        sess_ckan = MagicMock()

        def fake_ckan_get(url, params=None, **kwargs):
            if "package_show" in url:
                return _mock_resp(
                    200,
                    json_data={
                        "success": True,
                        "result": {
                            "name": "building-and-property-violations1",
                            "title": "Building and Property Violations",
                            "resources": [
                                {
                                    "id": "new-fy27-uuid",
                                    "name": "Violations Live Feed",
                                    "format": "CSV",
                                    "datastore_active": True,
                                    "last_modified": "2026-12-07T10:00:00",
                                }
                            ],
                        },
                    },
                    url=url,
                )
            if "datastore_search" in url and "new-fy27-uuid" in url:
                return _mock_resp(
                    200,
                    json_data={
                        "success": True,
                        "result": {"total": 28400, "fields": [{"id": "status"}, {"id": "sam_id"}]},
                    },
                    url=url,
                )
            return _mock_resp(404, url=url)

        sess_ckan.get.side_effect = fake_ckan_get
        ckan_cands = _hunt_ckan_catalog(
            sess_ckan,
            {
                "source_key": "BOSTON_BUILDING_VIOLATIONS",
                "label": "Analyze Boston Building Violations",
                "kind": "ckan",
                "url": "https://data.boston.gov/api/3/action/datastore_search?resource_id=old-uuid&limit=1",
                "ckan_base": "https://data.boston.gov/api/3/action",
                "package_id": "building-and-property-violations1",
                "resource_id": "old-uuid",
                "expected_fields": ["status", "sam_id"],
            },
        )
        self.assertEqual(len(ckan_cands), 1)
        self.assertEqual(ckan_cands[0]["resource_id"], "new-fy27-uuid")
        self.assertGreaterEqual(ckan_cands[0]["confidence"], 0.90)

    def test_runtime_url_rewriter_handles_arcgis_subpaths_and_socrata_downloads(self):
        overrides = {
            "OH_LAKE": {
                "original_url": "https://gis.lakecountyohio.gov/arcgis/rest/services/Auditor/OldLayer/FeatureServer/0",
                "active_url": "https://gis.lakecountyohio.gov/arcgis/rest/services/Auditor/NewLayer/FeatureServer/0",
            },
            "NY_DOS": {
                "original_url": "https://data.ny.gov/api/views/n9v6-gdp6.json",
                "active_url": "https://data.ny.gov/api/views/zzzz-9999.json",
            },
        }
        self.assertEqual(
            rewrite_url_with_overrides(
                "https://gis.lakecountyohio.gov/arcgis/rest/services/Auditor/OldLayer/FeatureServer/0/query?where=1=1",
                overrides,
            ),
            "https://gis.lakecountyohio.gov/arcgis/rest/services/Auditor/NewLayer/FeatureServer/0/query?where=1=1",
        )
        self.assertEqual(
            rewrite_url_with_overrides(
                "https://data.ny.gov/api/views/n9v6-gdp6/rows.csv?accessType=DOWNLOAD",
                overrides,
            ),
            "https://data.ny.gov/api/views/zzzz-9999/rows.csv?accessType=DOWNLOAD",
        )
        self.assertEqual(
            rewrite_url_with_overrides(
                "https://data.ny.gov/resource/n9v6-gdp6.json?$limit=100",
                overrides,
            ),
            "https://data.ny.gov/resource/zzzz-9999.json?$limit=100",
        )

    def test_new_source_scout_multi_state_and_peer_cross_pollination_scoring(self):
        gaps = {
            "CO": ["code_violations", "evictions"],
            "NJ": ["code_violations", "evictions", "subsidies"],
            "WI": ["code_violations"],
            "NY": [],
        }
        # 1. Municipal feed filling a single jurisdiction gap should flag peer jurisdictions with the same gap
        local_res = analyze_joinability_and_cross_jdx(
            fields=["PARCEL_ID", "SITE_ADDRESS", "VIOLATION_STATUS"],
            sample_rows=[{"PARCEL_ID": "12345", "SITE_ADDRESS": "10 MAIN ST", "VIOLATION_STATUS": "OPEN"}],
            category="code_violations",
            primary_jur="CO",
            row_count=18500,
            coverage_gaps=gaps,
        )
        self.assertEqual(local_res["join_strategy"], "parcel_id_exact")
        self.assertFalse(local_res["is_nationwide"])
        self.assertEqual(local_res["applicable_jurisdictions"], ["CO"])
        self.assertIn("NJ", local_res["peer_jurs_with_same_gap"])
        self.assertIn("WI", local_res["peer_jurs_with_same_gap"])
        self.assertGreaterEqual(local_res["impact_score"], 75)

        # 2. Multi-state / federal feed with STATE column spanning 3+ loaded states auto-propagates nationwide
        nat_res = analyze_joinability_and_cross_jdx(
            fields=["PROPERTY_ID", "ADDRESS", "STATE_CODE"],
            sample_rows=[
                {"PROPERTY_ID": "1", "ADDRESS": "1 A ST", "STATE_CODE": "CO"},
                {"PROPERTY_ID": "2", "ADDRESS": "2 B ST", "STATE_CODE": "NJ"},
                {"PROPERTY_ID": "3", "ADDRESS": "3 C ST", "STATE_CODE": "WI"},
            ],
            category="subsidies",
            primary_jur="CO",
            row_count=42000,
            coverage_gaps=gaps,
        )
        self.assertTrue(nat_res["is_nationwide"])
        self.assertGreaterEqual(len(nat_res["applicable_jurisdictions"]), 20)
        self.assertIn("NJ", nat_res["direct_gap_fills"])
        self.assertGreaterEqual(nat_res["impact_score"], 90)


if __name__ == "__main__":
    unittest.main()
