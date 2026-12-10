"""
api/new_source_scout.py
=======================
Autonomous cross-jurisdiction open-data scout that proactively monitors official
government catalogs (ArcGIS Online/Hub orgs, Socrata Open Data portals, and
Data.gov CKAN) for *new* datasets that fill coverage gaps across They Own WHAT??
and propagates reusable discoveries to every jurisdiction that can benefit.

Design invariants (`AGENTS.md`):
  - Strictly official public-record endpoints (`.gov`, `.us`, ArcGIS Online orgs,
    official Socrata/CKAN portals, Data.gov). Never scrapes private sites or
    bypasses auth/WAF gates.
  - Every discovered candidate is live-verified over HTTP for machine-readable
    format, non-zero row count, and concrete join keys (`parcel_id`, `address`,
    `entity_name`, or `lat`/`lon`) before being persisted.
  - Cross-jurisdiction propagation:
      1. Inspects sample rows & schema for multi-state / nationwide coverage
         (`STATE`, `STUSPS`, `FIPS`) so a dataset discovered for one state
         automatically flags all 22 loaded jurisdictions it can enrich.
      2. Extracts reusable category/schema patterns from municipal discoveries
         and maps them to every peer jurisdiction with the same coverage gap.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse

import requests
from psycopg2.extras import Json, RealDictCursor

logger = logging.getLogger("new-source-scout")

HTTP_HEADERS = {
    "User-Agent": "TheyOwnWhatNewSourceScout/1.0 (+https://theyownwhat.net; public-open-data-discovery)",
    "Accept": "application/json, */*",
}

ALL_LOADED_JURISDICTIONS: Tuple[str, ...] = (
    "CT", "NYC", "NY", "MA", "FL", "IL", "OH", "MN", "NJ", "NC", "VA",
    "CO", "WI", "AR", "MT", "VT", "CA", "ATLANTA", "PHILADELPHIA",
    "BALTIMORE", "DETROIT", "DC",
)

STATE_CODE_TO_JUR: Dict[str, List[str]] = {
    "CT": ["CT"],
    "NY": ["NYC", "NY"],
    "MA": ["MA"],
    "FL": ["FL"],
    "IL": ["IL"],
    "OH": ["OH"],
    "MN": ["MN"],
    "NJ": ["NJ"],
    "NC": ["NC"],
    "VA": ["VA"],
    "CO": ["CO"],
    "WI": ["WI"],
    "AR": ["AR"],
    "MT": ["MT"],
    "VT": ["VT"],
    "CA": ["CA"],
    "GA": ["ATLANTA"],
    "PA": ["PHILADELPHIA"],
    "MD": ["BALTIMORE"],
    "MI": ["DETROIT"],
    "DC": ["DC"],
}

# Official Socrata domains per jurisdiction for proactive new-dataset scouting
JURISDICTION_SOCRATA_DOMAINS: Dict[str, List[str]] = {
    "CT": ["data.ct.gov", "data.hartford.gov"],
    "NYC": ["data.cityofnewyork.us"],
    "NY": ["data.ny.gov", "data.buffalony.gov"],
    "MA": ["data.cambridgema.gov", "data.somervillema.gov"],
    "FL": ["data.miamigov.com", "data.cityoforlando.net", "data.cityofgainesville.org"],
    "IL": ["data.cityofchicago.org", "datacatalog.cookcountyil.gov"],
    "OH": ["data.cincinnati-oh.gov"],
    "NJ": ["data.nj.gov"],
    "VA": ["data.norfolk.gov", "data.virginia.gov"],
    "CO": ["data.colorado.gov"],
    "VT": ["data.vermont.gov"],
    "CA": ["data.sfgov.org", "data.lacity.org", "data.lacounty.gov"],
    "BALTIMORE": ["data.baltimorecity.gov"],
    "DETROIT": ["data.detroitmi.gov"],
}

# Category search templates (used for both gap-filling & peer cross-pollination)
CATEGORY_SEARCH_SPECS: Dict[str, Dict[str, Any]] = {
    "code_violations": {
        "label": "Code Enforcement & Housing Violations",
        "queries": ["code enforcement violations", "housing violations", "building violations"],
        "title_must_match": re.compile(r"\b(violation|code\s*enforce|housing\s*inspect|blight|citation|abatement|condemn)\b", re.I),
        "title_exclude": re.compile(r"\b(traffic|parking|speed|camera|restaurant|food|health\s*inspect|covid|vaccine|crime|arrest|animal)\b", re.I),
    },
    "rental_licenses": {
        "label": "Rental Registry & Landlord Licensing",
        "queries": ["rental registry", "rental licenses", "landlord registration"],
        "title_must_match": re.compile(r"\b(rental\s*(?:licen|regist|permit|certif|properti)|landlord\s*regist|multifamily\s*licen)\b", re.I),
        "title_exclude": re.compile(r"\b(short[\s-]*term\s*vacation|airbnb\s*tax|bike|scooter|car\s*rental)\b", re.I),
    },
    "evictions": {
        "label": "Eviction Filings & Housing Court",
        "queries": ["eviction filings", "unlawful detainer", "housing court eviction"],
        "title_must_match": re.compile(r"\b(eviction|unlawful\s*detainer|summary\s*process|writ\s*of\s*restitution|marshal\s*eviction)\b", re.I),
        "title_exclude": re.compile(r"\b(policy|guide|brochure|fact\s*sheet|pdf)\b", re.I),
    },
    "tax_delinquency": {
        "label": "Property Tax Delinquency & Tax Liens",
        "queries": ["delinquent property tax", "tax liens", "tax sale parcels"],
        "title_must_match": re.compile(r"\b(tax\s*delinquen|delinquent\s*tax|tax\s*lien|tax\s*sale|foreclos)\b", re.I),
        "title_exclude": re.compile(r"\b(sales\s*tax|income\s*tax|cigarette|tobacco|motor\s*vehicle|personal\s*property)\b", re.I),
    },
    "corporate_registry": {
        "label": "Secretary of State Corporate / LLC Registry",
        "queries": ["business entities corporations LLC", "active corporations registry"],
        "title_must_match": re.compile(r"\b(business\s*entit|active\s*corp|corporations?|llc|registered\s*business|secretary\s*of\s*state)\b", re.I),
        "title_exclude": re.compile(r"\b(restaurant|liquor|cannabis|daycare|childcare|contractor|barber|salon|food)\b", re.I),
    },
    "subsidies": {
        "label": "Affordable Housing Subsidies & Inspections",
        "queries": ["HUD affordable housing LIHTC", "subsidized multifamily housing"],
        "title_must_match": re.compile(r"\b(affordable\s*hous|subsidiz|lihtc|section\s*8|hud|reac|public\s*housing|multifamily)\b", re.I),
        "title_exclude": re.compile(r"\b(shelter\s*bed|homeless\s*count|census\s*tract\s*summary)\b", re.I),
    },
}

_PARCEL_ID_COL_RE = re.compile(
    r"^(parcel_?id|parid|pin|pin_?nodash|bbl|ssl|blocklot|apn|ain|span|gis_?pin|map_?lot|account_?num|parcel_?num|tax_?id)$",
    re.I,
)
_ADDRESS_COL_RE = re.compile(
    r"(^address$|site_?addr|prop_?addr|street_?addr|situs|location|full_?addr|property_?address|mailing_?addr)",
    re.I,
)
_OWNER_COL_RE = re.compile(
    r"(owner|taxpayer|landlord|lessor|entity_?name|business_?name|corp_?name|applicant|licensee)",
    re.I,
)
_STATE_COL_RE = re.compile(r"^(state|state_?code|stusps|state_?abbr|std_?st|mailing_?state|prop_?state)$", re.I)
_LAT_COL_RE = re.compile(r"^(lat|latitude|y_?coord)$", re.I)
_LON_COL_RE = re.compile(r"^(lon|lng|longitude|x_?coord)$", re.I)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _ms_to_iso_date(ms: Any) -> Optional[str]:
    try:
        v = int(ms)
        if v <= 0:
            return None
        d = datetime.fromtimestamp(v / 1000.0, tz=timezone.utc).date()
        return d.isoformat() if 1990 <= d.year <= 2099 else None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Database Schema & Gap Matrix Computation
# ---------------------------------------------------------------------------

def ensure_new_source_scout_tables(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS discovered_source_opportunities (
                id                       SERIAL PRIMARY KEY,
                url                      TEXT NOT NULL UNIQUE,
                title                    TEXT NOT NULL,
                category                 TEXT NOT NULL,
                provider_type            TEXT NOT NULL,
                primary_jurisdiction     TEXT NOT NULL,
                applicable_jurisdictions TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
                is_nationwide            BOOLEAN NOT NULL DEFAULT FALSE,
                row_count                INTEGER,
                last_edit_date           TEXT,
                join_strategy            TEXT,
                detected_join_fields     JSONB NOT NULL DEFAULT '[]'::jsonb,
                sample_fields            JSONB NOT NULL DEFAULT '[]'::jsonb,
                impact_score             INTEGER NOT NULL DEFAULT 0,
                cross_jdx_note           TEXT,
                discovery_channel        TEXT,
                evidence                 JSONB NOT NULL DEFAULT '{}'::jsonb,
                status                   TEXT NOT NULL DEFAULT 'new',
                discovered_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                last_verified_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                reviewed_at              TIMESTAMPTZ
            );

            CREATE INDEX IF NOT EXISTS idx_discovered_sources_status_score
                ON discovered_source_opportunities (status, impact_score DESC, discovered_at DESC);
            """
        )
    conn.commit()


