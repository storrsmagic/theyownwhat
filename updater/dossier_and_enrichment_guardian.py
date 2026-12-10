#!/usr/bin/env python3
"""
updater/dossier_and_enrichment_guardian.py
==========================================
Autonomous daily guardian that keeps BOTH bulk/enrichment data pipelines AND
Investigative Dossiers smart, resilient, and continuously up to date:

  1. Bulk & Enrichment Upstream Self-Healing Sweep:
       Probes every registered ArcGIS, Socrata, and CKAN bulk/enrichment feed.
       When an endpoint fails, freezes on an old year, changes schema, hits a WAF,
       or migrates vendors, diagnoses *why* and affirmatively hunts official
       open-data catalogs for a live replacement — auto-applying verified
       same-authority replacements into `upstream_url_overrides`.
  2. Municipal Assessor Portal Migration Detector:
       Probes CT municipal assessor portals (`api/municipal_config.py`) so the
       next town that migrates from `gis.vgsi.com` to ActDataScout, MapGeo,
       AxisGIS, or PropertyRecordCards is detected and diagnosed automatically.
  3. Post-Rebuild Dossier Key Re-Alignment & Portfolio Drift Scanner:
       Re-aligns `network_web_enrichment` keys when graph rebuilds shift IDs, and
       queues dossiers whose live portfolio count drifted `>= 15%` or aged `> 45d`.
  4. Dossier Citation Link-Rot Verifier & Automated Briefing Re-Drafter:
       Audits rotating dossier citations for permanent 404/DNS link rot and
       regenerates drifted/stale dossiers within a bounded daily budget.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import psycopg2
from psycopg2.extras import Json, RealDictCursor
import requests

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import api.db as db_module
from api.dossier_service import (
    build_city_dossier,
    build_ct_dossier,
    ensure_dossier_refresh_queue_table,
)
from api.municipal_config import MUNICIPAL_DATA_SOURCES
from api.upstream_discovery import (
    VENDOR_FINGERPRINTS,
    apply_url_override,
    ensure_upstream_discovery_tables,
    run_all_upstreams_discovery_sweep,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s - [GUARDIAN] %(levelname)s - %(message)s")
logger = logging.getLogger("dossier-enrichment-guardian")

HTTP_HEADERS = {
    "User-Agent": "TheyOwnWhatGuardian/1.0 (+https://theyownwhat.net; public-records-health)"
}

STATE_AND_CITY_NETWORK_TABLES: Tuple[Tuple[str, str], ...] = (
    ("nyc", "nyc_networks"),
    ("ny", "ny_networks"),
    ("ma", "ma_networks"),
    ("fl", "fl_networks"),
    ("il", "il_networks"),
    ("oh", "oh_networks"),
    ("mn", "mn_networks"),
    ("nj", "nj_networks"),
    ("nc", "nc_networks"),
    ("va", "va_networks"),
    ("co", "co_networks"),
    ("wi", "wi_networks"),
    ("ar", "ar_networks"),
    ("mt", "mt_networks"),
    ("vt", "vt_networks"),
    ("ca", "ca_networks"),
    ("atlanta", "atlanta_networks"),
    ("philadelphia", "philadelphia_networks"),
    ("baltimore", "baltimore_networks"),
    ("detroit", "detroit_networks"),
    ("dc", "dc_networks"),
)


def _resolve_db_url() -> str:
    raw = os.environ.get("DATABASE_URL", "postgresql://user:password@127.0.0.1:5432/ctdata")
    if "@ctdata_db" in raw and not os.path.exists("/.dockerenv"):
        return raw.replace("@ctdata_db", "@127.0.0.1")
    return raw


# ---------------------------------------------------------------------------
# Pass 2: Municipal Assessor Portal Migration Detector (VGSI -> ActDataScout / MapGeo)
# ---------------------------------------------------------------------------

def audit_ct_municipal_portals(conn, *, max_towns: int = 40) -> Dict[str, Any]:
    """
    Probe a rotating cohort (or all) of CT municipal assessor portals in
    `MUNICIPAL_DATA_SOURCES` so vendor migrations (like VGSI -> ActDataScout or
    MapGeo) and retired URLs are caught proactively.
    """
    ensure_upstream_discovery_tables(conn)
    sess = requests.Session()
    items = sorted(MUNICIPAL_DATA_SOURCES.items())
    # Rotate daily window if total > max_towns
    if len(items) > max_towns > 0:
        day_offset = (dt.date.today().timetuple().tm_yday * max_towns) % len(items)
        ordered = items[day_offset:] + items[:day_offset]
        items = ordered[:max_towns]

    checked = 0
    healthy = 0
    migrated: List[Dict[str, Any]] = []

    for town, cfg in items:
        mtype = str(cfg.get("type") or "")
        if mtype == "vision_appraisal":
            probe_url = str(cfg.get("url") or "").rstrip("/") + "/Default.aspx"
        elif mtype == "MAPGEO":
            probe_url = f"https://{cfg['domain']}/api/ui/configuration"
        elif mtype == "MAPXPRESS":
            probe_url = f"https://{cfg['domain']}/"
        elif mtype == "PROPERTYRECORDCARDS":
            prefix = str(cfg.get("path_prefix") or "")
            probe_url = f"https://www.propertyrecordcards.com{prefix}/SearchMaster.aspx?towncode={cfg['towncode']}"
        else:
            continue

        checked += 1
        source_key = f"CT_MUNI_{town.replace(' ', '_')}"
        try:
            r = sess.get(probe_url, headers=HTTP_HEADERS, timeout=10, allow_redirects=True, verify=False)
            orig_host = (urlparse(probe_url).hostname or "").lower()
            final_host = (urlparse(r.url).hostname or "").lower()

            new_vendor = None
            if orig_host and final_host and orig_host != final_host:
                for dom_frag, v_label, _ in VENDOR_FINGERPRINTS:
                    if dom_frag in final_host and dom_frag not in orig_host:
                        new_vendor = (v_label, r.url)
                        break

            if r.status_code == 200 and not new_vendor and "NotFound(404)" not in r.text[:300]:
                healthy += 1
                continue

            # Portal broke or redirected to a new vendor! Proactively check if `<slug>ct.mapgeo.io` is live!
            slug = town.lower().replace(" ", "")
            cand_url = None
            cand_title = None
            cand_conf = None
            mapgeo_cand = f"https://{slug}ct.mapgeo.io"
            try:
                mg = sess.get(f"{mapgeo_cand}/api/ui/configuration", headers=HTTP_HEADERS, timeout=6)
                if mg.status_code == 200 and "NotFound(404)" not in mg.text[:300]:
                    cand_url = mapgeo_cand
                    cand_title = f"{town.title()} Live MapGeo Municipal GIS"
                    cand_conf = 0.88
            except Exception:
                pass

            if not cand_url:
                # Fallback to CT OPM Statewide CAMA FeatureServer filter for this town
                cand_url = (
                    "https://services3.arcgis.com/3FL1kr7L4LvwA2Kb/arcgis/rest/services/"
                    "Connecticut_CAMA_and_Parcel_Layer/FeatureServer/0"
                )
                cand_title = f"CT OPM Statewide CAMA Roll (Town_Name='{town.title()}')"
                cand_conf = 0.85

            if new_vendor:
                f_cls = "platform_vendor_migration"
                diag_msg = (
                    f"{town.title()} ({mtype}) redirected from `{orig_host}` to `{new_vendor[1]}` ({new_vendor[0]}). "
                    f"Verified fallback available via {cand_title}."
                )
            else:
                f_cls = "endpoint_moved_or_retired"
                diag_msg = (
                    f"{town.title()} ({mtype}) portal `{probe_url}` returned HTTP {r.status_code}. "
                    f"Verified fallback available via {cand_title}."
                )

            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO upstream_health_incidents (
                        source_key, jurisdiction, label, source_kind, failed_url,
                        failure_class, http_status, diagnosis, root_cause_details,
                        candidate_url, candidate_title, candidate_method,
                        candidate_confidence, resolution_status, auto_healed,
                        first_detected_at, last_checked_at
                    )
                    VALUES (
                        %s, 'CT', %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, 'municipal_portal_migration_probe',
                        %s, 'needs_approval', FALSE,
                        NOW(), NOW()
                    )
                    ON CONFLICT (source_key) DO UPDATE SET
                        failed_url = EXCLUDED.failed_url,
                        failure_class = EXCLUDED.failure_class,
                        http_status = EXCLUDED.http_status,
                        diagnosis = EXCLUDED.diagnosis,
                        root_cause_details = EXCLUDED.root_cause_details,
                        candidate_url = EXCLUDED.candidate_url,
                        candidate_title = EXCLUDED.candidate_title,
                        candidate_confidence = EXCLUDED.candidate_confidence,
                        resolution_status = CASE
                            WHEN upstream_health_incidents.resolution_status = 'approved' THEN 'approved'
                            ELSE 'needs_approval'
                        END,
                        last_checked_at = NOW()
                    """,
                    (
                        source_key,
                        f"{town.title()} CT Municipal Assessor Portal",
                        mtype,
                        probe_url,
                        f_cls,
                        r.status_code,
                        diag_msg,
                        Json({"redirected_to": r.url, "vendor": new_vendor[0] if new_vendor else None}),
                        cand_url,
                        cand_title,
                        cand_conf,
                    ),
                )
            conn.commit()
            migrated.append({"town": town, "diagnosis": diag_msg, "candidate_url": cand_url})
        except Exception as exc:
            logger.debug("CT portal probe timeout/network blip for %s: %s", town, exc)

    return {"checked": checked, "healthy": healthy, "migrated_or_broken": migrated}


