"""
api/maintainer_action_items.py
==============================
Maintainer-only aggregate of everything on They Own WHAT?? that is waiting on a human:

  * reviewer `/review` reports in `pending` / `needs_human_review`
  * open general user feedback (`user_feedback`)
  * open fix requests (`docs/review-fix-queue.json`)
  * undecided weekly Gemini audit review items
  * pending representative network-label candidates
  * data sources whose last refresh failed

Consumed by the Renter Toolkit admin dashboard (https://admin.renter.help/#tow), which
proxies `GET /api/maintainer/action-items` from the host. Authorization mirrors the
other maintainer endpoints: direct localhost requests, or a signed `*` review token.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from psycopg2.extras import RealDictCursor

from api.audit_review_routes import _authorize_request, load_review_state, sign_review_token
from api.reviewer_feedback_routes import _connect, build_revert_report_url, ensure_reviewer_feedback_tables
from api.source_freshness import find_owner_parcels, loaded_source_vintage

router = APIRouter()

OPEN_REPORT_STATUSES = ("pending", "needs_human_review")
KIND_ORDER = ["review_report", "user_feedback", "fix_queue", "weekly_audit", "label_candidates", "data_source"]


def public_base_url() -> str:
    return (os.environ.get("PUBLIC_BASE_URL") or "https://theyownwhat.net").strip().rstrip("/")


def admin_dashboard_url() -> str:
    return (os.environ.get("ADMIN_DASHBOARD_URL") or "https://admin.renter.help").strip().rstrip("/")


def admin_item_url(item_id: str) -> str:
    """Direct deep link to an item card in the Renter Toolkit admin dashboard."""
    return f"{admin_dashboard_url()}/#tow-{quote(str(item_id), safe='-_')}"


def _iso(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return str(v)


def _as_dict(v: Any) -> Dict[str, Any]:
    if isinstance(v, dict):
        return v
    if isinstance(v, str):
        try:
            parsed = json.loads(v)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


def _link(label: str, href: str, kind: str = "public") -> Optional[Dict[str, str]]:
    href = str(href or "").strip()
    if not href.startswith(("https://", "http://")):
        return None
    return {"label": label, "href": href, "kind": kind}


def _snapshot_for_report(conn, rep: Dict[str, Any], freshness: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    for src in (freshness.get("sources") or {}).values():
        vint = (src or {}).get("vintage")
        if vint and vint.get("sourceVintage"):
            return vint
    parcels = find_owner_parcels(conn, str(rep.get("jurisdiction") or ""), str(rep.get("target_value") or ""), limit=1)
    if parcels and parcels[0].get("source_system"):
        vint = loaded_source_vintage(conn, parcels[0]["source_system"], str(rep.get("jurisdiction") or ""))
        if vint.get("sourceVintage"):
            vint["parcel"] = parcels[0]
            return vint
    return None


def _review_report_items(conn) -> List[Dict[str, Any]]:
    ensure_reviewer_feedback_tables(conn)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT id, created_at, status, report_kind, jurisdiction, network_name, target_type,
                   target_value, related_target_type, related_target_value, reason_code, explanation,
                   evidence_url, source_path, evaluation_summary, reviewer_email
            FROM network_error_reports
            WHERE status = ANY(%s)
            ORDER BY created_at DESC
            LIMIT 100
            """,
            (list(OPEN_REPORT_STATUSES),),
        )
        rows = cur.fetchall()

    base = public_base_url()
    items: List[Dict[str, Any]] = []
    for r in rows:
        rid = int(r["id"])
        summ = _as_dict(r.get("evaluation_summary"))
        evidence = _as_dict(summ.get("evidence"))
        root = _as_dict(evidence.get("root_cause_diagnosis"))
        freshness = _as_dict(evidence.get("source_freshness"))
        jur = str(r.get("jurisdiction") or "").upper()
        kind = str(r.get("report_kind") or "")
        rel = str(r.get("related_target_value") or "")
        title = f"Review #{rid} ({kind.replace('_', ' ')}): {r.get('target_value')}" + (f" ↔ {rel}" if rel else "")
        details = []
        if r.get("explanation"):
            details.append(f"Reviewer note: {r['explanation']}")
        if root.get("primary_cause"):
            details.append(f"Root cause: {root['primary_cause']} — {root.get('summary', '')}")
        for f in root.get("systemic_data_hygiene_findings") or []:
            details.append(f"Data hygiene: {f.get('category')} — {f.get('generalized_fix_hint', '')}")
        for p in freshness.get("parcels") or []:
            up = p.get("upstream") or {}
            if up.get("found"):
                details.append(f"Upstream owner of {p.get('bbl')} now: {up.get('owner')} (loaded: {p.get('owner_name')})")
        details.append(f"Reviewer email: {r.get('reviewer_email') or 'not provided'}")

        snapshot = _snapshot_for_report(conn, r, freshness)
        links = [
            _link("Open reviewer page", f"{base}{r.get('source_path') or ''}" if r.get("source_path") else "", "public"),
            _link("Evidence URL", r.get("evidence_url") or "", "source"),
        ]
        for p in (freshness.get("parcels") or [])[:3]:
            links.append(_link(f"County record {p.get('bbl')}", p.get("cama_site_link") or "", "source"))
        if snapshot and (snapshot.get("parcel") or {}).get("cama_site_link"):
            links.append(_link(f"County record {snapshot['parcel'].get('bbl')}", snapshot["parcel"]["cama_site_link"], "source"))
        for s in freshness.get("supersedingLayers") or []:
            links.append(_link(f"Newer upstream layer: {s.get('name')}", s.get("url") or "", "source"))
        links.append(_link("Revert / dismiss (signed)", build_revert_report_url(base, rid), "action"))

        items.append({
            "id": f"review-report-{rid}",
            "kind": "review_report",
            "severity": "high" if r["status"] == "needs_human_review" else "medium",
            "status": r["status"],
            "jurisdiction": jur,
            "title": title,
            "summary": str(summ.get("rationale") or "Awaiting nightly evaluation."),
            "details": details,
            "createdAt": _iso(r.get("created_at")),
            "snapshot": snapshot,
            "refresh": ({**freshness.get("refresh"), "checkedAt": freshness.get("checkedAt")} if isinstance(freshness.get("refresh"), dict) else None),
            "links": [l for l in links if l],
        })
    return items


