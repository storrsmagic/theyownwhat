"""
1-Click Email Review & Automated Fix-Queue Endpoints (`api/audit_review_routes.py`)
===================================================================================
Mirrors the Renter Toolkit (`admin.renter.help/quick-decision`) maintainer review
and self-healing fix-queue workflow for They Own WHAT??:

- `GET  /api/audit-review/quick-decision`     -> Safe against email link prefetchers
  (zero state mutation on HTTP GET); renders an accessible, CSP-strict confirmation &
  reason-entry form pre-populated from the HMAC-signed email link.
- `GET  /api/audit-review/quick-decision.js`  -> External script (`defer`, no inline JS).
- `POST /api/audit-review/act`                -> Executes `approve`, `reject` (adds an
  `OPEN` item to `docs/review-fix-queue.json`), or `undo`, persisting to both JSON
  review ledgers in `docs/` and PostgreSQL `audit_review_decisions`.
- `GET  /api/audit-review/queue`              -> Displays all open/resolved fix-queue
  items and active weekly review sign-offs (HTML or JSON).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

logger = logging.getLogger("they-own-what.audit-review")

router = APIRouter(prefix="/api/audit-review", tags=["audit-review"])

_FILE_LOCK = threading.Lock()

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DECISIONS_PATH = ROOT_DIR / "docs" / "weekly-review-decisions.json"
DEFAULT_FIX_QUEUE_PATH = ROOT_DIR / "docs" / "review-fix-queue.json"
DEFAULT_LATEST_AUDIT_PATH = ROOT_DIR / "docs" / "benchmarks" / "latest-weekly-gemini-audit.json"

CSP_HEADER = (
    "default-src 'self'; "
    "img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

PRESET_REJECTION_REASONS: Tuple[str, ...] = (
    "Broken or wrong URL / data source",
    "Third-party / false-positive entity merge",
    "Inaccurate limitations or UI copy",
    "Confirmed code or query bug — fix & add regression test",
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_utc(dt: Optional[datetime] = None) -> str:
    target = dt or _utc_now()
    return target.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def get_review_signing_secret(env: Optional[Dict[str, str]] = None) -> bytes:
    """
    Derive a deterministic HMAC-SHA256 signing key from AUDIT_REVIEW_SECRET or
    ALERT_EMAIL_PASS / MAIL_PASSWORD so host CLI scripts, ctdata_api containers,
    and GitHub Actions `render-from-latest` runs sign and verify the exact same
    1-click email links without requiring duplicate secret setup.
    """
    source_env = env if env is not None else os.environ
    explicit = (source_env.get("AUDIT_REVIEW_SECRET") or "").strip()
    if explicit:
        return hashlib.sha256(f"tow-audit-review-v1:{explicit}".encode("utf-8")).digest()

    mail_secret = "".join(
        (source_env.get("ALERT_EMAIL_PASS") or source_env.get("MAIL_PASSWORD") or "").split()
    )
    if mail_secret:
        return hashlib.sha256(f"tow-audit-review-mail-v1:{mail_secret}".encode("utf-8")).digest()

    gemini_secret = (source_env.get("GEMINI_KEY") or source_env.get("GEMINI_API_KEY") or "").strip()
    if gemini_secret:
        return hashlib.sha256(f"tow-audit-review-gemini-v1:{gemini_secret}".encode("utf-8")).digest()

    return hashlib.sha256(b"tow-audit-review-derived-v1:theyownwhat-local-dev-only-secret").digest()


def sign_review_token(
    item_key: str,
    *,
    reviewer: str = "salmunk@gmail.com",
    ttl_days: int = 30,
    now_ts: Optional[int] = None,
    secret: Optional[bytes] = None,
) -> str:
    """Create a URL-safe HMAC-SHA256 token bound to `item_key` (or `*` for dashboard/all)."""
    issued = int(now_ts if now_ts is not None else time.time())
    exp = issued + max(1, int(ttl_days)) * 86400
    payload_obj = {
        "k": str(item_key or "").strip(),
        "r": str(reviewer or "salmunk@gmail.com").strip(),
        "exp": exp,
    }
    payload_bytes = json.dumps(payload_obj, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(payload_bytes).decode("ascii").rstrip("=")
    key = secret if secret is not None else get_review_signing_secret()
    sig = hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"{payload_b64}.{sig_b64}"


def verify_review_token(
    token: str,
    *,
    expected_item_key: Optional[str] = None,
    now_ts: Optional[int] = None,
    secret: Optional[bytes] = None,
) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """Verify an HMAC-signed email review token."""
    clean = str(token or "").strip()
    if not clean or "." not in clean:
        return False, None, "Missing or malformed review signature token."
    payload_b64, sig_b64 = clean.split(".", 1)
    if not payload_b64 or not sig_b64:
        return False, None, "Malformed review token segments."

    key = secret if secret is not None else get_review_signing_secret()
    expected_sig = hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).digest()
    expected_sig_b64 = base64.urlsafe_b64encode(expected_sig).decode("ascii").rstrip("=")
    if not hmac.compare_digest(sig_b64, expected_sig_b64):
        return False, None, "Invalid review token signature."

    try:
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except Exception:
        return False, None, "Invalid review token payload encoding."

    now_val = int(now_ts if now_ts is not None else time.time())
    exp = int(payload.get("exp") or 0)
    if exp < now_val:
        return False, None, "This email review link has expired. Open the latest weekly audit email."

    tok_key = str(payload.get("k") or "").strip()
    if expected_item_key and tok_key not in ("*", expected_item_key):
        return False, None, "Token item_key does not match the requested review item."

    return True, payload, ""


def build_quick_decision_url(
    base_url: str,
    *,
    decision: str,
    item_key: str,
    title: str = "",
    domain: str = "",
    jurisdiction: str = "",
    reason: str = "",
    reviewer: str = "salmunk@gmail.com",
    ttl_days: int = 30,
    secret: Optional[bytes] = None,
) -> str:
    clean_base = str(base_url or "https://theyownwhat.net").strip().rstrip("/")
    token = sign_review_token(
        item_key,
        reviewer=reviewer,
        ttl_days=ttl_days,
        secret=secret,
    )
    params: Dict[str, str] = {
        "decision": decision,
        "item_key": item_key,
        "token": token,
    }
    if title:
        params["title"] = title[:180]
    if domain:
        params["domain"] = domain[:80]
    if jurisdiction:
        params["jurisdiction"] = jurisdiction[:40]
    if reason:
        params["reason"] = reason[:180]
    return f"{clean_base}/api/audit-review/quick-decision?{urlencode(params)}"


def _is_direct_local_request(request: Request) -> bool:
    host_hdr = (request.headers.get("host") or "").split(":", 1)[0].strip().lower()
    if host_hdr not in ("localhost", "127.0.0.1", "[::1]"):
        return False
    forwarded = (request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for") or "").strip()
    if forwarded and forwarded.split(",", 1)[0].strip() not in ("127.0.0.1", "::1"):
        return False
    return True


def _authorize_request(
    request: Request,
    token: str,
    expected_item_key: Optional[str] = None,
) -> Tuple[bool, str, str]:
    if token:
        ok, payload, err = verify_review_token(token, expected_item_key=expected_item_key)
        if ok and payload:
            return True, str(payload.get("r") or "salmunk@gmail.com"), ""
        return False, "", err
    if _is_direct_local_request(request):
        return True, "local-maintainer", ""
    return False, "", "Missing signed email review token."


def _read_json_file(path: Path, default: Dict[str, Any]) -> Dict[str, Any]:
    if not path.exists():
        return dict(default)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return dict(default)


def _write_json_file(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp_path.replace(path)


def load_review_state(
    *,
    decisions_path: Path = DEFAULT_DECISIONS_PATH,
    fix_queue_path: Path = DEFAULT_FIX_QUEUE_PATH,
    latest_audit_path: Path = DEFAULT_LATEST_AUDIT_PATH,
) -> Dict[str, Any]:
    decisions_doc = _read_json_file(decisions_path, {"schemaVersion": 1, "decisions": []})
    fix_doc = _read_json_file(fix_queue_path, {"schemaVersion": 1, "items": []})
    audit_doc = _read_json_file(latest_audit_path, {})

    decisions = [d for d in (decisions_doc.get("decisions") or []) if isinstance(d, dict)]
    fix_items = [i for i in (fix_doc.get("items") or []) if isinstance(i, dict)]
    open_fixes = [i for i in fix_items if str(i.get("status", "")).upper() == "OPEN"]
    resolved_fixes = [i for i in fix_items if str(i.get("status", "")).upper() == "RESOLVED"]
    review_items = [r for r in (audit_doc.get("review_items") or []) if isinstance(r, dict)]

    return {
        "decisions": decisions,
        "fixQueue": {
            "allItems": fix_items,
            "openItems": open_fixes,
            "resolvedItems": resolved_fixes,
        },
        "latestAudit": {
            "generatedAt": audit_doc.get("generated_at"),
            "model": audit_doc.get("gemini_model"),
            "headline": audit_doc.get("headline"),
            "reviewItems": review_items,
        },
    }


def _persist_db_decision_best_effort(
    *,
    item_key: str,
    decision: str,
    domain: str,
    jurisdiction: str,
    title: str,
    note: str,
    reviewer: str,
    fix_id: Optional[str] = None,
) -> None:
    try:
        import psycopg2

        db_url = os.environ.get("DATABASE_URL")
        if not db_url:
            return
        conn = psycopg2.connect(db_url, connect_timeout=3)
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS audit_review_decisions (
                            id SERIAL PRIMARY KEY,
                            item_key TEXT NOT NULL,
                            decision TEXT NOT NULL,
                            domain TEXT,
                            jurisdiction TEXT,
                            title TEXT,
                            note TEXT,
                            reviewer TEXT,
                            fix_id TEXT,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        )
                        """
                    )
                    cur.execute(
                        """
                        INSERT INTO audit_review_decisions
                            (item_key, decision, domain, jurisdiction, title, note, reviewer, fix_id)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (item_key, decision, domain, jurisdiction, title, note, reviewer, fix_id),
                    )
        finally:
            conn.close()
    except Exception as exc:
        logger.debug("Optional audit_review_decisions DB log skipped: %s", exc)


def _fetch_label_candidate_context(
    item_key: str,
    *,
    limit: int = 25,
    offset: int = 0,
    jurisdiction: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Load live external-source label candidate details from PostgreSQL when `item_key` starts with `label-candidate:`."""
    clean = str(item_key or "").strip()
    if not clean.startswith("label-candidate:"):
        return None
    suffix = clean.split(":", 1)[1].strip()
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        return None
    try:
        import psycopg2
        from psycopg2.extras import RealDictCursor
        from updater.post_rebuild_label_audit import (
            enrich_candidates_with_live_network_facts,
            ensure_representative_profile_tables,
            fetch_pending_candidates,
        )

        conn = psycopg2.connect(db_url, connect_timeout=4)
        try:
            ensure_representative_profile_tables(conn)
            if suffix == "approve-all":
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute(
                        """
                        SELECT LOWER(jurisdiction) AS jur, COUNT(*)::int AS cnt
                        FROM network_label_audit_candidates
                        WHERE status = 'pending_review'
                        GROUP BY LOWER(jurisdiction)
                        ORDER BY CASE WHEN LOWER(jurisdiction) = 'ca' THEN 1 ELSE 0 END ASC, cnt DESC, jur ASC
                        """
                    )
                    by_jur = [dict(r) for r in cur.fetchall()]
                total_all = sum(int(r["cnt"]) for r in by_jur)
                jur_clean = str(jurisdiction or "").strip().lower()
                filtered_total = (
                    sum(int(r["cnt"]) for r in by_jur if r["jur"] == jur_clean)
                    if jur_clean and jur_clean != "all"
                    else total_all
                )
                pending = fetch_pending_candidates(
                    conn,
                    limit=limit,
                    offset=offset,
                    jurisdiction=jur_clean or None,
                )
                return {
                    "mode": "approve-all",
                    "count": len(pending),
                    "totalPending": total_all,
                    "filteredTotal": filtered_total,
                    "byJurisdiction": by_jur,
                    "candidates": pending,
                }
            cid = int(suffix)
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    """
                    SELECT c.*, rp.primary_hq_address AS current_hq_address,
                           rp.representative_human_name AS current_representative_person,
                           rp.business_count AS entity_count
                    FROM network_label_audit_candidates c
                    LEFT JOIN network_representative_profiles rp
                      ON rp.jurisdiction = c.jurisdiction AND rp.network_key = c.network_key
                    WHERE c.id = %s
                    """,
                    (cid,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                enriched = enrich_candidates_with_live_network_facts(conn, [dict(row)])
                return {"mode": "single", "candidate": enriched[0]}
        finally:
            conn.close()
    except Exception as exc:
        logger.debug("Label candidate context load skipped for %s: %s", item_key, exc)
        return None


def _execute_label_candidate_decision(
    *,
    decision: str,
    item_key: str,
    undo_descriptor: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Apply `approve`, `reject`, or `undo` for `label-candidate:<id>` or `label-candidate:approve-all`
    directly against PostgreSQL `network_label_audit_candidates` and `network_representative_profiles`.
    """
    clean = str(item_key or "").strip()
    if not clean.startswith("label-candidate:") and not (
        isinstance(undo_descriptor, dict) and undo_descriptor.get("type") == "label_candidates"
    ):
        return None

    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        raise HTTPException(status_code=503, detail="DATABASE_URL is not configured for label candidate approval.")

    import psycopg2
    from updater.post_rebuild_label_audit import (
        approve_candidate,
        ensure_representative_profile_tables,
        fetch_pending_candidates,
        reject_candidate,
        revert_candidate,
    )

    clean_dec = str(decision or "").strip().lower()
    conn = psycopg2.connect(db_url, connect_timeout=5)
    try:
        ensure_representative_profile_tables(conn)
        if clean_dec == "undo":
            desc = undo_descriptor or {}
            items = desc.get("items") or []
            reverted = 0
            for item in items:
                cid = int(item["id"])
                revert_candidate(conn, cid, prior_profile=item.get("prior_profile"))
                reverted += 1
            return {
                "summary": f"Reverted {reverted} representative network label decision(s) back to pending review.",
                "undoDescriptor": None,
            }

        suffix = clean.split(":", 1)[1].strip()
        batch_ids: Optional[List[int]] = None
        if suffix.startswith("batch:"):
            raw_ids = [tok.strip() for tok in suffix.split(":", 1)[1].split(",") if tok.strip()]
            parsed_ids: List[int] = []
            seen_ids = set()
            for tok in raw_ids:
                if not tok.isdigit():
                    raise HTTPException(status_code=400, detail=f"Invalid batch candidate ID '{tok}'.")
                cid_int = int(tok)
                if cid_int not in seen_ids:
                    seen_ids.add(cid_int)
                    parsed_ids.append(cid_int)
            if not parsed_ids:
                raise HTTPException(status_code=400, detail="No candidate IDs provided in batch request.")
            if len(parsed_ids) > 200:
                raise HTTPException(status_code=400, detail="Batch size cannot exceed 200 candidates per request.")
            batch_ids = parsed_ids

        if clean_dec == "approve":
            if batch_ids is not None:
                undo_items = []
                for cid_int in batch_ids:
                    res = approve_candidate(conn, cid_int)
                    undo_items.append({"id": cid_int, "prior_profile": res.get("prior_profile")})
                return {
                    "summary": f"Approved and published {len(undo_items)} selected network label(s) to live cards (caches invalidated).",
                    "appliedIds": [x["id"] for x in undo_items],
                    "undoDescriptor": {"type": "label_candidates", "items": undo_items} if undo_items else None,
                }
            if suffix == "approve-all":
                pending = fetch_pending_candidates(conn, limit=100)
                undo_items = []
                for p in pending:
                    res = approve_candidate(conn, int(p["id"]))
                    undo_items.append({"id": int(p["id"]), "prior_profile": res.get("prior_profile")})
                return {
                    "summary": (
                        f"Approved and published {len(undo_items)} verified external-source network label(s) to live cards."
                        if undo_items
                        else "No pending external-source label candidates remained to approve."
                    ),
                    "undoDescriptor": {"type": "label_candidates", "items": undo_items} if undo_items else None,
                }
            cid = int(suffix)
            res = approve_candidate(conn, cid)
            return {
                "summary": (
                    f'Approved and published "{res.get("suggested_operator_name")}" '
                    f'for {str(res.get("jurisdiction") or "").upper()} (cache invalidated — live immediately).'
                ),
                "undoDescriptor": {
                    "type": "label_candidates",
                    "items": [{"id": cid, "prior_profile": res.get("prior_profile")}],
                },
            }

        if clean_dec == "reject":
            if batch_ids is not None:
                undo_items = []
                for cid_int in batch_ids:
                    reject_candidate(conn, cid_int)
                    undo_items.append({"id": cid_int, "prior_profile": None})
                return {
                    "summary": f"Declined {len(undo_items)} selected network label candidate(s) — keeping deterministic registry labels.",
                    "appliedIds": [x["id"] for x in undo_items],
                    "undoDescriptor": {"type": "label_candidates", "items": undo_items} if undo_items else None,
                }
            if suffix == "approve-all":
                raise HTTPException(status_code=400, detail="Decline candidates via batch selection or individually rather than approve-all.")
            cid = int(suffix)
            res = reject_candidate(conn, cid)
            return {
                "summary": (
                    f'Declined "{res.get("suggested_operator_name")}" for '
                    f'{str(res.get("jurisdiction") or "").upper()} — keeping the deterministic registry label.'
                ),
                "undoDescriptor": {"type": "label_candidates", "items": [{"id": cid, "prior_profile": None}]},
            }
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    finally:
        conn.close()
    return None


def record_review_decision(
    *,
    decision: str,
    item_key: str,
    title: str = "",
    domain: str = "Weekly Audit",
    jurisdiction: str = "",
    preset_reasons: Optional[List[str]] = None,
    explanation: str = "",
    reviewer: str = "salmunk@gmail.com",
    undo_descriptor: Optional[Dict[str, Any]] = None,
    max_age_days: int = 90,
    decisions_path: Path = DEFAULT_DECISIONS_PATH,
    fix_queue_path: Path = DEFAULT_FIX_QUEUE_PATH,
    latest_audit_path: Path = DEFAULT_LATEST_AUDIT_PATH,
) -> Dict[str, Any]:
    """
    Execute `approve`, `reject`, or `undo` atomically against
    `docs/weekly-review-decisions.json` and `docs/review-fix-queue.json`.
    """
    clean_decision = str(decision or "").strip().lower()
    clean_key = str(item_key or "").strip()
    now_iso = _iso_utc()
    expires_iso = _iso_utc(_utc_now() + timedelta(days=max(1, int(max_age_days))))

    with _FILE_LOCK:
        decisions_doc = _read_json_file(decisions_path, {"schemaVersion": 1, "decisions": []})
        fix_doc = _read_json_file(fix_queue_path, {"schemaVersion": 1, "items": []})
        audit_doc = _read_json_file(latest_audit_path, {})

        decisions_list: List[Dict[str, Any]] = [
            d for d in (decisions_doc.get("decisions") or []) if isinstance(d, dict)
        ]
        fix_items: List[Dict[str, Any]] = [
            i for i in (fix_doc.get("items") or []) if isinstance(i, dict)
        ]
        audit_items_by_key = {
            str(r.get("item_key") or ""): r
            for r in (audit_doc.get("review_items") or [])
            if isinstance(r, dict) and r.get("item_key")
        }

        matched_item = audit_items_by_key.get(clean_key, {})
        resolved_title = (title or matched_item.get("title") or clean_key or "Weekly audit review item").strip()
        resolved_domain = (domain or matched_item.get("domain") or "Weekly Audit").strip()
        resolved_jur = (jurisdiction or matched_item.get("jurisdiction") or "").strip()

        if clean_decision == "approve":
            if clean_key == "approve-all-pending":
                keys_to_approve = list(audit_items_by_key.keys()) or ["approve-all-pending"]
            else:
                keys_to_approve = [clean_key]

            decisions_list = [d for d in decisions_list if d.get("itemKey") not in set(keys_to_approve)]
            for k in keys_to_approve:
                m_item = audit_items_by_key.get(k, {})
                decisions_list.append(
                    {
                        "itemKey": k,
                        "disposition": "approved",
                        "title": m_item.get("title") or resolved_title,
                        "domain": m_item.get("domain") or resolved_domain,
                        "jurisdiction": m_item.get("jurisdiction") or resolved_jur,
                        "reviewer": reviewer,
                        "reviewedAt": now_iso,
                        "expiresAt": expires_iso,
                        "note": explanation.strip() or "Approved via 1-click weekly audit email review.",
                    }
                )
            decisions_doc["schemaVersion"] = 1
            decisions_doc["updatedAt"] = now_iso
            decisions_doc["decisions"] = decisions_list
            _write_json_file(decisions_path, decisions_doc)

            _persist_db_decision_best_effort(
                item_key=",".join(keys_to_approve),
                decision="approve",
                domain=resolved_domain,
                jurisdiction=resolved_jur,
                title=resolved_title,
                note=explanation.strip() or "Approved via 1-click email review.",
                reviewer=reviewer,
            )
            return {
                "ok": True,
                "decision": "approve",
                "summary": (
                    f"Approved all {len(keys_to_approve)} pending weekly review item(s) ({max_age_days}-day sign-off window)."
                    if clean_key == "approve-all-pending"
                    else f'Approved "{resolved_title}" ({max_age_days}-day sign-off window).'
                ),
                "undoDescriptor": {"type": "decisions", "itemKeys": keys_to_approve},
            }

        if clean_decision == "reject":
            reasons_clean = [str(r).strip() for r in (preset_reasons or []) if str(r).strip()]
            note_parts = []
            if reasons_clean:
                note_parts.append(f"[{'; '.join(reasons_clean)}]")
            if explanation.strip():
                note_parts.append(explanation.strip())
            final_explanation = (
                " ".join(note_parts).strip()
                or "Declined via 1-click weekly audit email — investigate and remediate in automated optimization run."
            )

            fix_id = f"fix-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:6]}"
            new_fix = {
                "id": fix_id,
                "status": "OPEN",
                "itemKey": clean_key or f"manual:{fix_id}",
                "domain": resolved_domain,
                "jurisdiction": resolved_jur,
                "title": resolved_title,
                "presetReasons": reasons_clean,
                "explanation": final_explanation,
                "reviewer": reviewer,
                "createdAt": now_iso,
                "resolvedAt": None,
                "resolutionNote": None,
            }
            # Remove any stale approval for the same itemKey so it isn't treated as approved
            if clean_key:
                decisions_list = [d for d in decisions_list if d.get("itemKey") != clean_key]
                decisions_doc["updatedAt"] = now_iso
                decisions_doc["decisions"] = decisions_list
                _write_json_file(decisions_path, decisions_doc)

            fix_items.insert(0, new_fix)
            fix_doc["schemaVersion"] = 1
            fix_doc["updatedAt"] = now_iso
            fix_doc["items"] = fix_items
            _write_json_file(fix_queue_path, fix_doc)

            _persist_db_decision_best_effort(
                item_key=clean_key or fix_id,
                decision="reject",
                domain=resolved_domain,
                jurisdiction=resolved_jur,
                title=resolved_title,
                note=final_explanation,
                reviewer=reviewer,
                fix_id=fix_id,
            )
            return {
                "ok": True,
                "decision": "reject",
                "fixRecord": new_fix,
                "summary": f'Declined "{resolved_title}" and queued {fix_id} in docs/review-fix-queue.json for automated remediation.',
                "undoDescriptor": {"type": "fix", "id": fix_id},
            }

        if clean_decision == "undo":
            desc = undo_descriptor or {}
            dtype = desc.get("type")
            if dtype == "decisions":
                keys = set(str(k) for k in (desc.get("itemKeys") or []))
                decisions_list = [d for d in decisions_list if d.get("itemKey") not in keys]
                decisions_doc["updatedAt"] = now_iso
                decisions_doc["decisions"] = decisions_list
                _write_json_file(decisions_path, decisions_doc)
            elif dtype == "fix" and desc.get("id"):
                target_id = str(desc.get("id"))
                fix_items = [i for i in fix_items if i.get("id") != target_id]
                fix_doc["updatedAt"] = now_iso
                fix_doc["items"] = fix_items
                _write_json_file(fix_queue_path, fix_doc)
            else:
                raise HTTPException(status_code=400, detail="Missing or unsupported undoDescriptor.")

            _persist_db_decision_best_effort(
                item_key=clean_key or "undo",
                decision="undo",
                domain=resolved_domain,
                jurisdiction=resolved_jur,
                title=resolved_title,
                note="Reverted 1-click email decision.",
                reviewer=reviewer,
            )
            return {
                "ok": True,
                "decision": "undo",
                "summary": "Reverted your review decision — this item is open for review again.",
                "undoDescriptor": None,
            }

    raise HTTPException(status_code=400, detail=f"Unsupported decision '{clean_decision}'. Expected approve, reject, or undo.")


def resolve_fix_queue_item(
    fix_id: str,
    resolution_note: str,
    *,
    fix_queue_path: Path = DEFAULT_FIX_QUEUE_PATH,
) -> Dict[str, Any]:
    """Mark an OPEN item in `docs/review-fix-queue.json` as RESOLVED after automated remediation."""
    clean_id = str(fix_id or "").strip()
    if not clean_id:
        raise ValueError("fix_id is required")
    now_iso = _iso_utc()
    with _FILE_LOCK:
        fix_doc = _read_json_file(fix_queue_path, {"schemaVersion": 1, "items": []})
        items = [i for i in (fix_doc.get("items") or []) if isinstance(i, dict)]
        matched = None
        for item in items:
            if item.get("id") == clean_id:
                item["status"] = "RESOLVED"
                item["resolvedAt"] = now_iso
                item["resolutionNote"] = resolution_note.strip() or "Verified & resolved by automated agent."
                matched = item
                break
        if not matched:
            raise KeyError(f"Fix queue item '{clean_id}' not found")
        fix_doc["updatedAt"] = now_iso
        fix_doc["items"] = items
        _write_json_file(fix_queue_path, fix_doc)
        return matched


def _with_security_headers(resp: Response) -> Response:
    resp.headers["Content-Security-Policy"] = CSP_HEADER
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Cache-Control"] = "no-store"
    return resp


QUICK_DECISION_JS = """(() => {
  const form = document.getElementById('qd-form');
  if (!form) return;

  const statusBox = document.getElementById('qd-status');
  const submitBtn = document.getElementById('qd-submit-btn');
  const undoBtn = document.getElementById('qd-undo-btn');
  const rejectDetails = document.getElementById('qd-reject-details');
  const decisionRadios = form.querySelectorAll('input[name="decision"]');

  let lastUndoDescriptor = null;

  function syncDecisionVisibility() {
    let selected = 'approve';
    decisionRadios.forEach((r) => {
      if (r.checked) selected = r.value;
    });
    if (rejectDetails) {
      rejectDetails.hidden = selected !== 'reject';
    }
    if (submitBtn) {
      submitBtn.textContent = selected === 'approve'
        ? '✓ Confirm Approval'
        : '✕ Queue Fix for Automated Agent';
      submitBtn.className = selected === 'approve' ? 'btn btn-approve' : 'btn btn-reject';
    }
  }

  decisionRadios.forEach((radio) => {
    radio.addEventListener('change', syncDecisionVisibility);
  });
  syncDecisionVisibility();

  function showStatus(kind, text) {
    if (!statusBox) return;
    statusBox.hidden = false;
    statusBox.className = 'status-box ' + (kind === 'ok' ? 'is-ok' : kind === 'err' ? 'is-err' : 'is-warn');
    statusBox.textContent = text;
  }

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (!submitBtn || submitBtn.disabled) return;

    const fd = new FormData(form);
    const decision = String(fd.get('decision') || 'approve');
    const presetReasons = fd.getAll('preset_reasons').map((v) => String(v));
    const payload = {
      token: String(fd.get('token') || ''),
      item_key: String(fd.get('item_key') || ''),
      title: String(fd.get('title') || ''),
      domain: String(fd.get('domain') || ''),
      jurisdiction: String(fd.get('jurisdiction') || ''),
      decision,
      preset_reasons: presetReasons,
      explanation: String(fd.get('explanation') || ''),
    };

    // Disable after valid submit click to prevent double-posts
    submitBtn.disabled = true;
    showStatus('warn', 'Saving your review decision…');

    try {
      const res = await fetch('/api/audit-review/act', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'application/json',
        },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        submitBtn.disabled = false;
        showStatus('err', data.detail || data.error || ('Could not save decision (HTTP ' + res.status + ').'));
        return;
      }
      lastUndoDescriptor = data.undoDescriptor || null;
      if (undoBtn) {
        undoBtn.hidden = !lastUndoDescriptor;
      }
      showStatus(decision === 'approve' ? 'ok' : 'warn', data.summary || 'Decision saved.');
    } catch (err) {
      submitBtn.disabled = false;
      showStatus('err', err && err.message ? err.message : 'Network error while saving decision.');
    }
  });

  if (undoBtn) {
    undoBtn.addEventListener('click', async () => {
      if (!lastUndoDescriptor) return;
      undoBtn.disabled = true;
      const fd = new FormData(form);
      try {
        const res = await fetch('/api/audit-review/act', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
          },
          body: JSON.stringify({
            token: String(fd.get('token') || ''),
            item_key: String(fd.get('item_key') || ''),
            title: String(fd.get('title') || ''),
            domain: String(fd.get('domain') || ''),
            jurisdiction: String(fd.get('jurisdiction') || ''),
            decision: 'undo',
            undo_descriptor: lastUndoDescriptor,
          }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          undoBtn.disabled = false;
          showStatus('err', data.detail || 'Could not revert decision.');
          return;
        }
        lastUndoDescriptor = null;
        undoBtn.hidden = true;
        undoBtn.disabled = false;
        if (submitBtn) submitBtn.disabled = false;
        showStatus('ok', data.summary || 'Decision reverted.');
      } catch (err) {
        undoBtn.disabled = false;
        showStatus('err', 'Network error while reverting decision.');
      }
    });
  }
})();
"""


@router.get("/quick-decision.js")
def serve_quick_decision_js() -> Response:
    resp = Response(content=QUICK_DECISION_JS, media_type="application/javascript; charset=utf-8")
    return _with_security_headers(resp)


@router.get("/quick-decision")
def render_quick_decision_page(
    request: Request,
    decision: str = "approve",
    item_key: str = "",
    token: str = "",
    title: str = "",
    domain: str = "Weekly Gemini Audit",
    jurisdiction: str = "",
    reason: str = "",
) -> Response:
    """
    Safe GET confirmation view for 1-click email links (never mutates state on GET,
    protecting against email scanner prefetchers). Submitting sends HTTP POST.
    """
    authorized, reviewer, err = _authorize_request(request, token, expected_item_key=item_key or None)
    if not authorized:
        err_html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Review Link Authorization Needed — They Own WHAT??</title></head>
<body style="font-family:system-ui,sans-serif;background:#0f172a;color:#f8fafc;padding:2rem;">
<main style="max-width:560px;margin:2rem auto;background:#1e293b;border:1px solid #ef4444;border-radius:14px;padding:1.5rem;">
<h1 style="margin-top:0;font-size:1.25rem;">Review Link Authorization Needed</h1>
<p style="color:#fca5a5;">{html.escape(err)}</p>
<p style="color:#94a3b8;font-size:0.95rem;">Use the signed link from your latest They Own WHAT?? Weekly Gemini Audit email.</p>
</main></body></html>"""
        return _with_security_headers(HTMLResponse(content=err_html, status_code=403))

    state = load_review_state()
    audit_items = {
        str(r.get("item_key") or ""): r
        for r in state["latestAudit"]["reviewItems"]
        if r.get("item_key")
    }
    matched = audit_items.get(item_key, {})
    resolved_title = title or matched.get("title") or (
        "Approve All Pending Weekly Audit Items" if item_key == "approve-all-pending" else item_key or "Weekly Audit Review Item"
    )
    resolved_domain = domain or matched.get("domain") or "Weekly Gemini Audit"
    resolved_jur = jurisdiction or matched.get("jurisdiction") or ""
    why_text = matched.get("why") or matched.get("summary") or ""
    details_list = matched.get("details") if isinstance(matched.get("details"), list) else []

    initial_decision = "reject" if decision.strip().lower() in ("reject", "decline", "explain") else "approve"
    approve_checked = "checked" if initial_decision == "approve" else ""
    reject_checked = "checked" if initial_decision == "reject" else ""
    reject_hidden = "" if initial_decision == "reject" else "hidden"

    label_ctx = _fetch_label_candidate_context(item_key)
    details_html = ""
    if label_ctx and label_ctx.get("mode") == "single":
        cand = label_ctx["candidate"]
        jur_up = str(cand.get("jurisdiction") or "").upper()
        if not resolved_jur:
            resolved_jur = jur_up
        if not title:
            resolved_title = (
                f"[{jur_up}] {cand.get('current_operator_name') or cand.get('current_display_name')} "
                f"→ {cand.get('suggested_operator_name')}"
            )
        p_urls = cand.get("primary_evidence_urls") or [
            {"url": str(u), "label": str(u)}
            for u in (cand.get("evidence_urls") if isinstance(cand.get("evidence_urls"), list) else [])
        ]
        snips = cand.get("evidence_snippets") if isinstance(cand.get("evidence_snippets"), list) else []
        cautions = cand.get("caution_flags") if isinstance(cand.get("caution_flags"), list) else []
        members = cand.get("sample_member_names") if isinstance(cand.get("sample_member_names"), list) else []
        addrs = cand.get("sample_member_addresses") if isinstance(cand.get("sample_member_addresses"), list) else []
        port_url = str(cand.get("portfolio_url") or "")
        b_cnt = cand.get("building_count")
        u_cnt = cand.get("unit_count")
        e_cnt = cand.get("entity_count")
        scale_parts = []
        if b_cnt:
            scale_parts.append(f"{int(b_cnt):,} parcels")
        if u_cnt:
            scale_parts.append(f"{int(u_cnt):,} units")
        if e_cnt:
            scale_parts.append(f"{int(e_cnt):,} deed entities")
        scale_line = " · ".join(scale_parts)

        url_lis = "".join(
            f'<li><a href="{html.escape(str(item.get("url")))}" target="_blank" rel="noopener noreferrer" style="color:#60a5fa;word-break:break-all;">{html.escape(str(item.get("label") or item.get("url")))}</a></li>'
            for item in p_urls[:6]
        )
        snip_lis = "".join(f'<li>&ldquo;{html.escape(str(s))}&rdquo;</li>' for s in snips[:5])
        caution_lis = "".join(f'<li>{html.escape(str(w))}</li>' for w in cautions)
        member_line = ", ".join(html.escape(str(m)) for m in members[:6])
        addr_line = " · ".join(html.escape(str(a)) for a in addrs[:3])
        details_html = f"""
        <section class="context-card" aria-label="Representative label candidate details">
          {f'<div style="background:var(--warn-bg);border:1px solid var(--warn-border);color:var(--warn-text);padding:0.55rem 0.75rem;border-radius:8px;margin-bottom:0.65rem;font-size:0.86rem;"><strong>⚠ Review Caution:</strong><ul style="margin:0.25rem 0 0;padding-left:1.1rem;">{caution_lis}</ul></div>' if caution_lis else ''}
          <p style="margin:0 0 0.4rem;"><strong>Current card label:</strong> {html.escape(str(cand.get('current_operator_name') or cand.get('current_display_name') or '—'))} {f'<span style="color:var(--muted);font-size:0.86rem;">({html.escape(scale_line)})</span>' if scale_line else ''}</p>
          {f'<p style="margin:0 0 0.4rem;font-size:0.86rem;color:var(--muted);"><strong>Sample deed entities in DB:</strong> {member_line}</p>' if member_line else ''}
          {f'<p style="margin:0 0 0.4rem;font-size:0.86rem;color:var(--muted);"><strong>Tax-bill mailing addresses in DB:</strong> {addr_line}</p>' if addr_line else ''}
          {f'<p style="margin:0 0 0.55rem;"><a href="{html.escape(port_url)}" target="_blank" rel="noopener noreferrer" style="color:#60a5fa;font-weight:700;font-size:0.88rem;">Inspect Live Portfolio on They Own WHAT?? &nearr;</a></p>' if port_url else ''}
          <p style="margin:0 0 0.4rem;"><strong>Proposed verified label:</strong> <span style="color:#34d399;font-weight:800;">{html.escape(str(cand.get('suggested_operator_name') or '—'))}</span></p>
          {f'<p style="margin:0 0 0.4rem;"><strong>Proposed representative person:</strong> {html.escape(str(cand.get("suggested_representative_person")))}</p>' if cand.get("suggested_representative_person") else ''}
          {f'<p style="margin:0 0 0.4rem;"><strong>Proposed HQ:</strong> {html.escape(str(cand.get("suggested_hq_address")))}</p>' if cand.get("suggested_hq_address") else ''}
          {f'<p style="margin:0.5rem 0;"><strong>Why proposed (rationale):</strong> {html.escape(str(cand.get("rationale")))}</p>' if cand.get("rationale") else ''}
          {f'<p style="margin:0.5rem 0 0.25rem;"><strong>Quoted Evidence Snippets:</strong></p><ul style="margin:0 0 0.5rem;padding-left:1.2rem;">{snip_lis}</ul>' if snip_lis else ''}
          {f'<p style="margin:0.5rem 0 0.25rem;"><strong>Verified Public Sources:</strong></p><ul style="margin:0;padding-left:1.2rem;">{url_lis}</ul>' if url_lis else ''}
          <p style="margin:0.5rem 0 0;font-size:0.82rem;color:var(--muted);">Current status: <strong>{html.escape(str(cand.get('status') or 'pending_review'))}</strong></p>
        </section>"""
    elif label_ctx and label_ctx.get("mode") == "approve-all":
        cand_lis = "".join(
            f"<li><strong>[{html.escape(str(c.get('jurisdiction') or '').upper())}]</strong> "
            f"{html.escape(str(c.get('current_operator_name') or c.get('current_display_name') or ''))} "
            f"&rarr; <strong>{html.escape(str(c.get('suggested_operator_name') or ''))}</strong></li>"
            for c in (label_ctx.get("candidates") or [])[:25]
        )
        details_html = f"""
        <section class="context-card" aria-label="Pending representative label candidates">
          <p style="margin:0 0 0.5rem;">Confirming will publish <strong>{int(label_ctx.get('count') or 0)}</strong> pending cited representative label(s) directly to live cards:</p>
          <ul style="margin:0;padding-left:1.2rem;">{cand_lis or '<li>No pending candidates remain.</li>'}</ul>
        </section>"""
    elif why_text or details_list:
        bullets = "".join(f"<li>{html.escape(str(d))}</li>" for d in details_list[:10])
        details_html = f"""
        <section class="context-card" aria-label="Review context">
          {f'<p style="margin:0 0 0.5rem;">{html.escape(str(why_text))}</p>' if why_text else ''}
          {f'<ul style="margin:0;padding-left:1.2rem;">{bullets}</ul>' if bullets else ''}
        </section>"""

    reason_checks_html = ""
    for idx, preset in enumerate(PRESET_REJECTION_REASONS):
        is_checked = "checked" if reason and reason.strip().lower() == preset.lower() else ""
        reason_checks_html += f"""
        <label class="choice-row" for="preset-reason-{idx}">
          <input id="preset-reason-{idx}" type="checkbox" name="preset_reasons" value="{html.escape(preset)}" {is_checked} />
          <span>{html.escape(preset)}</span>
        </label>"""

    prefill_note = reason if reason and reason not in PRESET_REJECTION_REASONS else ""
    queue_token = sign_review_token("*", reviewer=reviewer) if token else ""
    queue_href = f"/api/audit-review/queue?{urlencode({'token': queue_token})}" if queue_token else "/api/audit-review/queue"

    page_html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>1-Click Weekly Audit Review — They Own WHAT??</title>
  <style>
    :root {{
      color-scheme: dark light;
      --bg: #0f172a;
      --card: #1e293b;
      --surface: #0b1220;
      --border: #334155;
      --text: #f8fafc;
      --muted: #94a3b8;
      --approve: #059669;
      --approve-hover: #047857;
      --reject: #dc2626;
      --reject-hover: #b91c1c;
      --ok-bg: rgba(16, 185, 129, 0.16);
      --ok-border: #10b981;
      --ok-text: #6ee7b7;
      --warn-bg: rgba(245, 158, 11, 0.16);
      --warn-border: #f59e0b;
      --warn-text: #fde68a;
      --err-bg: rgba(239, 68, 68, 0.16);
      --err-border: #ef4444;
      --err-text: #fca5a5;
    }}
    @media (prefers-color-scheme: light) {{
      :root {{
        --bg: #f1f5f9;
        --card: #ffffff;
        --surface: #f8fafc;
        --border: #cbd5e1;
        --text: #0f172a;
        --muted: #475569;
        --ok-bg: #ecfdf5;
        --ok-border: #059669;
        --ok-text: #065f46;
        --warn-bg: #fffbeb;
        --warn-border: #d97706;
        --warn-text: #92400e;
        --err-bg: #fef2f2;
        --err-border: #dc2626;
        --err-text: #991b1b;
      }}
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      min-height: 100vh;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 1.25rem;
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }}
    main {{
      width: 100%;
      max-width: 640px;
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 1.5rem;
      box-shadow: 0 18px 40px rgba(0, 0, 0, 0.22);
    }}
    .eyebrow {{
      font-size: 0.78rem;
      font-weight: 700;
      letter-spacing: 0.06em;
      text-transform: uppercase;
      color: var(--muted);
      margin: 0 0 0.35rem;
    }}
    h1 {{
      font-size: 1.3rem;
      margin: 0 0 0.65rem;
      line-height: 1.3;
    }}
    .context-card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 0.9rem 1rem;
      font-size: 0.92rem;
      margin-bottom: 1rem;
    }}
    fieldset {{
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 0.85rem 1rem;
      margin: 0 0 1rem;
    }}
    legend {{
      padding: 0 0.4rem;
      font-weight: 700;
      font-size: 0.92rem;
    }}
    .choice-row {{
      display: flex;
      align-items: center;
      gap: 0.65rem;
      min-height: 48px;
      padding: 0.35rem 0.25rem;
      cursor: pointer;
      font-size: 0.96rem;
    }}
    .choice-row input {{
      width: 20px;
      height: 20px;
      margin: 0;
      flex: none;
    }}
    label.block-label {{
      display: block;
      font-weight: 700;
      font-size: 0.92rem;
      margin: 0.75rem 0 0.35rem;
    }}
    textarea {{
      width: 100%;
      min-height: 104px;
      padding: 0.7rem 0.8rem;
      border-radius: 10px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      font: inherit;
      font-size: max(1rem, 1em);
    }}
    .status-box {{
      padding: 0.9rem 1rem;
      border-radius: 12px;
      border: 2px solid var(--border);
      margin: 0 0 1rem;
      font-weight: 600;
    }}
    .status-box.is-ok {{ background: var(--ok-bg); border-color: var(--ok-border); color: var(--ok-text); }}
    .status-box.is-warn {{ background: var(--warn-bg); border-color: var(--warn-border); color: var(--warn-text); }}
    .status-box.is-err {{ background: var(--err-bg); border-color: var(--err-border); color: var(--err-text); }}
    .btn-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.65rem;
      margin-top: 1rem;
    }}
    .btn {{
      min-height: 48px;
      padding: 0.65rem 1.15rem;
      border-radius: 10px;
      border: 1px solid var(--border);
      background: transparent;
      color: var(--text);
      font: inherit;
      font-size: max(1rem, 1em);
      font-weight: 700;
      text-decoration: none;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      cursor: pointer;
    }}
    .btn:disabled {{
      opacity: 0.6;
      cursor: not-allowed;
    }}
    .btn-approve {{ background: var(--approve); border-color: var(--approve); color: #ffffff; }}
    .btn-approve:hover:not(:disabled) {{ background: var(--approve-hover); }}
    .btn-reject {{ background: var(--reject); border-color: var(--reject); color: #ffffff; }}
    .btn-reject:hover:not(:disabled) {{ background: var(--reject-hover); }}
  </style>
  <script src="/api/audit-review/quick-decision.js" defer></script>
</head>
<body>
  <main>
    <p class="eyebrow">They Own WHAT?? &middot; {html.escape(resolved_domain)}{f' &middot; {html.escape(resolved_jur)}' if resolved_jur else ''}</p>
    <h1>{html.escape(resolved_title)}</h1>
    {details_html}
    <div id="qd-status" class="status-box" role="status" aria-live="polite" hidden></div>

    <form id="qd-form" method="POST" action="/api/audit-review/act">
      <input type="hidden" name="token" value="{html.escape(token)}" />
      <input type="hidden" name="item_key" value="{html.escape(item_key)}" />
      <input type="hidden" name="title" value="{html.escape(resolved_title)}" />
      <input type="hidden" name="domain" value="{html.escape(resolved_domain)}" />
      <input type="hidden" name="jurisdiction" value="{html.escape(resolved_jur)}" />

      <fieldset>
        <legend>Your Maintainer Decision</legend>
        <label class="choice-row" for="decision-approve">
          <input id="decision-approve" type="radio" name="decision" value="approve" {approve_checked} />
          <span><strong>Approve &amp; Sign Off</strong> &mdash; record 90-day sign-off</span>
        </label>
        <label class="choice-row" for="decision-reject">
          <input id="decision-reject" type="radio" name="decision" value="reject" {reject_checked} />
          <span><strong>Decline / Request Fix</strong> &mdash; queue for automated agent remediation</span>
        </label>
      </fieldset>

      <div id="qd-reject-details" {reject_hidden}>
        <fieldset>
          <legend>What needs fixing? (optional tags)</legend>
          {reason_checks_html}
        </fieldset>
        <label class="block-label" for="qd-note">Instructions for the optimization agent (optional)</label>
        <textarea id="qd-note" name="explanation" placeholder="Describe what looks wrong or how you want this handled…">{html.escape(prefill_note)}</textarea>
      </div>

      <div class="btn-row">
        <button id="qd-submit-btn" type="submit" class="btn {'btn-approve' if initial_decision == 'approve' else 'btn-reject'}">
          {'✓ Confirm Approval' if initial_decision == 'approve' else '✕ Queue Fix for Automated Agent'}
        </button>
        <button id="qd-undo-btn" type="button" class="btn" hidden>↺ Undo This Decision</button>
        <a href="{html.escape(queue_href)}" class="btn">View Review &amp; Fix Queue &rarr;</a>
      </div>
    </form>
  </main>
</body>
</html>"""
    return _with_security_headers(HTMLResponse(content=page_html, status_code=200))


@router.post("/act")
async def act_on_review_decision(request: Request) -> Response:
    content_type = (request.headers.get("content-type") or "").lower()
    wants_json = "application/json" in (request.headers.get("accept") or "").lower() or "application/json" in content_type

    if "application/json" in content_type:
        body = await request.json()
        token = str(body.get("token") or "")
        item_key = str(body.get("item_key") or body.get("itemKey") or "")
        decision = str(body.get("decision") or "approve")
        title = str(body.get("title") or "")
        domain = str(body.get("domain") or "Weekly Gemini Audit")
        jurisdiction = str(body.get("jurisdiction") or "")
        raw_reasons = body.get("preset_reasons") if "preset_reasons" in body else body.get("presetReasons")
        preset_reasons = raw_reasons if isinstance(raw_reasons, list) else []
        explanation = str(body.get("explanation") or "")
        raw_undo = body.get("undo_descriptor") if "undo_descriptor" in body else body.get("undoDescriptor")
        undo_descriptor = raw_undo if isinstance(raw_undo, dict) else None
    else:
        form = await request.form()
        token = str(form.get("token") or "")
        item_key = str(form.get("item_key") or "")
        decision = str(form.get("decision") or "approve")
        title = str(form.get("title") or "")
        domain = str(form.get("domain") or "Weekly Gemini Audit")
        jurisdiction = str(form.get("jurisdiction") or "")
        preset_reasons = [str(v) for v in form.getlist("preset_reasons")] if hasattr(form, "getlist") else []
        explanation = str(form.get("explanation") or "")
        undo_descriptor = None

    authorized, reviewer, err = _authorize_request(request, token, expected_item_key=item_key or None)
    if not authorized:
        if wants_json:
            return _with_security_headers(JSONResponse(status_code=403, content={"ok": False, "detail": err}))
        return _with_security_headers(HTMLResponse(status_code=403, content=f"<h1>403 Forbidden</h1><p>{html.escape(err)}</p>"))

    label_result = _execute_label_candidate_decision(
        decision=decision,
        item_key=item_key,
        undo_descriptor=undo_descriptor,
    )
    if label_result is not None:
        _persist_db_decision_best_effort(
            item_key=item_key or "label-candidate",
            decision=decision,
            domain=domain or "Representative Label Audit",
            jurisdiction=jurisdiction,
            title=title or item_key,
            note=explanation.strip() or label_result.get("summary") or "",
            reviewer=reviewer,
        )
        result = {
            "ok": True,
            "decision": decision,
            "summary": label_result["summary"],
            "appliedIds": label_result.get("appliedIds"),
            "undoDescriptor": label_result.get("undoDescriptor"),
        }
    else:
        result = record_review_decision(
            decision=decision,
            item_key=item_key,
            title=title,
            domain=domain,
            jurisdiction=jurisdiction,
            preset_reasons=preset_reasons,
            explanation=explanation,
            reviewer=reviewer,
            undo_descriptor=undo_descriptor,
        )

    if wants_json:
        return _with_security_headers(JSONResponse(status_code=200, content=result))

    summary_esc = html.escape(str(result.get("summary") or "Decision recorded."))
    done_html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Review Decision Saved — They Own WHAT??</title></head>
<body style="font-family:system-ui,sans-serif;background:#0f172a;color:#f8fafc;padding:2rem;">
<main style="max-width:560px;margin:2rem auto;background:#1e293b;border:1px solid #10b981;border-radius:14px;padding:1.5rem;">
<h1 style="margin-top:0;font-size:1.25rem;">✓ Review Decision Saved</h1>
<p>{summary_esc}</p>
<p><a href="https://theyownwhat.net" style="color:#60a5fa;">Return to They Own WHAT?? &rarr;</a></p>
</main></body></html>"""
    return _with_security_headers(HTMLResponse(status_code=200, content=done_html))


QUEUE_JS = """(function () {
  'use strict';
  const root = document.getElementById('queue-root');
  if (!root) return;
  const queueToken = root.getAttribute('data-token') || '';
  const undoByCard = new Map();
  let lastBatchUndo = null;
  let lastBatchCardIds = [];
  let lastClickedCheckbox = null;

  const batchApproveBtn = document.getElementById('batch-approve-btn');
  const batchRejectBtn = document.getElementById('batch-reject-btn');
  const batchUndoBtn = document.getElementById('batch-undo-btn');
  const batchCountEl = document.getElementById('batch-selected-count');
  const batchStatusEl = document.getElementById('batch-status');

  function setCardStatus(card, kind, msg) {
    const el = card.querySelector('.cand-status');
    if (!el) return;
    el.hidden = false;
    el.className = 'cand-status status-' + kind;
    el.textContent = msg;
  }

  function setBatchStatus(kind, msg) {
    if (!batchStatusEl) return;
    if (!msg) {
      batchStatusEl.hidden = true;
      return;
    }
    batchStatusEl.hidden = false;
    batchStatusEl.className = 'cand-status status-' + kind;
    batchStatusEl.textContent = msg;
  }

  function getEligibleCheckboxes() {
    return Array.from(root.querySelectorAll('input.cand-select')).filter((cb) => {
      const card = cb.closest('.cand-card');
      return card && !card.classList.contains('is-approved') && !card.classList.contains('is-rejected');
    });
  }

  function getSelectedCheckboxes() {
    return getEligibleCheckboxes().filter((cb) => cb.checked);
  }

  function syncSelectionUi() {
    const selected = getSelectedCheckboxes();
    const n = selected.length;
    if (batchCountEl) batchCountEl.textContent = String(n);
    if (batchApproveBtn) {
      batchApproveBtn.disabled = n === 0;
      batchApproveBtn.textContent = n > 0 ? ('✓ Approve Selected (' + n + ')') : '✓ Approve Selected';
    }
    if (batchRejectBtn) {
      batchRejectBtn.disabled = n === 0;
      batchRejectBtn.textContent = n > 0 ? ('✕ Decline Selected (' + n + ')') : '✕ Decline Selected';
    }
    root.querySelectorAll('.cand-card').forEach((card) => {
      const cb = card.querySelector('input.cand-select');
      card.classList.toggle('is-selected', Boolean(cb && cb.checked));
    });
  }

  document.addEventListener('click', async function (e) {
    const cb = e.target.closest('input.cand-select');
    if (cb) {
      if (e.shiftKey && lastClickedCheckbox && lastClickedCheckbox !== cb) {
        const all = getEligibleCheckboxes();
        const i1 = all.indexOf(lastClickedCheckbox);
        const i2 = all.indexOf(cb);
        if (i1 !== -1 && i2 !== -1) {
          const lo = Math.min(i1, i2);
          const hi = Math.max(i1, i2);
          for (let i = lo; i <= hi; i += 1) {
            all[i].checked = cb.checked;
          }
        }
      }
      lastClickedCheckbox = cb;
      syncSelectionUi();
      return;
    }

    const selBtn = e.target.closest('button[data-select-mode]');
    if (selBtn) {
      const mode = selBtn.getAttribute('data-select-mode');
      getEligibleCheckboxes().forEach((box) => {
        const card = box.closest('.cand-card');
        if (mode === 'all') {
          box.checked = true;
        } else if (mode === 'unflagged') {
          box.checked = card && card.getAttribute('data-has-caution') !== '1';
        } else {
          box.checked = false;
        }
      });
      syncSelectionUi();
      return;
    }

    const batchBtn = e.target.closest('button[data-batch-action]');
    if (batchBtn) {
      const bAction = batchBtn.getAttribute('data-batch-action');
      if (bAction === 'undo') {
        if (!lastBatchUndo) return;
        batchBtn.disabled = true;
        setBatchStatus('warn', 'Reverting last batch decision…');
        try {
          const res = await fetch('/api/audit-review/act', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
            body: JSON.stringify({
              token: queueToken,
              item_key: 'label-candidate:batch:' + lastBatchCardIds.join(','),
              title: 'Undo Batch Representative Label Decision',
              domain: 'Representative Label Audit',
              decision: 'undo',
              undo_descriptor: lastBatchUndo,
            }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) {
            batchBtn.disabled = false;
            setBatchStatus('err', data.detail || 'Could not undo batch decision.');
            return;
          }
          lastBatchCardIds.forEach((cid) => {
            const card = document.getElementById('cand-' + cid);
            if (!card) return;
            card.classList.remove('is-approved', 'is-rejected');
            card.querySelectorAll('button[data-cand-action="approve"], button[data-cand-action="reject"]').forEach((b) => { b.disabled = false; });
            const cbEl = card.querySelector('input.cand-select');
            if (cbEl) cbEl.disabled = false;
            setCardStatus(card, 'ok', 'Reverted back to pending review.');
          });
          lastBatchUndo = null;
          lastBatchCardIds = [];
          batchBtn.hidden = true;
          batchBtn.disabled = false;
          setBatchStatus('ok', data.summary || 'Reverted batch decision.');
          syncSelectionUi();
        } catch (err) {
          batchBtn.disabled = false;
          setBatchStatus('err', 'Network error while reverting batch decision.');
        }
        return;
      }

      const selected = getSelectedCheckboxes();
      if (!selected.length) return;
      const ids = selected.map((box) => box.value);
      if (batchApproveBtn) batchApproveBtn.disabled = true;
      if (batchRejectBtn) batchRejectBtn.disabled = true;
      setBatchStatus('warn', (bAction === 'approve' ? 'Approving ' : 'Declining ') + ids.length + ' selected candidate(s)…');
      try {
        const res = await fetch('/api/audit-review/act', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
          body: JSON.stringify({
            token: queueToken,
            item_key: 'label-candidate:batch:' + ids.join(','),
            title: (bAction === 'approve' ? 'Batch Approve ' : 'Batch Decline ') + ids.length + ' Representative Labels',
            domain: 'Representative Label Audit',
            decision: bAction,
          }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          setBatchStatus('err', data.detail || ('Batch request failed (HTTP ' + res.status + ')'));
          syncSelectionUi();
          return;
        }
        ids.forEach((cid) => {
          const card = document.getElementById('cand-' + cid);
          if (!card) return;
          const cbEl = card.querySelector('input.cand-select');
          if (cbEl) {
            cbEl.checked = false;
            cbEl.disabled = true;
          }
          card.querySelectorAll('button[data-cand-action="approve"], button[data-cand-action="reject"]').forEach((b) => { b.disabled = true; });
          card.classList.remove('is-approved', 'is-rejected', 'is-selected');
          card.classList.add(bAction === 'approve' ? 'is-approved' : 'is-rejected');
          setCardStatus(card, bAction === 'approve' ? 'ok' : 'warn', bAction === 'approve' ? '✓ Approved in batch.' : '✕ Declined in batch.');
        });
        if (data.undoDescriptor && batchUndoBtn) {
          lastBatchUndo = data.undoDescriptor;
          lastBatchCardIds = ids;
          batchUndoBtn.hidden = false;
          batchUndoBtn.disabled = false;
          batchUndoBtn.textContent = '↺ Undo Batch (' + ids.length + ')';
        }
        setBatchStatus(bAction === 'approve' ? 'ok' : 'warn', data.summary || 'Batch decision saved.');
        syncSelectionUi();
      } catch (err) {
        setBatchStatus('err', 'Network error while saving batch decision.');
        syncSelectionUi();
      }
      return;
    }

    const btn = e.target.closest('button[data-cand-action]');
    if (!btn) return;
    const card = btn.closest('.cand-card');
    if (!card) return;
    const action = btn.getAttribute('data-cand-action');
    const itemKey = card.getAttribute('data-item-key') || '';
    const title = card.getAttribute('data-title') || '';
    const jur = card.getAttribute('data-jur') || '';
    const actionBtns = card.querySelectorAll('button[data-cand-action="approve"], button[data-cand-action="reject"]');
    const undoBtn = card.querySelector('button[data-cand-action="undo"]');
    const cardCb = card.querySelector('input.cand-select');

    if (action === 'undo') {
      const desc = undoByCard.get(itemKey);
      if (!desc) return;
      undoBtn.disabled = true;
      setCardStatus(card, 'warn', 'Reverting decision…');
      try {
        const res = await fetch('/api/audit-review/act', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
          body: JSON.stringify({
            token: queueToken,
            item_key: itemKey,
            title: title,
            domain: 'Representative Label Audit',
            jurisdiction: jur,
            decision: 'undo',
            undo_descriptor: desc,
          }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          undoBtn.disabled = false;
          setCardStatus(card, 'err', data.detail || 'Could not undo decision.');
          return;
        }
        undoByCard.delete(itemKey);
        undoBtn.hidden = true;
        undoBtn.disabled = false;
        actionBtns.forEach((b) => { b.disabled = false; });
        if (cardCb) cardCb.disabled = false;
        card.classList.remove('is-approved', 'is-rejected');
        setCardStatus(card, 'ok', data.summary || 'Reverted back to pending review.');
        syncSelectionUi();
      } catch (err) {
        undoBtn.disabled = false;
        setCardStatus(card, 'err', 'Network error while reverting decision.');
      }
      return;
    }

    actionBtns.forEach((b) => { b.disabled = true; });
    if (cardCb) {
      cardCb.checked = false;
      cardCb.disabled = true;
    }
    syncSelectionUi();
    setCardStatus(card, 'warn', action === 'approve' ? 'Applying verified label…' : 'Declining candidate…');
    try {
      const res = await fetch('/api/audit-review/act', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify({
          token: queueToken,
          item_key: itemKey,
          title: title,
          domain: 'Representative Label Audit',
          jurisdiction: jur,
          decision: action,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        actionBtns.forEach((b) => { b.disabled = false; });
        if (cardCb) cardCb.disabled = false;
        setCardStatus(card, 'err', data.detail || ('Request failed (HTTP ' + res.status + ')'));
        return;
      }
      if (data.undoDescriptor && undoBtn) {
        undoByCard.set(itemKey, data.undoDescriptor);
        undoBtn.hidden = false;
      }
      card.classList.remove('is-approved', 'is-rejected');
      card.classList.add(action === 'approve' ? 'is-approved' : 'is-rejected');
      setCardStatus(card, action === 'approve' ? 'ok' : 'warn', data.summary || 'Saved.');
    } catch (err) {
      actionBtns.forEach((b) => { b.disabled = false; });
      if (cardCb) cardCb.disabled = false;
      setCardStatus(card, 'err', 'Network error while saving decision.');
    }
  });
})();
"""


@router.get("/queue.js")
def serve_queue_js() -> Response:
    resp = Response(content=QUEUE_JS, media_type="application/javascript; charset=utf-8")
    return _with_security_headers(resp)


@router.get("/queue")
def get_review_queue(
    request: Request,
    token: str = "",
    jurisdiction: str = "",
    limit: int = 25,
    offset: int = 0,
) -> Response:
    authorized, reviewer, err = _authorize_request(request, token, expected_item_key=None)
    if not authorized:
        return _with_security_headers(JSONResponse(status_code=403, content={"ok": False, "detail": err}))

    page_limit = max(5, min(100, int(limit or 25)))
    page_offset = max(0, int(offset or 0))
    jur_filter = str(jurisdiction or "").strip().lower()

    state = load_review_state()
    pending_label_ctx = _fetch_label_candidate_context(
        "label-candidate:approve-all",
        limit=page_limit,
        offset=page_offset,
        jurisdiction=jur_filter or None,
    ) or {}
    pending_labels = pending_label_ctx.get("candidates") or []
    total_pending = int(pending_label_ctx.get("totalPending") or len(pending_labels))
    filtered_total = int(pending_label_ctx.get("filteredTotal") or len(pending_labels))
    by_jur = pending_label_ctx.get("byJurisdiction") or []

    accept = (request.headers.get("accept") or "").lower()
    if "text/html" not in accept:
        return _with_security_headers(
            JSONResponse(
                status_code=200,
                content={
                    "ok": True,
                    **state,
                    "totalPendingLabelCandidates": total_pending,
                    "filteredPendingLabelCandidates": filtered_total,
                    "pendingByJurisdiction": by_jur,
                    "pendingLabelCandidates": pending_labels,
                },
            )
        )

    effective_token = token or sign_review_token("*", reviewer=reviewer)

    def _queue_link(jur_val: str, off_val: int) -> str:
        q: Dict[str, Any] = {"limit": page_limit, "offset": max(0, off_val)}
        if token:
            q["token"] = token
        if jur_val:
            q["jurisdiction"] = jur_val
        return f"/api/audit-review/queue?{urlencode(q)}"

    pill_links = [
        f'<a class="jur-pill {"active" if not jur_filter or jur_filter == "all" else ""}" '
        f'href="{html.escape(_queue_link("", 0))}">All ({total_pending:,})</a>'
    ]
    for jrow in by_jur:
        j_code = str(jrow.get("jur") or "").lower()
        j_cnt = int(jrow.get("cnt") or 0)
        is_act = "active" if jur_filter == j_code else ""
        pill_links.append(
            f'<a class="jur-pill {is_act}" href="{html.escape(_queue_link(j_code, 0))}">'
            f'{html.escape(j_code.upper())} ({j_cnt:,})</a>'
        )
    jur_pills_html = "".join(pill_links)

    pending_label_items = []
    for c in pending_labels:
        jur_up = str(c.get("jurisdiction") or "").upper()
        cur_nm = str(c.get("current_operator_name") or c.get("current_display_name") or "Unlabeled")
        cur_disp = str(c.get("current_display_name") or "")
        cur_person = str(c.get("current_representative_person") or "")
        cur_hq = str(c.get("current_hq_address") or "")
        sug_nm = str(c.get("suggested_operator_name") or "")
        sug_person = str(c.get("suggested_representative_person") or "")
        sug_hq = str(c.get("suggested_hq_address") or "")
        rationale = str(c.get("rationale") or "")
        snippets = c.get("evidence_snippets") if isinstance(c.get("evidence_snippets"), list) else []
        p_urls = c.get("primary_evidence_urls") if isinstance(c.get("primary_evidence_urls"), list) else []
        cautions = c.get("caution_flags") if isinstance(c.get("caution_flags"), list) else []
        members = c.get("sample_member_names") if isinstance(c.get("sample_member_names"), list) else []
        addrs = c.get("sample_member_addresses") if isinstance(c.get("sample_member_addresses"), list) else []
        member_tot = int(c.get("member_name_total") or len(members))
        port_url = str(c.get("portfolio_url") or "")
        b_cnt = c.get("building_count")
        u_cnt = c.get("unit_count")
        e_cnt = c.get("entity_count")
        cid = c["id"]
        cand_key = f"label-candidate:{cid}"
        cand_title = f"[{jur_up}] {cur_nm} -> {sug_nm}"

        scale_bits = []
        if b_cnt:
            scale_bits.append(f"{int(b_cnt):,} parcels")
        if u_cnt:
            scale_bits.append(f"{int(u_cnt):,} units")
        if e_cnt:
            scale_bits.append(f"{int(e_cnt):,} entities")
        scale_str = " · ".join(scale_bits)

        form_href = build_quick_decision_url(
            "",
            decision="reject",
            item_key=cand_key,
            title=cand_title,
            domain="Representative Label Audit",
            jurisdiction=jur_up,
            reviewer=reviewer,
        )

        caution_html = ""
        if cautions:
            c_lis = "".join(f"<li>{html.escape(str(w))}</li>" for w in cautions)
            caution_html = f'<div class="caution-box"><strong>⚠ Caution — Check Before Approving:</strong><ul>{c_lis}</ul></div>'

        snip_html = ""
        if snippets:
            s_lis = "".join(f"<li>&ldquo;{html.escape(str(s))}&rdquo;</li>" for s in snippets[:4])
            snip_html = f'<div class="ev-block"><div class="ev-heading">Verbatim Quoted Evidence</div><ul class="ev-list">{s_lis}</ul></div>'

        url_html = ""
        if p_urls:
            u_lis = "".join(
                f'<li><a href="{html.escape(str(u.get("url")))}" target="_blank" rel="noopener noreferrer">'
                f'{html.escape(str(u.get("label") or u.get("url")))} &nearr;</a></li>'
                for u in p_urls[:6]
            )
            url_html = f'<div class="ev-block"><div class="ev-heading">Verified Public Source Citations ({len(p_urls)})</div><ul class="ev-list">{u_lis}</ul></div>'

        members_html = ""
        if members:
            extra_m = f" (+{member_tot - len(members)} more)" if member_tot > len(members) else ""
            members_html = (
                f'<div class="meta-line"><strong>Loaded deed owners:</strong> '
                f'{", ".join(html.escape(m) for m in members[:6])}{html.escape(extra_m)}</div>'
            )
        addrs_html = ""
        if addrs:
            addrs_html = (
                f'<div class="meta-line"><strong>Loaded tax-bill mailing:</strong> '
                f'{" · ".join(html.escape(a) for a in addrs[:3])}</div>'
            )

        has_caution_attr = "1" if cautions else "0"
        pending_label_items.append(f"""
        <article id="cand-{cid}" class="cand-card" data-item-key="{html.escape(cand_key)}" data-title="{html.escape(cand_title)}" data-jur="{html.escape(jur_up)}" data-has-caution="{has_caution_attr}">
          <div class="cand-header">
            <div style="display:flex;align-items:center;flex-wrap:wrap;gap:0.35rem;">
              <label class="select-pill" title="Select for batch Approve / Decline (Shift+click for range)">
                <input type="checkbox" class="cand-select" value="{cid}" />
                <span>Select</span>
              </label>
              <span class="jur-badge">{html.escape(jur_up)}</span>
              {f'<span class="scale-badge">{html.escape(scale_str)}</span>' if scale_str else ''}
              <span class="id-badge">Candidate #{cid}</span>
            </div>
            {f'<a class="dossier-link" href="{html.escape(port_url)}" target="_blank" rel="noopener noreferrer">Inspect Live Portfolio on They Own WHAT?? &nearr;</a>' if port_url else ''}
          </div>

          {caution_html}

          <div class="compare-grid">
            <div class="compare-box box-cur">
              <div class="box-label">Loaded Database Network</div>
              <div class="box-title">{html.escape(cur_nm)}</div>
              {f'<div class="meta-line"><strong>Deed anchor:</strong> {html.escape(cur_disp)}</div>' if cur_disp and cur_disp.upper() != cur_nm.upper() else ''}
              {f'<div class="meta-line"><strong>Loaded officer/person:</strong> {html.escape(cur_person)}</div>' if cur_person else ''}
              {f'<div class="meta-line"><strong>Loaded HQ:</strong> {html.escape(cur_hq)}</div>' if cur_hq else ''}
              {members_html}
              {addrs_html}
            </div>
            <div class="compare-box box-prop">
              <div class="box-label">Proposed External-Source Label</div>
              <div class="box-title prop-title">{html.escape(sug_nm)}</div>
              {f'<div class="meta-line"><strong>Proposed principal:</strong> {html.escape(sug_person)}</div>' if sug_person else ''}
              {f'<div class="meta-line"><strong>Proposed HQ:</strong> {html.escape(sug_hq)}</div>' if sug_hq else ''}
              <div class="meta-line" style="margin-top:0.35rem;color:#94a3b8;">Effect if approved: sets display brand &amp; cites primary URL on network card (reversible).</div>
            </div>
          </div>

          {f'<div class="rationale-line"><strong>Why proposed:</strong> {html.escape(rationale)}</div>' if rationale else ''}
          {snip_html}
          {url_html}

          <div class="cand-actions">
            <button type="button" class="act-btn act-approve" data-cand-action="approve">&#10003; Approve &amp; Apply Label</button>
            <button type="button" class="act-btn act-reject" data-cand-action="reject">&#10005; Decline</button>
            <button type="button" class="act-btn act-undo" data-cand-action="undo" hidden>&#8634; Undo</button>
            <a class="note-link" href="{html.escape(form_href)}">Decline with Note / Open Single Page &rarr;</a>
          </div>
          <div class="cand-status" hidden></div>
        </article>""")

    pending_label_rows = "".join(pending_label_items) or (
        '<p style="color:#94a3b8;padding:0.75rem 0;">No pending external-source network label candidates match this filter.</p>'
    )

    pager_bits = []
    if page_offset > 0:
        pager_bits.append(
            f'<a class="act-btn" href="{html.escape(_queue_link(jur_filter, max(0, page_offset - page_limit)))}">&larr; Previous {page_limit}</a>'
        )
    if page_offset + len(pending_labels) < filtered_total:
        pager_bits.append(
            f'<a class="act-btn" href="{html.escape(_queue_link(jur_filter, page_offset + page_limit))}">Next {page_limit} &rarr;</a>'
        )
    pager_html = (
        f'<div style="display:flex;align-items:center;justify-content:space-between;margin:1rem 0;">'
        f'<span style="font-size:0.86rem;color:#94a3b8;">Showing {page_offset + 1 if pending_labels else 0}&ndash;{page_offset + len(pending_labels)} of {filtered_total:,} pending candidate(s)</span>'
        f'<div style="display:flex;gap:0.5rem;">{"".join(pager_bits)}</div></div>'
    )

    open_rows = "".join(
        f"<li><strong>[{html.escape(str(i.get('id')))}]</strong> {html.escape(str(i.get('domain') or ''))}: "
        f"{html.escape(str(i.get('title') or ''))} &mdash; {html.escape(str(i.get('explanation') or ''))}</li>"
        for i in state["fixQueue"]["openItems"]
    ) or "<li>No open fix requests — queue is clear!</li>"

    dec_rows = "".join(
        f"<li><strong>{html.escape(str(d.get('disposition', '')).upper())}</strong>: "
        f"{html.escape(str(d.get('title') or d.get('itemKey') or ''))} "
        f"(reviewed {html.escape(str(d.get('reviewedAt') or '')[:10])})</li>"
        for d in state["decisions"][:25]
    ) or "<li>No recorded sign-offs yet.</li>"

    html_out = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Audit Review &amp; Evidence Queue — They Own WHAT??</title>
<script src="/api/audit-review/queue.js" defer></script>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; background: #0b1120; color: #f8fafc; padding: 1.5rem 1rem 3rem; line-height: 1.5; margin: 0; }}
  main {{ max-width: 980px; margin: 0 auto; background: #111827; border: 1px solid #334155; border-radius: 16px; padding: 1.5rem; }}
  a {{ color: #60a5fa; text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  .guide-box {{ background: #1e293b; border: 1px solid #334155; border-left: 4px solid #3b82f6; border-radius: 10px; padding: 0.9rem 1.1rem; margin: 0.75rem 0 1.1rem; font-size: 0.88rem; color: #cbd5e1; }}
  .guide-box ul {{ margin: 0.4rem 0 0; padding-left: 1.2rem; }}
  .jur-bar {{ display: flex; flex-wrap: wrap; gap: 0.4rem; margin: 0.75rem 0; }}
  .jur-pill {{ display: inline-block; padding: 0.25rem 0.65rem; border-radius: 999px; background: #1e293b; border: 1px solid #334155; color: #cbd5e1; font-size: 0.78rem; font-weight: 700; text-decoration: none; }}
  .jur-pill.active {{ background: #2563eb; border-color: #3b82f6; color: #ffffff; }}
  .cand-card {{ background: #1e293b; border: 1px solid #334155; border-radius: 14px; padding: 1.1rem 1.2rem; margin-bottom: 1rem; transition: opacity 0.15s ease, border-color 0.15s ease; }}
  .cand-card.is-selected {{ border-color: #60a5fa; box-shadow: 0 0 0 1px rgba(96,165,250,0.45); }}
  .cand-card.is-approved {{ border-color: #10b981; background: rgba(16,185,129,0.07); }}
  .cand-card.is-rejected {{ border-color: #64748b; opacity: 0.72; }}
  .select-pill {{ display: inline-flex; align-items: center; gap: 0.35rem; background: #0f172a; border: 1px solid #475569; border-radius: 7px; padding: 0.15rem 0.55rem; font-size: 0.77rem; font-weight: 700; color: #e2e8f0; cursor: pointer; user-select: none; margin-right: 0.25rem; }}
  .select-pill input {{ cursor: pointer; accent-color: #3b82f6; margin: 0; }}
  .batch-bar {{ position: sticky; top: 0.5rem; z-index: 20; background: rgba(15, 23, 42, 0.96); backdrop-filter: blur(8px); border: 1px solid #475569; border-radius: 12px; padding: 0.7rem 0.95rem; margin: 0.75rem 0 1rem; display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 0.6rem; box-shadow: 0 8px 20px rgba(0,0,0,0.35); }}
  .batch-group {{ display: flex; flex-wrap: wrap; align-items: center; gap: 0.45rem; }}
  .cand-header {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 0.5rem; margin-bottom: 0.75rem; }}
  .jur-badge {{ display: inline-block; background: #312e81; color: #c7d2fe; border: 1px solid #4f46e5; border-radius: 6px; padding: 0.12rem 0.5rem; font-size: 0.74rem; font-weight: 800; letter-spacing: 0.04em; }}
  .scale-badge {{ margin-left: 0.5rem; font-size: 0.82rem; font-weight: 600; color: #cbd5e1; }}
  .id-badge {{ margin-left: 0.5rem; font-size: 0.76rem; color: #94a3b8; }}
  .dossier-link {{ font-size: 0.82rem; font-weight: 700; color: #93c5fd; }}
  .caution-box {{ background: rgba(245,158,11,0.13); border: 1px solid #f59e0b; color: #fde68a; border-radius: 9px; padding: 0.6rem 0.85rem; margin-bottom: 0.75rem; font-size: 0.84rem; }}
  .caution-box ul {{ margin: 0.25rem 0 0; padding-left: 1.15rem; }}
  .compare-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(290px, 1fr)); gap: 0.75rem; margin-bottom: 0.75rem; }}
  .compare-box {{ border-radius: 10px; padding: 0.75rem 0.9rem; border: 1px solid #334155; background: #0f172a; }}
  .box-prop {{ border-color: rgba(16,185,129,0.45); background: rgba(6,78,59,0.22); }}
  .box-label {{ font-size: 0.7rem; font-weight: 800; text-transform: uppercase; letter-spacing: 0.06em; color: #94a3b8; margin-bottom: 0.25rem; }}
  .box-prop .box-label {{ color: #6ee7b7; }}
  .box-title {{ font-size: 1rem; font-weight: 800; color: #f8fafc; margin-bottom: 0.25rem; }}
  .prop-title {{ color: #34d399; font-size: 1.05rem; }}
  .meta-line {{ font-size: 0.8rem; color: #cbd5e1; margin-top: 0.2rem; word-break: break-word; }}
  .rationale-line {{ font-size: 0.88rem; color: #e2e8f0; margin: 0.55rem 0; background: rgba(15,23,42,0.55); padding: 0.55rem 0.75rem; border-radius: 8px; border: 1px solid #334155; }}
  .ev-block {{ margin: 0.55rem 0; }}
  .ev-heading {{ font-size: 0.72rem; font-weight: 800; text-transform: uppercase; letter-spacing: 0.05em; color: #94a3b8; margin-bottom: 0.2rem; }}
  .ev-list {{ margin: 0; padding-left: 1.15rem; font-size: 0.82rem; color: #cbd5e1; }}
  .ev-list li {{ margin-bottom: 0.22rem; }}
  .cand-actions {{ display: flex; flex-wrap: wrap; align-items: center; gap: 0.55rem; margin-top: 0.8rem; padding-top: 0.75rem; border-top: 1px solid #334155; }}
  .act-btn {{ cursor: pointer; border-radius: 8px; padding: 0.45rem 0.9rem; font-size: 0.83rem; font-weight: 700; border: 1px solid #475569; background: #0f172a; color: #f8fafc; text-decoration: none; display: inline-block; }}
  .act-btn:disabled {{ opacity: 0.5; cursor: not-allowed; }}
  .act-approve {{ background: #059669; border-color: #10b981; color: #ffffff; }}
  .act-approve:hover:not(:disabled) {{ background: #047857; }}
  .act-reject {{ background: rgba(220,38,38,0.14); border-color: #ef4444; color: #fca5a5; }}
  .act-reject:hover:not(:disabled) {{ background: rgba(220,38,38,0.28); }}
  .note-link {{ margin-left: auto; font-size: 0.79rem; color: #94a3b8; }}
  .cand-status {{ margin-top: 0.55rem; padding: 0.45rem 0.7rem; border-radius: 8px; font-size: 0.82rem; font-weight: 600; }}
  .status-ok {{ background: rgba(16,185,129,0.16); border: 1px solid #10b981; color: #6ee7b7; }}
  .status-warn {{ background: rgba(245,158,11,0.16); border: 1px solid #f59e0b; color: #fde68a; }}
  .status-err {{ background: rgba(239,68,68,0.16); border: 1px solid #ef4444; color: #fca5a5; }}
</style>
</head>
<body>
<main id="queue-root" data-token="{html.escape(effective_token)}">
  <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:baseline;gap:0.5rem;">
    <p style="font-size:0.78rem;text-transform:uppercase;letter-spacing:0.06em;color:#94a3b8;margin:0;">They Own WHAT?? &middot; Maintainer Assurance</p>
    <a href="https://admin.renter.help/#tow" style="font-size:0.82rem;font-weight:700;">&larr; Back to Admin Dashboard</a>
  </div>
  <h1 style="margin:0.3rem 0 0.5rem;font-size:1.4rem;">Audit Review, Label Approvals &amp; Evidence Queue</h1>

  <div class="guide-box">
    <strong>How to decide on Representative Network Labels:</strong>
    <ul>
      <li><strong>What caused these proposals:</strong> After network rebuilds, our Tier-2 audit searches public filings &amp; corporate portfolio sites for SPV/LLC-named networks (e.g., <code>SRP SUB LLC</code> &rarr; <strong>Invitation Homes</strong>, <code>GARDENS OWNER LLC</code> &rarr; <strong>Blackstone BREIT</strong>). Per our epistemic assurance policy, external web matches are <em>never</em> auto-published without human sign-off.</li>
      <li><strong>Approve</strong> when the quoted snippets &amp; public URLs confirm the proposed company/group actually owns or is the parent operating brand of the loaded deed entities (and shares their HQ/officers).</li>
      <li><strong>Decline</strong> when the proposed name is merely a real-estate sales brokerage where an individual owner works (e.g., Coldwell Banker, Compass), an unrelated 3rd-party fee property manager on a <code>C/O</code> mailing address, or weakly supported.</li>
    </ul>
  </div>

  <h2 style="font-size:1.08rem;margin-bottom:0.35rem;">Pending Representative Network Labels (<code>network_label_audit_candidates</code>)</h2>
  <div class="jur-bar">{jur_pills_html}</div>

  <div class="batch-bar" role="region" aria-label="Batch selection actions">
    <div class="batch-group">
      <span style="font-size:0.82rem;font-weight:700;color:#cbd5e1;margin-right:0.2rem;"><span id="batch-selected-count">0</span> selected</span>
      <button type="button" class="act-btn" data-select-mode="all">Select All on Page</button>
      <button type="button" class="act-btn" data-select-mode="unflagged" title="Select only cards without brokerage / 3rd-party manager caution warnings">Select Unflagged Only</button>
      <button type="button" class="act-btn" data-select-mode="none">Clear</button>
    </div>
    <div class="batch-group">
      <button type="button" id="batch-approve-btn" class="act-btn act-approve" data-batch-action="approve" disabled>&#10003; Approve Selected</button>
      <button type="button" id="batch-reject-btn" class="act-btn act-reject" data-batch-action="reject" disabled>&#10005; Decline Selected</button>
      <button type="button" id="batch-undo-btn" class="act-btn" data-batch-action="undo" hidden>&#8634; Undo Batch</button>
    </div>
  </div>
  <div id="batch-status" class="cand-status" style="margin-bottom:0.85rem;" hidden></div>

  {pager_html}
  <div>{pending_label_rows}</div>
  {pager_html if len(pending_labels) >= 5 else ''}

  <h2 style="font-size:1.05rem;margin-top:1.75rem;">Open Fix Requests (<code>docs/review-fix-queue.json</code>)</h2>
  <ul>{open_rows}</ul>
  <h2 style="font-size:1.05rem;margin-top:1.25rem;">Recorded Sign-Offs (<code>docs/weekly-review-decisions.json</code>)</h2>
  <ul>{dec_rows}</ul>
</main></body></html>"""
    return _with_security_headers(HTMLResponse(status_code=200, content=html_out))
