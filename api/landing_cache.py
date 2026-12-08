"""
api/landing_cache.py
====================
Daily pre-computed & persisted cache for the landing page snapshot and city summaries.
Eliminates 35+ per-visit database scans by storing a slim, source-only snapshot in
PostgreSQL `kv_cache` (24-hour TTL with stale-while-revalidate background refresh).
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime as dt
import decimal
import json
import logging
import os
import threading
import time
from typing import Any, Dict, Iterable, List, Tuple

import psycopg2
from psycopg2.extras import RealDictCursor

import api.db as db_module

logger = logging.getLogger("landing-cache")

LANDING_CACHE_KEY = "landing_snapshot:v1"
DAILY_TTL_SECONDS = 86400  # 24 hours
MEMORY_CHECK_TTL_SECONDS = 15  # Re-check DB created_at every 15s so rebuilds appear immediately

DATASET_KEY_TO_CITY_PREFIX = {
    "NY": "ny",
    "DC": "dc",
    "BALTIMORE": "baltimore",
    "DETROIT": "detroit",
    "PHILADELPHIA": "philadelphia",
    "NJ": "nj",
    "MA": "ma",
    "FL": "fl",
    "IL": "il",
    "CA": "ca",
    "MN": "mn",
    "MT": "mt",
    "OH": "oh",
    "CO": "co",
    "VT": "vt",
    "WI": "wi",
    "NC": "nc",
    "AR": "ar",
    "VA": "va",
}

CODE_CASE_DATASET_KEYS = {
    "CT", "NY", "MA", "FL", "IL", "CA", "MN", "DC", "DETROIT", "BALTIMORE", "PHILADELPHIA",
}
EVICTION_DATASET_KEYS = {
    "CT", "NY", "CA", "BALTIMORE",
}

_LOCK = threading.Lock()
_REFRESH_INFLIGHT = False
_MEM_SNAPSHOT: Dict[str, Any] | None = None
_MEM_TS: float = 0.0


def _json_default(obj: Any) -> Any:
    if isinstance(obj, decimal.Decimal):
        return float(obj)
    if isinstance(obj, (dt.datetime, dt.date)):
        return obj.isoformat()
    return str(obj)


def _ensure_kv_table(cur) -> None:
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS kv_cache (
            key text PRIMARY KEY,
            value jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT NOW()
        )
        """
    )


def _table_exists(cur, table_name: str) -> bool:
    cur.execute(
        """
        SELECT 1
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relname = %s
          AND c.relkind IN ('r', 'm', 'p', 'v')
        LIMIT 1
        """,
        (table_name,),
    )
    return cur.fetchone() is not None


def _slim_network_row(net: Dict[str, Any]) -> Dict[str, Any]:
    """Keep only fields rendered by DatasetLanding cards/tooltips to keep payload tiny."""
    keep_keys = (
        "network_key",
        "network_id",
        "id",
        "entity_id",
        "entity_name",
        "primary_entity_name",
        "display_name",
        "operator_name",
        "operator_basis",
        "representative_human_name",
        "primary_hq_address",
        "label",
        "sublabel",
        "property_count",
        "value",
        "building_count",
        "business_count",
        "network_business_count",
        "linked_business_count",
        "unit_count",
        "total_assessed_value",
        "open_violations",
        "open_violations_c",
        "total_violations",
        "violation_count",
        "eviction_count",
        "evictions_total",
    )
    return {k: net[k] for k in keep_keys if k in net and net[k] is not None}


def _code_case_val(net: Dict[str, Any]) -> int:
    for field in ("violation_count", "total_violations", "open_violations"):
        val = net.get(field)
        try:
            n = int(val)
            if n > 0:
                return n
        except (TypeError, ValueError):
            continue
    return 0


_SORT_COL_TO_SORT_BY: Dict[str, str] = {
    "building_count": "buildings",
    "unit_count": "units",
    "display_name": "name",
    "open_violations": "open_violations",
    "total_violations": "code_cases",
    "evictions_total": "evictions",
    "tax_delinquent_buildings": "tax_delinquent",
}


