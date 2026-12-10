"""
api/source_freshness.py
=======================
Cross-jurisdiction upstream-freshness registry, superseded-layer detector, and
targeted refresh dispatcher.

Used both:
  1. Proactively on a regular schedule (and via `audit_all_registered_upstreams`)
     so fresher county/state/city rolls are detected and refreshed without waiting
     for user feedback, and
  2. Reactively when reviewer feedback says "this property was sold / has a new owner"
     (root cause `stale_deed_or_recent_sale`).

Everything here is read-only against upstream public ArcGIS REST / Socrata endpoints
and never mutates ownership data directly — the registered pipeline importers do that.
"""

from __future__ import annotations

import json
import logging
import os
import re
import ssl
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger("source-freshness")

HTTP_HEADERS = {"User-Agent": "TheyOwnWhatFreshnessCheck/2.0 (public-open-data-sync)"}
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REFRESH_SCRIPT = os.path.join(REPO_ROOT, "scripts", "refresh_federal_and_spot_layers_local.py")
REFRESH_LEDGER_KEY = "FEEDBACK_TRIGGERED_REFRESHES"
REFRESH_DEDUP_HOURS = 12

# Default source_system fallback for standalone city tables whose schema predates `source_system`
STANDALONE_JURISDICTION_SOURCES: Dict[str, str] = {
    "dc": "DC_OTR_ITSPE_PARCELS",
    "baltimore": "BALTIMORE_SDAT_REALPROPERTY",
    "detroit": "DETROIT_PARCEL_FILE_CURRENT",
    "philadelphia": "PHILADELPHIA_OPA_PARCELS",
    "nj": "NJ_DCA_BHI_BUILDINGS",
    "nyc": "NYC_DOF_PLUTO_AND_HPD",
}

