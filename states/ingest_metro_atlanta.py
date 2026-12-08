#!/usr/bin/env python3
"""
states/ingest_metro_atlanta.py
==============================
Source-only Metro Atlanta (`atlanta`) property parcel, corporate-registry piercing
(`us_ga` + cross-state `oc_*`), code enforcement, business-only tax delinquency,
federal housing subsidy/REAC, and CT-standard Depth-4 BFS network builder.

Counties loaded (6-county Metro Atlanta open-owner GIS spine, ~1.34M raw parcels):
  1. Fulton County   (`GA-FUL-*`, 15 cities incl. Atlanta, Sandy Springs, South Fulton, Roswell, Alpharetta, East Point, College Park)
  2. Gwinnett County (`GA-GWI-*`, Lawrenceville, Duluth, Norcross, Peachtree Corners, Snellville, Buford)
  3. Cobb County     (`GA-COB-*`, Marietta, Smyrna, Kennesaw, Mableton, Austell)
  4. DeKalb County   (`GA-DEK-*`, Eastern Atlanta, Decatur, Brookhaven, Dunwoody, Chamblee, Stonecrest, Clarkston, Tucker)
  5. Clayton County  (`GA-CLA-*`, Jonesboro, Forest Park, Riverdale, Morrow)
  6. Fayette County  (`GA-FAY-*`, Fayetteville, Peachtree City, Tyrone)

Strict Source-Only & Privacy Rules:
  - Zero fabricated owners, units, coordinates, or cross-parcel guesses.
  - Tax delinquency strictly restricted to `is_business_owned_parcel(owner_name)`.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import datetime as dt
import io
import json
import math
import os
import re
import sys
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import psycopg2
from psycopg2.extras import RealDictCursor, execute_values
import requests

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from api.nationwide_schema import ensure_jurisdiction_partition, ensure_nationwide_parent_tables
from api.oc_linker import demangle_assessor_owner
from api.populate_cities import (
    GENERIC_OWNER_NAMES,
    is_public_entity,
    normalize_link_address,
    normalize_owner_name,
    source_float,
    source_int,
    source_text,
)
from api.shared_utils import (
    compose_address,
    is_business_owned_parcel,
    is_excluded_third_party_entity,
    normalize_mailing_address_coarse,
    strip_benign_care_of_prefix,
)
from states.ingest_statewide_parcels import (
    _clean_zip5,
    _parse_any_date,
    build_and_save_state_networks,
)

HTTP_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TheyOwnWhatPublicRecordsSync/1.0)"}

# Metro Atlanta bounding box (WGS84)
ATL_BOUNDS = (33.10, 34.50, -85.05, -83.65)

# Official Fulton County `Tyler_Cities` TaxCode -> City Name table
FULTON_TAXDIST_CITIES: Dict[str, str] = {
    "5": "ATLANTA",
    "05": "ATLANTA",
    "10": "ALPHARETTA",
    "15": "COLLEGE PARK",
    "20": "EAST POINT",
    "25": "FAIRBURN",
    "30": "HAPEVILLE",
    "35": "MOUNTAIN PARK",
    "40": "PALMETTO",
    "45": "ROSWELL",
    "50": "UNION CITY",
    "55": "SOUTH FULTON",
    "56": "MILTON",
    "57": "JOHNS CREEK",
    "59": "SANDY SPRINGS",
    "65": "CHATTAHOOCHEE HILLS",
}

FULTON_PARCELS_URL = "https://services1.arcgis.com/AQDHTHDrZzfsFsB5/arcgis/rest/services/Tax_Parcels/FeatureServer/0"
FULTON_TYLER_URL = "https://services1.arcgis.com/AQDHTHDrZzfsFsB5/arcgis/rest/services/Tyler_TaxParcels/FeatureServer/0"
GWINNETT_PARCELS_URL = "https://services3.arcgis.com/RfpmnkSAQleRbndX/arcgis/rest/services/FYT_Owner_Data/FeatureServer/1"
COBB_PARCELS_URL = "https://gis.cobbcounty.gov/gisserver/rest/services/tax/taxassessorsdaily/MapServer/0"
# Upgraded from `PARCEL_TAX_JOIN` (frozen 2025-03-10) to live `TaxParcelsOD` (edited daily).
DEKALB_JOIN_URL = "https://services2.arcgis.com/IxVN2oUE9EYLSnPE/arcgis/rest/services/TaxParcelsOD/FeatureServer/0"
DEKALB_2025_URL = "https://services2.arcgis.com/IxVN2oUE9EYLSnPE/arcgis/rest/services/Tax_Parcels_2025/FeatureServer/0"
CLAYTON_PARCELS_URL = "https://gis.claytoncountyga.gov/server/rest/services/TaxAssessor/Parcels/MapServer/0"
CLAYTON_SD_URL = "https://services5.arcgis.com/m528W8U8YDYeMPrQ/arcgis/rest/services/Clayton_GIS_SD_TAXPARCELS/FeatureServer/0"
FAYETTE_PARCELS_URL = "https://services5.arcgis.com/Hg5aLg4LtSINzVWa/arcgis/rest/services/TaxParcels_public/FeatureServer/0"

DEKALB_CODE_URL = "https://services2.arcgis.com/IxVN2oUE9EYLSnPE/arcgis/rest/services/Code_Comp_Dept_05132025/FeatureServer/0"
CLAYTON_CODE_URL = "https://services5.arcgis.com/m528W8U8YDYeMPrQ/arcgis/rest/services/Dashboard__Code_Cases/FeatureServer/0"
CLAYTON_DELINQ_URL = "https://services5.arcgis.com/m528W8U8YDYeMPrQ/arcgis/rest/services/delinquent_parcels/FeatureServer/0"
ARC_EVICTION_HOTSPOTS_URL = "https://www.arcgis.com/sharing/rest/content/items/13ef9cdae2c1437fb61c310c992ba5d8/data"


def _resolve_db_url() -> str:
    raw = os.environ.get("DATABASE_URL", "postgresql://user:password@127.0.0.1:5432/ctdata")
    if "@ctdata_db" in raw and not os.path.exists("/.dockerenv"):
        return raw.replace("@ctdata_db", "@127.0.0.1")
    return raw


def log(msg: str) -> None:
    ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] [ATLANTA] {msg}", flush=True)


def _get_json_retry(
    session: requests.Session,
    url: str,
    params: Dict[str, Any],
    timeout: int = 45,
    attempts: int = 4,
) -> Dict[str, Any]:
    last_exc: Optional[Exception] = None
    for attempt in range(1, attempts + 1):
        try:
            resp = session.get(url, params=params, timeout=timeout)
            if resp.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f"HTTP {resp.status_code}")
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict) and "error" in data:
                raise RuntimeError(f"ArcGIS error: {data['error']}")
            return data
        except Exception as exc:
            last_exc = exc
            if attempt < attempts:
                time.sleep(min(1.5 * attempt, 6.0))
    raise RuntimeError(f"Failed {url} after {attempts} attempts: {last_exc}")


def _extract_coords(feat: Dict[str, Any]) -> Tuple[Optional[float], Optional[float]]:
    min_lat, max_lat, min_lon, max_lon = ATL_BOUNDS
    cent = feat.get("centroid")
    if isinstance(cent, dict) and cent.get("x") is not None and cent.get("y") is not None:
        try:
            lng, lat = float(cent["x"]), float(cent["y"])
            if min_lat <= lat <= max_lat and min_lon <= lng <= max_lon:
                return round(lat, 6), round(lng, 6)
        except (TypeError, ValueError):
            pass

    geom = feat.get("geometry")
    if isinstance(geom, dict):
        if geom.get("x") is not None and geom.get("y") is not None:
            try:
                lng, lat = float(geom["x"]), float(geom["y"])
                if min_lat <= lat <= max_lat and min_lon <= lng <= max_lon:
                    return round(lat, 6), round(lng, 6)
            except (TypeError, ValueError):
                pass
        rings = geom.get("rings")
        if isinstance(rings, list) and rings and isinstance(rings[0], list) and rings[0]:
            pts = rings[0]
            sx = sy = 0.0
            n = 0
            for pt in pts:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2 and pt[0] is not None and pt[1] is not None:
                    sx += float(pt[0])
                    sy += float(pt[1])
                    n += 1
            if n > 0:
                lng, lat = sx / n, sy / n
                if min_lat <= lat <= max_lat and min_lon <= lng <= max_lon:
                    return round(lat, 6), round(lng, 6)
    return None, None


def _fetch_oid_bounds(url: str, oid_field: str = "OBJECTID") -> Tuple[int, int]:
    sess = requests.Session()
    sess.headers.update(HTTP_HEADERS)
    data = _get_json_retry(
        sess,
        f"{url}/query",
        {
            "where": "1=1",
            "outStatistics": json.dumps(
                [
                    {"statisticType": "min", "onStatisticField": oid_field, "outStatisticFieldName": "min_id"},
                    {"statisticType": "max", "onStatisticField": oid_field, "outStatisticFieldName": "max_id"},
                ]
            ),
            "f": "json",
        },
    )
    attrs = ((data.get("features") or [{}])[0]).get("attributes") or {}
    return int(attrs.get("min_id") or 0), int(attrs.get("max_id") or 0)


def _sharded_arcgis_fetch(
    label: str,
    url: str,
    out_fields: str,
    mapper: Callable[[Dict[str, Any]], Optional[tuple]],
    *,
    oid_field: str = "OBJECTID",
    where: str = "1=1",
    geo_mode: str = "centroid",  # 'centroid' | 'rings' | 'none'
    page_size: int = 1000,
    shards: int = 8,
) -> List[tuple]:
    t0 = time.time()
    min_id, max_id = _fetch_oid_bounds(url, oid_field=oid_field)
    if max_id <= 0:
        log(f"  ⚠ {label}: empty OID bounds")
        return []

    span = max(1, math.ceil((max_id - min_id + 1) / shards))
    ranges = []
    cur_start = min_id
    while cur_start <= max_id:
        cur_end = min(max_id, cur_start + span - 1)
        ranges.append((cur_start, cur_end))
        cur_start = cur_end + 1

    def _worker(lo_hi: Tuple[int, int]) -> List[tuple]:
        lo, hi = lo_hi
        sess = requests.Session()
        sess.headers.update(HTTP_HEADERS)
        out: List[tuple] = []
        cursor_id = lo - 1
        while cursor_id < hi:
            clause = f"{oid_field} > {cursor_id} AND {oid_field} <= {hi}"
            if where and where != "1=1":
                clause = f"({where}) AND {clause}"
            params: Dict[str, Any] = {
                "where": clause,
                "outFields": out_fields,
                "orderByFields": f"{oid_field} ASC",
                "resultRecordCount": page_size,
                "f": "json",
            }
            if geo_mode == "centroid":
                params["returnGeometry"] = "false"
                params["returnCentroid"] = "true"
                params["outSR"] = "4326"
            elif geo_mode == "rings":
                params["returnGeometry"] = "true"
                params["outSR"] = "4326"
                params["geometryPrecision"] = "4"
            else:
                params["returnGeometry"] = "false"

            payload = _get_json_retry(sess, f"{url}/query", params)
            feats = payload.get("features") or []
            if not feats:
                break
            max_seen = cursor_id
            for feat in feats:
                attrs = feat.get("attributes") or {}
                oid_val = attrs.get(oid_field)
                if oid_val is not None and int(oid_val) > max_seen:
                    max_seen = int(oid_val)
                mapped = mapper(feat)
                if mapped is not None:
                    out.append(mapped)
            if max_seen <= cursor_id:
                break
            cursor_id = max_seen
            if len(feats) < page_size and not payload.get("exceededTransferLimit"):
                break
        return out

    results: List[tuple] = []
    with ThreadPoolExecutor(max_workers=min(shards, len(ranges))) as pool:
        futs = [pool.submit(_worker, r) for r in ranges]
        for fut in as_completed(futs):
            results.extend(fut.result())

    log(f"  ✓ {label}: harvested {len(results):,} valid records in {time.time() - t0:.1f}s")
    return results


_GA_PUBLIC_OWNER_RE = re.compile(
    r"^(?:(?:FULTON|DEKALB|GWINNETT|COBB|CLAYTON|FAYETTE)\s+COUNT(?:Y|NY)(?:\s+GA|\s+GEORGIA)?|"
    r"MARTA\b.*|METROPOLITAN\s+ATLANTA\s+RAPID\b.*|"
    r"(?:JOINT\s+)?DEVELOPMENT\s+AUTHORITY\b.*|ATLANTA\s+DEVELOPMENT\s+AUTHORITY\b.*|"
    r"HOUSING\s+AUTHORITY\b.*|CITY\s+OF\s+[A-Z\s]+|STATE\s+OF\s+GEORGIA\b.*)$",
    re.IGNORECASE,
)


def _make_parcel_tuple(
    *,
    bbl: str,
    address: str,
    borough: str,
    zip_code: Optional[str],
    owner1: str,
    owner2: Optional[str] = None,
    mailing_address: str = "",
    explicit_mail_state: Optional[str] = None,
    land_use: Optional[str] = None,
    bld_class: Optional[str] = None,
    num_floors: Optional[int] = None,
    units_res: Optional[int] = None,
    year_built: Optional[int] = None,
    assessed_total: Optional[float] = None,
    appraised_total: Optional[float] = None,
    last_sale_date: Optional[dt.date] = None,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    cama_site_link: Optional[str] = None,
    source_system: str = "METRO_ATLANTA_GIS",
) -> Optional[tuple]:
    addr_clean = source_text(address)
    own_clean = source_text(owner1)
    if not bbl or not addr_clean or not own_clean:
        return None
    if own_clean.upper() in GENERIC_OWNER_NAMES:
        return None
    if is_public_entity(own_clean) or is_excluded_third_party_entity(own_clean) or _GA_PUBLIC_OWNER_RE.match(own_clean):
        return None

    mail_raw = source_text(mailing_address) or ""
    dem = demangle_assessor_owner(
        own_clean,
        owner2=source_text(owner2),
        care_of=None,
        mailing_address=mail_raw,
        explicit_mailing_state=source_text(explicit_mail_state),
        col_max_len=50,
    )
    cl_own = dem.cleaned_owner or own_clean
    cl_mail = strip_benign_care_of_prefix(mail_raw)
    yr = year_built if (year_built and 1780 <= year_built <= 2030) else None
    u_val = units_res if (units_res is not None and 0 < units_res <= 10000) else None
    ass_val = assessed_total if (assessed_total is not None and assessed_total > 0) else None
    app_val = appraised_total if (appraised_total is not None and appraised_total > 0) else None

    return (
        "atlanta",
        bbl[:80],
        addr_clean,
        borough.upper()[:80],
        _clean_zip5(zip_code),
        cl_own,
        dem.owner_norm or normalize_owner_name(cl_own),
        dem.care_of_entity,
        dem.is_truncated,
        mail_raw or None,
        normalize_link_address(cl_mail) if cl_mail else None,
        normalize_mailing_address_coarse(cl_mail) if cl_mail else None,
        dem.mailing_state or source_text(explicit_mail_state),
        source_text(land_use),
        source_text(bld_class),
        num_floors if (num_floors and 0 < num_floors <= 120) else None,
        u_val,
        u_val,
        yr,
        ass_val,
        app_val,
        last_sale_date,
        lat,
        lng,
        cama_site_link,
        source_system,
    )


def harvest_all_metro_atlanta_parcels(conn) -> int:
    ensure_nationwide_parent_tables(conn)
    ensure_jurisdiction_partition(conn, "atlanta")

    all_rows: List[tuple] = []
    seen_bbls: set[str] = set()

    # 1. Fulton County: valuation lookup from Tyler_TaxParcels + current Tax_Parcels
    log("▶ 1/6 Harvesting Fulton County (Atlanta, Sandy Springs, South Fulton, Roswell, Alpharetta, East Point, College Park)...")
    fulton_vals: Dict[str, Tuple[Optional[float], Optional[float], Optional[float]]] = {}

    def _map_fulton_val(feat: Dict[str, Any]) -> Optional[tuple]:
        a = feat.get("attributes") or {}
        pid = source_text(a.get("ParcelID"))
        if not pid:
            return None
        return (
            pid,
            source_float(a.get("TotAssess")),
            source_float(a.get("TotAppr")),
            source_float(a.get("ImprAppr")),
        )

    for pid, tass, tappr, impappr in _sharded_arcgis_fetch(
        "Fulton Tyler Valuations",
        FULTON_TYLER_URL,
        "OBJECTID,ParcelID,TotAssess,TotAppr,ImprAppr",
        _map_fulton_val,
        geo_mode="none",
        page_size=1000,
        shards=8,
    ):
        fulton_vals[pid] = (tass, tappr, impappr)

    def _map_fulton(feat: Dict[str, Any]) -> Optional[tuple]:
        a = feat.get("attributes") or {}
        pid = source_text(a.get("ParcelID"))
        owner = source_text(a.get("Owner"))
        addr = source_text(a.get("Address"))
        if not pid or not owner or not addr:
            return None
        tass, tappr, impappr = fulton_vals.get(pid, (None, None, None))
        liv_u = source_int(a.get("LivUnits"))
        # Prune unaddressed 0-unit unimproved paper lots ("0 STREET RD")
        if addr.startswith("0 ") and (not liv_u or liv_u <= 0) and (not impappr or impappr <= 0):
            return None
        td = str(a.get("TaxDist") or "").strip()
        city_nm = FULTON_TAXDIST_CITIES.get(td) or FULTON_TAXDIST_CITIES.get(td.lstrip("0"))
        boro = f"{city_nm} (FULTON)" if city_nm else "FULTON COUNTY"
        mail = compose_address(a.get("OwnerAddr1"), a.get("OwnerAddr2"))
        lat, lng = _extract_coords(feat)
        pid_compact = re.sub(r"\s+", "", pid)
        return _make_parcel_tuple(
            bbl=f"GA-FUL-{pid_compact}",
            address=addr,
            borough=boro,
            zip_code=_clean_zip5(a.get("OwnerAddr2")) if mail and addr.upper()[:10] in mail.upper() else None,
            owner1=owner,
            mailing_address=mail,
            land_use=source_text(a.get("LUCode")),
            bld_class=source_text(a.get("ClassCode")),
            units_res=liv_u,
            assessed_total=tass,
            appraised_total=tappr,
            lat=lat,
            lng=lng,
            cama_site_link=f"https://iaspublicaccess.fultoncountyga.gov/search/commonsearch.aspx?mode=parid",
            source_system="FULTON_COUNTY_GIS",
        )

    fulton_rows = _sharded_arcgis_fetch(
        "Fulton Tax_Parcels",
        FULTON_PARCELS_URL,
        "OBJECTID,ParcelID,Address,Owner,OwnerAddr1,OwnerAddr2,TaxDist,LUCode,ClassCode,LivUnits",
        _map_fulton,
        where="Owner IS NOT NULL",
        geo_mode="centroid",
        page_size=1000,
        shards=10,
    )
    fulton_vals.clear()
    for r in fulton_rows:
        if r[1] not in seen_bbls:
            seen_bbls.add(r[1])
            all_rows.append(r)

    # 2. Gwinnett County
    log("▶ 2/6 Harvesting Gwinnett County (Lawrenceville, Duluth, Norcross, Peachtree Corners, Snellville)...")

    def _map_gwinnett(feat: Dict[str, Any]) -> Optional[tuple]:
        a = feat.get("attributes") or {}
        pin = source_text(a.get("TAXPIN")) or source_text(a.get("PIN"))
        owner1 = source_text(a.get("OWNER1"))
        addr = source_text(a.get("LOCADDR"))
        if not pin or not owner1 or not addr:
            return None
        dwlg = source_float(a.get("DWLGVAL1"))
        if addr.startswith("0 ") and (not dwlg or dwlg <= 0):
            return None
        city = source_text(a.get("LOCCITY"))
        boro = f"{city.upper()} (GWINNETT)" if city else "GWINNETT COUNTY"
        mail = compose_address(a.get("MAILADDR"), a.get("MAILCITY"), a.get("MAILSTAT"), a.get("MAILZIP"))
        lat, lng = _extract_coords(feat)
        pid_compact = re.sub(r"[^A-Z0-9_-]", "", pin.upper())
        return _make_parcel_tuple(
            bbl=f"GA-GWI-{pid_compact}",
            address=addr,
            borough=boro,
            zip_code=source_text(a.get("LOCZIP")),
            owner1=owner1,
            owner2=source_text(a.get("OWNER2")),
            mailing_address=mail,
            explicit_mail_state=source_text(a.get("MAILSTAT")),
            land_use=source_text(a.get("PCDESC")),
            bld_class=source_text(a.get("PROPCLAS")),
            assessed_total=source_float(a.get("TAXTOT1")),
            appraised_total=source_float(a.get("TOTVAL1")),
            lat=lat,
            lng=lng,
            source_system="GWINNETT_COUNTY_GIS",
        )

    for r in _sharded_arcgis_fetch(
        "Gwinnett FYT_Owner_Data",
        GWINNETT_PARCELS_URL,
        "OBJECTID,PIN,TAXPIN,LOCADDR,LOCCITY,LOCZIP,OWNER1,OWNER2,MAILADDR,MAILCITY,MAILSTAT,MAILZIP,DWLGVAL1,TOTVAL1,TAXTOT1,PROPCLAS,PCDESC",
        _map_gwinnett,
        where="OWNER1 IS NOT NULL",
        geo_mode="centroid",
        page_size=2000,
        shards=8,
    ):
        if r[1] not in seen_bbls:
            seen_bbls.add(r[1])
            all_rows.append(r)

    # 3. Cobb County
    log("▶ 3/6 Harvesting Cobb County (Marietta, Smyrna, Kennesaw, Mableton, Austell)...")

    def _map_cobb(feat: Dict[str, Any]) -> Optional[tuple]:
        a = feat.get("attributes") or {}
        pin = source_text(a.get("PARID")) or source_text(a.get("PIN"))
        owner1 = source_text(a.get("OWNER_NAM1"))
        addr = source_text(a.get("SITUS_ADDR"))
        if not pin or not owner1 or not addr:
            return None
        addr_norm_sp = re.sub(r"\s+", " ", addr).strip()
        fmv_bldg = source_float(a.get("FMV_BLDG"))
        if (addr_norm_sp.startswith("0 ") or not re.match(r"^\d", addr_norm_sp)) and (not fmv_bldg or fmv_bldg <= 0):
            return None
        mail = compose_address(a.get("OWNER_ADDR"), a.get("OWNER_CITY"), a.get("OWNER_STAT"), a.get("OWNER_ZIP"))
        lat, lng = _extract_coords(feat)
        pid_compact = re.sub(r"[^A-Z0-9_-]", "", pin.upper())
        return _make_parcel_tuple(
            bbl=f"GA-COB-{pid_compact}",
            address=addr_norm_sp,
            borough="COBB COUNTY",
            zip_code=None,
            owner1=owner1,
            owner2=source_text(a.get("OWNER_NAM2")),
            mailing_address=mail,
            explicit_mail_state=source_text(a.get("OWNER_STAT")),
            bld_class=source_text(a.get("CLASS")),
            assessed_total=source_float(a.get("ASV_TOTAL")),
            appraised_total=source_float(a.get("FMV_TOTAL")),
            lat=lat,
            lng=lng,
            cama_site_link=f"https://assessor.cobbcounty.gov/",
            source_system="COBB_COUNTY_DAILY_ASSESSOR",
        )

    for r in _sharded_arcgis_fetch(
        "Cobb Daily Assessor Parcels",
        COBB_PARCELS_URL,
        "OBJECTID,PIN,PARID,SITUS_ADDR,OWNER_NAM1,OWNER_NAM2,OWNER_ADDR,OWNER_CITY,OWNER_STAT,OWNER_ZIP,FMV_BLDG,FMV_TOTAL,ASV_TOTAL,CLASS",
        _map_cobb,
        where="OWNER_NAM1 IS NOT NULL",
        geo_mode="rings",
        page_size=2000,
        shards=8,
    ):
        if r[1] not in seen_bbls:
            seen_bbls.add(r[1])
            all_rows.append(r)

    # 4. DeKalb County: Tax_Parcels_2025 fresh valuation overlay + PARCEL_TAX_JOIN IASWorld owners
    log("▶ 4/6 Harvesting DeKalb County (Eastern Atlanta, Decatur, Brookhaven, Dunwoody, Chamblee, Stonecrest)...")
    dekalb_2025_vals: Dict[str, Tuple[Optional[float], Optional[float], Optional[float]]] = {}

    def _map_dek_val(feat: Dict[str, Any]) -> Optional[tuple]:
        a = feat.get("attributes") or {}
        pid = source_text(a.get("ParcelID"))
        if not pid:
            return None
        return (
            pid,
            source_float(a.get("ASSESSED_VALUE")),
            source_float(a.get("APPRAISED_VALUE")),
            source_float(a.get("BLDG_VALUE")),
        )

    for pid, ass25, app25, bldg25 in _sharded_arcgis_fetch(
        "DeKalb 2025 Valuations",
        DEKALB_2025_URL,
        "OBJECTID,ParcelID,ASSESSED_VALUE,APPRAISED_VALUE,BLDG_VALUE",
        _map_dek_val,
        geo_mode="none",
        page_size=2000,
        shards=6,
    ):
        dekalb_2025_vals[pid] = (ass25, app25, bldg25)

    def _map_dekalb(feat: Dict[str, Any]) -> Optional[tuple]:
        a = feat.get("attributes") or {}
        pid = source_text(a.get("PARCELID")) or source_text(a.get("LOWPARCELID")) or source_text(a.get("PARID"))
        owner1 = source_text(a.get("OWNERNME1"))
        addr = source_text(a.get("SITEADDRESS"))
        if not pid or not owner1 or not addr:
            return None
        ass25, app25, bldg25 = dekalb_2025_vals.get(pid, (None, None, None))
        bldg_v = bldg25 if bldg25 is not None else source_float(a.get("BLDG_VALUE"))
        if addr.startswith("0 ") and (not bldg_v or bldg_v <= 0):
            return None
        city = source_text(a.get("CITY")) or source_text(a.get("CVTTXDSCRP"))
        boro = f"{city.upper()} (DEKALB)" if city else "DEKALB COUNTY"
        mail = compose_address(a.get("PSTLADDRESS"), a.get("PSTLCITY"), a.get("PSTLSTATE"), a.get("PSTLZIP5"))
        lat, lng = _extract_coords(feat)
        if lat is None or lng is None:
            lat = source_float(a.get("Lat"))
            lng = source_float(a.get("Longitude"))
        yr = source_int(a.get("RESYRBLT")) or source_int(a.get("YRBLT"))
        pid_compact = re.sub(r"\s+", "", pid)
        return _make_parcel_tuple(
            bbl=f"GA-DEK-{pid_compact}",
            address=addr,
            borough=boro,
            zip_code=source_text(a.get("ZIP")),
            owner1=owner1,
            owner2=source_text(a.get("OWNERNME2")),
            mailing_address=mail,
            explicit_mail_state=source_text(a.get("PSTLSTATE")),
            land_use=source_text(a.get("USEDSCRP")) or source_text(a.get("LANDUSE")) or source_text(a.get("Land_use_code")),
            bld_class=source_text(a.get("CLASSCD")) or source_text(a.get("CLASSDSCRP")) or source_text(a.get("CLASS")),
            num_floors=source_int(a.get("FLOORCOUNT")) or source_int(a.get("STORIES")),
            year_built=yr,
            assessed_total=source_float(a.get("CNTASSDVAL")) or ass25 or source_float(a.get("assessed_value")),
            appraised_total=source_float(a.get("TOTAPR1")) or app25 or source_float(a.get("Appraised_value")),
            lat=lat,
            lng=lng,
            source_system="DEKALB_COUNTY_IASWORLD_GIS",
        )

    dek_rows = _sharded_arcgis_fetch(
        "DeKalb TaxParcelsOD",
        DEKALB_JOIN_URL,
        "OBJECTID,PARCELID,LOWPARCELID,SITEADDRESS,CITY,ZIP,CVTTXDSCRP,OWNERNME1,OWNERNME2,PSTLADDRESS,PSTLCITY,PSTLSTATE,PSTLZIP5,RESYRBLT,FLOORCOUNT,CNTASSDVAL,TOTAPR1,CLASSCD,CLASSDSCRP,USEDSCRP,LANDUSE,Lat,Longitude",
        _map_dekalb,
        where="OWNERNME1 IS NOT NULL",
        geo_mode="centroid",
        page_size=2000,
        shards=8,
    )
    dekalb_2025_vals.clear()
    for r in dek_rows:
        if r[1] not in seen_bbls:
            seen_bbls.add(r[1])
            all_rows.append(r)

    # 5. Clayton County
    log("▶ 5/6 Harvesting Clayton County (Jonesboro, Forest Park, Riverdale, Morrow)...")
    clayton_sales: Dict[str, dt.date] = {}

    def _map_cla_sale(feat: Dict[str, Any]) -> Optional[tuple]:
        a = feat.get("attributes") or {}
        pid = source_text(a.get("PARCELID"))
        sd = _parse_any_date(a.get("SALEDATE"))
        if pid and sd:
            return (pid, sd)
        return None

    for pid, sd in _sharded_arcgis_fetch(
        "Clayton Sale Dates",
        CLAYTON_SD_URL,
        "OBJECTID,PARCELID,SALEDATE",
        _map_cla_sale,
        geo_mode="none",
        page_size=2000,
        shards=4,
    ):
        clayton_sales[pid] = sd

    def _map_clayton(feat: Dict[str, Any]) -> Optional[tuple]:
        a = feat.get("attributes") or {}
        pid = source_text(a.get("PARCELID"))
        owner = source_text(a.get("OWNERNME"))
        addr = source_text(a.get("SITEADDRES"))
        if not pid or not owner or not addr:
            return None
        yr = source_int(a.get("YEARBUILT"))
        if addr.startswith("0 ") and (not yr or yr <= 0):
            return None
        city = source_text(a.get("SITECITY"))
        boro = f"{city.upper()} (CLAYTON)" if city else "CLAYTON COUNTY"
        mail = compose_address(a.get("PSTLADDRES"), a.get("PSTLCITY"), a.get("PSTLSTATE"), a.get("PSTLZIP5"))
        lat, lng = _extract_coords(feat)
        prop_card = source_text(a.get("PROPCARD"))
        pid_compact = re.sub(r"\s+", "", pid)
        return _make_parcel_tuple(
            bbl=f"GA-CLA-{pid_compact}",
            address=addr,
            borough=boro,
            zip_code=source_text(a.get("SITEZIP5")),
            owner1=owner,
            mailing_address=mail,
            explicit_mail_state=source_text(a.get("PSTLSTATE")),
            land_use=source_text(a.get("STRUCTYPE")),
            bld_class=source_text(a.get("ZONE")),
            year_built=yr,
            assessed_total=source_float(a.get("ASSESSVAL")),
            appraised_total=source_float(a.get("APPRVAL")),
            last_sale_date=clayton_sales.get(pid),
            lat=lat,
            lng=lng,
            cama_site_link=prop_card if (prop_card and prop_card.startswith("http")) else None,
            source_system="CLAYTON_COUNTY_TAX_ASSESSOR",
        )

    for r in _sharded_arcgis_fetch(
        "Clayton TaxAssessor/Parcels",
        CLAYTON_PARCELS_URL,
        "OBJECTID,PARCELID,OWNERNME,SITEADDRES,SITECITY,SITEZIP5,PSTLADDRES,PSTLCITY,PSTLSTATE,PSTLZIP5,ZONE,STRUCTYPE,YEARBUILT,APPRVAL,ASSESSVAL,PROPCARD",
        _map_clayton,
        where="OWNERNME IS NOT NULL",
        geo_mode="rings",
        page_size=2000,
        shards=4,
    ):
        if r[1] not in seen_bbls:
            seen_bbls.add(r[1])
            all_rows.append(r)
    clayton_sales.clear()

    # 6. Fayette County
    log("▶ 6/6 Harvesting Fayette County (Fayetteville, Peachtree City, Tyrone)...")

    def _map_fayette(feat: Dict[str, Any]) -> Optional[tuple]:
        a = feat.get("attributes") or {}
        pid = source_text(a.get("PARCELID"))
        owner1 = source_text(a.get("OWNERNME1"))
        addr = source_text(a.get("SITEADDRESS"))
        if not pid or not owner1 or not addr:
            return None
        yr = source_int(a.get("RESYRBLT"))
        if addr.startswith("0 ") and (not yr or yr <= 0):
            return None
        lat, lng = _extract_coords(feat)
        pid_compact = re.sub(r"\s+", "", pid)
        return _make_parcel_tuple(
            bbl=f"GA-FAY-{pid_compact}",
            address=addr,
            borough="FAYETTE COUNTY",
            zip_code=None,
            owner1=owner1,
            owner2=source_text(a.get("OWNERNME2")),
            mailing_address=source_text(a.get("PSTLADDRESS")) or "",
            land_use=source_text(a.get("USEDSCRP")),
            bld_class=source_text(a.get("CLASSCD")),
            year_built=yr,
            assessed_total=source_float(a.get("CNTASSDVAL")),
            lat=lat,
            lng=lng,
            source_system="FAYETTE_COUNTY_GIS",
        )

    for r in _sharded_arcgis_fetch(
        "Fayette TaxParcels_public",
        FAYETTE_PARCELS_URL,
        "OBJECTID,PARCELID,SITEADDRESS,OWNERNME1,OWNERNME2,PSTLADDRESS,CLASSCD,USEDSCRP,RESYRBLT,CNTASSDVAL",
        _map_fayette,
        where="OWNERNME1 IS NOT NULL",
        geo_mode="centroid",
        page_size=2000,
        shards=4,
    ):
        if r[1] not in seen_bbls:
            seen_bbls.add(r[1])
            all_rows.append(r)

    log(f"▶ Writing {len(all_rows):,} unified Metro Atlanta parcels into `atlanta_properties`...")
    insert_sql = """
        INSERT INTO atlanta_properties (
            jurisdiction, bbl, address, borough, zip_code, owner_name, owner_name_norm,
            owner_co_name, owner_is_truncated, mailing_address, mailing_address_norm,
            mailing_address_coarse, mailing_state, land_use, bld_class, num_floors,
            units_res, units_total, year_built, assessed_total, appraised_total,
            last_sale_date, latitude, longitude, cama_site_link, source_system
        ) VALUES %s
        ON CONFLICT (jurisdiction, bbl) DO UPDATE SET
            address = EXCLUDED.address,
            borough = EXCLUDED.borough,
            owner_name = EXCLUDED.owner_name,
            owner_name_norm = EXCLUDED.owner_name_norm,
            mailing_address = EXCLUDED.mailing_address,
            mailing_address_norm = EXCLUDED.mailing_address_norm,
            mailing_address_coarse = EXCLUDED.mailing_address_coarse,
            assessed_total = COALESCE(EXCLUDED.assessed_total, atlanta_properties.assessed_total),
            appraised_total = COALESCE(EXCLUDED.appraised_total, atlanta_properties.appraised_total),
            latitude = COALESCE(EXCLUDED.latitude, atlanta_properties.latitude),
            longitude = COALESCE(EXCLUDED.longitude, atlanta_properties.longitude),
            updated_at = NOW();
    """
    with conn.cursor() as cur:
        cur.execute("TRUNCATE TABLE atlanta_properties;")
        for i in range(0, len(all_rows), 15000):
            execute_values(cur, insert_sql, all_rows[i : i + 15000], page_size=3000)
        cur.execute("ANALYZE atlanta_properties;")
    conn.commit()
    log(f"✅ Loaded {len(all_rows):,} Metro Atlanta parcels into `atlanta_properties`.")
    return len(all_rows)


def build_ga_phoenix_lineage(conn) -> int:
    """Compute dissolved -> active Georgia LLC Phoenix lineage directly from `oc_companies` + `oc_officers`."""
    log("▶ Computing Georgia (`us_ga`) dissolved -> active Phoenix LLC lineage...")
    t0 = time.time()
    with conn.cursor() as cur:
        cur.execute("DELETE FROM oc_phoenix_llc_lineage WHERE jurisdiction_code = 'us_ga';")
        cur.execute("DROP TABLE IF EXISTS tmp_ga_clean_co, tmp_ga_hq_cohesive, tmp_ga_co_off;")
        cur.execute(
            """
            CREATE TEMP TABLE tmp_ga_clean_co ON COMMIT DROP AS
            WITH co_addr AS (
                SELECT
                    c.jurisdiction_code,
                    c.company_number,
                    TRIM(c.name) AS company_name,
                    NOT COALESCE(c.is_active, TRUE) AS is_inactive,
                    COALESCE(c.incorporation_date::text, '') AS inc_date,
                    COALESCE(c.dissolution_date::text, '') AS diss_date,
                    COALESCE(NULLIF(c.mailing_address_coarse, ''), NULLIF(c.registered_address_coarse, '')) AS hq_addr_norm
                FROM oc_companies c
                WHERE c.jurisdiction_code = 'us_ga'
                  AND COALESCE(c.is_nonprofit, FALSE) = FALSE
                  AND c.name ~* '\\y(LLC|L\\.L\\.C\\.|LP|L\\.P\\.|REALTY|PROPERTIES|HOLDINGS|APARTMENTS|HOUSING|RESIDENTIAL|MANAGEMENT|ESTATES)\\y'
            )
            SELECT c.*
            FROM co_addr c
            LEFT JOIN oc_registered_agent_addresses ra ON ra.address_coarse = c.hq_addr_norm
            WHERE c.hq_addr_norm IS NOT NULL
              AND LENGTH(c.hq_addr_norm) >= 12
              AND c.hq_addr_norm ~ '^[0-9]+\\s+'
              AND ra.address_coarse IS NULL;
            """
        )
        cur.execute("CREATE INDEX ON tmp_ga_clean_co (hq_addr_norm);")
        cur.execute("ANALYZE tmp_ga_clean_co;")
        cur.execute(
            """
            CREATE TEMP TABLE tmp_ga_hq_cohesive ON COMMIT DROP AS
            SELECT hq_addr_norm
            FROM tmp_ga_clean_co
            GROUP BY 1
            HAVING COUNT(DISTINCT company_number) BETWEEN 2 AND 45;
            """
        )
        cur.execute("CREATE INDEX ON tmp_ga_hq_cohesive (hq_addr_norm);")
        cur.execute("ANALYZE tmp_ga_hq_cohesive;")
        cur.execute(
            """
            CREATE TEMP TABLE tmp_ga_co_off ON COMMIT DROP AS
            SELECT
                c.jurisdiction_code,
                c.company_number,
                c.company_name,
                c.is_inactive,
                c.inc_date,
                c.diss_date,
                c.hq_addr_norm,
                o.name_norm AS officer_norm
            FROM tmp_ga_clean_co c
            JOIN tmp_ga_hq_cohesive h ON h.hq_addr_norm = c.hq_addr_norm
            JOIN oc_officers o
              ON o.jurisdiction_code = c.jurisdiction_code
             AND o.company_number = c.company_number
            WHERE o.role_class = 'beneficial_principal'
              AND COALESCE(o.is_corporate_officer, FALSE) = FALSE
              AND LENGTH(COALESCE(o.name_norm, '')) >= 5;
            """
        )
        cur.execute("CREATE INDEX ON tmp_ga_co_off (hq_addr_norm, officer_norm);")
        cur.execute("ANALYZE tmp_ga_co_off;")
        cur.execute(
            """
            INSERT INTO oc_phoenix_llc_lineage (
                jurisdiction_code, hq_addr_norm, shared_officer_norm,
                dissolved_company_num, dissolved_company_name, dissolution_date,
                active_company_num, active_company_name, active_inc_date
            )
            SELECT DISTINCT ON (d.company_number, a.company_number)
                'us_ga',
                d.hq_addr_norm,
                d.officer_norm,
                d.company_number,
                d.company_name,
                d.diss_date,
                a.company_number,
                a.company_name,
                a.inc_date
            FROM tmp_ga_co_off d
            JOIN tmp_ga_co_off a
              ON a.hq_addr_norm = d.hq_addr_norm
             AND a.officer_norm = d.officer_norm
             AND a.company_number <> d.company_number
            WHERE d.is_inactive = TRUE
              AND a.is_inactive = FALSE
              AND (d.diss_date <> '' OR a.inc_date >= d.inc_date)
            ON CONFLICT DO NOTHING;
            """
        )
        inserted = max(0, cur.rowcount)
    conn.commit()
    log(f"  ✓ Inserted {inserted:,} Georgia (`us_ga`) Phoenix LLC predecessor links in {time.time() - t0:.1f}s")
    return inserted


_METRO_ATL_CITIES_RE = re.compile(
    r"(?:,\s*|\s+)(?:"
    r"AVONDALE ESTATES|CHATTAHOOCHEE HILLS|PEACHTREE CORNERS|PEACHTREE CITY|"
    r"STONE MOUNTAIN|BERKELEY LAKE|COLLEGE PARK|FOREST PARK|MOUNTAIN PARK|"
    r"SOUTH FULTON|SUGAR HILL|LAKE SPIVEY|UNION CITY|JOHNS CREEK|SANDY SPRINGS|"
    r"EAST POINT|LAKE CITY|LAWRENCEVILLE|FAYETTEVILLE|STOCKBRIDGE|BROOKHAVEN|"
    r"ALPHARETTA|STONECREST|LOGANVILLE|ELLENWOOD|RIVERDALE|JONESBORO|DORAVILLE|"
    r"CLARKSTON|HAPEVILLE|MARIETTA|CHAMBLEE|DUNWOODY|LITHONIA|FAIRBURN|PALMETTO|"
    r"NORCROSS|CONYERS|DECATUR|ROSWELL|LILBURN|SMYRNA|AUSTELL|KENNESAW|MABLETON|"
    r"SNELLVILLE|SCOTTDALE|PINE LAKE|GRAYSON|DACULA|DULUTH|BUFORD|TUCKER|CONLEY|"
    r"MORROW|HAMPTON|MILTON|TYRONE|ATLANTA|REX"
    r")(?:\s*,?\s*GA\b.*|\s*$)",
    re.IGNORECASE,
)


def _street_key(addr: str) -> str:
    """Canonical street-only key (strips trailing city/state/ZIP and unit designators)."""
    s = (addr or "").upper().strip()
    s = s.split("\n")[0].split("\r")[0]
    s = _METRO_ATL_CITIES_RE.sub("", s)
    s = re.sub(r"(?:,\s*|\s+)GA\s*\d{0,5}-?\d*$", "", s)
    s = s.split(",")[0]
    s = re.sub(r"\s+(?:APT|UNIT|STE|SUITE|BLDG|#)\s*[A-Z0-9-]*$", "", s)
    return normalize_mailing_address_coarse(s) or ""


def enrich_metro_atlanta_overlays(conn) -> Dict[str, int]:
    """Cross-match GA HUD/USDA/REAC subsidies, DeKalb & Clayton code cases, Clayton business tax
    delinquency, and ARC 2026 Metro Atlanta eviction hotspots into `atlanta_bbl_stats`."""
    log("▶ Indexing `atlanta_properties` street keys & coordinates for strict enrichment joins...")
    addr_to_bbls: Dict[str, List[str]] = defaultdict(list)
    dekalb_addr_to_bbls: Dict[str, List[str]] = defaultdict(list)
    clayton_addr_to_bbls: Dict[str, List[str]] = defaultdict(list)
    owner_by_bbl: Dict[str, str] = {}
    coords_by_bbl: Dict[str, Tuple[float, float]] = {}

    with conn.cursor() as cur:
        cur.execute("SELECT bbl, address, borough, owner_name, latitude, longitude FROM atlanta_properties")
        for bbl, addr, boro, own, lat, lng in cur.fetchall():
            owner_by_bbl[bbl] = own or ""
            if lat is not None and lng is not None:
                coords_by_bbl[bbl] = (float(lat), float(lng))
            sk = _street_key(addr or "")
            if sk and re.match(r"^\d+\s+", sk):
                addr_to_bbls[sk].append(bbl)
                if bbl.startswith("GA-DEK-"):
                    dekalb_addr_to_bbls[sk].append(bbl)
                elif bbl.startswith("GA-CLA-"):
                    clayton_addr_to_bbls[sk].append(bbl)

    stats: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {
            "violations_total": 0,
            "violations_open": 0,
            "violations_last_365d": 0,
            "last_violation_date": None,
            "evictions_total": 0,
            "evictions_last_365d": 0,
            "last_eviction_date": None,
            "nhpd_subsidy": False,
            "nhpd_program": None,
            "nhpd_expiration": None,
            "reac_score": None,
            "reac_date": None,
            "tax_delinquent": False,
            "tax_delinquent_status": None,
            "tax_delinquent_source": None,
        }
    )

    # 1. Federal Housing Subsidies & REAC Scores (GA rows already in Postgres)
    sub_matched = 0
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT address, city, zip_code, program_name, expiry_date, reac_score, reac_date, latitude, longitude
            FROM federal_housing_subsidies
            WHERE state = 'GA'
            """
        )
        for r in cur.fetchall():
            sk = _street_key(r.get("address") or "")
            if not sk:
                continue
            cands = addr_to_bbls.get(sk) or []
            target_bbl = None
            if len(cands) == 1:
                target_bbl = cands[0]
            elif len(cands) > 1 and r.get("latitude") is not None and r.get("longitude") is not None:
                slat, slng = float(r["latitude"]), float(r["longitude"])
                best_d = 999.0
                for cb in cands:
                    if cb in coords_by_bbl:
                        plat, plng = coords_by_bbl[cb]
                        d = math.hypot((plat - slat) * 111_000, (plng - slng) * 92_000)
                        if d < best_d and d <= 150.0:
                            best_d = d
                            target_bbl = cb
            if target_bbl:
                st = stats[target_bbl]
                st["nhpd_subsidy"] = True
                prog = source_text(r.get("program_name"))
                if prog:
                    existing_p = st["nhpd_program"]
                    if not existing_p:
                        st["nhpd_program"] = prog[:120]
                    elif prog not in existing_p and len(existing_p) < 100:
                        st["nhpd_program"] = f"{existing_p}; {prog}"[:120]
                if r.get("expiry_date") and (not st["nhpd_expiration"] or r["expiry_date"] > st["nhpd_expiration"]):
                    st["nhpd_expiration"] = r["expiry_date"]
                if r.get("reac_score") is not None:
                    sc = int(r["reac_score"])
                    if st["reac_score"] is None or sc < st["reac_score"]:
                        st["reac_score"] = sc
                        st["reac_date"] = r.get("reac_date")
                sub_matched += 1
    log(f"  ✓ Matched {sub_matched:,} Georgia HUD/LIHTC/USDA/REAC federal subsidy records to Metro Atlanta parcels")

    # 2. DeKalb County Code Compliance (`Code_Comp_Dept_05132025`) — exact unique DeKalb street match
    closed_re = re.compile(r"\b(?:RESLV|CLOSED|COMPL|PASS|VOID|DISMISS|ABAT)\b", re.IGNORECASE)
    dek_code_matched = 0
    for addr_raw, res_status in _sharded_arcgis_fetch(
        "DeKalb Code Compliance",
        DEKALB_CODE_URL,
        "FID,Address,Result",
        lambda f: (
            source_text((f.get("attributes") or {}).get("Address")),
            source_text((f.get("attributes") or {}).get("Result")),
        ),
        oid_field="FID",
        geo_mode="none",
        page_size=2000,
        shards=2,
    ):
        if not addr_raw:
            continue
        sk = _street_key(addr_raw)
        cands = dekalb_addr_to_bbls.get(sk) or []
        if len(cands) == 1:
            st = stats[cands[0]]
            st["violations_total"] += 1
            if not res_status or not closed_re.search(res_status):
                st["violations_open"] += 1
            dek_code_matched += 1

    # 3. Clayton County Code Cases (`Dashboard__Code_Cases`) — exact unique Clayton street match
    today = dt.date.today()
    cutoff_365 = today - dt.timedelta(days=365)
    cla_code_matched = 0
    for addr_raw, status_raw, opened_raw in _sharded_arcgis_fetch(
        "Clayton Code Cases",
        CLAYTON_CODE_URL,
        "ObjectId,Address,Code_Case_Status,Code_Case_Opened_Date",
        lambda f: (
            source_text((f.get("attributes") or {}).get("Address")),
            source_text((f.get("attributes") or {}).get("Code_Case_Status")),
            (f.get("attributes") or {}).get("Code_Case_Opened_Date"),
        ),
        oid_field="ObjectId",
        geo_mode="none",
        page_size=1000,
        shards=1,
    ):
        if not addr_raw:
            continue
        sk = _street_key(addr_raw)
        cands = clayton_addr_to_bbls.get(sk) or []
        if len(cands) == 1:
            st = stats[cands[0]]
            st["violations_total"] += 1
            if not status_raw or "closed" not in status_raw.lower():
                st["violations_open"] += 1
            dt_open = _parse_any_date(opened_raw)
            if dt_open and dt_open <= today:
                if dt_open >= cutoff_365:
                    st["violations_last_365d"] += 1
                if not st["last_violation_date"] or dt_open > st["last_violation_date"]:
                    st["last_violation_date"] = dt_open
            cla_code_matched += 1
    log(f"  ✓ Matched {dek_code_matched:,} DeKalb + {cla_code_matched:,} Clayton code enforcement cases")

    # 4. Clayton County Tax Delinquent Parcels — STRICT business-owned privacy filter
    tax_matched = 0
    for pid_raw in _sharded_arcgis_fetch(
        "Clayton Delinquent Parcels",
        CLAYTON_DELINQ_URL,
        "FID,PARCELID",
        lambda f: source_text((f.get("attributes") or {}).get("PARCELID")),
        oid_field="FID",
        geo_mode="none",
        page_size=2000,
        shards=1,
    ):
        if not pid_raw:
            continue
        pid_compact = re.sub(r"\s+", "", pid_raw)
        bbl = f"GA-CLA-{pid_compact}"
        own = owner_by_bbl.get(bbl)
        if own and is_business_owned_parcel(own):
            st = stats[bbl]
            st["tax_delinquent"] = True
            st["tax_delinquent_status"] = "Delinquent Parcel List"
            st["tax_delinquent_source"] = "Clayton County GIS Delinquent Parcels"
            tax_matched += 1
    log(f"  ✓ Matched {tax_matched:,} business-owned Clayton tax-delinquent parcels (individual owners excluded)")

    # 5. ARC / Eviction Lab Metro Atlanta Serial-Eviction Hotspots (12-mo ending Feb 2026)
    evic_matched = 0
    try:
        sess = requests.Session()
        sess.headers.update(HTTP_HEADERS)
        resp = sess.get(ARC_EVICTION_HOTSPOTS_URL, timeout=20)
        if resp.status_code == 200 and "xstreet_clean" in resp.text:
            for r in csv.DictReader(io.StringIO(resp.text)):
                sk = _street_key(r.get("xstreet_clean") or "")
                filings = source_int(r.get("filings"))
                if not sk or not filings or filings <= 0:
                    continue
                cands = addr_to_bbls.get(sk) or []
                target_bbl = None
                if len(cands) == 1:
                    target_bbl = cands[0]
                elif len(cands) > 1 and r.get("lat") and r.get("lon"):
                    slat, slng = float(r["lat"]), float(r["lon"])
                    best_d = 999.0
                    for cb in cands:
                        if cb in coords_by_bbl:
                            plat, plng = coords_by_bbl[cb]
                            d = math.hypot((plat - slat) * 111_000, (plng - slng) * 92_000)
                            if d < best_d and d <= 180.0:
                                best_d = d
                                target_bbl = cb
                if target_bbl:
                    st = stats[target_bbl]
                    st["evictions_total"] += filings
                    st["evictions_last_365d"] += filings
                    st["last_eviction_date"] = _parse_any_date(r.get("end_date"))
                    evic_matched += 1
        log(f"  ✓ Matched {evic_matched:,} ARC / Eviction Lab Metro Atlanta eviction hotspot complexes")
    except Exception as exc:
        log(f"  ⚠ ARC eviction hotspot overlay warning: {exc}")

    # Persist into `atlanta_bbl_stats`
    rows_out = [
        (
            "atlanta",
            bbl,
            s["violations_total"],
            s["violations_open"],
            s["violations_last_365d"],
            s["last_violation_date"],
            s["evictions_total"],
            s["evictions_last_365d"],
            s["last_eviction_date"],
            s["nhpd_subsidy"],
            s["nhpd_program"],
            s["nhpd_expiration"],
            s["reac_score"],
            s["reac_date"],
            s["tax_delinquent"],
            s["tax_delinquent_status"],
            s["tax_delinquent_source"],
        )
        for bbl, s in stats.items()
    ]
    with conn.cursor() as cur:
        cur.execute("TRUNCATE TABLE atlanta_bbl_stats;")
        if rows_out:
            execute_values(
                cur,
                """
                INSERT INTO atlanta_bbl_stats (
                    jurisdiction, bbl,
                    violations_total, violations_open, violations_last_365d, last_violation_date,
                    evictions_total, evictions_last_365d, last_eviction_date,
                    nhpd_subsidy, nhpd_program, nhpd_expiration,
                    reac_score, reac_date,
                    tax_delinquent, tax_delinquent_status, tax_delinquent_source
                ) VALUES %s
                """,
                rows_out,
                page_size=3000,
            )
        cur.execute("ANALYZE atlanta_bbl_stats;")
    conn.commit()
    log(f"✅ Populated `atlanta_bbl_stats` ({len(rows_out):,} enriched parcels).")
    return {
        "enriched_parcels": len(rows_out),
        "subsidies": sub_matched,
        "dekalb_code": dek_code_matched,
        "clayton_code": cla_code_matched,
        "clayton_tax_delinquent": tax_matched,
        "arc_eviction_hotspots": evic_matched,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest & build Metro Atlanta (`atlanta`) preview explorer.")
    parser.add_argument("--phoenix", action="store_true", help="Compute us_ga Phoenix LLC lineage")
    parser.add_argument("--harvest", action="store_true", help="Harvest 6-county Metro Atlanta GIS parcels")
    parser.add_argument("--enrich", action="store_true", help="Run subsidy, code, tax, and ARC eviction overlays")
    parser.add_argument("--build-networks", action="store_true", help="Link parcels to OC and build guarded networks")
    parser.add_argument("--all", action="store_true", help="Run full pipeline end-to-end")
    args = parser.parse_args()

    run_all = args.all or not (args.phoenix or args.harvest or args.enrich or args.build_networks)
    conn = psycopg2.connect(_resolve_db_url())
    try:
        ensure_nationwide_parent_tables(conn)
        ensure_jurisdiction_partition(conn, "atlanta")
        if run_all or args.phoenix:
            build_ga_phoenix_lineage(conn)
        if run_all or args.harvest:
            harvest_all_metro_atlanta_parcels(conn)
        if run_all or args.enrich:
            enrich_metro_atlanta_overlays(conn)
        if run_all or args.build_networks:
            log("▶ Linking Metro Atlanta parcels to `us_ga` + cross-state `oc_*` and building Depth-4 BFS networks...")
            n_props, n_nets = build_and_save_state_networks(
                conn,
                "atlanta",
                "GA",
                "METRO_ATLANTA_GIS_AND_GA_SOS",
            )
            log(f"✅ Metro Atlanta network build complete: {n_props:,} parcels -> {n_nets:,} networks!")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