def compute_jurisdiction_coverage_gaps(conn) -> Dict[str, List[str]]:
    """
    Inspect live `<jur>_bbl_stats` and `data_source_status` to determine which
    enrichment categories are currently missing in each loaded jurisdiction.
    """
    gaps: Dict[str, List[str]] = {}
    stats_jurs = [j for j in ALL_LOADED_JURISDICTIONS if j != "CT"]

    with conn.cursor() as cur:
        # CT has Hartford code enforcement + statewide evictions + NHPD subsidies + live CT SOTS
        gaps["CT"] = ["rental_licenses", "tax_delinquency"]

        for jur in stats_jurs:
            tbl = f"{jur.lower()}_bbl_stats"
            cur.execute("SELECT to_regclass(%s)", (f"public.{tbl}",))
            if not cur.fetchone()[0]:
                continue
            cur.execute(
                f"""
                SELECT
                    COUNT(*) FILTER (WHERE COALESCE(violations_total, 0) > 0)::int,
                    COUNT(*) FILTER (WHERE COALESCE(evictions_total, 0) > 0)::int,
                    COUNT(*) FILTER (WHERE COALESCE(nhpd_subsidy, false))::int,
                    COUNT(*) FILTER (WHERE COALESCE(tax_delinquent, false))::int
                FROM {tbl}
                """
            )
            v, e, s, tx = cur.fetchone()
            missing: List[str] = []
            if v == 0:
                missing.append("code_violations")
            if e == 0:
                missing.append("evictions")
            if tx == 0:
                missing.append("tax_delinquency")
            if s == 0:
                missing.append("subsidies")
            gaps[jur] = missing

        # Check which states lack a live direct corporate registry bulk feed
        cur.execute(
            """
            SELECT UPPER(source_name), refresh_status
            FROM data_source_status
            WHERE source_name LIKE 'OC_US_%'
            """
        )
        live_corp_states = {
            r[0].replace("OC_US_", "")
            for r in cur.fetchall()
            if str(r[1] or "").lower() in ("success", "live")
        }
        # Always known live direct public feeds: CT, DC, PA, NY, CO, FL
        live_corp_states.update({"CT", "DC", "PA", "NY", "CO", "FL"})
        for st_code, j_list in STATE_CODE_TO_JUR.items():
            if st_code not in live_corp_states:
                for j in j_list:
                    gaps.setdefault(j, [])
                    if "corporate_registry" not in gaps[j]:
                        gaps[j].append("corporate_registry")

    return gaps