def _parse_top_nets_cache_key(cache_key: str, expected_city: str) -> Dict[str, Any] | None:
    """Parse `city_top_nets:v4:{city}:{sort_col}:{limit}:{min_b}:{inst}:{typ}` into kwargs."""
    parts = cache_key.split(":")
    if len(parts) < 8 or parts[0] != "city_top_nets" or parts[1] != "v4" or parts[2] != expected_city:
        return None
    try:
        sort_col = parts[3]
        limit = max(1, min(int(parts[4]), 100))
        min_buildings = max(0, min(int(parts[5]), 1000))
        include_inst = bool(int(parts[6]))
        typ = ":".join(parts[7:])
    except (TypeError, ValueError):
        return None
    return {
        "limit": limit,
        "min_buildings": min_buildings,
        "sort_by": _SORT_COL_TO_SORT_BY.get(sort_col, "buildings"),
        "include_institutional": include_inst,
        "owner_typology": None if not typ or typ == "all" else typ,
    }


def invalidate_and_refresh_city_caches(
    conn,
    cities: Iterable[str] | str,
    *,
    refresh_stats: bool = True,
    refresh_top_networks: bool = True,
) -> Dict[str, Any]:
    """Mark completeness/city kv_cache rows stale-while-revalidate, then eagerly recompute city caches."""
    raw_list = [cities] if isinstance(cities, str) else list(cities or [])
    normalized = list(dict.fromkeys(str(c).strip().lower() for c in raw_list if str(c).strip()))
    summary: Dict[str, Any] = {"cities": normalized, "stats_refreshed": [], "top_nets_refreshed": {}}
    if not normalized or conn is None:
        return summary

    existing_top_keys: Dict[str, List[str]] = {}
    try:
        with conn.cursor() as cur:
            _ensure_kv_table(cur)
            for c in normalized:
                if refresh_top_networks:
                    cur.execute(
                        "SELECT key FROM kv_cache WHERE key LIKE %s ORDER BY key LIMIT 8",
                        (f"city_top_nets:v4:{c}:%",),
                    )
                    existing_top_keys[c] = [r[0] for r in cur.fetchall() if r and r[0]]
                cur.execute(
                    """
                    UPDATE kv_cache
                    SET created_at = NOW() - INTERVAL '25 hours'
                    WHERE key IN ('completeness_matrix', %s, %s)
                       OR key LIKE %s
                       OR key LIKE %s
                    """,
                    (
                        f"city_stats:v2:{c}",
                        f"city_stats:v1:{c}",
                        f"city_top_nets:%:{c}:%",
                        f"monitor_non_ct:%:{c}:%",
                    ),
                )
        conn.commit()
    except Exception as exc:
        logger.debug("kv_cache stale mark skipped for %s: %s", normalized, exc)
        try:
            conn.rollback()
        except Exception:
            pass
        return summary

    if not refresh_stats and not refresh_top_networks:
        return summary

    try:
        from api.city_routes import VALID_CITIES, city_stats, city_top_networks, using_connection
    except Exception as exc:
        logger.debug("city_routes import skipped during cache refresh: %s", exc)
        return summary

    with using_connection(conn):
        for c in normalized:
            if c not in VALID_CITIES:
                continue
            try:
                with conn.cursor() as cur:
                    ready = _table_exists(cur, f"{c}_properties") and _table_exists(cur, f"{c}_networks")
                conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                ready = False
            if not ready:
                continue

            if refresh_stats:
                try:
                    city_stats(c, force_refresh=True)
                    summary["stats_refreshed"].append(c)
                except Exception as exc:
                    logger.warning("Eager city_stats refresh failed for %s: %s", c, exc)
                    try:
                        conn.rollback()
                    except Exception:
                        pass

            if refresh_top_networks and existing_top_keys.get(c):
                refreshed_keys = 0
                for key in existing_top_keys[c]:
                    kwargs = _parse_top_nets_cache_key(key, c)
                    if not kwargs:
                        continue
                    try:
                        city_top_networks(c, force_refresh=True, **kwargs)
                        refreshed_keys += 1
                    except Exception as exc:
                        logger.warning("Eager city_top_networks refresh failed for %s (%s): %s", c, key, exc)
                        try:
                            conn.rollback()
                        except Exception:
                            pass
                if refreshed_keys:
                    summary["top_nets_refreshed"][c] = refreshed_keys

    return summary


