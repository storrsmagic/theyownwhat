"""
api/dossier_service.py
======================
Unified, source-disciplined Investigative Dossier resolver, formatter, and exporter
across Connecticut (`ct`) and all multi-state/municipal explorers (`ny`, `ma`, `fl`,
`il`, `oh`, `nc`, `mn`, `philadelphia`, `baltimore`, `detroit`, `dc`, `nj`, `co`,
`va`, `wi`, `ar`, `mt`, `vt`, `ca`).

Combines:
  1. Pre-assembled grounded external briefings (`ai_reports` & `network_web_enrichment`)
     with resilient matching across CT rebuild ID shifts and unified city-to-state aliases.
  2. Live deterministic PostgreSQL public-record ledgers (properties, units, assessed values,
     shell LLC rosters, Phoenix dissolved predecessor LLCs, SEC 10-K Exhibit 21 REIT parents,
     evictions, code violations, habitability taxonomy, HUD/NHPD subsidies & REAC scores,
     and business-only tax delinquencies).
  3. Clean export renderers for Markdown (`.md`), Word-compatible Memo (`.doc`), and
     standalone print/PDF legal briefing (`.html`).
"""

from __future__ import annotations

import datetime as dt
import html
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from psycopg2.extras import RealDictCursor

logger = logging.getLogger("dossier-service")

JURISDICTION_LABELS: Dict[str, str] = {
    "ct": "Connecticut",
    "ny": "New York",
    "nyc": "New York City",
    "ma": "Massachusetts",
    "boston": "Boston / Massachusetts",
    "fl": "Florida",
    "miami": "Miami-Dade / Florida",
    "il": "Illinois (Chicagoland)",
    "chicago": "Chicago / Cook County",
    "mn": "Minnesota",
    "minneapolis": "Minneapolis / Twin Cities",
    "oh": "Ohio",
    "nc": "North Carolina",
    "philadelphia": "Philadelphia, PA",
    "baltimore": "Baltimore, MD",
    "detroit": "Detroit, MI",
    "dc": "Washington, D.C.",
    "nj": "New Jersey",
    "co": "Colorado",
    "va": "Virginia",
    "wi": "Wisconsin",
    "ar": "Arkansas",
    "mt": "Montana",
    "vt": "Vermont",
    "ca": "California (LA & SF)",
    "atlanta": "Metro Atlanta, GA",
}

CANONICAL_ROUTE_PATH: Dict[str, str] = {
    "ct": "/ct",
    "ny": "/ny",
    "nyc": "/ny",
    "ma": "/ma",
    "boston": "/ma",
    "fl": "/fl",
    "miami": "/fl",
    "il": "/il",
    "chicago": "/il",
    "mn": "/mn",
    "minneapolis": "/mn",
    "oh": "/oh",
    "nc": "/nc",
    "philadelphia": "/philadelphia",
    "pa": "/philadelphia",
    "baltimore": "/baltimore",
    "md": "/baltimore",
    "detroit": "/detroit",
    "mi": "/detroit",
    "dc": "/dc",
    "nj": "/nj",
    "co": "/co",
    "va": "/va",
    "wi": "/wi",
    "ar": "/ar",
    "mt": "/mt",
    "vt": "/vt",
    "ca": "/ca",
    "atlanta": "/atlanta",
    "ga": "/atlanta",
}

JURISDICTION_ALIASES: Dict[str, List[str]] = {
    "ny": ["ny", "nyc"],
    "nyc": ["nyc", "ny"],
    "ma": ["ma", "boston"],
    "boston": ["boston", "ma"],
    "fl": ["fl", "miami"],
    "miami": ["miami", "fl"],
    "il": ["il", "chicago"],
    "chicago": ["chicago", "il"],
    "mn": ["mn", "minneapolis"],
    "minneapolis": ["minneapolis", "mn"],
    "pa": ["philadelphia"],
    "md": ["baltimore"],
    "mi": ["detroit"],
}

TYPOLOGY_LABELS: Dict[str, str] = {
    "institutional_sfr_reit": "Institutional SFR / REIT",
    "corporate_multifamily": "Corporate Multifamily Operator",
    "regional_operator": "Regional Portfolio Operator",
    "out_of_state_investor": "Out-of-State Investor",
    "nonprofit_cdc_housing": "Nonprofit / CDC Housing",
    "public_housing_authority": "Public Housing Authority",
    "hoa_condo_coop": "HOA / Condo / Co-op",
    "commercial_or_industrial": "Commercial / Industrial",
    "government_or_utility": "Government / Utility",
    "local_small_owner": "Local Small Portfolio Owner",
}

HABITABILITY_LABELS: Dict[str, str] = {
    "heat_hot_water": "Heat & Hot Water",
    "mold_moisture_leaks": "Mold, Moisture & Leaks",
    "pests_rodents_vermin": "Pests, Rodents & Vermin",
    "lead_paint_hazards": "Lead Paint Hazards",
    "fire_egress_safety": "Fire & Egress Safety",
    "structural_roof_exterior": "Structural, Roof & Exterior",
    "plumbing_sewage": "Plumbing & Sewage",
    "electrical_gas": "Electrical & Gas",
    "unlicensed_illegal_occupancy": "Unlicensed / Illegal Occupancy",
    "trash_sanitation": "Trash & Sanitation",
    "administrative_or_other": "Administrative / Other",
}


def sanitize_dossier_markdown(md: Optional[str]) -> str:
    """Fix malformed double-protocol URLs and normalize section headings for clean rendering."""
    if not md:
        return ""
    text = str(md).strip()
    # Fix LLM double-protocol typos like https://https://www.example.com
    text = re.sub(r"https?://(https?://)", r"\1", text, flags=re.IGNORECASE)
    # Remove any truncated dangling markdown link at very end of string
    text = re.sub(r"\[[^\]]*\]\([^)\s]*$", "", text).strip()
    # Normalize top-level # / ## headings inside embedded briefings to ### so section cards split cleanly
    lines_out: List[str] = []
    for line in text.splitlines():
        m = re.match(r"^(#{1,2})\s+(.+?)\s*$", line)
        if m:
            lines_out.append(f"### {m.group(2)}")
        else:
            lines_out.append(line)
    return "\n".join(lines_out).strip()


def _clean_url(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    u = str(url).strip()
    u = re.sub(r"^https?://(https?://)", r"\1", u, flags=re.IGNORECASE)
    if u.startswith("http://") or u.startswith("https://"):
        return u
    return None


def _fmt_int(val: Any) -> str:
    try:
        n = int(float(val))
        return f"{n:,}"
    except (TypeError, ValueError):
        return "—"


def _fmt_money(val: Any) -> str:
    try:
        n = float(val)
        if n <= 0:
            return "—"
        return f"${n:,.0f}"
    except (TypeError, ValueError):
        return "—"


def _md_cell(val: Any) -> str:
    s = str(val if val is not None else "—").strip() or "—"
    return s.replace("|", "\\|").replace("\n", " ")


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "dossier").lower()).strip("-")
    return slug[:64] or "investigative-dossier"


