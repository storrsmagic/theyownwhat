"""Regression tests for feedback #5 (Toledo OH parcel sold to ARW Realty LLC).

- Reports filed from a jurisdiction's page must keep that jurisdiction (was mis-tagged NY).
- Frozen year-suffixed ArcGIS layers must be recognized as superseded by live siblings.
- Owner comparison ignores deed-tenancy suffixes / entity punctuation.
- Admin dashboard deep links are stable.
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from api.reviewer_feedback_routes import jurisdiction_from_source_path, reconcile_report_jurisdiction  # noqa: E402
from api.source_freshness import (  # noqa: E402
    SOURCE_UPSTREAMS,
    _extract_service_year,
    _norm_service_name,
    normalize_owner,
)
from api.feedback import build_admin_dashboard_item_url  # noqa: E402


def test_source_path_overrides_conflicting_payload_jurisdiction():
    assert jurisdiction_from_source_path("/review/oh") == "oh"
    assert jurisdiction_from_source_path("/oh/network/abc?x=1") == "oh"
    assert jurisdiction_from_source_path("/review/nyc/foo") == "ny"
    assert jurisdiction_from_source_path("/") == ""
    assert reconcile_report_jurisdiction("ny", "/review/oh") == "oh"
    assert reconcile_report_jurisdiction("oh", "/review/oh") == "oh"
    assert reconcile_report_jurisdiction("ct", "/about") == "ct"


def test_frozen_year_layer_matches_live_sibling():
    frozen = "Hosted/Parcel_General_Land_Use_Classification_2025"
    live = "Hosted/Parcels_General_Land_Use_Classification"
    assert _norm_service_name(frozen) == _norm_service_name(live)
    assert _norm_service_name("Hosted/Parcel_Zoning") != _norm_service_name(live)


def test_owner_normalization_detects_real_change_only():
    loaded = "ALEXANDER CHRISTOPHER JOHN & RACHAEL (ORSURVTC)"
    assert normalize_owner(loaded) != normalize_owner("ARW REALTY LLC")
    assert normalize_owner("ARW Realty") == normalize_owner("ARW REALTY LLC")
    assert normalize_owner(loaded) == normalize_owner("Alexander Christopher John & Rachael")


def test_admin_dashboard_item_urls():
    assert build_admin_dashboard_item_url("review", 5).endswith("/#tow-review-report-5")
    assert build_admin_dashboard_item_url("general", 1).endswith("/#tow-user-feedback-1")


def test_service_year_extraction_distinguishes_live_vs_archive():
    assert _extract_service_year("parcels/Parcels") is None
    assert _extract_service_year("parcels/Parcels_2025") == 2025
    assert _extract_service_year("Hosted/Parcel_General_Land_Use_Classification_2025") == 2025
    assert _extract_service_year("Sharing/LCGIS_SHARE_2023") == 2023


def test_nationwide_source_upstreams_cover_upgraded_live_layers():
    # Ensure no frozen/superseded URLs remain in SOURCE_UPSTREAMS
    assert "Parcels_General_Land_Use_Classification/" in SOURCE_UPSTREAMS["LUCAS_COUNTY_AUDITOR_CAMA"]["layer_url"]
    assert "_2025" not in SOURCE_UPSTREAMS["LUCAS_COUNTY_AUDITOR_CAMA"]["layer_url"]
    assert "Parcels_SCFO/" in SOURCE_UPSTREAMS["SUMMIT_COUNTY_OH_FISCAL"]["layer_url"]
    assert "Parcels_AppraisedValues_Publish/" in SOURCE_UPSTREAMS["LAKE_COUNTY_OH_AUDITOR"]["layer_url"]
    assert "TaxParcelsOD/" in SOURCE_UPSTREAMS["DEKALB_COUNTY_IASWORLD_GIS"]["layer_url"]
    assert "parcel_file_current/" in SOURCE_UPSTREAMS["DETROIT_PARCEL_FILE_CURRENT"]["layer_url"]
    # Multi-state coverage check
    jurs = {v["jurisdiction"] for v in SOURCE_UPSTREAMS.values()}
    for expected in ("oh", "mn", "il", "atlanta", "mt", "vt", "co", "wi", "nc", "ar", "ny", "fl", "ma", "va", "detroit", "dc", "baltimore", "philadelphia", "nj", "nyc"):
        assert expected in jurs, f"Missing {expected} in SOURCE_UPSTREAMS"
