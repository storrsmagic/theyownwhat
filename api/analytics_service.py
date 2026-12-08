import os
import time
import json
import hashlib
import urllib.request
import urllib.error
import psycopg2
from psycopg2.extras import RealDictCursor
from datetime import datetime, timezone, timedelta
from typing import Tuple, Optional, Dict, Any
import logging

logger = logging.getLogger("uvicorn.error")

DB_URL = os.environ.get("DATABASE_URL", "postgresql://user:password@ctdata_db:5432/ctdata")
UMAMI_DB_URL = os.environ.get("UMAMI_DATABASE_URL", "postgresql://umami:umami_pass_2024@analytics-db-1:5432/umami")
TENANT_TOOLKIT_WEBSITE_ID = "8c457a59-560f-4373-916b-9f5575d5dca3"
GA4_PROPERTY_ID = os.environ.get("GA4_PROPERTY_ID", "553638487").strip()
THEYOWNWHAT_GA4_PROPERTY_ID = os.environ.get("THEYOWNWHAT_GA4_PROPERTY_ID", "540138882").strip()
GA4_SERVICE_ACCOUNT_FILE = os.environ.get("GA4_SERVICE_ACCOUNT_FILE", "/app/renter-help-ga4-key.json").strip()
_GA4_CACHE: Dict[Tuple[str, int], Tuple[float, Dict[str, Any]]] = {}
_GA4_CACHE_TTL_SECONDS = 60.0
_GA4_CREDS = None

def get_umami_connection():
    try:
        return psycopg2.connect(UMAMI_DB_URL, connect_timeout=2)
    except Exception as e:
        logger.warning(f"Could not connect to Umami database: {e}")
        return None

def log_custom_event(payload: dict, client_ip: str, user_agent: str):
    """Logs an explicit event (e.g. from renter.help / Tenant Toolkit client)."""
    try:
        app_name = payload.get("app", "renter_help")
        event_type = payload.get("event_type", "page_view")
        path = payload.get("path", "/")
        search_query = payload.get("search_query") or payload.get("query")
        entity_target = payload.get("feature_name") or payload.get("entity_target")
        city = payload.get("city")
        is_mobile = bool(payload.get("is_mobile") or "mobile" in user_agent.lower() or "iphone" in user_agent.lower() or "android" in user_agent.lower())
        
        today_str = datetime.now(timezone.utc).date().isoformat()
        session_hash = hashlib.sha256(f"{today_str}:{client_ip}:{user_agent}".encode()).hexdigest()[:32]
        
        conn = psycopg2.connect(DB_URL)
        try:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO local_analytics (
                        session_hash, city, event_type, path, search_query, entity_target,
                        user_agent, is_mobile, is_bot, visitor_ip, app
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (
                    session_hash, city, event_type, path, search_query, entity_target,
                    user_agent, is_mobile, False, client_ip, app_name
                ))
                conn.commit()
        finally:
            conn.close()
        return {"status": "ok", "logged": True}
    except Exception as e:
        logger.warning(f"log_custom_event error: {e}")
        return {"status": "error", "message": str(e)}