def _user_feedback_items(conn) -> List[Dict[str, Any]]:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT to_regclass('user_feedback') AS t")
        if not cur.fetchone()["t"]:
            return []
        cur.execute(
            """
            SELECT id, report_type, description, status, created_at, jurisdiction, page_url,
                   evidence_url, reviewer_email, assessment_status, assessment_summary
            FROM user_feedback
            WHERE status NOT IN ('closed', 'resolved', 'ignored_spam')
            ORDER BY created_at DESC
            LIMIT 100
            """
        )
        rows = cur.fetchall()
    base = public_base_url()
    items = []
    for r in rows:
        fid = int(r["id"])
        assess = _as_dict(r.get("assessment_summary"))
        desc = str(r.get("description") or "")
        page = str(r.get("page_url") or "")
        items.append({
            "id": f"user-feedback-{fid}",
            "kind": "user_feedback",
            "severity": "medium",
            "status": f"{r.get('status')} / assessment {r.get('assessment_status') or 'pending'}",
            "jurisdiction": str(r.get("jurisdiction") or "").upper(),
            "title": f"Feedback #{fid} ({r.get('report_type') or 'general'})",
            "summary": desc[:400] + ("…" if len(desc) > 400 else ""),
            "details": [d for d in [
                f"Assessment: {assess.get('summary') or assess.get('rationale')}" if assess else "",
                f"Reporter email: {r.get('reviewer_email') or 'not provided'}",
            ] if d],
            "createdAt": _iso(r.get("created_at")),
            "snapshot": None,
            "refresh": None,
            "links": [l for l in [
                _link("Page reported", page if page.startswith("http") else (f"{base}{page}" if page.startswith("/") else ""), "public"),
                _link("Evidence URL", r.get("evidence_url") or "", "source"),
            ] if l],
        })
    return items