def _existing_known_urls(conn) -> Set[str]:
    """Collect URLs already registered or previously dismissed so we never duplicate alerts."""
    from api.upstream_discovery import build_unified_upstream_catalog

    known: Set[str] = set()
    for spec in build_unified_upstream_catalog().values():
        u = str(spec.get("url") or "").rstrip("/").lower()
        if u:
            known.add(u)
    try:
        with conn.cursor() as cur:
            for tbl, col in (
                ("upstream_url_overrides", "active_url"),
                ("discovered_source_opportunities", "url"),
            ):
                cur.execute("SELECT to_regclass(%s)", (f"public.{tbl}",))
                if cur.fetchone()[0]:
                    cur.execute(f"SELECT {col} FROM {tbl}")
                    for r in cur.fetchall():
                        if r[0]:
                            known.add(str(r[0]).rstrip("/").lower())
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
    return known


# ---------------------------------------------------------------------------
# Joinability & Cross-Jurisdiction Applicability Scorer
# ---------------------------------------------------------------------------

def analyze_joinability_and_cross_jdx(
    *,
    fields: Sequence[str],
    sample_rows: Sequence[Dict[str, Any]],
    category: str,
    primary_jur: str,
    row_count: Optional[int],
    coverage_gaps: Dict[str, List[str]],
    is_federal_portal: bool = False,
) -> Dict[str, Any]:
    """
    Inspect real schema columns and sample rows to determine:
      1. Concrete join strategy (`parcel_id_exact`, `address_exact`, `entity_name_exact`, `spatial_latlon`, or `none`)
      2. Whether this dataset spans multiple loaded jurisdictions (or nationwide)
      3. Which *other* jurisdictions have the same gap and can reuse this discovery pattern
      4. Composite `impact_score` (`0..100`)
    """
    parcel_cols = [f for f in fields if _PARCEL_ID_COL_RE.match(f)]
    addr_cols = [f for f in fields if _ADDRESS_COL_RE.search(f)]
    owner_cols = [f for f in fields if _OWNER_COL_RE.search(f)]
    state_cols = [f for f in fields if _STATE_COL_RE.match(f)]
    has_latlon = any(_LAT_COL_RE.match(f) for f in fields) and any(_LON_COL_RE.match(f) for f in fields)

    detected_join_fields = list(dict.fromkeys(parcel_cols[:3] + addr_cols[:3] + owner_cols[:2]))
    if parcel_cols:
        join_strategy = "parcel_id_exact"
        join_points = 35
    elif category == "corporate_registry" and owner_cols:
        join_strategy = "entity_name_exact"
        join_points = 34
    elif addr_cols:
        join_strategy = "address_exact"
        join_points = 26
    elif owner_cols:
        join_strategy = "entity_name_exact"
        join_points = 22
    elif has_latlon:
        join_strategy = "spatial_latlon"
        join_points = 16
    else:
        join_strategy = "none"
        join_points = 0

    # Detect multi-state / nationwide coverage from sample rows or federal portal origin
    observed_states: Set[str] = set()
    for row in sample_rows:
        if not isinstance(row, dict):
            continue
        for scol in state_cols:
            val = str(row.get(scol) or "").strip().upper()
            if val in STATE_CODE_TO_JUR:
                observed_states.add(val)

    applicable_jurs: List[str] = []
    is_nationwide = False
    if is_federal_portal or len(observed_states) >= 3:
        is_nationwide = True
        applicable_jurs = list(ALL_LOADED_JURISDICTIONS)
    elif len(observed_states) >= 2:
        for st in sorted(observed_states):
            for j in STATE_CODE_TO_JUR.get(st, []):
                if j not in applicable_jurs:
                    applicable_jurs.append(j)
    else:
        applicable_jurs = [primary_jur] if primary_jur else []

    # Cross-jurisdiction gap & peer-pattern impact analysis
    jurs_missing_cat = [j for j, missing in coverage_gaps.items() if category in missing]
    direct_gap_fills = [j for j in applicable_jurs if j in jurs_missing_cat]
    peer_jurs_with_same_gap = [j for j in jurs_missing_cat if j not in applicable_jurs]

    score = join_points
    if direct_gap_fills:
        score += 25
    if is_nationwide:
        score += 25
    elif len(applicable_jurs) > 1:
        score += 15
    if row_count is not None:
        if row_count >= 10000:
            score += 15
        elif row_count >= 1000:
            score += 10
        elif row_count >= 100:
            score += 5
    elif sample_rows:
        score += 5

    notes: List[str] = []
    if is_nationwide:
        notes.append(
            f"Nationwide / multi-state dataset benefiting all {len(applicable_jurs)} loaded jurisdictions "
            f"(directly fills `{category}` gap in {len(direct_gap_fills)} jurisdictions: {', '.join(direct_gap_fills[:8])})."
        )
    elif direct_gap_fills:
        notes.append(f"Directly fills `{category}` coverage gap in {', '.join(direct_gap_fills)}.")
    else:
        notes.append(f"Expands `{category}` coverage in {primary_jur}.")

    if peer_jurs_with_same_gap:
        notes.append(
            f"Reusable `{join_strategy}` pattern can cross-pollinate to {len(peer_jurs_with_same_gap)} peer "
            f"jurisdictions missing `{category}` ({', '.join(peer_jurs_with_same_gap[:8])})."
        )

    return {
        "join_strategy": join_strategy,
        "detected_join_fields": detected_join_fields,
        "applicable_jurisdictions": applicable_jurs,
        "is_nationwide": is_nationwide,
        "direct_gap_fills": direct_gap_fills,
        "peer_jurs_with_same_gap": peer_jurs_with_same_gap,
        "impact_score": min(100, int(score)),
        "cross_jdx_note": " ".join(notes),
    }