def ensure_dossier_refresh_queue_table(conn) -> None:
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS dossier_refresh_queue (
                    jurisdiction       TEXT NOT NULL,
                    network_key        TEXT NOT NULL,
                    display_name       TEXT,
                    reason             TEXT NOT NULL,
                    drift_pct          NUMERIC(6,2),
                    live_prop_count    INTEGER,
                    cached_prop_count  INTEGER,
                    dead_citations     JSONB NOT NULL DEFAULT '[]'::jsonb,
                    status             TEXT NOT NULL DEFAULT 'pending',
                    priority           INTEGER NOT NULL DEFAULT 50,
                    queued_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    refreshed_at       TIMESTAMPTZ,
                    last_error         TEXT,
                    PRIMARY KEY (jurisdiction, network_key)
                );
                CREATE INDEX IF NOT EXISTS idx_dossier_refresh_queue_pending
                    ON dossier_refresh_queue (status, priority DESC, queued_at ASC);
                """
            )
        conn.commit()
    except Exception as exc:
        logger.debug("dossier_refresh_queue init warning: %s", exc)
        try:
            conn.rollback()
        except Exception:
            pass


def compute_and_queue_dossier_freshness(
    conn,
    *,
    jurisdiction: str,
    network_key: str,
    display_name: str,
    live_prop_count: int,
    report_row: Optional[Dict[str, Any]],
    web_row: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Compare live PostgreSQL portfolio counts & jurisdiction data vintage against
    the snapshot recorded when the grounded dossier narrative was indexed.
    Automatically queues drifted or aging dossiers (`>= 15%` portfolio drift or
    `> 45` days old) into `dossier_refresh_queue` for the nightly guardian.
    """
    jur_upper = (jurisdiction or "").strip().upper()
    web_row = web_row or {}
    report_row = report_row or {}

    # 1. Extract snapshot building count & indexing date
    snap_count: Optional[int] = None
    if web_row.get("building_count") is not None:
        try:
            snap_count = int(web_row["building_count"])
        except (TypeError, ValueError):
            snap_count = None

    if snap_count is None and isinstance(report_row.get("sources"), dict):
        istats = report_row["sources"].get("internal_stats") or {}
        if isinstance(istats, dict):
            raw_sc = istats.get("property_count") or istats.get("building_count")
            try:
                snap_count = int(raw_sc) if raw_sc is not None else None
            except (TypeError, ValueError):
                snap_count = None

    indexed_date: Optional[dt.date] = None
    if report_row.get("report_date"):
        rd = report_row["report_date"]
        if isinstance(rd, dt.date):
            indexed_date = rd if not isinstance(rd, dt.datetime) else rd.date()
        else:
            try:
                indexed_date = dt.date.fromisoformat(str(rd)[:10])
            except ValueError:
                pass
    elif web_row.get("updated_at"):
        ua = web_row["updated_at"]
        if isinstance(ua, dt.datetime):
            indexed_date = ua.date()
        else:
            try:
                indexed_date = dt.date.fromisoformat(str(ua)[:10])
            except ValueError:
                pass

    age_days: Optional[int] = (dt.date.today() - indexed_date).days if indexed_date else None
    drift_pct: Optional[float] = None
    if snap_count and snap_count > 0 and live_prop_count > 0:
        drift_pct = round(abs(live_prop_count - snap_count) * 100.0 / max(snap_count, 1), 1)

    # 2. Check jurisdiction roll vintage & any self-healed upstream overrides
    roll_vintage: Optional[str] = None
    roll_refreshed_at: Optional[str] = None
    active_healed_feeds = 0
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT external_last_updated, last_refreshed_at
                FROM data_source_status
                WHERE UPPER(source_name) = %s
                LIMIT 1
                """,
                (jur_upper,),
            )
            ds = cur.fetchone()
            if ds:
                if ds.get("external_last_updated"):
                    roll_vintage = str(ds["external_last_updated"])[:10]
                if ds.get("last_refreshed_at"):
                    roll_refreshed_at = str(ds["last_refreshed_at"])[:10]

            cur.execute("SELECT to_regclass('upstream_url_overrides') AS t")
            if (cur.fetchone() or {}).get("t"):
                cur.execute("SELECT COUNT(*)::int AS n FROM upstream_url_overrides")
                active_healed_feeds = int((cur.fetchone() or {}).get("n") or 0)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass

    reasons: List[str] = []
    if drift_pct is not None and drift_pct >= 15.0 and abs(live_prop_count - (snap_count or 0)) >= 2:
        reasons.append(f"portfolio_drift({snap_count}->{live_prop_count}, {drift_pct}%)")
    if age_days is not None and age_days > 45:
        reasons.append(f"briefing_age({age_days}d)")

    needs_refresh = bool(reasons) and bool(report_row or web_row.get("dossier_markdown"))
    if needs_refresh:
        ensure_dossier_refresh_queue_table(conn)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO dossier_refresh_queue (
                        jurisdiction, network_key, display_name, reason, drift_pct,
                        live_prop_count, cached_prop_count, status, priority, queued_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending', 85, NOW())
                    ON CONFLICT (jurisdiction, network_key) DO UPDATE SET
                        display_name = EXCLUDED.display_name,
                        reason = EXCLUDED.reason,
                        drift_pct = EXCLUDED.drift_pct,
                        live_prop_count = EXCLUDED.live_prop_count,
                        cached_prop_count = EXCLUDED.cached_prop_count,
                        status = CASE
                            WHEN dossier_refresh_queue.status = 'completed'
                                 AND dossier_refresh_queue.refreshed_at > NOW() - INTERVAL '24 hours'
                            THEN 'completed'
                            ELSE 'pending'
                        END,
                        priority = GREATEST(dossier_refresh_queue.priority, 85)
                    """,
                    (
                        jurisdiction.lower(),
                        str(network_key),
                        display_name,
                        "; ".join(reasons),
                        drift_pct,
                        live_prop_count,
                        snap_count,
                    ),
                )
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass

    note_parts = [
        f"All parcel counts ({live_prop_count:,}), entity rosters, code violations, evictions, and subsidies are queried live from PostgreSQL"
        + (f" (jurisdiction roll vintage {roll_vintage})" if roll_vintage else "")
        + "."
    ]
    if indexed_date:
        note_parts.append(f"External narrative briefing indexed {indexed_date.isoformat()}.")
    if needs_refresh and snap_count:
        note_parts.append(
            f"Portfolio changed from {snap_count:,} to {live_prop_count:,} properties since narrative indexing; queued for automated background re-indexing."
        )

    return {
        "ledger_always_live": True,
        "jurisdiction_roll_vintage": roll_vintage,
        "jurisdiction_last_refreshed_at": roll_refreshed_at,
        "briefing_indexed_date": indexed_date.isoformat() if indexed_date else None,
        "briefing_age_days": age_days,
        "snapshot_property_count": snap_count,
        "live_property_count": live_prop_count,
        "portfolio_drift_pct": drift_pct,
        "needs_briefing_refresh": needs_refresh,
        "refresh_reasons": reasons,
        "active_self_healed_upstreams": active_healed_feeds,
        "note": " ".join(note_parts),
    }


def lookup_ct_web_enrichment(
    cur,
    network_ids: List[str],
    candidate_names: List[str],
) -> Dict[str, Any]:
    """Resiliently resolve CT `network_web_enrichment` by `network_key` OR `display_name` / `parent_brand`."""
    nids = [str(n).strip() for n in (network_ids or []) if str(n).strip()]
    names_upper = [
        str(nm).strip().upper()
        for nm in (candidate_names or [])
        if nm and len(str(nm).strip()) >= 3
    ]
    names_upper = list(dict.fromkeys(names_upper))
    if not nids and not names_upper:
        return {}
    try:
        cur.execute(
            """
            SELECT *
            FROM network_web_enrichment
            WHERE jurisdiction = 'ct'
              AND confident = TRUE
              AND (
                  (%s::text[] <> '{}'::text[] AND network_key = ANY(%s))
                  OR (%s::text[] <> '{}'::text[] AND UPPER(TRIM(display_name)) = ANY(%s))
                  OR (%s::text[] <> '{}'::text[] AND UPPER(TRIM(COALESCE(parent_brand, ''))) = ANY(%s))
              )
            ORDER BY
                CASE WHEN (%s::text[] <> '{}'::text[] AND network_key = ANY(%s)) THEN 0 ELSE 1 END,
                building_count DESC NULLS LAST,
                updated_at DESC NULLS LAST
            LIMIT 1
            """,
            (nids, nids, names_upper, names_upper, names_upper, names_upper, nids, nids),
        )
        row = cur.fetchone()
        return dict(row) if row else {}
    except Exception as exc:
        logger.debug("CT web enrichment lookup warning: %s", exc)
        return {}


def check_has_grounded_dossier(
    cur,
    jurisdiction: str,
    network_key: str,
    candidate_names: Optional[List[str]] = None,
) -> bool:
    """Fast check for whether a pre-assembled grounded briefing exists for a network."""
    jur = (jurisdiction or "").strip().lower()
    nkey = str(network_key or "").strip()
    aliases = JURISDICTION_ALIASES.get(jur, [jur])
    entity_keys = [f"{a}:{nkey}" for a in aliases if nkey]
    names_upper = [
        str(nm).strip().upper()
        for nm in (candidate_names or [])
        if nm and len(str(nm).strip()) >= 4
    ]
    try:
        if entity_keys:
            cur.execute(
                "SELECT 1 FROM ai_reports WHERE entity = ANY(%s) LIMIT 1",
                (entity_keys,),
            )
            if cur.fetchone():
                return True
        if jur == "ct" and (nkey or names_upper):
            w = lookup_ct_web_enrichment(cur, [nkey] if nkey else [], names_upper)
            if w:
                if w.get("dossier_markdown"):
                    return True
                old_key = w.get("network_key")
                if old_key:
                    cur.execute(
                        "SELECT 1 FROM ai_reports WHERE entity = %s LIMIT 1",
                        (f"ct:{old_key}",),
                    )
                    if cur.fetchone():
                        return True
        if aliases and (nkey or names_upper):
            cur.execute(
                """
                SELECT network_key, dossier_markdown, confident, parent_brand
                FROM network_web_enrichment
                WHERE jurisdiction = ANY(%s)
                  AND (
                      (%s <> '' AND network_key = %s)
                      OR (%s::text[] <> '{}'::text[] AND UPPER(TRIM(display_name)) = ANY(%s))
                  )
                ORDER BY CASE WHEN network_key = %s THEN 0 ELSE 1 END
                LIMIT 1
                """,
                (aliases, nkey, nkey, names_upper, names_upper, nkey),
            )
            w = cur.fetchone()
            if w:
                if (w.get("dossier_markdown") and len(str(w.get("dossier_markdown")).strip()) > 120) or (
                    w.get("confident") and w.get("parent_brand")
                ):
                    return True
                old_nk = w.get("network_key")
                if old_nk:
                    old_keys = [f"{a}:{old_nk}" for a in aliases]
                    cur.execute("SELECT 1 FROM ai_reports WHERE entity = ANY(%s) LIMIT 1", (old_keys,))
                    if cur.fetchone():
                        return True
    except Exception:
        return False
    return False


def _extract_grounding_sources(*source_lists: Any) -> List[Dict[str, str]]:
    seen: set[str] = set()
    out: List[Dict[str, str]] = []
    for slist in source_lists:
        if isinstance(slist, dict):
            slist = slist.get("grounding_sources") or slist.get("web_sources") or []
        if not isinstance(slist, list):
            continue
        for item in slist:
            if not isinstance(item, dict):
                continue
            url = _clean_url(item.get("url") or item.get("link"))
            if not url or url in seen:
                continue
            # Skip generic google search query wrapper URLs when direct sources exist, or label them cleanly
            if "google.com/search?" in url:
                continue
            seen.add(url)
            title = str(item.get("title") or "").strip()
            if not title:
                host = re.sub(r"^https?://(?:www\.)?", "", url).split("/")[0]
                title = host
            out.append({"title": title, "url": url})
    return out