def _review_state_items() -> List[Dict[str, Any]]:
    state = load_review_state()
    base = public_base_url()
    queue_href = f"{base}/api/audit-review/queue?{urlencode({'token': sign_review_token('*')})}"
    items: List[Dict[str, Any]] = []
    for fx in state["fixQueue"]["openItems"]:
        fid = str(fx.get("id") or fx.get("itemKey") or len(items))
        items.append({
            "id": f"fix-{fid}",
            "kind": "fix_queue",
            "severity": "high" if str(fx.get("severity") or "").lower() == "release_blocker" else "medium",
            "status": "open",
            "jurisdiction": str(fx.get("jurisdiction") or "").upper(),
            "title": f"[{fx.get('domain') or 'Fix'}] {fx.get('title') or fid}",
            "summary": str(fx.get("explanation") or ""),
            "details": [f"Item key: {fx.get('itemKey')}"] if fx.get("itemKey") else [],
            "createdAt": fx.get("createdAt"),
            "snapshot": None, "refresh": None,
            "links": [l for l in [_link("TOW audit queue (signed)", queue_href, "action")] if l],
        })
    decided = {str(d.get("itemKey") or "") for d in state["decisions"]}
    audit = state["latestAudit"]
    for ri in audit.get("reviewItems") or []:
        key = str(ri.get("item_key") or "")
        if not key or key in decided:
            continue
        items.append({
            "id": f"audit-{key}",
            "kind": "weekly_audit",
            "severity": "low",
            "status": "awaiting sign-off",
            "jurisdiction": str(ri.get("jurisdiction") or "").upper(),
            "title": f"[{ri.get('domain') or 'Audit'}] {ri.get('title') or key}",
            "summary": str(ri.get("why") or ""),
            "details": [str(d) for d in (ri.get("details") or [])][:8] + [f"Weekly audit generated {audit.get('generatedAt')}"],
            "createdAt": audit.get("generatedAt"),
            "snapshot": None, "refresh": None,
            "links": [l for l in [_link("TOW audit queue (signed)", queue_href, "action")] if l],
        })
    return items


def _label_candidate_items(conn) -> List[Dict[str, Any]]:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT to_regclass('network_label_audit_candidates') AS t")
        if not cur.fetchone()["t"]:
            return []
        cur.execute(
            """
            SELECT jurisdiction, COUNT(*) AS n, MIN(created_at) AS oldest
            FROM network_label_audit_candidates WHERE status = 'pending_review'
            GROUP BY jurisdiction
            ORDER BY CASE WHEN LOWER(jurisdiction) = 'ca' THEN 1 ELSE 0 END ASC, n DESC
            """
        )
        rows = cur.fetchall()
        cur.execute(
            """
            SELECT id, jurisdiction, COALESCE(current_operator_name, current_display_name) AS cur_nm,
                   suggested_operator_name, rationale
            FROM network_label_audit_candidates
            WHERE status = 'pending_review'
            ORDER BY CASE WHEN LOWER(jurisdiction) = 'ca' THEN 1 ELSE 0 END ASC, created_at DESC, id DESC
            LIMIT 4
            """
        )
        samples = cur.fetchall()
    if not rows:
        return []
    total = sum(int(r["n"]) for r in rows)
    queue_href = f"{public_base_url()}/api/audit-review/queue?{urlencode({'token': sign_review_token('*')})}"
    sample_lines = [
        f"Sample #{s['id']} [{str(s['jurisdiction']).upper()}]: {s['cur_nm']} → {s['suggested_operator_name']} — {str(s.get('rationale') or '')[:140]}"
        for s in samples
    ]
    jur_counts = ", ".join(f"{str(r['jurisdiction']).upper()}: {int(r['n']):,}" for r in rows[:12])
    return [{
        "id": "label-candidates",
        "kind": "label_candidates",
        "severity": "low",
        "status": "pending_review",
        "jurisdiction": "ALL",
        "title": f"{total:,} cited parent-operator network labels awaiting review",
        "summary": (
            "Tier-2 web-grounded parent brand proposals for LLC/SPV networks (e.g. GARDENS OWNER LLC → Blackstone BREIT). "
            "Open the Evidence Queue to see quoted public snippets, source URLs, live deed LLCs, caution flags, and batch multi-select Approve / Decline."
        ),
        "details": [f"By jurisdiction: {jur_counts}"] + sample_lines,
        "createdAt": _iso(min(r["oldest"] for r in rows)),
        "snapshot": None, "refresh": None,
        "links": [l for l in [_link("Open Evidence Queue & Batch Approve (signed)", queue_href, "action")] if l],
    }]