def build_and_store_landing_snapshot(conn=None) -> Dict[str, Any]:
    """Recompute the full landing snapshot from loaded source tables and persist to kv_cache."""
    global _MEM_SNAPSHOT, _MEM_TS
    t0 = time.time()

    own_conn = False
    if conn is None:
        if db_module.db_pool is not None:
            conn = db_module.db_pool.getconn()
            use_pool = True
        else:
            db_url = os.environ.get("DATABASE_URL")
            if not db_url:
                raise RuntimeError("DATABASE_URL is not configured")
            conn = psycopg2.connect(db_url)
            use_pool = False
        own_conn = True
    else:
        use_pool = False

    # Ensure db_pool is initialized if running standalone from CLI
    if db_module.db_pool is None:
        db_module.init_db_pool()

    from api.city_routes import VALID_CITIES, city_stats, city_top_networks

    stats_by_dataset: Dict[str, Any] = {}
    top_properties: Dict[str, List[Dict[str, Any]]] = {}
    top_evictions: Dict[str, List[Dict[str, Any]]] = {}
    top_code: Dict[str, List[Dict[str, Any]]] = {}

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            _ensure_kv_table(cur)

            # 1. Connecticut summary + top-3 rankings
            try:
                from api.main import _calculate_ct_dashboard_summary, get_landlord_monitor

                cur.execute(
                    """
                    SELECT value
                    FROM kv_cache
                    WHERE key = 'dashboard_summary:v2:ct:STATEWIDE'
                      AND created_at > NOW() - INTERVAL '24 hours'
                    """
                )
                ct_cached = cur.fetchone()
                if ct_cached and ct_cached.get("value"):
                    stats_by_dataset["CT"] = ct_cached["value"]
                else:
                    ct_sum = _calculate_ct_dashboard_summary(cur, "STATEWIDE")
                    stats_by_dataset["CT"] = ct_sum
                    cur.execute(
                        """
                        INSERT INTO kv_cache (key, value, created_at)
                        VALUES ('dashboard_summary:v2:ct:STATEWIDE', %s::jsonb, NOW())
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, created_at = NOW()
                        """,
                        (json.dumps(ct_sum, default=_json_default),),
                    )

                if _table_exists(cur, "cached_insights"):
                    cur.execute(
                        """
                        SELECT network_id, network_name AS entity_name, primary_entity_id AS entity_id,
                               primary_entity_name, property_count, business_count, linked_business_count,
                               unit_count, total_assessed_value
                        FROM cached_insights
                        WHERE UPPER(title) = 'STATEWIDE'
                        ORDER BY property_count DESC, unit_count DESC
                        LIMIT 3
                        """
                    )
                    top_properties["CT"] = [_slim_network_row(dict(r)) for r in cur.fetchall()]

                try:
                    ct_ev = get_landlord_monitor(city="STATEWIDE", dimension="network", sort_by="evictions", conn=conn)
                    if isinstance(ct_ev, list):
                        top_evictions["CT"] = [_slim_network_row(r) for r in ct_ev[:3]]
                except Exception as exc:
                    logger.warning("CT eviction top-3 snapshot warning: %s", exc)

                try:
                    ct_cd = get_landlord_monitor(city="STATEWIDE", dimension="network", sort_by="violations", conn=conn)
                    if isinstance(ct_cd, list):
                        ranked_cd = sorted(ct_cd, key=_code_case_val, reverse=True)
                        top_code["CT"] = [_slim_network_row(r) for r in ranked_cd if _code_case_val(r) > 0][:3]
                except Exception as exc:
                    logger.warning("CT code top-3 snapshot warning: %s", exc)
            except Exception as exc:
                logger.warning("CT snapshot section failed: %s", exc)

            # 2. All Multi-City & Statewide Explorer Datasets (parallelized across pool connections)
            active_datasets: List[Tuple[str, str]] = [
                (dataset_key, prefix)
                for dataset_key, prefix in DATASET_KEY_TO_CITY_PREFIX.items()
                if _table_exists(cur, f"{prefix}_networks") and _table_exists(cur, f"{prefix}_properties")
            ]

        def _compute_single_dataset(item: Tuple[str, str]):
            dataset_key, prefix = item
            d_stats = None
            d_prop: List[Dict[str, Any]] = []
            d_ev: List[Dict[str, Any]] = []
            d_cd: List[Dict[str, Any]] | None = None

            try:
                d_stats = city_stats(prefix, force_refresh=True)
            except Exception as exc:
                logger.warning("Snapshot stats failed for %s (%s): %s", dataset_key, prefix, exc)

            try:
                nets_prop = city_top_networks(
                    prefix, limit=3, min_buildings=1, sort_by="buildings", include_institutional=False, force_refresh=True
                )
                d_prop = [_slim_network_row(r) for r in nets_prop[:3]]
            except Exception as exc:
                logger.warning("Snapshot portfolio top-3 failed for %s: %s", dataset_key, exc)

            if dataset_key in EVICTION_DATASET_KEYS:
                try:
                    nets_ev = city_top_networks(
                        prefix, limit=3, min_buildings=1, sort_by="evictions", include_institutional=False, force_refresh=True
                    )
                    d_ev = [_slim_network_row(r) for r in nets_ev[:3]]
                except Exception as exc:
                    logger.warning("Snapshot eviction top-3 failed for %s: %s", dataset_key, exc)
            else:
                d_ev = list(d_prop)

            if dataset_key in CODE_CASE_DATASET_KEYS:
                try:
                    nets_cd = city_top_networks(
                        prefix, limit=3, min_buildings=1, sort_by="code_cases", include_institutional=False, force_refresh=True
                    )
                    filtered_cd = [r for r in nets_cd if _code_case_val(r) > 0][:3]
                    d_cd = [_slim_network_row(r) for r in filtered_cd]
                except Exception as exc:
                    logger.warning("Snapshot code top-3 failed for %s: %s", dataset_key, exc)

            return dataset_key, d_stats, d_prop, d_ev, d_cd

        if active_datasets:
            with ThreadPoolExecutor(max_workers=min(3, len(active_datasets))) as pool:
                futures = [pool.submit(_compute_single_dataset, item) for item in active_datasets]
                for fut in as_completed(futures):
                    d_key, d_stats, d_prop, d_ev, d_cd = fut.result()
                    if d_stats is not None:
                        stats_by_dataset[d_key] = d_stats
                    top_properties[d_key] = d_prop
                    top_evictions[d_key] = d_ev
                    if d_cd is not None:
                        top_code[d_key] = d_cd

        standalone_cities: List[Tuple[str, bool]] = []
        landing_prefixes = set(DATASET_KEY_TO_CITY_PREFIX.values())
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            for prefix in sorted(VALID_CITIES):
                if prefix in landing_prefixes:
                    continue
                if _table_exists(cur, f"{prefix}_networks") and _table_exists(cur, f"{prefix}_properties"):
                    standalone_cities.append((prefix, _table_exists(cur, f"{prefix}_bbl_stats")))

        def _warm_standalone_city(item: Tuple[str, bool]) -> None:
            prefix, has_bbl_stats = item
            try:
                city_stats(prefix, force_refresh=True)
            except Exception as exc:
                logger.warning("Standalone warmup stats failed for %s: %s", prefix, exc)
            warm_specs = [("buildings", 15, 2), ("buildings", 12, 1)]
            if has_bbl_stats:
                warm_specs.append(("code_cases", 5, 1))
            for sort_by, lim, min_b in warm_specs:
                try:
                    city_top_networks(
                        prefix, limit=lim, min_buildings=min_b, sort_by=sort_by,
                        include_institutional=False, force_refresh=True,
                    )
                except Exception as exc:
                    logger.warning("Standalone warmup top_nets failed for %s (%s): %s", prefix, sort_by, exc)

        if standalone_cities:
            with ThreadPoolExecutor(max_workers=min(3, len(standalone_cities))) as pool:
                for fut in as_completed([pool.submit(_warm_standalone_city, item) for item in standalone_cities]):
                    fut.result()

        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            snapshot = {
                "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "ttl_seconds": DAILY_TTL_SECONDS,
                "stats_by_dataset": stats_by_dataset,
                "top_networks": {
                    "properties": top_properties,
                    "evictions": top_evictions,
                    "code": top_code,
                },
            }

            cur.execute(
                """
                INSERT INTO kv_cache (key, value, created_at)
                VALUES (%s, %s::jsonb, NOW())
                ON CONFLICT (key) DO UPDATE SET
                    value = EXCLUDED.value,
                    created_at = NOW()
                """,
                (LANDING_CACHE_KEY, json.dumps(snapshot, default=_json_default)),
            )
        conn.commit()

        _MEM_SNAPSHOT = snapshot
        _MEM_TS = time.time()
        logger.info(
            "Built & cached daily landing snapshot (%d datasets) in %.2fs",
            len(stats_by_dataset),
            time.time() - t0,
        )
        return snapshot
    finally:
        if own_conn and conn is not None:
            if use_pool and db_module.db_pool is not None:
                db_module.db_pool.putconn(conn)
            else:
                conn.close()


