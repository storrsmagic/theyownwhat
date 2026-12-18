#!/usr/bin/env python3
"""
updater/enrich_oh_nc_va_violations.py
=====================================
Source-only ingestion of verified official municipal code-enforcement violation
datasets for:
  - Ohio (`oh_bbl_stats`):
      1. Cleveland Issued Building Violations (ArcGIS FeatureServer, exact Cuyahoga Parcel ID)
      2. Columbus Code Enforcement Cases (2020+, ArcGIS MapServer, exact Franklin/Delaware Parcel ID + exact unique address fallback)
      3. Cincinnati Code Enforcement (2020+, Socrata `cncm-znd6`, exact unique Hamilton/Cincinnati address match)
  - North Carolina (`nc_bbl_stats`):
      4. Charlotte Code Enforcement Cases (2020+, ArcGIS MapServer, exact Mecklenburg `ParcelId` -> `NC-37119_<pid>`)
  - Virginia (`va_bbl_stats`):
      5. Norfolk Code Violations (Socrata `agip-sqwc`, exact unique Norfolk street-address match; block-level records skipped)

Strict Source-Only Rules:
  - Never fabricate parcel joins (block-level addresses and ambiguous multi-parcel addresses are skipped).
  - Clamp any upstream typo dates in the future (`> today`) to `None`.
  - Compute real `violations_total`, `violations_open`, `violations_last_365d`, and `last_violation_date`.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import datetime as dt
import json
import logging
import os
import re
import sys
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

import psycopg2
from psycopg2.extras import execute_values
import requests

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from api.shared_utils import normalize_mailing_address_coarse

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("enrich-oh-nc-va")

HTTP_HEADERS = {"User-Agent": "TheyOwnWhatPublicRecordsSync/1.0"}

CLEVELAND_VIOL_URL = (
    "https://services3.arcgis.com/dty2kHktVXHrqO8i/arcgis/rest/services/"
    "Complaint_Violation_Notices/FeatureServer/0/query"
)
COLUMBUS_CE_URL = (
    "https://maps2.columbus.gov/arcgis/rest/services/Schemas/BuildingZoning/MapServer/23/query"
)
CINCINNATI_CE_URL = "https://data.cincinnati-oh.gov/resource/cncm-znd6.json"
CHARLOTTE_CE_URL = (
    "https://gis.charlottenc.gov/arcgis/rest/services/HNS/CodeEnforcementCasesAll/MapServer/0/query"
)
NORFOLK_VIOL_URL = "https://data.norfolk.gov/resource/agip-sqwc.json"

_CLOSED_STATUS_RE = re.compile(
    r"\b(?:CLOSED|COMPL(?:IED|IANCE|ETE|ETED)?|ABATED|RESOLVED|DISMISSED|"
    r"VOID|CANCEL(?:ED|LED)?|NO\s+VIOLATION|UNFOUNDED|WITHDRAWN|EXPIRED|INACTIVE)\b",
    re.IGNORECASE,
)
_BLOCK_ADDR_RE = re.compile(r"\bBLOCK\s+OF\b", re.IGNORECASE)
_UNIT_TAIL_RE = re.compile(r"\s+(?:APT|UNIT|STE|SUITE|FL|FLOOR|#)\s*[A-Z0-9-]*$", re.IGNORECASE)


def _resolve_db_url() -> str:
    raw = os.environ.get("DATABASE_URL", "postgresql://user:password@localhost:5432/ctdata")
    if "@ctdata_db" in raw and not os.path.exists("/.dockerenv"):
        return raw.replace("@ctdata_db", "@127.0.0.1")
    return raw


def _get_json_retry(
    session: requests.Session,
    url: str,
    params: Optional[dict] = None,
    timeout: int = 45,
    attempts: int = 4,
) -> Any:
    last_exc: Optional[Exception] = None
    for attempt in range(1, attempts + 1):
        try:
            resp = session.get(url, params=params, timeout=timeout)
            if resp.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            last_exc = exc
            if attempt < attempts:
                time.sleep(min(2.0 * attempt, 8.0))
    raise RuntimeError(f"Failed fetching {url} after {attempts} attempts: {last_exc}")


def _iter_arcgis_oid(
    session: requests.Session,
    url: str,
    where: str,
    out_fields: str,
    oid_field: str = "OBJECTID",
    page_size: int = 2000,
) -> Iterable[Dict[str, Any]]:
    last_oid = -1
    while True:
        clause = f"({where}) AND {oid_field} > {last_oid}" if where and where != "1=1" else f"{oid_field} > {last_oid}"
        payload = _get_json_retry(
            session,
            url,
            params={
                "where": clause,
                "outFields": out_fields,
                "orderByFields": f"{oid_field} ASC",
                "resultRecordCount": page_size,
                "returnGeometry": "false",
                "f": "json",
            },
            timeout=60,
        )
        if isinstance(payload, dict) and payload.get("error"):
            raise RuntimeError(f"ArcGIS error from {url}: {payload['error']}")
        features = payload.get("features") or []
        if not features:
            break
        max_oid = last_oid
        for feat in features:
            attrs = feat.get("attributes") or {}
            oid_val = attrs.get(oid_field)
            if oid_val is None:
                for k, v in attrs.items():
                    if k.lower() == oid_field.lower():
                        oid_val = v
                        break
            if oid_val is not None:
                try:
                    max_oid = max(max_oid, int(oid_val))
                except (TypeError, ValueError):
                    pass
            yield attrs
        exceeded = bool(payload.get("exceededTransferLimit"))
        if max_oid <= last_oid:
            break
        if not exceeded and len(features) < page_size and len(features) not in (1000, 2000):
            break
        last_oid = max_oid


def _parse_epoch_or_iso_date(val: Any, today: dt.date) -> Optional[dt.date]:
    if val is None or val == "":
        return None
    d: Optional[dt.date] = None
    if isinstance(val, (int, float)):
        try:
            # ArcGIS epoch milliseconds
            ts = val / 1000.0 if abs(val) > 1e11 else float(val)
            d = dt.datetime.utcfromtimestamp(ts).date()
        except Exception:
            return None
    else:
        s = str(val).strip()
        if len(s) >= 10 and s[4] == "-" and s[7] == "-":
            try:
                d = dt.date.fromisoformat(s[:10])
            except ValueError:
                return None
    if d is None or d.year < 1980 or d > today:
        return None
    return d


def _street_key(raw_addr: Optional[str]) -> str:
    """Normalize a local street address (house number + standardized street name, no city/zip)."""
    if not raw_addr:
        return ""
    s = str(raw_addr).strip().upper()
    if not s or _BLOCK_ADDR_RE.search(s):
        return ""
    # Keep street portion before first comma (strips ', CLEVELAND, OH, 44110')
    s = s.split(",")[0].strip()
    s = _UNIT_TAIL_RE.sub("", s).strip()
    norm = normalize_mailing_address_coarse(s)
    if norm:
        return norm
    # Minimal fallback if coarse normalizer dropped a short valid street
    s = re.sub(r"[^A-Z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s if (len(s) >= 5 and re.match(r"^\d+\s+[A-Z]", s)) else ""


def _upsert_bbl_violations(
    conn,
    jur: str,
    agg: Dict[str, Dict[str, Any]],
) -> int:
    """Reset prior violation metrics for `jur` and upsert fresh aggregated counts into `{jur}_bbl_stats`."""
    tbl = f"{jur}_bbl_stats"
    with conn.cursor() as cur:
        cur.execute(
            f"""
            UPDATE public.{tbl}
            SET violations_total = 0,
                violations_open = 0,
                violations_last_365d = 0,
                last_violation_date = NULL
            WHERE COALESCE(violations_total, 0) > 0 OR COALESCE(violations_open, 0) > 0
            """
        )
        rows = [
            (jur, bbl, v["total"], v["open"], v["last_365d"], v["max_date"])
            for bbl, v in agg.items()
            if v["total"] > 0
        ]
        if rows:
            sql = f"""
                INSERT INTO public.{tbl}
                    (jurisdiction, bbl, violations_total, violations_open, violations_last_365d, last_violation_date, updated_at)
                VALUES %s
                ON CONFLICT (jurisdiction, bbl) DO UPDATE SET
                    violations_total     = EXCLUDED.violations_total,
                    violations_open      = EXCLUDED.violations_open,
                    violations_last_365d = EXCLUDED.violations_last_365d,
                    last_violation_date  = EXCLUDED.last_violation_date,
                    updated_at           = NOW()
            """
            for i in range(0, len(rows), 5000):
                execute_values(
                    cur,
                    sql,
                    rows[i:i + 5000],
                    template="(%s, %s, %s, %s, %s, %s, NOW())",
                    page_size=1000,
                )
    conn.commit()
    return len(rows)


def _record_status(
    conn,
    source_name: str,
    status: str,
    details: Dict[str, Any],
    external_last_updated: Optional[dt.date],
    invalidate_cities: Iterable[str],
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO data_source_status
                (source_name, source_type, last_refreshed_at, external_last_updated, refresh_status, details)
            VALUES (%s, 'city_enforcement', NOW(), %s, %s, %s::jsonb)
            ON CONFLICT (source_name) DO UPDATE SET
                source_type           = EXCLUDED.source_type,
                last_refreshed_at     = NOW(),
                external_last_updated = COALESCE(EXCLUDED.external_last_updated, data_source_status.external_last_updated),
                refresh_status        = EXCLUDED.refresh_status,
                details               = EXCLUDED.details
            """,
            (source_name, external_last_updated, status, json.dumps(details, default=str)),
        )
        keys = ["completeness_matrix"]
        for c in invalidate_cities:
            keys.extend([f"city_stats:{c}", f"city_stats:v1:{c}", f"city_stats:v2:{c}"])
        cur.execute("UPDATE kv_cache SET created_at = NOW() - INTERVAL '25 hours' WHERE key = ANY(%s)", (keys,))
        cur.execute("UPDATE kv_cache SET created_at = NOW() - INTERVAL '25 hours' WHERE key LIKE 'monitor_non_ct:%'")
        for c in invalidate_cities:
            cur.execute("UPDATE kv_cache SET created_at = NOW() - INTERVAL '25 hours' WHERE key LIKE %s", (f"city_top_nets:%:{c}:%",))
    conn.commit()