def get_theyownwhat_analytics(cur, minutes: int):
    # Active sessions in last 5 minutes
    cur.execute("""
        SELECT COUNT(DISTINCT session_hash) as active_now, COUNT(*) as requests_now
        FROM local_analytics
        WHERE timestamp >= NOW() - INTERVAL '5 minutes' 
          AND is_bot = false
          AND (app = 'theyownwhat' OR app IS NULL)
          AND path NOT LIKE '%%analytics%%'
    """)
    active_now_row = cur.fetchone() or {}

    # Active sessions in last 30 minutes
    cur.execute("""
        SELECT COUNT(DISTINCT session_hash) as active_30m
        FROM local_analytics
        WHERE timestamp >= NOW() - INTERVAL '30 minutes' 
          AND is_bot = false
          AND (app = 'theyownwhat' OR app IS NULL)
          AND path NOT LIKE '%%analytics%%'
    """)
    active_30m_row = cur.fetchone() or {}

    # Overview stats for selected timeframe
    cur.execute("""
        SELECT 
            COUNT(*) as total_requests,
            COUNT(DISTINCT session_hash) as unique_sessions,
            COUNT(DISTINCT CASE WHEN (
                is_bot = false 
                AND user_agent NOT ILIKE '%%python%%' 
                AND user_agent NOT ILIKE '%%urllib%%' 
                AND user_agent NOT ILIKE '%%curl%%'
                AND visitor_city != 'Localhost (Dev)'
            ) THEN session_hash END) as unique_human_users,
            COUNT(CASE WHEN (
                is_bot = true 
                OR user_agent ILIKE '%%python%%' 
                OR user_agent ILIKE '%%urllib%%' 
                OR user_agent ILIKE '%%curl%%'
                OR visitor_city = 'Localhost (Dev)'
            ) THEN 1 END) as bot_requests,
            COUNT(CASE WHEN is_mobile = true THEN 1 END) as mobile_requests,
            COUNT(CASE WHEN (event_type = 'search' OR path LIKE '%%search%%' OR path LIKE '%%autocomplete%%') THEN 1 END) as search_count,
            COUNT(CASE WHEN event_type = 'property_view' THEN 1 END) as property_views,
            COUNT(CASE WHEN event_type = 'network_view' THEN 1 END) as network_views
        FROM local_analytics
        WHERE timestamp >= NOW() - INTERVAL '%s minutes'
          AND (app = 'theyownwhat' OR app IS NULL)
          AND path NOT LIKE '%%analytics%%'
    """, (minutes,))
    summary_row = cur.fetchone() or {}

    # Live Event Feed
    cur.execute("""
        SELECT 
            id,
            timestamp,
            session_hash,
            city,
            event_type,
            path,
            search_query,
            entity_target,
            user_agent,
            is_mobile,
            is_bot,
            visitor_ip,
            COALESCE(visitor_city, '(Unknown)') as visitor_city,
            COALESCE(visitor_region, '') as visitor_region,
            COALESCE(visitor_country, '') as visitor_country,
            COALESCE(app, 'theyownwhat') as app
        FROM local_analytics
        WHERE (app = 'theyownwhat' OR app IS NULL)
          AND path NOT LIKE '%%analytics%%'
        ORDER BY timestamp DESC
        LIMIT 60
    """)
    events = cur.fetchall()

    formatted_events = []
    for ev in events:
        ua = ev.get("user_agent") or ""
        ua_lower = ua.lower()
        
        is_test_tool = any(tool in ua_lower for tool in [
            "python", "urllib", "requests", "aiohttp", "httpx", "curl", "wget", 
            "testclient", "pytest", "postman", "insomnia"
        ]) or (ev.get("visitor_city") == "Localhost (Dev)" and (ev.get("is_bot") or not ua))

        bot_name = None
        traffic_category = "human"
        if is_test_tool:
            traffic_category = "test"
            if "python" in ua_lower or "urllib" in ua_lower: bot_name = "Python Test Runner"
            elif "curl" in ua_lower: bot_name = "curl CLI Test"
            else: bot_name = "Automated Test Script"
        elif ev.get("is_bot"):
            traffic_category = "bot"
            if "googlebot" in ua_lower: bot_name = "Googlebot"
            elif "bingbot" in ua_lower: bot_name = "Bingbot"
            else: bot_name = "Bot / Web Crawler"

        formatted_events.append({
            "id": ev["id"],
            "timestamp": ev["timestamp"].isoformat() if ev["timestamp"] else None,
            "session_hash": ev["session_hash"],
            "app": "theyownwhat",
            "city": ev["city"],
            "event_type": ev["event_type"],
            "path": ev["path"],
            "search_query": ev["search_query"],
            "entity_target": ev["entity_target"],
            "user_agent": ua,
            "is_mobile": ev["is_mobile"],
            "is_bot": ev["is_bot"] or is_test_tool,
            "traffic_category": traffic_category,
            "bot_name": bot_name,
            "visitor_ip": ev["visitor_ip"],
            "visitor_city": ev["visitor_city"],
            "visitor_region": ev["visitor_region"],
            "visitor_country": ev["visitor_country"],
        })

    # Geographic Location Breakdown
    cur.execute("""
        SELECT 
            COALESCE(visitor_city, '(Unknown)') as city,
            COALESCE(visitor_region, '') as region,
            COALESCE(visitor_country, '') as country,
            COUNT(DISTINCT session_hash) as unique_sessions,
            COUNT(*) as total_requests
        FROM local_analytics
        WHERE timestamp >= NOW() - INTERVAL '%s minutes'
          AND (app = 'theyownwhat' OR app IS NULL)
          AND is_bot = false
          AND user_agent NOT ILIKE '%%python%%'
          AND user_agent NOT ILIKE '%%urllib%%'
          AND user_agent NOT ILIKE '%%curl%%'
          AND path NOT LIKE '%%analytics%%'
        GROUP BY visitor_city, visitor_region, visitor_country
        ORDER BY unique_sessions DESC, total_requests DESC
        LIMIT 25
    """, (minutes,))
    geo_locations = [dict(r) for r in cur.fetchall()]

    # Dataset Breakdown
    cur.execute("""
        SELECT 
            city as dataset,
            COUNT(DISTINCT session_hash) as unique_sessions,
            COUNT(*) as total_requests,
            COUNT(CASE WHEN (event_type = 'search' OR path LIKE '%%search%%' OR path LIKE '%%autocomplete%%') THEN 1 END) as searches
        FROM local_analytics
        WHERE timestamp >= NOW() - INTERVAL '%s minutes'
          AND (app = 'theyownwhat' OR app IS NULL)
          AND path NOT LIKE '%%analytics%%'
        GROUP BY city
        ORDER BY unique_sessions DESC, total_requests DESC
    """, (minutes,))
    dataset_rows = [dict(r) for r in cur.fetchall()]

    # Top Search Queries
    cur.execute("""
        SELECT 
            TRIM(search_query) as query,
            city,
            COUNT(*) as count,
            COUNT(DISTINCT session_hash) as unique_sessions,
            COUNT(CASE WHEN (
                is_bot = true 
                OR user_agent ILIKE '%%python%%' 
                OR user_agent ILIKE '%%urllib%%' 
                OR user_agent ILIKE '%%requests%%' 
                OR user_agent ILIKE '%%curl%%' 
                OR user_agent ILIKE '%%wget%%'
                OR visitor_city = 'Localhost (Dev)'
            ) THEN 1 END) as automated_count,
            COUNT(CASE WHEN (
                is_bot = false 
                AND user_agent NOT ILIKE '%%python%%' 
                AND user_agent NOT ILIKE '%%urllib%%' 
                AND user_agent NOT ILIKE '%%requests%%' 
                AND user_agent NOT ILIKE '%%curl%%' 
                AND user_agent NOT ILIKE '%%wget%%'
                AND visitor_city != 'Localhost (Dev)'
            ) THEN 1 END) as human_count,
            COUNT(CASE WHEN is_mobile = true THEN 1 END) as mobile_count,
            COUNT(CASE WHEN is_mobile = false THEN 1 END) as desktop_count,
            COALESCE(
                ARRAY_AGG(DISTINCT NULLIF(CONCAT_WS(', ', NULLIF(visitor_city, ''), NULLIF(visitor_region, '')), '')) 
                FILTER (WHERE visitor_city IS NOT NULL AND visitor_city != 'Localhost (Dev)' AND visitor_city != '(Unknown)'),
                ARRAY[]::text[]
            ) as locations,
            MAX(timestamp) as last_seen
        FROM local_analytics
        WHERE timestamp >= NOW() - INTERVAL '%s minutes'
          AND (app = 'theyownwhat' OR app IS NULL)
          AND search_query IS NOT NULL
          AND LENGTH(TRIM(search_query)) > 0
          AND path NOT LIKE '%%analytics%%'
        GROUP BY TRIM(search_query), city
        ORDER BY human_count DESC, count DESC
        LIMIT 40
    """, (minutes,))
    top_searches_rows = cur.fetchall()
    top_searches = [{
        "query": s["query"],
        "city": s["city"],
        "count": s["count"],
        "unique_sessions": s["unique_sessions"],
        "human_count": s["human_count"],
        "automated_count": s["automated_count"],
        "mobile_count": s["mobile_count"],
        "desktop_count": s["desktop_count"],
        "locations": s["locations"] or [],
        "last_seen": s["last_seen"].isoformat() if s["last_seen"] else None,
        "is_automated_only": (s["human_count"] == 0 and s["automated_count"] > 0)
    } for s in top_searches_rows]

    # Bot Breakdown
    cur.execute("""
        SELECT 
            user_agent,
            COUNT(*) as count,
            MAX(timestamp) as last_seen
        FROM local_analytics
        WHERE timestamp >= NOW() - INTERVAL '%s minutes'
          AND (app = 'theyownwhat' OR app IS NULL)
          AND is_bot = true
          AND path NOT LIKE '%%analytics%%'
        GROUP BY user_agent
        ORDER BY count DESC
        LIMIT 20
    """, (minutes,))
    bot_breakdown = [{
        "user_agent": b["user_agent"],
        "count": b["count"],
        "last_seen": b["last_seen"].isoformat() if b["last_seen"] else None
    } for b in cur.fetchall()]

    # Devices
    cur.execute("""
        SELECT 
            CASE 
                WHEN is_bot = true THEN 'Bot / CLI'
                WHEN is_mobile = true THEN 'Mobile'
                WHEN user_agent LIKE '%%iPad%%' OR user_agent LIKE '%%Tablet%%' THEN 'Tablet'
                ELSE 'Desktop'
            END as device_type,
            COUNT(DISTINCT session_hash) as unique_sessions,
            COUNT(*) as total_requests
        FROM local_analytics
        WHERE timestamp >= NOW() - INTERVAL '%s minutes'
          AND (app = 'theyownwhat' OR app IS NULL)
          AND path NOT LIKE '%%analytics%%'
        GROUP BY 1
        ORDER BY total_requests DESC
    """, (minutes,))
    devices = [dict(r) for r in cur.fetchall()]

    # Browsers
    cur.execute("""
        SELECT 
            CASE 
                WHEN user_agent LIKE '%%Chrome%%' AND user_agent NOT LIKE '%%Edg%%' AND user_agent NOT LIKE '%%OPR%%' THEN 'Chrome'
                WHEN user_agent LIKE '%%Safari%%' AND user_agent NOT LIKE '%%Chrome%%' THEN 'Safari'
                WHEN user_agent LIKE '%%Firefox%%' THEN 'Firefox'
                WHEN user_agent LIKE '%%Edg%%' THEN 'Edge'
                WHEN user_agent LIKE '%%curl%%' THEN 'curl CLI'
                WHEN is_bot = true THEN 'Bot Crawler'
                ELSE 'Other'
            END as browser,
            COUNT(DISTINCT session_hash) as unique_sessions,
            COUNT(*) as count
        FROM local_analytics
        WHERE timestamp >= NOW() - INTERVAL '%s minutes'
          AND (app = 'theyownwhat' OR app IS NULL)
          AND path NOT LIKE '%%analytics%%'
        GROUP BY 1
        ORDER BY count DESC
    """, (minutes,))
    browsers = [dict(r) for r in cur.fetchall()]

    # Top Pages
    cur.execute("""
        SELECT 
            path,
            COUNT(*) as hits,
            COUNT(DISTINCT session_hash) as unique_sessions
        FROM local_analytics
        WHERE timestamp >= NOW() - INTERVAL '%s minutes'
          AND (app = 'theyownwhat' OR app IS NULL)
          AND path NOT LIKE '%%analytics%%'
        GROUP BY path
        ORDER BY hits DESC
        LIMIT 15
    """, (minutes,))
    top_pages = [dict(r) for r in cur.fetchall()]

    ga4 = _fetch_ga4_theyownwhat_summary(minutes)
    human_users = ga4["total_users"] if ga4 is not None else summary_row.get("unique_human_users", 0)
    unique_sessions = ga4["sessions"] if ga4 is not None else summary_row.get("unique_sessions", 0)
    active_now = max(int(active_now_row.get("active_now") or 0), int(ga4["active_now"]) if ga4 else 0)
    active_30m = max(int(active_30m_row.get("active_30m") or 0), int(ga4["active_30m"]) if ga4 else 0)
    merged_top_pages = ga4["top_pages"] if (ga4 and ga4.get("top_pages")) else top_pages
    merged_geo = ga4["geo_locations"] if (ga4 and ga4.get("geo_locations")) else geo_locations

    return {
        "app": "theyownwhat",
        "app_name": "They Own WHAT??",
        "app_domain": "theyownwhat.net",
        "app_tagline": (
            f"Landlord & Property Network Intelligence Platform • GA4 + Server Telemetry ({ga4['window_label']})"
            if ga4
            else "Landlord & Property Network Intelligence Platform"
        ),
        "data_source": (
            f"Google Analytics 4 (G-DQQD85NWR6 / {THEYOWNWHAT_GA4_PROPERTY_ID}) + local_analytics"
            if ga4
            else "local_analytics"
        ),
        "realtime": {
            "active_now": active_now,
            "requests_now": active_now_row.get("requests_now", 0),
            "active_30m": active_30m,
        },
        "summary": {
            "total_requests": summary_row.get("total_requests", 0),
            "unique_sessions": unique_sessions,
            "unique_human_users": human_users,
            "ga4_pageviews": ga4["pageviews"] if ga4 is not None else None,
            "bot_requests": summary_row.get("bot_requests", 0),
            "mobile_requests": summary_row.get("mobile_requests", 0),
            "search_count": summary_row.get("search_count", 0),
            "property_views": summary_row.get("property_views", 0),
            "network_views": summary_row.get("network_views", 0),
        },
        "live_feed": formatted_events,
        "geo_locations": merged_geo,
        "datasets": dataset_rows,
        "top_searches": top_searches,
        "bot_breakdown": bot_breakdown,
        "devices": devices,
        "browsers": browsers,
        "top_pages": merged_top_pages,
        "referral_sources": ga4["referral_sources"] if ga4 else [],
    }