# Comprehensive nationwide registry mapping every loaded `source_system` to its
# upstream endpoint, data_source_status watermark key, and automated refresh action.
#   - `group`: county_parcels group in `scripts/refresh_federal_and_spot_layers_local.py`
#   - `refresh_cmd`: standalone script invocation (relative to REPO_ROOT) when not a `county_parcels` group
SOURCE_UPSTREAMS: Dict[str, Dict[str, Any]] = {
    # --- OHIO (8 Counties) ---
    "LUCAS_COUNTY_AUDITOR_CAMA": {
        "jurisdiction": "oh", "group": "oh_v3", "probe": "OH_LUCAS", "status_key": "COUNTY_ROLL_OH_V3",
        "loaded_status_key": "OH_LUCAS_COUNTY_AUDITOR_CAMA",
        "layer_url": "https://lcaudgis.co.lucas.oh.us/gisaudserver/rest/services/Hosted/Parcels_General_Land_Use_Classification/FeatureServer/0",
        "bbl_prefix": "OH-LUC-", "id_field": "parid", "owner_field": "owner",
        "label": "Lucas County (Toledo) Live Auditor Parcel Roll",
    },
    "FRANKLIN_COUNTY_AUDITOR_CAMA": {
        "jurisdiction": "oh", "group": "oh_v3", "probe": "OH_FRANKLIN", "status_key": "COUNTY_ROLL_OH_V3",
        "loaded_status_key": "OH_FRANKLIN_COUNTY_AUDITOR_CAMA",
        "layer_url": "https://gis.franklincountyohio.gov/hosting/rest/services/ParcelFeatures/Parcel_Features/MapServer/0",
        "bbl_prefix": "OH-FRA-", "id_field": "PARCELID", "owner_field": "OWNERNME1",
        "label": "Franklin County (Columbus) Auditor Parcel Roll",
    },
    "HAMILTON_COUNTY_CAGIS_CAMA": {
        "jurisdiction": "oh", "group": "oh_v3", "probe": "OH_HAMILTON", "status_key": "COUNTY_ROLL_OH_V3",
        "loaded_status_key": "OH_HAMILTON_COUNTY_CAGIS_CAMA",
        "layer_url": "https://services.arcgis.com/JyZag7oO4NteHGiq/arcgis/rest/services/Parcel_Polygons/FeatureServer/0",
        "label": "Hamilton County (Cincinnati) CAGIS Parcels",
    },
    "CUYAHOGA_COUNTY_AUDITOR_CAMA": {
        "jurisdiction": "oh", "group": "oh_cuyahoga", "probe": "OH_CUYAHOGA", "status_key": "COUNTY_ROLL_OH_CUYAHOGA",
        "layer_url": "https://gis.cuyahogacounty.gov/server/rest/services/CCFO/Parcel_Fabric_Taxparcels/FeatureServer/0",
        "label": "Cuyahoga County (Cleveland) Fiscal Officer Parcel Fabric",
    },
    "STARK_COUNTY_OH_AUDITOR": {
        "jurisdiction": "oh", "group": "oh_v4", "probe": "OH_STARK", "status_key": "COUNTY_ROLL_OH_V4",
        "loaded_status_key": "OH_STARK_COUNTY_OH_AUDITOR",
        "layer_url": "https://scgisa.starkcountyohio.gov/arcgis/rest/services/Auditor/StarkCountyParcels/FeatureServer/0",
        "bbl_prefix": "OH-STK-", "id_field": "PIN", "owner_field": "OWNER",
        "label": "Stark County (Canton) Auditor Parcels",
    },
    "LAKE_COUNTY_OH_AUDITOR": {
        "jurisdiction": "oh", "group": "oh_v4", "probe": "OH_LAKE", "status_key": "COUNTY_ROLL_OH_V4",
        "loaded_status_key": "OH_LAKE_COUNTY_OH_AUDITOR",
        "layer_url": "https://gis.lakecountyohio.gov/arcgis/rest/services/Auditor/Parcels_AppraisedValues_Publish/FeatureServer/0",
        "bbl_prefix": "OH-LAK-", "id_field": "PIN_NODASH", "owner_field": "A_OWNER_NAME",
        "label": "Lake County OH Live Auditor Appraised Parcels",
    },
    "DELAWARE_COUNTY_OH_AUDITOR": {
        "jurisdiction": "oh", "group": "oh_v4", "probe": "OH_DELAWARE", "status_key": "COUNTY_ROLL_OH_V4",
        "loaded_status_key": "OH_DELAWARE_COUNTY_OH_AUDITOR",
        "layer_url": "https://services2.arcgis.com/ziXVKVy3BiopMCCU/arcgis/rest/services/Parcel/FeatureServer/0",
        "label": "Delaware County OH Auditor Parcels",
    },
    "SUMMIT_COUNTY_OH_FISCAL": {
        "jurisdiction": "oh", "group": "oh_summit", "probe": "OH_SUMMIT", "status_key": "COUNTY_ROLL_OH_SUMMIT",
        "loaded_status_key": "OH_SUMMIT_COUNTY_OH_FISCAL",
        "layer_url": "https://services3.arcgis.com/3Ukh5HzAdI6WZ3KP/arcgis/rest/services/Parcels_SCFO/FeatureServer/0",
        "bbl_prefix": "OH-SUM-", "id_field": "parcelid", "owner_field": "ownernme1",
        "label": "Summit County (Akron) Live Fiscal Office Parcels (Parcels_SCFO)",
    },

    # --- MINNESOTA (8 Counties + Minneapolis) ---
    "HENNEPIN_COUNTY_CAMA": {
        "jurisdiction": "mn", "group": "mn_metro", "probe": "MN_HENNEPIN", "status_key": "COUNTY_ROLL_MN_METRO",
        "layer_url": "https://gis.hennepin.us/arcgis/rest/services/HennepinData/LAND_PROPERTY/MapServer/1",
        "label": "Hennepin County (Minneapolis) Land & Property Parcels",
    },
    "RAMSEY_COUNTY_CAMA": {
        "jurisdiction": "mn", "group": "mn_metro", "probe": "MN_RAMSEY", "status_key": "COUNTY_ROLL_MN_METRO",
        "layer_url": "https://maps.co.ramsey.mn.us/arcgis/rest/services/OpenData/OpenData/FeatureServer/11",
        "label": "Ramsey County (St. Paul) OpenData Tax Parcels",
    },
    "DAKOTA_COUNTY_MN_CAMA": {
        "jurisdiction": "mn", "group": "mn_v3", "probe": "MN_DAKOTA", "status_key": "COUNTY_ROLL_MN_V3",
        "loaded_status_key": "MN_DAKOTA_COUNTY_MN_CAMA",
        "layer_url": "https://gis2.co.dakota.mn.us/arcgis/rest/services/DCGIS_OL_PropertyInformation/MapServer/71",
        "label": "Dakota County MN Property Information Parcels",
    },
    "ANOKA_COUNTY_MN_METC_CAMA": {
        "jurisdiction": "mn", "group": "mn_v3", "probe": "MN_ANOKA", "status_key": "COUNTY_ROLL_MN_V3",
        "loaded_status_key": "MN_ANOKA_COUNTY_MN_METC_CAMA",
        "layer_url": "https://arcgis.metc.state.mn.us/data1/rest/services/parcels/Parcels/FeatureServer/0",
        "label": "Anoka County MN MetroGIS Current Tax Parcels",
    },
    "OLMSTED_COUNTY_MN_CAMA": {
        "jurisdiction": "mn", "group": "mn_v3", "probe": "MN_OLMSTED", "status_key": "COUNTY_ROLL_MN_V3",
        "loaded_status_key": "MN_OLMSTED_COUNTY_MN_CAMA",
        "layer_url": "https://public.gis.olmstedcounty.gov/arcgis/rest/services/AGOL_Open_Data/Parcels/FeatureServer/0",
        "label": "Olmsted County (Rochester MN) Open Data Parcels",
    },
    "WASHINGTON_COUNTY_MN_METC_CAMA": {
        "jurisdiction": "mn", "group": "mn_v4", "probe": "MN_WASHINGTON", "status_key": "COUNTY_ROLL_MN_V4",
        "loaded_status_key": "MN_WASHINGTON_COUNTY_MN_METC_CAMA",
        "layer_url": "https://arcgis.metc.state.mn.us/data1/rest/services/parcels/Parcels/FeatureServer/6",
        "label": "Washington County MN MetroGIS Current Tax Parcels",
    },
    "SCOTT_COUNTY_MN_METC_CAMA": {
        "jurisdiction": "mn", "group": "mn_v4", "probe": "MN_SCOTT", "status_key": "COUNTY_ROLL_MN_V4",
        "loaded_status_key": "MN_SCOTT_COUNTY_MN_METC_CAMA",
        "layer_url": "https://arcgis.metc.state.mn.us/data1/rest/services/parcels/Parcels/FeatureServer/5",
        "label": "Scott County MN MetroGIS Current Tax Parcels",
    },
    "CARVER_COUNTY_MN_METC_CAMA": {
        "jurisdiction": "mn", "group": "mn_v4", "probe": "MN_CARVER", "status_key": "COUNTY_ROLL_MN_V4",
        "loaded_status_key": "MN_CARVER_COUNTY_MN_METC_CAMA",
        "layer_url": "https://arcgis.metc.state.mn.us/data1/rest/services/parcels/Parcels/FeatureServer/1",
        "label": "Carver County MN MetroGIS Current Tax Parcels",
    },
    "MINNEAPOLIS_RENTAL_LICENSES": {
        "jurisdiction": "mn", "status_key": "MINNEAPOLIS",
        "layer_url": "https://services.arcgis.com/afSMGVsC7QlRK1kZ/ArcGIS/rest/services/Active_Rental_Licenses/FeatureServer/0",
        "refresh_cmd": ["updater/update_cities.py", "--city", "minneapolis", "--full"],
        "label": "City of Minneapolis Active Rental Licenses",
    },

    # --- ILLINOIS (Cook + Collar Counties) ---
    "LAKE_COUNTY_IL_GIS_PARCELS": {
        "jurisdiction": "il", "group": "il_lake", "probe": "IL_LAKE", "status_key": "COUNTY_ROLL_IL_LAKE",
        "loaded_status_key": "IL_LAKE_COUNTY_IL_GIS_PARCELS",
        "layer_url": "https://services3.arcgis.com/HESxeTbDliKKvec2/arcgis/rest/services/OpenData_ParcelPolygons/FeatureServer/0",
        "label": "Lake County IL OpenData Tax Parcels",
    },
    "KANE_COUNTY_IL_GIS": {
        "jurisdiction": "il", "group": "il_v4", "probe": "IL_KANE", "status_key": "COUNTY_ROLL_IL_V4",
        "loaded_status_key": "IL_KANE_COUNTY_IL_GIS",
        "layer_url": "https://gistech.countyofkane.org/arcgis/rest/services/KanePINList/MapServer/0",
        "label": "Kane County IL Assessor PIN Parcels",
    },
    "MCHENRY_COUNTY_IL_GIS": {
        "jurisdiction": "il", "group": "il_v4", "probe": "IL_MCHENRY", "status_key": "COUNTY_ROLL_IL_V4",
        "loaded_status_key": "IL_MCHENRY_COUNTY_IL_GIS",
        "layer_url": "https://services1.arcgis.com/6iYC5AXXYapRVNzl/arcgis/rest/services/McHenry_County_TaxParcels/FeatureServer/0",
        "label": "McHenry County IL Tax Parcels",
    },
    "COOK_COUNTY_ASSESSOR_SOCRATA": {
        "jurisdiction": "il", "status_key": "IL",
        "socrata_meta_url": "https://datacatalog.cookcountyil.gov/api/views/3723-97qp.json",
        "refresh_cmd": ["il/scrape_il_cama.py"],
        "label": "Cook County Assessor Parcel Addresses & Valuations",
    },
    "DUPAGE_COUNTY_GIS_CAMA": {
        "jurisdiction": "il", "status_key": "IL",
        "label": "DuPage County GIS CAMA Parcels",
    },

    # --- METRO ATLANTA (6 Counties) ---
    "FULTON_COUNTY_GIS": {
        "jurisdiction": "atlanta", "status_key": "ATLANTA",
        "layer_url": "https://services1.arcgis.com/AQDHTHDrZzfsFsB5/arcgis/rest/services/Tax_Parcels/FeatureServer/0",
        "bbl_prefix": "GA-FUL-", "id_field": "ParcelID", "owner_field": "Owner",
        "refresh_cmd": ["states/ingest_metro_atlanta.py"],
        "label": "Fulton County (Atlanta) Tax Parcels",
    },
    "DEKALB_COUNTY_IASWORLD_GIS": {
        "jurisdiction": "atlanta", "status_key": "ATLANTA",
        "layer_url": "https://services2.arcgis.com/IxVN2oUE9EYLSnPE/arcgis/rest/services/TaxParcelsOD/FeatureServer/0",
        "refresh_cmd": ["states/ingest_metro_atlanta.py"],
        "label": "DeKalb County Live OpenData Tax Parcels (TaxParcelsOD)",
    },
    "GWINNETT_COUNTY_GIS": {
        "jurisdiction": "atlanta", "status_key": "ATLANTA",
        "layer_url": "https://services3.arcgis.com/RfpmnkSAQleRbndX/arcgis/rest/services/FYT_Owner_Data/FeatureServer/1",
        "refresh_cmd": ["states/ingest_metro_atlanta.py"],
        "label": "Gwinnett County Tax Assessor Parcels",
    },
    "COBB_COUNTY_DAILY_ASSESSOR": {
        "jurisdiction": "atlanta", "status_key": "ATLANTA",
        "layer_url": "https://gis.cobbcounty.gov/gisserver/rest/services/tax/taxassessorsdaily/MapServer/0",
        "refresh_cmd": ["states/ingest_metro_atlanta.py"],
        "label": "Cobb County Daily Tax Assessor Parcels",
    },
    "CLAYTON_COUNTY_TAX_ASSESSOR": {
        "jurisdiction": "atlanta", "status_key": "ATLANTA",
        "layer_url": "https://gis.claytoncountyga.gov/server/rest/services/TaxAssessor/Parcels/MapServer/0",
        "refresh_cmd": ["states/ingest_metro_atlanta.py"],
        "label": "Clayton County Tax Assessor Parcels",
    },
    "FAYETTE_COUNTY_GIS": {
        "jurisdiction": "atlanta", "status_key": "ATLANTA",
        "layer_url": "https://services5.arcgis.com/Hg5aLg4LtSINzVWa/arcgis/rest/services/TaxParcels_public/FeatureServer/0",
        "refresh_cmd": ["states/ingest_metro_atlanta.py"],
        "label": "Fayette County GA Tax Parcels",
    },

    # --- STATEWIDE EXPLORERS ---
    "MT_MSDI_ORION_CADASTRAL": {
        "jurisdiction": "mt", "status_key": "STATE_ROLL_MT_MSDI", "loaded_status_key": "MT",
        "layer_url": "https://gisservice.mt.gov/arcgis/rest/services/msdi_cadastral_map_v1/MapServer/1",
        "refresh_cmd": ["scripts/refresh_federal_and_spot_layers_local.py", "--layers", "mt_statewide", "--rebuild-changed"],
        "label": "Montana MSDI / DOR ORION Statewide Cadastral (56 Counties)",
    },
    "VT_VCGI_GRAND_LIST": {
        "jurisdiction": "vt", "status_key": "VT",
        "layer_url": "https://services1.arcgis.com/BkFxaEFNwHqX3tAw/arcgis/rest/services/FS_VCGI_OPENDATA_Cadastral_VTPARCELS_poly_standardized_parcels_SP_v1/FeatureServer/0",
        "bbl_prefix": "VT-", "id_field": "SPAN", "owner_field": "OWNER1",
        "refresh_cmd": ["states/ingest_statewide_parcels.py", "--states", "vt"],
        "label": "Vermont VCGI Standardized Grand List Parcels",
    },
    "CO_OIT_PUBLIC_PARCELS": {
        "jurisdiction": "co", "status_key": "CO",
        "layer_url": "https://gis.colorado.gov/public/rest/services/Address_and_Parcel/Colorado_Public_Parcels/FeatureServer/0",
        "refresh_cmd": ["states/ingest_statewide_parcels.py", "--states", "co"],
        "label": "Colorado OIT Statewide Public Parcels",
    },
    "WI_SCO_DOA_V11": {
        "jurisdiction": "wi", "status_key": "WI",
        "layer_url": "https://services3.arcgis.com/n6uYoouQZW75n5WI/arcgis/rest/services/Wisconsin_Statewide_Parcels_DB/FeatureServer/0",
        "refresh_cmd": ["states/ingest_statewide_parcels.py", "--states", "wi"],
        "label": "Wisconsin SCO / DOA Statewide Parcel Database",
    },
    "NC_ONEMAP_PARCELS": {
        "jurisdiction": "nc", "status_key": "NC",
        "layer_url": "https://services.nconemap.gov/secure/rest/services/NC1Map_Parcels/FeatureServer/0",
        "refresh_cmd": ["states/ingest_statewide_parcels.py", "--states", "nc"],
        "label": "North Carolina OneMap Statewide Parcels (100 Counties)",
    },
    "ARKANSAS_GIS_PARCELS": {
        "jurisdiction": "ar", "status_key": "AR",
        "layer_url": "https://gis.arkansas.gov/arcgis/rest/services/FEATURESERVICES/Planning_Cadastre/FeatureServer/6",
        "refresh_cmd": ["states/ingest_statewide_parcels.py", "--states", "ar"],
        "label": "Arkansas GIS Office County Assessor Parcels (75 Counties)",
    },
    "NYS_ORPTS_PUBLIC_PARCELS": {
        "jurisdiction": "ny", "status_key": "NY",
        "layer_url": "https://services6.arcgis.com/EbVsqZ18sv1kVJ3k/arcgis/rest/services/NYS_Tax_Parcels_Public/FeatureServer/1",
        "refresh_cmd": ["states/ingest_statewide_parcels.py", "--states", "ny"],
        "label": "NYS ITS / ORPTS Statewide Public Tax Parcels",
    },
    "ROCHESTER_NY_RPS_CAMA": {
        "jurisdiction": "ny", "group": "ny_rochester", "probe": "NY_ROCHESTER_RPS", "status_key": "COUNTY_ROLL_NY_ROCHESTER",
        "loaded_status_key": "NY_ROCHESTER_NY_RPS_CAMA",
        "layer_url": "https://maps.cityofrochester.gov/arcgis/rest/services/App_PropertyInformation/ROC_Parcel_Query_RPS_Merged/MapServer/0",
        "label": "City of Rochester NY RPS Merged Parcels",
    },
    "FL_GIO_FDOR_NAL": {
        "jurisdiction": "fl", "status_key": "FL",
        "layer_url": "https://services9.arcgis.com/Gh9awoU677aKree0/arcgis/rest/services/Florida_Statewide_Parcel_Centroid_Version/FeatureServer/0",
        "refresh_cmd": ["states/ingest_statewide_parcels.py", "--states", "fl"],
        "label": "FloridaGIO / FDOR 67-County Statewide Cadastral Parcels",
    },
    "MIAMI_DADE_PA_CAMA": {
        "jurisdiction": "fl", "status_key": "MIAMI",
        "layer_url": "https://gisweb.miamidade.gov/arcgis/rest/services/MD_LandInformation/MapServer/26",
        "refresh_cmd": ["updater/update_cities.py", "--city", "miami", "--full"],
        "label": "Miami-Dade Property Appraiser Parcels",
    },
    "MASSGIS_L3_ASSESSOR": {
        "jurisdiction": "ma", "status_key": "MA",
        "layer_url": "https://services1.arcgis.com/hGdibHYSPO59RG1h/ArcGIS/rest/services/Massachusetts_Property_Tax_Parcels/FeatureServer/0",
        "refresh_cmd": ["ma/scrape_ma_cama.py", "--due-nightly", "--rebuild-networks"],
        "label": "MassGIS Level 3 Standardized Parcels + 112-Town CAMA Scrapers",
    },
    "BOSTON_ASSESSOR_CROSS_ENRICH": {
        "jurisdiction": "ma", "status_key": "BOSTON",
        "refresh_cmd": ["ma/scrape_ma_cama.py", "--towns", "BOSTON", "--rebuild-networks"],
        "label": "Analyze Boston FY2026 Property Assessment Roll",
    },
    "VA_VGIN_LOCAL_SCHEMAS_2026Q3": {
        "jurisdiction": "va", "status_key": "VA",
        "layer_url": "https://vginmaps.vdem.virginia.gov/arcgis/rest/services/VA_Base_Layers/VA_Parcels/FeatureServer/0",
        "refresh_cmd": ["states/ingest_va_parcels.py", "--refresh-gdb"],
        "label": "Virginia VGIN Statewide Parcels",
    },
    "VA_HRGEO_REGIONAL_PARCELS": {
        "jurisdiction": "va", "status_key": "VA",
        "refresh_cmd": ["states/ingest_va_parcels.py", "--refresh-gdb"],
        "label": "Hampton Roads HRGeo Regional Parcels",
    },
    "VA_HENRICO_COUNTY_CAMA": {
        "jurisdiction": "va", "status_key": "VA",
        "refresh_cmd": ["states/ingest_va_parcels.py", "--refresh-gdb"],
        "label": "Henrico County VA Open CAMA Parcels",
    },
    "VA_PRINCE_WILLIAM_CAMA": {
        "jurisdiction": "va", "status_key": "VA",
        "refresh_cmd": ["states/ingest_va_parcels.py", "--refresh-gdb"],
        "label": "Prince William County VA Open CAMA Parcels",
    },

    # --- STANDALONE CITY EXPLORERS ---
    "DETROIT_PARCEL_FILE_CURRENT": {
        "jurisdiction": "detroit", "status_key": "DETROIT",
        "layer_url": "https://services2.arcgis.com/qvkbeam7Wirps6zC/ArcGIS/rest/services/parcel_file_current/FeatureServer/0",
        "bbl_prefix": "", "id_field": "parcel_id", "owner_field": "taxpayer_1",
        "refresh_cmd": ["updater/update_cities.py", "--city", "detroit", "--full"],
        "label": "Detroit Office of the Assessor Live Parcel Roll (parcel_file_current)",
    },
    "DC_OTR_ITSPE_PARCELS": {
        "jurisdiction": "dc", "status_key": "DC",
        "layer_url": "https://maps2.dcgis.dc.gov/dcgis/rest/services/DCGIS_DATA/Property_and_Land_WebMercator/FeatureServer/40",
        "bbl_prefix": "", "id_field": "SSL", "owner_field": "OWNERNAME",
        "refresh_cmd": ["updater/update_cities.py", "--city", "dc", "--full"],
        "label": "Washington, D.C. OTR ITSPE Public Tax Parcels",
    },
    "BALTIMORE_SDAT_REALPROPERTY": {
        "jurisdiction": "baltimore", "status_key": "BALTIMORE",
        "layer_url": "https://baltegis.baltimorecity.gov/mapping/rest/services/Housing/dmxOwnership/MapServer/0",
        "bbl_prefix": "", "id_field": "BLOCKLOT", "owner_field": "OWNER_1",
        "refresh_cmd": ["updater/update_cities.py", "--city", "baltimore", "--full"],
        "label": "Baltimore City SDAT / RealProperty Ownership Parcels",
    },
    "PHILADELPHIA_OPA_PARCELS": {
        "jurisdiction": "philadelphia", "status_key": "PHILADELPHIA",
        "refresh_cmd": ["updater/update_cities.py", "--city", "philadelphia", "--full"],
        "label": "Philadelphia Office of Property Assessment (OPA) Parcels",
    },
    "NJ_DCA_BHI_BUILDINGS": {
        "jurisdiction": "nj", "status_key": "NJ",
        "refresh_cmd": ["-m", "nj.ingest_bhi"],
        "label": "New Jersey DCA Bureau of Housing Inspection Registered Buildings",
    },
    "NYC_DOF_PLUTO_AND_HPD": {
        "jurisdiction": "nyc", "status_key": "NYC",
        "socrata_meta_url": "https://data.cityofnewyork.us/api/views/64uk-42ks.json",
        "refresh_cmd": ["-m", "nyc.ingest_hpd"],
        "label": "NYC DOF PLUTO & HPD Building Registrations/Contacts",
    },
}