def _data_source_items(conn) -> List[Dict[str, Any]]:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT source_name, source_type, last_refreshed_at, refresh_status, details
            FROM data_source_status
            WHERE LOWER(refresh_status) IN ('failure', 'failed', 'error')
            ORDER BY last_refreshed_at DESC NULLS LAST
            LIMIT 50
            """
        )
        rows = cur.fetchall()
    items = []
    for r in rows:
        det = _as_dict(r.get("details"))
        items.append({
            "id": f"source-{str(r['source_name']).lower().replace('_', '-')}",
            "kind": "data_source",
            "severity": "medium",
            "status": r["refresh_status"],
            "jurisdiction": str(det.get("jurisdiction") or det.get("state") or "").upper(),
            "title": f"Data source refresh failed: {r['source_name']}",
            "summary": str(det.get("error") or det.get("message") or det.get("note") or "")[:400],
            "details": [f"Type: {r['source_type']}", f"Last attempt: {_iso(r['last_refreshed_at'])}"],
            "createdAt": _iso(r.get("last_refreshed_at")),
            "snapshot": None, "refresh": None,
            "links": [l for l in [_link("Upstream source", det.get("source_url") or det.get("url") or det.get("portal_url") or "", "source")] if l],
        })
    return items


def collect_action_items(conn) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    errors: List[str] = []
    for fn in (_review_report_items, _user_feedback_items, _label_candidate_items, _data_source_items):
        try:
            items.extend(fn(conn))
        except Exception as exc:  # keep partial results
            conn.rollback()
            errors.append(f"{fn.__name__}: {str(exc)[:200]}")
    try:
        items.extend(_review_state_items())
    except Exception as exc:
        errors.append(f"_review_state_items: {str(exc)[:200]}")

    for it in items:
        it["dashboardUrl"] = admin_item_url(it["id"])
    items.sort(key=lambda i: (KIND_ORDER.index(i["kind"]) if i["kind"] in KIND_ORDER else 99, {"high": 0, "medium": 1, "low": 2}.get(i["severity"], 3)))
    by_kind: Dict[str, int] = {}
    for it in items:
        by_kind[it["kind"]] = by_kind.get(it["kind"], 0) + 1
    return {
        "ok": True,
        "generatedAt": _iso(datetime.now(timezone.utc)),
        "publicBaseUrl": public_base_url(),
        "dashboardUrl": f"{admin_dashboard_url()}/#tow",
        "counts": {
            "total": len(items),
            "needsHuman": sum(1 for i in items if i["severity"] == "high"),
            "byKind": by_kind,
        },
        "errors": errors,
        "items": items,
    }


@router.get("/api/maintainer/action-items")
def get_maintainer_action_items(request: Request, token: str = Query("")):
    ok, _, err = _authorize_request(request, token, expected_item_key="*")
    if not ok:
        raise HTTPException(status_code=403, detail=err)
    conn = _connect()
    try:
        return collect_action_items(conn)
    finally:
        conn.close()