def _build_renter_help_time_filter(minutes: int, col: str = "created_at") -> Tuple[str, list]:
    """Return SQL time-filter clause and params. 525600+ minutes = All Time."""
    if minutes >= 525600:
        return "", []
    return f"AND {col} >= NOW() - (%s * INTERVAL '1 minute')", [minutes]


def _classify_renter_help_feature(path: str, event_type: str = "") -> Tuple[str, str, str]:
    """Map a renter.help / fixit.rent route or event_type to (label, category, route)."""
    p = (path or "/").strip().lower()
    et = (event_type or "").strip().lower()
    if et == "repair_request" or p.startswith("/repair") or p.startswith("/formal-request") or p.startswith("/request"):
        return ("🛠️ Repair Requests", "Repairs", "/repair")
    if et == "eviction_defense" or p.startswith("/eviction"):
        return ("⚖️ Eviction Defense & Notice Checks", "Eviction Defense", "/eviction-defense")
    if et == "document_vault" or p.startswith("/vault"):
        return ("📂 Document Vault", "Vault", "/vault")
    if p.startswith("/records"):
        return ("🗂️ Tenancy Records", "Records", "/records")
    if p.startswith("/legal-aid") or p.startswith("/partners") or et == "legal_aid_outreach":
        return ("🏛️ Free Legal Aid Directory", "Legal Aid", "/legal-aid")
    if p.startswith("/emergency"):
        return ("🚨 Emergency Help", "Emergency", "/emergency")
    if p.startswith("/notes"):
        return ("📝 Notes & Communication Log", "Notes", "/notes")
    if p.startswith("/condition"):
        return ("📋 Move-In/Out Condition Reports", "Condition", "/condition")
    if et == "rent_ledger" or p.startswith("/rent"):
        return ("💰 Rent Ledger & Payments", "Ledger", "/rent")
    if et == "fha_accommodation" or p.startswith("/accommodation"):
        return ("♿ FHA Reasonable Accommodations", "Accommodations", "/accommodation")
    if et == "housing_search" or p.startswith("/housing"):
        return ("🔍 Housing Search & Denial Logs", "Housing", "/housing-search")
    if p.startswith("/settings"):
        return ("⚙️ Settings & Preferences", "Settings", "/settings")
    if p in ("/", ""):
        return ("🏠 Home / Landing", "Home", "/")
    return (f"📄 {p}", "Other", p)


_GA4_EVENT_LABELS = {
    "document_generated": ("📄 Documents Generated (All Tools)", "Documents", "/vault"),
    "generate_repair_request": ("🛠️ Repair Request Letters Generated", "Repairs", "/repair"),
    "repair_tool_visited": ("🛠️ Repair Tool Opened", "Repairs", "/repair"),
    "accommodation_tool_visit": ("♿ FHA Accommodation Tool Opened", "Accommodations", "/accommodation"),
    "generate_accommodation_request": ("♿ FHA Accommodation Letters Generated", "Accommodations", "/accommodation"),
    "eviction_defense_action": ("⚖️ Eviction Defense Actions", "Eviction Defense", "/eviction-defense"),
    "file_uploaded": ("📤 Files Uploaded to Vault / Analyzer", "Vault", "/vault"),
    "upload_document": ("📤 Documents Uploaded", "Vault", "/vault"),
    "tool_step_completed": ("✅ Guided Tool Steps Completed", "Workflows", "/"),
    "app_store_click": ("📱 App Store / Play Store Clicks", "Mobile App", "/"),
    "legal_aid_referral_clicked": ("🏛️ Legal Aid Referrals Clicked", "Legal Aid", "/legal-aid"),
    "information_added": ("📝 Tenancy Info Added (Payments / Notes / Photos)", "Records", "/records"),
    "welcome_walkthrough_completed": ("👋 Welcome Walkthrough Completed", "Onboarding", "/"),
    "tool_analysis_completed": ("🔎 Document / Notice Analysis Completed", "Analysis", "/eviction-defense"),
}


def _get_ga4_token() -> Optional[str]:
    global _GA4_CREDS
    if not GA4_PROPERTY_ID or not GA4_SERVICE_ACCOUNT_FILE or not os.path.exists(GA4_SERVICE_ACCOUNT_FILE):
        return None
    try:
        from google.oauth2 import service_account
        from google.auth.transport.requests import Request
        if _GA4_CREDS is None:
            _GA4_CREDS = service_account.Credentials.from_service_account_file(
                GA4_SERVICE_ACCOUNT_FILE,
                scopes=["https://www.googleapis.com/auth/analytics.readonly"],
            )
        if not _GA4_CREDS.valid or _GA4_CREDS.expired:
            _GA4_CREDS.refresh(Request())
        return _GA4_CREDS.token
    except Exception as e:
        logger.warning(f"GA4 auth error: {e}")
        return None


