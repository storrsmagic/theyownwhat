"""
api/completeness_sources.py
===========================
Centralized public data source URL normalization and provenance resolution for
the Data Completeness report (`/api/completeness` and `FreshnessModal.jsx`).

All URLs in this module come directly from official government open-data
portals, county/state GIS rolls, federal HUD/USDA/NHPD portals, or verified
state corporate registries already used by the repository's ingestion workers.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from api.ct_official_records import ACTDATASCOUT_TOWNS, AXISGIS_TOWNS, MAPGEO_TOWNS

_ARCGIS_QUERY_RE = re.compile(
    r"^(https?://.+/(?:FeatureServer|MapServer)/\d+)/query(?:\?.*)?$",
    re.IGNORECASE,
)
_SOCRATA_RESOURCE_RE = re.compile(
    r"^(https?://[^/]+)/(?:resource|api/views)/([a-z0-9]{4}-[a-z0-9]{4})(?:\.(?:json|csv)|/rows\.csv)?(?:\?.*)?$",
    re.IGNORECASE,
)

CT_SYSTEM_SOURCE_URLS: Dict[str, str] = {
    "principals_last_updated": "https://data.ct.gov/d/ka36-64k6",
    "businesses_last_updated": "https://data.ct.gov/d/n7gp-d28j",
    "hartford_ce_last_updated": "https://data.hartford.gov/",
    "ct_portal": "https://geodata.ct.gov/datasets/ctmaps::connecticut-cama-and-parcel-layer/explore",
}

NHPD_PORTAL_URL = "https://preservationdatabase.org/"

# Feeds that are purely internal clustering / graph-rebuild pipeline stages
# rather than external public datasets.
INTERNAL_PIPELINE_FEEDS = frozenset(
    {
        "CHICAGO_NETWORKS",
        "NJ_NETWORKS",
        "NYC_NETWORKS",
    }
)

# Feeds whose upstream `data_source_status.details.source_url` is a raw API
# query or SQL endpoint where a human-browsable official portal URL is clearer.
PREFER_PROVENANCE_SOURCE_URL = frozenset(
    {
        "BOSTON_CODE_ENFORCEMENT",
        "PHILADELPHIA_CODE_ENFORCEMENT",
    }
)

FEED_SOURCE_PROVENANCE: Dict[str, Dict[str, Any]] = {
    # --- VA / NC / OH Code Enforcement ---
    "VA_CODE_ENFORCEMENT": {
        "source_url": "https://data.norfolk.gov/d/agip-sqwc",
        "sources": [
            {
                "source": "City of Norfolk Neighborhood Services Violations (agip-sqwc)",
                "url": "https://data.norfolk.gov/d/agip-sqwc",
            },
        ],
    },
    "NC_CODE_ENFORCEMENT": {
        "source_url": "https://gis.charlottenc.gov/arcgis/rest/services/HNS/CodeEnforcementCasesAll/MapServer/0",
        "sources": [
            {
                "source": "City of Charlotte HNS Code Enforcement Cases",
                "url": "https://gis.charlottenc.gov/arcgis/rest/services/HNS/CodeEnforcementCasesAll/MapServer/0",
            },
        ],
    },
    "OH_CODE_ENFORCEMENT": {
        "source_url": "https://data.clevelandohio.gov/",
        "sources": [
            {
                "source": "Cleveland Complaint & Violation Notices",
                "url": "https://services3.arcgis.com/dty2kHktVXHrqO8i/arcgis/rest/services/Complaint_Violation_Notices/FeatureServer/0",
            },
            {
                "source": "Columbus Code Enforcement Cases",
                "url": "https://maps2.columbus.gov/arcgis/rest/services/Schemas/BuildingZoning/MapServer/23",
            },
            {
                "source": "Cincinnati Code Enforcement (cncm-znd6)",
                "url": "https://data.cincinnati-oh.gov/d/cncm-znd6",
            },
        ],
    },
    # --- NYC & NY Feeds ---
    "NYC": {
        "source_url": "https://opendata.cityofnewyork.us/",
    },
    "NYC_PLUTO": {
        "source_url": "https://data.cityofnewyork.us/d/64uk-42ks",
    },
    "NYC_HPD_REGISTRATIONS": {
        "source_url": "https://data.cityofnewyork.us/d/tesw-yqqr",
    },
    "NYC_HPD_CONTACTS": {
        "source_url": "https://data.cityofnewyork.us/d/feu5-w2e2",
    },
    "NYC_HPD_ENRICHMENT": {
        "source_url": "https://data.cityofnewyork.us/Housing-Development/Housing-Maintenance-Code-Violations/wvxf-dwi5",
        "sources": [
            {
                "source": "NYC HPD Housing Maintenance Code Violations (wvxf-dwi5)",
                "url": "https://data.cityofnewyork.us/d/wvxf-dwi5",
            },
            {
                "source": "NYC HPD Housing Court Litigations (59kj-x8nc)",
                "url": "https://data.cityofnewyork.us/d/59kj-x8nc",
            },
            {
                "source": "NYC DOI Marshal-Executed Evictions (6z8x-wfk4)",
                "url": "https://data.cityofnewyork.us/d/6z8x-wfk4",
            },
        ],
    },
    "NYC_TAX_DELINQUENCY": {
        "source_url": "https://data.cityofnewyork.us/d/9rz4-mjek",
        "sources": [
            {
                "source": "NYC DOF Tax Lien Sale Lists (9rz4-mjek)",
                "url": "https://data.cityofnewyork.us/d/9rz4-mjek",
            },
            {
                "source": "NYC HPD Open Market Order Charges (mdbu-nrqn)",
                "url": "https://data.cityofnewyork.us/d/mdbu-nrqn",
            },
        ],
    },
    "NY_TAX_DELINQUENCY": {
        "source_url": "https://data.cityofnewyork.us/d/9rz4-mjek",
        "sources": [
            {
                "source": "NYC DOF Tax Lien Sale Lists (9rz4-mjek)",
                "url": "https://data.cityofnewyork.us/d/9rz4-mjek",
            },
            {
                "source": "NYC HPD Open Market Order Charges (mdbu-nrqn)",
                "url": "https://data.cityofnewyork.us/d/mdbu-nrqn",
            },
        ],
    },
    "NYC_OPENCORPORATES": {
        "source_url": "https://opencorporates.com/registers/us_ny",
    },
    "BUFFALO_ENFORCEMENT": {
        "source_url": "https://data.buffalony.gov/",
        "sources": [
            {
                "source": "Buffalo Rental Registry (hpqg-ihzt)",
                "url": "https://data.buffalony.gov/d/hpqg-ihzt",
            },
            {
                "source": "Buffalo Code Violations (ivrf-k9vm)",
                "url": "https://data.buffalony.gov/d/ivrf-k9vm",
            },
            {
                "source": "Buffalo Housing Court Cases (k3vq-gzry)",
                "url": "https://data.buffalony.gov/d/k3vq-gzry",
            },
        ],
    },
    "COUNTY_ROLL_NY_ROCHESTER": {
        "source_url": "https://maps.cityofrochester.gov/arcgis/rest/services/App_PropertyInformation/ROC_Parcel_Query_RPS_Merged/MapServer/0",
    },
    "NY_ROCHESTER_NY_RPS_CAMA": {
        "source_url": "https://maps.cityofrochester.gov/arcgis/rest/services/App_PropertyInformation/ROC_Parcel_Query_RPS_Merged/MapServer/0",
    },
    "NY_ROCHESTER_CODE_ENFORCEMENT": {
        "source_url": "https://maps.cityofrochester.gov/arcgis/rest/services/NBD/Building_Blocks_Code_Enforcement/MapServer/0",
    },
    "NY_SYRACUSE_CODE_ENFORCEMENT": {
        "source_url": "https://services6.arcgis.com/bdPqSfflsdgFRVVM/arcgis/rest/services/Code_Violations_V2/FeatureServer/0",
    },
    "NY_SYRACUSE_RENTAL_REGISTRY": {
        "source_url": "https://services6.arcgis.com/bdPqSfflsdgFRVVM/arcgis/rest/services/Syracuse_Rental_Registry/FeatureServer/0",
    },
    # --- FL / MI / MD / DC / PA / MA / IL / MN / OH / MT Feeds ---
    "FL_DBPR_APARTMENTS": {
        "source_url": "https://www.myfloridalicense.com/portalsearches/VerifyLicensee?Mode=0&BoardType=H",
    },
    "FL_ORLANDO_GAINESVILLE_CODE": {
        "source_url": "https://data.cityoforlando.net/d/k6e8-nw6w",
        "sources": [
            {
                "source": "City of Orlando Code Enforcement (k6e8-nw6w)",
                "url": "https://data.cityoforlando.net/d/k6e8-nw6w",
            },
            {
                "source": "City of Gainesville Code Enforcement (vu9p-a5f7)",
                "url": "https://data.cityofgainesville.org/d/vu9p-a5f7",
            },
        ],
    },
    "FL_TAX_DELINQUENCY": {
        "source_url": "https://services.arcgis.com/8Pc9XBTAsYuxx9Ny/arcgis/rest/services/Local_Business_Tax_Feature_Layer_View/FeatureServer/0",
    },
    "MIAMI_TAX_DELINQUENCY": {
        "source_url": "https://services.arcgis.com/8Pc9XBTAsYuxx9Ny/arcgis/rest/services/Local_Business_Tax_Feature_Layer_View/FeatureServer/0",
    },
    "MIAMI": {
        "source_url": "https://opendata.miamidade.gov/",
    },
    "BOSTON": {
        "source_url": "https://data.boston.gov/dataset/property-assessment",
    },
    "BOSTON_CODE_ENFORCEMENT": {
        "source_url": "https://data.boston.gov/",
        "sources": [
            {
                "source": "Analyze Boston Open Data Portal (ISD Building & Public Works Violations)",
                "url": "https://data.boston.gov/",
            },
            {
                "source": "Boston Live SAM Address Layer",
                "url": "https://gis.boston.gov/arcgis/rest/services/SAM/Live_SAM_Address/FeatureServer/1",
            },
        ],
    },
    "CHICAGO": {
        "source_url": "https://datacatalog.cookcountyil.gov/Property-Taxation/Assessor-Parcel-Addresses/3723-97qp",
    },
    "MINNEAPOLIS": {
        "source_url": "https://opendata.minneapolismn.gov/",
    },
    "DETROIT_CODE_ENFORCEMENT": {
        "source_url": "https://services2.arcgis.com/qvkbeam7Wirps6zC/arcgis/rest/services/blight_tickets/FeatureServer/0",
    },
    "DETROIT_COMPLIANCE": {
        "source_url": "https://services2.arcgis.com/qvkbeam7Wirps6zC/arcgis/rest/services/bseed_active_residential_compliance_certificates/FeatureServer/0",
    },
    "DETROIT_RENTAL_REG": {
        "source_url": "https://services2.arcgis.com/qvkbeam7Wirps6zC/arcgis/rest/services/bseed_rental_registrations/FeatureServer/0",
    },
    "BALTIMORE_TAX_DELINQUENCY": {
        "source_url": "https://baltegis.baltimorecity.gov/mapping/rest/services/Housing/Tax_Sale_2026/FeatureServer/0",
    },
    "DC_CODE_ENFORCEMENT": {
        "source_url": "https://opendata.dc.gov/",
    },
    "PHILADELPHIA_CODE_ENFORCEMENT": {
        "source_url": "https://opendataphilly.org/",
    },
    "STATE_ROLL_MT_MSDI": {
        "source_url": "https://gisservice.mt.gov/arcgis/rest/services/msdi_cadastral_map_v1/MapServer/1",
    },
    # --- OH County Rolls ---
    "OH_CUYAHOGA_COUNTY_AUDITOR_CAMA": {
        "source_url": "https://gis.cuyahogacounty.gov/server/rest/services/CCFO/Parcel_Fabric_Taxparcels/FeatureServer/0",
    },
    "COUNTY_ROLL_OH_CUYAHOGA": {
        "source_url": "https://gis.cuyahogacounty.gov/server/rest/services/CCFO/Parcel_Fabric_Taxparcels/FeatureServer/0",
    },
    "OH_FRANKLIN_COUNTY_AUDITOR_CAMA": {
        "source_url": "https://gis.franklincountyohio.gov/hosting/rest/services/ParcelFeatures/Parcel_Features/MapServer/0",
    },
    "OH_HAMILTON_COUNTY_CAGIS_CAMA": {
        "source_url": "https://services.arcgis.com/JyZag7oO4NteHGiq/arcgis/rest/services/Parcel_Polygons/FeatureServer/0",
    },
    "OH_LUCAS_COUNTY_AUDITOR_CAMA": {
        "source_url": "https://lcaudgis.co.lucas.oh.us/gisaudserver/rest/services/Hosted/Parcels_General_Land_Use_Classification/FeatureServer/0",
    },
    "OH_STARK_COUNTY_OH_AUDITOR": {
        "source_url": "https://scgisa.starkcountyohio.gov/arcgis/rest/services/Auditor/StarkCountyParcels/FeatureServer/0",
    },
    "OH_LAKE_COUNTY_OH_AUDITOR": {
        "source_url": "https://gis.lakecountyohio.gov/arcgis/rest/services/Auditor/Parcels_AppraisedValues_Publish/FeatureServer/0",
    },
    "OH_DELAWARE_COUNTY_OH_AUDITOR": {
        "source_url": "https://services2.arcgis.com/ziXVKVy3BiopMCCU/arcgis/rest/services/Parcel/FeatureServer/0",
    },
    "OH_SUMMIT_COUNTY_OH_FISCAL": {
        "source_url": "https://services3.arcgis.com/3Ukh5HzAdI6WZ3KP/arcgis/rest/services/Parcels_SCFO/FeatureServer/0",
    },
    "COUNTY_ROLL_OH_SUMMIT": {
        "source_url": "https://services3.arcgis.com/3Ukh5HzAdI6WZ3KP/arcgis/rest/services/Parcels_SCFO/FeatureServer/0",
    },
    "COUNTY_ROLL_OH_V3": {
        "source_url": "https://gis.franklincountyohio.gov/hosting/rest/services/ParcelFeatures/Parcel_Features/MapServer/0",
        "sources": [
            {
                "source": "Franklin County Auditor Parcels",
                "url": "https://gis.franklincountyohio.gov/hosting/rest/services/ParcelFeatures/Parcel_Features/MapServer/0",
            },
            {
                "source": "Hamilton County CAGIS Parcels",
                "url": "https://services.arcgis.com/JyZag7oO4NteHGiq/arcgis/rest/services/Parcel_Polygons/FeatureServer/0",
            },
            {
                "source": "Lucas County Auditor Parcels",
                "url": "https://lcaudgis.co.lucas.oh.us/gisaudserver/rest/services/Hosted/Parcels_General_Land_Use_Classification/FeatureServer/0",
            },
        ],
    },
    "COUNTY_ROLL_OH_V4": {
        "source_url": "https://scgisa.starkcountyohio.gov/arcgis/rest/services/Auditor/StarkCountyParcels/FeatureServer/0",
        "sources": [
            {
                "source": "Stark County Auditor Parcels",
                "url": "https://scgisa.starkcountyohio.gov/arcgis/rest/services/Auditor/StarkCountyParcels/FeatureServer/0",
            },
            {
                "source": "Lake County Auditor Parcels",
                "url": "https://gis.lakecountyohio.gov/arcgis/rest/services/Auditor/Parcels_AppraisedValues_Publish/FeatureServer/0",
            },
            {
                "source": "Delaware County Auditor Parcels",
                "url": "https://services2.arcgis.com/ziXVKVy3BiopMCCU/arcgis/rest/services/Parcel/FeatureServer/0",
            },
        ],
    },
    # --- MN County Rolls ---
    "MN_HENNEPIN_COUNTY_CAMA": {
        "source_url": "https://gis.hennepin.us/arcgis/rest/services/HennepinData/LAND_PROPERTY/MapServer/1",
    },
    "MN_RAMSEY_COUNTY_CAMA": {
        "source_url": "https://maps.co.ramsey.mn.us/arcgis/rest/services/OpenData/OpenData/FeatureServer/11",
    },
    "MN_DAKOTA_COUNTY_MN_CAMA": {
        "source_url": "https://gis2.co.dakota.mn.us/arcgis/rest/services/DCGIS_OL_PropertyInformation/MapServer/71",
    },
    "MN_ANOKA_COUNTY_MN_METC_CAMA": {
        "source_url": "https://arcgis.metc.state.mn.us/data1/rest/services/parcels/Parcels/FeatureServer/0",
    },
    "MN_OLMSTED_COUNTY_MN_CAMA": {
        "source_url": "https://public.gis.olmstedcounty.gov/arcgis/rest/services/AGOL_Open_Data/Parcels/FeatureServer/0",
    },
    "MN_WASHINGTON_COUNTY_MN_METC_CAMA": {
        "source_url": "https://arcgis.metc.state.mn.us/data1/rest/services/parcels/Parcels/FeatureServer/6",
    },
    "MN_SCOTT_COUNTY_MN_METC_CAMA": {
        "source_url": "https://arcgis.metc.state.mn.us/data1/rest/services/parcels/Parcels/FeatureServer/5",
    },
    "MN_CARVER_COUNTY_MN_METC_CAMA": {
        "source_url": "https://arcgis.metc.state.mn.us/data1/rest/services/parcels/Parcels/FeatureServer/1",
    },
    "COUNTY_ROLL_MN_METRO": {
        "source_url": "https://gis.hennepin.us/arcgis/rest/services/HennepinData/LAND_PROPERTY/MapServer/1",
        "sources": [
            {
                "source": "Hennepin County GIS Parcels",
                "url": "https://gis.hennepin.us/arcgis/rest/services/HennepinData/LAND_PROPERTY/MapServer/1",
            },
            {
                "source": "Ramsey County OpenData Parcels",
                "url": "https://maps.co.ramsey.mn.us/arcgis/rest/services/OpenData/OpenData/FeatureServer/11",
            },
        ],
    },
    "COUNTY_ROLL_MN_V3": {
        "source_url": "https://gis2.co.dakota.mn.us/arcgis/rest/services/DCGIS_OL_PropertyInformation/MapServer/71",
        "sources": [
            {
                "source": "Dakota County Property Information",
                "url": "https://gis2.co.dakota.mn.us/arcgis/rest/services/DCGIS_OL_PropertyInformation/MapServer/71",
            },
            {
                "source": "MetroGIS Anoka County Parcels",
                "url": "https://arcgis.metc.state.mn.us/data1/rest/services/parcels/Parcels/FeatureServer/0",
            },
            {
                "source": "Olmsted County Open Data Parcels",
                "url": "https://public.gis.olmstedcounty.gov/arcgis/rest/services/AGOL_Open_Data/Parcels/FeatureServer/0",
            },
        ],
    },
    "COUNTY_ROLL_MN_V4": {
        "source_url": "https://arcgis.metc.state.mn.us/data1/rest/services/parcels/Parcels/FeatureServer/6",
        "sources": [
            {
                "source": "MetroGIS Washington County Parcels",
                "url": "https://arcgis.metc.state.mn.us/data1/rest/services/parcels/Parcels/FeatureServer/6",
            },
            {
                "source": "MetroGIS Scott County Parcels",
                "url": "https://arcgis.metc.state.mn.us/data1/rest/services/parcels/Parcels/FeatureServer/5",
            },
            {
                "source": "MetroGIS Carver County Parcels",
                "url": "https://arcgis.metc.state.mn.us/data1/rest/services/parcels/Parcels/FeatureServer/1",
            },
        ],
    },
    # --- IL County Rolls ---
    "IL_LAKE_COUNTY_IL_GIS_PARCELS": {
        "source_url": "https://services3.arcgis.com/HESxeTbDliKKvec2/arcgis/rest/services/OpenData_ParcelPolygons/FeatureServer/0",
    },
    "COUNTY_ROLL_IL_LAKE": {
        "source_url": "https://services3.arcgis.com/HESxeTbDliKKvec2/arcgis/rest/services/OpenData_ParcelPolygons/FeatureServer/0",
    },
    "IL_KANE_COUNTY_IL_GIS": {
        "source_url": "https://gistech.countyofkane.org/arcgis/rest/services/KanePINList/MapServer/0",
    },
    "IL_MCHENRY_COUNTY_IL_GIS": {
        "source_url": "https://services1.arcgis.com/6iYC5AXXYapRVNzl/arcgis/rest/services/McHenry_County_TaxParcels/FeatureServer/0",
    },
    "COUNTY_ROLL_IL_V4": {
        "source_url": "https://gistech.countyofkane.org/arcgis/rest/services/KanePINList/MapServer/0",
        "sources": [
            {
                "source": "Kane County GIS PIN Parcels",
                "url": "https://gistech.countyofkane.org/arcgis/rest/services/KanePINList/MapServer/0",
            },
            {
                "source": "McHenry County Tax Parcels",
                "url": "https://services1.arcgis.com/6iYC5AXXYapRVNzl/arcgis/rest/services/McHenry_County_TaxParcels/FeatureServer/0",
            },
        ],
    },
}


def normalize_public_source_url(raw_url: Any) -> Optional[str]:
    """Convert raw machine endpoints into human-browsable public source URLs.

    Rejects non-HTTP(S) values such as local file paths (`data/dc_violations.csv`).
    """
    if not isinstance(raw_url, str):
        return None
    url = raw_url.strip()
    if not url or not re.match(r"^https?://", url, re.IGNORECASE):
        return None

    # Raw Carto SQL endpoint without a query -> official OpenDataPhilly portal
    if url.rstrip("/").lower() == "https://phl.carto.com/api/v2/sql":
        return "https://opendataphilly.org/"

    # ArcGIS REST FeatureServer/MapServer /query -> layer info page
    arcgis_match = _ARCGIS_QUERY_RE.match(url)
    if arcgis_match:
        return arcgis_match.group(1)

    # Socrata /resource/<4x4>.json or /api/views/<4x4>.json -> dataset page /d/<4x4>
    socrata_match = _SOCRATA_RESOURCE_RE.match(url)
    if socrata_match:
        host = socrata_match.group(1)
        dataset_id = socrata_match.group(2)
        return f"{host}/d/{dataset_id}"

    return url


def _normalize_sources_list(items: Any) -> List[Dict[str, Any]]:
    """Return normalized source dicts that contain a valid public HTTP(S) URL, deduplicated by URL."""
    if not isinstance(items, list):
        return []
    out: List[Dict[str, Any]] = []
    seen_urls = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        norm_url = normalize_public_source_url(item.get("url"))
        if not norm_url:
            continue
        dedupe_key = norm_url.rstrip("/").lower()
        if dedupe_key in seen_urls:
            continue
        seen_urls.add(dedupe_key)
        cleaned = dict(item)
        cleaned["url"] = norm_url
        out.append(cleaned)
    return out


def resolve_feed_public_sources(
    source_name: str,
    *,
    raw_source_url: Any = None,
    raw_sources: Any = None,
    statewide_prov: Optional[Dict[str, Any]] = None,
    corp_policy: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    """Resolve canonical `(source_url, sources)` for a `Loaded Data Feeds` card."""
    sname = (source_name or "").strip().upper()
    if sname in INTERNAL_PIPELINE_FEEDS:
        return None, []

    if sname.endswith("_NHPD_ENRICHMENT"):
        return (
            NHPD_PORTAL_URL,
            [
                {
                    "source": "National Housing Preservation Database (NHPD)",
                    "url": NHPD_PORTAL_URL,
                }
            ],
        )

    if sname.startswith("OC_US_"):
        jur_code = sname[3:].lower()
        oc_url = f"https://opencorporates.com/registers/{jur_code}"
        policy_url = normalize_public_source_url((corp_policy or {}).get("live_registry_url"))
        norm_raw = normalize_public_source_url(raw_source_url)
        primary_url = policy_url or norm_raw or oc_url
        sources: List[Dict[str, Any]] = []
        if policy_url:
            reg_label = (
                (corp_policy or {}).get("live_registry_name")
                or (corp_policy or {}).get("label")
                or f"{sname[6:]} Official Business Registry"
            )
            sources.append({"source": reg_label, "url": policy_url})
        elif norm_raw and norm_raw.rstrip("/").lower() != oc_url.rstrip("/").lower():
            sources.append({"source": f"{sname[6:]} Official Business Registry", "url": norm_raw})
        sources.append({"source": f"OpenCorporates Registry ({jur_code})", "url": oc_url})
        return primary_url, _normalize_sources_list(sources)

    prov_entry = FEED_SOURCE_PROVENANCE.get(sname) or {}
    sw_prov = statewide_prov or {}

    norm_raw_url = normalize_public_source_url(raw_source_url)
    prov_url = normalize_public_source_url(prov_entry.get("source_url"))
    sw_url = normalize_public_source_url(sw_prov.get("source_url"))

    if sname in PREFER_PROVENANCE_SOURCE_URL:
        resolved_url = prov_url or norm_raw_url or sw_url
    else:
        resolved_url = norm_raw_url or prov_url or sw_url

    # Merge any existing valid sub-sources with curated provenance sub-sources
    merged_sources = _normalize_sources_list(raw_sources)
    if prov_entry.get("sources"):
        seen = {item["url"].rstrip("/").lower() for item in merged_sources}
        for extra in _normalize_sources_list(prov_entry.get("sources")):
            key = extra["url"].rstrip("/").lower()
            if key not in seen:
                seen.add(key)
                merged_sources.append(extra)
    if not merged_sources and sw_prov.get("sources"):
        merged_sources = _normalize_sources_list(sw_prov.get("sources"))

    if not resolved_url and merged_sources:
        resolved_url = merged_sources[0]["url"]

    return resolved_url, merged_sources


def resolve_ct_town_portal_url(town_upper: str, municipal_cfg: Optional[Dict[str, Any]]) -> str:
    """Resolve an official public parcel/assessor portal URL for any Connecticut town."""
    town = (town_upper or "").strip().upper()
    cfg = municipal_cfg if isinstance(municipal_cfg, dict) else None

    if cfg:
        explicit_portal = normalize_public_source_url(cfg.get("portal_url"))
        if explicit_portal:
            return explicit_portal
        cfg_type = str(cfg.get("type") or "").upper()
        if cfg_type == "PROPERTYRECORDCARDS" and cfg.get("towncode"):
            return f"https://www.propertyrecordcards.com/propertyresults.aspx?towncode={cfg['towncode']}"
        if cfg_type in ("MAPXPRESS", "MAPGEO") and cfg.get("domain"):
            return f"https://{cfg['domain']}"
        if cfg_type != "CT_GEODATA_CSV":
            cfg_url = normalize_public_source_url(cfg.get("url"))
            if cfg_url:
                return cfg_url

    if town in ACTDATASCOUT_TOWNS:
        return ACTDATASCOUT_TOWNS[town]
    if town in AXISGIS_TOWNS:
        return AXISGIS_TOWNS[town]
    if town in MAPGEO_TOWNS:
        return f"https://{MAPGEO_TOWNS[town]}"

    return CT_SYSTEM_SOURCE_URLS["ct_portal"]
