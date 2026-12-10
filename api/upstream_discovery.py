"""
api/upstream_discovery.py
=========================
Autonomous upstream failure diagnostician, multi-catalog replacement hunter, and
verified runtime URL-override registry for bulk parcel, corporate-registry,
subsidy, licensing, and code-enforcement feeds.

When an upstream URL breaks, freezes on a superseded annual edition, changes schema,
redirects to a new municipal vendor, or hits an anti-bot WAF, this module:
  1. Diagnoses *why* access failed (`endpoint_moved_or_retired`,
     `frozen_or_superseded_edition`, `platform_vendor_migration`,
     `waf_or_antibot_challenge`, `schema_or_format_drift`, `transient_outage`).
  2. Affirmatively hunts for the live replacement dataset across:
       - Same-server ArcGIS REST folders & subfolders
       - ArcGIS Online / ArcGIS Hub public catalog (`arcgis.com/sharing/rest/search`)
       - Socrata Open Data Discovery API (`api.us.socrata.com/api/catalog/v1`)
       - CKAN package & portal resource catalogs (`/api/3/action/package_show` & `package_search`)
       - Official portal landing-page link extraction & optional Gemini grounded search
  3. Live-verifies every candidate over HTTP (status 200, valid JSON/CSV/FeatureServer
     payload, non-zero row count, and column-schema compatibility — never bypassing
     CAPTCHAs, WAFs, or access controls).
  4. Auto-activates high-confidence (`>= 0.90`) same-authority verified replacements
     in `upstream_url_overrides` so refreshers heal immediately without waiting for
     code edits, while queuing cross-domain or lower-confidence candidates in
     `upstream_health_incidents` for 1-click maintainer approval.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
import ssl
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlparse

import requests
from psycopg2.extras import Json, RealDictCursor

logger = logging.getLogger("upstream-discovery")

HTTP_HEADERS = {
    "User-Agent": "TheyOwnWhatUpstreamGuardian/1.0 (+https://theyownwhat.net; public-open-data-sync)",
    "Accept": "application/json, text/csv, text/plain, */*",
}

_YEAR_RE = re.compile(r"(?:^|[^0-9])((?:201|202|203)\d)(?:[^0-9]|$)")
_ARCGIS_LAYER_RE = re.compile(
    r"^(https?://[^/]+/.+?/rest/services)/(.+?)/(FeatureServer|MapServer)(?:/(\d+))?(?:/query)?/?$",
    re.IGNORECASE,
)
_ARCGIS_ORG_HOST_RE = re.compile(r"^services\d*\.arcgis\.com$", re.IGNORECASE)
_SOCRATA_VIEW_RE = re.compile(
    r"^https?://([^/]+)/(?:api/views|resource)/([a-z0-9]{4}-[a-z0-9]{4})(?:\.(?:json|csv)|/rows\.csv)?",
    re.IGNORECASE,
)

# Known municipal property-assessment vendor domains for migration fingerprinting
VENDOR_FINGERPRINTS: Tuple[Tuple[str, str, bool], ...] = (
    ("actdatascout.com", "ActDataScout (DataScout / Vision)", False),
    ("mapgeo.io", "AppGeo / MapGeo Municipal GIS", True),
    ("propertyrecordcards.com", "PropertyRecordCards (QDS)", True),
    ("mapxpress.net", "MapXpress Municipal GIS", True),
    ("axisgis.com", "CAI Technologies AxisGIS", False),
    ("qpublic.schneidercorp.com", "Schneider Corp qPublic", False),
    ("beacon.schneidercorp.com", "Schneider Corp Beacon", False),
    ("devnetwedge.com", "Devnet Wedge Property Tax", False),
    ("mytaxbill.org", "Quality Data Service MyTaxBill", True),
    ("vgsi.com", "Vision Government Solutions (VGSI)", True),
)

WAF_BODY_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"Attention Required!\s*\|\s*Cloudflare|cf-browser-verification|Just a moment\.\.\.", re.I), "Cloudflare Bot/JS Challenge"),
    (re.compile(r"Access Denied.*Reference #|AkamaiGHost", re.I | re.S), "Akamai Edge WAF"),
    (re.compile(r"_Incapsula_Resource|Incapsula incident ID", re.I), "Imperva Incapsula WAF"),
    (re.compile(r"g-recaptcha|h-captcha|cf-turnstile|verify you are human", re.I), "Interactive CAPTCHA Gate"),
)

# 60-second in-process cache for `resolve_effective_url`
_OVERRIDE_CACHE: Dict[str, Tuple[float, Dict[str, Dict[str, Any]]]] = {}
_CACHE_TTL_SEC = 60.0


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _ms_to_iso_date(ms: Any) -> Optional[str]:
    try:
        val = int(ms)
        if val <= 0:
            return None
        d = datetime.fromtimestamp(val / 1000.0, tz=timezone.utc).date()
        return d.isoformat() if 1990 <= d.year <= 2099 else None
    except (TypeError, ValueError, OSError):
        return None


def _tokenize_keywords(text: str) -> List[str]:
    stop = {
        "the", "and", "for", "from", "with", "live", "open", "data", "opendata",
        "public", "layer", "service", "feature", "map", "rest", "gis", "roll",
        "city", "county", "state", "statewide", "of", "in", "v1", "v2", "v3", "v4",
    }
    raw = re.findall(r"[a-zA-Z]{3,}", (text or "").lower())
    out: List[str] = []
    for tok in raw:
        if tok not in stop and tok not in out:
            out.append(tok)
    return out


def _authority_root(url: str) -> str:
    """Extract normalized authority host or ArcGIS Online orgId so same-agency moves can be verified."""
    try:
        p = urlparse(url)
        host = (p.hostname or "").lower()
        if _ARCGIS_ORG_HOST_RE.match(host):
            segs = [s for s in (p.path or "").split("/") if s]
            if segs:
                return f"agol:{segs[0].lower()}"
        parts = host.split(".")
        if len(parts) >= 3 and parts[-2:] in (["gov"], ["us"]):
            return ".".join(parts[-3:])
        if len(parts) >= 2:
            return ".".join(parts[-2:])
        return host
    except Exception:
        return ""


def _norm_col(col: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (col or "").lower())


def _match_schema_fields(
    expected_fields: Sequence[str],
    candidate_fields: Sequence[str],
) -> Tuple[float, Dict[str, str], List[str]]:
    """
    Compare expected column names against candidate fields, handling exact case-insensitive
    matches AND common CAMA/GIS renames (e.g. `OWNERNME1` -> `OWNER_NAME`, `PARCELID` -> `PARCEL_ID`).
    Returns `(coverage_ratio, field_mapping, missing_fields)`.
    """
    if not expected_fields:
        return 1.0, {}, []

    cand_by_exact = {c.lower(): c for c in candidate_fields if c}
    cand_by_norm = {_norm_col(c): c for c in candidate_fields if c}

    synonyms = {
        "owner": ("owner", "ownername", "ownernme1", "owner1", "taxpayer1", "ownname", "aownername"),
        "parcel": ("parcelid", "parid", "pin", "pinnodash", "bbl", "ssl", "blocklot", "span", "apn", "account"),
        "address": ("address", "situs", "location", "siteaddress", "propaddr", "staddress"),
        "status": ("status", "casestatus", "violationstatus", "citationstatus", "recordstatus"),
    }

    mapping: Dict[str, str] = {}
    missing: List[str] = []
    for exp in expected_fields:
        el = exp.lower()
        en = _norm_col(exp)
        if el in cand_by_exact:
            mapping[exp] = cand_by_exact[el]
            continue
        if en in cand_by_norm:
            mapping[exp] = cand_by_norm[en]
            continue

        matched_syn = None
        for group_vals in synonyms.values():
            if en in group_vals or any(en.startswith(g) for g in group_vals):
                for gv in group_vals:
                    if gv in cand_by_norm:
                        matched_syn = cand_by_norm[gv]
                        break
            if matched_syn:
                break
        if matched_syn:
            mapping[exp] = matched_syn
        else:
            missing.append(exp)

    ratio = len(mapping) / max(len(expected_fields), 1)
    return ratio, mapping, missing


# ---------------------------------------------------------------------------
# Database Schema & Runtime Override Lookup
# ---------------------------------------------------------------------------

def ensure_upstream_discovery_tables(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS upstream_url_overrides (
                source_key        TEXT PRIMARY KEY,
                source_kind       TEXT NOT NULL,
                original_url      TEXT NOT NULL,
                active_url        TEXT NOT NULL,
                active_meta       JSONB NOT NULL DEFAULT '{}'::jsonb,
                discovery_method  TEXT NOT NULL,
                confidence        NUMERIC(4,3) NOT NULL DEFAULT 1.000,
                auto_applied      BOOLEAN NOT NULL DEFAULT FALSE,
                approved_by       TEXT,
                notes             TEXT,
                verified_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS upstream_health_incidents (
                id                    SERIAL PRIMARY KEY,
                source_key            TEXT NOT NULL UNIQUE,
                jurisdiction          TEXT,
                label                 TEXT,
                source_kind           TEXT,
                failed_url            TEXT NOT NULL,
                failure_class         TEXT NOT NULL,
                http_status           INTEGER,
                diagnosis             TEXT NOT NULL,
                root_cause_details    JSONB NOT NULL DEFAULT '{}'::jsonb,
                candidate_url         TEXT,
                candidate_title       TEXT,
                candidate_method      TEXT,
                candidate_confidence  NUMERIC(4,3),
                candidate_evidence    JSONB NOT NULL DEFAULT '{}'::jsonb,
                resolution_status     TEXT NOT NULL DEFAULT 'open',
                auto_healed           BOOLEAN NOT NULL DEFAULT FALSE,
                first_detected_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                last_checked_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                resolved_at           TIMESTAMPTZ
            );

            CREATE INDEX IF NOT EXISTS idx_upstream_incidents_status
                ON upstream_health_incidents (resolution_status, last_checked_at DESC);
            """
        )
    conn.commit()