def _ga4_post(endpoint: str, body: dict, token: str, property_id: Optional[str] = None) -> dict:
    prop_id = (property_id or GA4_PROPERTY_ID).strip()
    url = f"https://analyticsdata.googleapis.com/v1beta/properties/{prop_id}:{endpoint}"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_ga4_theyownwhat_summary(minutes: int) -> Optional[Dict[str, Any]]:
    if not THEYOWNWHAT_GA4_PROPERTY_ID:
        return None
    cache_key = (THEYOWNWHAT_GA4_PROPERTY_ID, minutes)
    now_ts = time.time()
    cached = _GA4_CACHE.get(cache_key)
    if cached and (now_ts - cached[0]) < _GA4_CACHE_TTL_SECONDS:
        return cached[1]

    token = _get_ga4_token()
    if not token:
        return None

    try:
        pid = THEYOWNWHAT_GA4_PROPERTY_ID
        rt_5m = _ga4_post("runRealtimeReport", {
            "minuteRanges": [{"name": "5m", "startMinutesAgo": 4, "endMinutesAgo": 0}],
            "metrics": [{"name": "activeUsers"}, {"name": "eventCount"}],
        }, token, pid)
        rt_30m = _ga4_post("runRealtimeReport", {
            "minuteRanges": [{"name": "30m", "startMinutesAgo": 29, "endMinutesAgo": 0}],
            "metrics": [{"name": "activeUsers"}],
        }, token, pid)
        rt_5m_vals = (rt_5m.get("rows") or [{}])[0].get("metricValues", [])
        rt_30m_vals = (rt_30m.get("rows") or [{}])[0].get("metricValues", [])
        active_now = int(rt_5m_vals[0]["value"]) if len(rt_5m_vals) > 0 else 0
        requests_now = int(rt_5m_vals[1]["value"]) if len(rt_5m_vals) > 1 else 0
        active_30m = int(rt_30m_vals[0]["value"]) if len(rt_30m_vals) > 0 else 0

        if minutes <= 30:
            start_min = max(1, min(29, minutes - 1))
            window_label = f"Last {minutes}m (GA4 Realtime)"
            rt_sum = _ga4_post("runRealtimeReport", {
                "minuteRanges": [{"name": "win", "startMinutesAgo": start_min, "endMinutesAgo": 0}],
                "metrics": [{"name": "activeUsers"}, {"name": "screenPageViews"}],
            }, token, pid)
            svals = (rt_sum.get("rows") or [{}])[0].get("metricValues", [])
            result = {
                "window_label": window_label,
                "active_now": active_now,
                "requests_now": requests_now,
                "active_30m": active_30m,
                "total_users": int(svals[0]["value"]) if len(svals) > 0 else 0,
                "sessions": int(svals[0]["value"]) if len(svals) > 0 else 0,
                "pageviews": int(svals[1]["value"]) if len(svals) > 1 else 0,
                "top_pages": [],
                "geo_locations": [],
                "referral_sources": [],
            }
            _GA4_CACHE[cache_key] = (now_ts, result)
            return result

        if minutes <= 360:
            start_date, end_date, window_label = "today", "today", "Today (GA4 daily)"
        elif minutes <= 1440:
            start_date, end_date, window_label = "yesterday", "today", "Last 24–48h (GA4)"
        elif minutes <= 10080:
            start_date, end_date, window_label = "7daysAgo", "today", "Last 7 days (GA4)"
        elif minutes <= 43200:
            start_date, end_date, window_label = "30daysAgo", "today", "Last 30 days (GA4)"
        else:
            start_date, end_date, window_label = "2024-01-01", "today", "All Time (GA4)"

        date_ranges = [{"startDate": start_date, "endDate": end_date}]
        batch = _ga4_post("batchRunReports", {
            "requests": [
                {
                    "dateRanges": date_ranges,
                    "metrics": [
                        {"name": "totalUsers"},
                        {"name": "sessions"},
                        {"name": "screenPageViews"},
                    ],
                },
                {
                    "dateRanges": date_ranges,
                    "dimensions": [{"name": "pagePath"}],
                    "metrics": [{"name": "totalUsers"}, {"name": "screenPageViews"}],
                    "orderBys": [{"metric": {"metricName": "totalUsers"}, "desc": True}],
                    "limit": 20,
                },
                {
                    "dateRanges": date_ranges,
                    "dimensions": [{"name": "city"}, {"name": "region"}, {"name": "country"}],
                    "metrics": [{"name": "totalUsers"}, {"name": "screenPageViews"}],
                    "orderBys": [{"metric": {"metricName": "totalUsers"}, "desc": True}],
                    "limit": 20,
                },
                {
                    "dateRanges": date_ranges,
                    "dimensions": [{"name": "sessionDefaultChannelGroup"}, {"name": "sessionSource"}],
                    "metrics": [{"name": "sessions"}, {"name": "totalUsers"}],
                    "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}],
                    "limit": 15,
                },
            ]
        }, token, pid)

        reports = batch.get("reports", [])
        svals = ((reports[0].get("rows") if len(reports) > 0 else []) or [{}])[0].get("metricValues", [])
        top_pages = [
            {
                "path": r["dimensionValues"][0]["value"],
                "unique_sessions": int(r["metricValues"][0]["value"]),
                "hits": int(r["metricValues"][1]["value"]),
            }
            for r in (reports[1].get("rows", []) if len(reports) > 1 else [])
            if r["dimensionValues"][0]["value"] not in ("(not set)", "")
        ]
        geo_locations = [
            {
                "city": "(Unknown)" if r["dimensionValues"][0]["value"] == "(not set)" else r["dimensionValues"][0]["value"],
                "region": "" if r["dimensionValues"][1]["value"] == "(not set)" else r["dimensionValues"][1]["value"],
                "country": "" if r["dimensionValues"][2]["value"] == "(not set)" else r["dimensionValues"][2]["value"],
                "unique_sessions": int(r["metricValues"][0]["value"]),
                "total_requests": int(r["metricValues"][1]["value"]),
            }
            for r in (reports[2].get("rows", []) if len(reports) > 2 else [])
        ]
        ref_rows = reports[3].get("rows", []) if len(reports) > 3 else []
        total_ref_sess = sum(int(r["metricValues"][0]["value"]) for r in ref_rows)
        referral_sources = [
            {
                "source": "(Direct)" if r["dimensionValues"][1]["value"] in ("(direct)", "") else r["dimensionValues"][1]["value"],
                "visits": int(r["metricValues"][0]["value"]),
                "unique_sessions": int(r["metricValues"][1]["value"]),
                "pct": f"{round((int(r['metricValues'][0]['value']) / total_ref_sess) * 100, 1)}%" if total_ref_sess else "0%",
                "badge": r["dimensionValues"][0]["value"],
            }
            for r in ref_rows
        ]

        result = {
            "window_label": window_label,
            "active_now": active_now,
            "requests_now": requests_now,
            "active_30m": active_30m,
            "total_users": int(svals[0]["value"]) if len(svals) > 0 else 0,
            "sessions": int(svals[1]["value"]) if len(svals) > 1 else 0,
            "pageviews": int(svals[2]["value"]) if len(svals) > 2 else 0,
            "top_pages": top_pages,
            "geo_locations": geo_locations,
            "referral_sources": referral_sources,
        }
        _GA4_CACHE[cache_key] = (now_ts, result)
        return result
    except Exception as e:
        logger.warning(f"GA4 theyownwhat Data API error: {e}")
        return None