def _fetch_grounded_intelligence(
    cur,
    jur: str,
    network_key: str,
    candidate_names: List[str],
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """Fetch matching `ai_reports` briefing row and `network_web_enrichment` record."""
    aliases = JURISDICTION_ALIASES.get(jur, [jur])
    nkey = str(network_key or "").strip()
    names_upper = list(
        dict.fromkeys(
            str(nm).strip().upper()
            for nm in (candidate_names or [])
            if nm and len(str(nm).strip()) >= 3
        )
    )

    web_row: Dict[str, Any] = {}
    if jur == "ct":
        web_row = lookup_ct_web_enrichment(cur, [nkey] if nkey else [], names_upper)
    else:
        try:
            cur.execute(
                """
                SELECT *
                FROM network_web_enrichment
                WHERE jurisdiction = ANY(%s)
                  AND (
                      network_key = %s
                      OR (%s::text[] <> '{}'::text[] AND UPPER(TRIM(display_name)) = ANY(%s))
                  )
                ORDER BY
                    CASE WHEN network_key = %s THEN 0 ELSE 1 END,
                    confident DESC NULLS LAST,
                    updated_at DESC NULLS LAST
                LIMIT 1
                """,
                (aliases, nkey, names_upper, names_upper, nkey),
            )
            r = cur.fetchone()
            if r:
                web_row = dict(r)
        except Exception:
            web_row = {}

    entity_keys = [f"{a}:{nkey}" for a in aliases if nkey]
    if web_row.get("network_key"):
        for a in aliases:
            k = f"{a}:{web_row['network_key']}"
            if k not in entity_keys:
                entity_keys.append(k)

    report_row: Optional[Dict[str, Any]] = None
    try:
        if entity_keys:
            cur.execute(
                """
                SELECT id, entity, entity_type, report_date, title, content, sources, created_at
                FROM ai_reports
                WHERE entity = ANY(%s)
                ORDER BY
                    CASE WHEN entity_type = 'network' THEN 0 ELSE 1 END,
                    report_date DESC,
                    id DESC
                LIMIT 1
                """,
                (entity_keys,),
            )
            r = cur.fetchone()
            if r:
                report_row = dict(r)

        if not report_row and names_upper:
            cur.execute(
                """
                SELECT id, entity, entity_type, report_date, title, content, sources, created_at
                FROM ai_reports
                WHERE UPPER(TRIM(entity)) = ANY(%s)
                   OR (
                       entity LIKE %s
                       AND EXISTS (
                           SELECT 1
                           FROM unnest(%s::text[]) AS nm
                           WHERE UPPER(title) LIKE ('%%' || nm || '%%')
                       )
                   )
                ORDER BY
                    CASE WHEN entity_type = 'network' THEN 0 ELSE 1 END,
                    LENGTH(content) DESC,
                    report_date DESC
                LIMIT 1
                """,
                (names_upper, f"{jur}:%", [n for n in names_upper if len(n) >= 6]),
            )
            r = cur.fetchone()
            if r:
                report_row = dict(r)
    except Exception as exc:
        logger.debug("ai_reports lookup warning: %s", exc)

    return report_row, web_row


def build_ct_dossier(conn, identifier: str, public_base_url: str = "https://theyownwhat.net") -> Optional[Dict[str, Any]]:
    """Resolve a CT network by `network_id`, principal ID, or owner/brand name and assemble its full dossier."""
    ident = str(identifier or "").strip()
    if not ident:
        return None

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        insight_row: Optional[Dict[str, Any]] = None

        # 1. Direct network_id or primary_entity_id match in cached_insights (STATEWIDE)
        if ident.isdigit():
            cur.execute(
                """
                SELECT *
                FROM cached_insights
                WHERE UPPER(title) = 'STATEWIDE'
                  AND (CAST(network_id AS TEXT) = %s OR CAST(primary_entity_id AS TEXT) = %s)
                ORDER BY CASE WHEN CAST(network_id AS TEXT) = %s THEN 0 ELSE 1 END, property_count DESC
                LIMIT 1
                """,
                (ident, ident, ident),
            )
            r = cur.fetchone()
            if r:
                insight_row = dict(r)
            else:
                # Check if ident was a pre-rebuild network_key in network_web_enrichment!
                cur.execute(
                    "SELECT display_name, parent_brand FROM network_web_enrichment WHERE jurisdiction = 'ct' AND network_key = %s LIMIT 1",
                    (ident,),
                )
                wr = cur.fetchone()
                if wr and wr.get("display_name"):
                    cur.execute(
                        """
                        SELECT *
                        FROM cached_insights
                        WHERE UPPER(title) = 'STATEWIDE'
                          AND (UPPER(TRIM(network_name)) = UPPER(TRIM(%s)) OR UPPER(TRIM(primary_entity_name)) = UPPER(TRIM(%s)))
                        ORDER BY property_count DESC
                        LIMIT 1
                        """,
                        (wr["display_name"], wr["display_name"]),
                    )
                    r2 = cur.fetchone()
                    if r2:
                        insight_row = dict(r2)

        # 2. Name / brand / slug match
        if not insight_row:
            q_clean = ident.replace("-", " ").replace("_", " ").strip()
            cur.execute(
                """
                SELECT *
                FROM cached_insights
                WHERE UPPER(title) = 'STATEWIDE'
                  AND (
                      UPPER(TRIM(network_name)) = UPPER(TRIM(%s))
                      OR UPPER(TRIM(primary_entity_name)) = UPPER(TRIM(%s))
                      OR network_name ILIKE %s
                      OR primary_entity_name ILIKE %s
                  )
                ORDER BY
                    CASE
                        WHEN UPPER(TRIM(network_name)) = UPPER(TRIM(%s)) THEN 0
                        WHEN UPPER(TRIM(primary_entity_name)) = UPPER(TRIM(%s)) THEN 1
                        ELSE 2
                    END,
                    property_count DESC
                LIMIT 1
                """,
                (q_clean, q_clean, f"%{q_clean}%", f"%{q_clean}%", q_clean, q_clean),
            )
            r = cur.fetchone()
            if r:
                insight_row = dict(r)
            else:
                # Try matching via parent_brand in network_web_enrichment (e.g. "Mandy Management" or "Netz")
                cur.execute(
                    """
                    SELECT display_name
                    FROM network_web_enrichment
                    WHERE jurisdiction = 'ct'
                      AND (parent_brand ILIKE %s OR display_name ILIKE %s)
                    ORDER BY building_count DESC NULLS LAST
                    LIMIT 1
                    """,
                    (f"%{q_clean}%", f"%{q_clean}%"),
                )
                wr = cur.fetchone()
                if wr and wr.get("display_name"):
                    cur.execute(
                        """
                        SELECT *
                        FROM cached_insights
                        WHERE UPPER(title) = 'STATEWIDE'
                          AND UPPER(TRIM(network_name)) = UPPER(TRIM(%s))
                        ORDER BY property_count DESC
                        LIMIT 1
                        """,
                        (wr["display_name"],),
                    )
                    r2 = cur.fetchone()
                    if r2:
                        insight_row = dict(r2)

        if not insight_row:
            return None

        nid = int(insight_row["network_id"])
        nid_str = str(nid)
        net_name = str(insight_row.get("network_name") or insight_row.get("primary_entity_name") or f"Network #{nid}")
        primary_human = str(insight_row.get("primary_entity_name") or net_name)

        # Linked businesses & principals in entity_networks
        cur.execute(
            """
            SELECT entity_type, entity_id, entity_name
            FROM entity_networks
            WHERE network_id = %s
            ORDER BY entity_type, entity_name
            """,
            (nid,),
        )
        en_rows = cur.fetchall()
        businesses = [r["entity_name"] for r in en_rows if r.get("entity_type") == "business" and r.get("entity_name")]
        principals = [r["entity_name"] for r in en_rows if r.get("entity_type") == "principal" and r.get("entity_name")]
        businesses = list(dict.fromkeys(businesses))
        principals = list(dict.fromkeys(principals))

        # Properties via network_properties -> properties
        cur.execute(
            """
            SELECT
                p.id,
                p.location AS address,
                p.property_city AS city,
                p.owner,
                p.assessed_value,
                p.appraised_value,
                p.number_of_units AS total_units,
                COALESCE(NULLIF(TRIM(p.account_number::text), ''), NULLIF(TRIM(p.gis_tag::text), ''), 'CT-' || p.id::text) AS parcel_id
            FROM network_properties np
            JOIN properties p ON p.id = np.property_id
            WHERE np.network_id = %s
            ORDER BY COALESCE(NULLIF(REGEXP_REPLACE(COALESCE(p.assessed_value::text, '0'), '[^0-9.]', '', 'g'), '')::numeric, 0) DESC
            """,
            (nid,),
        )
        props = [dict(r) for r in cur.fetchall()]
        prop_ids = [int(p["id"]) for p in props if p.get("id") is not None]

        prop_count = len(props) or int(insight_row.get("property_count") or 0)
        unit_count = int(insight_row.get("unit_count") or 0)
        if unit_count <= 0 and props:
            unit_count = sum(int(p.get("total_units") or 0) for p in props if str(p.get("total_units") or "").isdigit())
        total_assessed = float(insight_row.get("total_assessed_value") or 0)
        if total_assessed <= 0 and props:
            for p in props:
                try:
                    total_assessed += float(re.sub(r"[^0-9.]", "", str(p.get("assessed_value") or "0")) or 0)
                except ValueError:
                    pass

        # Town breakdown
        town_counts: Dict[str, int] = {}
        for p in props:
            c_name = str(p.get("city") or "Unknown").strip().title()
            town_counts[c_name] = town_counts.get(c_name, 0) + 1
        top_towns = sorted(town_counts.items(), key=lambda kv: kv[1], reverse=True)[:10]

        # Evictions (parcel-linked + business-name linked)
        evic_total = 0
        evic_last_365 = 0
        top_evic_plaintiffs: List[Tuple[str, int]] = []
        if prop_ids or businesses:
            biz_upper = [b.upper().strip() for b in businesses[:250] if len(b.strip()) >= 5]
            cur.execute(
                """
                SELECT
                    COUNT(DISTINCT e.case_number)::int AS total_cases,
                    COUNT(DISTINCT e.case_number) FILTER (
                        WHERE e.filing_date >= CURRENT_DATE - INTERVAL '365 days'
                    )::int AS last_365d
                FROM evictions e
                WHERE (%s::int[] <> '{}'::int[] AND e.property_id = ANY(%s::int[]))
                   OR (%s::text[] <> '{}'::text[] AND UPPER(TRIM(e.plaintiff_name)) = ANY(%s::text[]))
                """,
                (prop_ids, prop_ids, biz_upper, biz_upper),
            )
            er = cur.fetchone()
            if er:
                evic_total = int(er.get("total_cases") or 0)
                evic_last_365 = int(er.get("last_365d") or 0)

            cur.execute(
                """
                SELECT COALESCE(NULLIF(TRIM(e.plaintiff_name), ''), 'Unlisted Plaintiff') AS plaintiff,
                       COUNT(DISTINCT e.case_number)::int AS cnt
                FROM evictions e
                WHERE (%s::int[] <> '{}'::int[] AND e.property_id = ANY(%s::int[]))
                   OR (%s::text[] <> '{}'::text[] AND UPPER(TRIM(e.plaintiff_name)) = ANY(%s::text[]))
                GROUP BY 1
                ORDER BY 2 DESC
                LIMIT 6
                """,
                (prop_ids, prop_ids, biz_upper, biz_upper),
            )
            top_evic_plaintiffs = [(r["plaintiff"], int(r["cnt"])) for r in cur.fetchall()]

        # Code enforcement & habitability breakdown
        code_total = 0
        code_open = 0
        hab_rows: List[Dict[str, Any]] = []
        if prop_ids:
            try:
                cur.execute(
                    """
                    SELECT
                        COUNT(*)::int AS total_cases,
                        COUNT(*) FILTER (
                            WHERE COALESCE(record_status, '') !~* '(closed|complete|complied|abated|dismissed|void)'
                        )::int AS open_cases
                    FROM code_enforcement
                    WHERE property_id = ANY(%s::int[])
                    """,
                    (prop_ids,),
                )
                cr = cur.fetchone()
                if cr:
                    code_total = int(cr.get("total_cases") or 0)
                    code_open = int(cr.get("open_cases") or 0)

                cur.execute(
                    """
                    SELECT t.primary_category, t.severity_tier, COUNT(*)::int AS count
                    FROM code_enforcement ce
                    JOIN habitability_violation_taxonomy t
                      ON t.source_system = 'ct_code_enforcement'
                     AND t.raw_text_key = LEFT(
                         REGEXP_REPLACE(
                             UPPER(TRIM(COALESCE(ce.record_type, '') || ' | ' || COALESCE(ce.record_name, '') || ' | ' || COALESCE(ce.inspection_type, ''))),
                             '\\s+', ' ', 'g'
                         ),
                         240
                     )
                    WHERE ce.property_id = ANY(%s::int[])
                    GROUP BY t.primary_category, t.severity_tier
                    ORDER BY count DESC
                    LIMIT 8
                    """,
                    (prop_ids,),
                )
                hab_rows = [dict(r) for r in cur.fetchall()]
            except Exception:
                conn.rollback()

        # Subsidies
        subsidy_count = 0
        subsidy_programs: List[str] = []
        if prop_ids:
            try:
                cur.execute(
                    """
                    SELECT COUNT(DISTINCT property_id)::int AS cnt,
                           ARRAY_REMOVE(ARRAY_AGG(DISTINCT program_name), NULL) AS progs
                    FROM property_subsidies
                    WHERE property_id = ANY(%s::int[])
                    """,
                    (prop_ids,),
                )
                sr = cur.fetchone()
                if sr:
                    subsidy_count = int(sr.get("cnt") or 0)
                    subsidy_programs = [str(x) for x in (sr.get("progs") or []) if x][:6]
            except Exception:
                conn.rollback()

        # Phoenix predecessor LLCs & SEC REIT match
        phoenix_rows: List[Dict[str, Any]] = []
        sec_reit_rows: List[Dict[str, Any]] = []
        biz_upper_top = [b.upper().strip() for b in businesses[:150] if b]
        if biz_upper_top:
            try:
                cur.execute(
                    """
                    SELECT dissolved_company_name, dissolution_date, active_company_name, active_inc_date, shared_officer_norm
                    FROM oc_phoenix_llc_lineage
                    WHERE jurisdiction_code = 'us_ct'
                      AND UPPER(active_company_name) = ANY(%s)
                    ORDER BY dissolution_date DESC NULLS LAST
                    LIMIT 10
                    """,
                    (biz_upper_top,),
                )
                phoenix_rows = [dict(r) for r in cur.fetchall()]
            except Exception:
                conn.rollback()

            try:
                norm_biz = [
                    re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]+", " ", nm)).strip()
                    for nm in biz_upper_top
                ]
                norm_biz = [m for m in dict.fromkeys(norm_biz) if len(m) >= 5]
                if norm_biz:
                    cur.execute(
                        """
                        SELECT DISTINCT ticker, parent_reit, subsidiary_name, filing_date, source_url
                        FROM sec_reit_subsidiaries
                        WHERE subsidiary_norm = ANY(%s)
                        LIMIT 3
                        """,
                        (norm_biz,),
                    )
                    sec_reit_rows = [dict(r) for r in cur.fetchall()]
            except Exception:
                conn.rollback()

        # Grounded briefing & web enrichment
        report_row, web_row = _fetch_grounded_intelligence(
            cur,
            "ct",
            nid_str,
            [net_name, primary_human] + businesses[:5],
        )

    parent_brand = web_row.get("parent_brand")
    typology_key = web_row.get("owner_typology")
    official_website = _clean_url(web_row.get("official_website"))
    hq_address = web_row.get("hq_address")
    executives = web_row.get("key_executives") if isinstance(web_row.get("key_executives"), list) else []
    grounding_sources = _extract_grounding_sources(
        web_row.get("grounding_sources"),
        (report_row or {}).get("sources"),
    )

    grounded_md = ""
    if report_row and report_row.get("entity_type") == "network":
        grounded_md = sanitize_dossier_markdown(report_row.get("content"))
    elif web_row.get("dossier_markdown"):
        grounded_md = sanitize_dossier_markdown(web_row.get("dossier_markdown"))

    headline = parent_brand or net_name
    subtitle = (
        f"Principal: {primary_human} · Connecticut Statewide Ownership Dossier"
        if parent_brand and primary_human.upper() != parent_brand.upper()
        else "Connecticut Statewide Ownership & Public-Record Dossier"
    )
    share_param = quote(net_name)
    share_url = f"{public_base_url.rstrip('/')}/ct?network={share_param}&dossier=1"
    freshness_meta = compute_and_queue_dossier_freshness(
        conn,
        jurisdiction="ct",
        network_key=nid_str,
        display_name=headline,
        live_prop_count=prop_count,
        report_row=report_row,
        web_row=web_row,
    )

    return _assemble_dossier_payload(
        jurisdiction="ct",
        jurisdiction_label="Connecticut",
        network_key=nid_str,
        headline=headline,
        subtitle=subtitle,
        primary_human=primary_human,
        parent_brand=parent_brand,
        typology_key=typology_key,
        official_website=official_website,
        hq_address=hq_address,
        share_url=share_url,
        prop_count=prop_count,
        unit_count=unit_count if unit_count > 0 else None,
        entity_count=max(len(businesses), int(insight_row.get("business_count") or 0)),
        officer_count=len(principals),
        total_assessed=total_assessed if total_assessed > 0 else None,
        evic_total=evic_total,
        evic_last_365=evic_last_365,
        top_evic_plaintiffs=top_evic_plaintiffs,
        code_total=code_total,
        code_open=code_open,
        code_open_hazardous=None,
        tax_delinq_buildings=0,
        tax_delinq_amount=0.0,
        subsidy_count=subsidy_count,
        subsidy_programs=subsidy_programs,
        reac_min=None,
        top_locations=top_towns,
        location_heading="Municipality",
        top_properties=[
            {
                "id": p.get("parcel_id") or f"CT-{p.get('id')}",
                "address": f"{p.get('address') or '—'}, {p.get('city') or ''}".strip(", "),
                "owner": p.get("owner") or "—",
                "units": p.get("total_units"),
                "assessed": p.get("assessed_value"),
                "flags": "",
            }
            for p in props[:15]
        ],
        entities=businesses[:40],
        officers=principals[:25],
        executives=executives,
        phoenix_rows=phoenix_rows,
        sec_reit_rows=sec_reit_rows,
        hab_rows=hab_rows,
        grounded_md=grounded_md,
        grounded_date=str((report_row or {}).get("report_date") or dt.date.today().isoformat()),
        grounding_sources=grounding_sources,
        freshness_meta=freshness_meta,
        coverage_note=(
            "Compiled from 169 Connecticut municipal assessor/CAMA rolls, live CT Secretary of the State "
            "business & principal filings, 61-jurisdiction OpenCorporates cross-state corporate records, "
            "CT Judicial Branch summary-process eviction dockets, Hartford code-enforcement records, and "
            "NHPD/HUD housing subsidy records. Verify parcel transfers and court dockets against primary "
            "town land records and CT Judicial Case Lookup prior to litigation use."
        ),
    )