_YEAR_TOKEN_RE = re.compile(r"(?:^|_)((?:19|20)\d{2})(?=_|$)")
_JUR_RE = re.compile(r"^[a-z]{2,16}$")

_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _ms_to_date(ms: Any) -> Optional[str]:
    try:
        d = datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).date()
        return d.isoformat() if 1990 <= d.year <= 2099 else None
    except (TypeError, ValueError, OSError):
        return None


def _http_json(url: str, params: Optional[Dict[str, Any]] = None, timeout: float = 15.0) -> Dict[str, Any]:
    full = url + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(full, headers=HTTP_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8", "replace"))


def normalize_owner(name: str) -> str:
    s = re.sub(r"\([^)]*\)", " ", str(name or "").upper())
    s = re.sub(r"[^A-Z0-9 ]+", " ", s)
    s = re.sub(r"\b(LLC|L L C|INC|CO|CORP|LTD|LP|THE|ET AL|ETAL|TRUSTEE|TR)\b", " ", s)
    return " ".join(s.split())


def resolve_layer_url(source_system: str, conn=None) -> Optional[str]:
    """Return the layer URL actually used for ingestion (active override -> refresher probe -> registry URL)."""
    spec = SOURCE_UPSTREAMS.get(source_system) or {}
    base_url = spec.get("layer_url")
    try:
        if REPO_ROOT not in sys.path:
            sys.path.insert(0, REPO_ROOT)
        from scripts.refresh_federal_and_spot_layers_local import COUNTY_PARCEL_PROBES  # type: ignore

        probe = (COUNTY_PARCEL_PROBES.get(spec.get("group") or "") or {}).get(spec.get("probe") or "")
        if probe:
            base_url = probe[0]
    except Exception:
        pass
    if base_url and conn is not None:
        try:
            from api.upstream_discovery import resolve_effective_url

            if spec.get("probe"):
                overridden = resolve_effective_url(conn, str(spec["probe"]), base_url)
                if overridden != base_url:
                    return overridden
            return resolve_effective_url(conn, source_system, base_url)
        except Exception:
            pass
    return base_url


# ---------------------------------------------------------------------------
# Loaded-data vintage / snapshot labelling
# ---------------------------------------------------------------------------

def loaded_source_vintage(conn, source_system: str, jurisdiction: str = "") -> Dict[str, Any]:
    """Describe how fresh the loaded copy of `source_system` is and whether it's a snapshot."""
    spec = SOURCE_UPSTREAMS.get(source_system) or {}
    keys = [k for k in (
        spec.get("loaded_status_key"),
        f"{jurisdiction.upper()}_{source_system}" if jurisdiction else None,
        source_system,
        spec.get("status_key"),
        jurisdiction.upper() if jurisdiction else None,
    ) if k]
    rows: Dict[str, Dict[str, Any]] = {}
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT source_name, external_last_updated, last_refreshed_at, refresh_status, details
                FROM data_source_status WHERE source_name = ANY(%s)
                """,
                (keys,),
            )
            for r in cur.fetchall():
                rows[r[0]] = {
                    "external_last_updated": r[1].isoformat() if r[1] else None,
                    "last_refreshed_at": r[2].isoformat() if r[2] else None,
                    "refresh_status": r[3],
                    "details": r[4] if isinstance(r[4], dict) else {},
                }
    except Exception as exc:
        logger.warning("vintage lookup failed for %s: %s", source_system, exc)
        try:
            conn.rollback()
        except Exception:
            pass

    loaded = next((rows[k] for k in keys if k in rows and k != spec.get("status_key")), None) or {}
    group = rows.get(spec.get("status_key") or "") or {}
    layer_wm = ((group.get("details") or {}).get("layer_watermarks") or {}).get(spec.get("probe") or "") or {}
    layer_edit = layer_wm.get("last_edit_date")
    details = loaded.get("details") or group.get("details") or {}
    is_snapshot = bool(
        details.get("is_frozen_snapshot")
        or str(loaded.get("refresh_status") or "").lower() == "snapshot_frozen"
        or str(group.get("refresh_status") or "").lower() == "snapshot_frozen"
    )
    loaded_at = loaded.get("last_refreshed_at") or group.get("last_refreshed_at")
    vintage = layer_edit or loaded.get("external_last_updated") or group.get("external_last_updated")
    note = ""
    if vintage:
        note = (
            f"Owner names reflect the {spec.get('label') or source_system} as published {vintage}"
            + (f" (loaded {str(loaded_at)[:10]})" if loaded_at else "")
            + ". Sales recorded after that date will not appear until the roll is refreshed."
        )
    return {
        "sourceSystem": source_system,
        "sourceName": spec.get("label") or source_system,
        "sourceVintage": vintage,
        "loadedAt": loaded_at,
        "isSnapshot": is_snapshot or bool(vintage),
        "isFrozenSnapshot": is_snapshot,
        "label": "Frozen snapshot" if is_snapshot else "Snapshot",
        "note": note,
    }


# ---------------------------------------------------------------------------
# Upstream checks & smart superseded-layer discovery
# ---------------------------------------------------------------------------

def layer_last_edit(layer_url: str) -> Dict[str, Any]:
    try:
        meta = _http_json(layer_url, {"f": "json"})
        ei = meta.get("editingInfo") or {}
        ms = ei.get("dataLastEditDate") or ei.get("lastEditDate")
        return {"ok": True, "name": meta.get("name"), "last_edit_ms": ms, "last_edit_date": _ms_to_date(ms)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}


def socrata_last_edit(meta_url: str) -> Dict[str, Any]:
    try:
        meta = _http_json(meta_url)
        sec = meta.get("rowsUpdatedAt") or meta.get("viewLastModified")
        ms = int(sec) * 1000 if isinstance(sec, (int, float)) and sec > 100_000_000 else None
        return {"ok": True, "name": meta.get("name"), "last_edit_ms": ms, "last_edit_date": _ms_to_date(ms)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}


def _extract_service_year(name: str) -> Optional[int]:
    base = name.rsplit("/", 1)[-1]
    years = [int(m.group(1)) for m in _YEAR_TOKEN_RE.finditer(base)]
    return max(years) if years else None


def _norm_service_name(name: str) -> str:
    base = name.rsplit("/", 1)[-1].lower()
    base = _YEAR_TOKEN_RE.sub("_", base)
    toks = [t[:-1] if t.endswith("s") and len(t) > 3 else t for t in re.split(r"_+", base) if t]
    return "_".join(toks)


def find_superseding_layers(layer_url: str, current_last_edit_ms: Optional[int] = None) -> List[Dict[str, Any]]:
    """Find sibling ArcGIS services that genuinely supersede `layer_url`.

    Handles two real-world ArcGIS publishing conventions:
      1. Live un-suffixed roll vs frozen historical archives (e.g. MN MetroGIS `Parcels`
         is the live 2026 roll while `Parcels_2021`..`Parcels_2025` are older snapshots
         with `lastEditDate=None`): an un-suffixed live layer is NEVER marked superseded
         by a past-year archive unless the candidate carries a newer edit timestamp or a
         future/current year greater than today's year.
      2. Frozen year-suffixed layer vs live un-suffixed or higher-year sibling (e.g. Lucas
         County `Parcel_General_Land_Use_Classification_2025` -> live `Parcels_General_Land_Use_Classification`).
    """
    m = re.match(r"^(https?://.+?/rest/services)/(.+?)/(FeatureServer|MapServer)/(\d+)$", layer_url.rstrip("/"))
    if not m:
        return []
    services_root, svc_path, svc_type, layer_id = m.groups()
    folder = svc_path.rsplit("/", 1)[0] if "/" in svc_path else ""
    target = _norm_service_name(svc_path)
    cur_year = _extract_service_year(svc_path)
    now_year = datetime.now(timezone.utc).year
    try:
        listing = _http_json(f"{services_root}/{folder}" if folder else services_root, {"f": "json"})
    except Exception as exc:
        logger.info("service listing failed for %s: %s", layer_url, exc)
        return []

    out: List[Dict[str, Any]] = []
    for svc in listing.get("services") or []:
        name = str(svc.get("name") or "")
        if svc.get("type") != svc_type or name == svc_path or _norm_service_name(name) != target:
            continue
        cand_year = _extract_service_year(name)
        # If current layer is un-suffixed (live alias) and candidate is an older year archive, skip
        if cur_year is None and cand_year is not None and cand_year < now_year:
            continue
        # If both have year suffixes and candidate's year is older, skip
        if cur_year is not None and cand_year is not None and cand_year < cur_year:
            continue

        cand_url = f"{services_root}/{name}/{svc_type}/{layer_id}"
        info = layer_last_edit(cand_url)
        if not info.get("ok"):
            continue
        cand_ms = info.get("last_edit_ms")

        if current_last_edit_ms is not None and cand_ms is not None:
            newer = int(cand_ms) > int(current_last_edit_ms)
        elif cur_year is not None and (cand_year is None or (cand_year and cand_year > cur_year)):
            # Current is pinned to a year (e.g. _2023 or _2025) while candidate is un-suffixed live or newer year
            newer = True
        elif cur_year is None and cand_year is not None and cand_year >= now_year and cand_ms is not None:
            newer = True
        else:
            newer = False

        if newer:
            out.append({"url": cand_url, "name": name, "last_edit_date": info.get("last_edit_date")})
    return out


def upstream_parcel_owner(spec: Dict[str, Any], layer_url: str, bbl: str) -> Dict[str, Any]:
    id_field, owner_field = spec.get("id_field"), spec.get("owner_field")
    prefix = spec.get("bbl_prefix") or ""
    if not (id_field and owner_field):
        return {"checked": False}
    if prefix and not bbl.startswith(prefix):
        return {"checked": False}
    pid = (bbl[len(prefix):] if prefix else bbl).replace("'", "''")
    try:
        data = _http_json(
            f"{layer_url}/query",
            {"where": f"{id_field}='{pid}'", "outFields": f"{id_field},{owner_field}", "returnGeometry": "false", "f": "json"},
        )
        feats = data.get("features") or []
        if not feats:
            return {"checked": True, "found": False}
        attrs = feats[0].get("attributes") or {}
        val = attrs.get(owner_field)
        if val is None:
            ci = {str(k).upper(): v for k, v in attrs.items()}
            val = ci.get(owner_field.upper())
        return {"checked": True, "found": True, "owner": str(val or "").strip()}
    except Exception as exc:
        return {"checked": False, "error": str(exc)[:200]}


# ---------------------------------------------------------------------------
# Refresh trigger (de-duplicated across both county groups and standalone scripts)
# ---------------------------------------------------------------------------

def _recent_refresh_request(conn, target_key: str) -> Optional[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT details FROM data_source_status WHERE source_name = %s", (REFRESH_LEDGER_KEY,))
        row = cur.fetchone()
    ledger = (row[0] if row and isinstance(row[0], dict) else {}) or {}
    ts = (ledger.get(target_key) or {}).get("requested_at")
    if not ts:
        return None
    try:
        age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds() / 3600
    except ValueError:
        return None
    return ts if age_h < REFRESH_DEDUP_HOURS else None


def _record_refresh_request(conn, target_key: str, payload: Dict[str, Any]) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO data_source_status (source_name, source_type, last_refreshed_at, refresh_status, details)
            VALUES (%s, 'feedback_refresh_ledger', NOW(), 'requested', jsonb_build_object(%s, %s::jsonb))
            ON CONFLICT (source_name) DO UPDATE SET
                details = COALESCE(data_source_status.details, '{}'::jsonb) || jsonb_build_object(%s, %s::jsonb),
                last_refreshed_at = NOW(), refresh_status = 'requested'
            """,
            (REFRESH_LEDGER_KEY, target_key, json.dumps(payload), target_key, json.dumps(payload)),
        )
    conn.commit()