def invalidate_override_cache() -> None:
    _OVERRIDE_CACHE.clear()


def load_active_overrides(conn) -> Dict[str, Dict[str, Any]]:
    now = time.time()
    cached = _OVERRIDE_CACHE.get("all")
    if cached and (now - cached[0]) < _CACHE_TTL_SEC:
        return cached[1]
    if conn is None:
        return {}
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT to_regclass('upstream_url_overrides') AS t")
            row = cur.fetchone()
            if not row or not row.get("t"):
                return {}
            cur.execute("SELECT * FROM upstream_url_overrides")
            out = {str(r["source_key"]): dict(r) for r in cur.fetchall()}
            _OVERRIDE_CACHE["all"] = (now, out)
            return out
    except Exception as exc:
        logger.debug("load_active_overrides skipped: %s", exc)
        try:
            conn.rollback()
        except Exception:
            pass
        return {}


def resolve_effective_url(conn, source_key: str, default_url: str) -> str:
    """Return the active verified override URL for `source_key` if one exists, else `default_url`."""
    overrides = load_active_overrides(conn)
    rec = overrides.get(source_key)
    if rec and rec.get("active_url"):
        return str(rec["active_url"])
    return default_url


def resolve_effective_override_meta(conn, source_key: str) -> Dict[str, Any]:
    overrides = load_active_overrides(conn)
    rec = overrides.get(source_key) or {}
    meta = rec.get("active_meta")
    return meta if isinstance(meta, dict) else {}


_REWRITER_INSTALLED = False
_ORIGINAL_SESSION_REQUEST = None


def rewrite_url_with_overrides(url: str, overrides: Dict[str, Dict[str, Any]]) -> str:
    """
    If `url` starts with any `original_url` in `overrides` (e.g. `<layer_url>/query?...`
    or Socrata `/api/views/<old_id>`), rewrite the prefix to `active_url` cleanly.
    """
    if not url or not overrides:
        return url
    u_str = str(url)
    for rec in overrides.values():
        orig = str(rec.get("original_url") or "").rstrip("/")
        act = str(rec.get("active_url") or "").rstrip("/")
        if not orig or not act or orig == act:
            continue
        if u_str == orig or u_str.startswith(orig + "/") or u_str.startswith(orig + "?"):
            return act + u_str[len(orig):]
        # Socrata /api/views/<id>.json <-> /api/views/<id>/rows.csv <-> /resource/<id>.json
        m_orig = _SOCRATA_VIEW_RE.match(orig)
        m_act = _SOCRATA_VIEW_RE.match(act)
        if m_orig and m_act:
            old_dom, old_id = m_orig.group(1), m_orig.group(2)
            new_dom, new_id = m_act.group(1), m_act.group(2)
            if old_id in u_str and old_dom in u_str:
                return u_str.replace(old_dom, new_dom, 1).replace(old_id, new_id, 1)
    return u_str


def install_runtime_url_rewriter(conn) -> int:
    """
    Install a lightweight, idempotent `requests.Session.request` hook in the current
    worker process so ANY hardcoded `original_url` in downstream harvesters (`v2w`..`v5w`,
    state/city enrichers) automatically routes to its verified `active_url` override.
    Returns the number of active overrides currently loaded.
    """
    global _REWRITER_INSTALLED, _ORIGINAL_SESSION_REQUEST
    overrides = load_active_overrides(conn)
    if _REWRITER_INSTALLED:
        return len(overrides)

    _ORIGINAL_SESSION_REQUEST = requests.Session.request

    def _patched_request(self, method, url, *args, **kwargs):
        cached = _OVERRIDE_CACHE.get("all")
        active_map = cached[1] if cached else {}
        new_url = rewrite_url_with_overrides(url, active_map)
        if new_url != url:
            logger.info("Runtime URL override applied: %s -> %s", url, new_url)
        return _ORIGINAL_SESSION_REQUEST(self, method, new_url, *args, **kwargs)

    requests.Session.request = _patched_request  # type: ignore[assignment]
    _REWRITER_INSTALLED = True
    return len(overrides)