def _bump(agg: Dict[str, Dict[str, Any]], bbl: str, is_open: bool, dt_val: Optional[dt.date], cutoff_365: dt.date) -> None:
    rec = agg.get(bbl)
    if rec is None:
        rec = {"total": 0, "open": 0, "last_365d": 0, "max_date": None}
        agg[bbl] = rec
    rec["total"] += 1
    if is_open:
        rec["open"] += 1
    if dt_val:
        if dt_val >= cutoff_365:
            rec["last_365d"] += 1
        if rec["max_date"] is None or dt_val > rec["max_date"]:
            rec["max_date"] = dt_val


# ---------------------------------------------------------------------------
# 1. OHIO (Cleveland + Columbus + Cincinnati -> oh_bbl_stats)
# ---------------------------------------------------------------------------
def enrich_ohio(conn, session: requests.Session) -> Dict[str, Any]:
    logger.info("▶ [OH] Loading Ohio parcel lookups (Cleveland/Cuyahoga, Columbus/Franklin+Delaware, Cincinnati/Hamilton)...")
    today = dt.date.today()
    cutoff_365 = today - dt.timedelta(days=365)

    cuy_by_pid: Dict[str, str] = {}
    col_by_pid: Dict[str, str] = {}
    col_addr_counts: Dict[str, List[str]] = defaultdict(list)
    ham_addr_counts: Dict[str, List[str]] = defaultdict(list)

    with conn.cursor(name="oh_props_cursor") as cur:
        cur.itersize = 50000
        cur.execute(
            """
            SELECT bbl, borough, address
            FROM public.oh_properties
            WHERE bbl LIKE 'OH-CUY-%' OR bbl LIKE 'OH-FRA-%' OR bbl LIKE 'OH-DEL-%' OR bbl LIKE 'OH-HAM-%'
            """
        )
        for bbl, borough, addr in cur:
            b = str(bbl)
            parts = b.split("-", 2)
            county = parts[1] if len(parts) >= 3 else ""
            raw_pid = parts[2] if len(parts) >= 3 else ""
            pid_alnum = re.sub(r"[^0-9A-Z]", "", raw_pid.upper())
            if county == "CUY":
                if pid_alnum:
                    cuy_by_pid[pid_alnum] = b
                    cuy_by_pid[pid_alnum.zfill(8)] = b
            elif county in ("FRA", "DEL"):
                if pid_alnum:
                    col_by_pid[pid_alnum] = b
                if county == "FRA" and addr and "COLUMBUS" in (borough or "").upper():
                    sk = _street_key(addr)
                    if sk and len(col_addr_counts[sk]) < 2:
                        col_addr_counts[sk].append(b)
            elif county == "HAM":
                if addr:
                    sk = _street_key(addr)
                    if sk and len(ham_addr_counts[sk]) < 2:
                        ham_addr_counts[sk].append(b)

    col_unique_addr = {k: v[0] for k, v in col_addr_counts.items() if len(v) == 1}
    ham_unique_addr = {k: v[0] for k, v in ham_addr_counts.items() if len(v) == 1}
    logger.info(
        "  [OH] Indexed %d Cuyahoga PIDs, %d Columbus PIDs (%d unique addrs), %d unique Hamilton addrs.",
        len(cuy_by_pid), len(col_by_pid), len(col_unique_addr), len(ham_unique_addr),
    )

    agg: Dict[str, Dict[str, Any]] = {}
    city_counts: Dict[str, Dict[str, int]] = {
        "cleveland": {"raw": 0, "matched": 0},
        "columbus": {"raw": 0, "matched": 0},
        "cincinnati": {"raw": 0, "matched": 0},
    }

    # A. Cleveland Issued Building Violations
    logger.info("  [OH/Cleveland] Streaming Issued Building Violations...")
    for r in _iter_arcgis_oid(
        session,
        CLEVELAND_VIOL_URL,
        where="1=1",
        out_fields="OBJECTID,PARCEL_NUMBER,FILE_DATE,ISSUE_DATE,RECORD_STATUS,ACTIVE_VIOLATION",
        oid_field="OBJECTID",
        page_size=2000,
    ):
        city_counts["cleveland"]["raw"] += 1
        pid = re.sub(r"[^0-9A-Z]", "", str(r.get("PARCEL_NUMBER") or "").upper())
        bbl = cuy_by_pid.get(pid) or cuy_by_pid.get(pid.zfill(8))
        if not bbl:
            continue
        city_counts["cleveland"]["matched"] += 1
        active_flag = str(r.get("ACTIVE_VIOLATION") or "").strip().upper()
        status_str = str(r.get("RECORD_STATUS") or "")
        is_open = (active_flag == "YES") or (active_flag == "" and not bool(_CLOSED_STATUS_RE.search(status_str)))
        dt_val = _parse_epoch_or_iso_date(r.get("ISSUE_DATE") or r.get("FILE_DATE"), today)
        _bump(agg, bbl, is_open, dt_val, cutoff_365)
    logger.info("  [OH/Cleveland] %d raw -> %d matched.", city_counts["cleveland"]["raw"], city_counts["cleveland"]["matched"])

    # B. Columbus Code Enforcement Cases (2020+)
    logger.info("  [OH/Columbus] Streaming Code Enforcement Cases (2020+)...")
    for r in _iter_arcgis_oid(
        session,
        COLUMBUS_CE_URL,
        where="B1_FILE_DD >= DATE '2020-01-01'",
        out_fields="OBJECTID,B1_PARCEL_NBR,SITE_ADDRESS,B1_FILE_DD,B1_APPL_STATUS",
        oid_field="OBJECTID",
        page_size=2000,
    ):
        city_counts["columbus"]["raw"] += 1
        pid = re.sub(r"[^0-9A-Z]", "", str(r.get("B1_PARCEL_NBR") or "").upper())
        bbl = col_by_pid.get(pid)
        if not bbl and len(pid) == 9:
            bbl = col_by_pid.get(pid)
        if not bbl and r.get("SITE_ADDRESS"):
            bbl = col_unique_addr.get(_street_key(r.get("SITE_ADDRESS")))
        if not bbl:
            continue
        city_counts["columbus"]["matched"] += 1
        status_str = str(r.get("B1_APPL_STATUS") or "")
        is_open = bool(status_str) and not bool(_CLOSED_STATUS_RE.search(status_str))
        dt_val = _parse_epoch_or_iso_date(r.get("B1_FILE_DD"), today)
        _bump(agg, bbl, is_open, dt_val, cutoff_365)
    logger.info("  [OH/Columbus] %d raw -> %d matched.", city_counts["columbus"]["raw"], city_counts["columbus"]["matched"])

    # C. Cincinnati Code Enforcement (2020+, excluding 'Closed - No Violation')
    logger.info("  [OH/Cincinnati] Streaming Code Enforcement (2020+)...")
    offset = 0
    page = 50000
    while True:
        batch = _get_json_retry(
            session,
            CINCINNATI_CE_URL,
            params={
                "$select": "full_address,entered_date,data_status,status_class",
                "$where": "entered_date >= '2020-01-01T00:00:00' AND data_status != 'CLOS-NO' AND full_address IS NOT NULL",
                "$order": ":id",
                "$limit": page,
                "$offset": offset,
            },
            timeout=45,
        )
        if not batch:
            break
        for r in batch:
            city_counts["cincinnati"]["raw"] += 1
            sk = _street_key(r.get("full_address"))
            bbl = ham_unique_addr.get(sk)
            if not bbl:
                continue
            city_counts["cincinnati"]["matched"] += 1
            sc = str(r.get("status_class") or "").strip().upper()
            ds = str(r.get("data_status") or "").strip().upper()
            is_open = (sc != "CLOS") and (not ds.startswith("CLOS"))
            dt_val = _parse_epoch_or_iso_date(r.get("entered_date"), today)
            _bump(agg, bbl, is_open, dt_val, cutoff_365)
        if len(batch) < page:
            break
        offset += page
    logger.info("  [OH/Cincinnati] %d raw -> %d matched.", city_counts["cincinnati"]["raw"], city_counts["cincinnati"]["matched"])

    written = _upsert_bbl_violations(conn, "oh", agg)
    tot_v = sum(v["total"] for v in agg.values())
    open_v = sum(v["open"] for v in agg.values())
    max_dt = max((v["max_date"] for v in agg.values() if v["max_date"]), default=None)
    summary = {
        "jurisdiction": "oh",
        "sources": "Cleveland Issued Building Violations + Columbus Code Enforcement (2020+) + Cincinnati Code Enforcement (2020+)",
        "matched_parcels": written,
        "total_violations": tot_v,
        "open_violations": open_v,
        "max_date": str(max_dt) if max_dt else None,
        "by_city": city_counts,
    }
    _record_status(conn, "OH_CODE_ENFORCEMENT", "success", summary, external_last_updated=max_dt, invalidate_cities=["oh"])
    logger.info("✓ [OH] Upserted %d parcels (%d violations, %d open, max_date=%s).", written, tot_v, open_v, max_dt)
    return summary


