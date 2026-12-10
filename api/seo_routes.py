"""
api/seo_routes.py
=================
Dynamic XML sitemap endpoint (`/api/sitemap.xml`) reflecting the 22 canonical
public routes and honest per-jurisdiction data freshness dates from PostgreSQL.
"""

from contextlib import contextmanager
import datetime as dt
import logging
import threading
import time
from typing import Dict, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

from fastapi import APIRouter, Response

from api.db import get_db_connection

logger = logging.getLogger("they-own-what.seo")

SITE_ORIGIN = "https://theyownwhat.net"
_SITEMAP_CACHE_TTL_SECONDS = 600

# Canonical routes matching frontend/src/seo/routes.js.
CANONICAL_SITEMAP_ROUTES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("/", ()),
    ("/ct", ()),
    ("/ny", ("city_stats:v2:ny", "city_stats:v2:nyc")),
    ("/ma", ("city_stats:v2:ma", "city_stats:v2:boston")),
    ("/fl", ("city_stats:v2:fl", "city_stats:v2:miami")),
    ("/il", ("city_stats:v2:il", "city_stats:v2:chicago")),
    ("/va", ("city_stats:v2:va",)),
    ("/nc", ("city_stats:v2:nc",)),
    ("/mn", ("city_stats:v2:mn", "city_stats:v2:minneapolis")),
    ("/oh", ("city_stats:v2:oh",)),
    ("/mt", ("city_stats:v2:mt",)),
    ("/ar", ("city_stats:v2:ar",)),
    ("/wi", ("city_stats:v2:wi",)),
    ("/co", ("city_stats:v2:co",)),
    ("/vt", ("city_stats:v2:vt",)),
    ("/nj", ("city_stats:v2:nj",)),
    ("/ca", ("city_stats:v2:ca",)),
    ("/philadelphia", ("city_stats:v2:philadelphia",)),
    ("/dc", ("city_stats:v2:dc",)),
    ("/baltimore", ("city_stats:v2:baltimore",)),
    ("/detroit", ("city_stats:v2:detroit",)),
    ("/atlanta", ("city_stats:v2:atlanta",)),
)

_CACHE_LOCK = threading.Lock()
_CACHED_XML: Optional[str] = None
_CACHED_AT: float = 0.0

router = APIRouter()


def _utc_today() -> dt.date:
    return dt.datetime.now(dt.timezone.utc).date()


def _to_utc_date(val, max_date: dt.date) -> Optional[dt.date]:
    if val is None:
        return None
    if isinstance(val, dt.datetime):
        d = val.astimezone(dt.timezone.utc).date() if val.tzinfo else val.date()
    elif isinstance(val, dt.date):
        d = val
    else:
        return None
    return min(d, max_date)


def _fetch_jurisdiction_lastmods() -> Dict[str, str]:
    """Query kv_cache and data_source_status for per-route YYYY-MM-DD lastmod dates."""
    today = _utc_today()
    today_str = today.isoformat()
    kv_dates: Dict[str, dt.date] = {}
    ct_date: Optional[dt.date] = None
    global_status_date: Optional[dt.date] = None

    try:
        with contextmanager(get_db_connection)() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT key, created_at
                    FROM kv_cache
                    WHERE key LIKE 'city_stats:v2:%%' OR key = 'landing_snapshot:v1'
                    """
                )
                for key, created_at in cur.fetchall():
                    parsed = _to_utc_date(created_at, today)
                    if parsed is not None:
                        kv_dates[str(key)] = parsed

                cur.execute(
                    """
                    SELECT
                        MAX(last_refreshed_at) FILTER (
                            WHERE source_name LIKE 'CT_%%'
                               OR source_name = 'CT_SOS'
                               OR source_name LIKE 'HARTFORD%%'
                        ) AS ct_max,
                        MAX(last_refreshed_at) AS global_max
                    FROM data_source_status
                    WHERE refresh_status IN ('SUCCESS', 'PARTIAL', 'partial_live', 'OK')
                    """
                )
                row = cur.fetchone()
                if row:
                    ct_date = _to_utc_date(row[0], today)
                    global_status_date = _to_utc_date(row[1], today)
    except Exception as exc:
        logger.warning("Falling back to UTC today for sitemap lastmod dates: %s", exc)
        return {path: today_str for path, _ in CANONICAL_SITEMAP_ROUTES}

    landing_snapshot_date = kv_dates.get("landing_snapshot:v1")
    fallback_date = global_status_date or landing_snapshot_date or today

    resolved: Dict[str, dt.date] = {}
    for path, cache_keys in CANONICAL_SITEMAP_ROUTES:
        if path == "/":
            continue
        if path == "/ct":
            resolved[path] = ct_date or landing_snapshot_date or fallback_date
            continue
        candidates = [kv_dates[k] for k in cache_keys if k in kv_dates]
        resolved[path] = max(candidates) if candidates else fallback_date

    all_dates = [d for d in resolved.values() if d is not None]
    if landing_snapshot_date:
        all_dates.append(landing_snapshot_date)
    resolved["/"] = max(all_dates) if all_dates else fallback_date

    return {path: resolved.get(path, fallback_date).isoformat() for path, _ in CANONICAL_SITEMAP_ROUTES}


def build_sitemap_xml(lastmods: Optional[Dict[str, str]] = None) -> str:
    """Build Sitemap 0.9 XML string for all canonical routes."""
    today_str = _utc_today().isoformat()
    dates = lastmods if lastmods is not None else _fetch_jurisdiction_lastmods()
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for path, _ in CANONICAL_SITEMAP_ROUTES:
        loc = xml_escape(f"{SITE_ORIGIN}{path}")
        lastmod = xml_escape(dates.get(path, today_str))
        lines.append("  <url>")
        lines.append(f"    <loc>{loc}</loc>")
        lines.append(f"    <lastmod>{lastmod}</lastmod>")
        lines.append("  </url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


def get_cached_sitemap_xml(force_refresh: bool = False) -> str:
    """Return cached sitemap XML, refreshing at most once per TTL window."""
    global _CACHED_XML, _CACHED_AT
    now = time.monotonic()
    with _CACHE_LOCK:
        if not force_refresh and _CACHED_XML is not None and (now - _CACHED_AT) < _SITEMAP_CACHE_TTL_SECONDS:
            return _CACHED_XML

    xml = build_sitemap_xml()
    with _CACHE_LOCK:
        _CACHED_XML = xml
        _CACHED_AT = time.monotonic()
    return xml


@router.get("/api/sitemap.xml", include_in_schema=False)
@router.head("/api/sitemap.xml", include_in_schema=False)
def get_sitemap_xml():
    xml = get_cached_sitemap_xml()
    return Response(
        content=xml,
        media_type="application/xml; charset=utf-8",
        headers={
            "Cache-Control": "public, max-age=3600",
        },
    )