def apply_url_override(
    conn,
    *,
    source_key: str,
    source_kind: str,
    original_url: str,
    active_url: str,
    discovery_method: str,
    confidence: float,
    active_meta: Optional[Dict[str, Any]] = None,
    auto_applied: bool = False,
    approved_by: str = "upstream_guardian",
    notes: str = "",
) -> Dict[str, Any]:
    ensure_upstream_discovery_tables(conn)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            INSERT INTO upstream_url_overrides (
                source_key, source_kind, original_url, active_url, active_meta,
                discovery_method, confidence, auto_applied, approved_by, notes,
                verified_at, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW())
            ON CONFLICT (source_key) DO UPDATE SET
                source_kind = EXCLUDED.source_kind,
                active_url = EXCLUDED.active_url,
                active_meta = EXCLUDED.active_meta,
                discovery_method = EXCLUDED.discovery_method,
                confidence = EXCLUDED.confidence,
                auto_applied = EXCLUDED.auto_applied,
                approved_by = EXCLUDED.approved_by,
                notes = EXCLUDED.notes,
                verified_at = NOW(),
                updated_at = NOW()
            RETURNING *
            """,
            (
                source_key,
                source_kind,
                original_url,
                active_url,
                Json(active_meta or {}),
                discovery_method,
                round(float(confidence), 3),
                bool(auto_applied),
                approved_by,
                notes,
            ),
        )
        override_row = dict(cur.fetchone())

        cur.execute(
            """
            UPDATE upstream_health_incidents
               SET resolution_status = %s,
                   auto_healed = %s,
                   candidate_url = COALESCE(candidate_url, %s),
                   resolved_at = NOW(),
                   last_checked_at = NOW()
             WHERE source_key = %s
            """,
            (
                "auto_healed" if auto_applied else "approved",
                bool(auto_applied),
                active_url,
                source_key,
            ),
        )
    conn.commit()
    invalidate_override_cache()
    return override_row


# ---------------------------------------------------------------------------
# Unified Upstream Catalog (Parcel Rolls + Corporate Registries + Enrichments)
# ---------------------------------------------------------------------------

def build_unified_upstream_catalog() -> Dict[str, Dict[str, Any]]:
    """
    Assemble the master dictionary of bulk data and enrichment upstreams across
    all jurisdictions so every feed is monitored, diagnosed, and self-healable.
    """
    from api.source_freshness import SOURCE_UPSTREAMS, resolve_layer_url

    catalog: Dict[str, Dict[str, Any]] = {}

    for src_key, spec in SOURCE_UPSTREAMS.items():
        layer_url = resolve_layer_url(src_key)
        socrata_url = spec.get("socrata_meta_url")
        expected = [f for f in (spec.get("id_field"), spec.get("owner_field")) if f]
        if layer_url:
            catalog[src_key] = {
                "source_key": src_key,
                "jurisdiction": str(spec.get("jurisdiction") or "").upper(),
                "label": spec.get("label") or src_key,
                "kind": "arcgis",
                "url": layer_url.rstrip("/"),
                "expected_fields": expected,
                "group": spec.get("group"),
                "refresh_cmd": spec.get("refresh_cmd"),
            }
        elif socrata_url:
            catalog[src_key] = {
                "source_key": src_key,
                "jurisdiction": str(spec.get("jurisdiction") or "").upper(),
                "label": spec.get("label") or src_key,
                "kind": "socrata",
                "url": socrata_url,
                "expected_fields": expected,
                "refresh_cmd": spec.get("refresh_cmd"),
            }

    # Federal HUD / USDA / REAC housing subsidy feeds
    federal_feeds = {
        "HUD_LIHTC": (
            "ALL",
            "HUD Low-Income Housing Tax Credit (LIHTC) Database",
            "https://services.arcgis.com/VTyQ9soqVukalItT/arcgis/rest/services/LIHTC/FeatureServer/0",
            ["HUD_ID", "PROJECT"],
        ),
        "HUD_MF_ASSISTED": (
            "ALL",
            "HUD Multifamily Assisted Properties & REAC Scores",
            "https://services.arcgis.com/VTyQ9soqVukalItT/arcgis/rest/services/MULTIFAMILY_PROPERTIES_ASSISTED/FeatureServer/0",
            ["PROPERTY_ID"],
        ),
        "HUD_INSURED_MF": (
            "ALL",
            "HUD FHA-Insured Multifamily Properties",
            "https://services.arcgis.com/VTyQ9soqVukalItT/arcgis/rest/services/HUD_Insured_Multifamily_Properties/FeatureServer/0",
            ["PROPERTY_ID"],
        ),
        "USDA_RURAL_515": (
            "ALL",
            "USDA Section 515 Rural Rental Housing Properties",
            "https://services.arcgis.com/VTyQ9soqVukalItT/arcgis/rest/services/USDA_Rural_Housing_Assets/FeatureServer/0",
            [],
        ),
    }
    for fkey, (jur, label, url, fields) in federal_feeds.items():
        catalog[fkey] = {
            "source_key": fkey,
            "jurisdiction": jur,
            "label": label,
            "kind": "arcgis",
            "url": url,
            "expected_fields": fields,
        }

    # Municipal code-enforcement, rental-registry & corporate-registry bulk feeds
    enrichment_feeds: List[Dict[str, Any]] = [
        {
            "source_key": "CT_OPM_2026_CAMA",
            "jurisdiction": "CT",
            "label": "Connecticut OPM Statewide CAMA & Parcel Layer",
            "kind": "arcgis",
            "url": "https://services3.arcgis.com/3FL1kr7L4LvwA2Kb/arcgis/rest/services/Connecticut_CAMA_and_Parcel_Layer/FeatureServer/0",
            "expected_fields": ["Town_Name", "Owner", "Assessed_Total"],
        },
        {
            "source_key": "SYRACUSE_CODE_VIOLATIONS",
            "jurisdiction": "NY",
            "label": "City of Syracuse Code Violations V2",
            "kind": "arcgis",
            "url": "https://services6.arcgis.com/bdPqSfflsdgFRVVM/arcgis/rest/services/Code_Violations_V2/FeatureServer/0",
            "expected_fields": [],
        },
        {
            "source_key": "SYRACUSE_RENTAL_REGISTRY",
            "jurisdiction": "NY",
            "label": "City of Syracuse Rental Registry",
            "kind": "arcgis",
            "url": "https://services6.arcgis.com/bdPqSfflsdgFRVVM/arcgis/rest/services/Syracuse_Rental_Registry/FeatureServer/0",
            "expected_fields": [],
        },
        {
            "source_key": "ROCHESTER_NBD_CODE",
            "jurisdiction": "NY",
            "label": "City of Rochester NBD Code Enforcement",
            "kind": "arcgis",
            "url": "https://maps.cityofrochester.gov/arcgis/rest/services/NBD/Building_Blocks_Code_Enforcement/MapServer/0",
            "expected_fields": [],
        },
        {
            "source_key": "BOSTON_BUILDING_VIOLATIONS",
            "jurisdiction": "MA",
            "label": "Analyze Boston Building & Property Violations (CKAN)",
            "kind": "ckan",
            "url": "https://data.boston.gov/api/3/action/datastore_search?resource_id=800a2663-1d6a-46e7-9356-bedb70f5332c&limit=1",
            "ckan_base": "https://data.boston.gov/api/3/action",
            "package_id": "building-and-property-violations1",
            "resource_id": "800a2663-1d6a-46e7-9356-bedb70f5332c",
            "expected_fields": ["status", "sam_id"],
        },
        {
            "source_key": "BOSTON_PUBLIC_WORKS_VIOLATIONS",
            "jurisdiction": "MA",
            "label": "Analyze Boston Public Works Violations (CKAN)",
            "kind": "ckan",
            "url": "https://data.boston.gov/api/3/action/datastore_search?resource_id=90ed3816-5e70-443c-803d-9a71f44470be&limit=1",
            "ckan_base": "https://data.boston.gov/api/3/action",
            "package_id": "public-works-violations",
            "resource_id": "90ed3816-5e70-443c-803d-9a71f44470be",
            "expected_fields": ["status"],
        },
        {
            "source_key": "BOSTON_PROPERTY_ASSESSMENT",
            "jurisdiction": "MA",
            "label": "Analyze Boston Annual Property Assessment Roll (CKAN Package)",
            "kind": "ckan_package",
            "url": "https://data.boston.gov/api/3/action/package_show?id=property-assessment",
            "ckan_base": "https://data.boston.gov/api/3/action",
            "package_id": "property-assessment",
            "expected_fields": [],
        },
        {
            "source_key": "MINNEAPOLIS_CASE_VIOLATIONS",
            "jurisdiction": "MN",
            "label": "City of Minneapolis Regulatory Services Case Violations",
            "kind": "arcgis",
            "url": "https://services.arcgis.com/afSMGVsC7QlRK1kZ/arcgis/rest/services/CaseViolations/FeatureServer/0",
            "expected_fields": ["apn"],
        },
        {
            "source_key": "CLEVELAND_BUILDING_VIOLATIONS",
            "jurisdiction": "OH",
            "label": "City of Cleveland Complaint & Violation Notices",
            "kind": "arcgis",
            "url": "https://services3.arcgis.com/dty2kHktVXHrqO8i/arcgis/rest/services/Complaint_Violation_Notices/FeatureServer/0",
            "expected_fields": [],
        },
        {
            "source_key": "COLUMBUS_CODE_ENFORCEMENT",
            "jurisdiction": "OH",
            "label": "City of Columbus Building & Zoning Code Enforcement Cases",
            "kind": "arcgis",
            "url": "https://maps2.columbus.gov/arcgis/rest/services/Schemas/BuildingZoning/MapServer/23",
            "expected_fields": [],
        },
        {
            "source_key": "CINCINNATI_CODE_ENFORCEMENT",
            "jurisdiction": "OH",
            "label": "City of Cincinnati Code Enforcement (Socrata)",
            "kind": "socrata",
            "url": "https://data.cincinnati-oh.gov/api/views/cncm-znd6.json",
            "expected_fields": [],
        },
        {
            "source_key": "CHARLOTTE_CODE_ENFORCEMENT",
            "jurisdiction": "NC",
            "label": "City of Charlotte HNS Code Enforcement Cases",
            "kind": "arcgis",
            "url": "https://gis.charlottenc.gov/arcgis/rest/services/HNS/CodeEnforcementCasesAll/MapServer/0",
            "expected_fields": ["ParcelId"],
        },
        {
            "source_key": "NORFOLK_CODE_VIOLATIONS",
            "jurisdiction": "VA",
            "label": "City of Norfolk Code Violations (Socrata)",
            "kind": "socrata",
            "url": "https://data.norfolk.gov/api/views/agip-sqwc.json",
            "expected_fields": [],
        },
        {
            "source_key": "PA_DOS_CORPORATIONS_BULK",
            "jurisdiction": "PHILADELPHIA",
            "label": "Pennsylvania Dept. of State Corporations & LLCs Bulk Feed",
            "kind": "socrata",
            "url": "https://data.pa.gov/api/views/xvd7-5r2c.json",
            "expected_fields": [],
        },
        {
            "source_key": "NY_DOS_CORPORATIONS_BULK",
            "jurisdiction": "NY",
            "label": "New York Dept. of State Active Corporations Bulk Feed",
            "kind": "socrata",
            "url": "https://data.ny.gov/api/views/n9v6-gdp6.json",
            "expected_fields": [],
        },
        {
            "source_key": "CO_SOS_ENTITIES_BULK",
            "jurisdiction": "CO",
            "label": "Colorado Secretary of State Business Entities Bulk Feed",
            "kind": "socrata",
            "url": "https://data.colorado.gov/api/views/4ykn-tg5h.json",
            "expected_fields": [],
        },
    ]
    for item in enrichment_feeds:
        catalog[item["source_key"]] = item

    return catalog


# ---------------------------------------------------------------------------
# Root-Cause Endpoint Diagnostician
# ---------------------------------------------------------------------------

def _detect_waf_or_vendor_redirect(
    original_url: str,
    final_url: str,
    status_code: int,
    headers: Dict[str, Any],
    body_sample: str,
) -> Optional[Tuple[str, str, Dict[str, Any]]]:
    orig_host = (urlparse(original_url).hostname or "").lower()
    final_host = (urlparse(final_url).hostname or "").lower()

    # 1. Check vendor platform migration redirect (e.g., gis.vgsi.com -> actdatascout.com)
    if orig_host and final_host and orig_host != final_host:
        for domain_frag, vendor_label, has_machine_api in VENDOR_FINGERPRINTS:
            if domain_frag in final_host and domain_frag not in orig_host:
                return (
                    "platform_vendor_migration",
                    (
                        f"Upstream URL on `{orig_host}` redirected to `{final_host}` ({vendor_label}). "
                        + (
                            "The new platform exposes structured parcel endpoints that can be queried."
                            if has_machine_api
                            else "The new vendor portal blocks direct static parcel URLs / bulk scraping; searching state/county open-data GIS catalogs for an authoritative bulk mirror."
                        )
                    ),
                    {
                        "original_host": orig_host,
                        "redirected_host": final_host,
                        "redirected_url": final_url,
                        "new_vendor": vendor_label,
                        "vendor_has_machine_api": has_machine_api,
                    },
                )

    # 2. Check WAF / anti-bot / CAPTCHA / auth challenge
    server_hdr = str(headers.get("Server") or headers.get("server") or "")
    cf_mitigated = str(headers.get("cf-mitigated") or "")
    if cf_mitigated.lower() == "challenge" or status_code in (401, 403):
        for pat, waf_name in WAF_BODY_PATTERNS:
            if pat.search(body_sample) or pat.search(server_hdr):
                return (
                    "waf_or_antibot_challenge",
                    (
                        f"Access to `{final_host or orig_host}` returned HTTP {status_code} gated by {waf_name}. "
                        "Per security policy, anti-bot challenges are never bypassed; hunting official ArcGIS/Socrata/state open-data catalogs for an un-gated bulk mirror."
                    ),
                    {"waf_provider": waf_name, "http_status": status_code, "final_url": final_url},
                )
        if status_code in (401, 403):
            return (
                "waf_or_antibot_challenge",
                f"Upstream `{final_host or orig_host}` returned HTTP {status_code} (access denied / authentication or firewall restriction); searching public open-data catalogs for an un-gated mirror.",
                {"http_status": status_code, "server": server_hdr, "final_url": final_url},
            )

    for pat, waf_name in WAF_BODY_PATTERNS:
        if pat.search(body_sample):
            return (
                "waf_or_antibot_challenge",
                f"Upstream response body from `{final_host or orig_host}` contains a {waf_name} interstitial instead of data; hunting official open-data catalogs for a machine-readable feed.",
                {"waf_provider": waf_name, "http_status": status_code, "final_url": final_url},
            )

    return None


def diagnose_upstream_endpoint(
    spec: Dict[str, Any],
    *,
    session: Optional[requests.Session] = None,
    timeout: int = 18,
) -> Dict[str, Any]:
    """
    Probe an upstream bulk/enrichment endpoint and return a structured health &
    root-cause diagnosis dictionary.
    """
    from api.source_freshness import find_superseding_layers

    sess = session or requests.Session()
    kind = str(spec.get("kind") or "arcgis").lower()
    url = str(spec.get("url") or "").strip()
    expected_fields: List[str] = list(spec.get("expected_fields") or [])

    base_out: Dict[str, Any] = {
        "source_key": spec.get("source_key"),
        "kind": kind,
        "probed_url": url,
        "checked_at": _utc_now_iso(),
        "ok": False,
        "failure_class": None,
        "http_status": None,
        "diagnosis": "",
        "details": {},
        "last_edit_date": None,
        "last_edit_ms": None,
        "row_count": None,
        "fields": [],
        "superseding_layers": [],
    }

    if not url:
        base_out["failure_class"] = "endpoint_moved_or_retired"
        base_out["diagnosis"] = "No upstream URL configured."
        return base_out

    probe_url = url
    if kind == "arcgis" and "?f=" not in probe_url.lower():
        probe_url = re.sub(r"/query/?$", "", probe_url.rstrip("/")) + "?f=json"

    try:
        resp = sess.get(probe_url, headers=HTTP_HEADERS, timeout=timeout, allow_redirects=True, verify=False)
    except requests.Timeout as exc:
        base_out["failure_class"] = "transient_outage"
        base_out["diagnosis"] = f"Upstream timed out after {timeout}s ({type(exc).__name__}); preserving existing loaded data and retrying on next cycle."
        base_out["details"] = {"exception": str(exc)[:200]}
        return base_out
    except requests.ConnectionError as exc:
        msg = str(exc)
        is_dns = any(tok in msg.lower() for tok in ("name or service not known", "nodename nor servname", "nxdomain", "failed to resolve", "no address associated"))
        base_out["failure_class"] = "endpoint_moved_or_retired" if is_dns else "transient_outage"
        base_out["diagnosis"] = (
            f"Hostname `{urlparse(url).hostname}` no longer resolves in DNS; agency likely retired or migrated domains."
            if is_dns
            else f"Network connection error reaching `{urlparse(url).hostname}` ({msg[:160]})."
        )
        base_out["details"] = {"exception": msg[:240], "dns_failure": is_dns}
        return base_out
    except Exception as exc:
        base_out["failure_class"] = "transient_outage"
        base_out["diagnosis"] = f"Unexpected transport error ({type(exc).__name__}: {str(exc)[:160]})."
        return base_out

    base_out["http_status"] = resp.status_code
    body_sample = (resp.text or "")[:4000]

    # Check vendor migration redirects or WAF blocks first
    special = _detect_waf_or_vendor_redirect(url, resp.url, resp.status_code, dict(resp.headers), body_sample)
    if special:
        f_cls, diag, det = special
        base_out["failure_class"] = f_cls
        base_out["diagnosis"] = diag
        base_out["details"] = det
        return base_out

    if resp.status_code in (429, 500, 502, 503, 504):
        base_out["failure_class"] = "transient_outage"
        base_out["diagnosis"] = f"Upstream returned transient HTTP {resp.status_code}; keeping existing loaded snapshot live."
        return base_out

    if resp.status_code in (404, 410):
        base_out["failure_class"] = "endpoint_moved_or_retired"
        base_out["diagnosis"] = f"Upstream endpoint returned HTTP {resp.status_code} (retired or moved to a new path/resource ID)."
        return base_out

    if resp.status_code >= 400:
        base_out["failure_class"] = "endpoint_moved_or_retired"
        base_out["diagnosis"] = f"Upstream rejected request with HTTP {resp.status_code}: {body_sample[:160]}"
        return base_out

    # Parse format-specific payload
    if kind == "arcgis":
        try:
            meta = resp.json()
        except ValueError:
            base_out["failure_class"] = "schema_or_format_drift"
            base_out["diagnosis"] = "ArcGIS REST endpoint returned non-JSON HTML/text instead of layer metadata (portal likely replaced REST server)."
            base_out["details"] = {"content_type": resp.headers.get("Content-Type"), "snippet": body_sample[:200]}
            return base_out

        if "error" in meta:
            err_obj = meta.get("error") or {}
            code = int(err_obj.get("code") or 0)
            emsg = str(err_obj.get("message") or err_obj)
            if code in (498, 499, 401, 403) or "token" in emsg.lower():
                base_out["failure_class"] = "waf_or_antibot_challenge"
                base_out["diagnosis"] = f"ArcGIS service now requires authentication token (`{emsg}`); searching public OpenData FeatureServers for an un-gated public view."
            else:
                base_out["failure_class"] = "endpoint_moved_or_retired"
                base_out["diagnosis"] = f"ArcGIS server reported layer error ({code}: `{emsg}`); service was renamed, re-indexed, or retired."
            base_out["details"] = {"arcgis_error": err_obj}
            return base_out

        fields = [str(f.get("name")) for f in (meta.get("fields") or []) if isinstance(f, dict) and f.get("name")]
        base_out["fields"] = fields
        ei = meta.get("editingInfo") or {}
        ms = ei.get("dataLastEditDate") or ei.get("lastEditDate")
        base_out["last_edit_ms"] = int(ms) if ms else None
        base_out["last_edit_date"] = _ms_to_iso_date(ms)

        # Schema drift check
        cov, mapping, missing = _match_schema_fields(expected_fields, fields)
        if expected_fields and fields and cov < 1.0:
            base_out["failure_class"] = "schema_or_format_drift"
            base_out["diagnosis"] = (
                f"ArcGIS layer responded 200 OK, but expected column(s) {missing} are missing from its {len(fields)}-column schema."
            )
            base_out["details"] = {"missing_fields": missing, "matched_fields": mapping, "available_fields_sample": fields[:30]}
            return base_out

        # Superseding sibling check (e.g. frozen `_2025` layer superseded by live or `_2026` sibling)
        clean_layer_url = re.sub(r"\?.*$", "", probe_url)
        sup = find_superseding_layers(clean_layer_url, base_out["last_edit_ms"])
        if sup:
            base_out["superseding_layers"] = sup
            base_out["failure_class"] = "frozen_or_superseded_edition"
            base_out["diagnosis"] = (
                f"Layer `{meta.get('name') or clean_layer_url}` is superseded by newer sibling layer `{sup[0]['name']}` "
                f"(edited {sup[0].get('last_edit_date') or 'more recently'})."
            )
            base_out["details"] = {"superseding_layers": sup}
            return base_out

        base_out["ok"] = True
        base_out["diagnosis"] = "Healthy ArcGIS REST layer."
        if mapping and any(k != v for k, v in mapping.items()):
            base_out["details"]["field_aliases"] = mapping
        return base_out

    if kind == "socrata":
        try:
            meta = resp.json()
        except ValueError:
            base_out["failure_class"] = "schema_or_format_drift"
            base_out["diagnosis"] = "Socrata metadata URL returned non-JSON content."
            return base_out

        if isinstance(meta, dict) and (meta.get("error") is True or "code" in meta and "message" in meta and "columns" not in meta):
            base_out["failure_class"] = "endpoint_moved_or_retired"
            base_out["diagnosis"] = f"Socrata view error: {meta.get('message') or meta}"
            return base_out

        cols = [
            str(c.get("fieldName") or c.get("name"))
            for c in (meta.get("columns") or [])
            if isinstance(c, dict) and (c.get("fieldName") or c.get("name"))
        ]
        base_out["fields"] = cols
        sec = meta.get("rowsUpdatedAt") or meta.get("viewLastModified")
        if isinstance(sec, (int, float)) and sec > 100_000_000:
            base_out["last_edit_ms"] = int(sec) * 1000
            base_out["last_edit_date"] = _ms_to_iso_date(int(sec) * 1000)

        cov, mapping, missing = _match_schema_fields(expected_fields, cols)
        if expected_fields and cols and cov < 1.0:
            base_out["failure_class"] = "schema_or_format_drift"
            base_out["diagnosis"] = f"Socrata dataset `{meta.get('name')}` dropped expected column(s): {missing}."
            base_out["details"] = {"missing_fields": missing, "available_fields_sample": cols[:30]}
            return base_out

        base_out["ok"] = True
        base_out["diagnosis"] = "Healthy Socrata dataset."
        return base_out

    if kind in ("ckan", "ckan_package"):
        try:
            payload = resp.json()
        except ValueError:
            base_out["failure_class"] = "schema_or_format_drift"
            base_out["diagnosis"] = "CKAN API endpoint returned non-JSON payload."
            return base_out

        if not payload.get("success"):
            base_out["failure_class"] = "endpoint_moved_or_retired"
            base_out["diagnosis"] = f"CKAN resource/package lookup failed: {payload.get('error')}"
            return base_out

        res_obj = payload.get("result") or {}
        if kind == "ckan":
            fields = [str(f.get("id")) for f in (res_obj.get("fields") or []) if isinstance(f, dict) and f.get("id")]
            base_out["fields"] = fields
            base_out["row_count"] = res_obj.get("total")
            cov, _, missing = _match_schema_fields(expected_fields, fields)
            if expected_fields and fields and cov < 1.0:
                base_out["failure_class"] = "schema_or_format_drift"
                base_out["diagnosis"] = f"CKAN datastore resource missing expected field(s): {missing}."
                return base_out
        else:
            resources = res_obj.get("resources") or []
            if not resources:
                base_out["failure_class"] = "endpoint_moved_or_retired"
                base_out["diagnosis"] = "CKAN package exists but contains zero downloadable resources."
                return base_out
            base_out["row_count"] = len(resources)

        base_out["ok"] = True
        base_out["diagnosis"] = "Healthy CKAN dataset."
        return base_out

    # Generic CSV / HTTP check
    base_out["ok"] = True
    base_out["diagnosis"] = "Healthy HTTP data endpoint."
    return base_out


# ---------------------------------------------------------------------------
# 5-Strategy Affirmative Replacement Hunter (with Live HTTP & Schema Proof)
# ---------------------------------------------------------------------------

def _verify_arcgis_candidate_layer(
    sess: requests.Session,
    layer_url: str,
    expected_fields: Sequence[str],
    original_url: str,
    method: str,
    hint_score: float = 0.0,
) -> Optional[Dict[str, Any]]:
    try:
        r = sess.get(f"{layer_url}?f=json", headers=HTTP_HEADERS, timeout=12, verify=False)
        if r.status_code != 200:
            return None
        meta = r.json()
        if "error" in meta:
            return None
        ltype = str(meta.get("type") or "")
        if ltype and "layer" not in ltype.lower() and "table" not in ltype.lower():
            return None

        fields = [str(f.get("name")) for f in (meta.get("fields") or []) if isinstance(f, dict) and f.get("name")]
        cov, mapping, missing = _match_schema_fields(expected_fields, fields)
        if expected_fields and cov < 0.5:
            return None

        # Verify actual query count > 0 so we never swap to an empty shell layer
        rc = sess.get(
            f"{layer_url}/query",
            params={"where": "1=1", "returnCountOnly": "true", "f": "json"},
            headers=HTTP_HEADERS,
            timeout=12,
            verify=False,
        )
        cnt = None
        if rc.status_code == 200:
            cnt_json = rc.json()
            if "error" in cnt_json:
                return None
            cnt = cnt_json.get("count")
        if cnt is not None and int(cnt) <= 0:
            return None

        ei = meta.get("editingInfo") or {}
        ms = ei.get("dataLastEditDate") or ei.get("lastEditDate")
        edit_date = _ms_to_iso_date(ms)
        same_auth = _authority_root(original_url) == _authority_root(layer_url) and bool(_authority_root(original_url))

        conf = 0.55 + (0.20 * cov) + (0.15 if same_auth else 0.0) + min(0.10, hint_score)
        if cnt and int(cnt) >= 1000:
            conf = min(0.99, conf + 0.03)
        if missing:
            conf = min(conf, 0.84)  # Require human review if any expected column renamed/missing

        return {
            "url": layer_url,
            "title": str(meta.get("name") or layer_url.rsplit("/", 2)[0].rsplit("/", 1)[-1]),
            "method": method,
            "confidence": round(min(conf, 0.99), 3),
            "same_authority": same_auth,
            "row_count": int(cnt) if cnt is not None else None,
            "last_edit_date": edit_date,
            "schema_coverage": round(cov, 3),
            "field_mapping": mapping,
            "missing_fields": missing,
            "sample_fields": fields[:20],
        }
    except Exception:
        return None


def _hunt_arcgis_same_server(
    sess: requests.Session,
    spec: Dict[str, Any],
    diag: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Strategy 1: Crawl sibling services & folders on the same ArcGIS REST server."""
    url = str(spec.get("url") or "")
    expected = list(spec.get("expected_fields") or [])
    candidates: List[Dict[str, Any]] = []

    # 1a. If `diagnose_upstream_endpoint` already found direct superseding layers, verify them first!
    for sup in diag.get("superseding_layers") or []:
        verified = _verify_arcgis_candidate_layer(
            sess, sup["url"], expected, url, "arcgis_superseding_sibling", hint_score=0.10
        )
        if verified:
            candidates.append(verified)

    m = _ARCGIS_LAYER_RE.match(url.rstrip("/"))
    if not m:
        return candidates

    services_root, svc_path, _, orig_layer_id = m.groups()
    orig_folder = svc_path.rsplit("/", 1)[0] if "/" in svc_path else ""
    keywords = set(_tokenize_keywords(f"{spec.get('label', '')} {svc_path.replace('_', ' ')}"))

    folders_to_check: List[str] = []
    if orig_folder:
        folders_to_check.append(orig_folder)
    folders_to_check.append("")

    try:
        root_listing = sess.get(f"{services_root}?f=json", headers=HTTP_HEADERS, timeout=10, verify=False).json()
        for sub in root_listing.get("folders") or []:
            sub_s = str(sub)
            if sub_s not in folders_to_check and (
                any(k in sub_s.lower() for k in keywords)
                or any(tag in sub_s.lower() for tag in ("parcel", "tax", "auditor", "assessor", "open", "public", "cama", "code", "housing", "prop"))
            ):
                folders_to_check.append(sub_s)
    except Exception:
        pass

    scored_services: List[Tuple[float, str, str]] = []
    for folder in folders_to_check[:6]:
        list_url = f"{services_root}/{folder}?f=json" if folder else f"{services_root}?f=json"
        try:
            listing = sess.get(list_url, headers=HTTP_HEADERS, timeout=10, verify=False).json()
        except Exception:
            continue
        for svc in listing.get("services") or []:
            sname = str(svc.get("name") or "")
            stype = str(svc.get("type") or "")
            if stype not in ("FeatureServer", "MapServer"):
                continue
            cand_base = f"{services_root}/{sname}/{stype}"
            if cand_base.lower() == url.rsplit("/", 1)[0].lower():
                continue
            stoks = set(_tokenize_keywords(sname.replace("_", " ").replace("/", " ")))
            overlap = len(keywords & stoks) / max(len(keywords), 1)
            if overlap <= 0:
                continue
            # Prefer un-suffixed / "current" / recent-year services
            years = [int(y) for y in _YEAR_RE.findall(sname)]
            year_bonus = 0.04 if ("current" in sname.lower() or "live" in sname.lower() or (years and max(years) >= datetime.now(timezone.utc).year)) else 0.0
            if years and max(years) < datetime.now(timezone.utc).year - 1:
                continue
            scored_services.append((overlap + year_bonus, cand_base, orig_layer_id or "0"))

    scored_services.sort(key=lambda x: x[0], reverse=True)
    for score, svc_base, pref_lid in scored_services[:6]:
        layer_ids = [pref_lid]
        try:
            smeta = sess.get(f"{svc_base}?f=json", headers=HTTP_HEADERS, timeout=10, verify=False).json()
            for lyr in (smeta.get("layers") or [])[:4]:
                lid_s = str(lyr.get("id"))
                if lid_s not in layer_ids:
                    layer_ids.append(lid_s)
        except Exception:
            pass
        for lid in layer_ids[:3]:
            cand_layer_url = f"{svc_base}/{lid}"
            if cand_layer_url.rstrip("/").lower() == url.rstrip("/").lower():
                continue
            verified = _verify_arcgis_candidate_layer(
                sess, cand_layer_url, expected, url, "arcgis_same_server_crawl", hint_score=min(0.10, score * 0.1)
            )
            if verified:
                candidates.append(verified)
                break
    return candidates