# ---------------------------------------------------------------------------
# 2. NORTH CAROLINA — Charlotte Code Enforcement (2020+ -> nc_bbl_stats)
# ---------------------------------------------------------------------------
def enrich_charlotte(conn, session: requests.Session) -> Dict[str, Any]:
    logger.info("▶ [NC/Charlotte] Loading Mecklenburg County parcel index...")
    today = dt.date.today()
    cutoff_365 = today - dt.timedelta(days=365)

    meck_by_pid: Dict[str, str] = {}
    with conn.cursor(name="nc_meck_cursor") as cur:
        cur.itersize = 50000
        cur.execute("SELECT bbl FROM public.nc_properties WHERE bbl LIKE 'NC-37119_%'")
        for (bbl,) in cur:
            b = str(bbl)
            pid = b.split("_", 1)[1] if "_" in b else ""
            pid_clean = re.sub(r"[^0-9A-Z]", "", pid.upper())
            if pid_clean:
                meck_by_pid[pid_clean] = b
                meck_by_pid[pid_clean.zfill(8)] = b
    logger.info("  [NC/Charlotte] Indexed %d Mecklenburg parcel IDs.", len(meck_by_pid))

    agg: Dict[str, Dict[str, Any]] = {}
    raw_cnt = 0
    matched_cnt = 0
    logger.info("  [NC/Charlotte] Streaming Code Enforcement Cases (2020+)...")
    for r in _iter_arcgis_oid(
        session,
        CHARLOTTE_CE_URL,
        where="CreatedOnCalendarYear >= 2020",
        out_fields="OBJECTID,ParcelId,DateCreated,DateClosed,CaseStatus",
        oid_field="OBJECTID",
        page_size=2000,
    ):
        raw_cnt += 1
        pid = re.sub(r"[^0-9A-Z]", "", str(r.get("ParcelId") or "").upper())
        bbl = meck_by_pid.get(pid) or meck_by_pid.get(pid.zfill(8))
        if not bbl:
            continue
        matched_cnt += 1
        status_str = str(r.get("CaseStatus") or "")
        is_open = (r.get("DateClosed") is None) and not bool(_CLOSED_STATUS_RE.search(status_str))
        dt_val = _parse_epoch_or_iso_date(r.get("DateCreated"), today)
        _bump(agg, bbl, is_open, dt_val, cutoff_365)

    written = _upsert_bbl_violations(conn, "nc", agg)
    tot_v = sum(v["total"] for v in agg.values())
    open_v = sum(v["open"] for v in agg.values())
    max_dt = max((v["max_date"] for v in agg.values() if v["max_date"]), default=None)
    summary = {
        "jurisdiction": "nc",
        "sources": "City of Charlotte HNS Code Enforcement Cases (2020+)",
        "raw_records": raw_cnt,
        "matched_records": matched_cnt,
        "matched_parcels": written,
        "total_violations": tot_v,
        "open_violations": open_v,
        "max_date": str(max_dt) if max_dt else None,
    }
    _record_status(conn, "NC_CODE_ENFORCEMENT", "success", summary, external_last_updated=max_dt, invalidate_cities=["nc"])
    logger.info("✓ [NC/Charlotte] Upserted %d parcels (%d violations, %d open, max_date=%s).", written, tot_v, open_v, max_dt)
    return summary