def _fetch_ga4_renter_help_analytics(minutes: int) -> Optional[Dict[str, Any]]:
    now_ts = time.time()
    cache_key = (GA4_PROPERTY_ID, minutes)
    cached = _GA4_CACHE.get(cache_key)
    if cached and (now_ts - cached[0]) < _GA4_CACHE_TTL_SECONDS:
        return cached[1]

    token = _get_ga4_token()
    if not token:
        return None

    try:
        # 1. Realtime active users (last 5m and last 30m)
        rt_5m_resp = _ga4_post("runRealtimeReport", {
            "minuteRanges": [{"name": "5m", "startMinutesAgo": 4, "endMinutesAgo": 0}],
            "metrics": [{"name": "activeUsers"}, {"name": "eventCount"}],
        }, token)
        rt_30m_resp = _ga4_post("runRealtimeReport", {
            "minuteRanges": [{"name": "30m", "startMinutesAgo": 29, "endMinutesAgo": 0}],
            "metrics": [{"name": "activeUsers"}, {"name": "eventCount"}],
        }, token)

        rt_5m_row = (rt_5m_resp.get("rows") or [{}])[0].get("metricValues", [])
        rt_30m_row = (rt_30m_resp.get("rows") or [{}])[0].get("metricValues", [])
        active_now = int(rt_5m_row[0]["value"]) if len(rt_5m_row) > 0 else 0
        requests_now = int(rt_5m_row[1]["value"]) if len(rt_5m_row) > 1 else 0
        active_30m = int(rt_30m_row[0]["value"]) if len(rt_30m_row) > 0 else 0

        # 2. Map minutes filter to GA4 date range
        if minutes <= 30:
            # Use GA4 Realtime API for exact last 15m / 30m window
            start_min = max(1, min(29, minutes - 1))
            window_label = f"Last {minutes}m (GA4 Realtime)"
            rt_pages = _ga4_post("runRealtimeReport", {
                "minuteRanges": [{"name": "win", "startMinutesAgo": start_min, "endMinutesAgo": 0}],
                "dimensions": [{"name": "unifiedScreenName"}],
                "metrics": [{"name": "activeUsers"}, {"name": "screenPageViews"}],
                "limit": 20,
            }, token)
            rt_events = _ga4_post("runRealtimeReport", {
                "minuteRanges": [{"name": "win", "startMinutesAgo": start_min, "endMinutesAgo": 0}],
                "dimensions": [{"name": "eventName"}],
                "metrics": [{"name": "eventCount"}],
                "limit": 30,
            }, token)
            rt_geo = _ga4_post("runRealtimeReport", {
                "minuteRanges": [{"name": "win", "startMinutesAgo": start_min, "endMinutesAgo": 0}],
                "dimensions": [{"name": "city"}, {"name": "country"}],
                "metrics": [{"name": "activeUsers"}, {"name": "screenPageViews"}],
                "limit": 15,
            }, token)
            rt_dev = _ga4_post("runRealtimeReport", {
                "minuteRanges": [{"name": "win", "startMinutesAgo": start_min, "endMinutesAgo": 0}],
                "dimensions": [{"name": "deviceCategory"}],
                "metrics": [{"name": "activeUsers"}, {"name": "screenPageViews"}],
                "limit": 10,
            }, token)
            rt_sum = _ga4_post("runRealtimeReport", {
                "minuteRanges": [{"name": "win", "startMinutesAgo": start_min, "endMinutesAgo": 0}],
                "metrics": [{"name": "activeUsers"}, {"name": "screenPageViews"}],
            }, token)
            sum_vals = (rt_sum.get("rows") or [{}])[0].get("metricValues", [])
            u_users = int(sum_vals[0]["value"]) if len(sum_vals) > 0 else 0
            u_views = int(sum_vals[1]["value"]) if len(sum_vals) > 1 else 0

            devices = []
            mobile_reqs = 0
            for r in rt_dev.get("rows", []):
                cat = r["dimensionValues"][0]["value"]
                us = int(r["metricValues"][0]["value"])
                ev = int(r["metricValues"][1]["value"])
                devices.append({"device_type": cat.title(), "unique_sessions": us, "total_requests": ev})
                if cat.lower() in ("mobile", "tablet"):
                    mobile_reqs += ev

            features_usage = []
            for r in rt_events.get("rows", []):
                ename = r["dimensionValues"][0]["value"]
                if ename in _GA4_EVENT_LABELS:
                    label, cat, route = _GA4_EVENT_LABELS[ename]
                    cnt = int(r["metricValues"][0]["value"])
                    features_usage.append({
                        "feature": label,
                        "category": cat,
                        "route": route,
                        "unique_users": cnt,
                        "count": cnt,
                    })
            features_usage.sort(key=lambda x: (x["unique_users"], x["count"]), reverse=True)

            top_pages = [
                {
                    "path": r["dimensionValues"][0]["value"],
                    "unique_sessions": int(r["metricValues"][0]["value"]),
                    "hits": int(r["metricValues"][1]["value"]),
                }
                for r in rt_pages.get("rows", [])
            ]
            geo_locations = [
                {
                    "city": r["dimensionValues"][0]["value"],
                    "region": "",
                    "country": r["dimensionValues"][1]["value"],
                    "unique_sessions": int(r["metricValues"][0]["value"]),
                    "total_requests": int(r["metricValues"][1]["value"]),
                }
                for r in rt_geo.get("rows", [])
            ]

            result = {
                "app": "renter_help",
                "app_name": "Tenant Toolkit",
                "app_domain": "renter.help",
                "app_tagline": "Private-First Mobile & Web Advocacy Suite (GA4 Property 553638487)",
                "data_source": f"Google Analytics 4 (G-J0RB0ZLZ5M / {GA4_PROPERTY_ID}) — {window_label}",
                "data_range": {"window": window_label},
                "realtime": {"active_now": active_now, "requests_now": requests_now, "active_30m": active_30m},
                "summary": {
                    "total_requests": u_views,
                    "unique_sessions": u_users,
                    "unique_human_users": u_users,
                    "bot_requests": 0,
                    "mobile_requests": mobile_reqs,
                    "repair_requests_count": sum(f["count"] for f in features_usage if f["route"] == "/repair"),
                    "eviction_scans_count": sum(f["count"] for f in features_usage if f["route"] == "/eviction-defense"),
                    "housing_searches_count": sum(f["count"] for f in features_usage if f["route"] == "/housing-search"),
                    "accommodation_letters_count": sum(f["count"] for f in features_usage if f["route"] == "/accommodation"),
                    "condition_reports_count": sum(f["count"] for f in features_usage if f["route"] == "/condition"),
                },
                "live_feed": [],
                "features_usage": features_usage,
                "language_breakdown": [],
                "referral_sources": [],
                "geo_locations": geo_locations,
                "devices": devices,
                "top_pages": top_pages,
            }
            _GA4_CACHE[cache_key] = (now_ts, result)
            return result

        # Standard GA4 Data API date ranges
        if minutes <= 360:
            start_date, end_date, window_label = "today", "today", "Today (GA4 daily)"
        elif minutes <= 1440:
            start_date, end_date, window_label = "yesterday", "today", "Last 24–48h (GA4)"
        elif minutes <= 10080:
            start_date, end_date, window_label = "7daysAgo", "today", "Last 7 days (GA4)"
        elif minutes <= 43200:
            start_date, end_date, window_label = "30daysAgo", "today", "Last 30 days (GA4)"
        else:
            start_date, end_date, window_label = "2024-01-01", "today", "All Time (GA4)"

        date_ranges = [{"startDate": start_date, "endDate": end_date}]

        # Batch core reports
        batch = _ga4_post("batchRunReports", {
            "requests": [
                # 0: Overall summary
                {
                    "dateRanges": date_ranges,
                    "metrics": [
                        {"name": "totalUsers"},
                        {"name": "activeUsers"},
                        {"name": "sessions"},
                        {"name": "screenPageViews"},
                        {"name": "eventCount"},
                    ],
                },
                # 1: Custom & key events
                {
                    "dateRanges": date_ranges,
                    "dimensions": [{"name": "eventName"}],
                    "metrics": [{"name": "totalUsers"}, {"name": "eventCount"}],
                    "orderBys": [{"metric": {"metricName": "totalUsers"}, "desc": True}],
                    "limit": 50,
                },
                # 2: Top pages (for feature-route breakdown & top_pages)
                {
                    "dateRanges": date_ranges,
                    "dimensions": [{"name": "pagePath"}],
                    "metrics": [{"name": "totalUsers"}, {"name": "screenPageViews"}],
                    "orderBys": [{"metric": {"metricName": "totalUsers"}, "desc": True}],
                    "limit": 40,
                },
                # 3: Devices
                {
                    "dateRanges": date_ranges,
                    "dimensions": [{"name": "deviceCategory"}, {"name": "operatingSystem"}],
                    "metrics": [{"name": "totalUsers"}, {"name": "screenPageViews"}],
                    "orderBys": [{"metric": {"metricName": "screenPageViews"}, "desc": True}],
                    "limit": 15,
                },
                # 4: Geo
                {
                    "dateRanges": date_ranges,
                    "dimensions": [{"name": "city"}, {"name": "region"}, {"name": "country"}],
                    "metrics": [{"name": "totalUsers"}, {"name": "screenPageViews"}],
                    "orderBys": [{"metric": {"metricName": "totalUsers"}, "desc": True}],
                    "limit": 20,
                },
            ]
        }, token)

        batch2 = _ga4_post("batchRunReports", {
            "requests": [
                # 0: Languages
                {
                    "dateRanges": date_ranges,
                    "dimensions": [{"name": "language"}],
                    "metrics": [{"name": "totalUsers"}],
                    "orderBys": [{"metric": {"metricName": "totalUsers"}, "desc": True}],
                    "limit": 20,
                },
                # 1: Referral / Acquisition sources
                {
                    "dateRanges": date_ranges,
                    "dimensions": [{"name": "sessionDefaultChannelGroup"}, {"name": "sessionSource"}],
                    "metrics": [{"name": "sessions"}, {"name": "totalUsers"}],
                    "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}],
                    "limit": 15,
                },
            ]
        }, token)

        reports1 = batch.get("reports", [])
        reports2 = batch2.get("reports", [])

        sum_vals = ((reports1[0].get("rows") if len(reports1) > 0 else []) or [{}])[0].get("metricValues", [])
        total_users = int(sum_vals[0]["value"]) if len(sum_vals) > 0 else 0
        sessions_count = int(sum_vals[2]["value"]) if len(sum_vals) > 2 else 0
        page_views = int(sum_vals[3]["value"]) if len(sum_vals) > 3 else 0

        # Parse pages (clean noisy bot/sitemap paths like /</loc>)
        top_pages = []
        page_feature_rows = []
        for r in (reports1[2].get("rows", []) if len(reports1) > 2 else []):
            path = r["dimensionValues"][0]["value"]
            if not path or "</loc>" in path or path == "(not set)":
                continue
            users = int(r["metricValues"][0]["value"])
            views = int(r["metricValues"][1]["value"])
            top_pages.append({"path": path, "unique_sessions": users, "hits": views})
            if path != "/":
                page_feature_rows.append((path, users, views))

        # Parse custom feature action events + tool page visits
        features_usage = []
        event_counts_by_name = {}
        for r in (reports1[1].get("rows", []) if len(reports1) > 1 else []):
            ename = r["dimensionValues"][0]["value"]
            users = int(r["metricValues"][0]["value"])
            cnt = int(r["metricValues"][1]["value"])
            event_counts_by_name[ename] = (users, cnt)
            if ename in _GA4_EVENT_LABELS:
                label, cat, route = _GA4_EVENT_LABELS[ename]
                features_usage.append({
                    "feature": label,
                    "category": cat,
                    "route": route,
                    "unique_users": users,
                    "count": cnt,
                })

        # Also include page-level feature visits for core renter.help tools
        tool_page_labels = {
            "/legal-aid": ("🏛️ Legal Aid Directory Page", "Legal Aid"),
            "/vault": ("📂 Document Vault Page", "Vault"),
            "/eviction": ("⚖️ Eviction Page (/eviction)", "Eviction Defense"),
            "/eviction-defense": ("⚖️ Eviction Defense Page (/eviction-defense)", "Eviction Defense"),
            "/accommodation": ("♿ Accommodation Page (/accommodation)", "Accommodations"),
            "/repair": ("🛠️ Repair Page (/repair)", "Repairs"),
            "/request": ("🛠️ Repair Request Page (/request)", "Repairs"),
            "/housing-search": ("🔍 Housing Search Page", "Housing"),
            "/condition": ("📋 Condition Report Page", "Condition"),
            "/rent": ("💰 Rent Page (/rent)", "Ledger"),
            "/ledger": ("💰 Rent Ledger Page (/ledger)", "Ledger"),
            "/legal-aid-packet": ("📦 Legal Aid Packet Page", "Legal Aid"),
            "/records": ("🗂️ Tenancy Records Page", "Records"),
            "/reminders": ("⏰ Deadline Reminders Page", "Reminders"),
            "/deposit": ("💵 Security Deposit Recovery Page", "Deposit"),
            "/emergency": ("🚨 Emergency Help Page", "Emergency"),
        }
        for path, users, views in page_feature_rows:
            clean_path = path.rstrip("/") or "/"
            if clean_path in tool_page_labels:
                label, cat = tool_page_labels[clean_path]
                features_usage.append({
                    "feature": label,
                    "category": cat,
                    "route": clean_path,
                    "unique_users": users,
                    "count": views,
                })

        features_usage.sort(key=lambda x: (x["unique_users"], x["count"]), reverse=True)

        # Devices & mobile ratio
        devices_map = {}
        mobile_views = 0
        for r in (reports1[3].get("rows", []) if len(reports1) > 3 else []):
            cat = r["dimensionValues"][0]["value"]
            os_name = r["dimensionValues"][1]["value"]
            users = int(r["metricValues"][0]["value"])
            views = int(r["metricValues"][1]["value"])
            label = f"{os_name} ({cat.title()})" if os_name and os_name != "(not set)" else cat.title()
            devices_map[label] = {
                "device_type": label,
                "unique_sessions": users,
                "total_requests": views,
            }
            if cat.lower() in ("mobile", "tablet"):
                mobile_views += views
        devices = sorted(devices_map.values(), key=lambda x: x["total_requests"], reverse=True)

        # Geo
        geo_locations = []
        for r in (reports1[4].get("rows", []) if len(reports1) > 4 else []):
            city = r["dimensionValues"][0]["value"]
            region = r["dimensionValues"][1]["value"]
            country = r["dimensionValues"][2]["value"]
            if city == "(not set)":
                city = "(Unknown)"
            geo_locations.append({
                "city": city,
                "region": "" if region == "(not set)" else region,
                "country": "" if country == "(not set)" else country,
                "unique_sessions": int(r["metricValues"][0]["value"]),
                "total_requests": int(r["metricValues"][1]["value"]),
            })

        # Languages
        lang_rows = reports2[0].get("rows", []) if len(reports2) > 0 else []
        total_lang_users = sum(int(r["metricValues"][0]["value"]) for r in lang_rows)
        language_breakdown = [
            {
                "language": r["dimensionValues"][0]["value"],
                "code": r["dimensionValues"][0]["value"],
                "sessions": int(r["metricValues"][0]["value"]),
                "pct": f"{round((int(r['metricValues'][0]['value']) / total_lang_users) * 100, 1)}%" if total_lang_users else "0%",
            }
            for r in lang_rows
        ]

        # Referral sources
        ref_rows = reports2[1].get("rows", []) if len(reports2) > 1 else []
        total_ref_sessions = sum(int(r["metricValues"][0]["value"]) for r in ref_rows)
        referral_sources = []
        for r in ref_rows:
            channel = r["dimensionValues"][0]["value"]
            src = r["dimensionValues"][1]["value"]
            sess = int(r["metricValues"][0]["value"])
            users = int(r["metricValues"][1]["value"])
            referral_sources.append({
                "source": f"{src}" if src and src != "(direct)" else "(Direct)",
                "visits": sess,
                "unique_sessions": users,
                "pct": f"{round((sess / total_ref_sessions) * 100, 1)}%" if total_ref_sessions else "0%",
                "badge": channel,
            })

        result = {
            "app": "renter_help",
            "app_name": "Tenant Toolkit",
            "app_domain": "renter.help",
            "app_tagline": f"Private-First Web Advocacy Suite • GA4 ({window_label})",
            "data_source": f"Google Analytics 4 (G-J0RB0ZLZ5M / {GA4_PROPERTY_ID}) — {window_label}",
            "data_range": {"window": window_label, "start_date": start_date, "end_date": end_date},
            "realtime": {
                "active_now": active_now,
                "requests_now": requests_now,
                "active_30m": active_30m,
            },
            "summary": {
                "total_requests": page_views,
                "unique_sessions": sessions_count,
                "unique_human_users": total_users,
                "bot_requests": 0,
                "mobile_requests": mobile_views,
                "repair_requests_count": event_counts_by_name.get("generate_repair_request", (0, 0))[1],
                "eviction_scans_count": event_counts_by_name.get("eviction_defense_action", (0, 0))[1],
                "housing_searches_count": next((v for p, u, v in page_feature_rows if p.rstrip("/") == "/housing-search"), 0),
                "accommodation_letters_count": event_counts_by_name.get("generate_accommodation_request", (0, 0))[1],
                "condition_reports_count": next((v for p, u, v in page_feature_rows if p.rstrip("/") == "/condition"), 0),
            },
            "live_feed": [],
            "features_usage": features_usage,
            "language_breakdown": language_breakdown,
            "referral_sources": referral_sources,
            "geo_locations": geo_locations,
            "devices": devices,
            "top_pages": top_pages[:25],
        }
        _GA4_CACHE[cache_key] = (now_ts, result)
        return result
    except Exception as e:
        logger.warning(f"GA4 Data API error: {e}")
        return None