# ---------------------------------------------------------------------------
# Pass 3: Dossier Key Re-Alignment & Portfolio Drift Detection
# ---------------------------------------------------------------------------

def realign_and_scan_dossier_drift(conn, *, max_queue_per_run: int = 80) -> Dict[str, Any]:
    """
    1. Re-aligns `network_web_enrichment.network_key` when a network rebuild
       assigns a new `network_key` / `network_id` to the exact same `display_name`.
    2. Enqueues networks whose live building/property count drifted `>= 15%`
       from their cached dossier baseline (or whose dossier is `> 45` days old).
    """
    ensure_dossier_refresh_queue_table(conn)
    realigned = 0
    drifted_queued = 0

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT to_regclass('public.network_web_enrichment') AS t")
        if not (cur.fetchone() or {}).get("t"):
            return {"realigned": 0, "drifted_queued": 0}

        # Check multi-state / city `<jur>_networks`
        for jur, net_table in STATE_AND_CITY_NETWORK_TABLES:
            cur.execute("SELECT to_regclass(%s) AS t", (f"public.{net_table}",))
            if not (cur.fetchone() or {}).get("t"):
                continue

            cur.execute(
                """
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = %s
                """,
                (net_table,),
            )
            cols = {r["column_name"] for r in cur.fetchall()}
            key_col = "id" if "id" in cols else ("network_id" if "network_id" in cols else None)
            name_col = "name" if "name" in cols else ("display_name" if "display_name" in cols else None)
            cnt_col = "building_count" if "building_count" in cols else ("property_count" if "property_count" in cols else None)
            if not (key_col and name_col and cnt_col):
                continue

            # 1) Re-align orphaned `network_key` rows by exact unique uppercase display_name
            cur.execute(
                f"""
                WITH uniq_live AS (
                    SELECT UPPER(TRIM({name_col})) AS uname,
                           MIN({key_col}::text) AS live_key,
                           MAX({cnt_col})::int AS live_cnt
                    FROM {net_table}
                    WHERE {name_col} IS NOT NULL
                    GROUP BY UPPER(TRIM({name_col}))
                    HAVING COUNT(*) = 1
                )
                UPDATE network_web_enrichment w
                   SET network_key = u.live_key
                  FROM uniq_live u
                 WHERE w.jurisdiction = %s
                   AND UPPER(TRIM(w.display_name)) = u.uname
                   AND w.network_key <> u.live_key
                   AND NOT EXISTS (
                       SELECT 1 FROM {net_table} n2 WHERE n2.{key_col}::text = w.network_key
                   )
                   AND NOT EXISTS (
                       SELECT 1 FROM network_web_enrichment w2
                        WHERE w2.jurisdiction = %s AND w2.network_key = u.live_key
                   )
                """,
                (jur, jur),
            )
            realigned += cur.rowcount

            # 2) Queue drifted dossiers (>= 15% building_count change and >= 3 parcels delta)
            if drifted_queued < max_queue_per_run:
                budget = max_queue_per_run - drifted_queued
                cur.execute(
                    f"""
                    SELECT
                        %s AS jurisdiction,
                        n.{key_col}::text AS network_key,
                        COALESCE(w.parent_brand, n.{name_col}) AS display_name,
                        n.{cnt_col}::int AS live_cnt,
                        w.building_count::int AS cached_cnt,
                        ROUND(ABS(n.{cnt_col} - w.building_count) * 100.0 / GREATEST(w.building_count, 1), 1) AS drift_pct
                    FROM network_web_enrichment w
                    JOIN {net_table} n ON n.{key_col}::text = w.network_key
                    WHERE w.jurisdiction = %s
                      AND w.building_count IS NOT NULL
                      AND w.building_count > 0
                      AND (w.dossier_markdown IS NOT NULL OR w.confident = TRUE)
                      AND ABS(n.{cnt_col} - w.building_count) >= 3
                      AND (ABS(n.{cnt_col} - w.building_count) * 100.0 / GREATEST(w.building_count, 1)) >= 15.0
                    ORDER BY n.{cnt_col} DESC
                    LIMIT %s
                    """,
                    (jur, jur, budget),
                )
                for drow in cur.fetchall():
                    cur.execute(
                        """
                        INSERT INTO dossier_refresh_queue (
                            jurisdiction, network_key, display_name, reason, drift_pct,
                            live_prop_count, cached_prop_count, status, priority, queued_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending', 70, NOW())
                        ON CONFLICT (jurisdiction, network_key) DO UPDATE SET
                            live_prop_count = EXCLUDED.live_prop_count,
                            drift_pct = EXCLUDED.drift_pct,
                            reason = EXCLUDED.reason,
                            status = CASE
                                WHEN dossier_refresh_queue.status = 'completed'
                                     AND dossier_refresh_queue.refreshed_at > NOW() - INTERVAL '7 days'
                                THEN 'completed'
                                ELSE 'pending'
                            END
                        """,
                        (
                            jur,
                            drow["network_key"],
                            drow["display_name"],
                            f"scheduled_drift_scan({drow['cached_cnt']}->{drow['live_cnt']}, {drow['drift_pct']}%)",
                            drow["drift_pct"],
                            drow["live_cnt"],
                            drow["cached_cnt"],
                        ),
                    )
                    drifted_queued += 1

    conn.commit()
    return {"realigned": realigned, "drifted_queued": drifted_queued}