# ---------------------------------------------------------------------------
# 3. VIRGINIA — Norfolk Code Violations (va_bbl_stats)
# ---------------------------------------------------------------------------
def enrich_norfolk(conn, session: requests.Session) -> Dict[str, Any]:
    logger.info("▶ [VA/Norfolk] Loading Norfolk City unique street-address index...")
    today = dt.date.today()
    cutoff_365 = today - dt.timedelta(days=365)

    addr_counts: Dict[str, List[str]] = defaultdict(list)
    with conn.cursor(name="va_norfolk_cursor") as cur:
        cur.itersize = 50000
        cur.execute("SELECT bbl, address FROM public.va_properties WHERE bbl LIKE 'VA-NORFOLK_CITY-%'")
        for bbl, addr in cur:
            sk = _street_key(addr)
            if sk and len(addr_counts[sk]) < 2:
                addr_counts[sk].append(str(bbl))
    unique_addr = {k: v[0] for k, v in addr_counts.items() if len(v) == 1}
    logger.info("  [VA/Norfolk] Indexed %d unique Norfolk street addresses.", len(unique_addr))

    agg: Dict[str, Dict[str, Any]] = {}
    raw_cnt = 0
    matched_cnt = 0
    skipped_block = 0
    offset = 0
    page = 50000
    while True:
        batch = _get_json_retry(
            session,
            NORFOLK_VIOL_URL,
            params={
                "$select": "address,created_date,status",
                "$where": "address IS NOT NULL",
                "$order": ":id",
                "$limit": page,
                "$offset": offset,
            },
            timeout=45,
        )
        if not batch:
            break
        for r in batch:
            raw_cnt += 1
            raw_a = str(r.get("address") or "")
            if _BLOCK_ADDR_RE.search(raw_a):
                skipped_block += 1
                continue
            bbl = unique_addr.get(_street_key(raw_a))
            if not bbl:
                continue
            matched_cnt += 1
            status_str = str(r.get("status") or "")
            is_open = not bool(_CLOSED_STATUS_RE.search(status_str))
            dt_val = _parse_epoch_or_iso_date(r.get("created_date"), today)
            _bump(agg, bbl, is_open, dt_val, cutoff_365)
        if len(batch) < page:
            break
        offset += page

    written = _upsert_bbl_violations(conn, "va", agg)
    tot_v = sum(v["total"] for v in agg.values())
    open_v = sum(v["open"] for v in agg.values())
    max_dt = max((v["max_date"] for v in agg.values() if v["max_date"]), default=None)
    summary = {
        "jurisdiction": "va",
        "sources": "City of Norfolk Neighborhood Services Violations (agip-sqwc)",
        "raw_records": raw_cnt,
        "skipped_block_level": skipped_block,
        "matched_records": matched_cnt,
        "matched_parcels": written,
        "total_violations": tot_v,
        "open_violations": open_v,
        "max_date": str(max_dt) if max_dt else None,
    }
    _record_status(conn, "VA_CODE_ENFORCEMENT", "success", summary, external_last_updated=max_dt, invalidate_cities=["va"])
    logger.info("✓ [VA/Norfolk] Upserted %d parcels (%d violations, %d open, max_date=%s).", written, tot_v, open_v, max_dt)
    return summary