def get_renter_help_analytics(cur, minutes: int):
    # Prefer live Google Analytics 4 Data API for renter.help (G-J0RB0ZLZ5M / property 553638487)
    ga4_data = _fetch_ga4_renter_help_analytics(minutes)
    if ga4_data is not None:
        return ga4_data

    # Fallback: Strictly source-only Umami DB + local_analytics (app='renter_help').
    # Never fabricate or fall back to hardcoded counts.
    uconn = get_umami_connection()
    u_active_now = {"active_now": 0, "events_now": 0}
    u_active_30m = {"active_30m": 0}
    u_summary = {"total_requests": 0, "unique_sessions": 0, "total_visits": 0, "mobile_requests": 0}
    umami_pages = []
    umami_devices = []
    umami_geo = []
    umami_events = []
    umami_languages = []
    umami_referrers = []
    umami_feature_rows = []
    umami_data_range = {"min_ts": None, "max_ts": None}

    e_time_sql, e_time_params = _build_renter_help_time_filter(minutes, "e.created_at")
    plain_time_sql, plain_time_params = _build_renter_help_time_filter(minutes, "created_at")

    if uconn:
        try:
            with uconn.cursor(cursor_factory=RealDictCursor) as ucur:
                # Overall recorded data range for transparency
                ucur.execute("""
                    SELECT MIN(created_at) as min_ts, MAX(created_at) as max_ts
                    FROM website_event
                    WHERE website_id = %s
                """, (TENANT_TOOLKIT_WEBSITE_ID,))
                rng = ucur.fetchone() or {}
                umami_data_range = {
                    "min_ts": rng["min_ts"].isoformat() if rng.get("min_ts") else None,
                    "max_ts": rng["max_ts"].isoformat() if rng.get("max_ts") else None,
                }

                # Active sessions in last 5m
                ucur.execute("""
                    SELECT count(distinct session_id) as active_now, count(*) as events_now
                    FROM website_event
                    WHERE website_id = %s
                      AND created_at >= NOW() - INTERVAL '5 minutes'
                """, (TENANT_TOOLKIT_WEBSITE_ID,))
                u_active_now = ucur.fetchone() or u_active_now

                # Active sessions in last 30m
                ucur.execute("""
                    SELECT count(distinct session_id) as active_30m
                    FROM website_event
                    WHERE website_id = %s
                      AND created_at >= NOW() - INTERVAL '30 minutes'
                """, (TENANT_TOOLKIT_WEBSITE_ID,))
                u_active_30m = ucur.fetchone() or u_active_30m

                # Summary strictly within selected timeframe
                ucur.execute(f"""
                    SELECT
                        count(e.event_id) as total_requests,
                        count(distinct e.session_id) as unique_sessions,
                        count(distinct e.visit_id) as total_visits,
                        count(CASE WHEN s.device IN ('mobile', 'tablet') OR s.os ILIKE '%%iOS%%' OR s.os ILIKE '%%Android%%' THEN 1 END) as mobile_requests
                    FROM website_event e
                    LEFT JOIN session s ON e.session_id = s.session_id
                    WHERE e.website_id = %s
                      {e_time_sql}
                """, [TENANT_TOOLKIT_WEBSITE_ID] + e_time_params)
                u_summary = ucur.fetchone() or u_summary

                # Top routes & feature-level unique users within timeframe
                ucur.execute(f"""
                    SELECT
                        COALESCE(NULLIF(url_path, ''), '/') as path,
                        count(*) as hits,
                        count(distinct session_id) as unique_sessions
                    FROM website_event
                    WHERE website_id = %s
                      {plain_time_sql}
                    GROUP BY 1
                    ORDER BY unique_sessions DESC, hits DESC
                    LIMIT 30
                """, [TENANT_TOOLKIT_WEBSITE_ID] + plain_time_params)
                umami_pages = [dict(r) for r in ucur.fetchall()]

                # Per-route distinct session IDs so grouped features count exact unique users
                ucur.execute(f"""
                    SELECT
                        COALESCE(NULLIF(url_path, ''), '/') as path,
                        session_id::text as session_id,
                        count(*) as hits
                    FROM website_event
                    WHERE website_id = %s
                      {plain_time_sql}
                    GROUP BY 1, 2
                """, [TENANT_TOOLKIT_WEBSITE_ID] + plain_time_params)
                umami_feature_rows = ucur.fetchall()

                # Devices within timeframe
                ucur.execute(f"""
                    SELECT
                        CASE
                            WHEN s.os ILIKE '%%iOS%%' THEN 'iOS'
                            WHEN s.os ILIKE '%%Android%%' THEN 'Android'
                            WHEN s.device = 'mobile' THEN 'Mobile Web'
                            WHEN s.device = 'tablet' THEN 'Tablet'
                            ELSE 'Desktop Web'
                        END as device_type,
                        count(distinct e.session_id) as unique_sessions,
                        count(e.event_id) as total_requests
                    FROM website_event e
                    LEFT JOIN session s ON e.session_id = s.session_id
                    WHERE e.website_id = %s
                      {e_time_sql}
                    GROUP BY 1
                    ORDER BY total_requests DESC
                """, [TENANT_TOOLKIT_WEBSITE_ID] + e_time_params)
                umami_devices = [dict(r) for r in ucur.fetchall()]

                # Geo within timeframe
                ucur.execute(f"""
                    SELECT
                        COALESCE(NULLIF(s.city, ''), '(Unknown)') as city,
                        COALESCE(s.region, '') as region,
                        COALESCE(NULLIF(s.country, ''), '') as country,
                        count(distinct e.session_id) as unique_sessions,
                        count(e.event_id) as total_requests
                    FROM website_event e
                    LEFT JOIN session s ON e.session_id = s.session_id
                    WHERE e.website_id = %s
                      {e_time_sql}
                    GROUP BY 1, 2, 3
                    ORDER BY unique_sessions DESC, total_requests DESC
                    LIMIT 20
                """, [TENANT_TOOLKIT_WEBSITE_ID] + e_time_params)
                umami_geo = [dict(r) for r in ucur.fetchall()]

                # Languages within timeframe
                ucur.execute(f"""
                    SELECT
                        COALESCE(NULLIF(s.language, ''), '(Unknown)') as code,
                        count(distinct e.session_id) as sessions
                    FROM website_event e
                    LEFT JOIN session s ON e.session_id = s.session_id
                    WHERE e.website_id = %s
                      {e_time_sql}
                    GROUP BY 1
                    ORDER BY sessions DESC
                    LIMIT 20
                """, [TENANT_TOOLKIT_WEBSITE_ID] + e_time_params)
                umami_languages = ucur.fetchall()

                # Referrers within timeframe
                ucur.execute(f"""
                    SELECT
                        COALESCE(NULLIF(referrer_domain, ''), '(Direct)') as source,
                        count(*) as hits,
                        count(distinct visit_id) as visits,
                        count(distinct session_id) as unique_sessions
                    FROM website_event
                    WHERE website_id = %s
                      {plain_time_sql}
                    GROUP BY 1
                    ORDER BY visits DESC, hits DESC
                    LIMIT 15
                """, [TENANT_TOOLKIT_WEBSITE_ID] + plain_time_params)
                umami_referrers = ucur.fetchall()

                # Live events strictly within timeframe
                ucur.execute(f"""
                    SELECT
                        e.event_id as id,
                        e.created_at as timestamp,
                        e.session_id::text as session_hash,
                        COALESCE(NULLIF(e.url_path, ''), '/') as path,
                        e.page_title,
                        e.referrer_domain,
                        COALESCE(s.device, 'desktop') as device,
                        COALESCE(s.browser, 'unknown') as browser,
                        COALESCE(s.os, 'unknown') as os,
                        COALESCE(NULLIF(s.city, ''), '(Unknown)') as visitor_city,
                        COALESCE(s.region, '') as visitor_region,
                        COALESCE(s.country, '') as visitor_country
                    FROM website_event e
                    LEFT JOIN session s ON e.session_id = s.session_id
                    WHERE e.website_id = %s
                      {e_time_sql}
                    ORDER BY e.created_at DESC
                    LIMIT 60
                """, [TENANT_TOOLKIT_WEBSITE_ID] + e_time_params)
                umami_events = ucur.fetchall()
        finally:
            uconn.close()

    # Also query real events logged in ctdata local_analytics with app = 'renter_help'
    loc_time_sql, loc_time_params = _build_renter_help_time_filter(minutes, "timestamp")

    cur.execute("""
        SELECT COUNT(DISTINCT session_hash) as active_now, COUNT(*) as events_now
        FROM local_analytics
        WHERE app = 'renter_help'
          AND is_bot = false
          AND timestamp >= NOW() - INTERVAL '5 minutes'
    """)
    loc_active_now = cur.fetchone() or {"active_now": 0, "events_now": 0}

    cur.execute("""
        SELECT COUNT(DISTINCT session_hash) as active_30m
        FROM local_analytics
        WHERE app = 'renter_help'
          AND is_bot = false
          AND timestamp >= NOW() - INTERVAL '30 minutes'
    """)
    loc_active_30m = cur.fetchone() or {"active_30m": 0}

    cur.execute(f"""
        SELECT
            COUNT(*) as total_requests,
            COUNT(DISTINCT session_hash) as unique_sessions,
            COUNT(DISTINCT CASE WHEN is_bot = false THEN session_hash END) as unique_human_users,
            COUNT(CASE WHEN is_bot = true THEN 1 END) as bot_requests,
            COUNT(CASE WHEN is_mobile = true THEN 1 END) as mobile_requests
        FROM local_analytics
        WHERE app = 'renter_help'
          {loc_time_sql}
    """, loc_time_params)
    loc_summary = cur.fetchone() or {}

    cur.execute(f"""
        SELECT
            id,
            timestamp,
            session_hash,
            city,
            event_type,
            path,
            search_query,
            entity_target,
            user_agent,
            is_mobile,
            is_bot,
            visitor_ip,
            COALESCE(visitor_city, '(Unknown)') as visitor_city,
            COALESCE(visitor_region, '') as visitor_region,
            COALESCE(visitor_country, '') as visitor_country
        FROM local_analytics
        WHERE app = 'renter_help'
          {loc_time_sql}
        ORDER BY timestamp DESC
        LIMIT 60
    """, loc_time_params)
    local_rh_events = cur.fetchall()

    cur.execute(f"""
        SELECT
            COALESCE(NULLIF(path, ''), '/') as path,
            event_type,
            session_hash,
            COUNT(*) as hits
        FROM local_analytics
        WHERE app = 'renter_help'
          AND is_bot = false
          {loc_time_sql}
        GROUP BY 1, 2, 3
    """, loc_time_params)
    local_feature_rows = cur.fetchall()

    # Format live events (strictly within selected timeframe)
    formatted_events = []
    for ev in local_rh_events:
        formatted_events.append({
            "id": f"loc_{ev['id']}",
            "timestamp": ev["timestamp"].isoformat() if ev["timestamp"] else None,
            "session_hash": ev["session_hash"],
            "app": "renter_help",
            "city": ev["city"],
            "event_type": ev["event_type"] or "page_view",
            "path": ev["path"] or "/",
            "page_title": ev["entity_target"] or "Tenant Toolkit",
            "user_agent": ev["user_agent"],
            "is_mobile": ev["is_mobile"],
            "is_bot": ev["is_bot"],
            "traffic_category": "bot" if ev["is_bot"] else "human",
            "visitor_ip": ev["visitor_ip"],
            "visitor_city": ev["visitor_city"],
            "visitor_region": ev["visitor_region"],
            "visitor_country": ev["visitor_country"],
        })

    for ev in umami_events:
        path = ev.get("path") or "/"
        ev_type = "page_view"
        if "/repair" in path or "/request" in path:
            ev_type = "repair_request"
        elif "/eviction" in path:
            ev_type = "eviction_defense"
        elif "/vault" in path or "/records" in path:
            ev_type = "document_vault"
        elif "/rent" in path:
            ev_type = "rent_ledger"
        elif "/housing" in path:
            ev_type = "housing_search"
        elif "/accommodation" in path:
            ev_type = "fha_accommodation"
        elif "/partners" in path or "/legal-aid" in path:
            ev_type = "legal_aid_outreach"

        formatted_events.append({
            "id": str(ev["id"]),
            "timestamp": ev["timestamp"].isoformat() if ev["timestamp"] else None,
            "session_hash": ev["session_hash"],
            "app": "renter_help",
            "city": ev.get("visitor_city") or "(Unknown)",
            "event_type": ev_type,
            "path": path,
            "page_title": ev.get("page_title") or "Tenant Toolkit",
            "referrer_domain": ev.get("referrer_domain"),
            "user_agent": f"{ev.get('browser', 'Unknown')} on {ev.get('os', 'Unknown')}",
            "is_mobile": ev.get("device") in ["mobile", "tablet"] or "ios" in str(ev.get("os", "")).lower() or "android" in str(ev.get("os", "")).lower(),
            "is_bot": False,
            "traffic_category": "human",
            "visitor_city": ev.get("visitor_city"),
            "visitor_region": ev.get("visitor_region"),
            "visitor_country": ev.get("visitor_country"),
        })

    formatted_events.sort(key=lambda x: x.get("timestamp") or "", reverse=True)
    formatted_events = formatted_events[:60]

    # Real per-feature usage (unique users + total views/actions)
    feature_agg = {}
    for row in umami_feature_rows:
        label, category, route = _classify_renter_help_feature(row["path"])
        bucket = feature_agg.setdefault(label, {"feature": label, "category": category, "route": route, "count": 0, "users": set()})
        bucket["count"] += int(row["hits"] or 0)
        if row.get("session_id"):
            bucket["users"].add(f"u:{row['session_id']}")

    for row in local_feature_rows:
        label, category, route = _classify_renter_help_feature(row["path"], row.get("event_type") or "")
        bucket = feature_agg.setdefault(label, {"feature": label, "category": category, "route": route, "count": 0, "users": set()})
        bucket["count"] += int(row["hits"] or 0)
        if row.get("session_hash"):
            bucket["users"].add(f"l:{row['session_hash']}")

    features_usage = [
        {
            "feature": b["feature"],
            "category": b["category"],
            "route": b["route"],
            "unique_users": len(b["users"]),
            "count": b["count"],
        }
        for b in feature_agg.values()
    ]
    features_usage.sort(key=lambda x: (x["unique_users"], x["count"]), reverse=True)

    # Real language breakdown
    total_lang_sessions = sum(int(r["sessions"] or 0) for r in umami_languages)
    language_breakdown = [
        {
            "language": r["code"],
            "code": r["code"],
            "sessions": int(r["sessions"] or 0),
            "pct": f"{round((int(r['sessions'] or 0) / total_lang_sessions) * 100, 1)}%" if total_lang_sessions else "0%",
        }
        for r in umami_languages
    ]

    # Real referral sources
    total_ref_visits = sum(int(r["visits"] or 0) for r in umami_referrers)
    referral_sources = []
    for r in umami_referrers:
        src = r["source"]
        if src == "(Direct)":
            badge = "Direct"
        elif "localhost" in src:
            badge = "Local Dev"
        elif "google" in src or "bing" in src or "duckduckgo" in src:
            badge = "Search"
        else:
            badge = "Referral"
        visits = int(r["visits"] or 0)
        referral_sources.append({
            "source": src,
            "visits": visits,
            "unique_sessions": int(r["unique_sessions"] or 0),
            "pct": f"{round((visits / total_ref_visits) * 100, 1)}%" if total_ref_visits else "0%",
            "badge": badge,
        })

    # Real totals (Umami + local_analytics, strictly zero when empty)
    total_reqs = int(u_summary.get("total_requests") or 0) + int(loc_summary.get("total_requests") or 0)
    unique_sess = int(u_summary.get("unique_sessions") or 0) + int(loc_summary.get("unique_sessions") or 0)
    unique_humans = int(u_summary.get("unique_sessions") or 0) + int(loc_summary.get("unique_human_users") or 0)
    bot_reqs = int(loc_summary.get("bot_requests") or 0)
    mobile_reqs = int(u_summary.get("mobile_requests") or 0) + int(loc_summary.get("mobile_requests") or 0)

    def _feature_count(route_prefix: str) -> int:
        return sum(f["count"] for f in features_usage if f["route"] == route_prefix)

    return {
        "app": "renter_help",
        "app_name": "Tenant Toolkit",
        "app_domain": "renter.help",
        "app_tagline": "Private-First Mobile & Web Advocacy Suite for Tenants & Advocates",
        "data_source": "Umami (fixit.rent) + local_analytics (app=renter_help)",
        "data_range": umami_data_range,
        "realtime": {
            "active_now": int(u_active_now.get("active_now") or 0) + int(loc_active_now.get("active_now") or 0),
            "requests_now": int(u_active_now.get("events_now") or 0) + int(loc_active_now.get("events_now") or 0),
            "active_30m": int(u_active_30m.get("active_30m") or 0) + int(loc_active_30m.get("active_30m") or 0),
        },
        "summary": {
            "total_requests": total_reqs,
            "unique_sessions": unique_sess,
            "unique_human_users": unique_humans,
            "bot_requests": bot_reqs,
            "mobile_requests": mobile_reqs,
            "repair_requests_count": _feature_count("/repair"),
            "eviction_scans_count": _feature_count("/eviction-defense"),
            "housing_searches_count": _feature_count("/housing-search"),
            "accommodation_letters_count": _feature_count("/accommodation"),
            "condition_reports_count": _feature_count("/condition"),
        },
        "live_feed": formatted_events,
        "features_usage": features_usage,
        "language_breakdown": language_breakdown,
        "referral_sources": referral_sources,
        "geo_locations": umami_geo,
        "devices": umami_devices,
        "top_pages": umami_pages,
    }

