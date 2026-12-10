import unittest
from pathlib import Path

from api.completeness_sources import (
    CT_SYSTEM_SOURCE_URLS,
    NHPD_PORTAL_URL,
    normalize_public_source_url,
    resolve_ct_town_portal_url,
    resolve_feed_public_sources,
)
from api.corporate_registry_manifest import get_registry_policy
from api.municipal_config import MUNICIPAL_DATA_SOURCES


class TestCompletenessPublicSourceLinks(unittest.TestCase):
    def test_normalize_public_source_url_converts_machine_endpoints(self):
        self.assertEqual(
            normalize_public_source_url(
                "https://baltegis.baltimorecity.gov/mapping/rest/services/Housing/dmxPermitsCodeEnforcement/MapServer/11/query"
            ),
            "https://baltegis.baltimorecity.gov/mapping/rest/services/Housing/dmxPermitsCodeEnforcement/MapServer/11",
        )
        self.assertEqual(
            normalize_public_source_url(
                "https://services.arcgis.com/8Pc9XBTAsYuxx9Ny/arcgis/rest/services/Local_Business_Tax_Feature_Layer_View/FeatureServer/0/query?where=1%3D1"
            ),
            "https://services.arcgis.com/8Pc9XBTAsYuxx9Ny/arcgis/rest/services/Local_Business_Tax_Feature_Layer_View/FeatureServer/0",
        )
        self.assertEqual(
            normalize_public_source_url("https://opendata.maryland.gov/resource/mvqb-b4hf.json"),
            "https://opendata.maryland.gov/d/mvqb-b4hf",
        )
        self.assertEqual(
            normalize_public_source_url("https://data.ny.gov/api/views/n9v6-gdp6/rows.csv?accessType=DOWNLOAD"),
            "https://data.ny.gov/d/n9v6-gdp6",
        )
        self.assertEqual(
            normalize_public_source_url("https://phl.carto.com/api/v2/sql"),
            "https://opendataphilly.org/",
        )
        self.assertIsNone(normalize_public_source_url("data/dc_violations.csv"))
        self.assertIsNone(normalize_public_source_url(""))
        self.assertIsNone(normalize_public_source_url(None))

    def test_resolve_feed_public_sources_covers_key_feeds(self):
        # NHPD feeds
        url, srcs = resolve_feed_public_sources("VA_NHPD_ENRICHMENT")
        self.assertEqual(url, NHPD_PORTAL_URL)
        self.assertEqual(len(srcs), 1)
        self.assertEqual(srcs[0]["url"], NHPD_PORTAL_URL)

        # VA code enforcement
        url, srcs = resolve_feed_public_sources("VA_CODE_ENFORCEMENT")
        self.assertEqual(url, "https://data.norfolk.gov/d/agip-sqwc")
        self.assertEqual(srcs[0]["url"], "https://data.norfolk.gov/d/agip-sqwc")

        # OH code enforcement (3 sub-sources)
        url, srcs = resolve_feed_public_sources("OH_CODE_ENFORCEMENT")
        self.assertEqual(url, "https://data.clevelandohio.gov/")
        self.assertEqual(len(srcs), 3)

        # NYC HPD enrichment
        url, srcs = resolve_feed_public_sources("NYC_HPD_ENRICHMENT")
        self.assertEqual(
            url,
            "https://data.cityofnewyork.us/Housing-Development/Housing-Maintenance-Code-Violations/wvxf-dwi5",
        )
        self.assertEqual(len(srcs), 3)

        # Buffalo enforcement
        url, srcs = resolve_feed_public_sources("BUFFALO_ENFORCEMENT")
        self.assertEqual(url, "https://data.buffalony.gov/")
        self.assertEqual(len(srcs), 3)

        # OC_US_VA includes VA SCC and OpenCorporates register
        va_policy = get_registry_policy("us_va")
        url, srcs = resolve_feed_public_sources("OC_US_VA", corp_policy=va_policy)
        self.assertEqual(url, "https://cis.scc.virginia.gov/")
        self.assertEqual(
            [s["url"] for s in srcs],
            ["https://cis.scc.virginia.gov/", "https://opencorporates.com/registers/us_va"],
        )

        # BALTIMORE_CODE_ENFORCEMENT normalizes ArcGIS /query URLs
        url, srcs = resolve_feed_public_sources(
            "BALTIMORE_CODE_ENFORCEMENT",
            raw_sources=[
                {
                    "source": "fta_citations",
                    "url": "https://baltegis.baltimorecity.gov/mapping/rest/services/Housing/dmxPermitsCodeEnforcement/MapServer/11/query",
                }
            ],
        )
        self.assertEqual(
            url,
            "https://baltegis.baltimorecity.gov/mapping/rest/services/Housing/dmxPermitsCodeEnforcement/MapServer/11",
        )
        self.assertEqual(srcs[0]["url"], url)

        # Internal pipeline feeds remain unlinked
        for internal in ("NYC_NETWORKS", "NJ_NETWORKS", "CHICAGO_NETWORKS"):
            url, srcs = resolve_feed_public_sources(internal)
            self.assertIsNone(url)
            self.assertEqual(srcs, [])

    def test_resolve_ct_town_portal_url_covers_all_platforms_and_fallbacks(self):
        self.assertEqual(
            resolve_ct_town_portal_url("BERLIN", MUNICIPAL_DATA_SOURCES.get("BERLIN")),
            "https://www.actdatascout.com/RealProperty/Connecticut/Berlin",
        )
        self.assertEqual(
            resolve_ct_town_portal_url("NORWALK", MUNICIPAL_DATA_SOURCES.get("NORWALK")),
            "https://www.actdatascout.com/RealProperty/Connecticut/Norwalk",
        )
        self.assertEqual(
            resolve_ct_town_portal_url("BLOOMFIELD", MUNICIPAL_DATA_SOURCES.get("BLOOMFIELD")),
            "https://bloomfieldct.mapgeo.io",
        )
        self.assertEqual(
            resolve_ct_town_portal_url("WETHERSFIELD", MUNICIPAL_DATA_SOURCES.get("WETHERSFIELD")),
            "https://wethersfieldct.mapgeo.io",
        )
        self.assertEqual(
            resolve_ct_town_portal_url("DANBURY", MUNICIPAL_DATA_SOURCES.get("DANBURY")),
            "https://www.propertyrecordcards.com/propertyresults.aspx?towncode=034",
        )
        self.assertEqual(
            resolve_ct_town_portal_url("ANSONIA", MUNICIPAL_DATA_SOURCES.get("ANSONIA")),
            "https://ansonia.mapxpress.net",
        )
        self.assertEqual(
            resolve_ct_town_portal_url("STONINGTON", MUNICIPAL_DATA_SOURCES.get("STONINGTON")),
            "https://next.axisgis.com/StoningtonCT/",
        )
        # CT geodata CSV towns without town-specific override fall back to human portal, never raw .csv
        avon_url = resolve_ct_town_portal_url("AVON", MUNICIPAL_DATA_SOURCES.get("AVON"))
        self.assertEqual(avon_url, CT_SYSTEM_SOURCE_URLS["ct_portal"])
        self.assertNotIn(".csv", avon_url.lower())

        # Unconfigured CT town falls back to CT statewide portal
        self.assertEqual(
            resolve_ct_town_portal_url("ANDOVER", MUNICIPAL_DATA_SOURCES.get("ANDOVER")),
            CT_SYSTEM_SOURCE_URLS["ct_portal"],
        )

    def test_freshness_modal_renders_public_source_links_and_safe_rel(self):
        modal_path = (
            Path(__file__).resolve().parents[1]
            / "frontend"
            / "src"
            / "components"
            / "FreshnessModal.jsx"
        )
        src = modal_path.read_text(encoding="utf-8")
        self.assertIn("dataset?.source_url", src)
        self.assertIn("dataset?.sources", src)
        self.assertIn("currentCorpPolicy.source_url", src)
        self.assertIn("system_source_urls", src)
        self.assertIn('rel="noopener noreferrer"', src)


if __name__ == "__main__":
    unittest.main()