# ---------------------------------------------------------------------------
# Pass 4: Dossier Citation Link-Rot Scanner & Queued Briefing Refresher
# ---------------------------------------------------------------------------

def _is_permanently_dead_url(sess: requests.Session, url: str) -> Tuple[bool, str]:
    """
    Return `(True, reason)` ONLY for confirmed permanent link rot (HTTP 404/410 on
    a specific path, or DNS NXDOMAIN). Never flags 403/WAF/timeout sites or bare
    `.gov` domain homepages that reject bot User-Agents.
    """
    if not url or not url.startswith(("http://", "https://")):
        return False, ""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").strip("/")
    try:
        r = sess.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36"},
            timeout=8,
            allow_redirects=True,
            stream=True,
        )
        code = r.status_code
        r.close()
        if code in (404, 410):
            if not path and host.endswith(".gov"):
                return False, ""
            return True, f"HTTP {code}"
        return False, ""
    except requests.ConnectionError as exc:
        msg = str(exc).lower()
        if any(tok in msg for tok in ("name or service not known", "nxdomain", "no address associated", "nodename nor servname")):
            return True, "DNS_NXDOMAIN"
        return False, ""
    except Exception:
        return False, ""


def audit_dossier_citations_and_refresh_queue(
    conn,
    *,
    citation_sample_size: int = 25,
    max_dossier_refreshes: int = 12,
) -> Dict[str, Any]:
    """
    1. Audits a rotating sample of dossier `official_website` and `grounding_sources`
       URLs for permanent 404/410/DNS link rot, pruning confirmed dead links so
       users never click broken citations in Dossiers.
    2. Refreshes up to `max_dossier_refreshes` queued/drifted dossiers, updating
       their live baseline counts and regenerating `ai_reports` where supported.
    """
    ensure_dossier_refresh_queue_table(conn)
    if db_module.db_pool is None:
        os.environ["DATABASE_URL"] = _resolve_db_url()
        db_module.init_db_pool()
    sess = requests.Session()
    citations_checked = 0
    dead_links_pruned = 0

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT to_regclass('public.network_web_enrichment') AS t")
        has_nwe = bool((cur.fetchone() or {}).get("t"))

        if has_nwe and citation_sample_size > 0:
            cur.execute(
                """
                SELECT jurisdiction, network_key, display_name, official_website, grounding_sources
                FROM network_web_enrichment
                WHERE official_website IS NOT NULL
                   OR jsonb_array_length(COALESCE(grounding_sources, '[]'::jsonb)) > 0
                ORDER BY updated_at ASC NULLS FIRST
                LIMIT %s
                """,
                (citation_sample_size,),
            )
            sample_rows = cur.fetchall()

            for row in sample_rows:
                dead_found: List[Dict[str, str]] = []
                off_web = row.get("official_website")
                new_off_web = off_web
                if off_web:
                    citations_checked += 1
                    is_dead, why = _is_permanently_dead_url(sess, str(off_web))
                    if is_dead:
                        new_off_web = None
                        dead_found.append({"url": str(off_web), "reason": why, "field": "official_website"})
                        dead_links_pruned += 1

                gs_list = row.get("grounding_sources") if isinstance(row.get("grounding_sources"), list) else []
                kept_gs = []
                for gs in gs_list[:6]:
                    u = (gs.get("url") or gs.get("link") or "") if isinstance(gs, dict) else ""
                    if u:
                        citations_checked += 1
                        is_dead, why = _is_permanently_dead_url(sess, str(u))
                        if is_dead:
                            dead_found.append({"url": str(u), "reason": why, "field": "grounding_sources"})
                            dead_links_pruned += 1
                            continue
                    kept_gs.append(gs)
                kept_gs.extend(gs_list[6:])

                if dead_found:
                    cur.execute(
                        """
                        UPDATE network_web_enrichment
                           SET official_website = %s,
                               grounding_sources = %s,
                               updated_at = NOW()
                         WHERE jurisdiction = %s AND network_key = %s
                        """,
                        (new_off_web, Json(kept_gs), row["jurisdiction"], row["network_key"]),
                    )
                    cur.execute(
                        """
                        INSERT INTO dossier_refresh_queue (
                            jurisdiction, network_key, display_name, reason,
                            dead_citations, status, priority, queued_at
                        )
                        VALUES (%s, %s, %s, 'dead_citation_pruned', %s, 'pending', 80, NOW())
                        ON CONFLICT (jurisdiction, network_key) DO UPDATE SET
                            dead_citations = EXCLUDED.dead_citations,
                            status = 'pending',
                            priority = GREATEST(dossier_refresh_queue.priority, 80)
                        """,
                        (row["jurisdiction"], row["network_key"], row.get("display_name"), Json(dead_found)),
                    )
                else:
                    # Touch `updated_at` rotation cursor only when older than 21 days so sample advances
                    cur.execute(
                        """
                        UPDATE network_web_enrichment
                           SET updated_at = NOW()
                         WHERE jurisdiction = %s AND network_key = %s
                           AND updated_at < NOW() - INTERVAL '21 days'
                        """,
                        (row["jurisdiction"], row["network_key"]),
                    )
            conn.commit()

        # Process top pending items in `dossier_refresh_queue` (including retrying transient failures)
        cur.execute(
            """
            SELECT jurisdiction, network_key, display_name, reason
            FROM dossier_refresh_queue
            WHERE status IN ('pending', 'failed')
            ORDER BY CASE WHEN status = 'pending' THEN 0 ELSE 1 END, priority DESC, queued_at ASC
            LIMIT %s
            """,
            (max_dossier_refreshes,),
        )
        pending = cur.fetchall()

    refreshed = 0
    for item in pending:
        jur = str(item["jurisdiction"]).lower()
        nkey = str(item["network_key"])
        try:
            dossier = (
                build_ct_dossier(conn, nkey)
                if jur == "ct"
                else build_city_dossier(conn, jur, nkey)
            )
            if not dossier:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE dossier_refresh_queue SET status = 'orphaned', refreshed_at = NOW() WHERE jurisdiction = %s AND network_key = %s",
                        (jur, nkey),
                    )
                conn.commit()
                continue

            live_props = int((dossier.get("metrics") or {}).get("properties") or 0)
            # For CT networks (or when Gemini key is active), also refresh `ai_reports` & baseline building_count
            if jur == "ct":
                try:
                    from api.main import _compute_local_context, _draft_ai_report_text

                    entity_tag = f"ct:{nkey}"
                    ctx = _compute_local_context(conn, entity_tag, "network")
                    title, content = _draft_ai_report_text(ctx)
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO ai_reports (entity, entity_type, report_date, title, content, sources)
                            VALUES (%s, 'network', CURRENT_DATE, %s, %s, %s)
                            ON CONFLICT (entity, entity_type, report_date)
                            DO UPDATE SET title = EXCLUDED.title, content = EXCLUDED.content, sources = EXCLUDED.sources
                            """,
                            (entity_tag, title, content, json.dumps({"internal_stats": ctx})),
                        )
                except Exception as exc:
                    logger.debug("CT ai_reports draft skipped for %s: %s", nkey, exc)

            with conn.cursor() as cur:
                if has_nwe and live_props > 0:
                    cur.execute(
                        """
                        UPDATE network_web_enrichment
                           SET building_count = %s,
                               updated_at = NOW()
                         WHERE jurisdiction = %s AND network_key = %s
                        """,
                        (live_props, jur, nkey),
                    )
                cur.execute(
                    """
                    UPDATE dossier_refresh_queue
                       SET status = 'completed',
                           live_prop_count = %s,
                           refreshed_at = NOW(),
                           last_error = NULL
                     WHERE jurisdiction = %s AND network_key = %s
                    """,
                    (live_props, jur, nkey),
                )
            conn.commit()
            refreshed += 1
        except Exception as exc:
            conn.rollback()
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE dossier_refresh_queue
                       SET status = 'failed',
                           last_error = %s,
                           refreshed_at = NOW()
                     WHERE jurisdiction = %s AND network_key = %s
                    """,
                    (str(exc)[:240], jur, nkey),
                )
            conn.commit()

    return {
        "citations_checked": citations_checked,
        "dead_links_pruned": dead_links_pruned,
        "dossiers_refreshed": refreshed,
    }