def build_city_dossier(
    conn,
    city: str,
    network_key: str,
    public_base_url: str = "https://theyownwhat.net",
) -> Optional[Dict[str, Any]]:
    """Assemble a full Investigative Dossier for any multi-state / municipal explorer network."""
    from api.city_routes import RELIABLE_UNIT_CITIES, VALID_CITIES, city_network_detail

    c = (city or "").strip().lower()
    if c not in VALID_CITIES:
        return None

    nkey = str(network_key or "").strip()
    if not nkey:
        return None

    # Allow resolving by old pre-rebuild network_key, operator/display name, or parent brand
    aliases = JURISDICTION_ALIASES.get(c, [c])
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"SELECT network_key FROM {c}_networks WHERE network_key = %s LIMIT 1", (nkey,))
        exact = cur.fetchone()
        if not exact:
            q_clean = nkey.replace("-", " ").strip()
            # 1) Check network_web_enrichment for old network_key or parent_brand -> display_name
            cur.execute(
                """
                SELECT display_name
                FROM network_web_enrichment
                WHERE jurisdiction = ANY(%s)
                  AND (
                      network_key = %s
                      OR UPPER(TRIM(COALESCE(parent_brand, ''))) = UPPER(TRIM(%s))
                      OR UPPER(TRIM(COALESCE(display_name, ''))) = UPPER(TRIM(%s))
                      OR parent_brand ILIKE %s
                      OR display_name ILIKE %s
                  )
                ORDER BY
                    CASE
                        WHEN network_key = %s THEN 0
                        WHEN UPPER(TRIM(COALESCE(parent_brand, ''))) = UPPER(TRIM(%s)) THEN 1
                        ELSE 2
                    END,
                    building_count DESC NULLS LAST
                LIMIT 1
                """,
                (aliases, nkey, q_clean, q_clean, f"%{q_clean}%", f"%{q_clean}%", nkey, q_clean),
            )
            we_hit = cur.fetchone()
            target_disp = str(we_hit["display_name"]).strip() if (we_hit and we_hit.get("display_name")) else None

            found = None
            if target_disp:
                cur.execute(
                    f"""
                    SELECT network_key
                    FROM {c}_networks
                    WHERE UPPER(TRIM(display_name)) = UPPER(TRIM(%s))
                       OR member_names @> ARRAY[UPPER(TRIM(%s))]::text[]
                    ORDER BY building_count DESC NULLS LAST
                    LIMIT 1
                    """,
                    (target_disp, target_disp),
                )
                found = cur.fetchone()

            if not found:
                cur.execute(
                    f"""
                    SELECT network_key
                    FROM {c}_networks
                    WHERE UPPER(TRIM(display_name)) = UPPER(TRIM(%s))
                       OR display_name ILIKE %s
                    ORDER BY
                        CASE WHEN UPPER(TRIM(display_name)) = UPPER(TRIM(%s)) THEN 0 ELSE 1 END,
                        building_count DESC NULLS LAST
                    LIMIT 1
                    """,
                    (q_clean, f"%{q_clean}%", q_clean),
                )
                found = cur.fetchone()

            if not found:
                return None
            nkey = found["network_key"]

    detail = city_network_detail(c, nkey)
    if not detail:
        return None

    props = detail.get("properties") or []
    pstats = detail.get("portfolio_stats") or {}
    member_names = [str(m) for m in (detail.get("member_names") or []) if m]
    operating_entities = [str(m) for m in (detail.get("operating_entities") or []) if m]
    key_officers = [str(o) for o in (detail.get("key_officers") or []) if o]
    primary_human = (
        detail.get("representative_human_name")
        or detail.get("primary_human_name")
        or (key_officers[0] if key_officers else None)
    )
    operator_name = detail.get("operator_name")
    display_name = detail.get("display_name") or nkey

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        report_row, web_row = _fetch_grounded_intelligence(
            cur,
            c,
            nkey,
            [
                detail.get("parent_brand"),
                operator_name,
                primary_human,
                display_name,
            ] + operating_entities[:4],
        )

        # Check subsidies & REAC across network BBLs
        bbls = [str(p.get("bbl")) for p in props if p.get("bbl")][:2500]
        subsidy_count = 0
        subsidy_programs: List[str] = []
        reac_min: Optional[int] = None
        if bbls:
            try:
                cur.execute("SELECT to_regclass(%s) AS reg", (f"{c}_bbl_stats",))
                reg = cur.fetchone()
                if reg and reg.get("reg"):
                    cur.execute(
                        f"""
                        SELECT
                            COUNT(*) FILTER (WHERE nhpd_subsidy IS TRUE)::int AS sub_cnt,
                            ARRAY_REMOVE(ARRAY_AGG(DISTINCT nhpd_program), NULL) AS progs,
                            MIN(reac_score) AS min_reac
                        FROM {c}_bbl_stats
                        WHERE bbl = ANY(%s)
                        """,
                        (bbls,),
                    )
                    sr = cur.fetchone()
                    if sr:
                        subsidy_count = int(sr.get("sub_cnt") or 0)
                        subsidy_programs = [str(x) for x in (sr.get("progs") or []) if x][:6]
                        if sr.get("min_reac") is not None:
                            reac_min = int(sr["min_reac"])
            except Exception:
                conn.rollback()

    parent_brand = detail.get("parent_brand") or web_row.get("parent_brand")
    typology_key = detail.get("owner_typology") or web_row.get("owner_typology")
    official_website = _clean_url(detail.get("parent_official_website") or web_row.get("official_website"))
    hq_address = detail.get("primary_hq_address") or web_row.get("hq_address")
    executives = web_row.get("key_executives") if isinstance(web_row.get("key_executives"), list) else []
    grounding_sources = _extract_grounding_sources(
        web_row.get("grounding_sources"),
        (report_row or {}).get("sources"),
        [{"url": detail.get("external_source_url"), "title": detail.get("external_source_label") or "Cited source"}]
        if detail.get("external_source_url")
        else [],
    )

    grounded_md = ""
    if report_row and report_row.get("content"):
        grounded_md = sanitize_dossier_markdown(report_row.get("content"))
    elif web_row.get("dossier_markdown"):
        grounded_md = sanitize_dossier_markdown(web_row.get("dossier_markdown"))

    jur_label = JURISDICTION_LABELS.get(c, c.upper())
    headline = parent_brand or operator_name or primary_human or display_name
    subtitle_bits = []
    if primary_human and primary_human.upper() != str(headline).upper():
        subtitle_bits.append(f"Principal: {primary_human}")
    subtitle_bits.append(f"{jur_label} Ownership & Public-Record Dossier")
    subtitle = " · ".join(subtitle_bits)

    route_path = CANONICAL_ROUTE_PATH.get(c, f"/{c}")
    share_url = f"{public_base_url.rstrip('/')}{route_path}?network={quote(nkey)}&dossier=1"

    # Total assessed value across loaded properties
    total_assessed = 0.0
    for p in props:
        try:
            v = float(p.get("assessed_total") or p.get("appraised_total") or 0)
            if v > 0:
                total_assessed += v
        except (TypeError, ValueError):
            pass

    # Borough / county / city breakdown
    bsum = detail.get("borough_summary")
    top_locs: List[Tuple[str, int]] = []
    if isinstance(bsum, dict) and bsum:
        top_locs = sorted(
            [(str(k).title(), int(v or 0)) for k, v in bsum.items() if k],
            key=lambda kv: kv[1],
            reverse=True,
        )[:10]
    else:
        loc_map: Dict[str, int] = {}
        for p in props:
            loc = str(p.get("borough") or p.get("city") or "Recorded").strip().title()
            loc_map[loc] = loc_map.get(loc, 0) + 1
        top_locs = sorted(loc_map.items(), key=lambda kv: kv[1], reverse=True)[:10]

    # Sort properties by units / assessed / violations for top-15 table
    sorted_props = sorted(
        props,
        key=lambda p: (
            int(p.get("violations_open") or 0),
            float(p.get("units_res") or p.get("units_total") or 0),
            float(p.get("assessed_total") or 0),
        ),
        reverse=True,
    )
    top_prop_rows = []
    for p in sorted_props[:15]:
        flags = []
        if int(p.get("violations_open") or 0) > 0:
            flags.append(f"{int(p['violations_open']):,} open viol.")
        if int(p.get("evictions_total") or 0) > 0:
            flags.append(f"{int(p['evictions_total']):,} evic.")
        if p.get("tax_delinquent"):
            flags.append("Tax delinq.")
        if p.get("nhpd_subsidy"):
            flags.append(str(p.get("nhpd_program") or "Subsidized")[:24])
        if p.get("reac_score") is not None:
            flags.append(f"REAC {p['reac_score']}")
        addr = str(p.get("address") or "—")
        boro = str(p.get("borough") or "").strip()
        if boro and boro.upper() not in addr.upper():
            addr = f"{addr}, {boro}"
        top_prop_rows.append(
            {
                "id": p.get("bbl") or "—",
                "address": addr,
                "owner": p.get("owner_name") or "—",
                "units": p.get("units_res") or p.get("units_total") if c in RELIABLE_UNIT_CITIES else None,
                "assessed": p.get("assessed_total") or p.get("appraised_total"),
                "flags": ", ".join(flags) if flags else "—",
            }
        )

    all_entities = list(dict.fromkeys(operating_entities + member_names))
    live_city_prop_count = int(detail.get("building_count") or len(props))
    freshness_meta = compute_and_queue_dossier_freshness(
        conn,
        jurisdiction=c,
        network_key=nkey,
        display_name=str(headline),
        live_prop_count=live_city_prop_count,
        report_row=report_row,
        web_row=web_row,
    )

    return _assemble_dossier_payload(
        jurisdiction=c,
        jurisdiction_label=jur_label,
        network_key=nkey,
        headline=str(headline),
        subtitle=subtitle,
        primary_human=primary_human,
        parent_brand=parent_brand,
        typology_key=typology_key,
        official_website=official_website,
        hq_address=hq_address,
        share_url=share_url,
        prop_count=int(detail.get("building_count") or len(props)),
        unit_count=int(detail["unit_count"]) if (c in RELIABLE_UNIT_CITIES and detail.get("unit_count")) else None,
        entity_count=int(detail.get("business_count") or len(all_entities) or 1),
        officer_count=int(detail.get("officer_count") or len(key_officers)),
        total_assessed=total_assessed if total_assessed > 0 else None,
        evic_total=int(pstats.get("evictions") or 0),
        evic_last_365=int(pstats.get("evictions_last_365d") or 0),
        top_evic_plaintiffs=[],
        code_total=int(pstats.get("total_violations") or 0),
        code_open=int(pstats.get("open_violations") or 0),
        code_open_hazardous=int(pstats.get("open_violations_c") or 0) if pstats.get("open_violations_c") else None,
        tax_delinq_buildings=int(pstats.get("tax_delinquent_buildings") or 0),
        tax_delinq_amount=float(pstats.get("tax_delinquent_amount") or 0.0),
        subsidy_count=subsidy_count,
        subsidy_programs=subsidy_programs,
        reac_min=reac_min,
        top_locations=top_locs,
        location_heading="County / Municipality",
        top_properties=top_prop_rows,
        entities=all_entities[:40],
        officers=key_officers[:25],
        executives=executives,
        phoenix_rows=detail.get("phoenix_predecessors") or [],
        sec_reit_rows=detail.get("sec_reit_match") or [],
        hab_rows=detail.get("habitability_breakdown") or [],
        grounded_md=grounded_md,
        grounded_date=str((report_row or {}).get("report_date") or dt.date.today().isoformat()),
        grounding_sources=grounding_sources,
        freshness_meta=freshness_meta,
        coverage_note=(
            f"Compiled from loaded {jur_label} public property assessment rolls, municipal rental/code registries "
            "where published, corporate officer & cross-state branch filings (OpenCorporates ODbL v1.0 and state "
            "open-data feeds), and NHPD/HUD federal housing records. Missing enforcement or court categories reflect "
            "jurisdiction bulk-data availability rather than an absence of filings; verify individual parcels and "
            "entity filings against primary government portals before court submission."
        ),
    )