def trigger_group_refresh(
    conn,
    group: str,
    *,
    reason: str,
    dry_run: bool = False,
    custom_cmd: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    if custom_cmd:
        first_arg = custom_cmd[0]
        if first_arg != "-m" and not os.path.exists(os.path.join(REPO_ROOT, first_arg)):
            return {"status": "unavailable", "message": f"Refresher `{first_arg}` not mounted in this container; run from ctdata_updater."}
        cmd = [sys.executable, *custom_cmd]
    else:
        if not os.path.exists(REFRESH_SCRIPT):
            return {"status": "unavailable", "message": "Local refresher not mounted in this container; run from ctdata_updater."}
        cmd = [sys.executable, REFRESH_SCRIPT, "--layers", "county_parcels", "--groups", group, "--rebuild-changed"]

    prior = _recent_refresh_request(conn, group)
    if prior:
        return {"status": "already_requested", "message": f"Refresh of `{group}` already requested at {prior}.", "requestedAt": prior}
    if dry_run:
        return {"status": "dry_run", "command": " ".join(cmd)}
    os.makedirs(os.path.join(REPO_ROOT, "logs"), exist_ok=True)
    safe_tag = re.sub(r"[^a-zA-Z0-9_-]+", "_", group)
    log_path = os.path.join(REPO_ROOT, "logs", f"feedback_refresh_{safe_tag}_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.log")
    with open(log_path, "ab") as fh:
        subprocess.Popen(cmd, cwd=REPO_ROOT, stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)  # noqa: S603
    payload = {"requested_at": _utc_now_iso(), "reason": reason[:300], "log": os.path.relpath(log_path, REPO_ROOT), "command": " ".join(cmd)}
    _record_refresh_request(conn, group, payload)
    return {"status": "queued", "message": f"Started targeted refresh of `{group}` (log {payload['log']}).", **payload}


# ---------------------------------------------------------------------------
# Main entrypoint for evaluators & proactive cross-jurisdiction audits
# ---------------------------------------------------------------------------

def find_owner_parcels(conn, jurisdiction: str, owner_name: str, limit: int = 5) -> List[Dict[str, Any]]:
    jur = str(jurisdiction or "").lower()
    if not _JUR_RE.match(jur) or not owner_name:
        return []
    table = f"{jur}_properties"
    default_src = STANDALONE_JURISDICTION_SOURCES.get(jur, "")
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass(%s)", (table,))
            if not cur.fetchone()[0]:
                return []
            cur.execute(
                """
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = %s
                """,
                (table,),
            )
            cols = {r[0] for r in cur.fetchall()}
            src_expr = "source_system" if "source_system" in cols else f"'{default_src}'"
            cama_expr = "cama_site_link" if "cama_site_link" in cols else "''"
            cur.execute(
                f"""
                SELECT bbl, address, owner_name, {src_expr}, {cama_expr}
                FROM {table}
                WHERE owner_name ILIKE %s
                LIMIT %s
                """,
                (re.sub(r"([\\%_])", r"\\\1", owner_name.strip()), int(limit)),
            )
            return [
                {"bbl": r[0], "address": r[1], "owner_name": r[2], "source_system": r[3] or default_src, "cama_site_link": r[4] or ""}
                for r in cur.fetchall()
            ]
    except Exception as exc:
        logger.warning("owner parcel lookup failed (%s/%s): %s", jur, owner_name, exc)
        try:
            conn.rollback()
        except Exception:
            pass
        return []


def check_upstream_freshness(
    conn,
    *,
    jurisdiction: str,
    owner_name: str,
    expected_new_owner: str = "",
    trigger_refresh: bool = True,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Check whether the jurisdiction publishes newer data for the reported parcel(s) and,
    if so, kick off a targeted refresh. Returns a JSON-serializable summary."""
    result: Dict[str, Any] = {"checkedAt": _utc_now_iso(), "jurisdiction": jurisdiction, "parcels": [], "sources": {}}
    parcels = find_owner_parcels(conn, jurisdiction, owner_name)
    if not parcels:
        result.update({"newerDataAvailable": None, "refresh": {"status": "not_checked", "message": "Reported owner not found in loaded parcels."}})
        return result

    newer_targets: Dict[str, Dict[str, Any]] = {}
    superseded_any: List[Dict[str, Any]] = []
    for p in parcels:
        src = p["source_system"]
        spec = SOURCE_UPSTREAMS.get(src)
        if src not in result["sources"]:
            vint = loaded_source_vintage(conn, src, jurisdiction)
            src_info: Dict[str, Any] = {"vintage": vint, "registered": bool(spec)}
            if spec:
                layer_url = resolve_layer_url(src, conn=conn)
                src_info["layerUrl"] = layer_url
                lmeta: Dict[str, Any] = {}
                if layer_url:
                    lmeta = layer_last_edit(layer_url)
                    src_info["upstreamLayer"] = lmeta
                    sup = find_superseding_layers(layer_url, lmeta.get("last_edit_ms"))
                    if not lmeta.get("ok") or sup:
                        try:
                            from api.upstream_discovery import diagnose_and_heal_upstream

                            heal = diagnose_and_heal_upstream(
                                conn,
                                {
                                    "source_key": spec.get("probe") or src,
                                    "jurisdiction": spec.get("jurisdiction") or jurisdiction,
                                    "label": spec.get("label") or src,
                                    "kind": "arcgis",
                                    "url": layer_url,
                                    "expected_fields": [f for f in (spec.get("id_field"), spec.get("owner_field")) if f],
                                },
                                auto_apply=not dry_run,
                            )
                            src_info["selfHealingDiagnosis"] = {
                                "failure_class": heal.get("failure_class"),
                                "diagnosis": heal.get("diagnosis"),
                                "auto_healed": heal.get("auto_healed", False),
                                "healed_url": heal.get("healed_url"),
                                "top_candidate": (heal.get("candidates") or [None])[0],
                            }
                            if heal.get("auto_healed") and heal.get("healed_url"):
                                layer_url = heal["healed_url"]
                                src_info["layerUrl"] = layer_url
                                lmeta = layer_last_edit(layer_url)
                                src_info["upstreamLayer"] = lmeta
                                sup = []
                        except Exception as exc:
                            logger.warning("self-healing diagnosis failed for %s: %s", src, exc)
                    if sup:
                        src_info["supersedingLayers"] = sup
                        superseded_any.extend(sup)
                elif spec.get("socrata_meta_url"):
                    from api.upstream_discovery import resolve_effective_url

                    soc_url = resolve_effective_url(conn, src, spec["socrata_meta_url"])
                    lmeta = socrata_last_edit(soc_url)
                    src_info["upstreamLayer"] = lmeta

                t_key = spec.get("group") or f"jur_{spec.get('jurisdiction', jurisdiction)}"
                if (
                    lmeta.get("ok")
                    and vint.get("sourceVintage")
                    and lmeta.get("last_edit_date")
                    and lmeta["last_edit_date"] > str(vint["sourceVintage"])
                    and (spec.get("group") or spec.get("refresh_cmd"))
                ):
                    newer_targets.setdefault(t_key, {
                        "reason": f"{src} upstream edited {lmeta['last_edit_date']} > loaded {vint['sourceVintage']}",
                        "custom_cmd": spec.get("refresh_cmd"),
                    })
            result["sources"][src] = src_info

        entry = dict(p)
        if spec and result["sources"][src].get("layerUrl"):
            up = upstream_parcel_owner(spec, result["sources"][src]["layerUrl"], p["bbl"])
            entry["upstream"] = up
            if up.get("found") and up.get("owner"):
                changed = normalize_owner(up["owner"]) != normalize_owner(p["owner_name"])
                entry["upstreamOwnerDiffers"] = changed
                if expected_new_owner:
                    entry["upstreamMatchesReportedOwner"] = (
                        normalize_owner(expected_new_owner) in normalize_owner(up["owner"])
                        or normalize_owner(up["owner"]) in normalize_owner(expected_new_owner)
                    )
                if changed and (spec.get("group") or spec.get("refresh_cmd")):
                    t_key = spec.get("group") or f"jur_{spec.get('jurisdiction', jurisdiction)}"
                    newer_targets.setdefault(t_key, {
                        "reason": f"Upstream owner for {p['bbl']} is now '{up['owner']}' (loaded: '{p['owner_name']}')",
                        "custom_cmd": spec.get("refresh_cmd"),
                    })
        result["parcels"].append(entry)

    result["newerDataAvailable"] = bool(newer_targets or superseded_any)
    result["supersedingLayers"] = superseded_any
    refreshes: List[Dict[str, Any]] = []
    for t_key, info in newer_targets.items():
        if trigger_refresh:
            r = trigger_group_refresh(conn, t_key, reason=info["reason"], dry_run=dry_run, custom_cmd=info.get("custom_cmd"))
        else:
            r = {"status": "not_triggered", "message": "trigger_refresh disabled"}
        refreshes.append({"group": t_key, "reason": info["reason"], **r})
    if refreshes:
        result["refresh"] = refreshes[0] if len(refreshes) == 1 else {"status": refreshes[0]["status"], "message": "; ".join(x.get("message", "") for x in refreshes), "groups": refreshes}
    elif superseded_any:
        result["refresh"] = {
            "status": "needs_source_update",
            "message": "A newer sibling layer exists upstream (" + ", ".join(s["name"] for s in superseded_any) + "); update the ingest URL, then refresh.",
        }
    else:
        result["refresh"] = {"status": "not_needed", "message": "Upstream source has no newer data for this parcel yet."}
    return result


def audit_all_registered_upstreams(conn) -> Dict[str, Any]:
    """Proactive cross-jurisdiction upstream freshness & superseded-layer audit across
    every registered dataset in `SOURCE_UPSTREAMS`."""
    entries: List[Dict[str, Any]] = []
    superseded_total = 0
    fresher_total = 0
    for src, spec in sorted(SOURCE_UPSTREAMS.items()):
        jur = spec.get("jurisdiction", "")
        vint = loaded_source_vintage(conn, src, jur)
        layer_url = resolve_layer_url(src, conn=conn)
        lmeta: Dict[str, Any] = {}
        sup: List[Dict[str, Any]] = []
        if layer_url:
            lmeta = layer_last_edit(layer_url)
            sup = find_superseding_layers(layer_url, lmeta.get("last_edit_ms"))
        elif spec.get("socrata_meta_url"):
            lmeta = socrata_last_edit(spec["socrata_meta_url"])

        up_dt = lmeta.get("last_edit_date")
        ld_dt = vint.get("sourceVintage")
        fresher = bool(up_dt and ld_dt and up_dt > str(ld_dt))
        if fresher:
            fresher_total += 1
        if sup:
            superseded_total += len(sup)
        entries.append({
            "source_system": src,
            "jurisdiction": jur.upper(),
            "label": spec.get("label") or src,
            "loaded_vintage": ld_dt,
            "loaded_at": vint.get("loadedAt"),
            "upstream_edit_date": up_dt,
            "upstream_ok": lmeta.get("ok"),
            "fresher_upstream_available": fresher,
            "superseding_layers": sup,
        })
    return {
        "checked_at": _utc_now_iso(),
        "total_sources": len(entries),
        "fresher_count": fresher_total,
        "superseded_count": superseded_total,
        "sources": entries,
    }