# ---------------------------------------------------------------------------
# Live Candidate Verifiers & 3 Scouting Channels
# ---------------------------------------------------------------------------

def _verify_arcgis_opportunity(
    sess: requests.Session,
    service_url: str,
    title: str,
    category: str,
    primary_jur: str,
    coverage_gaps: Dict[str, List[str]],
    channel: str,
    is_federal_portal: bool = False,
) -> Optional[Dict[str, Any]]:
    layer_url = service_url.rstrip("/")
    if not re.search(r"/(FeatureServer|MapServer)/\d+$", layer_url, re.I):
        layer_url = f"{layer_url}/0"
    try:
        r = sess.get(f"{layer_url}?f=json", headers=HTTP_HEADERS, timeout=10, verify=False)
        if r.status_code != 200:
            return None
        meta = r.json()
        if "error" in meta:
            return None
        fields = [str(f.get("name")) for f in (meta.get("fields") or []) if isinstance(f, dict) and f.get("name")]
        if not fields:
            return None

        rc = sess.get(
            f"{layer_url}/query",
            params={"where": "1=1", "returnCountOnly": "true", "f": "json"},
            headers=HTTP_HEADERS,
            timeout=10,
            verify=False,
        )
        cnt = rc.json().get("count") if rc.status_code == 200 else None
        if cnt is not None and int(cnt) < 100:
            return None

        rs = sess.get(
            f"{layer_url}/query",
            params={"where": "1=1", "outFields": "*", "resultRecordCount": 5, "returnGeometry": "false", "f": "json"},
            headers=HTTP_HEADERS,
            timeout=10,
            verify=False,
        )
        sample_rows = [
            f.get("attributes") or {}
            for f in (rs.json().get("features") or [])
            if isinstance(f, dict)
        ] if rs.status_code == 200 else []

        analysis = analyze_joinability_and_cross_jdx(
            fields=fields,
            sample_rows=sample_rows,
            category=category,
            primary_jur=primary_jur,
            row_count=int(cnt) if cnt is not None else None,
            coverage_gaps=coverage_gaps,
            is_federal_portal=is_federal_portal,
        )
        if analysis["join_strategy"] == "none":
            return None

        ei = meta.get("editingInfo") or {}
        ms = ei.get("dataLastEditDate") or ei.get("lastEditDate")
        return {
            "url": layer_url,
            "title": title or str(meta.get("name") or layer_url),
            "category": category,
            "provider_type": "arcgis",
            "primary_jurisdiction": primary_jur,
            "row_count": int(cnt) if cnt is not None else None,
            "last_edit_date": _ms_to_iso_date(ms),
            "sample_fields": fields[:20],
            "discovery_channel": channel,
            "evidence": {"layer_name": meta.get("name"), "sample_count": len(sample_rows)},
            **analysis,
        }
    except Exception:
        return None


