#!/usr/bin/env python3
"""
updater/enrich_tax_delinquency.py
=================================
Source-only ingestion of official municipal/county tax-delinquency and
business-tax datasets across jurisdictions that publish live, parcel-linked
bulk open data, plus an empirical network-untangling audit.

Strict Privacy Guardrail:
  Tax delinquency is ONLY written and surfaced for **business-owned parcels**
  (verified via `api.shared_utils.is_business_owned_parcel`). Individual-owned
  parcels, personal/family living trusts, decedent estates, and government or
  religious institutions are strictly excluded.

Live Official Sources:
  - Baltimore (`baltimore`): Baltimore City Tax Sale 2026
      https://baltegis.baltimorecity.gov/mapping/rest/services/Housing/Tax_Sale_2026/FeatureServer/0
  - NYC (`nyc`):
      1. NYC DOF Tax Lien Sale Lists (2025 cycle, Socrata `9rz4-mjek`)
      2. NYC HPD Open Market Order (OMO) Emergency Repair Charges (2024+, Socrata `mdbu-nrqn`)
  - Philadelphia (`philadelphia`): City of Philadelphia Dept. of Revenue
      REAL_ESTATE_TAX_DELINQUENCIES ArcGIS FeatureServer (Jun 2022 official snapshot)
  - Miami-Dade (`miami` & `fl` Miami-Dade C23): Miami-Dade County Local Business Tax
      Receipts (2026, ArcGIS `Local_Business_Tax_Feature_Layer_View`), restricted to
      active unpaid accounts tied to the parcel owner or real-estate/housing operation
  - Chicago (`chicago`): Untangling-only audit of Cook County Assessor March 2026
      dual Owner vs. Taxpayer fields (`3723-97qp`); no stale 2014 tax-sale ingestion.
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
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import psycopg2
from psycopg2.extras import RealDictCursor, execute_values
import requests

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from api.nationwide_schema import ensure_nationwide_parent_tables
from api.shared_utils import (
    is_business_owned_parcel,
    is_excluded_third_party_address,
    is_excluded_third_party_entity,
    looks_like_person_owner,
    normalize_business_name,
    normalize_mailing_address_coarse,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("enrich-tax-delinquency")

HTTP_HEADERS = {"User-Agent": "TheyOwnWhatPublicRecordsSync/1.0"}

# Only surface current/live tax-delinquency records; reject frozen multi-year snapshots
# (e.g. Philadelphia Jun 2022, Clayton County Jul 2020, Cook County 2014).
MAX_TAX_DELINQUENCY_AGE_DAYS = 730  # 24 months


def is_fresh_tax_delinquency_date(
    as_of: Optional[dt.date],
    *,
    today: Optional[dt.date] = None,
    max_age_days: int = MAX_TAX_DELINQUENCY_AGE_DAYS,
) -> bool:
    """Return True iff `as_of` is a known date within `max_age_days` of today."""
    if as_of is None:
        return False
    if isinstance(as_of, dt.datetime):
        as_of = as_of.date()
    ref_day = today or dt.date.today()
    return as_of >= (ref_day - dt.timedelta(days=int(max_age_days)))

LEGACY_BBL_STATS_CITIES = (
    "nyc", "baltimore", "philadelphia", "miami", "chicago",
    "boston", "detroit", "dc", "minneapolis", "nj",
)

BALTIMORE_TAX_SALE_2026_URL = (
    "https://baltegis.baltimorecity.gov/mapping/rest/services/Housing/Tax_Sale_2026/FeatureServer/0/query"
)
NYC_TAX_LIEN_SALE_URL = "https://data.cityofnewyork.us/resource/9rz4-mjek.json"
NYC_HPD_OMO_URL = "https://data.cityofnewyork.us/resource/mdbu-nrqn.json"
NYC_DOF_VALUATION_URL = "https://data.cityofnewyork.us/resource/8y4t-faws.json"
PHILLY_TAX_DELINQ_URL = (
    "https://services.arcgis.com/fLeGjb7u4uXqeF9q/arcgis/rest/services/REAL_ESTATE_TAX_DELINQUENCIES/FeatureServer/0/query"
)
MIAMI_LBT_URL = (
    "https://services.arcgis.com/8Pc9XBTAsYuxx9Ny/arcgis/rest/services/Local_Business_Tax_Feature_Layer_View/FeatureServer/0/query"
)
COOK_PARCEL_ADDR_URL = "https://datacatalog.cookcountyil.gov/resource/3723-97qp.json"

_MIAMI_HOUSING_CLASS_RE = re.compile(
    r"\b(?:APARTMENT|APT|RENTAL|REAL\s+ESTATE|PROPERTY\s+MANAGE|ROOMING|BOARDING|"
    r"MOTEL|HOTEL|LODGING|MOBILE\s+HOME|TRAILER\s+PARK|CONDO|LESSOR|LANDLORD)\b",
    re.IGNORECASE,
)
_CO_EXTRACT_RE = re.compile(r"\bC\s*/\s*O\s+(.+)$", re.IGNORECASE)
_NYC_CYCLE_PRIORITY = {
    "FINAL SALE": (5, "Final Sale"),
    "10 DAY NOTICE": (4, "10-Day Notice"),
    "30 DAY NOTICE": (3, "30-Day Notice"),
    "60 DAY NOTICE": (2, "60-Day Notice"),
    "90 DAY NOTICE": (1, "90-Day Notice"),
}
_SERVICER_RE = re.compile(
    r"\b(?:CORELOGIC|LERETA|LOANDEPOT|WELLS\s+FARGO|CHASE|CITIMORTGAGE|BANK\s+OF\s+AMERICA|"
    r"NATIONSTAR|MR\s+COOPER|PENNYMAC|FREEDOM\s+MORTGAGE|ROCKET\s+MORTGAGE|QUICKEN|"
    r"OCWEN|PHH\s+MORTGAGE|SHELLPOINT|SELECT\s+PORTFOLIO|SPS\s+SERVICING|CALIBER\s+HOME|"
    r"FLAGSTAR|U\.?S\.?\s+BANK|PNC\s+BANK|BMO\s+HARRIS|FIFTH\s+THIRD|HUNTINGTON|MORTGAGE|"
    r"ESCROW|TAX\s+SERVIC)\b",
    re.IGNORECASE,
)


def _resolve_db_url() -> str:
    raw = os.environ.get("DATABASE_URL", "postgresql://user:password@localhost:5432/ctdata")
    if "@ctdata_db" in raw and not os.path.exists("/.dockerenv"):
        return raw.replace("@ctdata_db", "@127.0.0.1")
    return raw


def _get_json_retry(
    session: requests.Session,
    url: str,
    params: Optional[dict] = None,
    headers: Optional[dict] = None,
    timeout: int = 45,
    attempts: int = 4,
) -> Any:
    last_exc: Optional[Exception] = None
    for attempt in range(1, attempts + 1):
        try:
            resp = session.get(url, params=params, headers=headers, timeout=timeout)
            if resp.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            last_exc = exc
            if attempt < attempts:
                sleep_s = min(2.0 * attempt, 8.0)
                logger.warning("Retry %d/%d for %s after error: %s", attempt, attempts, url, exc)
                time.sleep(sleep_s)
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
                # Case-insensitive fallback (e.g., ObjectID vs OBJECTID)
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
        if max_oid <= last_oid or len(features) < page_size:
            break
        last_oid = max_oid


def ensure_tax_delinquency_columns(conn) -> None:
    """Idempotently add tax_delinquent* columns to us_bbl_stats and all legacy *_bbl_stats tables."""
    ensure_nationwide_parent_tables(conn)
    with conn.cursor() as cur:
        for city in LEGACY_BBL_STATS_CITIES:
            cur.execute("SELECT to_regclass(%s)", (f"public.{city}_bbl_stats",))
            if not cur.fetchone()[0]:
                continue
            cur.execute(
                f"""
                ALTER TABLE public.{city}_bbl_stats ADD COLUMN IF NOT EXISTS tax_delinquent BOOLEAN DEFAULT FALSE;
                ALTER TABLE public.{city}_bbl_stats ADD COLUMN IF NOT EXISTS tax_delinquent_amount NUMERIC;
                ALTER TABLE public.{city}_bbl_stats ADD COLUMN IF NOT EXISTS tax_delinquent_years INTEGER;
                ALTER TABLE public.{city}_bbl_stats ADD COLUMN IF NOT EXISTS tax_delinquent_status TEXT;
                ALTER TABLE public.{city}_bbl_stats ADD COLUMN IF NOT EXISTS tax_delinquent_as_of DATE;
                ALTER TABLE public.{city}_bbl_stats ADD COLUMN IF NOT EXISTS tax_delinquent_source TEXT;
                """
            )
    conn.commit()
    logger.info("✓ Verified tax_delinquent* schema columns across us_bbl_stats and legacy city tables.")


def _table_has_column(conn, table: str, col: str) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s AND column_name = %s
            LIMIT 1
            """,
            (table, col),
        )
        return cur.fetchone() is not None