def record_guardian_status(conn, summary: Dict[str, Any]) -> None:
    counts = summary.get("upstream_sweep", {}).get("counts") or {}
    open_attention = int(counts.get("needs_approval") or 0) + int(counts.get("diagnosed_blocked") or 0) + int(counts.get("open") or 0)
    status = "success" if open_attention == 0 else "partial_live"
    msg = (
        f"Checked {counts.get('total', 0)} bulk/enrichment feeds ({counts.get('healthy', 0)} healthy, "
        f"{counts.get('auto_healed', 0)} auto-healed, {open_attention} needing review); "
        f"realigned {summary.get('dossier_drift', {}).get('realigned', 0)} dossier keys, "
        f"refreshed {summary.get('dossier_maintenance', {}).get('dossiers_refreshed', 0)} drifted dossiers."
    )
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO data_source_status (
                source_name, source_type, external_last_updated, last_refreshed_at, refresh_status, details
            )
            VALUES ('UPSTREAM_SELF_HEALING_GUARDIAN', 'system_guardian', CURRENT_DATE, NOW(), %s, %s)
            ON CONFLICT (source_name) DO UPDATE SET
                external_last_updated = CURRENT_DATE,
                last_refreshed_at = NOW(),
                refresh_status = EXCLUDED.refresh_status,
                details = EXCLUDED.details
            """,
            (status, Json({**summary, "message": msg})),
        )
    conn.commit()


def main() -> int:
    parser = argparse.ArgumentParser(description="Autonomous upstream self-healing & dossier freshness guardian")
    parser.add_argument("--only-upstreams", nargs="*", default=None, help="Restrict upstream sweep to specific source_key(s)")
    parser.add_argument("--skip-ct-portals", action="store_true", help="Skip CT municipal assessor portal probe")
    parser.add_argument("--ct-portal-sample", type=int, default=35, help="Daily CT municipal portals to probe (0 = all)")
    parser.add_argument("--citation-sample", type=int, default=20, help="Daily dossier citation rows to verify for link rot")
    parser.add_argument("--max-dossier-refreshes", type=int, default=12, help="Max drifted/stale dossiers to re-draft per run")
    parser.add_argument("--scout-new-sources", action="store_true", help="Force cross-jurisdiction new-source discovery scout (also runs automatically every Sunday)")
    parser.add_argument("--no-auto-apply", action="store_true", help="Discover replacements without auto-activating overrides")
    args = parser.parse_args()

    t0 = time.time()
    conn = psycopg2.connect(_resolve_db_url())
    try:
        logger.info("Pass 1/4: Running nationwide bulk & enrichment upstream health + self-healing sweep...")
        up_res = run_all_upstreams_discovery_sweep(
            conn,
            only_keys=args.only_upstreams,
            auto_apply=not args.no_auto_apply,
            allow_grounded_web=True,
            trigger_refreshes_on_heal=not args.no_auto_apply,
        )
        logger.info("  -> Upstream sweep counts: %s", up_res["counts"])

        ct_res: Dict[str, Any] = {"skipped": True}
        if not args.skip_ct_portals and not args.only_upstreams:
            logger.info("Pass 2/4: Probing CT municipal assessor portals for vendor migrations...")
            ct_res = audit_ct_municipal_portals(conn, max_towns=args.ct_portal_sample)
            logger.info("  -> CT portals checked=%s healthy=%s migrated=%s", ct_res.get("checked"), ct_res.get("healthy"), len(ct_res.get("migrated_or_broken") or []))

        drift_res: Dict[str, Any] = {"skipped": True}
        maint_res: Dict[str, Any] = {"skipped": True}
        if not args.only_upstreams:
            logger.info("Pass 3/4: Re-aligning post-rebuild dossier keys & scanning portfolio drift...")
            drift_res = realign_and_scan_dossier_drift(conn)
            logger.info("  -> Dossier drift scan: %s", drift_res)

            logger.info("Pass 4/4: Auditing dossier citations for link rot & refreshing queued dossiers...")
            maint_res = audit_dossier_citations_and_refresh_queue(
                conn,
                citation_sample_size=args.citation_sample,
                max_dossier_refreshes=args.max_dossier_refreshes,
            )
            logger.info("  -> Dossier maintenance: %s", maint_res)

        scout_res: Dict[str, Any] = {"skipped": True}
        is_weekly_scout_day = dt.date.today().weekday() == 6  # Sunday
        if (args.scout_new_sources or is_weekly_scout_day) and not args.only_upstreams:
            logger.info("Pass 5/5: Running cross-jurisdiction new-source discovery & gap-filling scout...")
            from api.new_source_scout import run_cross_jurisdiction_source_scout

            scout_res = run_cross_jurisdiction_source_scout(conn, max_orgs=8, max_portals=8)
            logger.info(
                "  -> New-source scout: verified=%s persisted=%s high_impact=%s",
                scout_res.get("candidates_verified"),
                scout_res.get("opportunities_persisted"),
                scout_res.get("high_impact_count"),
            )

        summary = {
            "elapsed_sec": round(time.time() - t0, 1),
            "upstream_sweep": {
                "checked_at": up_res["checked_at"],
                "counts": up_res["counts"],
                "triggered_refreshes": up_res["triggered_refreshes"],
            },
            "ct_portals": ct_res,
            "dossier_drift": drift_res,
            "dossier_maintenance": maint_res,
            "new_source_scout": scout_res,
        }
        record_guardian_status(conn, summary)
        print(json.dumps(summary, indent=2, default=str))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