def _scout_agency_arcgis_orgs(
    sess: requests.Session,
    coverage_gaps: Dict[str, List[str]],
    known_urls: Set[str],
    *,
    max_orgs: int = 8,
) -> List[Dict[str, Any]]:
    """
    Channel A: Mine the official ArcGIS Online organizations (`orgid:...`) that we
    ALREADY trust for parcel rolls to see if those same agencies published new
    code-enforcement, rental-license, tax-delinquency, or eviction FeatureServers.
    """
    from api.source_freshness import SOURCE_UPSTREAMS

    org_by_jur: Dict[str, Tuple[str, str]] = {}
    for spec in SOURCE_UPSTREAMS.values():
        jur = str(spec.get("jurisdiction") or "").upper()
        u = str(spec.get("layer_url") or "")
        p = urlparse(u)
        if re.match(r"^services\d*\.arcgis\.com$", (p.hostname or ""), re.I):
            segs = [s for s in (p.path or "").split("/") if s]
            if segs and jur and jur not in org_by_jur and coverage_gaps.get(jur):
                org_by_jur[jur] = (segs[0], spec.get("label") or jur)

    found: List[Dict[str, Any]] = []
    for jur, (org_id, _label) in list(org_by_jur.items())[:max_orgs]:
        missing_cats = [c for c in coverage_gaps.get(jur, []) if c in CATEGORY_SEARCH_SPECS][:2]
        for cat in missing_cats:
            cspec = CATEGORY_SEARCH_SPECS[cat]
            q_terms = cspec["queries"][0]
            try:
                r = sess.get(
                    "https://www.arcgis.com/sharing/rest/search",
                    params={
                        "q": f'orgid:{org_id} AND type:"Feature Service" AND ({q_terms})',
                        "num": 5,
                        "sortField": "modified",
                        "sortOrder": "desc",
                        "f": "json",
                    },
                    headers=HTTP_HEADERS,
                    timeout=10,
                )
                if r.status_code != 200:
                    continue
                results = r.json().get("results") or []
            except Exception:
                continue

            for item in results:
                title = str(item.get("title") or "")
                svc_url = str(item.get("url") or "").rstrip("/")
                if not svc_url or not cspec["title_must_match"].search(title):
                    continue
                if cspec["title_exclude"].search(title):
                    continue
                norm_check = (f"{svc_url}/0" if not re.search(r"/\d+$", svc_url) else svc_url).lower()
                if norm_check in known_urls or svc_url.lower() in known_urls:
                    continue
                verified = _verify_arcgis_opportunity(
                    sess, svc_url, title, cat, jur, coverage_gaps, "agency_arcgis_org_scout"
                )
                if verified:
                    known_urls.add(verified["url"].lower())
                    found.append(verified)
    return found