def _load_city_properties_index(
    conn,
    city: str,
    bbl_prefix: Optional[str] = None,
) -> Dict[str, Dict[str, Any]]:
    """Load parcel owner & mailing metadata for business-owner gating and untangling audit."""
    tbl = f"{city}_properties"
    has_oc = _table_has_column(conn, tbl, "oc_company_number")
    has_mail = _table_has_column(conn, tbl, "mailing_address_coarse")
    has_mail_raw = _table_has_column(conn, tbl, "mailing_address")
    oc_expr = "oc_company_number" if has_oc else "NULL::text AS oc_company_number"
    mail_expr = "mailing_address_coarse" if has_mail else "NULL::text AS mailing_address_coarse"
    mail_raw_expr = "mailing_address" if has_mail_raw else "NULL::text AS mailing_address"
    where_sql = "WHERE bbl LIKE %s" if bbl_prefix else ""
    params = (f"{bbl_prefix}%",) if bbl_prefix else ()

    props: Dict[str, Dict[str, Any]] = {}
    with conn.cursor(name=f"tax_props_{city}") as cur:
        cur.itersize = 50000
        cur.execute(
            f"SELECT bbl, owner_name, {oc_expr}, {mail_expr}, {mail_raw_expr} FROM public.{tbl} {where_sql}",
            params,
        )
        for bbl, owner_name, oc_num, mail_coarse, mail_raw in cur:
            props[str(bbl)] = {
                "owner_name": owner_name or "",
                "has_oc": bool(oc_num),
                "mail_coarse": mail_coarse or "",
                "mail_raw": mail_raw or "",
            }
    return props


def _load_bbl_to_network(conn, city: str) -> Dict[str, str]:
    """Map BBL -> network_key for network-untangling impact analysis."""
    mapping: Dict[str, str] = {}
    with conn.cursor(name=f"tax_nets_{city}") as cur:
        cur.itersize = 50000
        cur.execute(f"SELECT network_key, bbl_list FROM public.{city}_networks")
        for nkey, bbls in cur:
            if not bbls:
                continue
            for b in bbls:
                mapping[str(b)] = str(nkey)
    return mapping


def _write_tax_delinquency_rows(
    conn,
    city: str,
    rows: List[Tuple[str, bool, Optional[float], Optional[int], str, dt.date, str]],
    reset_bbl_prefix: Optional[str] = None,
) -> int:
    """Atomically reset prior tax_delinquent flags for `city` and upsert verified, fresh business-owned rows."""
    fresh_rows = [r for r in rows if is_fresh_tax_delinquency_date(r[5])]
    if len(fresh_rows) < len(rows):
        logger.info(
            "  [%s] Filtered out %d stale/undated tax delinquency row(s) (>%d days old).",
            city.upper(), len(rows) - len(fresh_rows), MAX_TAX_DELINQUENCY_AGE_DAYS,
        )
    rows = fresh_rows
    tbl = f"{city}_bbl_stats"
    is_partition = _table_has_column(conn, tbl, "jurisdiction")
    with conn.cursor() as cur:
        if reset_bbl_prefix:
            cur.execute(
                f"""
                UPDATE public.{tbl}
                SET tax_delinquent = FALSE,
                    tax_delinquent_amount = NULL,
                    tax_delinquent_years = NULL,
                    tax_delinquent_status = NULL,
                    tax_delinquent_as_of = NULL,
                    tax_delinquent_source = NULL
                WHERE bbl LIKE %s AND COALESCE(tax_delinquent, FALSE) = TRUE
                """,
                (f"{reset_bbl_prefix}%",),
            )
        else:
            cur.execute(
                f"""
                UPDATE public.{tbl}
                SET tax_delinquent = FALSE,
                    tax_delinquent_amount = NULL,
                    tax_delinquent_years = NULL,
                    tax_delinquent_status = NULL,
                    tax_delinquent_as_of = NULL,
                    tax_delinquent_source = NULL
                WHERE COALESCE(tax_delinquent, FALSE) = TRUE
                """
            )
        if rows:
            if is_partition:
                sql = f"""
                    INSERT INTO public.{tbl}
                        (jurisdiction, bbl, tax_delinquent, tax_delinquent_amount, tax_delinquent_years,
                         tax_delinquent_status, tax_delinquent_as_of, tax_delinquent_source, updated_at)
                    VALUES %s
                    ON CONFLICT (jurisdiction, bbl) DO UPDATE SET
                        tax_delinquent        = EXCLUDED.tax_delinquent,
                        tax_delinquent_amount = EXCLUDED.tax_delinquent_amount,
                        tax_delinquent_years  = EXCLUDED.tax_delinquent_years,
                        tax_delinquent_status = EXCLUDED.tax_delinquent_status,
                        tax_delinquent_as_of  = EXCLUDED.tax_delinquent_as_of,
                        tax_delinquent_source = EXCLUDED.tax_delinquent_source,
                        updated_at            = NOW()
                """
                values = [
                    (city, bbl, flag, amt, yrs, status, as_of, src)
                    for bbl, flag, amt, yrs, status, as_of, src in rows
                ]
                template = "(%s, %s, %s, %s, %s, %s, %s, %s, NOW())"
            else:
                sql = f"""
                    INSERT INTO public.{tbl}
                        (bbl, tax_delinquent, tax_delinquent_amount, tax_delinquent_years,
                         tax_delinquent_status, tax_delinquent_as_of, tax_delinquent_source, updated_at)
                    VALUES %s
                    ON CONFLICT (bbl) DO UPDATE SET
                        tax_delinquent        = EXCLUDED.tax_delinquent,
                        tax_delinquent_amount = EXCLUDED.tax_delinquent_amount,
                        tax_delinquent_years  = EXCLUDED.tax_delinquent_years,
                        tax_delinquent_status = EXCLUDED.tax_delinquent_status,
                        tax_delinquent_as_of  = EXCLUDED.tax_delinquent_as_of,
                        tax_delinquent_source = EXCLUDED.tax_delinquent_source,
                        updated_at            = NOW()
                """
                values = rows
                template = "(%s, %s, %s, %s, %s, %s, %s, NOW())"
            for i in range(0, len(values), 5000):
                execute_values(cur, sql, values[i:i + 5000], template=template, page_size=1000)
    conn.commit()
    return len(rows)