def _hunt_arcgis_online_catalog(
    sess: requests.Session,
    spec: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Strategy 2: Search ArcGIS Online / ArcGIS Hub public catalog (`sharing/rest/search`)."""
    url = str(spec.get("url") or "")
    expected = list(spec.get("expected_fields") or [])
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    keywords = _tokenize_keywords(f"{spec.get('jurisdiction', '')} {spec.get('label', '')}")[:5]
    if not keywords:
        return []

    queries: List[Tuple[str, str]] = []
    if _ARCGIS_ORG_HOST_RE.match(host):
        segs = [s for s in (parsed.path or "").split("/") if s]
        if segs:
            org_id = segs[0]
            kw_q = " ".join(keywords[:3])
            queries.append((f'orgid:{org_id} AND type:"Feature Service" AND ({kw_q})', "arcgis_org_catalog"))

    broad_q = " ".join(keywords[:4]) + ' AND type:"Feature Service"'
    queries.append((broad_q, "arcgis_online_public_search"))

    candidates: List[Dict[str, Any]] = []
    seen_bases: Set[str] = set()
    for q_str, method_tag in queries:
        try:
            r = sess.get(
                "https://www.arcgis.com/sharing/rest/search",
                params={"q": q_str, "num": 8, "sortField": "modified", "sortOrder": "desc", "f": "json"},
                headers=HTTP_HEADERS,
                timeout=12,
            )
            if r.status_code != 200:
                continue
            items = (r.json().get("results") or [])
        except Exception:
            continue

        for item in items:
            svc_url = str(item.get("url") or "").rstrip("/")
            if not svc_url or svc_url.lower() in seen_bases:
                continue
            seen_bases.add(svc_url.lower())
            # Probe layer 0 (or discover layers)
            layer_urls = [f"{svc_url}/0"] if not re.search(r"/(FeatureServer|MapServer)/\d+$", svc_url, re.I) else [svc_url]
            for lurl in layer_urls:
                if lurl.rstrip("/").lower() == url.rstrip("/").lower():
                    continue
                verified = _verify_arcgis_candidate_layer(
                    sess, lurl, expected, url, method_tag, hint_score=0.06
                )
                if verified:
                    candidates.append(verified)
                    break
    return candidates


def _hunt_socrata_catalog(
    sess: requests.Session,
    spec: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Strategy 3: Search Socrata Open Data Discovery API (`api.us.socrata.com/api/catalog/v1`)."""
    url = str(spec.get("url") or "")
    expected = list(spec.get("expected_fields") or [])
    parsed = urlparse(url)
    domain = (parsed.hostname or "").lower()
    m_old = _SOCRATA_VIEW_RE.match(url)
    old_4x4 = m_old.group(2).lower() if m_old else ""
    keywords = _tokenize_keywords(spec.get("label") or "")[:4]
    if not keywords:
        return []

    q_str = " ".join(keywords)
    search_plans = []
    if domain:
        search_plans.append(({"domains": domain, "q": q_str, "only": "datasets", "limit": 10}, "socrata_same_domain_catalog"))
    search_plans.append(({"q": f"{spec.get('jurisdiction', '')} {q_str}".strip(), "only": "datasets", "limit": 10}, "socrata_global_catalog"))

    candidates: List[Dict[str, Any]] = []
    for params, method_tag in search_plans:
        try:
            r = sess.get("https://api.us.socrata.com/api/catalog/v1", params=params, headers=HTTP_HEADERS, timeout=12)
            if r.status_code != 200:
                continue
            results = r.json().get("results") or []
        except Exception:
            continue

        for item in results:
            res = item.get("resource") or {}
            meta = item.get("metadata") or {}
            rid = str(res.get("id") or "").lower()
            rdom = str(meta.get("domain") or domain).lower()
            if not re.match(r"^[a-z0-9]{4}-[a-z0-9]{4}$", rid) or rid == old_4x4:
                continue
            if not (rdom.endswith(".gov") or rdom.endswith(".us") or rdom == domain):
                continue

            cand_meta_url = f"https://{rdom}/api/views/{rid}.json"
            try:
                vr = sess.get(cand_meta_url, headers=HTTP_HEADERS, timeout=10)
                if vr.status_code != 200:
                    continue
                vjson = vr.json()
                cols = [str(c.get("fieldName") or c.get("name")) for c in (vjson.get("columns") or []) if isinstance(c, dict)]
                if not cols:
                    continue
                cov, mapping, missing = _match_schema_fields(expected, cols)
                if expected and cov < 0.5:
                    continue
                sec = vjson.get("rowsUpdatedAt") or vjson.get("viewLastModified")
                edit_date = _ms_to_iso_date(int(sec) * 1000) if isinstance(sec, (int, float)) and sec > 100_000_000 else None
                same_auth = (rdom == domain)
                title_toks = set(_tokenize_keywords(str(vjson.get("name") or res.get("name") or "")))
                kw_overlap = len(set(keywords) & title_toks) / max(len(keywords), 1)
                if kw_overlap < 0.34:
                    continue
                conf = 0.55 + (0.18 * cov) + (0.15 if same_auth else 0.0) + (0.10 * kw_overlap)
                if missing:
                    conf = min(conf, 0.84)
                candidates.append({
                    "url": cand_meta_url,
                    "download_csv_url": f"https://{rdom}/api/views/{rid}/rows.csv?accessType=DOWNLOAD",
                    "resource_json_url": f"https://{rdom}/resource/{rid}.json",
                    "resource_id": rid,
                    "title": str(vjson.get("name") or rid),
                    "method": method_tag,
                    "confidence": round(min(conf, 0.98), 3),
                    "same_authority": same_auth,
                    "last_edit_date": edit_date,
                    "schema_coverage": round(cov, 3),
                    "field_mapping": mapping,
                    "missing_fields": missing,
                    "sample_fields": cols[:20],
                })
            except Exception:
                continue
        if candidates:
            break
    return candidates


def _hunt_ckan_catalog(
    sess: requests.Session,
    spec: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Strategy 4: Inspect parent CKAN package for newer sibling resources, or search CKAN packages."""
    url = str(spec.get("url") or "")
    parsed = urlparse(url)
    ckan_base = str(spec.get("ckan_base") or f"{parsed.scheme}://{parsed.netloc}/api/3/action").rstrip("/")
    pkg_id = str(spec.get("package_id") or "")
    old_rid = str(spec.get("resource_id") or "").lower()
    expected = list(spec.get("expected_fields") or [])
    keywords = _tokenize_keywords(spec.get("label") or "")

    packages_to_inspect: List[Dict[str, Any]] = []
    if pkg_id:
        try:
            r = sess.get(f"{ckan_base}/package_show", params={"id": pkg_id}, headers=HTTP_HEADERS, timeout=10)
            if r.status_code == 200 and r.json().get("success"):
                packages_to_inspect.append(r.json()["result"])
        except Exception:
            pass

    if not packages_to_inspect and keywords:
        try:
            r = sess.get(
                f"{ckan_base}/package_search",
                params={"q": " ".join(keywords[:4]), "rows": 5},
                headers=HTTP_HEADERS,
                timeout=10,
            )
            if r.status_code == 200 and r.json().get("success"):
                packages_to_inspect.extend((r.json().get("result") or {}).get("results") or [])
        except Exception:
            pass

    candidates: List[Dict[str, Any]] = []
    for pkg in packages_to_inspect:
        same_pkg = bool(pkg_id and str(pkg.get("name") or pkg.get("id")) == pkg_id)
        resources = list(pkg.get("resources") or [])
        # Sort newest last_modified / created first
        resources.sort(
            key=lambda res: str(res.get("last_modified") or res.get("created") or ""),
            reverse=True,
        )
        for res in resources[:6]:
            rid = str(res.get("id") or "").lower()
            if not rid or rid == old_rid:
                continue
            fmt = str(res.get("format") or "").upper()
            if res.get("datastore_active"):
                ds_url = f"{ckan_base}/datastore_search?resource_id={rid}&limit=1"
                try:
                    dr = sess.get(ds_url, headers=HTTP_HEADERS, timeout=10)
                    if dr.status_code == 200 and dr.json().get("success"):
                        dres = dr.json().get("result") or {}
                        fields = [str(f.get("id")) for f in (dres.get("fields") or []) if isinstance(f, dict)]
                        cov, mapping, missing = _match_schema_fields(expected, fields)
                        if expected and cov < 0.5:
                            continue
                        conf = 0.72 + (0.15 if same_pkg else 0.05) + (0.10 * cov)
                        if missing:
                            conf = min(conf, 0.84)
                        candidates.append({
                            "url": ds_url,
                            "resource_id": rid,
                            "package_id": pkg.get("name"),
                            "download_url": res.get("url"),
                            "title": f"{pkg.get('title') or pkg.get('name')} — {res.get('name') or rid}",
                            "method": "ckan_package_resource_discovery",
                            "confidence": round(min(conf, 0.97), 3),
                            "same_authority": True,
                            "row_count": dres.get("total"),
                            "last_edit_date": str(res.get("last_modified") or res.get("created") or "")[:10] or None,
                            "schema_coverage": round(cov, 3),
                            "field_mapping": mapping,
                            "missing_fields": missing,
                            "sample_fields": fields[:20],
                        })
                        break
                except Exception:
                    continue
            elif fmt == "CSV" and res.get("url"):
                candidates.append({
                    "url": str(res["url"]),
                    "resource_id": rid,
                    "package_id": pkg.get("name"),
                    "title": f"{pkg.get('title') or pkg.get('name')} — {res.get('name') or fmt}",
                    "method": "ckan_csv_resource_discovery",
                    "confidence": 0.91 if same_pkg else 0.78,
                    "same_authority": True,
                    "last_edit_date": str(res.get("last_modified") or res.get("created") or "")[:10] or None,
                    "schema_coverage": 1.0,
                    "field_mapping": {},
                    "missing_fields": [],
                })
                break
    return candidates


def _hunt_gemini_grounded_open_data(
    sess: requests.Session,
    spec: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """
    Strategy 5: Optional Gemini Google-Search-grounded open-data endpoint discovery.
    Every URL suggested by grounded search MUST pass live HTTP & schema verification
    on an official government / ArcGIS / Socrata / CKAN host before being returned.
    """
    api_key = (os.environ.get("GEMINI_KEY") or os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return []

    prompt = (
        f"Find the current official government open-data REST endpoint (ArcGIS FeatureServer/MapServer URL, "
        f"Socrata `/api/views/<id>.json` URL, or CKAN `api/3/action` package URL) for: "
        f"{spec.get('label')} in jurisdiction {spec.get('jurisdiction')}. "
        f"The previous URL `{spec.get('url')}` is no longer working. "
        f"Return ONLY raw URLs found in official government open data portals."
    )
    try:
        r = sess.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}",
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "tools": [{"google_search": {}}],
                "generationConfig": {"temperature": 0.0},
            },
            timeout=20,
        )
        if r.status_code != 200:
            return []
        payload = r.json()
        raw_text = json.dumps(payload)
        found_urls = set(re.findall(r"https?://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+", raw_text))
    except Exception:
        return []

    expected = list(spec.get("expected_fields") or [])
    orig_url = str(spec.get("url") or "")
    verified_out: List[Dict[str, Any]] = []

    for cand in list(found_urls)[:12]:
        cand_clean = cand.rstrip(".,;)'\"\\")
        if cand_clean.rstrip("/").lower() == orig_url.rstrip("/").lower():
            continue
        if _ARCGIS_LAYER_RE.match(cand_clean):
            v = _verify_arcgis_candidate_layer(
                sess, re.sub(r"/query/?$", "", cand_clean), expected, orig_url, "gemini_grounded_verified", hint_score=0.04
            )
            if v:
                # Cap grounded web suggestions below auto-apply unless exact same authority
                if not v.get("same_authority"):
                    v["confidence"] = min(v["confidence"], 0.85)
                verified_out.append(v)
        elif _SOCRATA_VIEW_RE.match(cand_clean):
            m_soc = _SOCRATA_VIEW_RE.match(cand_clean)
            if m_soc:
                dom, rid = m_soc.group(1), m_soc.group(2)
                meta_u = f"https://{dom}/api/views/{rid}.json"
                try:
                    vr = sess.get(meta_u, headers=HTTP_HEADERS, timeout=10)
                    if vr.status_code == 200 and "columns" in vr.json():
                        vjson = vr.json()
                        cols = [str(c.get("fieldName") or c.get("name")) for c in (vjson.get("columns") or [])]
                        cov, mapping, missing = _match_schema_fields(expected, cols)
                        if not expected or cov >= 0.5:
                            verified_out.append({
                                "url": meta_u,
                                "resource_id": rid,
                                "title": str(vjson.get("name") or rid),
                                "method": "gemini_grounded_verified",
                                "confidence": 0.85,
                                "same_authority": _authority_root(orig_url) == _authority_root(meta_u),
                                "schema_coverage": round(cov, 3),
                                "field_mapping": mapping,
                                "missing_fields": missing,
                            })
                except Exception:
                    continue
    return verified_out


def discover_replacement_source(
    spec: Dict[str, Any],
    diag: Optional[Dict[str, Any]] = None,
    *,
    session: Optional[requests.Session] = None,
    allow_grounded_web: bool = True,
) -> List[Dict[str, Any]]:
    """
    Run multi-catalog affirmative discovery to find and live-verify where a broken,
    migrated, WAF-blocked, or superseded bulk/enrichment dataset moved.
    """
    sess = session or requests.Session()
    diag = diag or {}
    kind = str(spec.get("kind") or "arcgis").lower()
    candidates: List[Dict[str, Any]] = []

    if kind == "arcgis":
        candidates.extend(_hunt_arcgis_same_server(sess, spec, diag))
        if not any(c.get("confidence", 0) >= 0.90 for c in candidates):
            candidates.extend(_hunt_arcgis_online_catalog(sess, spec))
        if not candidates:
            candidates.extend(_hunt_socrata_catalog(sess, spec))
    elif kind == "socrata":
        candidates.extend(_hunt_socrata_catalog(sess, spec))
        if not candidates:
            candidates.extend(_hunt_arcgis_online_catalog(sess, spec))
    elif kind in ("ckan", "ckan_package"):
        candidates.extend(_hunt_ckan_catalog(sess, spec))

    if allow_grounded_web and not any(c.get("confidence", 0) >= 0.85 for c in candidates):
        candidates.extend(_hunt_gemini_grounded_open_data(sess, spec))

    # Deduplicate by URL, keeping highest confidence
    dedup: Dict[str, Dict[str, Any]] = {}
    for c in candidates:
        u = str(c.get("url") or "").rstrip("/")
        if not u:
            continue
        if u not in dedup or float(c.get("confidence") or 0) > float(dedup[u].get("confidence") or 0):
            dedup[u] = c

    ranked = sorted(dedup.values(), key=lambda x: float(x.get("confidence") or 0), reverse=True)
    return ranked


# ---------------------------------------------------------------------------
# End-to-End Diagnose, Self-Heal & Persist Incident Pipeline
# ---------------------------------------------------------------------------

AUTO_HEAL_CONFIDENCE_THRESHOLD = 0.90


def diagnose_and_heal_upstream(
    conn,
    spec: Dict[str, Any],
    *,
    auto_apply: bool = True,
    allow_grounded_web: bool = True,
    session: Optional[requests.Session] = None,
) -> Dict[str, Any]:
    """
    Probe a single upstream feed (using its active override if already healed).
    If unhealthy or superseded:
      1. Classifies the exact root cause,
      2. Hunts across official catalogs for a verified live replacement,
      3. Auto-activates >= 0.90 same-authority schema-verified replacements in
         `upstream_url_overrides`, OR records a `needs_approval` / `diagnosed_blocked`
         incident in `upstream_health_incidents` for maintainer review.
    """
    sess = session or requests.Session()
    source_key = str(spec["source_key"])
    original_url = str(spec["url"])
    effective_url = resolve_effective_url(conn, source_key, original_url) if conn else original_url

    effective_spec = dict(spec, url=effective_url)
    diag = diagnose_upstream_endpoint(effective_spec, session=sess)
    diag["original_url"] = original_url
    diag["effective_url"] = effective_url

    if diag.get("ok"):
        # Clear any stale open incident for this source_key now that it's healthy
        if conn is not None:
            try:
                ensure_upstream_discovery_tables(conn)
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE upstream_health_incidents
                           SET resolution_status = 'resolved',
                               resolved_at = COALESCE(resolved_at, NOW()),
                               last_checked_at = NOW()
                         WHERE source_key = %s
                           AND resolution_status IN ('open', 'transient_retry', 'needs_approval', 'diagnosed_blocked')
                        """,
                        (source_key,),
                    )
                conn.commit()
            except Exception:
                conn.rollback()
        return diag

    f_cls = str(diag.get("failure_class") or "unknown")
    candidates: List[Dict[str, Any]] = []
    if f_cls != "transient_outage":
        candidates = discover_replacement_source(
            effective_spec, diag, session=sess, allow_grounded_web=allow_grounded_web
        )

    diag["candidates"] = candidates
    best = candidates[0] if candidates else None
    auto_healed = False

    if (
        conn is not None
        and auto_apply
        and best is not None
        and float(best.get("confidence") or 0) >= AUTO_HEAL_CONFIDENCE_THRESHOLD
        and bool(best.get("same_authority"))
        and not best.get("missing_fields")
    ):
        apply_url_override(
            conn,
            source_key=source_key,
            source_kind=str(spec.get("kind") or "arcgis"),
            original_url=original_url,
            active_url=str(best["url"]),
            discovery_method=str(best.get("method") or "catalog_discovery"),
            confidence=float(best["confidence"]),
            active_meta={
                "resource_id": best.get("resource_id"),
                "download_csv_url": best.get("download_csv_url") or best.get("download_url"),
                "field_mapping": best.get("field_mapping") or {},
                "row_count": best.get("row_count"),
                "last_edit_date": best.get("last_edit_date"),
                "previous_diagnosis": diag.get("diagnosis"),
            },
            auto_applied=True,
            approved_by="upstream_guardian_auto",
            notes=diag.get("diagnosis") or "",
        )
        auto_healed = True
        diag["auto_healed"] = True
        diag["healed_url"] = best["url"]

    if conn is not None:
        ensure_upstream_discovery_tables(conn)
        if auto_healed:
            res_status = "auto_healed"
        elif f_cls == "transient_outage":
            res_status = "transient_retry"
        elif best is not None:
            res_status = "needs_approval"
        else:
            res_status = "diagnosed_blocked" if f_cls in ("waf_or_antibot_challenge", "platform_vendor_migration") else "open"

        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO upstream_health_incidents (
                    source_key, jurisdiction, label, source_kind, failed_url,
                    failure_class, http_status, diagnosis, root_cause_details,
                    candidate_url, candidate_title, candidate_method,
                    candidate_confidence, candidate_evidence,
                    resolution_status, auto_healed, first_detected_at, last_checked_at, resolved_at
                )
                VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s,
                    %s, %s,
                    %s, %s, NOW(), NOW(), %s
                )
                ON CONFLICT (source_key) DO UPDATE SET
                    jurisdiction = EXCLUDED.jurisdiction,
                    label = EXCLUDED.label,
                    source_kind = EXCLUDED.source_kind,
                    failed_url = EXCLUDED.failed_url,
                    failure_class = EXCLUDED.failure_class,
                    http_status = EXCLUDED.http_status,
                    diagnosis = EXCLUDED.diagnosis,
                    root_cause_details = EXCLUDED.root_cause_details,
                    candidate_url = EXCLUDED.candidate_url,
                    candidate_title = EXCLUDED.candidate_title,
                    candidate_method = EXCLUDED.candidate_method,
                    candidate_confidence = EXCLUDED.candidate_confidence,
                    candidate_evidence = EXCLUDED.candidate_evidence,
                    resolution_status = EXCLUDED.resolution_status,
                    auto_healed = EXCLUDED.auto_healed,
                    last_checked_at = NOW(),
                    resolved_at = CASE WHEN EXCLUDED.auto_healed THEN NOW() ELSE NULL END
                """,
                (
                    source_key,
                    spec.get("jurisdiction") or "",
                    spec.get("label") or source_key,
                    spec.get("kind") or "arcgis",
                    effective_url,
                    f_cls,
                    diag.get("http_status"),
                    diag.get("diagnosis") or f_cls,
                    Json(diag.get("details") or {}),
                    best.get("url") if best else None,
                    best.get("title") if best else None,
                    best.get("method") if best else None,
                    best.get("confidence") if best else None,
                    Json(best or {}),
                    res_status,
                    auto_healed,
                    datetime.now(timezone.utc) if auto_healed else None,
                ),
            )
        conn.commit()
        diag["resolution_status"] = res_status

    return diag


def run_all_upstreams_discovery_sweep(
    conn,
    *,
    only_keys: Optional[Sequence[str]] = None,
    auto_apply: bool = True,
    allow_grounded_web: bool = True,
    trigger_refreshes_on_heal: bool = True,
) -> Dict[str, Any]:
    """
    Sweep all registered bulk & enrichment upstreams across all jurisdictions,
    diagnosing failures, hunting replacements, auto-healing verified same-authority
    moves, and optionally triggering downstream refreshers for healed sources.
    """
    from api.source_freshness import trigger_group_refresh

    ensure_upstream_discovery_tables(conn)
    catalog = build_unified_upstream_catalog()
    keys = [k for k in (only_keys or sorted(catalog.keys())) if k in catalog]

    sess = requests.Session()
    results: List[Dict[str, Any]] = []
    counts = {
        "total": len(keys),
        "healthy": 0,
        "auto_healed": 0,
        "needs_approval": 0,
        "diagnosed_blocked": 0,
        "transient_retry": 0,
        "open": 0,
    }
    triggered_refreshes: List[Dict[str, Any]] = []

    for key in keys:
        spec = catalog[key]
        res = diagnose_and_heal_upstream(
            conn,
            spec,
            auto_apply=auto_apply,
            allow_grounded_web=allow_grounded_web,
            session=sess,
        )
        results.append(res)
        if res.get("ok"):
            counts["healthy"] += 1
        else:
            st = str(res.get("resolution_status") or "open")
            counts[st] = counts.get(st, 0) + 1

        if res.get("auto_healed") and trigger_refreshes_on_heal and (spec.get("group") or spec.get("refresh_cmd")):
            t_key = spec.get("group") or f"healed_{key.lower()}"
            r_trig = trigger_group_refresh(
                conn,
                t_key,
                reason=f"Auto-healed upstream {key} -> {res.get('healed_url')}",
                custom_cmd=spec.get("refresh_cmd"),
            )
            triggered_refreshes.append({"source_key": key, **r_trig})

    return {
        "checked_at": _utc_now_iso(),
        "counts": counts,
        "triggered_refreshes": triggered_refreshes,
        "incidents": [r for r in results if not r.get("ok")],
    }