def clamp_detroit_future_dates(conn) -> int:
    """Fix upstream Detroit BSEED/DAH future date typos (e.g. year 8535) in detroit_bbl_stats."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE public.detroit_bbl_stats
            SET last_violation_date = NULL
            WHERE last_violation_date > CURRENT_DATE
            """
        )
        fixed = cur.rowcount
    conn.commit()
    if fixed:
        logger.info("✓ [DETROIT] Clamped %d upstream future last_violation_date typo(s).", fixed)
    return fixed


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest verified OH, NC (Charlotte), and VA (Norfolk) code violations.")
    parser.add_argument(
        "--targets",
        nargs="+",
        default=["oh", "nc", "va", "detroit_fix"],
        choices=["oh", "nc", "va", "detroit_fix"],
    )
    args = parser.parse_args()

    conn = psycopg2.connect(_resolve_db_url())
    try:
        from api.upstream_discovery import (
            build_unified_upstream_catalog,
            diagnose_and_heal_upstream,
            install_runtime_url_rewriter,
        )

        install_runtime_url_rewriter(conn)
    except Exception:
        build_unified_upstream_catalog = None  # type: ignore[assignment]
        diagnose_and_heal_upstream = None  # type: ignore[assignment]
    session = requests.Session()
    session.headers.update(HTTP_HEADERS)
    report: Dict[str, Any] = {}
    failures = 0

    target_feed_keys = {
        "oh": ["CLEVELAND_BUILDING_VIOLATIONS", "COLUMBUS_CODE_ENFORCEMENT", "CINCINNATI_CODE_ENFORCEMENT"],
        "nc": ["CHARLOTTE_CODE_ENFORCEMENT"],
        "va": ["NORFOLK_CODE_VIOLATIONS"],
    }

    try:
        if "detroit_fix" in args.targets:
            report["detroit_future_dates_clamped"] = clamp_detroit_future_dates(conn)
        for target, fn in (("oh", enrich_ohio), ("nc", enrich_charlotte), ("va", enrich_norfolk)):
            if target not in args.targets:
                continue
            try:
                report[target] = fn(conn, session)
            except Exception as exc:
                logger.exception("✘ [%s] Code violation enrichment failed: %s", target.upper(), exc)
                conn.rollback()
                healed = False
                if build_unified_upstream_catalog and diagnose_and_heal_upstream:
                    cat = build_unified_upstream_catalog()
                    for fkey in target_feed_keys.get(target, []):
                        if fkey in cat:
                            h = diagnose_and_heal_upstream(conn, cat[fkey], auto_apply=True, session=session)
                            logger.info("  [GUARDIAN] %s -> %s (%s)", fkey, h.get("failure_class"), h.get("diagnosis"))
                            healed = healed or bool(h.get("auto_healed"))
                    if healed:
                        try:
                            report[target] = fn(conn, session)
                            continue
                        except Exception:
                            conn.rollback()
                failures += 1
        print("\n=== OH / NC / VA CODE VIOLATION ENRICHMENT REPORT ===")
        print(json.dumps(report, indent=2, default=str))
    finally:
        session.close()
        conn.close()

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