def _record_status(
    conn,
    source_name: str,
    status: str,
    details: Dict[str, Any],
    external_last_updated: Optional[dt.date] = None,
    invalidate_cities: Iterable[str] = (),
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO data_source_status
                (source_name, source_type, last_refreshed_at, external_last_updated, refresh_status, details)
            VALUES (%s, 'tax_delinquency', NOW(), %s, %s, %s::jsonb)
            ON CONFLICT (source_name) DO UPDATE SET
                source_type           = EXCLUDED.source_type,
                last_refreshed_at     = NOW(),
                external_last_updated = COALESCE(EXCLUDED.external_last_updated, data_source_status.external_last_updated),
                refresh_status        = EXCLUDED.refresh_status,
                details               = EXCLUDED.details
            """,
            (source_name, external_last_updated, status, json.dumps(details, default=str)),
        )
        cache_keys = ["completeness_matrix"]
        for c in invalidate_cities:
            cache_keys.append(f"city_stats:{c}")
            cache_keys.append(f"city_stats:v1:{c}")
            cache_keys.append(f"city_stats:v2:{c}")
        cur.execute("DELETE FROM kv_cache WHERE key = ANY(%s)", (cache_keys,))
        for c in invalidate_cities:
            cur.execute("DELETE FROM kv_cache WHERE key LIKE %s", (f"city_top_nets:%:{c}:%",))
    conn.commit()
    if invalidate_cities:
        try:
            from api.landing_cache import invalidate_and_refresh_city_caches
            invalidate_and_refresh_city_caches(conn, list(invalidate_cities))
        except Exception as exc:
            logger.debug("Post-tax-delinquency cache refresh skipped for %s: %s", invalidate_cities, exc)


def purge_stale_tax_delinquency_rows(
    conn,
    *,
    max_age_days: int = MAX_TAX_DELINQUENCY_AGE_DAYS,
) -> Dict[str, Any]:
    """Clear undated or stale (>max_age_days) tax_delinquent rows across all *_bbl_stats tables and data_source_status."""
    cutoff = dt.date.today() - dt.timedelta(days=int(max_age_days))
    purged_by_table: Dict[str, int] = {}
    affected_cities: Set[str] = set()

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND column_name = 'tax_delinquent'
              AND table_name LIKE '%\\_bbl\\_stats' ESCAPE '\\'
              AND table_name <> 'us_bbl_stats'
            ORDER BY table_name
            """
        )
        tables = [r[0] for r in cur.fetchall()]
        for tbl in tables:
            cur.execute(
                f"""
                UPDATE public.{tbl}
                SET tax_delinquent = FALSE,
                    tax_delinquent_amount = NULL,
                    tax_delinquent_years = NULL,
                    tax_delinquent_status = NULL,
                    tax_delinquent_as_of = NULL,
                    tax_delinquent_source = NULL
                WHERE COALESCE(tax_delinquent, FALSE) = TRUE
                  AND (tax_delinquent_as_of IS NULL OR tax_delinquent_as_of < %s)
                """,
                (cutoff,),
            )
            if cur.rowcount:
                purged_by_table[tbl] = int(cur.rowcount)
                affected_cities.add(tbl[:-len("_bbl_stats")])

        cur.execute(
            """
            DELETE FROM data_source_status
            WHERE source_name LIKE '%%\\_TAX\\_DELINQUENCY' ESCAPE '\\'
              AND (external_last_updated IS NULL OR external_last_updated < %s)
            RETURNING source_name
            """,
            (cutoff,),
        )
        removed_sources = [r[0] for r in cur.fetchall()]
        for src in removed_sources:
            affected_cities.add(src[:-len("_TAX_DELINQUENCY")].lower())
    conn.commit()

    if affected_cities:
        try:
            from api.landing_cache import invalidate_and_refresh_city_caches
            invalidate_and_refresh_city_caches(conn, sorted(affected_cities))
        except Exception as exc:
            logger.debug("Post-purge cache refresh skipped for %s: %s", sorted(affected_cities), exc)

    logger.info(
        "✓ Purged stale tax delinquency rows (cutoff=%s): tables=%s, removed_sources=%s",
        cutoff.isoformat(), purged_by_table, removed_sources,
    )
    return {
        "cutoff": cutoff.isoformat(),
        "purged_by_table": purged_by_table,
        "removed_sources": removed_sources,
    }


# ---------------------------------------------------------------------------
# 1. BALTIMORE — Official 2026 Tax Sale (baltegis Housing/Tax_Sale_2026)
# ---------------------------------------------------------------------------
def enrich_baltimore(conn, session: requests.Session) -> Dict[str, Any]:
    logger.info("▶ [BALTIMORE] Fetching official Baltimore City Tax Sale 2026...")
    props = _load_city_properties_index(conn, "baltimore")
    # Build normalized Blocklot lookup (trimmed & collapsed internal spacing)
    norm_to_bbl: Dict[str, str] = {}
    for bbl in props:
        norm_to_bbl[" ".join(bbl.upper().split())] = bbl
        norm_to_bbl[re.sub(r"\s+", "", bbl.upper())] = bbl

    raw_rows = list(
        _iter_arcgis_oid(
            session,
            BALTIMORE_TAX_SALE_2026_URL,
            where="1=1",
            out_fields="ObjectID,Blocklot,Address,Owner,LIEN_AMOUNT",
            oid_field="ObjectID",
            page_size=2000,
        )
    )
    logger.info("  [BALTIMORE] Fetched %d Tax Sale 2026 records.", len(raw_rows))

    bbl_to_net = _load_bbl_to_network(conn, "baltimore")
    owner_norm_to_nets: Dict[str, Set[str]] = defaultdict(set)
    for bbl, p in props.items():
        if p["owner_name"] and bbl in bbl_to_net:
            on = normalize_business_name(p["owner_name"])
            if on:
                owner_norm_to_nets[on].add(bbl_to_net[bbl])

    matched = 0
    excluded_nonbusiness = 0
    upsert_by_bbl: Dict[str, Tuple[str, bool, Optional[float], Optional[int], str, dt.date, str]] = {}
    diff_owner_biz = 0
    cross_net_owner_bridges = 0
    sample_bridges: List[Dict[str, str]] = []
    as_of = dt.date(2026, 5, 1)
    source_label = "Baltimore City Tax Sale 2026"

    for r in raw_rows:
        bl_raw = str(r.get("Blocklot") or "").strip().upper()
        if not bl_raw:
            continue
        bbl = norm_to_bbl.get(" ".join(bl_raw.split())) or norm_to_bbl.get(re.sub(r"\s+", "", bl_raw))
        if not bbl:
            continue
        matched += 1
        p = props[bbl]
        if not is_business_owned_parcel(p["owner_name"], has_corporate_registry_match=p["has_oc"]):
            excluded_nonbusiness += 1
            continue

        try:
            lien_amt = float(r.get("LIEN_AMOUNT")) if r.get("LIEN_AMOUNT") is not None else None
        except (TypeError, ValueError):
            lien_amt = None
        if lien_amt is not None and lien_amt <= 0:
            lien_amt = None

        prev = upsert_by_bbl.get(bbl)
        if prev is None or (lien_amt or 0.0) > (prev[2] or 0.0):
            upsert_by_bbl[bbl] = (
                bbl,
                True,
                round(lien_amt, 2) if lien_amt is not None else None,
                None,
                "2026 Tax Sale Lien",
                as_of,
                source_label,
            )

        # Network-untangling check: does Tax_Sale_2026.Owner differ from baltimore_properties.owner_name?
        ts_owner = str(r.get("Owner") or "").strip()
        if ts_owner and is_business_owned_parcel(ts_owner):
            ts_norm = normalize_business_name(ts_owner)
            prop_norm = normalize_business_name(p["owner_name"])
            if ts_norm and prop_norm and ts_norm != prop_norm:
                diff_owner_biz += 1
                cur_net = bbl_to_net.get(bbl)
                other_nets = {n for n in owner_norm_to_nets.get(ts_norm, set()) if n != cur_net}
                if cur_net and other_nets:
                    cross_net_owner_bridges += 1
                    if len(sample_bridges) < 5:
                        sample_bridges.append({
                            "bbl": bbl,
                            "prop_owner": p["owner_name"],
                            "tax_sale_owner": ts_owner,
                        })

    written = _write_tax_delinquency_rows(conn, "baltimore", list(upsert_by_bbl.values()))
    total_amt = round(sum((r[2] or 0.0) for r in upsert_by_bbl.values()), 2)
    summary = {
        "city": "baltimore",
        "source_name": source_label,
        "as_of": as_of.isoformat(),
        "raw_records": len(raw_rows),
        "matched_parcels": matched,
        "business_parcels_delinquent": written,
        "individual_parcels_excluded": excluded_nonbusiness,
        "total_delinquent_amount": total_amt,
        "untangling_audit": {
            "biz_parcels_with_different_tax_sale_owner": diff_owner_biz,
            "potential_cross_network_bridges": cross_net_owner_bridges,
            "sample_bridges": sample_bridges,
        },
    }
    _record_status(conn, "BALTIMORE_TAX_DELINQUENCY", "success", summary, external_last_updated=as_of, invalidate_cities=["baltimore"])
    logger.info("✓ [BALTIMORE] Ingested %d business-owned delinquent parcels ($%.2f); excluded %d non-business parcels.", written, total_amt, excluded_nonbusiness)
    return summary