def _scout_socrata_portals(
    sess: requests.Session,
    coverage_gaps: Dict[str, List[str]],
    known_urls: Set[str],
    *,
    max_portals: int = 8,
) -> List[Dict[str, Any]]:
    """
    Channel B: Query official municipal/state Socrata catalogs (`api.us.socrata.com/api/catalog/v1`)
    for gap categories in jurisdictions that host Socrata open-data portals.
    """
    found: List[Dict[str, Any]] = []
    portal_pairs: List[Tuple[str, str]] = []
    for jur, domains in JURISDICTION_SOCRATA_DOMAINS.items():
        if coverage_gaps.get(jur):
            for dom in domains:
                portal_pairs.append((jur, dom))

    for jur, dom in portal_pairs[:max_portals]:
        missing_cats = [c for c in coverage_gaps.get(jur, []) if c in CATEGORY_SEARCH_SPECS][:2]
        for cat in missing_cats:
            cspec = CATEGORY_SEARCH_SPECS[cat]
            try:
                r = sess.get(
                    "https://api.us.socrata.com/api/catalog/v1",
                    params={"domains": dom, "q": cspec["queries"][0], "only": "datasets", "limit": 6},
                    headers=HTTP_HEADERS,
                    timeout=10,
                )
                if r.status_code != 200:
                    continue
                results = r.json().get("results") or []
            except Exception:
                continue

            for item in results:
                res = item.get("resource") or {}
                rid = str(res.get("id") or "").lower()
                title = str(res.get("name") or "")
                if not re.match(r"^[a-z0-9]{4}-[a-z0-9]{4}$", rid):
                    continue
                if not cspec["title_must_match"].search(title) or cspec["title_exclude"].search(title):
                    continue
                meta_url = f"https://{dom}/api/views/{rid}.json"
                if meta_url.lower() in known_urls:
                    continue
                try:
                    vr = sess.get(meta_url, headers=HTTP_HEADERS, timeout=10)
                    if vr.status_code != 200:
                        continue
                    vjson = vr.json()
                    cols = [
                        str(c.get("fieldName") or c.get("name"))
                        for c in (vjson.get("columns") or [])
                        if isinstance(c, dict) and (c.get("fieldName") or c.get("name"))
                    ]
                    if not cols:
                        continue
                    # Pull 5 sample rows to verify live non-empty join fields & multi-state scope
                    sr = sess.get(f"https://{dom}/resource/{rid}.json?$limit=5", headers=HTTP_HEADERS, timeout=10)
                    sample_rows = sr.json() if sr.status_code == 200 and isinstance(sr.json(), list) else []
                    if not sample_rows:
                        continue
                    analysis = analyze_joinability_and_cross_jdx(
                        fields=cols,
                        sample_rows=sample_rows,
                        category=cat,
                        primary_jur=jur,
                        row_count=None,
                        coverage_gaps=coverage_gaps,
                    )
                    if analysis["join_strategy"] == "none":
                        continue
                    sec = vjson.get("rowsUpdatedAt") or vjson.get("viewLastModified")
                    edit_date = _ms_to_iso_date(int(sec) * 1000) if isinstance(sec, (int, float)) and sec > 100_000_000 else None
                    known_urls.add(meta_url.lower())
                    found.append({
                        "url": meta_url,
                        "title": title,
                        "category": cat,
                        "provider_type": "socrata",
                        "primary_jurisdiction": jur,
                        "row_count": None,
                        "last_edit_date": edit_date,
                        "sample_fields": cols[:20],
                        "discovery_channel": "socrata_portal_gap_scout",
                        "evidence": {
                            "domain": dom,
                            "resource_id": rid,
                            "download_csv_url": f"https://{dom}/api/views/{rid}/rows.csv?accessType=DOWNLOAD",
                        },
                        **analysis,
                    })
                except Exception:
                    continue
    return found