def get_unified_analytics(cur, minutes: int):
    tow = get_theyownwhat_analytics(cur, minutes)
    rh = get_renter_help_analytics(cur, minutes)

    # Combine metrics
    total_reqs = tow["summary"]["total_requests"] + rh["summary"]["total_requests"]
    total_sessions = tow["summary"]["unique_sessions"] + rh["summary"]["unique_sessions"]
    total_humans = tow["summary"]["unique_human_users"] + rh["summary"]["unique_human_users"]
    active_now = tow["realtime"]["active_now"] + rh["realtime"]["active_now"]
    active_30m = tow["realtime"]["active_30m"] + rh["realtime"]["active_30m"]

    # Combine and sort live feed
    combined_feed = tow["live_feed"][:35] + rh["live_feed"][:35]
    combined_feed.sort(key=lambda x: x.get("timestamp") or "", reverse=True)

    # Traffic share
    tow_pct = round((tow["summary"]["total_requests"] / max(1, total_reqs)) * 100, 1)
    rh_pct = round((rh["summary"]["total_requests"] / max(1, total_reqs)) * 100, 1)

    return {
        "app": "all",
        "app_name": "All Platforms (Unified)",
        "app_domain": "theyownwhat.net & renter.help",
        "app_tagline": "Cross-Platform Unified Housing Intelligence & Advocacy Suite",
        "realtime": {
            "active_now": active_now,
            "requests_now": tow["realtime"]["requests_now"] + rh["realtime"]["requests_now"],
            "active_30m": active_30m,
        },
        "summary": {
            "total_requests": total_reqs,
            "unique_sessions": total_sessions,
            "unique_human_users": total_humans,
            "bot_requests": tow["summary"]["bot_requests"] + rh["summary"].get("bot_requests", 0),
            "mobile_requests": tow["summary"]["mobile_requests"] + rh["summary"].get("mobile_requests", 0),
            "search_count": tow["summary"]["search_count"],
            "property_views": tow["summary"]["property_views"],
            "repair_requests_count": rh["summary"].get("repair_requests_count", 0),
            "eviction_scans_count": rh["summary"].get("eviction_scans_count", 0),
        },
        "platform_split": [
            {
                "app": "theyownwhat",
                "name": "They Own WHAT??",
                "domain": "theyownwhat.net",
                "requests": tow["summary"]["total_requests"],
                "users": tow["summary"]["unique_human_users"],
                "pct": tow_pct,
                "color": "#3b82f6"
            },
            {
                "app": "renter_help",
                "name": "Tenant Toolkit",
                "domain": "renter.help",
                "requests": rh["summary"]["total_requests"],
                "users": rh["summary"]["unique_human_users"],
                "pct": rh_pct,
                "color": "#10b981"
            }
        ],
        "live_feed": combined_feed[:70],
        "geo_locations": tow["geo_locations"][:15],
        "datasets": tow["datasets"],
        "features_usage": rh.get("features_usage", []),
        "language_breakdown": rh.get("language_breakdown", []),
        "devices": [
            {"device_type": "Mobile & Native App", "unique_sessions": tow["summary"]["mobile_requests"] + rh["summary"]["mobile_requests"], "total_requests": tow["summary"]["mobile_requests"] + rh["summary"]["mobile_requests"]},
            {"device_type": "Desktop Web", "unique_sessions": (total_reqs - tow["summary"]["mobile_requests"] - rh["summary"]["mobile_requests"]), "total_requests": (total_reqs - tow["summary"]["mobile_requests"] - rh["summary"]["mobile_requests"])}
        ]
    }