# ---------------------------------------------------------------------------
# 2. NYC — DOF Tax Lien Sale Lists (2025) + HPD OMO Emergency Repair Charges (2024+)
# ---------------------------------------------------------------------------
def enrich_nyc(conn, session: requests.Session) -> Dict[str, Any]:
    logger.info("▶ [NYC] Fetching NYC DOF Tax Lien Sale Lists (2025) & HPD OMO Emergency Repair Charges (2024+)...")
    socrata_headers = dict(HTTP_HEADERS)
    tok = os.environ.get("NYS_SOCRATA_APP_TOKEN") or os.environ.get("NYC_APP_TOKEN")
    if tok:
        socrata_headers["X-App-Token"] = tok

    props = _load_city_properties_index(conn, "nyc")
    # Also load verified NYC HPD CorporateOwner BBLs so abbreviated PLUTO business names are recognized
    hpd_corp_bbls: Set[str] = set()
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT r.bbl
            FROM public.nyc_hpd_registrations r
            JOIN public.nyc_hpd_contacts c ON c.registration_id = r.registration_id
            WHERE c.contact_type = 'CORPORATEOWNER'
              AND COALESCE(TRIM(c.corporation_name), '') <> ''
            """
        )
        for (bbl,) in cur:
            if bbl:
                hpd_corp_bbls.add(str(bbl))
    logger.info("  [NYC] Loaded %d properties and %d HPD corporate-owner BBLs.", len(props), len(hpd_corp_bbls))

    # A. Stream 2025 Tax Lien Sale Lists (`9rz4-mjek`)
    lien_by_bbl: Dict[str, Dict[str, Any]] = {}
    lien_raw_count = 0
    offset = 0
    page = 50000
    while True:
        batch = _get_json_retry(
            session,
            NYC_TAX_LIEN_SALE_URL,
            params={
                "$select": "month,cycle,borough,block,lot,water_debt_only",
                "$where": "month >= '2025-01-01T00:00:00'",
                "$order": ":id",
                "$limit": page,
                "$offset": offset,
            },
            headers=socrata_headers,
            timeout=45,
        )
        if not batch:
            break
        lien_raw_count += len(batch)
        for r in batch:
            boro = str(r.get("borough") or "").strip()
            blk = str(r.get("block") or "").strip()
            lot = str(r.get("lot") or "").strip()
            if not (boro.isdigit() and blk.isdigit() and lot.isdigit()):
                continue
            bbl = f"{boro}{blk.zfill(5)}{lot.zfill(4)}"
            cyc_raw = str(r.get("cycle") or "").strip().upper()
            prio, cyc_label = _NYC_CYCLE_PRIORITY.get(cyc_raw, (0, str(r.get("cycle") or "Notice").strip()))
            month_str = str(r.get("month") or "")[:10]
            water_only = str(r.get("water_debt_only") or "").strip().upper() == "YES"
            cur_rec = lien_by_bbl.get(bbl)
            if cur_rec is None or prio > cur_rec["prio"]:
                lien_by_bbl[bbl] = {
                    "prio": prio,
                    "cycle": cyc_label,
                    "month": month_str,
                    "water_only": water_only,
                }
        if len(batch) < page:
            break
        offset += page
    logger.info("  [NYC] Streamed %d 2025 Tax Lien Sale rows -> %d distinct BBLs.", lien_raw_count, len(lien_by_bbl))

    # B. Stream 2024-2026 HPD Open Market Order (OMO) Emergency Repair Tax Charges (`mdbu-nrqn`)
    # Best-effort secondary NYC tax-bill signal; if Socrata 503s on mdbu-nrqn, continue with 9rz4-mjek.
    omo_by_bbl: Dict[str, Dict[str, Any]] = {}
    omo_raw_count = 0
    try:
        offset = 0
        omo_page = 10000
        while True:
            batch = _get_json_retry(
                session,
                NYC_HPD_OMO_URL,
                params={
                    "$select": "bbl,omoawardamount,omocreatedate",
                    "$where": "omocreatedate >= '2025-01-01T00:00:00'",
                    "$limit": omo_page,
                    "$offset": offset,
                },
                headers=socrata_headers,
                timeout=30,
                attempts=2,
            )
            if not batch:
                break
            for r in batch:
                cdt = str(r.get("omocreatedate") or "")[:10]
                omo_raw_count += 1
                bbl = str(r.get("bbl") or "").strip()
                if len(bbl) != 10 or not bbl.isdigit():
                    continue
                try:
                    amt = float(r.get("omoawardamount") or 0)
                except (TypeError, ValueError):
                    continue
                if amt <= 0:
                    continue
                rec = omo_by_bbl.get(bbl)
                if rec is None:
                    omo_by_bbl[bbl] = {"amt": amt, "count": 1, "max_dt": cdt}
                else:
                    rec["amt"] += amt
                    rec["count"] += 1
                    if cdt > rec["max_dt"]:
                        rec["max_dt"] = cdt
            if len(batch) < omo_page or offset >= 50000:
                break
            offset += omo_page
        logger.info("  [NYC] Streamed %d 2025+ HPD OMO emergency repair charge rows -> %d distinct BBLs.", omo_raw_count, len(omo_by_bbl))
    except Exception as omo_exc:
        logger.warning("  [NYC] HPD OMO secondary feed unavailable (%s); continuing with 2025 Tax Lien Sale Lists.", omo_exc)

    all_candidate_bbls = set(lien_by_bbl.keys()) | {b for b, v in omo_by_bbl.items() if v["amt"] >= 500.0}
    matched = 0
    excluded_nonbusiness = 0
    upsert_rows: List[Tuple[str, bool, Optional[float], Optional[int], str, dt.date, str]] = []
    max_as_of = dt.date(2025, 6, 1)

    for bbl in all_candidate_bbls:
        p = props.get(bbl)
        if not p:
            continue
        matched += 1
        has_corp = p["has_oc"] or (bbl in hpd_corp_bbls)
        if not is_business_owned_parcel(p["owner_name"], has_corporate_registry_match=has_corp):
            excluded_nonbusiness += 1
            continue

        lien = lien_by_bbl.get(bbl)
        omo = omo_by_bbl.get(bbl) if (omo_by_bbl.get(bbl, {}).get("amt", 0.0) >= 500.0) else None

        if lien and omo:
            water_sfx = " · Water Debt" if lien["water_only"] else ""
            status = f"2025 Tax Lien Sale ({lien['cycle']}{water_sfx}) + HPD Repair Charges"
            amt = round(omo["amt"], 2)
            as_of_str = max(lien["month"] or "2025-06-01", omo["max_dt"] or "2025-06-01")
            src = "NYC DOF Tax Lien Sale Lists & HPD OMO Charges"
        elif lien:
            water_sfx = " · Water Debt" if lien["water_only"] else ""
            status = f"2025 Tax Lien Sale ({lien['cycle']}{water_sfx})"
            amt = None  # 9rz4-mjek does not publish dollar balances — never fabricate!
            as_of_str = lien["month"] or "2025-06-01"
            src = "NYC DOF Tax Lien Sale Lists (2025)"
        else:
            status = f"HPD Emergency Repair Tax Charges ({omo['count']} OMO)"
            amt = round(omo["amt"], 2)
            as_of_str = omo["max_dt"] or "2026-12-01"
            src = "NYC HPD Open Market Order Charges (2024–2026)"

        try:
            as_of_dt = dt.date.fromisoformat(as_of_str[:10])
        except ValueError:
            as_of_dt = dt.date(2025, 6, 1)
        if as_of_dt > max_as_of:
            max_as_of = as_of_dt
        upsert_rows.append((bbl, True, amt, None, status, as_of_dt, src))

    written = _write_tax_delinquency_rows(conn, "nyc", upsert_rows)
    # Mirror NYC business-owned tax delinquency into the unified NY State (`ny_bbl_stats`) partition,
    # re-checking business ownership against `ny_properties.owner_name` directly so individual owners never leak.
    ny_written = 0
    try:
        props_ny_nyc = _load_city_properties_index(conn, "ny")
        ny_rows = [
            r for r in upsert_rows
            if r[0] in props_ny_nyc
            and is_business_owned_parcel(
                props_ny_nyc[r[0]]["owner_name"],
                has_corporate_registry_match=props_ny_nyc[r[0]]["has_oc"] or (r[0] in hpd_corp_bbls),
            )
        ]
        if ny_rows:
            ny_written = _write_tax_delinquency_rows(conn, "ny", ny_rows)
    except Exception as ny_exc:
        logger.warning("  [NY] Mirroring NYC tax delinquency into ny_bbl_stats skipped: %s", ny_exc)
    total_omo_amt = round(sum((r[2] or 0.0) for r in upsert_rows), 2)

    # Untangling audit: sample 300 delinquent business BBLs against NYC DOF Assessment Roll (`8y4t-faws`)
    dof_diff_owner = 0
    dof_cross_net_bridges = 0
    dof_checked = 0
    dof_samples: List[Dict[str, str]] = []
    try:
        bbl_to_net = _load_bbl_to_network(conn, "nyc")
        owner_to_nets: Dict[str, Set[str]] = defaultdict(set)
        for bbl, p in props.items():
            if p["owner_name"] and bbl in bbl_to_net:
                on = normalize_business_name(p["owner_name"])
                if on:
                    owner_to_nets[on].add(bbl_to_net[bbl])
        sample_bbls = [r[0] for r in upsert_rows[:300]]
        for i in range(0, len(sample_bbls), 50):
            chunk = sample_bbls[i:i + 50]
            in_csv = ",".join(f"'{b}'" for b in chunk)
            dof_rows = _get_json_retry(
                session,
                NYC_DOF_VALUATION_URL,
                params={
                    "$select": "parid,owner,year",
                    "$where": f"parid IN ({in_csv}) AND owner IS NOT NULL",
                    "$order": "year DESC",
                    "$limit": 500,
                },
                headers=socrata_headers,
                timeout=30,
            )
            seen_parid: Set[str] = set()
            for dr in dof_rows:
                pid = str(dr.get("parid") or "").strip()
                if not pid or pid in seen_parid:
                    continue
                seen_parid.add(pid)
                dof_checked += 1
                dof_own = str(dr.get("owner") or "").strip()
                p_own = props.get(pid, {}).get("owner_name", "")
                if dof_own and p_own and is_business_owned_parcel(dof_own):
                    dn = normalize_business_name(dof_own)
                    pn = normalize_business_name(p_own)
                    if dn and pn and dn != pn:
                        dof_diff_owner += 1
                        cnet = bbl_to_net.get(pid)
                        onets = {n for n in owner_to_nets.get(dn, set()) if n != cnet}
                        if cnet and onets:
                            dof_cross_net_bridges += 1
                            if len(dof_samples) < 5:
                                dof_samples.append({"bbl": pid, "pluto_owner": p_own, "dof_owner": dof_own})
    except Exception as exc:
        logger.warning("  [NYC] DOF untangling sample audit skipped: %s", exc)

    summary = {
        "city": "nyc",
        "source_name": "NYC DOF Tax Lien Sale Lists (2025) & HPD OMO Repair Charges",
        "as_of": max_as_of.isoformat(),
        "raw_records": lien_raw_count + omo_raw_count,
        "lien_sale_2025_bbls": len(lien_by_bbl),
        "hpd_omo_2024_plus_bbls": len(omo_by_bbl),
        "matched_parcels": matched,
        "business_parcels_delinquent": written,
        "individual_parcels_excluded": excluded_nonbusiness,
        "total_delinquent_amount": total_omo_amt,
        "untangling_audit": {
            "dof_sample_checked": dof_checked,
            "dof_different_business_owner": dof_diff_owner,
            "dof_potential_cross_network_bridges": dof_cross_net_bridges,
            "sample_bridges": dof_samples,
        },
    }
    _record_status(conn, "NYC_TAX_DELINQUENCY", "success", summary, external_last_updated=max_as_of, invalidate_cities=["nyc", "ny"])
    if ny_written:
        _record_status(
            conn,
            "NY_TAX_DELINQUENCY",
            "success",
            {
                **summary,
                "city": "ny",
                "source_name": "NYC DOF Tax Lien Sale Lists (2025) & HPD OMO Repair Charges (NYC 5 Boroughs)",
                "business_parcels_delinquent": ny_written,
            },
            external_last_updated=max_as_of,
            invalidate_cities=["ny"],
        )
    logger.info("✓ [NYC] Ingested %d business-owned delinquent/OMO parcels (OMO $%.2f); excluded %d non-business parcels.", written, total_omo_amt, excluded_nonbusiness)
    return summary


# ---------------------------------------------------------------------------
# 3. PHILADELPHIA — Dept. of Revenue Real Estate Tax Delinquencies
# ---------------------------------------------------------------------------
def enrich_philadelphia(conn, session: requests.Session) -> Dict[str, Any]:
    logger.info("▶ [PHILADELPHIA] Fetching Dept. of Revenue Real Estate Tax Delinquencies...")
    props = _load_city_properties_index(conn, "philadelphia")
    bbl_to_net = _load_bbl_to_network(conn, "philadelphia")

    # Build existing network mailing-address & owner lookup for untangling audit
    mail_to_nets: Dict[str, Set[str]] = defaultdict(set)
    owner_to_nets: Dict[str, Set[str]] = defaultdict(set)
    for bbl, p in props.items():
        nkey = bbl_to_net.get(bbl)
        if not nkey:
            continue
        mc = p["mail_coarse"]
        if mc and not is_excluded_third_party_address(mc):
            mail_to_nets[mc].add(nkey)
        on = normalize_business_name(p["owner_name"])
        if on:
            owner_to_nets[on].add(nkey)

    fields = (
        "OBJECTID,OPA_NUMBER,OWNER,CO_OWNER,PRINCIPAL_DUE,TOTAL_DUE,IS_ACTIONABLE,"
        "PAYMENT_AGREEMENT,NUM_YEARS_OWED,MOST_RECENT_YEAR_OWED,MAILING_ADDRESS,"
        "MAILING_CITY,MAILING_STATE,MAILING_ZIP,SHERIFF_SALE,SEQUESTRATION_ENFORCEMENT,YEAR_MONTH"
    )
    raw_rows = list(_iter_arcgis_oid(session, PHILLY_TAX_DELINQ_URL, where="TOTAL_DUE > 0", out_fields=fields, oid_field="OBJECTID", page_size=2000))
    logger.info("  [PHILADELPHIA] Fetched %d Real Estate Tax Delinquency records.", len(raw_rows))

    matched = 0
    excluded_nonbusiness = 0
    upsert_by_bbl: Dict[str, Tuple[str, bool, Optional[float], Optional[int], str, dt.date, str]] = {}
    new_mail_addr_biz = 0
    mail_cross_net_bridges = 0
    co_owner_cross_net_bridges = 0
    sample_mail_bridges: List[Dict[str, str]] = []
    max_ym = "202206"

    for r in raw_rows:
        opa_raw = r.get("OPA_NUMBER")
        if opa_raw is None:
            continue
        bbl = re.sub(r"[^0-9]", "", str(opa_raw)).zfill(9)
        p = props.get(bbl)
        if not p:
            continue
        matched += 1
        if not is_business_owned_parcel(p["owner_name"], has_corporate_registry_match=p["has_oc"]):
            excluded_nonbusiness += 1
            continue

        try:
            total_due = float(r.get("TOTAL_DUE") or 0)
        except (TypeError, ValueError):
            continue
        if total_due <= 0:
            continue
        try:
            yrs_owed = int(r.get("NUM_YEARS_OWED")) if r.get("NUM_YEARS_OWED") is not None else None
        except (TypeError, ValueError):
            yrs_owed = None

        ym = str(r.get("YEAR_MONTH") or "").strip()
        if len(ym) == 6 and ym.isdigit() and ym > max_ym:
            max_ym = ym

        sheriff = str(r.get("SHERIFF_SALE") or "").strip().lower() in ("true", "y", "yes", "1")
        sequest = str(r.get("SEQUESTRATION_ENFORCEMENT") or "").strip().lower() in ("true", "y", "yes", "1")
        pay_plan = str(r.get("PAYMENT_AGREEMENT") or "").strip().lower() in ("true", "y", "yes", "1")
        actionable = str(r.get("IS_ACTIONABLE") or "").strip().lower() in ("true", "y", "yes", "1")

        if sheriff:
            status = "Tax Delinquent (Sheriff Sale)"
        elif sequest:
            status = "Tax Delinquent (Sequestration)"
        elif pay_plan:
            status = "Tax Delinquent (Payment Agreement)"
        elif actionable:
            status = "Tax Delinquent (Actionable)"
        else:
            status = "Tax Delinquent"

        as_of_dt = dt.date(int(max_ym[:4]), int(max_ym[4:6]), 28)
        source_label = f"Philadelphia Dept. of Revenue ({as_of_dt.strftime('%b %Y')} Snapshot)"
        prev = upsert_by_bbl.get(bbl)
        if prev is None or total_due > (prev[2] or 0.0):
            upsert_by_bbl[bbl] = (
                bbl,
                True,
                round(total_due, 2),
                yrs_owed,
                status,
                as_of_dt,
                source_label,
            )

        # Untangling audit: compare Revenue mailing address & CO_OWNER against philadelphia_properties
        rev_addr_raw = ", ".join(
            part for part in (
                str(r.get("MAILING_ADDRESS") or "").strip(),
                str(r.get("MAILING_CITY") or "").strip(),
                str(r.get("MAILING_STATE") or "").strip(),
                str(r.get("MAILING_ZIP") or "").strip()[:5],
            )
            if part
        )
        rev_coarse = normalize_mailing_address_coarse(rev_addr_raw) if rev_addr_raw else ""
        cur_net = bbl_to_net.get(bbl)
        if rev_coarse and rev_coarse != p["mail_coarse"] and not is_excluded_third_party_address(rev_coarse):
            new_mail_addr_biz += 1
            other_nets = {n for n in mail_to_nets.get(rev_coarse, set()) if n != cur_net}
            # Avoid city hall / high-frequency office towers (>= 10 unrelated networks)
            if cur_net and 1 <= len(other_nets) <= 8:
                mail_cross_net_bridges += 1
                if len(sample_mail_bridges) < 5:
                    sample_mail_bridges.append({
                        "bbl": bbl,
                        "owner": p["owner_name"],
                        "prop_mail": p["mail_coarse"],
                        "revenue_mail": rev_coarse,
                        "other_nets_count": str(len(other_nets)),
                    })

        co_own = str(r.get("CO_OWNER") or "").strip()
        if co_own and is_business_owned_parcel(co_own):
            cn = normalize_business_name(co_own)
            pn = normalize_business_name(p["owner_name"])
            if cn and pn and cn != pn:
                other_nets = {n for n in owner_to_nets.get(cn, set()) if n != cur_net}
                if cur_net and other_nets:
                    co_owner_cross_net_bridges += 1

    as_of_dt = dt.date(int(max_ym[:4]), int(max_ym[4:6]), 28)
    source_label = f"Philadelphia Dept. of Revenue ({as_of_dt.strftime('%b %Y')} Snapshot)"
    if not is_fresh_tax_delinquency_date(as_of_dt):
        _write_tax_delinquency_rows(conn, "philadelphia", [])
        with conn.cursor() as cur:
            cur.execute("DELETE FROM data_source_status WHERE source_name = 'PHILADELPHIA_TAX_DELINQUENCY'")
        conn.commit()
        try:
            from api.landing_cache import invalidate_and_refresh_city_caches
            invalidate_and_refresh_city_caches(conn, ["philadelphia"])
        except Exception:
            pass
        logger.info(
            "⏭ [PHILADELPHIA] Public tax delinquency snapshot is frozen at %s (>%d days old); cleared stale flags.",
            as_of_dt.isoformat(), MAX_TAX_DELINQUENCY_AGE_DAYS,
        )
        return {
            "city": "philadelphia",
            "status": "skipped_stale_snapshot",
            "source_name": source_label,
            "as_of": as_of_dt.isoformat(),
            "business_parcels_delinquent": 0,
        }
    written = _write_tax_delinquency_rows(conn, "philadelphia", list(upsert_by_bbl.values()))
    total_amt = round(sum((r[2] or 0.0) for r in upsert_by_bbl.values()), 2)
    summary = {
        "city": "philadelphia",
        "source_name": source_label,
        "as_of": as_of_dt.isoformat(),
        "raw_records": len(raw_rows),
        "matched_parcels": matched,
        "business_parcels_delinquent": written,
        "individual_parcels_excluded": excluded_nonbusiness,
        "total_delinquent_amount": total_amt,
        "untangling_audit": {
            "biz_parcels_with_new_revenue_mailing_addr": new_mail_addr_biz,
            "mailing_addr_cross_network_bridges": mail_cross_net_bridges,
            "co_owner_cross_network_bridges": co_owner_cross_net_bridges,
            "sample_mail_bridges": sample_mail_bridges,
        },
    }
    _record_status(conn, "PHILADELPHIA_TAX_DELINQUENCY", "success", summary, external_last_updated=as_of_dt, invalidate_cities=["philadelphia"])
    logger.info("✓ [PHILADELPHIA] Ingested %d business-owned delinquent parcels ($%.2f); excluded %d non-business parcels.", written, total_amt, excluded_nonbusiness)
    return summary


# ---------------------------------------------------------------------------
# 4. MIAMI-DADE (`miami` & `fl` C23) — 2026 Local Business Tax Receipts
# ---------------------------------------------------------------------------
def enrich_miami(conn, session: requests.Session) -> Dict[str, Any]:
    logger.info("▶ [MIAMI] Fetching Miami-Dade 2026 Local Business Tax Receipts (folio-linked)...")
    props_miami = _load_city_properties_index(conn, "miami")
    props_fl_c23 = _load_city_properties_index(conn, "fl", bbl_prefix="C23-MD-")
    bbl_to_net = _load_bbl_to_network(conn, "miami")

    mail_to_nets: Dict[str, Set[str]] = defaultdict(set)
    for bbl, p in props_miami.items():
        nkey = bbl_to_net.get(bbl)
        if nkey and p["mail_coarse"] and not is_excluded_third_party_address(p["mail_coarse"]):
            mail_to_nets[p["mail_coarse"]].add(nkey)

    fields = (
        "OBJECTID,YEAR,FOLIO,ACCSTATUS,PAIDSTATUS,OWNERNAME,BUSNAME,"
        "CLASSDESC,CATGRYNAME,MAILNAME,MAILADDR,MAILCITY,MAILSTATE,MAILZIP"
    )
    raw_rows = list(
        _iter_arcgis_oid(
            session,
            MIAMI_LBT_URL,
            where="FOLIO IS NOT NULL AND FOLIO <> ''",
            out_fields=fields,
            oid_field="OBJECTID",
            page_size=2000,
        )
    )
    logger.info("  [MIAMI] Fetched %d folio-linked 2026 Local Business Tax rows.", len(raw_rows))

    matched_folios: Set[str] = set()
    excluded_nonbusiness_folios: Set[str] = set()
    unpaid_by_bbl_miami: Dict[str, Dict[str, Any]] = {}
    as_of = dt.date.today()
    source_label = "Miami-Dade Local Business Tax Receipts (2026)"

    # Network-untangling telemetry (direct empirical test of the Reddit attorney's business-tax idea!)
    total_biz_folio_lbt = 0
    housing_or_owner_match_lbt = 0
    commercial_tenant_lbt = 0
    housing_new_co_human = 0
    housing_new_mail_bridges = 0
    commercial_tenant_mail_bridges_false_merge_risk = 0
    sample_housing_co: List[Dict[str, str]] = []
    sample_commercial_false_risk: List[Dict[str, str]] = []

    for r in raw_rows:
        folio13 = re.sub(r"[^0-9]", "", str(r.get("FOLIO") or ""))
        if len(folio13) != 13:
            continue
        p = props_miami.get(folio13)
        if not p:
            continue
        matched_folios.add(folio13)
        if not is_business_owned_parcel(p["owner_name"], has_corporate_registry_match=p["has_oc"]):
            excluded_nonbusiness_folios.add(folio13)
            continue

        total_biz_folio_lbt += 1
        acc_status = str(r.get("ACCSTATUS") or "").strip().upper()
        paid_status = str(r.get("PAIDSTATUS") or "").strip().upper()
        lbt_owner = str(r.get("OWNERNAME") or "").strip()
        lbt_bus = str(r.get("BUSNAME") or "").strip()
        cls_desc = f"{r.get('CLASSDESC') or ''} {r.get('CATGRYNAME') or ''}".strip()

        prop_norm = normalize_business_name(p["owner_name"])
        lbt_owner_base = _CO_EXTRACT_RE.sub("", lbt_owner).strip()
        lbt_own_norm = normalize_business_name(lbt_owner_base)
        lbt_bus_norm = normalize_business_name(lbt_bus)

        # Distinguish landlord/housing-operator LBT accounts from unrelated commercial tenants
        owner_matches_parcel = bool(
            prop_norm and (
                (lbt_own_norm and (lbt_own_norm == prop_norm or prop_norm[:18] == lbt_own_norm[:18]))
                or (lbt_bus_norm and (lbt_bus_norm == prop_norm or prop_norm[:18] == lbt_bus_norm[:18]))
            )
        )
        is_housing_class = bool(_MIAMI_HOUSING_CLASS_RE.search(cls_desc))
        is_landlord_relevant = owner_matches_parcel or is_housing_class

        lbt_mail_raw = ", ".join(
            part for part in (
                str(r.get("MAILADDR") or "").strip(),
                str(r.get("MAILCITY") or "").strip(),
                str(r.get("MAILSTATE") or "").strip(),
                str(r.get("MAILZIP") or "").strip()[:5],
            )
            if part
        )
        lbt_mail_coarse = normalize_mailing_address_coarse(lbt_mail_raw) if lbt_mail_raw else ""
        cur_net = bbl_to_net.get(folio13)

        if is_landlord_relevant:
            housing_or_owner_match_lbt += 1
            co_m = _CO_EXTRACT_RE.search(lbt_owner)
            if co_m:
                co_person = co_m.group(1).strip()
                if co_person and looks_like_person_owner(co_person):
                    housing_new_co_human += 1
                    if len(sample_housing_co) < 5:
                        sample_housing_co.append({
                            "folio": folio13,
                            "parcel_owner": p["owner_name"],
                            "lbt_owner": lbt_owner,
                            "class": cls_desc[:60],
                        })
            if lbt_mail_coarse and lbt_mail_coarse != p["mail_coarse"] and not is_excluded_third_party_address(lbt_mail_coarse):
                other_nets = {n for n in mail_to_nets.get(lbt_mail_coarse, set()) if n != cur_net}
                if cur_net and 1 <= len(other_nets) <= 8:
                    housing_new_mail_bridges += 1
        else:
            commercial_tenant_lbt += 1
            if lbt_mail_coarse and lbt_mail_coarse != p["mail_coarse"] and not is_excluded_third_party_address(lbt_mail_coarse):
                other_nets = {n for n in mail_to_nets.get(lbt_mail_coarse, set()) if n != cur_net}
                if cur_net and other_nets:
                    commercial_tenant_mail_bridges_false_merge_risk += 1
                    if len(sample_commercial_false_risk) < 3:
                        sample_commercial_false_risk.append({
                            "folio": folio13,
                            "parcel_owner": p["owner_name"],
                            "tenant_bus": lbt_bus,
                            "class": cls_desc[:50],
                        })

        # Flag ONLY active unpaid 2026 LBT accounts that belong to the parcel owner or housing/rental operation
        if acc_status == "ACTIVE" and paid_status == "UNPAID" and is_landlord_relevant:
            rec = unpaid_by_bbl_miami.get(folio13)
            yr_val = r.get("YEAR") or 2026
            if rec is None:
                unpaid_by_bbl_miami[folio13] = {"count": 1, "year": yr_val, "owner_match": owner_matches_parcel}
            else:
                rec["count"] += 1
                rec["owner_match"] = rec["owner_match"] or owner_matches_parcel

    miami_rows: List[Tuple[str, bool, Optional[float], Optional[int], str, dt.date, str]] = []
    fl_rows: List[Tuple[str, bool, Optional[float], Optional[int], str, dt.date, str]] = []
    for folio13, info in unpaid_by_bbl_miami.items():
        cnt = info["count"]
        status = (
            f"Unpaid 2026 Local Business Tax ({cnt} active acct{'s' if cnt != 1 else ''})"
            if cnt > 1
            else "Unpaid 2026 Local Business Tax"
        )
        miami_rows.append((folio13, True, None, 1, status, as_of, source_label))
        fl_bbl = f"C23-MD-{folio13}"
        if fl_bbl in props_fl_c23:
            fl_p = props_fl_c23[fl_bbl]
            if is_business_owned_parcel(fl_p["owner_name"], has_corporate_registry_match=fl_p["has_oc"]):
                fl_rows.append((fl_bbl, True, None, 1, status, as_of, source_label))

    written_miami = _write_tax_delinquency_rows(conn, "miami", miami_rows)
    written_fl = _write_tax_delinquency_rows(conn, "fl", fl_rows, reset_bbl_prefix="C23-MD-")

    summary = {
        "city": "miami",
        "source_name": source_label,
        "as_of": as_of.isoformat(),
        "raw_records": len(raw_rows),
        "matched_parcels": len(matched_folios),
        "business_parcels_delinquent": written_miami,
        "fl_c23_business_parcels_delinquent": written_fl,
        "individual_parcels_excluded": len(excluded_nonbusiness_folios),
        "total_delinquent_amount": None,
        "untangling_audit": {
            "total_biz_folio_lbt_accounts": total_biz_folio_lbt,
            "landlord_or_housing_lbt_accounts": housing_or_owner_match_lbt,
            "unrelated_commercial_tenant_lbt_accounts": commercial_tenant_lbt,
            "housing_lbt_with_care_of_human_name": housing_new_co_human,
            "housing_lbt_cross_network_mail_bridges": housing_new_mail_bridges,
            "commercial_tenant_false_merge_risk_count": commercial_tenant_mail_bridges_false_merge_risk,
            "sample_housing_co": sample_housing_co,
            "sample_commercial_false_risk": sample_commercial_false_risk,
        },
    }
    _record_status(conn, "MIAMI_TAX_DELINQUENCY", "success", summary, external_last_updated=as_of, invalidate_cities=["miami", "fl"])
    _record_status(
        conn,
        "FL_TAX_DELINQUENCY",
        "success",
        {
            **summary,
            "city": "fl",
            "source_name": "Miami-Dade Local Business Tax Receipts (2026, Miami-Dade County)",
            "business_parcels_delinquent": written_fl,
        },
        external_last_updated=as_of,
        invalidate_cities=["fl"],
    )
    logger.info(
        "✓ [MIAMI/FL] Ingested %d Miami (%d FL C23) business-owned unpaid LBT parcels; excluded %d non-business folios.",
        written_miami, written_fl, len(excluded_nonbusiness_folios),
    )
    return summary


# ---------------------------------------------------------------------------
# 5. CHICAGO — Untangling Audit of Cook County March 2026 Dual Owner vs. Taxpayer
# ---------------------------------------------------------------------------
def audit_chicago_owner_vs_taxpayer(conn, session: requests.Session) -> Dict[str, Any]:
    logger.info("▶ [CHICAGO] Auditing Cook County 2026 Owner vs. Taxpayer (`3723-97qp`) for network untangling...")
    props = _load_city_properties_index(conn, "chicago")
    bbl_to_net = _load_bbl_to_network(conn, "chicago")
    owner_to_nets: Dict[str, Set[str]] = defaultdict(set)
    mail_to_nets: Dict[str, Set[str]] = defaultdict(set)
    for bbl, p in props.items():
        nkey = bbl_to_net.get(bbl)
        if not nkey:
            continue
        on = normalize_business_name(p["owner_name"])
        if on:
            owner_to_nets[on].add(nkey)
        if p["mail_coarse"] and not is_excluded_third_party_address(p["mail_coarse"]):
            mail_to_nets[p["mail_coarse"]].add(nkey)

    divergent_rows = []
    offset = 0
    page = 50000
    while True:
        batch = _get_json_retry(
            session,
            COOK_PARCEL_ADDR_URL,
            params={
                "$select": "pin,mail_address_name,mail_address_full,mail_address_city_name,mail_address_state,owner_address_name,owner_address_full,owner_address_city_name,owner_address_state",
                "$where": "year='2026' AND prop_address_city_name='CHICAGO' AND owner_address_name IS NOT NULL AND mail_address_name IS NOT NULL AND mail_address_name != owner_address_name",
                "$order": ":id",
                "$limit": page,
                "$offset": offset,
            },
            timeout=45,
        )
        if not batch:
            break
        divergent_rows.extend(batch)
        if len(batch) < page:
            break
        offset += page

    biz_divergent = 0
    servicer_filtered = 0
    name_cross_net_bridges = 0
    addr_cross_net_bridges = 0
    unique_network_pairs: Set[Tuple[str, str]] = set()
    sample_bridges: List[Dict[str, str]] = []

    for r in divergent_rows:
        pin = str(r.get("pin") or "").strip()
        p = props.get(pin)
        if not p:
            continue
        m_name = str(r.get("mail_address_name") or "").strip()
        o_name = str(r.get("owner_address_name") or "").strip()
        if not (is_business_owned_parcel(o_name) or is_business_owned_parcel(m_name)):
            continue
        if _SERVICER_RE.search(m_name) or is_excluded_third_party_entity(m_name) or is_excluded_third_party_entity(o_name):
            servicer_filtered += 1
            continue
        biz_divergent += 1
        cur_net = bbl_to_net.get(pin)
        if not cur_net:
            continue

        # Check whether the secondary entity name (whichever wasn't chosen as `owner_name`) links to another network
        chosen_norm = normalize_business_name(p["owner_name"])
        alt_name = o_name if normalize_business_name(m_name) == chosen_norm else m_name
        alt_norm = normalize_business_name(alt_name)
        if alt_norm and alt_norm != chosen_norm and is_business_owned_parcel(alt_name):
            other_nets = {n for n in owner_to_nets.get(alt_norm, set()) if n != cur_net}
            if 1 <= len(other_nets) <= 10:
                name_cross_net_bridges += 1
                for onet in other_nets:
                    pair = tuple(sorted((cur_net, onet)))
                    unique_network_pairs.add(pair)
                if len(sample_bridges) < 8:
                    sample_bridges.append({
                        "pin": pin,
                        "owner_name": o_name,
                        "taxpayer_name": m_name,
                        "other_nets_count": str(len(other_nets)),
                    })

        # Check secondary mailing address
        alt_addr_raw = ", ".join(
            part for part in (
                str(r.get("owner_address_full") or "").strip(),
                str(r.get("owner_address_city_name") or "").strip(),
                str(r.get("owner_address_state") or "").strip(),
            )
            if part
        )
        alt_coarse = normalize_mailing_address_coarse(alt_addr_raw) if alt_addr_raw else ""
        if alt_coarse and alt_coarse != p["mail_coarse"] and not is_excluded_third_party_address(alt_coarse):
            other_nets = {n for n in mail_to_nets.get(alt_coarse, set()) if n != cur_net}
            if 1 <= len(other_nets) <= 8:
                addr_cross_net_bridges += 1

    result = {
        "city": "chicago",
        "note": "No current public parcel-level tax-delinquency feed in Cook County (55ju-2fs9/ydgz-vkrp ended 2014-2015); audited March 2026 dual Owner vs. Taxpayer fields instead.",
        "divergent_2026_rows": len(divergent_rows),
        "business_divergent_non_servicer": biz_divergent,
        "mortgage_servicers_filtered": servicer_filtered,
        "secondary_taxpayer_name_cross_net_bridges": name_cross_net_bridges,
        "unique_network_pairs_bridgeable_by_name": len(unique_network_pairs),
        "secondary_address_cross_net_bridges": addr_cross_net_bridges,
        "sample_bridges": sample_bridges,
    }
    logger.info(
        "✓ [CHICAGO AUDIT] %d non-servicer biz parcels have distinct Owner vs. Taxpayer -> %d cross-network name bridges (%d unique network pairs)!",
        biz_divergent, name_cross_net_bridges, len(unique_network_pairs),
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest verified business-only tax delinquency and audit network untangling.")
    parser.add_argument(
        "--cities",
        nargs="+",
        default=["baltimore", "nyc", "miami", "chicago"],
        choices=["baltimore", "nyc", "philadelphia", "miami", "chicago"],
        help="Target jurisdictions to process",
    )
    parser.add_argument(
        "--purge-stale-only",
        action="store_true",
        help="Only purge undated/stale (>24mo) tax delinquency rows across all tables and exit",
    )
    args = parser.parse_args()

    conn = psycopg2.connect(_resolve_db_url())
    session = requests.Session()
    session.headers.update(HTTP_HEADERS)
    report: Dict[str, Any] = {}
    failures = 0

    try:
        ensure_tax_delinquency_columns(conn)
        report["stale_purge"] = purge_stale_tax_delinquency_rows(conn)
        if args.purge_stale_only:
            print(json.dumps(report, indent=2, default=str))
            return 0
        runners = {
            "baltimore": enrich_baltimore,
            "nyc": enrich_nyc,
            "philadelphia": enrich_philadelphia,
            "miami": enrich_miami,
            "chicago": audit_chicago_owner_vs_taxpayer,
        }
        for city in args.cities:
            try:
                report[city] = runners[city](conn, session)
            except Exception as exc:
                failures += 1
                logger.exception("✘ [%s] Tax delinquency enrichment failed: %s", city.upper(), exc)
                conn.rollback()
                if city != "chicago":
                    _record_status(
                        conn,
                        f"{city.upper()}_TAX_DELINQUENCY",
                        "failure",
                        {"error": str(exc)[:500]},
                        invalidate_cities=[city],
                    )
        print("\n=== TAX DELINQUENCY & UNTANGLING REPORT ===")
        print(json.dumps(report, indent=2, default=str))
    finally:
        session.close()
        conn.close()

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
