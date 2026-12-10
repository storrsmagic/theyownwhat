import unittest
from unittest.mock import MagicMock, patch

from api.ct_official_records import (
    fetch_ct_official_tax_bill_pdf,
    is_usable_vgsi_parcel_url,
    resolve_ct_official_records,
)


class TestCtOfficialRecords(unittest.TestCase):
    def test_vgsi_url_classification_distinguishes_live_from_migrated(self):
        # 73 live VGSI towns remain usable direct parcel URLs
        self.assertTrue(
            is_usable_vgsi_parcel_url("https://gis.vgsi.com/bridgeportct/Parcel.aspx?pid=12345")
        )
        self.assertTrue(
            is_usable_vgsi_parcel_url("https://gis.vgsi.com/newhavenct/Parcel.aspx?Pid=999")
        )
        # ActDataScout-migrated & retired VGSI towns must NOT be treated as direct parcel links
        self.assertFalse(
            is_usable_vgsi_parcel_url("https://gis.vgsi.com/westhartfordct/Parcel.aspx?pid=21186")
        )
        self.assertFalse(
            is_usable_vgsi_parcel_url("https://gis.vgsi.com/norwalkct/Parcel.aspx?pid=401")
        )
        self.assertFalse(
            is_usable_vgsi_parcel_url("https://gis.vgsi.com/mansfieldct/Parcel.aspx?pid=4378")
        )
        # Assessor photo URLs on VGSI CDN are image assets, not parcel cards
        self.assertFalse(
            is_usable_vgsi_parcel_url(
                "https://gis.vgsi.com/photos/WestHartfordCTPhotos//0038/P1000099_38022.JPG"
            )
        )

    def test_west_hartford_migrated_parcel_resolves_mapgeo_cityview_pdf_and_guided_actdatascout(self):
        row = {
            "id": 225778,
            "location": "62 WETTLESON AVENUE",
            "property_city": "West Hartford",
            "owner": "KAZEROUNIAN SALMUN",
            "link": "6141 2 62    0001",
            "cama_site_link": "https://gis.vgsi.com/westhartfordct/Parcel.aspx?pid=21186",
            "building_photo": "https://gis.vgsi.com/photos/WestHartfordCTPhotos//0038/P1000099_38022.JPG",
            "latitude": 41.749886,
            "longitude": -72.773632,
        }
        recs = resolve_ct_official_records(row)
        urls = [r["url"] for r in recs]
        ids = [r["id"] for r in recs]

        # Broken redirecting VGSI URL must be excluded
        self.assertFalse(any("gis.vgsi.com/westhartfordct" in u for u in urls))
        # Direct MapGeo, CityView, Official Tax Bill PDF, and Guided ActDataScout must be included
        self.assertIn("mapgeo_parcel_card", ids)
        self.assertIn("westhartford_cityview", ids)
        self.assertIn("official_tax_bill_pdf", ids)
        self.assertIn("actdatascout_search_portal", ids)

        ads = next(r for r in recs if r["id"] == "actdatascout_search_portal")
        self.assertFalse(ads["is_direct"])
        self.assertEqual(ads["copy_value"], "62 WETTLESON AVENUE")
        self.assertIn("ActDataScout", ads["search_hint"])

    def test_mapxpress_direct_link_derived_from_building_photo_when_cama_link_missing(self):
        row = {
            "id": 900001,
            "location": "100 MOUNTAIN RD",
            "property_city": "Suffield",
            "cama_site_link": None,
            "building_photo": "https://suffield.mapxpress.net/AGS_MAP/bldgphotos/R86548-01.png",
        }
        recs = resolve_ct_official_records(row)
        mx = next((r for r in recs if r["id"] == "mapxpress_direct_card"), None)
        self.assertIsNotNone(mx)
        self.assertTrue(mx["is_direct"])
        self.assertEqual(mx["url"], "https://suffield.mapxpress.net/PAGES/detail.asp?UNIQUE_ID=R86548")

    def test_fetch_official_tax_bill_pdf_matches_exact_link_and_streams_pdf(self):
        sample_html = """
        <table>
          <tr>
            <td><a href="/inet/tax/pdf?byear=2024&amp;btype=1&amp;bnum=100&amp;pt=TR">PDF</a> 2024-01-0000100 6141 2 62 0001 (REAL ESTATE)</td>
            <td>KAZEROUNIAN SALMUN</td>
            <td>62 WETTLESON AVENUE</td>
          </tr>
          <tr>
            <td><a href="/inet/tax/pdf?byear=2025&amp;btype=1&amp;bnum=18944&amp;pt=TR">PDF</a> 2025-01-0018944 6141 2 62 0001 (REAL ESTATE)</td>
            <td>KAZEROUNIAN SALMUN</td>
            <td>62 WETTLESON AVENUE</td>
          </tr>
        </table>
        """
        mock_sess = MagicMock()
        home_resp = MagicMock(status_code=200, text="<form name='actionType'></form>")
        search_resp = MagicMock(status_code=200, text=sample_html)
        pdf_resp = MagicMock(status_code=200, content=b"%PDF-1.6 fake official tax bill")
        mock_sess.get.side_effect = [home_resp, pdf_resp]
        mock_sess.post.return_value = search_resp

        with patch("api.ct_official_records.requests.Session", return_value=mock_sess):
            pdf_bytes, filename, _ = fetch_ct_official_tax_bill_pdf({
                "id": 225778,
                "location": "62 WETTLESON AVENUE",
                "property_city": "West Hartford",
                "owner": "KAZEROUNIAN SALMUN",
                "link": "6141 2 62    0001",
            })

        self.assertIsNotNone(pdf_bytes)
        self.assertTrue(pdf_bytes.startswith(b"%PDF-1.6"))
        self.assertIn("2025", filename)


if __name__ == "__main__":
    unittest.main()