def _assemble_dossier_payload(
    *,
    jurisdiction: str,
    jurisdiction_label: str,
    network_key: str,
    headline: str,
    subtitle: str,
    primary_human: Optional[str],
    parent_brand: Optional[str],
    typology_key: Optional[str],
    official_website: Optional[str],
    hq_address: Optional[str],
    share_url: str,
    prop_count: int,
    unit_count: Optional[int],
    entity_count: int,
    officer_count: int,
    total_assessed: Optional[float],
    evic_total: int,
    evic_last_365: int,
    top_evic_plaintiffs: List[Tuple[str, int]],
    code_total: int,
    code_open: int,
    code_open_hazardous: Optional[int],
    tax_delinq_buildings: int,
    tax_delinq_amount: float,
    subsidy_count: int,
    subsidy_programs: List[str],
    reac_min: Optional[int],
    top_locations: List[Tuple[str, int]],
    location_heading: str,
    top_properties: List[Dict[str, Any]],
    entities: List[str],
    officers: List[str],
    executives: List[Dict[str, Any]],
    phoenix_rows: List[Dict[str, Any]],
    sec_reit_rows: List[Dict[str, Any]],
    hab_rows: List[Dict[str, Any]],
    grounded_md: str,
    grounded_date: str,
    grounding_sources: List[Dict[str, str]],
    coverage_note: str,
    freshness_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build both structured JSON metadata and clean multi-section Markdown for UI & export."""
    compiled_date = dt.date.today().isoformat()
    typology_label = TYPOLOGY_LABELS.get(str(typology_key or ""), None)

    md_parts: List[str] = []

    # Section 1: Executive Summary
    exec_lines = [
        "### 1. Executive Summary",
        f"**Subject / Operating Brand:** {headline}",
        f"**Jurisdiction:** {jurisdiction_label} (`{network_key}`)",
        f"**Portfolio Footprint:** {_fmt_int(prop_count)} properties"
        + (f" · {_fmt_int(unit_count)} residential units" if unit_count else "")
        + f" · {_fmt_int(entity_count)} linked corporate entities",
    ]
    if primary_human:
        exec_lines.append(f"**Primary Source-Listed Principal:** {primary_human}")
    elif hq_address:
        exec_lines.append(f"**Primary Headquarters:** {hq_address}")

    summary_para = (
        f"**{headline}** controls a connected portfolio of **{_fmt_int(prop_count)} properties**"
        + (f" (**{_fmt_int(unit_count)} units**)" if unit_count else "")
        + f" across **{jurisdiction_label}**, held through **{_fmt_int(entity_count)}** linked LLCs or title entities"
    )
    if total_assessed:
        summary_para += f" with **{_fmt_money(total_assessed)}** in recorded assessed value"
    summary_para += "."
    if typology_label:
        summary_para += f" The network is classified as **{typology_label}**."
    if hq_address:
        summary_para += f" Primary recorded business/headquarters address: `{hq_address}`."
    if official_website:
        summary_para += f" Official website: [{official_website}]({official_website})."
    if sec_reit_rows:
        r0 = sec_reit_rows[0]
        summary_para += (
            f" SEC Form 10-K Exhibit 21 filings identify entities in this cluster as subsidiaries of "
            f"**{r0.get('parent_reit')}** (`{r0.get('ticker')}`)."
        )
    exec_lines.append("")
    exec_lines.append(summary_para)
    md_parts.append("\n".join(exec_lines))

    # Section 2: Grounded External Research Briefing (when available)
    if grounded_md:
        md_parts.append(
            "### 2. Investigative Briefing & Corporate Structure (Cited External Research)\n\n"
            "> **Note on external research:** Claims below synthesize cited public reporting, corporate websites, "
            "and regulatory announcements alongside public registry records. Follow inline links to verify primary sources.\n\n"
            + grounded_md
        )

    sec_num = 3 if grounded_md else 2

    # Leadership & Linked Shell Entities Section
    corp_lines = [f"### {sec_num}. Corporate Shell Network, Principals & Lineage"]
    sec_num += 1

    if executives:
        corp_lines.append("#### Cited Executive Leadership")
        for ex in executives[:8]:
            if not isinstance(ex, dict) or not ex.get("name"):
                continue
            nm = ex["name"]
            role = ex.get("role") or "Executive / Principal"
            surl = _clean_url(ex.get("source_url"))
            if surl:
                corp_lines.append(f"- **{nm}** — {role} ([source]({surl}))")
            else:
                corp_lines.append(f"- **{nm}** — {role}")
        corp_lines.append("")

    if officers:
        corp_lines.append("#### Registry-Listed Principals & Officers")
        corp_lines.append(", ".join(f"**{o}**" for o in officers[:20]) + (f" *(+{len(officers) - 20} more)*" if len(officers) > 20 else ""))
        corp_lines.append("")

    if sec_reit_rows:
        corp_lines.append("#### SEC Form 10-K Exhibit 21 Subsidiary Disclosures")
        for sr in sec_reit_rows:
            surl = _clean_url(sr.get("source_url"))
            link_bit = f" ([SEC Filing]({surl}))" if surl else ""
            corp_lines.append(
                f"- **{sr.get('subsidiary_name')}** → Parent REIT: **{sr.get('parent_reit')}** (`{sr.get('ticker')}`, filed {sr.get('filing_date') or '10-K'}){link_bit}"
            )
        corp_lines.append("")

    if phoenix_rows:
        corp_lines.append("#### Dissolved Predecessor LLCs (Phoenix Lineage)")
        corp_lines.append(
            "The following dissolved entities share the exact same non-registered-agent headquarters address and human officer as an active entity in this portfolio:"
        )
        corp_lines.append("")
        corp_lines.append("| Dissolved Entity | Dissolved | Active Successor Entity | Formed | Shared Officer |")
        corp_lines.append("|---|---|---|---|---|")
        for px in phoenix_rows[:10]:
            corp_lines.append(
                f"| {_md_cell(px.get('dissolved_company_name'))} | {_md_cell(px.get('dissolution_date'))} "
                f"| {_md_cell(px.get('active_company_name'))} | {_md_cell(px.get('active_inc_date'))} "
                f"| {_md_cell(px.get('shared_officer_norm'))} |"
            )
        corp_lines.append("")

    if entities:
        corp_lines.append(f"#### Sample Linked LLCs & Title Entities ({_fmt_int(entity_count)} total)")
        corp_lines.append(", ".join(f"`{e}`" for e in entities[:30]) + (f" *(+{max(0, entity_count - 30):,} additional entities in portfolio export)*" if entity_count > 30 else ""))

    md_parts.append("\n".join(corp_lines))

    # Enforcement, Evictions, Habitability & Subsidies Section
    enf_lines = [
        f"### {sec_num}. Evictions, Code Enforcement, Habitability & Subsidy Signals",
        "",
        "| Accountability Signal | Recorded Portfolio Total | Notes |",
        "|---|---|---|",
        f"| **Eviction Records** | {_fmt_int(evic_total) if evic_total > 0 else '0 / Not bulk-loaded'} | "
        + (f"{_fmt_int(evic_last_365)} filed/executed in last 12 months" if evic_total > 0 else "Check local court docket coverage for jurisdiction")
        + " |",
        f"| **Code Violations (Total / Open)** | {_fmt_int(code_total)} total / **{_fmt_int(code_open)} open** | "
        + (f"Includes {_fmt_int(code_open_hazardous)} open Class C / immediately hazardous" if code_open_hazardous else "Parcel-matched municipal code records")
        + " |",
        f"| **Federal / State Housing Subsidies** | {_fmt_int(subsidy_count)} subsidized properties | "
        + (", ".join(subsidy_programs) if subsidy_programs else "NHPD / HUD LIHTC / Multifamily / USDA cross-match")
        + (f" (Lowest REAC score: {reac_min})" if reac_min is not None else "")
        + " |",
    ]
    if tax_delinq_buildings > 0:
        enf_lines.append(
            f"| **Business Property-Tax / Repair Liens** | **{_fmt_int(tax_delinq_buildings)} delinquent parcels** | "
            + (f"Recorded delinquent balance: {_fmt_money(tax_delinq_amount)}" if tax_delinq_amount > 0 else "Active municipal tax-sale / emergency-repair lien list")
            + " |"
        )
    sec_num += 1

    if top_evic_plaintiffs:
        enf_lines.append("")
        enf_lines.append("#### Top Eviction-Filing Plaintiff Entities in Network")
        for pl_name, pl_cnt in top_evic_plaintiffs:
            enf_lines.append(f"- `{pl_name}` — **{_fmt_int(pl_cnt)}** eviction filings")

    if hab_rows:
        enf_lines.append("")
        enf_lines.append("#### Habitability Risk Breakdown (Categorized Violations)")
        enf_lines.append("| Habitability Category | Severity Tier | Tagged Violation Records |")
        enf_lines.append("|---|---|---|")
        for hr in hab_rows:
            cat_label = HABITABILITY_LABELS.get(str(hr.get("primary_category") or ""), str(hr.get("primary_category") or "Other"))
            sev = str(hr.get("severity_tier") or "tagged").replace("_", " ").title()
            enf_lines.append(f"| {_md_cell(cat_label)} | {_md_cell(sev)} | {_fmt_int(hr.get('count'))} |")

    md_parts.append("\n".join(enf_lines))

    # Geographic Footprint & Top Properties Ledger
    prop_lines = [f"### {sec_num}. Portfolio Footprint & Key Properties"]
    sec_num += 1
    if top_locations:
        prop_lines.append(
            "**Geographic Concentration:** "
            + " · ".join(f"**{loc}** ({_fmt_int(cnt)})" for loc, cnt in top_locations)
        )
        prop_lines.append("")

    if top_properties:
        prop_lines.append("#### Representative Properties in Network (Top 15)")
        prop_lines.append("| Parcel / BBL | Property Address | Recorded Deed Owner | Units | Assessed Value | Signals |")
        prop_lines.append("|---|---|---|---|---|---|")
        for pr in top_properties:
            prop_lines.append(
                f"| `{_md_cell(pr.get('id'))}` | {_md_cell(pr.get('address'))} | {_md_cell(pr.get('owner'))} "
                f"| {_fmt_int(pr.get('units')) if pr.get('units') else '—'} | {_fmt_money(pr.get('assessed'))} | {_md_cell(pr.get('flags') or '—')} |"
            )

    md_parts.append("\n".join(prop_lines))

    # Sources & Litigation Verification Checklist
    src_lines = [f"### {sec_num}. Cited Sources, Methodology & Verification Checklist"]
    if grounding_sources:
        src_lines.append("#### Cited External & Corporate Sources")
        for gs in grounding_sources[:16]:
            src_lines.append(f"- [{_md_cell(gs['title'])}]({gs['url']}) — `{gs['url']}`")
        src_lines.append("")

    src_lines.extend(
        [
            "#### Advocate & Litigation Verification Checklist",
            f"- **Direct Dossier Link:** [{share_url}]({share_url})",
            "- **Confirm Current Deed & Registry Status:** Pull the certified municipal property card and Secretary of State entity detail for the specific subject building's LLC before filing pleadings.",
            "- **Check Plaintiff / Lessor Identity:** Compare the lease landlord name and eviction plaintiff LLC against the linked shell entities and dissolved Phoenix predecessor LLCs listed above.",
            *(
                [f"- **Live Ledger & Freshness Status:** {freshness_meta['note']}"]
                if freshness_meta and freshness_meta.get("note")
                else []
            ),
            f"- **Data Scope & Provenance:** {coverage_note}",
        ]
    )
    md_parts.append("\n".join(src_lines))

    full_markdown = "\n\n".join(md_parts)
    export_header = (
        f"# Investigative Dossier: {headline}\n\n"
        f"- **Subtitle:** {subtitle}\n"
        f"- **Compiled Date:** {compiled_date}"
        + (f" (External briefing indexed {grounded_date})" if grounded_md else "")
        + f"\n- **Direct Link:** {share_url}\n"
        f"- **Platform:** they own WHAT?? (https://theyownwhat.net)\n\n---\n\n"
    )
    export_markdown = export_header + full_markdown

    return {
        "available": True,
        "has_grounded_briefing": bool(grounded_md),
        "jurisdiction": jurisdiction,
        "jurisdiction_label": jurisdiction_label,
        "network_key": network_key,
        "title": headline,
        "subtitle": subtitle,
        "primary_human": primary_human,
        "parent_brand": parent_brand,
        "owner_typology": typology_key,
        "owner_typology_label": typology_label,
        "official_website": official_website,
        "hq_address": hq_address,
        "compiled_date": compiled_date,
        "grounded_date": grounded_date if grounded_md else None,
        "freshness": freshness_meta or {"ledger_always_live": True},
        "share_url": share_url,
        "filename_slug": f"{_slugify(headline)}-{jurisdiction}-dossier",
        "metrics": {
            "properties": prop_count,
            "units": unit_count,
            "entities": entity_count,
            "officers": officer_count,
            "assessed_value": total_assessed,
            "evictions": evic_total,
            "evictions_last_365d": evic_last_365,
            "code_total": code_total,
            "code_open": code_open,
            "code_open_hazardous": code_open_hazardous,
            "subsidized_properties": subsidy_count,
            "reac_min": reac_min,
            "tax_delinquent_buildings": tax_delinq_buildings,
            "tax_delinquent_amount": tax_delinq_amount,
        },
        "sec_reit_match": sec_reit_rows,
        "grounding_sources": grounding_sources,
        "markdown": full_markdown,
        "export_markdown": export_markdown,
    }


def _inline_md_to_html(text: str) -> str:
    """Lightweight, safe GFM inline formatter for standalone printable HTML/Word export."""
    esc = html.escape(text, quote=True)
    # Links [label](https://...)
    esc = re.sub(
        r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
        r'<a href="\2" target="_blank" rel="noopener noreferrer">\1</a>',
        esc,
    )
    # Bold **text**
    esc = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", esc)
    # Italic *text*
    esc = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", esc)
    # Inline code `code`
    esc = re.sub(r"`([^`]+)`", r"<code>\1</code>", esc)
    return esc


def _markdown_to_clean_html(md: str) -> str:
    """Convert structured dossier Markdown (headings, blockquotes, lists, GFM tables, paragraphs) to clean semantic HTML."""
    lines = (md or "").splitlines()
    out: List[str] = []
    i = 0
    n = len(lines)

    while i < n:
        raw = lines[i]
        stripped = raw.strip()
        if not stripped:
            i += 1
            continue

        if stripped == "---":
            out.append("<hr />")
            i += 1
            continue

        m_h = re.match(r"^(#{1,4})\s+(.+?)\s*$", stripped)
        if m_h:
            lvl = min(4, max(2, len(m_h.group(1))))
            out.append(f"<h{lvl}>{_inline_md_to_html(m_h.group(2))}</h{lvl}>")
            i += 1
            continue

        if stripped.startswith(">"):
            q_lines = []
            while i < n and lines[i].strip().startswith(">"):
                q_lines.append(re.sub(r"^>\s?", "", lines[i].strip()))
                i += 1
            out.append(f"<blockquote>{_inline_md_to_html(' '.join(q_lines))}</blockquote>")
            continue

        # Table block
        if "|" in stripped and i + 1 < n and re.match(r"^\|?[\s:-]+\|[\s|:-]*$", lines[i + 1].strip()):
            headers = [c.strip() for c in stripped.strip("|").split("|")]
            i += 2
            rows_html = []
            while i < n and "|" in lines[i].strip() and lines[i].strip():
                cells = [c.strip().replace("\\|", "|") for c in lines[i].strip().strip("|").split("|")]
                tds = "".join(f"<td>{_inline_md_to_html(c)}</td>" for c in cells)
                rows_html.append(f"<tr>{tds}</tr>")
                i += 1
            ths = "".join(f'<th scope="col">{_inline_md_to_html(h)}</th>' for h in headers)
            out.append(f"<table><thead><tr>{ths}</tr></thead><tbody>{''.join(rows_html)}</tbody></table>")
            continue

        # Unordered list
        if re.match(r"^[-*]\s+", stripped):
            items = []
            while i < n and re.match(r"^[-*]\s+", lines[i].strip()):
                item_txt = re.sub(r"^[-*]\s+", "", lines[i].strip())
                items.append(f"<li>{_inline_md_to_html(item_txt)}</li>")
                i += 1
            out.append(f"<ul>{''.join(items)}</ul>")
            continue

        # Paragraph
        p_lines = []
        while (
            i < n
            and lines[i].strip()
            and not lines[i].strip().startswith(("#", ">", "- ", "* "))
            and not ("|" in lines[i] and i + 1 < n and re.match(r"^\|?[\s:-]+\|[\s|:-]*$", lines[i + 1].strip()))
        ):
            p_lines.append(lines[i].strip())
            i += 1
        out.append(f"<p>{_inline_md_to_html(' '.join(p_lines))}</p>")

    return "\n".join(out)


def render_dossier_standalone_html(
    dossier: Dict[str, Any],
    *,
    auto_print: bool = False,
    for_word: bool = False,
) -> str:
    """Render a crisp, attorney-ready standalone HTML / Print-PDF / Word memo."""
    title = html.escape(str(dossier.get("title") or "Investigative Dossier"))
    subtitle = html.escape(str(dossier.get("subtitle") or ""))
    compiled = html.escape(str(dossier.get("compiled_date") or ""))
    share_url = html.escape(str(dossier.get("share_url") or "https://theyownwhat.net"), quote=True)
    jur_label = html.escape(str(dossier.get("jurisdiction_label") or ""))
    m = dossier.get("metrics") or {}

    kpis = [
        ("Properties", _fmt_int(m.get("properties"))),
        ("Units", _fmt_int(m.get("units")) if m.get("units") else "—"),
        ("Linked Entities", _fmt_int(m.get("entities"))),
        ("Eviction Records", _fmt_int(m.get("evictions")) if m.get("evictions") else "0 / N/A"),
        ("Open Code Cases", _fmt_int(m.get("code_open")) if m.get("code_total") or m.get("code_open") else "0 / N/A"),
        ("Assessed Value", _fmt_money(m.get("assessed_value"))),
    ]
    kpi_html = "".join(
        f'<div class="kpi"><div class="kpi-label">{html.escape(lbl)}</div><div class="kpi-val">{html.escape(val)}</div></div>'
        for lbl, val in kpis
    )

    body_html = _markdown_to_clean_html(dossier.get("markdown") or "")
    toolbar_html = ""
    print_script = ""
    if not for_word:
        toolbar_html = f"""
        <div class="no-print toolbar">
          <div class="toolbar-inner">
            <div>
              <strong>they own WHAT??</strong> · Printable Investigative Dossier ({jur_label})
            </div>
            <div class="toolbar-actions">
              <button type="button" onclick="window.print()" class="btn-primary">Print / Save as PDF</button>
              <a href="{share_url}" class="btn-secondary">Open Interactive Network</a>
            </div>
          </div>
        </div>
        """
        if auto_print:
            print_script = "<script>window.addEventListener('load', () => setTimeout(() => window.print(), 250));</script>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Investigative Dossier — {title} ({jur_label})</title>
  <style>
    :root {{
      color-scheme: light;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Georgia, serif;
      color: #0f172a;
      background: #f8fafc;
      line-height: 1.58;
      font-size: 11pt;
    }}
    .toolbar {{
      position: sticky;
      top: 0;
      z-index: 20;
      background: #0f172a;
      color: #f8fafc;
      padding: 10px 20px;
      border-bottom: 1px solid #1e293b;
    }}
    .toolbar-inner {{
      max-width: 920px;
      margin: 0 auto;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      font-size: 13px;
    }}
    .toolbar-actions {{ display: flex; gap: 8px; }}
    .btn-primary {{
      background: #f59e0b;
      color: #0f172a;
      border: 0;
      padding: 7px 14px;
      border-radius: 7px;
      font-weight: 800;
      cursor: pointer;
      font-size: 12.5px;
    }}
    .btn-secondary {{
      background: #1e293b;
      color: #e2e8f0;
      text-decoration: none;
      padding: 7px 12px;
      border-radius: 7px;
      font-weight: 600;
      font-size: 12.5px;
    }}
    main {{
      max-width: 920px;
      margin: 24px auto 48px;
      background: #ffffff;
      border: 1px solid #e2e8f0;
      border-radius: 12px;
      padding: 36px 42px;
      box-shadow: 0 4px 20px rgba(15, 23, 42, 0.05);
    }}
    .memo-header {{
      border-bottom: 2px solid #0f172a;
      padding-bottom: 16px;
      margin-bottom: 20px;
    }}
    .kicker {{
      font-size: 9.5pt;
      font-weight: 800;
      text-transform: uppercase;
      letter-spacing: 0.12em;
      color: #b45309;
      margin-bottom: 4px;
    }}
    h1 {{
      margin: 0 0 6px 0;
      font-size: 21pt;
      line-height: 1.18;
      color: #0f172a;
    }}
    .subtitle {{
      margin: 0 0 10px 0;
      font-size: 11pt;
      color: #475569;
      font-weight: 600;
    }}
    .meta-line {{
      font-size: 9.5pt;
      color: #64748b;
    }}
    .meta-line a {{ color: #1d4ed8; text-decoration: underline; }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(6, minmax(0, 1fr));
      gap: 8px;
      margin: 18px 0 24px;
    }}
    .kpi {{
      border: 1px solid #cbd5e1;
      background: #f8fafc;
      border-radius: 8px;
      padding: 8px 10px;
    }}
    .kpi-label {{
      font-size: 8pt;
      font-weight: 800;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: #64748b;
    }}
    .kpi-val {{
      font-size: 12pt;
      font-weight: 800;
      color: #0f172a;
      margin-top: 2px;
    }}
    h2, h3 {{
      margin-top: 24px;
      margin-bottom: 10px;
      padding-bottom: 5px;
      border-bottom: 1px solid #cbd5e1;
      font-size: 13.5pt;
      color: #0f172a;
      page-break-after: avoid;
    }}
    h4 {{
      margin-top: 16px;
      margin-bottom: 6px;
      font-size: 10.5pt;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: #334155;
      page-break-after: avoid;
    }}
    p, li {{ font-size: 10.5pt; color: #1e293b; }}
    ul {{ margin: 6px 0 14px 20px; padding: 0; }}
    li {{ margin-bottom: 4px; }}
    code {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 9.2pt;
      background: #f1f5f9;
      padding: 1px 5px;
      border-radius: 4px;
    }}
    blockquote {{
      margin: 12px 0;
      padding: 10px 14px;
      border-left: 4px solid #f59e0b;
      background: #fffbeb;
      color: #78350f;
      font-size: 9.8pt;
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      margin: 12px 0 18px;
      font-size: 9.2pt;
    }}
    th, td {{
      border: 1px solid #cbd5e1;
      padding: 6px 8px;
      text-align: left;
      vertical-align: top;
    }}
    th {{
      background: #f1f5f9;
      font-weight: 800;
      font-size: 8.5pt;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: #334155;
    }}
    tr {{ page-break-inside: avoid; }}
    a {{ color: #1d4ed8; text-decoration: underline; }}
    @media (max-width: 720px) {{
      main {{ padding: 20px 16px; margin: 10px; }}
      .kpi-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    }}
    @media print {{
      body {{ background: #ffffff; }}
      .no-print {{ display: none !important; }}
      main {{
        max-width: 100%;
        margin: 0;
        padding: 0;
        border: 0;
        box-shadow: none;
      }}
      @page {{ margin: 0.6in; }}
    }}
  </style>
</head>
<body>
  {toolbar_html}
  <main>
    <header class="memo-header">
      <div class="kicker">they own WHAT?? · Source-Backed Investigative Dossier</div>
      <h1>{title}</h1>
      <p class="subtitle">{subtitle}</p>
      <div class="meta-line">
        Compiled {compiled} · Interactive Portfolio &amp; Primary Record Links: <a href="{share_url}">{share_url}</a>
      </div>
    </header>
    <section class="kpi-grid" aria-label="Portfolio summary metrics">
      {kpi_html}
    </section>
    {body_html}
  </main>
  {print_script}
</body>
</html>"""