def _scout_federal_nationwide_catalogs(
    sess: requests.Session,
    coverage_gaps: Dict[str, List[str]],
    known_urls: Set[str],
) -> List[Dict[str, Any]]:
    """
    Channel C: Scout federal HUD / Data.gov ArcGIS & CKAN catalogs for nationwide
    datasets that can enrich ALL 22 jurisdictions simultaneously (subsidies, REAC,
    lead hazards, evictions, multifamily housing).
    """
    found: List[Dict[str, Any]] = []
    # HUD's official ArcGIS Online orgId (`VTyQ9soqVukalItT`)
    hud_org_id = "VTyQ9soqVukalItT"
    try:
        r = sess.get(
            "https://www.arcgis.com/sharing/rest/search",
            params={
                "q": f'orgid:{hud_org_id} AND type:"Feature Service" AND (multifamily OR housing OR inspection OR subsidy OR LIHTC OR REAC)',
                "num": 8,
                "sortField": "modified",
                "sortOrder": "desc",
                "f": "json",
            },
            headers=HTTP_HEADERS,
            timeout=10,
        )
        if r.status_code == 200:
            for item in (r.json().get("results") or []):
                title = str(item.get("title") or "")
                svc_url = str(item.get("url") or "").rstrip("/")
                if not svc_url:
                    continue
                norm_check = (f"{svc_url}/0" if not re.search(r"/\d+$", svc_url) else svc_url).lower()
                if norm_check in known_urls or svc_url.lower() in known_urls:
                    continue
                verified = _verify_arcgis_opportunity(
                    sess,
                    svc_url,
                    title,
                    "subsidies",
                    "ALL",
                    coverage_gaps,
                    "federal_hud_arcgis_scout",
                    is_federal_portal=True,
                )
                if verified:
                    known_urls.add(verified["url"].lower())
                    found.append(verified)
    except Exception:
        pass
    return found