def trigger_landing_snapshot_refresh_async() -> None:
    global _REFRESH_INFLIGHT
    with _LOCK:
        if _REFRESH_INFLIGHT:
            return
        _REFRESH_INFLIGHT = True

    def _worker():
        global _REFRESH_INFLIGHT
        try:
            build_and_store_landing_snapshot()
        except Exception:
            logger.exception("Background landing snapshot refresh failed")
        finally:
            with _LOCK:
                _REFRESH_INFLIGHT = False

    threading.Thread(target=_worker, daemon=True, name="landing-snapshot-refresh").start()


def get_landing_snapshot(conn, refresh: bool = False) -> Dict[str, Any]:
    global _MEM_SNAPSHOT, _MEM_TS
    now = time.time()

    if not refresh and _MEM_SNAPSHOT is not None and (now - _MEM_TS) < MEMORY_CHECK_TTL_SECONDS:
        return _MEM_SNAPSHOT

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        _ensure_kv_table(cur)
        cur.execute(
            """
            SELECT value, (created_at > NOW() - INTERVAL '24 hours') AS is_fresh
            FROM kv_cache
            WHERE key = %s
            """,
            (LANDING_CACHE_KEY,),
        )
        row = cur.fetchone()
        if row and row.get("value") and not refresh:
            val = row["value"]
            _MEM_SNAPSHOT = val
            _MEM_TS = now
            if not row.get("is_fresh"):
                trigger_landing_snapshot_refresh_async()
            return val

    if not refresh:
        # Never block a live visitor HTTP request on a cold full-country build;
        # kick off async warm-up and return immediately so DatasetLanding can use per-city endpoints.
        trigger_landing_snapshot_refresh_async()
        return {
            "warming": True,
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "ttl_seconds": 10,
            "stats_by_dataset": {},
            "top_networks": {"properties": {}, "evictions": {}, "code": {}},
        }

    return build_and_store_landing_snapshot(conn=conn)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    build_and_store_landing_snapshot()