def run_cross_jurisdiction_source_scout(
    conn,
    *,
    max_orgs: int = 8,
    max_portals: int = 8,
    min_impact_score: int = 55,
) -> Dict[str, Any]:
    """
    Execute all 3 scouting channels, persist newly discovered verified sources into
    `discovered_source_opportunities`, and return a structured summary.
    """
    ensure_new_source_scout_tables(conn)
    coverage_gaps = compute_jurisdiction_coverage_gaps(conn)
    known_urls = _existing_known_urls(conn)
    sess = requests.Session()

    discovered: List[Dict[str, Any]] = []
    discovered.extend(_scout_agency_arcgis_orgs(sess, coverage_gaps, known_urls, max_orgs=max_orgs))
    discovered.extend(_scout_socrata_portals(sess, coverage_gaps, known_urls, max_portals=max_portals))
    discovered.extend(_scout_federal_nationwide_catalogs(sess, coverage_gaps, known_urls))

    persisted = 0
    high_impact = 0
    for item in discovered:
        if int(item.get("impact_score") or 0) < min_impact_score:
            continue
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO discovered_source_opportunities (
                    url, title, category, provider_type, primary_jurisdiction,
                    applicable_jurisdictions, is_nationwide, row_count, last_edit_date,
                    join_strategy, detected_join_fields, sample_fields,
                    impact_score, cross_jdx_note, discovery_channel, evidence,
                    status, discovered_at, last_verified_at
                )
                VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s, %s,
                    'new', NOW(), NOW()
                )
                ON CONFLICT (url) DO UPDATE SET
                    row_count = COALESCE(EXCLUDED.row_count, discovered_source_opportunities.row_count),
                    last_edit_date = COALESCE(EXCLUDED.last_edit_date, discovered_source_opportunities.last_edit_date),
                    applicable_jurisdictions = EXCLUDED.applicable_jurisdictions,
                    impact_score = GREATEST(discovered_source_opportunities.impact_score, EXCLUDED.impact_score),
                    cross_jdx_note = EXCLUDED.cross_jdx_note,
                    last_verified_at = NOW()
                """,
                (
                    item["url"],
                    item["title"],
                    item["category"],
                    item["provider_type"],
                    item["primary_jurisdiction"],
                    item.get("applicable_jurisdictions") or [],
                    bool(item.get("is_nationwide")),
                    item.get("row_count"),
                    item.get("last_edit_date"),
                    item.get("join_strategy"),
                    Json(item.get("detected_join_fields") or []),
                    Json(item.get("sample_fields") or []),
                    int(item.get("impact_score") or 0),
                    item.get("cross_jdx_note") or "",
                    item.get("discovery_channel") or "",
                    Json(item.get("evidence") or {}),
                ),
            )
            persisted += 1
            if int(item.get("impact_score") or 0) >= 75:
                high_impact += 1
    conn.commit()

    return {
        "scouted_at": _utc_now_iso(),
        "jurisdictions_with_gaps": sum(1 for v in coverage_gaps.values() if v),
        "candidates_verified": len(discovered),
        "opportunities_persisted": persisted,
        "high_impact_count": high_impact,
        "top_discoveries": [
            {
                "title": d["title"],
                "category": d["category"],
                "primary_jurisdiction": d["primary_jurisdiction"],
                "is_nationwide": d["is_nationwide"],
                "impact_score": d["impact_score"],
                "join_strategy": d["join_strategy"],
                "url": d["url"],
                "cross_jdx_note": d["cross_jdx_note"],
            }
            for d in sorted(discovered, key=lambda x: x["impact_score"], reverse=True)[:10]
        ],
    }
